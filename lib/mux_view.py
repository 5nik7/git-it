"""Literal, cell-budgeted tmux and plain Git views. No repository probing."""

import json
import os
import re
import stat
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

ROLES = ('active', 'parent', 'child')
ENUMS = dict(
    provider=('native', 'gitmux'),
    placement=('auto', 'inline', 'row'),
    scope=('both', 'current', 'parents', 'children'),
    branch_trim=('right', 'center', 'left'),
)
BOUNDS = dict(
    depth=(0, 32),
    max_repositories=(1, 128),
    timeout_ms=(1, 60000),
    refresh_seconds=(1, 3600),
    relatives_seconds=(1, 3600),
    max_stale_seconds=(1, 86400),
    branch_max_len=(0, 1024),
)
ATTRS = ('bold', 'dim', 'italic', 'underline', 'reverse', 'strikethrough')
COLOR = re.compile(
    r'#[0-9a-fA-F]{6}|default|reset|(?:bright_?)?(?:black|red|green|yellow|blue|magenta|cyan|white)|colour(?:[01]?\d?\d|2[0-4]\d|25[0-5])'
)
DEFAULTS = dict(
    provider='native',
    placement='auto',
    scope='both',
    depth=8,
    max_repositories=64,
    timeout_ms=3000,
    refresh_seconds=1,
    relatives_seconds=5,
    max_stale_seconds=30,
    branch_max_len=24,
    branch_trim='right',
    ellipsis='…',
    hide_clean=True,
    swap_divergence=True,
    divergence_space=False,
    flags_without_count=False,
    separator=' · ',
    overrides=[],
    active=dict(icon='', layout=['host', 'branch', 'divergence', 'flags', 'stats']),
    parent=dict(icon='↑', layout=['name', 'branch', 'divergence', 'flags']),
    child=dict(icon='', layout=['name', 'branch', 'divergence', 'flags']),
)
SYMBOLS = dict(
    branch='',
    hashprefix=':',
    ahead='⇡',
    behind='⇣',
    staged='+',
    modified='!',
    conflict='=',
    untracked='?',
    stashed='*',
    added='+',
    deleted='-',
    clean='✔',
    warning='?',
    pending='…',
    link='↕',
    more='…',
)
HOSTS = dict(github='󰊤', gitlab='', bitbucket='', repository='')
COLORS = dict(
    branch='magenta',
    state='red',
    divergence='red',
    staged='green',
    modified='yellow',
    untracked='magenta',
    conflict='red',
    stashed='cyan',
    ahead='green',
    behind='yellow',
    added='green',
    deleted='red',
    clean='green',
    warning='yellow',
    host='cyan',
    parent='cyan',
    child='cyan',
    link='yellow',
    remote='brightblack',
)


def printable(value, size=64):
    return (
        isinstance(value, str)
        and len(value) <= size
        and all(c.isprintable() or unicodedata.category(c) == 'Co' for c in value)
    )


def validate_style(style):
    if set(style) - {'fg', 'bg', *ATTRS}:
        raise ValueError('invalid mux style')
    for field in ('fg', 'bg'):
        color = style.get(field)
        if color is not None and (not isinstance(color, str) or not COLOR.fullmatch(color)):
            raise ValueError('invalid mux color')
    if any(style.get(k) is not None and type(style[k]) is not bool for k in ATTRS):
        raise ValueError('invalid mux attribute')


def validate(values):
    if not isinstance(values, dict) or set(values) - set(DEFAULTS):
        raise ValueError('unknown mux setting')
    for key, value in values.items():
        if key in ENUMS:
            valid = value in ENUMS[key]
        elif key in BOUNDS:
            lo, hi = BOUNDS[key]
            valid = type(value) is int and lo <= value <= hi
        elif key in ROLES or key == 'overrides':
            entries = value if key == 'overrides' else [value]
            valid = isinstance(entries, list) and len(entries) <= 128
            seen = set()
            for entry in entries if valid else ():
                allowed = {'icon', 'layout'}
                if key == 'overrides':
                    allowed.update(('root', 'path', 'fg', 'bg', *ATTRS))
                if not isinstance(entry, dict) or set(entry) - allowed:
                    raise ValueError('invalid mux role or override')
                if 'icon' in entry and not printable(entry['icon']):
                    raise ValueError('invalid mux icon')
                if 'layout' in entry:
                    layout = entry['layout']
                    if (
                        not isinstance(layout, list)
                        or not 1 <= len(layout) <= 32
                        or not all(map(printable, layout))
                    ):
                        raise ValueError('mux layout requires 1..32 literal strings')
                if key == 'overrides':
                    root, path = entry.get('root'), entry.get('path')
                    if (
                        not printable(root, 4096)
                        or not os.path.isabs(root)
                        or not printable(path, 4096)
                        or any(p in ('', '.', '..') for p in path.split('/'))
                        or (root, path) in seen
                    ):
                        raise ValueError('mux overrides need unique absolute roots and exact relative paths')
                    seen.add((root, path))
                    validate_style({k: v for k, v in entry.items() if k in ('fg', 'bg', *ATTRS)})
        elif type(DEFAULTS[key]) is bool:
            valid = type(value) is bool
        else:
            valid = printable(value)
        if not valid:
            raise ValueError('invalid mux setting ' + key)


