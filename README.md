# git-it

A Bash Git helper for Termux and Linux. Inspect remote URLs, format prompt
fields, check status across registered submodules, and sync or publish changes.

```bash
git-it                            # command help inside a repository
git-it -i                         # host icon for your prompt
git-it info --json                # local metadata
git-it -R --https                 # HTTPS form of the selected fetch URL
git-it -s                         # recursive local status
git-it sync                       # parent first, then pinned submodules
git-it sync --remote              # explicitly advance configured child branches
git-it publish --dry-run          # preview selected changes
git-it publish -m 'Update config' # preview, confirm, commit and push
```

Version **0.1.0**. The repository includes a Linux CI workflow. See
[docs/validation.md](docs/validation.md).

## Setup, run and installation

Requires Bash 5+, Git and standard core utilities. Publishing uses `sha256sum`;
installation also uses `realpath`, `install`, `mktemp`, `cp` and `tail`. A Nerd Font
is needed for host glyphs. Reading a declared Dots Wiki requires Python 3. Publishing generated Dots Wiki pages also uses the Dots Wiki verifier. The ordinary Git commands and sibling Wiki discovery work with Bash and Git.
Zsh, Fish and mandoc provide additional completion/manual validation.

On Termux: `pkg install bash git coreutils python shellcheck`.
On Debian/Ubuntu: `sudo apt-get install bash git coreutils python3 shellcheck`.
There is no build step or runtime dependency download.

```bash
bash ./git-it --help
bash ./install.sh --dry-run
bash ./install.sh
# Optional custom prefix:
bash ./install.sh --prefix "$HOME/.local"
```

Default prefix: `$PREFIX` on Termux, `$HOME/.local` otherwise. Add its `bin`
directory to PATH yourself if needed. Installation writes an absolute Bash
shebang for the environment, private modules, a man page and Bash/Zsh/Fish
completions. It does not edit shell startup files or configure Git.

The installer includes all three completion files, even when a shell is not
installed yet, and the manual:

| File | Location under the installation prefix |
| --- | --- |
| Man page | `share/man/man1/git-it.1` |
| Bash completion | `share/bash-completion/completions/git-it` |
| Zsh completion | `share/zsh/site-functions/_git-it` |
| Fish completion | `share/fish/vendor_completions.d/git-it.fish` |

Use your shell's completion system to load these locations: bash-completion for
Bash, `compinit` with the directory on `fpath` for Zsh, and Fish's vendor
completion search path. A custom prefix may need its completion and man
directories added to the shell's search paths and `MANPATH`. For a one-session
setup with a custom prefix, substitute its actual path below:

```bash
# Bash
source /path/to/prefix/share/bash-completion/completions/git-it
# Zsh
fpath=(/path/to/prefix/share/zsh/site-functions $fpath)
autoload -Uz compinit && compinit
# Fish
source /path/to/prefix/share/fish/vendor_completions.d/git-it.fish
```

Zsh groups Git commands, submodule names, Wiki actions, and flags by type, with options
and option values retaining native completion tags. Shell completion preferences
can color these types, including in Dots/fzf-tab, while inserted tokens and
generated completion source remain literal. `git-it` does not change global
shell styles or require Dots.

Reinstall to upgrade an unmodified installation. Checksums identify managed files;
unrelated collisions, symlink destinations and locally modified files are refused.
Use the same prefix to uninstall:

```bash
bash ./uninstall.sh --dry-run
bash ./uninstall.sh
man git-it
```

Uninstall removes only unchanged managed files. Modified files and user config
are preserved; modified files produce a nonzero result and retain the manifest.
Empty installation directories may remain. There is no self-update mechanism.

Help reads `logo.txt` on each invocation and adds a blank line above the header
and a one-space left margin. Standalone installation manages a copy at
`share/git-it/logo.txt` in the selected prefix.

### Using git-it through Dots

On Termux, Linux, and WSL, an initialized Dots plugin provides
`dots git it …` from the caller’s working directory. For example,
`dots git it -R --https` runs the same query as `git-it -R --https`.
Run `dots files install --component git-it` to link the user-local executable,
manual and Bash, Zsh and Fish completions to the initialized submodule.
Edits to `$DOTS/plugins/git-it` take effect on the next invocation of either
command. In a fresh Dots checkout, use
`dots files install --with-source git-it --component git-it` to acquire its
recorded revision.

