"""Bounded, read-only Git snapshots. Also shipped independently with git-it."""

import argparse
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

if __package__:
    from .mux_view import preferences, render, settings
else:
    from mux_view import preferences, render, settings

LIMIT = 8 * 1024 * 1024
REDIRECT = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')
OPERATIONS = (
    ('rebase-merge', 'rebase'),
    ('rebase-apply/applying', 'am'),
    ('rebase-apply', 'rebase'),
    ('MERGE_HEAD', 'merge'),
    ('CHERRY_PICK_HEAD', 'cherry-pick'),
    ('REVERT_HEAD', 'revert'),
    ('BISECT_LOG', 'bisect'),
    ('sequencer', 'sequencer'),
)


class Unavailable(Exception):
    """Only fixed, credential-free messages cross the process boundary."""


def check_environment():
    if any(k in os.environ for k in REDIRECT):
        raise ValueError('unset Git repository/index redirection variables')
    if not shutil.which('git'):
        raise OSError('Git is required')


def git(path, deadline, *args, optional=False, limit=LIMIT):
    """Limit time and bytes even when a descendant holds stdout open."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Unavailable('deadline exceeded')
    env = dict(
        os.environ,
        GIT_OPTIONAL_LOCKS='0',
        GIT_TERMINAL_PROMPT='0',
        GIT_NO_LAZY_FETCH='1',
        GIT_ALLOW_PROTOCOL='',
        GIT_LITERAL_PATHSPECS='1',
    )
    proc = subprocess.Popen(
        ['git', '-c', 'core.fsmonitor=false', '-c', 'submodule.recurse=false', '-C', str(path), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=os.name != 'nt',
    )

    def stop():
        try:
            if os.name == 'nt':
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timer = threading.Timer(remaining, stop)
    timer.start()
    try:
        data = proc.stdout.read(limit + 1)
        if len(data) > limit:
            raise Unavailable('output limit exceeded')
        code = proc.wait()
        if time.monotonic() > deadline:
            raise Unavailable('deadline exceeded')
        if code and not (optional and code == 1):
            raise Unavailable('Git inspection failed')
        return data.decode('utf-8', 'surrogateescape')
    finally:
        timer.cancel()
        if proc.poll() is None:
            stop()
            proc.wait()
        proc.stdout.close()


def regular(path):
    """Do not open links, pipes, devices or Windows reparse points as data."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
        raise Unavailable('unsafe file')
    return True


def locate(directory):
    """Return physical root and per-worktree Git directory without invoking Git."""
    path = Path(directory).resolve(strict=True)
    if not path.is_dir():
        raise NotADirectoryError()
    for root in (path, *path.parents):
        marker = root / '.git'
        try:
            info = marker.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 1024:
            gitdir = marker
        elif regular(marker) and info.st_size <= 4096:
            value = marker.read_bytes().rstrip(b'\r\n')
            if not value.startswith(b'gitdir: '):
                raise Unavailable('invalid gitfile')
            gitdir = (root / os.fsdecode(value[8:])).resolve(strict=True)
        else:
            raise Unavailable('unsafe Git directory')
        if not regular(gitdir / 'HEAD'):
            raise Unavailable('missing HEAD')
        return root, gitdir
    return None


def parse_status(data):
    row = dict(
        branch=None,
        oid=None,
        upstream=None,
        ahead=None,
        behind=None,
        staged=0,
        modified=0,
        untracked=0,
        conflict=0,
        stashed=0,
    )
    records = iter(data.split('\0'))
    for record in records:
        if not record:
            continue
        tag = record[0]
        if tag == '#':
            key, _, value = record[2:].partition(' ')
            if key == 'branch.oid':
                row['oid'] = None if value == '(initial)' else value
            elif key == 'branch.head':
                row['branch'] = None if value == '(detached)' else value
            elif key == 'branch.upstream':
                row['upstream'] = value
            elif key == 'branch.ab' and re.fullmatch(r'\+\d+ -\d+', value):
                row['ahead'], row['behind'] = map(lambda n: abs(int(n)), value.split())
            elif key == 'stash':
                row['stashed'] = int(value)
        elif tag == '?':
            row['untracked'] += 1
        elif tag in ('1', '2', 'u'):
            if tag == '2' and not next(records, None):
                raise Unavailable('truncated rename')
            if record[5:6] == 'S':
                continue  # links have their own relation records
            if tag == 'u':
                row['conflict'] += 1
            else:
                row['staged'] += record[2] != '.'
                row['modified'] += record[3] != '.'
    if not (row['oid'] or row['branch']):
        raise Unavailable('missing branch data')
    return row


def host(path, branch, deadline, opts):
    from urllib.parse import urlsplit

    raw = git(
        path,
        deadline,
        'config',
        '--null',
        '--get-regexp',
        r'^(branch\..*\.remote|remote\..*\.url)$',
        optional=True,
        limit=262144,
    )
    values = {}
    for item in raw.split('\0'):
        key, _, value = item.partition('\n')
        values.setdefault(key, value)
    name = values.get(f'branch.{branch}.remote') if branch else None
    url = (values.get(f'remote.{name}.url') if name and name != '.' else '') or values.get(
        'remote.origin.url'
    )
    if not url:
        return None
    if '://' in url:
        target = urlsplit(url).hostname or ''
    else:
        match = re.match(r'(?:[^/@:]+@)?([^/:]+):', url)
        target = match[1] if match else ''
    known = {'github.com': 'github', 'bitbucket.org': 'bitbucket', 'gitlab.com': 'gitlab'}
    target = target.lower()
    if target and target not in known and 'aliases' not in opts:
        # Resolve Dots profile inputs only for a possible host alias.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        try:
            from profile_config import config_path

            config = config_path('git.conf')
        finally:
            sys.path.pop(0)
        aliases = {}
        if regular(config):
            records = git(
                path,
                deadline,
                'config',
                '--no-includes',
                '--file',
                str(config),
                '--null',
                '--get-all',
                'dots-git.hostAlias',
                optional=True,
                limit=262144,
            )
            for pair in records.split('\0'):
                alias, sep, value = pair.lower().partition('=')
                if sep:
                    aliases[alias] = value
        opts['aliases'] = aliases
    return known.get(opts.get('aliases', {}).get(target, target), 'repository')