def options(prefs=None, changes=None):
    prefs = prefs or {}
    if not isinstance(prefs, dict) or not isinstance(prefs.get('options', {}), dict):
        raise ValueError('invalid mux preferences')
    cfg = prefs.get('options', {})
    opts = DEFAULTS.copy()
    for layer in (cfg.get('git', {}), changes or {}):
        validate(layer)
        for key, value in layer.items():
            opts[key] = {**opts[key], **value} if key in ROLES else value
    if (
        not all(isinstance(prefs.get(k, {}), dict) for k in ('colors', 'icons'))
        or not isinstance(cfg.get('session', {}), dict)
        or any(not isinstance(style, dict) for style in prefs.get('colors', {}).values())
    ):
        raise ValueError('invalid mux style data')
    opts.update(
        host_color=cfg.get('session', {}).get('repository_color', False),
        host_enabled=cfg.get('session', {}).get('repository_icon', True),
        icons=prefs.get('icons', {}),
        colors=prefs.get('colors', {}),
    )
    return opts


def published():
    base = (
        (os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
        if os.name == 'nt'
        else Path.home() / '.local/state'
    )
    path = Path(os.environ.get('XDG_STATE_HOME') or base) / 'dots/current/theme/preferences.json'
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= 4 * 1024 * 1024:
            return _load(path, info.st_ino, info.st_mtime_ns)
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        pass
    return {}


@lru_cache(maxsize=1)
def _load(path, inode, mtime):
    data = json.loads(path.read_bytes())
    if data.get('schema') != 1:
        return {}
    prefs = data['apps']['tmux']
    options(prefs)
    colors = prefs.setdefault('colors', {})
    # The existing theme owns Git metric colors. Explicit tmux styles win.
    try:
        file = path.with_name('colors.json')
        info = file.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= 4 * 1024 * 1024:
            palette = json.loads(file.read_bytes())['colors']
            for key, value in palette.get('git', {}).items():
                colors.setdefault('git.' + key, {}).setdefault('fg', value)
            colors.setdefault('git.host', {}).setdefault('fg', palette.get('accent', 'cyan'))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        pass
    return prefs


def preferences(args):
    from mux import git, regular

    own = hasattr(args, 'config')
    if not own:
        changes = {k: v for k, v in vars(args).items() if k in DEFAULTS and v is not None}
        return dict(options(published(), changes), no_stats=args.no_stats)
    cfg = getattr(args, 'config', None)
    home = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    path = cfg or home / 'git-it/config'
    changes, aliases, symbols, styles = {}, {}, {}, {}
    if not args.no_config and (cfg or path.exists()):
        from mux import Unavailable

        try:
            if not regular(path):
                raise ValueError('missing git-it configuration')
            raw = git(
                '.',
                time.monotonic() + 1,
                'config',
                '--no-includes',
                '-z',
                '--file',
                str(path),
                '--list',
                limit=262144,
            )
        except (Unavailable, OSError):
            raise ValueError('invalid git-it configuration') from None
        for item in raw.split('\0'):
            key, _, value = item.partition('\n')
            if key == 'git-it.hostalias' and '=' in value:
                alias, host = value.lower().split('=', 1)
                aliases[alias] = host
            elif key == 'git-it.mux':
                try:
                    changes = json.loads(value)
                except (ValueError, RecursionError):
                    raise ValueError('invalid git-it mux JSON') from None
                if not isinstance(changes, dict):
                    raise ValueError('invalid git-it mux settings')
                symbols = changes.pop('symbols', {})
                styles = changes.pop('styles', {})
                validate(changes)
            elif item and key not in ('git-it.owner', 'git-it.color'):
                raise ValueError('unknown git-it configuration key')
    changes.update({k: v for k, v in vars(args).items() if k in DEFAULTS and v is not None})
    opts = options({} if args.no_config else published(), changes)
    if not isinstance(symbols, dict) or any(k not in SYMBOLS or not printable(v) for k, v in symbols.items()):
        raise ValueError('invalid git-it mux symbols')
    if not isinstance(styles, dict):
        raise ValueError('invalid git-it mux styles')
    opts['icons'] = dict(opts['icons'], **{'git.' + k: v for k, v in symbols.items()})
    opts['colors'] = opts['colors'].copy()
    for k, v in styles.items():
        if k not in (*ROLES, *COLORS, 'spacer', 'literal') or not isinstance(v, dict):
            raise ValueError('invalid git-it mux style')
        validate_style(v)
        opts['colors']['git.' + k] = v
    opts.update(aliases=aliases, no_stats=args.no_stats)
    return opts


def settings(opts, row):
    role = row['role']
    view = dict(opts[role])
    view['style'] = {}
    for item in opts['overrides']:
        if row.get('project') == item['root'] and row.get('relative_path') == item['path']:
            view.update(item)
            view['style'] = item
    return view


def cells(text):
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1
        for c in text
    )


