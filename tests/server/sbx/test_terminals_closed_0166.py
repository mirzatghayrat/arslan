"""v0.1.66 (the user's "Close it", the cloud audit's finding on c711d95f): a sandboxed command reaches no terminal except
one it opened itself.

The commands profile's base used to allow read and data writes on `/dev/ptmx` and `/dev/ttysN`, `pseudo-tty`, and ioctl
on all three. So a command with no card could read another terminal's input (a password at a prompt), write escape
sequences into it, and change its settings (`stty -f`). The base now leaves them out for commands
(`default_deny_profile(terminals=False)`), and denies them by the exact operations too: a wildcard `file-write*` deny
doesn't override an explicit `file-write-data` allow (#666, measured again here), and reads are broad.

#1067 closed every pty, at a cost: Python's `pty` and `expect` failed in the sandbox. The follow-up restores them without
reopening another terminal: `/dev/ptmx` is open, and `/dev/ttysN` only under the `com.apple.sandbox.pty` extension,
which seatbelt grants the process that made that pty (Codex's base policy does the same). Measured: a pty the command
opens works; another terminal, and a pty another sandboxed command holds, stay closed. Other terminals' metadata stays
readable (`ls -l /dev`). `script` and `tmux` fail in the sandbox for other reasons (no terminal on stdin; tmux's
socket). A command's `/dev/tty` is no terminal at all: each starts in a new session (`start_new_session`).

Every kernel case uses a pty pair the test opens itself, and puts its settings back."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import termios
from pathlib import Path

import pytest

from server.services import command_sandbox, sandbox_profile, terminal_exec

TTYS = '(regex #"^/dev/ttys[0-9]+$")'
PTMX = '(literal "/dev/ptmx")'
BSD = '(regex #"^/dev/(pty|tty)[p-w][0-9a-f]$")'
OPS = "file-read* file-read-data file-write* file-write-data file-ioctl"
EXACT = f"(deny {OPS} {TTYS} {BSD})"                       # another terminal, by the exact operations
META = f"(allow file-read-metadata {TTYS} {BSD})"           # stat only
PTMX_OPEN = f"(allow {OPS} {PTMX})"
OWN = f'(allow {OPS} (require-all {TTYS} (extension "com.apple.sandbox.pty")))'
#: The terminal lines of every commands profile, in order.
LINES = [EXACT, META, PTMX_OPEN, OWN]


def _terminal_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if TTYS in line or PTMX in line or BSD in line]


def _commands(folder: Path, *, terminals: bool = False) -> str:
    """The commands profile; `terminals=True` is the base as it was before v0.1.66 (the control)."""
    real = sandbox_profile.default_deny_profile
    if terminals:
        command_sandbox.default_deny_profile = lambda *a, **kw: real(*a, **{**kw, "terminals": True})
    try:
        return command_sandbox.commands_profile(folder, temp=folder, cache=folder, offline=True, bound_ports=[])
    finally:
        command_sandbox.default_deny_profile = real


# ── the profile's text (every CI job) ───────────────────────────────────────────────────────────────────────────

def test_the_commands_profile_opens_only_its_own_ptys(tmp_path):
    text, before = _commands(tmp_path), _commands(tmp_path, terminals=True)
    assert "(allow file-read* file-write-data" in before and TTYS in before and EXACT not in before   # the control
    assert _terminal_lines(text) == LINES and "(allow pseudo-tty)" in text and "(deny pseudo-tty)" not in text
    assert [line.strip() for line in text.splitlines() if "(allow file-ioctl" in line] == [
        '(allow file-ioctl (literal "/dev/tty"))']


@pytest.fixture
def modes(monkeypatch, tmp_path):
    """A scratch HOME with a work folder, an allowed folder, a plugin root holding one plugin, and a stand-in system
    folder (as tests/server/sbx/test_s4b0's), so each way a commands profile is built can be built here."""
    home = (tmp_path / "home").resolve()
    for name in ("ws/sub", "allowed", "temp", "data", "plugins/a"):
        (home / name).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "data"))
    monkeypatch.setattr(command_sandbox, "PLUGIN_FOLDER", home / "plugins")
    system = tmp_path.resolve() / "zz-system"
    system.mkdir()
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", (system,))
    return home


