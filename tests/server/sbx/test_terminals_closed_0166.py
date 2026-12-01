"""v0.1.66 (the user's "Close it", the cloud audit's finding on c711d95f): a sandboxed command reaches no terminal except
one it was given.

The commands profile's base used to allow read and data writes on `/dev/ptmx` and `/dev/ttysN`, `pseudo-tty`, and ioctl
on all three. So a command with no card could read another terminal's input (a password at a prompt), write escape
sequences into it, and change its settings (`stty -f`). The base now leaves them out for commands
(`default_deny_profile(terminals=False)`), and denies them by the exact operations too: a wildcard `file-write*` deny
doesn't override an explicit `file-write-data` allow (#666, measured again here), and reads are broad.

The cost, accepted by the user: nothing in the sandbox gets a pty of its own (Python's `pty`, `expect`); a path rule
can't tell a new pty from the user's open terminal. `script` and `tmux` already failed in the sandbox. A command's
`/dev/tty` is no terminal at all: each starts in a new session (`start_new_session`), so it has none to open.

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
EXACT = f"(deny file-read* file-read-data file-write* file-write-data file-ioctl {PTMX} {TTYS} {BSD})"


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

def test_the_commands_profile_opens_no_pty(tmp_path):
    text, before = _commands(tmp_path), _commands(tmp_path, terminals=True)
    assert TTYS in before and "(allow pseudo-tty)" in before                      # the control
    assert "(allow pseudo-tty)" not in text and "(deny pseudo-tty)" in text
    assert [line.strip() for line in text.splitlines() if TTYS in line or PTMX in line or BSD in line] == [EXACT]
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
    """#1067 round 1: every commands mode, hooks included, has the one exact-operation deny and no pty allow."""
    text = MODES[mode](modes)
    assert "(allow pseudo-tty)" not in text and "(deny pseudo-tty)" in text
    assert [line.strip() for line in text.splitlines() if TTYS in line or PTMX in line or BSD in line] == [EXACT]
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
    """#1067 round 1 (on main before it): git_config_guard's `config --list --includes` runs in a profile with no
    terminal, so an include naming /dev/ttysN reads none, and with no controlling terminal."""
    from server.services import git_config_guard
    seen = []

    def popen(argv, **kw):
        seen.append((argv, kw))
        raise OSError("not started")
    monkeypatch.setattr(git_config_guard.subprocess, "Popen", popen)
    (tmp_path / ".git").mkdir()
    git_config_guard._each([tmp_path / ".git"], ("config", "--list", "--includes"))
    [(argv, kw)] = seen
    assert kw["start_new_session"] is True
    assert EXACT in argv[2] and TTYS + ")" not in argv[2].replace(EXACT, "")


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


def test_the_note_names_the_terminal_and_where_it_can_run():
    def explained(stderr, ok=False, **kw):
        return terminal_exec.explain({"ok": ok, "exit_code": 0 if ok else 1, "stdout": "", "stderr": stderr,
                                      "cwd": "/w", "sandbox": "workspace"}, cwd=Path("/w"), closed=[],
                                     mode="workspace", timed_out=False, command="x", **kw)
    for stderr, ok in (("OSError: out of pty devices", False), ("/bin/sh: /dev/ttys003: Operation not permitted", False),
                       ("head: /dev/ttyp3: Operation not permitted", False),
                       ("The system has no more ptys.  Ask your system administrator to create more.", True)):
        note = explained(stderr, ok)["note"]                    # expect says so and exits 0
        assert note.endswith(command_sandbox.TERMINAL_NOTE + command_sandbox.TERMINAL_OUTSIDE), stderr
        planned = explained(stderr, ok, read_only=True)["note"]
        assert command_sandbox.TERMINAL_NOTE in planned and command_sandbox.TERMINAL_OUTSIDE not in planned
    assert "note" not in explained("", True) and command_sandbox.TERMINAL_NOTE not in str(explained("x: nope"))
    # #1067 round 1: a mention of a pty isn't a refusal: a search that prints one, a device named without EPERM, or a
    # device EPERM line on stdout.
    for stdout, stderr, ok in (("pty.c:12: rc = openpty(&m, &s);", "", True), ("", "x: see /dev/ttys003", False),
                               ("/dev/ttys003: Operation not permitted", "", False),
                               ("", "warning: /dev/ttys003: Operation not permitted", True)):     # it succeeded
        result = terminal_exec.explain({"ok": ok, "exit_code": 0 if ok else 1, "stdout": stdout, "stderr": stderr,
                                        "cwd": "/w", "sandbox": "workspace"}, cwd=Path("/w"), closed=[],
                                       mode="workspace", timed_out=False, command="grep -rn openpty .")
        assert command_sandbox.TERMINAL_NOTE not in str(result.get("note")), (stdout, stderr)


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


#: Tools that open a pty of their own: (the command, what shows it worked). `script` and `tmux` already failed in the
#: sandbox (no terminal on stdin; tmux's socket), so they aren't a cost of this change.
TOOLS = {"pty.spawn": ("python3 -c \"import pty; pty.spawn(['echo', 'zz-ran'])\"", "zz-ran"),
         "expect": ("expect -c 'spawn echo zz-ran; expect eof'", "zz-ran")}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("tool", list(TOOLS))
def test_a_tool_that_opens_a_pty_no_longer_runs_in_the_sandbox(tmp_path, tool):
    command, worked = TOOLS[tool]
    if shutil.which(command.split()[0]) is None:
        pytest.skip(f"{tool} isn't installed")
    before = _sandboxed(_commands(tmp_path, terminals=True), command, tmp_path)
    after = _sandboxed(_commands(tmp_path), command, tmp_path)
    assert worked in before.stdout, before.stderr
    assert worked not in after.stdout.replace("echo zz-ran", "")
    assert command_sandbox.pty_refused({"sandbox": "workspace", "stdout": after.stdout, "stderr": after.stderr})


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

    def opened_then_wrote(prefix: list[str]) -> tuple[str, bytes]:
        (tmp_path / "rc").unlink(missing_ok=True)
        child = subprocess.Popen([*prefix, "/bin/sh", "-c", f'exec 3<"{name}"; printf zz >/dev/tty; o=$?; exec 3<&-; '
                                  f'echo "$o" > "{tmp_path}/rc"'], cwd=tmp_path, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end, got = time.monotonic() + 5, b""
        while time.monotonic() < end and child.poll() is None:    # never blocks: a stopped child is killed below
            got += _drain(master)
            time.sleep(0.05)
        if child.poll() is None:
            child.kill()
        child.wait()
        return (tmp_path / "rc").read_text().strip() if (tmp_path / "rc").exists() else "-", got + _drain(master)
    assert opened_then_wrote([]) == ("0", b"zz")                                    # the control: it became one
    assert opened_then_wrote(["/usr/bin/sandbox-exec", "-f", str(profile)]) == ("1", b"")