def fit(text, width, mode='right', ellipsis='…'):
    if cells(text) <= width:
        return text

    def take(seq, n):
        chars = []
        for char in seq:
            n -= cells(char)
            if n < 0:
                break
            chars.append(char)
        return ''.join(chars)

    n = width - cells(ellipsis)
    if n < 0:
        return take(ellipsis, width)
    left = 0 if mode == 'left' else (n + 1) // 2 if mode == 'center' else n
    return take(text, left) + ellipsis + take(reversed(text), n - left)[::-1]


def safe(text):
    return ''.join(c if c.isprintable() or unicodedata.category(c) == 'Co' else '�' for c in str(text))


def paint(text, field, styles):
    attrs = dict(fg=COLORS.get(field, 'default'), bold=field in ('modified', 'untracked', 'state'))
    for style in styles:
        attrs.update({k: v for k, v in style.items() if v is not None})
    codes = []
    for key, value in attrs.items():
        if key in ('fg', 'bg') and isinstance(value, str) and COLOR.fullmatch(value):
            codes.append(key + '=' + ('default' if value == 'reset' else value.replace('bright_', 'bright')))
        elif key in ATTRS and type(value) is bool:
            codes.append(
                ('' if value else 'no') + {'italic': 'italics', 'underline': 'underscore'}.get(key, key)
            )
    return '#[' + ','.join(codes) + ']' + text.replace('#', '##') + '#[default]'