def _hook(home: Path) -> str:
    """A plugin hook's profile, as `plugin_hook_runner` builds it."""
    from server.services import plugin_hook_runner
    argv = plugin_hook_runner._prefix(home / "temp", home / "ws", home / "plugins" / "a", [])
    path = command_sandbox.profile_path(argv)
    try:
        return path.read_text()
    finally:
        command_sandbox.remove_profile(path)


#: Every way a commands profile is built: act mode offline and online, plan mode, under the git_config grant, a
#: sub-session's (its commander's walk root), with an allowed folder, and a plugin hook's.
MODES = {
    "offline": lambda h: command_sandbox.commands_profile(h / "ws", temp=h / "temp", offline=True, bound_ports=[]),
    "online": lambda h: command_sandbox.commands_profile(h / "ws", temp=h / "temp", proxy_port=41000, bound_ports=[],
                                                         system_proxies=[]),
    "plan mode": lambda h: command_sandbox.commands_profile(h / "ws", temp=h / "temp", offline=True, bound_ports=[],
                                                            read_only=True),
    "git_config": lambda h: command_sandbox.commands_profile(h / "ws", temp=h / "temp", offline=True, bound_ports=[],
                                                             git_config_ok=True),
    "sub-session": lambda h: command_sandbox.commands_profile(h / "ws" / "sub", temp=h / "temp", offline=True,
                                                              bound_ports=[], walk_root=h / "ws"),
    "allowed folder": lambda h: command_sandbox.commands_profile(h / "ws", temp=h / "temp", offline=True,
                                                                 bound_ports=[], allowed=[h / "allowed"]),
    "plugin hook": _hook,
}


@pytest.mark.parametrize("mode", list(MODES))
def test_every_commands_profile_opens_no_terminal(modes, mode):
    """#1067 round 1: every commands mode, hooks included, has the same terminal lines: another terminal denied by
    the exact operations, its own ptys under the extension."""
    text = MODES[mode](modes)
    assert _terminal_lines(text) == LINES and "(deny pseudo-tty)" not in text
    assert [line.strip() for line in text.splitlines() if "(allow file-ioctl" in line] == [
        '(allow file-ioctl (literal "/dev/tty"))']


async def test_a_hook_starts_in_a_session_of_its_own(monkeypatch, tmp_path):
    """#1067 round 1: a plugin hook has no controlling terminal either (`start_new_session`, not a process group,
    which keeps the server's)."""
    from server.services import plugin_hook_runner
    seen = {}

    async def spawn(*argv, **kw):
        seen.update(kw)
        raise OSError("not started")
    monkeypatch.setattr(plugin_hook_runner.asyncio, "create_subprocess_exec", spawn)
    await plugin_hook_runner._execute("PreToolUse", ["true"], {}, cwd=tmp_path, env={}, key=0, limit=1)
    assert seen["start_new_session"] is True and "process_group" not in seen


def test_gits_view_runs_with_no_terminal_in_a_session_of_its_own(monkeypatch, tmp_path):
    """#1067 round 1 (on main before it): git_read's `config --list --includes` (the push card's readers; #1266 moved
    them from git_config_guard) runs in a profile with no terminal, so an include naming /dev/ttysN reads none, and
    with no controlling terminal."""
    from server.services import git_read
    seen = []

    def popen(argv, **kw):
        seen.append((argv, kw))
        raise OSError("not started")
    monkeypatch.setattr(git_read.subprocess, "Popen", popen)
    (tmp_path / ".git").mkdir()
    git_read._each([tmp_path / ".git"], ("config", "--list", "--includes"))
    [(argv, kw)] = seen
    assert kw["start_new_session"] is True
    assert _terminal_lines(argv[2]) == LINES


def test_the_other_presets_keep_their_own_close():
    """The generated-Python and MCP presets close the ptys after the base already (#666): their base is unchanged."""
    assert "terminals" not in Path(sandbox_profile.__file__).with_name("code_sandbox.py").read_text()
    assert "terminals" not in Path(sandbox_profile.__file__).with_name("capability_sandbox.py").read_text()