## Inspection and prompt formatting

Run `git-it` to see usage. Outside a worktree it also prints a warning to stderr and exits 3. Explicit `git-it --help` succeeds anywhere. Use `git-it info` for the repository summary or `git-it status` for the full tree of repositories and changed files.

```bash
git-it
git-it -C ~/repos/dots -i
git-it info --remote origin --get host
git-it path --json
git-it path --format '{parent_basename}/{path_outermost}/{cwd_prefix}'
git-it --list-fields
```

Remote selection: explicit `--remote NAME`, current branch upstream remote, then
`origin`. Host icons identify all repositories, regardless of ownership. GitHub,
GitLab and Bitbucket have specific icons; other hosts and absent remotes use Git.
SSH, SCP-style, HTTPS, nested namespaces and local URLs are parsed. Displayed URLs
omit credentials, query strings and fragments. Hostnames match exactly.

| Query | Output |
| --- | --- |
| `-o`, `--owner` | Full owner or namespace |
| `-H`, `--host` | Host |
| `-r`, `--repo` | Repository name |
| `-p`, `--protocol` | Transport protocol |
| `-R`, `--url` | Sanitized fetch URL |
| `--https`, `-R --https` | HTTPS clone URL |

For `git@github.com:team/tool.git`, `git-it --https` prints
`https://github.com/team/tool.git`. SSH host aliases use the configured
`hostAlias` mapping. Conversion preserves the remote path and drops SSH
credentials and ports. Existing HTTPS URLs retain their own port. A local or
unsupported URL gives an empty `https_url` field. Use
`git-it --remote upstream --https` to select another remote. These queries
read local metadata and leave Git’s fetch and push configuration untouched.

| Group | Fields |
| --- | --- |
| Remote | `root`, `remote`, `url`, `https_url`, `protocol`, `host`, `owner`, `repo`, `owned`, `icon` |
| Roots | `current`, `parent`, `outermost`, `parent_dirname`, `parent_basename` |
| Paths | `path_parent`, `path_outermost`, `submodule_prefix`, `submodule_basename`, `cwd_prefix` |
| Ancestry | `is_submodule`, `chain_length`, `chain_repos`, `chain_paths` |

For `dots/windots/deeper/src`, `path_outermost` is the full `windots/deeper`
path and `cwd_prefix` is `src`. Ancestry verifies gitlinks and excludes unrelated
enclosing repositories. Linked worktrees are supported. Paths are physical paths.
For an ordinary repository, `parent` is empty, `outermost` equals `current`,
relative repository paths are `.`, and the chain contains one repository.

JSON chains are arrays; `--get` chains are newline-separated. JSON is the
unambiguous interface for filenames containing newlines. JSON escapes controls;
human/formatted values display escaped controls. Formats use `{field}` and double
braces for literal braces. Unknown fields are errors; there is no shell evaluation
or backslash expansion. Use `--no-newline` for prompts. Icon and formatted modes
print nothing outside Git; ordinary inspection reports a context error.

The [Starship example](examples/starship.toml) uses one formatter invocation and
Starship's own styling and default escaping. Merge it manually; full replacement
of Starship's directory module is outside this release.

## Configuration and ownership

Copy [examples/config](examples/config) to
`${XDG_CONFIG_HOME:-$HOME/.config}/git-it/config` and adjust your accounts:

```ini
[git-it]
    owner = github.com/5nik7
    owner = gitlab.com/team/subgroup
    hostAlias = github-work=github.com
    color = auto
```

Git-config syntax is read as data; includes and unknown keys are not accepted.
Use `--config FILE` or `--no-config` per invocation. CLI options override config.
`--color auto|always|never` controls color; `--no-color` means never. Auto requires
a terminal and no `NO_COLOR`; explicit always overrides that variable.

