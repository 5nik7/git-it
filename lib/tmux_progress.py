"""Draw progress in a detached floating tmux pane whose lifetime follows its writer."""
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from typing import NamedTuple


class Region(NamedTuple):
    window: str
    left: int
    bottom: int
    width: int
    height: int
    zoomed: bool


class Unavailable(Exception):
    """The server cannot provide floats or the requested pane does not own the stream."""


def tmux_command(exe=None):
    parts = os.environ.get('TMUX', '').rsplit(',', 2)
    pane = os.environ.get('TMUX_PANE', '')
    exe = exe or shutil.which('tmux')
    if (not exe or len(parts) != 3 or not os.path.isabs(parts[0]) or
            not parts[1].isdigit() or not re.fullmatch(r'%[0-9]+', pane)):
        raise ValueError('missing tmux pane identity')
    return [os.path.abspath(exe), '-N', '-S', parts[0]], parts[1], pane


def run(command, *args):
    return subprocess.run([*command, *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          check=True, timeout=1.5, text=True).stdout.rstrip('\n')


def connect_address(name):
    return '\0' + name[1:] if name.startswith('@') else name


def read_pane(name, exe):
    """The server closes this pane on EOF, including when the writer is killed."""
    command, _, pane = tmux_command(exe)
    run(command, 'set-option', '-p', '-t', pane, 'remain-on-exit', 'off')
    with socket.socket(socket.AF_UNIX) as peer:
        peer.connect(connect_address(name))
        peer.sendall(f'{pane} {os.getpid()}\n'.encode())
        while chunk := peer.recv(65536):
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()


class FloatingProgress:
    def __init__(self, stream, rows=2):
        self.stream = stream
        self.rows = rows
        self.pane = self.peer = self.region = None
        self.checked = 0.0
        self.retry_at = 0.0
        self.retry_delay = .1
        self.size = None
        try:
            self.command, self.server, self.source = tmux_command()
        except ValueError:
            self.command = None

    def geometry(self):
        # A nested PTY can inherit both TMUX variables from another pane.
        # Match the actual output device before creating or moving anything.
        args = ['display-message', '-p', '-t', self.source,
                '#{pid}\t#{pane_id}\t#{pane_tty}\t#{window_id}\t#{pane_left}\t#{pane_bottom}\t'
                '#{pane_width}\t#{pane_height}\t#{window_zoomed_flag}\t#{pane_active}\t'
                '#{pane_in_mode}\t#{pane_floating_flag}']
        if self.pane:
            args += [';', 'display-message', '-p', '-t', self.pane,
                     '#{pane_pid} #{window_id} #{pane_left} #{pane_bottom} #{pane_width} #{pane_height}']
        records = run(self.command, *args).splitlines()
        if not records:
            raise ValueError('missing source pane')
        fields = records[0].split('\t')
        if len(fields) != 12 or not re.fullmatch(r'@[0-9]+', fields[3]):
            raise ValueError('missing pane geometry')
        if (fields[:2] != [self.server, self.source] or
                not os.path.samestat(os.fstat(self.stream.fileno()), os.stat(fields[2]))):
            raise Unavailable('progress stream does not belong to the source pane')
        if not fields[-1]:
            raise Unavailable('server does not support floating panes')
        left, bottom, width, height, zoomed, active, mode, floating = map(int, fields[4:])
        if zoomed and not active or mode or floating or height < self.rows + 2 or width < 2:
            return None, False
        region = Region(fields[3], left, bottom, width, height, bool(zoomed))
        positioned = False
        if self.pane:
            actual = records[1].split() if len(records) == 2 else []
            if len(actual) != 6 or actual[0] != self.reader_pid:
                raise ValueError('missing progress reader')
            if actual[1] != self.region.window:
                return None, False
            positioned = actual[2:] == list(map(str, (left, bottom, width, self.rows)))
        return region, positioned

    def open(self, region):
        with ExitStack() as stack:
            if sys.platform.startswith(('linux', 'android')):
                # Abstract sockets disappear when the process exits, even on SIGKILL.
                token = os.urandom(24).hex()
                name = '@dots-progress-' + token
            else:
                root = stack.enter_context(tempfile.TemporaryDirectory(prefix='dots-progress-'))
                token = os.path.basename(root)
                name = os.path.join(root, 'rows')
            listener = stack.enter_context(socket.socket(socket.AF_UNIX))
            listener.bind(connect_address(name))
            listener.listen(1)
            listener.settimeout(1.5)
            options = ['-d', '-B', 'none', '-P', '-F', '#{pane_id} #{pane_pid}', '-t', self.source,
                       '-x', str(region.width), '-y', str(self.rows),
                       '-X', str(region.left), '-Y', str(region.bottom - self.rows + 1)]
            if region.zoomed:
                options.append('-A')
            try:
                owned = run(self.command, 'new-pane', *options, sys.executable, '-I', '-S', '-B',
                            os.path.abspath(__file__), 'read', name, self.command[0]).split()
            except subprocess.CalledProcessError as error:
                if 'unknown command' in error.stderr or 'unknown flag' in error.stderr:
                    raise Unavailable('server does not support floating panes') from error
                raise
            if (len(owned) != 2 or not re.fullmatch(r'%[0-9]+', owned[0]) or
                    owned[0] == self.source or not owned[1].isascii() or not owned[1].isdigit()):
                raise Unavailable('unexpected tmux progress pane')
            with ExitStack() as pending:
                # remain-on-exit may retain a dead float if the reader fails
                # before setting its pane option or connecting to this socket.
                pending.callback(self.discard_unconnected, *owned, token)
                peer, _ = listener.accept()
                pending.callback(peer.close)
                peer.settimeout(1)
                # Check the reader against the exact pane returned by new-pane.
                # Read just the bounded handshake; the receiver sends no other data.
                with peer.makefile('rb') as ack:
                    identity = ack.readline(80).decode('ascii').split()
                if identity != owned:
                    raise Unavailable('unexpected tmux progress reader')
                if hasattr(socket, 'SO_PEERCRED'):
                    credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                  struct.calcsize('3i'))
                    pid, uid, _ = struct.unpack('3i', credentials)
                    if int(identity[1]) != pid or uid != os.getuid():
                        raise Unavailable('unexpected progress socket peer')
                pending.pop_all()
            self.pane, self.reader_pid = owned
            self.peer = peer
            self.region = region

    def run_on_server(self, pane, condition, actions):
        # A server restarted at the same socket may recycle pane IDs.
        owner = '#{&&:#{==:#{pid},' + self.server + '},' + condition + '}'
        run(self.command, 'if-shell', '-F', '-t', pane, owner, actions)

    def discard_unconnected(self, pane, reader_pid, token):
        # A retained dead pane has no pane_pid. Its startup command still
        # contains the unique socket token passed to this reader.
        dead_reader = '#{&&:#{pane_dead},#{m:*' + token + '*,#{pane_start_command}}}'
        reader = '#{||:#{==:#{pane_pid},' + reader_pid + '},' + dead_reader + '}'
        try:
            self.run_on_server(pane, reader, f'kill-pane -t {pane}')
        except (OSError, subprocess.SubprocessError):
            pass

    def move(self, region):
        # Move first to allow growth at the new origin. A final move places
        # a formerly wider pane after shrinking it makes that origin possible.
        move = f'move-pane -t {self.pane} -X {region.left} -Y {region.bottom - self.rows + 1}'
        actions = f'{move} ; resize-pane -t {self.pane} -x {region.width} -y {self.rows} ; {move}'
        self.run_on_server(self.pane, '#{==:#{pane_pid},' + self.reader_pid + '}', actions)
        self.region = region

    def retry(self):
        self.size = None
        self.retry_at = time.monotonic() + self.retry_delay
        self.retry_delay = min(4, self.retry_delay * 2)

    def draw(self, rows, size):
        now = time.monotonic()
        if self.command is None or now < self.retry_at:
            return
        try:
            # SIGWINCH changes the source PTY size. Also check periodically for
            # a moved but equally sized pane, copy mode, or another pane zooming.
            if size != self.size or now - self.checked >= .3:
                self.size, self.checked = size, now
                region, positioned = self.geometry()
                if self.region and (region is None or region.zoomed != self.region.zoomed or
                                    region.window != self.region.window):
                    self.close()
                if region is None:
                    return
                if self.peer is None:
                    self.open(region)
                elif not positioned:
                    try:
                        self.move(region)
                    except subprocess.CalledProcessError:
                        # A resize between geometry() and move() can make a
                        # sampled coordinate invalid. Keep our reader and use
                        # the next fresh rectangle before sending another frame.
                        self.retry()
                        return
            if self.peer is not None:
                # All cursor and erase sequences go to the private pane.
                frame = b'\033[H\033[2J' + b'\033[2;1H'.join(rows) + b'\033[H'
                self.peer.sendall(frame)
                self.retry_delay = .1
        except Unavailable:
            self.close()
            self.command = None
        except (OSError, ValueError, subprocess.SubprocessError):
            # A busy server, a transient layout or a disconnected reader can
            # recover. Keep the source untouched and bound the retry rate.
            self.close()
            self.retry()

    def close(self):
        if self.peer is None:
            return
        peer, self.peer = self.peer, None
        self.region = None
        try:
            # The reader exits on EOF. No kill-pane can target a replacement.
            peer.shutdown(socket.SHUT_WR)
            peer.recv(1)
            deadline = time.monotonic() + .4
            while time.monotonic() < deadline:
                pid = run(self.command, 'display-message', '-p', '-t', self.pane, '#{pane_pid}')
                if pid != self.reader_pid:
                    break
                time.sleep(.01)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            peer.close()
            self.pane = None


def stream(count):
    meter = FloatingProgress(sys.stderr, count)
    try:
        while first := sys.stdin.buffer.readline():
            rows = [first]
            if count == 2:
                second = sys.stdin.buffer.readline()
                if not second:
                    break
                rows.append(second)
            if meter.command is not None:
                try:
                    size = os.get_terminal_size(2)
                except OSError:
                    meter.close()
                    meter.command = None
                    continue
                meter.draw([row.removesuffix(b'\n') for row in rows], size)
    finally:
        meter.close()


if __name__ == '__main__':
    try:
        if len(sys.argv) == 4 and sys.argv[1] == 'read':
            read_pane(sys.argv[2], sys.argv[3])
        elif sys.argv[1:] in (['stream'], ['stream', '--rows', '2']):
            stream(2)
        elif sys.argv[1:] == ['stream', '--rows', '1']:
            stream(1)
        else:
            sys.exit(2)
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt):
        pass