async def test_a_command_starts_in_a_session_of_its_own(monkeypatch, tmp_path):
    """Why `/dev/tty` is no terminal for a command, even when Arslan was started from one (measured on macOS 27.2.1:
    "Device not configured", in the sandbox and out): it has no controlling terminal."""
    seen = {}

    async def spawn(*argv, **kw):
        seen.update(kw)
        raise RuntimeError("not started")
    monkeypatch.setattr(terminal_exec.asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(RuntimeError):
        await terminal_exec._execute("true", prefix=[], cwd=tmp_path, env={}, temp_key=0, timeout_s=5, offline=False,
                                     closed=[], mode="off", hold_run_later=False)
    assert seen["start_new_session"] is True


def _explained(stderr: str, *, ok: bool = False, stdout: str = "", **kw) -> dict:
    return terminal_exec.explain({"ok": ok, "exit_code": 0 if ok else 1, "stdout": stdout, "stderr": stderr,
                                  "cwd": "/w", "sandbox": "workspace"}, cwd=Path("/w"), closed=[], mode="workspace",
                                 timed_out=False, command="x", **kw)


@pytest.mark.parametrize("stderr", [
    "/bin/sh: /dev/ttys003: Operation not permitted",                                    # sh, coreutils
    "head: /dev/ttyp3: Operation not permitted",                                         # a BSD pty
    "PermissionError: [Errno 1] Operation not permitted: '/dev/ttys003'",                # Python
    "Error: EPERM: operation not permitted, open '/dev/ttys003'",                         # Node
])
def test_the_note_names_another_terminal_refused(stderr):
    for read_only in (False, True):
        assert command_sandbox.TERMINAL_NOTE in _explained(stderr, read_only=read_only)["note"], stderr     # plan: then
    assert _explained(stderr)["note"].endswith(command_sandbox.TERMINAL_NOTE)          # its note after the others


@pytest.mark.parametrize("stdout, stderr, ok", [
    ("pty.c:12: rc = openpty(&m, &s);", "", True),                       # a search that prints one
    ("", "x: see /dev/ttys003", False),                                  # named, not refused
    ("/dev/ttys003: Operation not permitted", "", False),                # on stdout
    ("", "warning: /dev/ttys003: Operation not permitted", True),        # the run succeeded
    ("raise OSError('out of pty devices')", "", True),                   # printing CPython's pty.py
    ("", "The system has no more ptys.", True),                          # printing expect's words, exit 0
    ("", "find: /private/var/db/zz: Permission denied", False),          # a failing find /
    ("", "ls: /dev/zz-other: Operation not permitted", False),           # a failing ls -l /dev
])
def test_no_note_without_another_terminal_refused(stdout, stderr, ok):
    """#1067 rounds 1 and 2: a mention of a pty, stdout, a run that succeeded, a tool's words, or another device's
    refusal is not another terminal refused."""
    assert command_sandbox.TERMINAL_NOTE not in str(_explained(stderr, ok=ok, stdout=stdout).get("note"))


def test_with_another_terminal_refused_the_note_offers_no_way_out():
    """#1072 review item 5: in act mode the sandbox's own note offers `outside_sandbox: true` for other refusals, and
    not when another terminal was refused (reaching one is what stays closed)."""
    terminal = _explained("/bin/sh: /dev/ttys003: Operation not permitted")["note"]
    other = _explained("touch: /etc/zz: Operation not permitted")["note"]
    assert "outside_sandbox" in other and "outside_sandbox" not in terminal
    assert terminal.endswith(command_sandbox.TERMINAL_NOTE)


def test_npms_refusal_reads_as_the_sandboxs():
    """`npm error code EPERM` (the errno text is only in npm's log) gets the sandbox's note."""
    result = {"ok": False, "exit_code": 1, "stdout": "", "sandbox": "workspace",
              "stderr": "npm error code EPERM\nnpm error syscall mkdir\nnpm error path /w/node_modules"}
    assert command_sandbox.stopped_by_sandbox(result)
    assert not command_sandbox.stopped_by_sandbox({**result, "stderr": "npm error code ERESOLVE"})


# ── the kernel (macOS with seatbelt only) ───────────────────────────────────────────────────────────────────────

SEATBELT = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()
macos = pytest.mark.skipif(sys.platform != "darwin" or not SEATBELT, reason="macOS with seatbelt only")


def _sandboxed(profile: str, command: str, folder: Path) -> subprocess.CompletedProcess:
    path = folder.parent / f"{folder.name}.sb"
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), "/bin/sh", "-c", command], cwd=folder,
                          env={**os.environ, "TMPDIR": str(folder)}, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=10)