Human reports use aligned labels and semantic colors. With Dots available,
git-it reads the active help, icon, layout, and progress preferences and the
published Git and file styles. A standalone installation has built-in defaults.
Terminal reports start with one blank line. The outer guides and box borders
use the theme's `lighter_background` foreground (gray in standalone
mode). The inner `├`, `└`, and wrapped `│` use the file's Git status foreground. For example, the file guides under
`unstaged modified` follow the modified color. These guides remain visible
with icons or color turned off.
CLI color options control the destination stream. Metadata, JSON, formats,
bare paths, version, and completion source stay plain. Help reads the logo and
presentation settings without requiring Git or a git-it ownership config.

Use `-v` or `--verbose` for additional explanations:

```bash
git-it info --verbose             # sanitized remote details and verified ancestry
git-it sync -v                    # full repository paths and routine status reasons
git-it publish --dry-run -v       # detailed local publication preview
```

Default operation output shows the root once, then uses `.` for that root and
relative paths for descendants. Terminal reports group settings and explanations
in boxes. Each publish preview puts its branch, push URL, target ref and commit
message together above the selected files. Routine execution successes occupy one
line. Verbose mode adds their explanations and uses full paths. Blockers and
failures always include their reasons. Previews include child-pointer caveats
and dry-run limits in both modes.
Publication preview and execution have separate headings, followed by a result
that distinguishes completion, partial failure, and cancellation.

Inspection labels describe ownership as a configured owner match, not access
verification; missing metadata is shown as `Not configured`. Verbose mode adds
the sanitized URL, protocol, remote repository name, and verified ancestry.
It does not print raw Git logs or commands. There is no verbosity configuration
key. Repeating `-v` or `--verbose` has no additional effect; `-V` remains version.
Verbose does not change JSON, bare paths, field values, prompt formats, icons,
field lists, version output, or generated completion source.

Status, sync, and publish show delayed progress on stderr. The spinner marks an
active phase. A bar measures completed repositories or steps when a total is
known. Dots’ `none`, `spinner`, `bar`, and `both` preferences apply. The
indicator redraws to the available width as you rotate a phone or resize a
pane. Direct Termux sessions show it below the latest output. The completed heading or result already leaves room for the next
indicator. If git-it starts on a partial line or hands the terminal to a hook
or prompt, it reserves one line to protect any text there. Other terminals show the indicator at the bottom.

In tmux, Python 3 and support for floating panes allow git-it to display
progress without moving the command cursor or adding lines to scrollback.
The command runs quietly if either is unavailable. Outside tmux, git-it
clears the indicator while a Git child can open the controlling terminal for
credentials, signing, or hooks. Progress clears before results and prompts. The spinner uses ASCII when Bash indexes UTF-8 text by byte.

Animation requires both stdout and stderr to be terminals and a nonempty `TERM`
other than `dumb`. It works with default and verbose output. JSON, dry runs,
and redirected output retain static output, even with `--color always`.
`--no-color` and `NO_COLOR` keep the spinner plain; the usual explicit color
override still applies. Use `--no-progress` to disable animation, including when
credential helpers or signing tools need to draw their own terminal interface:

```bash
git-it sync --no-progress
git-it publish --verbose --no-progress
```

The installer and uninstaller also accept `--color auto|always|never` and
`--no-color`, honor `NO_COLOR` in auto mode, and keep redirected output plain.
Their default output shows the prefix and result. Add `-v` or `--verbose` for
per-file actions; dry runs always list intended actions, and modified-file
preservation warnings are always shown:

```bash
bash ./git-it --help --color always
bash ./install.sh --dry-run --color always
bash ./install.sh --verbose
```

Ownership is an exact host/namespace match, not proof of authentication or write
access. No owner is hardcoded. Publication checks the effective push URL, including
`pushurl`, rather than author identity or fetch URL. Local paths are not treated
as owned remote destinations. SSH aliases require an explicit hostAlias mapping.

## Git status for tmux

`git-it mux` needs Git and Python 3. The installer includes the standalone
Python helpers. Use it directly from a checkout, including without Dots.

```sh
git-it mux --plain --width 40
git-it mux -C ./lib --scope parents --json
git-it mux --scope children --depth 2 --timeout-ms 2000 --no-stats
```

