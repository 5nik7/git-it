"""Bounded, verified submodule edges for mux. Never traverse sibling worktrees."""

import os
import stat
import time
from collections import Counter, deque
from pathlib import Path

from mux import Unavailable, git, inspect_repo, locate, regular


def edges(root, deadline):
    """Read each registration, index and committed tree at most once per parent."""
    index, committed = {}, {}
    for record in git(root, deadline, 'ls-files', '--stage', '-z').split('\0'):
        if record.startswith('160000 '):
            meta, path = record.split('\t', 1)
            _, oid, stage = meta.split()
            index[path] = oid if stage == '0' else None
    declared = Counter()
    if regular(root / '.gitmodules'):
        raw = git(
            root,
            deadline,
            'config',
            '--no-includes',
            '--null',
            '--file',
            '.gitmodules',
            '--get-regexp',
            r'^submodule\..*\.path$',
            optional=True,
            limit=262144,
        )
        pairs = [r.split('\n', 1) for r in raw.split('\0') if r]
        keys = Counter(k for k, _ in pairs)
        for k, path in pairs:
            declared[path] += keys[k]
    # The index and HEAD agree except for staged changes. Include even the
    # removal of the last link when .gitmodules has also been removed.
    committed.update(index)
    changes = git(
        root,
        deadline,
        'diff',
        '--cached',
        '--raw',
        '--no-abbrev',
        '-z',
        '--ignore-submodules=dirty',
        '--no-renames',
        '--no-ext-diff',
        '--no-textconv',
    )
    records = iter(changes.split('\0'))
    for meta in records:
        if not meta:
            continue
        path = next(records, None)
        if not path or not meta.startswith(':'):
            raise Unavailable('invalid staged link data')
        mode, _, oid, _, _ = meta[1:].split()
        if mode == '160000':
            committed[path] = oid
        else:
            committed.pop(path, None)
    return {
        p: dict(
            parent=str(root),
            relative_path=p,
            recorded=committed.get(p),
            index=index.get(p),
            staged=committed.get(p) != index.get(p),
            registered=declared[p] == 1 and bool(index.get(p)),
            head=None,
            moved=None,
        )
        for p in sorted(set(index) | set(declared) | set(committed))
    }


def child(parent, edge):
    name = edge['relative_path']
    if (
        not edge['registered']
        or Path(name).anchor
        or (os.name == 'nt' and '\\' in name)
        or any(part in ('', '.', '..') for part in name.split('/'))
    ):
        raise Unavailable('unsafe or ambiguous registration')
    path = parent
    for part in name.split('/'):
        path = path / part
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
            raise Unavailable('unsafe submodule path')
    found = locate(path)
    if not found or found[0] != path:
        raise Unavailable('not initialized')
    return found


def relatives(result, root, deadline, opts):
    rows = result['repositories']
    links = result['links']
    visited = {root}
    top = root
    limit = opts['max_repositories']

    def failed(path, role, reason):
        result['complete'] = False
        if len(rows) < limit:
            rows.append(dict(path=str(path), role=role, availability='unavailable', reason=reason))
        else:
            result['reason'] = 'repository limit reached'

    def budget():
        if len(rows) >= limit:
            raise Unavailable('repository limit reached')
        if time.monotonic() >= deadline:
            raise Unavailable('deadline exceeded')

    try:
        if opts['scope'] in ('both', 'parents') or opts['overrides']:
            for level in range(1, 33):
                if top == top.parent:
                    break
                found = locate(top.parent)
                if not found:
                    break
                parent, gitdir = found
                edge = edges(parent, deadline).get(top.relative_to(parent).as_posix())
                if edge is None:
                    break
                if child(parent, edge)[0] != top or parent in visited:
                    raise Unavailable('invalid ancestor')
                visited.add(parent)
                if level <= opts['depth'] and opts['scope'] in ('both', 'parents'):
                    budget()
                    rows.append(inspect_repo(parent, gitdir, 'parent', deadline, opts))
                    links.append(edge)
                top = parent
                if level >= opts['depth'] and not opts['overrides']:
                    break
    except (Unavailable, OSError, ValueError) as err:
        failed(top.parent, 'parent', str(err) if isinstance(err, Unavailable) else 'parent unavailable')
    opts = dict(opts, project=str(top))
    queue = deque([(root, 0)]) if opts['scope'] in ('both', 'children') else deque()
    while queue:
        parent, depth = queue.popleft()
        if depth >= opts['depth']:
            continue
        try:
            items = edges(parent, deadline)
        except (Unavailable, OSError, ValueError) as err:
            failed(parent, 'child', str(err) if isinstance(err, Unavailable) else 'registration unavailable')
            if len(rows) >= limit or time.monotonic() >= deadline:
                break
            continue
        for name, edge in items.items():
            if len(rows) >= limit or time.monotonic() >= deadline:
                failed(parent, 'child', 'coverage limit reached')
                queue.clear()
                break
            links.append(edge)
            try:
                path, gitdir = child(parent, edge)
                if path in visited:
                    raise Unavailable('duplicate repository')
                visited.add(path)
                rows.append(
                    inspect_repo(path, gitdir, 'child', deadline, opts, path.relative_to(top).as_posix())
                )
                queue.append((path, depth + 1))
            except (Unavailable, OSError, ValueError) as err:
                reason = str(err) if isinstance(err, Unavailable) else 'not initialized or inaccessible'
                failed(parent / name, 'child', reason)
    available = {Path(r['path']): r for r in rows if r['availability'] == 'available'}
    for path, row in available.items():
        row.update(project=str(top), relative_path=path.relative_to(top).as_posix())
    for edge in links:
        parent = Path(edge['parent'])
        path = parent / edge['relative_path']
        if edge['registered'] and path in available:
            edge['head'] = available[path]['oid']
            edge['moved'] = edge['head'] != edge['index']
        if edge['staged'] or edge['moved']:
            row = available[parent]
            row['link'] = row.get('link', 0) + 1
            if path in available:
                available[path]['pointer_changed'] = True