@pytest.fixture
def terminal(tmp_path):
    """A pty pair of the test's own: (master, the slave's path, slave fd), its settings put back afterwards."""
    master, slave = os.openpty()
    os.set_blocking(master, False)
    saved = termios.tcgetattr(slave)
    yield master, os.ttyname(slave), slave
    try:
        termios.tcsetattr(slave, termios.TCSANOW, saved)
    except termios.error:           # revoked: the control's session that took it as its terminal has ended
        pass
    os.close(master)
    os.close(slave)


def _drain(master: int) -> bytes:
    try:
        return os.read(master, 4096)
    except BlockingIOError:
        return b""


def _effect(effect: str, master: int, name: str, slave: int, profile: str, folder: Path) -> bool:
    """Whether the effect reached the test's terminal."""
    if effect == "read":
        os.write(master, b"zz-secret\n")                      # what the user would type at a prompt
        _drain(master)
        return "zz-secret" in _sandboxed(profile, f"head -c 9 < {name}", folder).stdout
    if effect == "write":
        _drain(master)
        _sandboxed(profile, f"printf 'zz\\033]52;c;eno=\\007' > {name}", folder)     # an OSC 52 clipboard write
        return b"zz" in _drain(master)
    echo = termios.tcgetattr(slave)[3] & termios.ECHO
    _sandboxed(profile, f"stty -f {name} {'-echo' if echo else 'echo'}", folder)
    return (termios.tcgetattr(slave)[3] & termios.ECHO) != echo


@pytest.mark.macos
@macos
@pytest.mark.parametrize("effect", ["read", "write", "stty"])
def test_no_other_terminal_is_read_written_or_set(tmp_path, terminal, effect):
    master, name, slave = terminal
    assert _effect(effect, master, name, slave, _commands(tmp_path, terminals=True), tmp_path)   # before v0.1.66
    assert not _effect(effect, master, name, slave, _commands(tmp_path), tmp_path)


@pytest.mark.macos
@macos
def test_a_deny_must_name_the_exact_operation_an_allow_names(tmp_path, terminal):
    """The rule for every profile (#666, and again here): after the base's `allow file-read* file-write-data` on the
    ptys, a wildcard `deny file-write*` still lets a write through; naming `file-write-data` holds it."""
    master, name, slave = terminal
    before = _commands(tmp_path, terminals=True)
    wildcard = before + f"(deny file-read* file-write* file-ioctl {PTMX} {TTYS})\n"
    assert _effect("write", master, name, slave, wildcard, tmp_path)
    assert not _effect("write", master, name, slave, before + EXACT + "\n", tmp_path)


#: Tools that open a pty of their own: (the command, what shows it worked). `script` and `tmux` fail in the sandbox for
#: other reasons (no terminal on stdin; tmux's socket).
TOOLS = {"pty.spawn": ("python3 -c \"import pty; pty.spawn(['echo', 'zz-ran'])\"", "zz-ran"),
         "openpty": ("python3 -c \"import os, pty; m, s = pty.openpty(); os.write(s, b'zz-ran'); "
                     "print(os.read(m, 6).decode())\"", "zz-ran"),
         "expect": ("expect -c 'spawn echo zz-ran; expect eof'", "zz-ran")}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("tool", list(TOOLS))