The default is one escaped tmux segment. `--plain` removes the styles.
`--width` limits display cells. `--json` returns the full schema-1 snapshot
with `active`, `complete`, `repositories` and `links`. File counts stay local
to each worktree. Changed pointers use `↕`. Stats count unstaged tracked
line changes. The active checkout comes first, followed by verified parents
and changed descendants. Choose `current`, `parents`, `children` or `both`
(default). Depth defaults to eight levels each way, zero limits output to
the active checkout. Limits default to 64 repositories and three seconds.
Outside Git the command succeeds with empty text. Missing children, unsafe
registrations and timeouts give incomplete results and exit 1.

To customize the layout, set `git-it.mux` to a JSON object in the existing
Git configuration file. For example, with an existing configuration directory,

```sh
git config --file "${XDG_CONFIG_HOME:-$HOME/.config}/git-it/config" git-it.mux \
  '{"active":{"layout":["branch","remote","flags","stats"]},"symbols":{"modified":"!"},"styles":{"child":{"fg":"cyan","bold":true}}}'
```

Use `active`, `parent` and `child` layouts with `name`, `host`, `branch`,
`remote-branch`, `divergence`, `remote`, `flags`, `stats` and literal strings.
Set `icon` per role. `overrides` accepts an array of objects with an absolute
outermost `root`, an exact registered `path` such as `lib/a` and optional
`icon`, `layout`, `fg`, `bg` and font attributes. The branch limit defaults
to 24 cells. Set `branch_max_len`, `branch_trim`, `ellipsis`, `hide_clean`,
`swap_divergence`, `divergence_space`, `flags_without_count` and `separator`
to change the compact format. Command options override this file and any
published Dots tmux defaults. `--no-config` uses built-in defaults.

## Recursive local status

```bash
git-it status
git-it -s --short
git-it -C ~/repos/project status --verbose --full-paths
git-it status --outermost --json
```

`status` (also `-s` or `--status`) visits the selected worktree and its
registered submodules parent first. The grouped view shows branch, worktree
state, file counts and cached upstream divergence. Renames and copies retain
both paths. Select `--view default|short|verbose`, or use `--short` or
`-v`. Human info and status abbreviate paths inside your home directory with
`~`. Use `status --full-paths` for literal absolute paths. JSON, single fields
and format strings retain their path values. The report uses local tracking refs
and never fetches, initializes children, or refreshes the index.

The default terminal status view boxes the root worktree state and the numbers
of staged, unstaged, untracked and conflicted paths. A path with both staged
and unstaged changes counts in each column. Unmerged paths count only as
conflicts. Verbose status shows these counts for each available repository.
The info box shows the host, protocol, remote, upstream, owner and path.
Each repository row identifies its branch or detached
commit. The 󱦲 and 󱦳 counters show nonzero ahead and behind counts from local
tracking refs. GitHub submodules use , other submodules use , and a Wiki uses 󱔘.

Adjacent submodules share consecutive rows. The last direct submodule uses
`├` when the Wiki follows and `└` when it ends the tree. A repository displayed
alone starts its box at the left edge. Submodule reports show the
original target repository and its branch above the selected repositories,
including when a filter produces an empty list. Files are grouped by their full
index and worktree state. `git-it -s` selects status and `git-it status -s`
selects the short view.

```bash
git-it submodules --depth 1
git-it submodule editor status
git-it submodules publish plugins/editor --dry-run
git-it wiki status
git-it wiki publish --dry-run
```

A declared project Wiki takes precedence. Otherwise, info and status recognize a sibling checkout named `<worktree>.wiki` whose fetch remote matches the source project’s host and namespace and ends in `<project>.wiki`. Top-level sync and publish include a declared Wiki after its source. For an inferred sibling, select `wiki sync` or `wiki publish` explicitly. Use `--no-wiki` to exclude the companion.

Status JSON has `schema: 1`, `remote_state: "cached"`, ordered `repositories`,
and `complete`. Each repository has its path, branch, status, ahead and behind
counts (null when unavailable), and file records with `path`, `xy`, and
`old_path`. Changes and ordinary file conflicts are reportable results.
Unavailable subtrees produce exit code 1 and the remaining siblings are checked.

## Recursive download sync

`sync` starts at the repository containing the current directory, or `-C DIR`.
`--outermost` explicitly climbs the verified parent chain. Only registered
submodules are traversed; unrelated nested repositories are not scanned.