def inspect_repo(root, gitdir, role, deadline, opts, relative='.'):
    regular(root / '.gitmodules')
    actual = git(root, deadline, 'rev-parse', '--show-toplevel', limit=8192).removesuffix('\n')
    if Path(actual).resolve() != root:
        raise Unavailable('worktree mismatch')
    row = parse_status(
        git(
            root,
            deadline,
            'status',
            '--porcelain=v2',
            '-z',
            '--branch',
            '--show-stash',
            '--ignore-submodules=all',
            '--untracked-files=all',
        )
    )
    operation = next((v for k, v in OPERATIONS if (gitdir / k).exists()), None)
    row.update(
        path=str(root),
        role=role,
        availability='available',
        relative_path=relative,
        operation=operation or ('no commits yet' if not row['oid'] else None),
        host=None,
        project=opts.get('project'),
        insertions=None,
        deletions=None,
    )
    style = settings(opts, row)
    # An active or parent override can be resolved only after verifying ancestry.
    layouts = [style['layout']]
    if role != 'child':
        layouts.extend(x.get('layout', []) for x in opts['overrides'])
    if any('stats' in layout for layout in layouts) and not opts.get('no_stats'):
        added = deleted = 0
        if row['modified']:
            data = git(
                root,
                deadline,
                'diff',
                '--no-ext-diff',
                '--no-textconv',
                '--no-renames',
                '--ignore-submodules=all',
                '--numstat',
                '-z',
            )
            for item in data.split('\0'):
                if item:
                    a, d, _ = item.split('\t', 2)
                    if a.isdigit() and d.isdigit():
                        added += int(a)
                        deleted += int(d)
        row.update(insertions=added, deletions=deleted)
    if any('host' in layout for layout in layouts) and opts.get('host_enabled', True):
        try:
            row['host'] = host(root, row['branch'], deadline, opts)
        except (Unavailable, OSError, ValueError):
            row['host_unavailable'] = True
    return row


def snapshot(directory, opts, *, active_only=False):
    check_environment()
    deadline = time.monotonic() + opts['timeout_ms'] / 1000
    result = dict(schema=1, command='mux', active=None, complete=True, repositories=[], links=[])
    found = locate(directory)
    if not found:
        return result
    root, gitdir = found
    result['active'] = str(root)
    row = inspect_repo(root, gitdir, 'active', deadline, opts)
    result['repositories'].append(row)
    if not active_only and ((opts['depth'] and opts['scope'] != 'current') or opts['overrides']):
        from mux_tree import relatives

        relatives(result, root, deadline, opts)
    return result


def main(argv):
    parser = argparse.ArgumentParser(
        prog='git-it mux' if Path(__file__).parent.name in ('lib', 'git-it') else 'dots git mux',
        description='Render local Git status for tmux.',
        allow_abbrev=False,
    )
    parser.add_argument('-C', '--directory', default='.', help='inspect this directory (default cwd)')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--plain', action='store_true', help='emit a single unstyled line')
    output.add_argument('--json', action='store_true', help='emit the schema-1 snapshot')
    parser.add_argument(
        '--scope', choices=('current', 'parents', 'children', 'both'), help='select related repositories'
    )
    parser.add_argument('--width', type=int, help='limit rendered display cells')
    parser.add_argument('--depth', type=int, help='limit levels in each direction (0..32)')
    parser.add_argument('--timeout-ms', type=int, help='limit snapshot time (1..60000 ms)')
    parser.add_argument('--no-stats', action='store_true', help='skip unstaged line totals')
    if parser.prog.startswith('git-it'):
        cfg = parser.add_mutually_exclusive_group()
        cfg.add_argument('--config', type=Path)
        cfg.add_argument('--no-config', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.width is not None and args.width < 1:
            raise ValueError('width must be positive')
        if parser.prog.startswith('git-it'):
            check_environment()
        opts = preferences(args)
        result = snapshot(args.directory, opts)
        if args.json:
            print(json.dumps(result, ensure_ascii=True))
        elif result['active']:
            print(render(result, opts, args.width, args.plain))
        return 0 if result['complete'] else 1
    except Unavailable as exc:
        if args.json:
            print(
                json.dumps(
                    dict(
                        schema=1,
                        command='mux',
                        complete=False,
                        active=None,
                        repositories=[],
                        links=[],
                        reason=str(exc),
                    )
                )
            )
        print('mux: ' + str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print('mux: ' + str(exc), file=sys.stderr)
        return 2
    except (OSError, RuntimeError):
        print('mux: check Git, Python and the worktree directory', file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.modules['mux'] = sys.modules[__name__]
    sys.exit(main(sys.argv[1:]))