def test_a_pty_the_command_opens_itself_works(tmp_path, tool):
    """The follow-up to #1067: a pty the command opens is its own. Without the extension line (the control: #1067's
    rule) it fails, so that line is what lets it."""
    command, worked = TOOLS[tool]
    if shutil.which(command.split()[0]) is None:
        pytest.skip(f"{tool} isn't installed")
    now = _sandboxed(_commands(tmp_path), command, tmp_path)
    without = _sandboxed(_commands(tmp_path).replace(OWN, ""), command, tmp_path)
    assert worked in now.stdout.replace("echo zz-ran", ""), now.stderr
    assert worked not in without.stdout.replace("echo zz-ran", "")


@pytest.mark.macos
@macos
def test_a_pty_another_sandboxed_command_holds_stays_closed(tmp_path):
    """The extension is the pty's creator's: a second sandboxed command can't read or write a pty the first one
    opened and still holds."""
    import time
    profile = tmp_path.parent / f"{tmp_path.name}-holder.sb"
    profile.write_text(_commands(tmp_path))
    holder = subprocess.Popen(
        ["/usr/bin/sandbox-exec", "-f", str(profile), "/usr/bin/python3", "-c",
         "import os, pty, select, time\nm, s = pty.openpty()\nopen('name', 'w').write(os.ttyname(s))\n"
         "got, end = b'', time.time() + 5\nwhile time.time() < end:\n"
         "    if select.select([m], [], [], 0.2)[0]: got += os.read(m, 100)\nopen('got', 'wb').write(got)\n"],
        cwd=tmp_path, env={**os.environ, "TMPDIR": str(tmp_path)}, start_new_session=True, stdin=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if (tmp_path / "name").exists() and (tmp_path / "name").read_text():
                break
            time.sleep(0.1)
        name = (tmp_path / "name").read_text()
        # #1072 review, MUST 1: the second command holds a pty of its own while it tries the holder's.
        other = _sandboxed(_commands(tmp_path), f"{sys.executable} -c \"import os, pty; m, s = pty.openpty(); "
                           f"fd = os.open('{name}', os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); os.write(fd, b'zz-cross')\"",
                           tmp_path)
        holder.wait(timeout=15)
    finally:
        if holder.poll() is None:
            holder.kill()
    # round 2: the refusal names the holder's pty (os.open's PermissionError names the path; openpty's wouldn't)
    assert other.returncode != 0 and "Operation not permitted" in other.stderr and name in other.stderr
    assert (tmp_path / "got").read_bytes() == b""


@pytest.mark.macos
@macos
@pytest.mark.parametrize("effect", ["read", "write", "stty", "O_EVTONLY"])
def test_holding_a_pty_of_its_own_opens_no_other_terminal(tmp_path, terminal, effect):
    """#1072 audit, P1 case 1: the extension a process holds for the pty it opened is scoped to that pty, not to the
    class. Holding one, the same process still can't read, write or set the test's other terminal."""
    import sys as _sys
    master, name, slave = terminal
    os.write(master, b"zz-secret\n")
    _drain(master)
    echo = termios.tcgetattr(slave)[3] & termios.ECHO
    act = {"read": f"print(os.read(os.open({name!r}, os.O_RDONLY | flags), 9))",
           "write": f"os.write(os.open({name!r}, os.O_WRONLY | flags), b'zz-w')",
           "stty": f"fd = os.open({name!r}, os.O_RDONLY | flags); a = termios.tcgetattr(fd); a[3] ^= termios.ECHO; "
                   f"termios.tcsetattr(fd, termios.TCSANOW, a)",
           # #1072 review item 4: an event-only open (metadata to seatbelt?) that XNU might leave readable
           "O_EVTONLY": f"print(os.read(os.open({name!r}, getattr(os, 'O_EVTONLY', 0x8000) | flags), 9))"}[effect]
    code = ("import os, pty, termios\nflags = os.O_NOCTTY | os.O_NONBLOCK\nm, s = pty.openpty()\n"
            "assert os.ttyname(s) != " + repr(name) + "\n" + act + "\n")
    path = tmp_path.parent / f"{tmp_path.name}-own.sb"

    def under(profile: str) -> subprocess.CompletedProcess:
        path.write_text(profile)
        return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), _sys.executable, "-c", code], cwd=tmp_path,
                              env={**os.environ, "TMPDIR": str(tmp_path)}, capture_output=True, text=True, timeout=15,
                              stdin=subprocess.DEVNULL, start_new_session=True)
    result = under(_commands(tmp_path))
    assert result.returncode != 0 and "Operation not permitted" in result.stderr and name in result.stderr, \
        result.stderr                                         # round 2: the test's pty, not its own openpty
    assert "zz-secret" not in result.stdout and b"zz-w" not in _drain(master)
    assert (termios.tcgetattr(slave)[3] & termios.ECHO) == echo
    control = under(_commands(tmp_path, terminals=True))           # the base with its ptys open reaches it
    assert control.returncode == 0, control.stderr