The root requires an attached branch and one upstream. Fetch and fast-forward
retain local ahead commits and refuse divergence. Children default to the
parent-recorded commit. Use `sync --init` to initialize a missing child. Checkouts may be
detached. Each parent updates before its descendants are discovered.

`sync --remote` selects `submodule.NAME.branch`, falling back to an attached
child's upstream. `branch=.` requires an attached parent. It does not guess a
default branch. Changed parent pointers remain unstaged. Existing local submodule
URL overrides are retained.

Local edits, staged changes, untracked files, operations in progress, unsafe paths
and unavailable commits block the affected subtree. Removing/retyping an existing
submodule or introducing one at an occupied path needs manual Git work. A child
commit needs remote-tracking reachability evidence before checkout leaves it.
Safe siblings continue; incomplete traversal returns nonzero.

## Recursive publish

```bash
git-it publish --dry-run
git-it publish -m 'Update shell configuration'
git-it publish --all --yes -m 'Sync repository tree'
```

Publish previews selections, messages and destinations, then asks once. Unattended
callers need `--yes`. Defaults to staged changes. `--all` explicitly stages tracked
and untracked changes, respecting ignore rules. Existing ahead commits also push.

Without `-m` or `--message`, the commit message is `Sync via <name> on <UTC timestamp>`.
The name comes from `DOTS_PROFILE` when set and nonempty, otherwise from the hostname.

Children publish before parents. Successfully published child pointers are staged
in their parent, without replacing a deliberately staged different pointer.
Failed children block dependent parents; independent siblings continue. Unchanged
third-party dependencies need no ownership; changed dependencies must pass checks.

Publication requires an owned push destination and attached upstream. Put new work
in a detached pinned submodule on its intended branch manually. Multiple push URLs,
custom push refspecs, mirror remotes and push-remote overrides are refused. Only
the selected branch pushes; tags are not automatically pushed. Git's recursive
push check guards submodule availability. Hooks and signing remain enabled. Failed
pushes leave local commits intact.

Neither operation automatically stashes, resets, cleans, rebases or force-pushes.
`--dry-run` makes no network calls, repository writes or locks; unknown remote
state and undiscovered descendants are identified. Publication rechecks snapshots
before mutation. Per-repository `git-it.lock` directories guard concurrent git-it
operations, including linked worktrees. Inspect stale locks before removing them.
Ordinary Git does not honor these locks: avoid competing mutations. Operations
are incremental, not an atomic transaction; completed work remains after failure.

## Development and validation

```bash
python3 -m unittest discover -s tests -v
for file in git-it install.sh uninstall.sh maintenance.sh lib/*.bash; do
    bash -n "$file"
done
shellcheck -x git-it install.sh uninstall.sh maintenance.sh lib/*.bash
mandoc -Tlint git-it.1
python3 tests/benchmark.py --runs 30
git diff --check
```

Tests use disposable repositories, isolated configuration and local bare remotes.
The SSH fixture runs pack commands against local repositories, without contacting
external hosts. Tests and benchmarks do not mutate personal repositories.

The root launcher selectively loads `lib/` modules for CLI/config, inspection,
recursive operations and completions. Inspection avoids loading mutation code.
Icon/path modes do not fetch, scan worktree status or refresh the index.
Benchmarks record warm median/p95 times and Git subprocess counts for file-count
and ancestry scenarios; no cold-start speed claim is made.

## Migration and exit codes

| Old interface | New interface |
| --- | --- |
| `git-it -i` / `--icon` | Preserved |
| `-r`, `-o`, `-H`, `-p` | Repository, owner, host, and protocol shortcuts |
| Legacy URL queries | `-R` or `--https` |
| `gitsub --json` | `git-it path --json` |
| `gitsub -f '%M/%T/%W'` | `git-it path --format '{parent_basename}/{path_outermost}/{cwd_prefix}'` |
| `git-up` | Separate `git-it sync` and `git-it publish` |

No legacy wrappers or short-flag clusters. Exit statuses: `0` complete, preview,
help or cancellation; `1` failed/incomplete; `2` arguments/config; `3` dependency
or context. Operation JSON contains `complete`, `dry_run` and ordered `events`
with `path`, `status`, `detail`. MIT notice: [LICENSE](LICENSE).
