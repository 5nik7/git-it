"""Standalone presentation and lazy Dots integration, with test-owned inputs."""
import fcntl
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import termios
import time
import unittest

import test_git_it as fixtures


def styled_lines(output):
    """Pair each visible character with its active SGR for span-level assertions."""
    active = ""
    rows = []
    for line in output.splitlines():
        parts = re.split(r"\x1b\[([0-9;]*)m", line)
        styles = []
        for i, part in enumerate(parts):
            if i % 2:
                active = "" if part in ("", "0") else part
            else:
                styles.extend([active] * len(part))
        rows.append(("".join(parts[::2]), styles))
    return rows


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.GitItTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.repo = self.fixture.repo("presentation")
        self.env = {key: value for key, value in self.fixture.env.items()
                    if not key.startswith("DOTS") and key != "NO_COLOR"}
        self.dots = self.fixture.base / "dots"
        self.theme = self.fixture.base / "state/dots/current/theme"
        self.theme.mkdir(parents=True)
        self.lib = self.dots / "lib/dots"
        self.lib.mkdir(parents=True)
        self.env.update(DOTS=str(self.dots), XDG_STATE_HOME=str(self.fixture.base / "state"),
                        TERM="xterm-256color")
        self.prefs = self.fixture.base / "prefs"
        self.probes = self.fixture.base / "probes"
        self.env.update(TEST_PREFS=str(self.prefs), TEST_PROBES=str(self.probes))
        (self.lib / "profile_config.py").write_text(
            "import os, pathlib, sys\n"
            "assert sys.argv[1:] == ['__settings']\n"
            "with open(os.environ['TEST_PROBES'], 'a') as log: log.write('probe\\n')\n"
            "print(pathlib.Path(os.environ['TEST_PREFS']).read_text(), end='')\n")
        self.prefs.write_text("__help.color.option\t38;5;123\tstyle\n"
                              "__color.git_guide\t38;5;238\tstyle\n"
                              "__cli.progress\tboth\tliteral\n"
                              "__format.label_width\t14\tformatting\n"
                              "__format.indent\t3\tformatting\n"
                              "__icon.git.status.untracked\t?\tstyle\n")
        (self.theme / "git-styles.tsv").write_text(
            "dots-git-styles\t1\nuntracked\t38;5;165\nmodified\t1;48;5;236;38;5;166\n")
        (self.theme / "file-styles.tsv").write_text(
            "dots-file-styles\t1\ntype\tfile\t39\t-\ntype\tdir\t38;5;118\t-\n"
            "suffix\t.xyz\t38;5;177\tfold\n")

    def cli(self, *args, **kwargs):
        return self.fixture.cli(self.repo, *args, env=self.env, **kwargs)

    def test_optional_profile_and_styles_loaded_once_per_human_invocation(self):
        self.assertIn("\x1b[38;5;123m--host", self.cli("--help", "--color=always").stdout)
        self.assertEqual(self.probes.read_text(), "probe\n")
        self.env["DOTS_ICONS"] = "always"
        (self.repo / "demo.XYZ").touch()
        output = self.cli("status", "--color=always").stdout
        self.assertIn("\x1b[38;5;165m? untracked (1)", output)
        self.assertIn("\x1b[38;5;177m", output)
        self.assertEqual(self.probes.read_text(), "probe\nprobe\n")
        self.prefs.write_text("__git.view\tverbose\tliteral\n__format.label_width\t14\tformatting\n"
                              "__format.indent\t3\tformatting\n")
        self.assertRegex(self.cli("status").stdout, r"(?m)^│ Untracked +1 +│$")

    def test_default_scalar_and_structured_routes_skip_dots(self):
        (self.repo / "example.xyz").touch()
        for args in (("-R",), ("-H",), ("--format", "{repo}"), ("--get", "root"),
                     ("--list-fields",), ("-i",), ("path",), ("--version",),
                     ("--completion", "bash"), ("status", "--json"), ("--json",)):
            with self.subTest(args=args):
                output = self.cli("--color=always", *args)
                self.assertNotIn("\x1b", output.stdout)
                self.assertFalse(self.probes.exists())
        for args in (("path", "-C", str(self.fixture.base)), ("--completion", "unknown")):
            with self.subTest(args=args):
                self.assertNotEqual(self.cli("--color=always", *args, ok=False).returncode, 0)
                self.assertFalse(self.probes.exists())

    def test_home_paths_in_human_info_and_status(self):
        home = self.fixture.repo("user home")
        child = self.fixture.sub(home, self.repo, "child")
        env = dict(self.env, HOME=str(home) + "/", COLUMNS="200")

        def child_cli(*args):
            return self.fixture.cli(child, *args, env=env).stdout

        info = child_cli("info", "-v")
        self.assertRegex(info, r"(?m)^│ Root +~/child +│$")
        self.assertRegex(info, r"(?m)^│ Parent +~ +│$")
        self.assertRegex(info, r"(?m)^│ Outermost +~ +│$")
        (child / "new file").touch()
        status = child_cli("status", "-v")
        self.assertRegex(status, r"(?m)^│ Untracked +1 +│$")
        self.assertIn("\n└ new file\n", status)
        full = child_cli("status", "-v", "--full-paths")
        self.assertIn(str(child / "new file"), full)
        self.assertIn(str(child), full.splitlines()[1])
        self.assertEqual(child_cli("--get", "root"), str(child) + "\n")
        self.assertEqual(child_cli("--format", "{root}"), str(child) + "\n")
        self.assertEqual(child_cli("path"), str(child) + "\n")
        self.assertEqual(json.loads(child_cli("status", "--json"))["repositories"][0]["path"], str(child))

        sibling = self.fixture.repo("user home-more")
        self.assertIn(str(sibling), self.fixture.cli(sibling, "info", env=env).stdout)

    def test_missing_dots_and_invalid_published_style_fall_back(self):
        self.env["DOTS"] = str(self.fixture.base / "missing")
        self.assertIn("\x1b[33m--host", self.cli("--help", "--color=always").stdout)
        (self.repo / "demo.xyz").touch()
        (self.theme / 'git-styles.tsv').write_text(
            "dots-git-styles\t1\nuntracked\t42\nadded\t\x1b]8;example\n")
        output = self.cli("status", "--color=always").stdout
        self.assertNotIn("\x1b]8", output)
        self.assertNotIn("\x1b[42m", output)
        self.assertIn("\x1b[95m", output)
        self.assertFalse(self.probes.exists())

    def test_colored_tree_distinguishes_repository_guides_file_edges_and_names(self):
        self.env.update(DOTS_MENU_CAPTURE="1", DOTS_ICONS="never", COLUMNS="200")
        self.fixture.sub(self.repo, self.fixture.repo("module-source"), "module")
        folder = self.repo / "nested"
        folder.mkdir()
        mixed = folder / "mixed.xyz"
        mixed.write_text("committed\n")
        self.fixture.git(self.repo, "add", "nested/mixed.xyz")
        self.fixture.git(self.repo, "commit", "-m", "Track mixed-state file")
        mixed.write_text("staged\n")
        self.fixture.git(self.repo, "add", "nested/mixed.xyz")
        mixed.write_text("unstaged\n")
        for name in ("new-a.xyz", "new-b.xyz"):
            (folder / name).touch()

        rendered = self.cli("status", "--color=always").stdout
        rows = dict(styled_lines(rendered))
        # Compare the same terminal view with all SGR removed. Icons are off
        # throughout, so these box and tree glyphs belong to the layout.
        self.assertEqual(self.cli("status", "--no-color").stdout,
                         re.sub(r"\x1b\[[0-9;]*m", "", rendered))
        guide = "38;5;238"
        for corner in ("│┌", "│└"):
            edge, = (line for line in rows if line.startswith(corner))
            self.assertEqual(set(rows[edge]), {guide}, edge)
        detail, = (line for line in rows if line.startswith("││ Status "))
        self.assertEqual([rows[detail][i] for i in (0, 1, -1)], [guide] * 3)
        self.assertEqual(rows[detail][detail.index("modified")], "1;48;5;236;38;5;166")
        self.assertEqual([line.split()[1:3] for line in rows if line.startswith("││ ")],
                         [["Status", "modified"], ["Staged", "1"], ["Unstaged", "1"],
                          ["Untracked", "2"], ["Conflicts", "0"]])
        info = dict(styled_lines(self.cli("info", "--color=always").stdout))
        self.assertTrue(any(line.startswith("││ Host ") for line in info))
        self.assertTrue(any(line.startswith("││ Root ") for line in info))
        self.assertFalse(any(line.startswith("││ Status ") for line in info))
        child, = (line for line in rows if line.startswith("└ module "))
        self.assertEqual(rows[child][0], guide)
        self.assertEqual(rows["│ untracked (2)"][0], guide)
        self.assertEqual(rows["│ staged modified + unstaged modified (1)"][-1], "1;48;5;236;38;5;166")

        for prefix, name, shade in (("│ └ ", "mixed.xyz", "38;5;166"),
                                    ("│ ├ ", "new-a.xyz", "38;5;165"),
                                    ("│ └ ", "new-b.xyz", "38;5;165")):
            row = prefix + "nested/" + name
            colors = rows[row]
            self.assertEqual((colors[0], colors[2]), (guide, shade), row)
            self.assertEqual(set(colors[len(prefix):-len(name)]), {"38;5;118"}, row)
            self.assertEqual(set(colors[-len(name):]), {"38;5;177"}, row)

        short = dict(styled_lines(self.cli("status", "--short", "--color=always").stdout))
        for row, shade in (("│ ├ [MM] nested/mixed.xyz", "38;5;166"),
                           ("│ ├ [??] nested/new-a.xyz", "38;5;165"),
                           ("│ └ [??] nested/new-b.xyz", "38;5;165")):
            self.assertEqual((short[row][0], short[row][2]), (guide, shade), row)
            self.assertEqual(short[row][-1], "38;5;177", row)

    def test_tree_fallback_without_dots(self):
        self.env.update(DOTS=str(self.fixture.base / "absent-dots"),
                        XDG_STATE_HOME=str(self.fixture.base / "empty-state"),
                        DOTS_MENU_CAPTURE="1", DOTS_ICONS="never")
        (self.repo / "new").touch()
        rows = dict(styled_lines(self.cli("status", "--color=always").stdout))
        colors = rows["└ new"]
        self.assertEqual(colors[0], "95")
        edge, = (line for line in rows if line.startswith("┌"))
        self.assertEqual(set(rows[edge]), {"90"})

    def test_status_wraps_with_sibling_guides_at_terminal_width(self):
        names = ["a" * 150 + ".xyz", "z" * 150 + ".xyz"]
        for name in names:
            (self.repo / name).touch()
        for width in (40, 80, 120):
            with self.subTest(width=width):
                self.env.update(DOTS_MENU_CAPTURE="1", DOTS_ICONS="never", COLUMNS=str(width))
                rows = styled_lines(self.cli("status", "--color=always").stdout)
                self.assertTrue(all(len(line) <= width for line, _ in rows))
                for name, edge, continuation in zip(names, ("├ ", "└ "), ("│ ", "  ")):
                    start = next(i for i, (line, _) in enumerate(rows) if line.startswith(edge + name[0]))
                    shown = rows[start][0][len(edge):]
                    self.assertLess(len(shown), len(name))
                    i = start
                    while len(shown) < len(name):
                        i += 1
                        line, colors = rows[i]
                        self.assertTrue(line.startswith(continuation), line)
                        if continuation.startswith("│"):
                            self.assertEqual(colors[0], "38;5;165", line)
                        shown += line[len(continuation):]
                    self.assertEqual(shown, name)

    def test_scoped_publish_uses_real_terminal_width_without_columns(self):
        _, bare, _ = self.fixture.remote_repo("seed")
        child = self.fixture.sub(self.repo, bare, "child")
        self.fixture.owned_remote(child, bare)
        (child / "staged").touch()
        self.fixture.git(child, "add", "staged")
        env = dict(self.env, DOTS_ICONS="never", NO_COLOR="1")
        env.pop("COLUMNS", None)
        for width in (40, 80, 120):
            with self.subTest(width=width):
                master, slave = pty.openpty()
                try:
                    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, width, 0, 0))
                    result = subprocess.run(
                        [str(fixtures.CLI), "--config", str(self.fixture.config), "-C", str(self.repo),
                         "submodule", "child", "publish", "--dry-run", "-m", "x" * 140],
                        stdout=slave, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, timeout=40)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    output = bytearray()
                    while select.select([master], [], [], 0)[0]:
                        output.extend(os.read(master, 4096))
                finally:
                    os.close(master)
                    os.close(slave)
                rows = output.decode().splitlines()
                self.assertEqual(rows[:3], ["", "presentation main", "Publish"])
                self.assertEqual(max(map(len, rows)), width)
                self.assertIn("  └ staged", rows)

    def test_operation_plans_wrap_inside_their_boxes(self):
        _, bare, repo = self.fixture.remote_repo("operation")
        self.fixture.owned_remote(repo, bare)
        (repo / "new").touch()
        self.fixture.git(repo, "add", "new")
        message = "x" * 55 + "雪\tend"
        for width in (40, 80, 120):
            self.env.update(DOTS_MENU_CAPTURE="1", DOTS_ICONS="never", COLUMNS=str(width))
            rows = self.fixture.cli(repo, "publish", "--dry-run", "-m", message, env=self.env).stdout.splitlines()
            self.assertEqual(rows[:2], ["", "Publish"])
            self.assertIn("Preview", rows)
            self.assertIn("  └ new", rows)
            fields = [r for r in rows if r.startswith("  │")]
            self.assertTrue(all(r.endswith("│") for r in fields))
            for key in ("Root", "Mode", "Preview", "Branch", "Push to", "Target", "Message", "Note"):
                self.assertTrue(any(r.startswith("  │ " + key + " ") for r in fields), key)
            start = next(i for i, row in enumerate(fields) if row.startswith("  │ Message "))
            value_rows = fields[start:]
            joined = value_rows[0][12:-2].strip()
            for r in value_rows[1:]:
                if not r.startswith("  │          "):
                    break
                joined += r[12:-2].strip()
            self.assertEqual(joined, message.replace("\t", r"\x09"))
            self.assertTrue(all(sum(2 if c == "雪" else 1 for c in r) <= width for r in rows))

    def test_terminal_progress_modes_and_streams(self):
        # Give the renderer separate ttys, so its stderr and the permanent
        # stdout report can be checked independently.
        script = ('source "$1/lib/core.bash"; source "$1/lib/progress.bash"; '
                  'JSON=0; COLOR=auto; colors; glyph=⠋; saved_locale=${LC_ALL-}; '
                  'progress_start "Reading repositories" 1 4; sleep 0.55; '
                  'progress_stop; [[ ${LC_ALL-} == "$saved_locale" && $NO_COLOR == 1 ]] || exit 1; '
                  'printf "Finished %d\\n" "${#glyph}"')
        self.env.update(COLUMNS="40", NO_COLOR="1", DOTS_ICONS="always")
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        cases = (("both", None, False), ("bar", None, False), ("spinner", None, False),
                 ("none", None, False), ("both", "C", False), ("both", None, True))
        for mode, locale, generic in cases:
            with self.subTest(mode=mode, locale=locale, generic=generic):
                env = dict(self.env, DOTS_PROGRESS=mode)
                if locale: env["LC_ALL"] = locale
                if generic:
                    for name in ("TERMUX__PREFIX", "PREFIX", "TERMUX_VERSION"):
                        env.pop(name, None)
                # setup supplies a real slave TTY, without any controlling terminal.
                out, stdout = pty.openpty()
                err, stderr = pty.openpty()
                try:
                    result = subprocess.run(["bash", "-uc", script, "bash", str(fixtures.PROJECT)],
                                            env=env,
                                            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, timeout=8)
                    self.assertEqual(result.returncode, 0)
                    # Keep slaves open and read only bytes known to be available.
                    def receive(fd):
                        data = b""
                        while select.select([fd], [], [], 0)[0]:
                            data += os.read(fd, 8192)
                        return data.decode("utf-8")
                    stdout_text, stderr_text = receive(out), receive(err)
                    self.assertRegex(stdout_text.strip(), r"^Finished [13]$")
                    multibyte = stdout_text.strip() == "Finished 1"
                    if mode == "none":
                        self.assertEqual(stderr_text, "")
                    else:
                        if generic:
                            self.assertTrue(stderr_text.startswith("\x1bD\x1b[A\x1b7"))
                        frames = fixtures.progress_frames(stderr_text.encode())
                        self.assertTrue(frames, stderr_text)
                        for frame in frames:
                            self.assertIn(b"1/4 25%", frame)
                            self.assertEqual(b"[" in frame, mode != "spinner")
                            spinners = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if multibyte else "|/-\\"
                            self.assertEqual(frame.decode()[0] in spinners, mode != "bar")
                            if not multibyte: self.assertTrue(frame.isascii(), frame)
                        self.assertNotRegex(stderr_text, r"\x1b\[[0-9;]*m")
                        self.assertTrue(stderr_text.endswith("\x1b8" if generic else "\r\x1b[A\x1b[9999M"))
                finally:
                    for fd in (out, stdout, err, stderr):
                        os.close(fd)

    @unittest.skipUnless(shutil.which("tmux"), "private tmux required for screen history")
    def test_resizing_a_live_footer_preserves_output_and_wrap_mode(self):
        for wrap in ("on", "off"):
            with self.subTest(wrap=wrap):
                self.resize_footer(wrap)

    def resize_footer(self, wrap):
        root = self.fixture.base / wrap
        root.mkdir()
        tmux = ["tmux", "-S", str(root / "socket"), "-f", os.devnull]
        env = dict(self.env, HOME=str(root), TMUX_TMPDIR=str(root), TERM="xterm-256color",
                   DOTS_PROGRESS="both", DOTS_ICONS="never", NO_COLOR="1", COLUMNS="999")
        env.pop("TMUX", None)

        def run(*args, check=True):
            return subprocess.run([*tmux, *args], env=env, check=check, timeout=5,
                                  capture_output=True, text=True).stdout

        def screen():
            return run("capture-pane", "-p", "-S", "-", "-t", "fixture").splitlines()

        def live():
            for entry in run("list-panes", "-t", "fixture", "-F", "#{pane_id} #{pane_floating_flag}").splitlines():
                target, _, floating = entry.partition(" ")
                if floating == "1":
                    return run("capture-pane", "-p", "-t", target, check=False).splitlines()
            return []

        def wait(check):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if check(): return
                time.sleep(.02)
            panes = run("list-panes", "-t", "fixture", "-F", "#{pane_id} #{pane_width}x#{pane_height} #{pane_left},#{pane_top} #{pane_active}")
            self.fail(f"Source {screen()!r}, floating pane {live()!r}, geometry {panes}")

        script = '''
source "$1/lib/core.bash"
source "$1/lib/progress.bash"
JSON=0 COLOR=auto
colors
[[ $3 != off ]] || printf '\\033[?7l'
for ((i=0;i<$4;i++)); do printf 'Keep %02d\\n' "$i"; done
printf 'Report'
[[ $3 == off ]] || printf '\\n'
# Hold the old size across a real pane resize to make stale geometry deterministic.
fixture_root=$2
stty() {
    local size
    size=$(command stty "$@") || return
    if [[ -f $fixture_root/arm && ! -f $fixture_root/measured ]]; then
        : > "$fixture_root/measured"
        while [[ ! -f $fixture_root/release ]]; do sleep .01; done
    elif [[ -f $fixture_root/measured && ! -f $fixture_root/refresh ]]; then
        : > "$fixture_root/painted"
        while [[ ! -f $fixture_root/refresh ]]; do sleep .01; done
    fi
    printf '%s\\n' "$size"
}
printf -v path 'Repository %0120d' 0
progress_start "$path" 1 4
while [[ ! -f $2/finish ]]; do sleep .01; done
progress_stop
if [[ $3 == off ]]; then printf ' complete\\n'; else printf 'Complete\\n'; fi
sleep 6
'''
        count = 35 if wrap == "on" else 2
        kept = [f"Keep {i:02}" for i in range(count)] + ["Report"]
        try:
            run("new-session", "-d", "-s", "fixture", "-x", "40", "-y", "32",
                "bash", "--noprofile", "--norc", "-uc", script, "bash",
                str(fixtures.PROJECT), str(root), wrap, str(count))
            caps = run("list-commands", "new-pane", check=False)
            if "-X x-position" not in caps or "-Y y-position" not in caps:
                self.skipTest("tmux floating panes unavailable")

            def ready(width):
                rows = live()
                return (len(rows) == 1 and len(rows[0]) == width - 1
                        and rows[0].endswith("1/4 25%")
                        and [r for r in screen() if r] == kept)
            wait(lambda: ready(40))
            run("resize-window", "-t", "fixture", "-x", "132", "-y", "15")
            wait(lambda: ready(132))
            (root / "arm").touch()
            wait(lambda: (root / "measured").exists())
            run("resize-window", "-t", "fixture", "-x", "32", "-y", "40")
            (root / "release").touch()
            wait(lambda: (root / "painted").exists())
            stale = [line for line in screen() if line]
            self.assertEqual(stale, kept)
            (root / "refresh").touch()
            wait(lambda: ready(32))
            run("set-option", "-g", "status", "off")
            for w, h in ((40, 24), (120, 24), (40, 24), (120, 9), (80, 18), (40, 22), (80, 18)):
                run("resize-window", "-t", "fixture", "-x", str(w), "-y", str(h))
                with self.subTest(width=w, height=h):
                    wait(lambda: ready(w))
            (root / "finish").touch()
            final = kept + ["Complete"] if wrap == "on" else kept[:-1] + ["Report complete"]
            wait(lambda: final[-1] in screen())
            rows = screen()
            while rows and not rows[-1]: rows.pop()
            self.assertEqual(rows, final)
            self.assertEqual(live(), [])
            self.assertEqual(run("display-message", "-p", "-t", "fixture", "#{wrap_flag}").strip(),
                             "1" if wrap == "on" else "0")
        finally:
            for marker in ("release", "refresh", "finish"):
                (root / marker).touch()
            run("kill-server", check=False)