@pytest.mark.macos
@macos
def test_a_pty_number_reused_by_another_terminal_stays_closed(tmp_path):
    """#1072 audit, P1 case 2: a sandboxed process opens and closes a pty and keeps running; the test opens new ptys
    outside until it gets that number again; the sandboxed process can't open it (a long-running process, L6's, is
    where this would matter)."""
    import sys as _sys
    import time
    path = tmp_path.parent / f"{tmp_path.name}-reuse.sb"
    path.write_text(_commands(tmp_path))
    code = ("import os, pty, time\nm, s = pty.openpty()\nopen('name', 'w').write(os.ttyname(s))\nos.close(m)\n"
            "os.close(s)\nend = time.time() + 20\nwhile not os.path.exists('go') and time.time() < end:\n"
            "    time.sleep(0.05)\ntry:\n    fd = os.open(open('name').read(), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)\n"
            "    os.write(fd, b'zz-reuse')\n    open('res', 'w').write('opened')\nexcept OSError as e:\n"
            "    open('res', 'w').write(str(e.errno))\n")
    child = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(path), _sys.executable, "-c", code], cwd=tmp_path,
                             env={**os.environ, "TMPDIR": str(tmp_path)}, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pairs, reused = [], None
    try:
        for _ in range(100):
            if (tmp_path / "name").exists() and (tmp_path / "name").read_text():
                break
            time.sleep(0.05)
        name = (tmp_path / "name").read_text()
        for _ in range(64):                                    # new ptys outside, until the number comes back
            pair = os.openpty()
            pairs.append(pair)
            if os.ttyname(pair[1]) == name:
                reused = pair
                break
        # macOS hands out the lowest free number (the macOS job counts a skip as a failure, so this asserts it).
        assert reused is not None, f"{name} wasn't handed out again in 64 tries"
        os.set_blocking(reused[0], False)
        (tmp_path / "go").write_text("1")
        child.wait(timeout=30)
        time.sleep(0.1)
        assert (tmp_path / "res").read_text() == "1" and b"zz-reuse" not in _drain(reused[0])     # EPERM
    finally:
        if child.poll() is None:
            child.kill()
        for master, slave in pairs:
            os.close(master)
            os.close(slave)


@pytest.mark.macos
@macos
def test_another_terminals_metadata_reads_and_its_content_doesnt(tmp_path, terminal):
    """`ls -l /dev` and `stat` see another terminal (no flood of refusals, and no terminal note); its content stays
    closed."""
    master, name, _slave = terminal
    os.write(master, b"zz-secret\n")
    profile = _commands(tmp_path)
    stat = _sandboxed(profile, f"stat -f %Su {name}", tmp_path)
    listing = _sandboxed(profile, "ls -l /dev > /dev/null", tmp_path)
    read = _sandboxed(profile, f"head -c 9 < {name}", tmp_path)
    assert stat.returncode == 0 and "ttys" not in listing.stderr
    assert read.returncode != 0 and "zz-secret" not in read.stdout