def render(snapshot, opts, width=None, plain=False, *, section='all', related=True):
    """Select whole fields before shortening the active identity by display cells."""
    active, *others = snapshot['repositories']
    icons, colors = opts['icons'], opts['colors']

    def symbol(key):
        return safe(icons.get('git.' + key, SYMBOLS[key]))

    def dirty(row):
        return any(
            row.get(k)
            for k in (
                'operation',
                'staged',
                'modified',
                'untracked',
                'conflict',
                'stashed',
                'ahead',
                'behind',
                'link',
                'pointer_changed',
            )
        )

    missing = sum(r['availability'] != 'available' for r in others)
    warning = ('~' if snapshot.get('stale') else '') + (symbol('pending') + str(missing) if missing else '')
    if not snapshot['complete'] and not missing:
        warning += symbol('warning')

    # The status bar can move metrics to another line. Split the configured
    # fields before painting, so literals, overrides and escaped refs stay intact.
    if section == 'identity':
        warning = ''
    visible = []
    if related and section != 'identity':
        visible = [r for r in others if r['availability'] == 'available' and (r['role'] == 'parent' or dirty(r))]

    def block(row, reduced=False):
        role = row['role']
        view = settings(opts, row)

        def token(key, text):
            text = safe(text)
            if not text:
                return []
            color = colors.get('git.' + key, {})
            if key == 'child' and section != 'all':
                color = colors.get('git.child.name', color)
            if key in ('state', 'divergence'):
                color = {**colors.get('git.conflict', {}), **color}
            if key == 'host' and opts.get('host_color'):
                color = colors.get('hosts.' + str(row.get('host')), colors.get('session.repository', color))
            return [(text, key, (color, colors.get('git.' + role, {}), view['style']))]

        def join(groups, sep=' '):
            result = []
            for group in groups:
                if group:
                    if result and sep:
                        result.extend(token('spacer', sep))
                    result.extend(group)
            return result

        def count(key):
            n = row.get(key)
            if not n:
                return []
            keyname = {'insertions': 'added', 'deletions': 'deleted'}.get(key, key)
            diverged = key in ('ahead', 'behind') and row['ahead'] and row['behind']
            hide = opts['flags_without_count'] and key in (
                'modified',
                'staged',
                'untracked',
                'conflict',
                'stashed',
            )
            return token('divergence' if diverged else keyname, symbol(keyname) + ('' if hide else str(n)))

        def trim(value):
            return (
                fit(value, opts['branch_max_len'], opts['branch_trim'], opts['ellipsis'])
                if opts['branch_max_len']
                else value
            )

        branch = (
            symbol('branch') + trim(row['branch']) if row['branch'] else symbol('hashprefix') + row['oid'][:7]
        )
        state = row.get('operation')
        fields = dict(
            branch=token('state' if state else 'branch', '[' + state + ']' if state else branch),
            name=token(role, (view['icon'] + ' ' if view['icon'] else '') + Path(row['path']).name),
            stats=count('insertions') + count('deletions'),
            flags=join(
                [count(k) for k in ('staged', 'conflict', 'modified', 'untracked', 'stashed', 'link')]
            ),
            host=[],
            divergence=[],
            **{'remote-branch': token('remote', trim(row.get('upstream') or ''))},
        )
        if row.get('host') in HOSTS:
            key = row['host']
            fields['host'] = token(
                'host', icons.get('git.repository' if key == 'repository' else 'hosts.' + key, HOSTS[key])
            )
        if not fields['flags'] and not opts['hide_clean'] and not state and snapshot['complete']:
            fields['flags'] = token('clean', symbol('clean'))
        order = ('ahead', 'behind') if opts['swap_divergence'] else ('behind', 'ahead')
        fields['divergence'] = join([count(k) for k in order], ' ' if opts['divergence_space'] else '')
        # A related child contributes status to the widget. Focus promotes it
        # to the active role. CLI layouts still own their full field selection.
        nested_parent = role == 'parent' and row.get('relative_path', '.') != '.'
        if section != 'all' and (role == 'child' or nested_parent):
            if not state:
                fields['branch'] = []
            fields['remote-branch'] = []
        fields['remote'] = join([fields['remote-branch'], fields['divergence']])
        include = [k for k in view['layout'] if not reduced or k in ('branch', 'divergence', 'flags')]
        if section == 'parent':
            include = [k for k in include if k not in ('name', 'host')]
        if role == 'active' and section in ('identity', 'status'):
            identity = ('host', 'name', 'branch', 'remote-branch')
            include = [k for k in include if (k in identity) == (section == 'identity')]
        result = join([fields[k] if k in fields else token('literal', k) for k in include])
        if role == 'active' and section != 'status' and view['icon'] and 'name' not in include and not reduced:
            result = join([token(role, view['icon']), result])
        return result

    def length(tokens):
        return sum(cells(t[0]) for t in tokens)

    def output(tokens):
        return ''.join(s if plain else paint(s, k, styles) for s, k, styles in tokens)

    def literal(text, key='warning'):
        return [(safe(text), key, (colors.get('git.' + key, {}),))] if text else []

    body = block(active)
    lead = literal(warning + (' ' if warning and body else ''))
    full = lead + body
    groups = [group for row in visible if (group := block(row))]
    sep = literal(opts['separator'], 'spacer')
    size = length(full)
    amounts = [length(sep) + length(group) for group in groups]
    total = size + sum(amounts)
    for n in range(len(groups), -1, -1):
        tail = literal(' ' + symbol('more') + str(len(groups) - n)) if n < len(groups) else []
        if width is None or total + length(tail) <= width:
            return output(full + [item for group in groups[:n] for item in sep + group] + tail)
        if n:
            total -= amounts[n - 1]
    # A suffix for omitted relatives must never push out active metrics.
    if section != 'all' and groups and size <= width:
        return output(full)
    tail = literal(' ' + symbol('more') + str(len(groups))) if groups else []
    compact = lead + block(active, True) + tail
    if compact and length(compact) <= width and 'branch' in settings(opts, active)['layout']:
        return output(compact)
    danger = warning + (symbol('conflict') + str(active['conflict']) if active['conflict'] else '')
    if not active['conflict'] and dirty(active):
        danger += symbol('modified')
    if groups:
        danger += symbol('more') + str(len(groups))
    if section == 'status':
        return output(literal(fit(danger, width, ellipsis='')))
    name = (
        '[' + active['operation'] + ']'
        if active['operation']
        else active['branch'] or ':' + active['oid'][:7]
    )
    reserved = min(max(0, width - 1), cells(danger))
    return output(
        literal(fit(name, width - reserved, opts['branch_trim'], opts['ellipsis']), 'branch')
        + literal(fit(danger, reserved, ellipsis=''))
    )