@pytest.mark.macos
@macos
def test_a_readable_tty_doesnt_become_the_commands_terminal(tmp_path, terminal):
    """#1067 round 1: XNU makes a tty the controlling terminal of a session leader that opens it without O_NOCTTY.
    Outside the sandbox that happens (the control: `/dev/tty` then reaches it). Under the commands profile, with a
    read-only allow on the test's own pty standing in for a readable tty-like device (a serial port, /dev/console), the
    open succeeds and `/dev/tty` still reaches nothing: a readable device can't become a command's terminal."""
    import time
    master, name, _slave = terminal
    profile = tmp_path / "ctty.sb"
    profile.write_text(_commands(tmp_path) + f'(allow file-read* file-read-data (literal "{name}"))\n')

    def opened_then_wrote(prefix: list[str]) -> tuple[str, bytes, str]:
        (tmp_path / "rc").unlink(missing_ok=True)
        (tmp_path / "err").unlink(missing_ok=True)
        child = subprocess.Popen([*prefix, "/bin/sh", "-c", f'exec 3<"{name}"; printf zz >/dev/tty; o=$?; exec 3<&-; '
                                  f'echo "$o" > "{tmp_path}/rc"'], cwd=tmp_path, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=(tmp_path / "err").open("w"))
        end, got = time.monotonic() + 5, b""
        while time.monotonic() < end and child.poll() is None:    # never blocks: a stopped child is killed below
            got += _drain(master)
            time.sleep(0.05)
        if child.poll() is None:
            child.kill()
        child.wait()
        rc = (tmp_path / "rc").read_text().strip() if (tmp_path / "rc").exists() else "-"
        return rc, got + _drain(master), (tmp_path / "err").read_text()
    # #1067 round 2: the sandboxed half first (the control's end revokes the pty), its stderr kept: ENXIO, not EPERM.
    rc, got, err = opened_then_wrote(["/usr/bin/sandbox-exec", "-f", str(profile)])
    assert (rc, got) == ("1", b"") and "Device not configured" in err, err
    os.write(_slave, b"zz-alive")                         # the pty still carries data, so the control below means it
    time.sleep(0.1)
    assert b"zz-alive" in _drain(master)
    assert opened_then_wrote([])[:2] == ("0", b"zz")                                # the control: it became one


#: Consuming a pty token handed in from outside, then writing to that terminal (the named residual below).
CONSUME = ("import ctypes, os, sys\nlib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)\n"
           "lib.sandbox_extension_consume.restype = ctypes.c_int64\n"
           "lib.sandbox_extension_consume.argtypes = [ctypes.c_char_p]\n"
           "token = os.environ.get('ZZ_TOKEN', '')\n"
           "if token:\n    print('consumed' if lib.sandbox_extension_consume(token.encode()) >= 0 else 'refused')\n"
           "os.write(os.open(sys.argv[1], os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK), b'zz-handed')\n")


@pytest.mark.macos
@macos
def test_the_named_residual_a_token_minted_outside_opens_that_terminal(tmp_path, terminal):
    """THE NAMED RESIDUAL (the user's decision of 2026-12-02, "own ptys only"; SECURITY.md): a pty token minted by a
    process outside any profile (here the test itself) and handed in is consumed, and opens that terminal. This pins
    today's behaviour: if macOS stops honouring a handed-in token, this fails and the residual can be dropped from
    SECURITY.md. No Arslan run mints one (#1079: every floor denies issuing the pty class; the commands profile has no
    issue allow). The control: with no token the same command can't open it."""
    import ctypes
    import time
    master, name, _slave = terminal
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    lib.sandbox_extension_issue_file.restype = ctypes.c_void_p
    lib.sandbox_extension_issue_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    raw = lib.sandbox_extension_issue_file(b"com.apple.sandbox.pty", name.encode(), 0)
    assert raw, "the test, outside any profile, couldn't mint a token"
    token = ctypes.string_at(raw).decode()
    path = tmp_path.parent / f"{tmp_path.name}.sb"
    path.write_text(_commands(tmp_path))

    def run(handed: str) -> subprocess.CompletedProcess:
        return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), sys.executable, "-c", CONSUME, name],
                              cwd=tmp_path, env={**os.environ, "TMPDIR": str(tmp_path), "ZZ_TOKEN": handed},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
                              start_new_session=True)
    _drain(master)
    control = run("")
    assert "Operation not permitted" in control.stderr and name in control.stderr, control.stderr
    assert b"zz-handed" not in _drain(master)
    handed = run(token)
    assert handed.returncode == 0 and "consumed" in handed.stdout, handed.stderr
    time.sleep(0.05)
    assert b"zz-handed" in _drain(master)
