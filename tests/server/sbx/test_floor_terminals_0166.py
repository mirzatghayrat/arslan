"""v0.1.66 (the user's decision of 2026-12-02, "same rule as launchctl"): a command let out of the sandbox with no click
on its own card (Full access's yes, a stored grant, the sandbox setting off) reaches no other terminal; a pty it opens
is its own. A run the user clicked out is unchanged.

The outside floor is allow-default, so before this such a run read and wrote another terminal, and `stty -f` took it as
its own terminal and revoked it when it exited (measured on macOS 27.2.1). Now, under `minimal_profile`'s no-click
condition (the same as launchctl's), another terminal's /dev/ttysN and the BSD ptys are denied by their exact
operations, their metadata stays readable, and /dev/ttysN opens only under the `com.apple.sandbox.pty` extension, which
seatbelt grants for the pty the command opened.

Every kernel case uses a pty pair the test opens itself; opens use O_NOCTTY | O_NONBLOCK, so no case blocks or adopts
the terminal."""
from __future__ import annotations

import os
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from server.services import command_sandbox

OPS = "file-read* file-read-data file-write* file-write-data file-ioctl file-revoke"
ISSUE = '(deny file-issue-extension generic-issue-extension (extension-class "com.apple.sandbox.pty"))'
TTYS = '(regex #"^/dev/ttys[0-9]+$")'
BSD = '(regex #"^/dev/(pty|tty)[p-w][0-9a-f]$")'
LINES = [f"(deny {OPS} {TTYS} {BSD})", f"(allow file-read-metadata {TTYS} {BSD})",
         f'(allow {OPS} (require-all {TTYS} (extension "com.apple.sandbox.pty")))']


def _terminal_lines(text: str) -> list[str]:
    """The rules on terminals. v0.1.69: not the offline floor's rule on every other device, which names them only to
    leave them out."""
    return [line.strip() for line in text.splitlines() if (TTYS in line or BSD in line)
            and '(subpath "/dev") (require-not' not in line]


def _floor(how: str, folder: Path, *, offline: bool = True) -> str:
    """The outside floor for a run let out by `how`."""
    return {"clicked": lambda: command_sandbox.minimal_profile(offline=offline),
            "full access, no click": lambda: command_sandbox.minimal_profile(offline=offline, no_launchctl=True),
            "a stored grant, no click": lambda: command_sandbox.minimal_profile(offline=offline, run_later_in=folder),
            }[how]()


# ── the profile's text (every CI job) ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["full access, no click", "a stored grant, no click"])
def test_a_run_let_out_with_no_click_reaches_no_other_terminal(tmp_path, how):
    text = _floor(how, tmp_path)
    assert _terminal_lines(text) == LINES and ISSUE in text           # nor can it mint the extension (#1079 review)


def test_a_clicked_run_keeps_the_terminals_but_cant_mint_either(tmp_path):
    """#1079 review round 2: a token minted on a click would reach later runs nobody clicked."""
    text = _floor("clicked", tmp_path)
    assert _terminal_lines(text) == [] and ISSUE in text


def test_only_the_pty_class_is_denied(tmp_path):
    """Frameworks issue other classes to hand a file to an app (`open`, Quick Look, Shortcuts): those stay open."""
    for how in ("clicked", "full access, no click", "a stored grant, no click"):
        issue = [line for line in _floor(how, tmp_path).splitlines() if "issue-extension" in line]
        assert issue == [ISSUE], how


def _probe(monkeypatch, outcomes):
    """`_pty_issue_ops` with sandbox-exec answering from `outcomes`: {"", "generic", "file"} → an exit code, or an
    exception to raise; a list is used up in order. Returns the calls made."""
    import subprocess as sp
    monkeypatch.setattr(command_sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(command_sandbox, "_SANDBOX_EXEC", sys.executable)
    monkeypatch.setattr(command_sandbox, "_pty_issue", None)
    calls = []

    def run(argv, **kw):
        line = argv[2]
        key = "generic" if "generic-issue-extension" in line else "file" if "file-issue-extension" in line else ""
        calls.append(key)
        got = outcomes[key]
        got = got.pop(0) if isinstance(got, list) else got
        if isinstance(got, BaseException):
            raise got
        return sp.CompletedProcess(argv, got)
    monkeypatch.setattr(command_sandbox.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("outcomes, expected", [
    ({"": 0, "generic": 0, "file": 0}, "file-issue-extension generic-issue-extension"),
    ({"": 0, "generic": 65, "file": 0}, "file-issue-extension"),
    ({"": 0, "generic": 65, "file": 65}, ""),
    ({"": 71, "generic": 65, "file": 65}, "file-issue-extension generic-issue-extension"),
    ({"": 0, "generic": 1, "file": 0}, "file-issue-extension"),
], ids=["both compile", "only the file form", "neither (an unknown filter)", "seatbelt won't start (71)",
        "a compile failure with another exit"])
def test_the_floor_that_ships_is_one_this_macos_compiled(monkeypatch, outcomes, expected):
    """#1079 audit P1: not confirmed back to macOS 11. The generic form, else the file form alone, else no issue deny
    (minting stays open there, SECURITY.md) rather than a floor that fails every outside run. Only sandbox-exec's
    compile error (exit 65) downgrades."""
    _probe(monkeypatch, outcomes)
    assert command_sandbox._pty_issue_ops() == expected


@pytest.mark.parametrize("trouble", ["timeout", "oserror", "apply failed (71)", "a signal"])
def test_a_probe_that_cant_tell_keeps_both_and_probes_again(monkeypatch, trouble):
    """The probe-timeout follow-up: a timeout, an OSError or an exit other than 65 is not a compile failure. That run
    keeps both operations and nothing is cached, so the next floor probes again (here: and downgrades for real)."""
    import subprocess as sp
    first = {"timeout": sp.TimeoutExpired("sandbox-exec", 10), "oserror": OSError("busy"), "apply failed (71)": 71,
             "a signal": -9}[trouble]
    calls = _probe(monkeypatch, {"": 0, "generic": [first, 65], "file": 0})
    assert command_sandbox._pty_issue_ops() == "file-issue-extension generic-issue-extension"
    assert command_sandbox._pty_issue is None
    assert command_sandbox._pty_issue_ops() == "file-issue-extension"
    assert calls.count("generic") == 2


def test_a_downgrade_leaves_one_log_line_naming_the_form(monkeypatch, caplog):
    import logging
    _probe(monkeypatch, {"": 0, "generic": 65, "file": 65})
    with caplog.at_level(logging.WARNING, logger=command_sandbox.__name__):
        command_sandbox._pty_issue_ops()
        command_sandbox._pty_issue_ops()                     # cached: no second line
    lines = [r.getMessage() for r in caplog.records if "pty issue deny" in r.getMessage()]
    assert lines == ["the outside floor's pty issue deny on this macOS: neither form compiles; pty minting stays open"]
    caplog.clear()
    _probe(monkeypatch, {"": 0, "generic": 0, "file": 0})
    with caplog.at_level(logging.WARNING, logger=command_sandbox.__name__):
        command_sandbox._pty_issue_ops()
    assert not [r for r in caplog.records if "pty issue deny" in r.getMessage()]      # both forms: nothing to say


def test_with_no_form_compiled_the_floor_has_no_issue_line(tmp_path, monkeypatch):
    monkeypatch.setattr(command_sandbox, "_pty_issue", "")
    for how in ("clicked", "full access, no click", "a stored grant, no click"):
        text = _floor(how, tmp_path)
        assert "issue-extension" not in text and "extension-class" not in text, how


def test_it_comes_with_the_launchctl_deny(tmp_path):
    """The same condition as launchctl's (the user's "same rule"): online, wherever one is in the floor, so is the
    other. v0.1.69: with the network off launchctl never starts, the clicked run included; its terminals stay open."""
    launchctl = '(deny process-exec (literal "/bin/launchctl")'
    for how in ("clicked", "full access, no click", "a stored grant, no click"):
        online = _floor(how, tmp_path, offline=False)
        assert (launchctl in online) == bool(_terminal_lines(online)) == (how != "clicked"), how
        offline = _floor(how, tmp_path)
        assert launchctl in offline and _terminal_lines(offline) == _terminal_lines(online), how


# ── the kernel (macOS with seatbelt only) ───────────────────────────────────────────────────────────────────────

SEATBELT = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()
macos = pytest.mark.skipif(sys.platform != "darwin" or not SEATBELT, reason="macOS with seatbelt only")


@pytest.fixture
def terminal():
    """A pty pair of the test's own: (master, the slave's path, slave fd), its settings put back afterwards."""
    master, slave = os.openpty()
    os.set_blocking(master, False)
    saved = termios.tcgetattr(slave)
    yield master, os.ttyname(slave), slave
    try:
        termios.tcsetattr(slave, termios.TCSANOW, saved)
    except termios.error:
        pass
    os.close(master)
    os.close(slave)


def _drain(master: int) -> bytes:
    try:
        return os.read(master, 4096)
    except BlockingIOError:
        return b""


def _floored(profile: str, code: str, folder: Path) -> subprocess.CompletedProcess:
    path = folder / "floor.sb"
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), sys.executable, "-c", code], cwd=folder,
                          capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, start_new_session=True)


def _attempt(effect: str, terminal, profile: str, folder: Path) -> tuple[bool, str]:
    """Whether `effect` on the test's terminal got through under `profile`, and the run's stderr."""
    master, name, slave = terminal
    flags = "os.O_NOCTTY | os.O_NONBLOCK"
    if effect == "read":
        os.write(master, b"zz-secret\n")
        time.sleep(0.05)
        _drain(master)
        run = _floored(profile, f"import os; print(os.read(os.open({name!r}, os.O_RDONLY | {flags}), 9))", folder)
        return "zz-secret" in run.stdout, run.stderr
    if effect == "write":
        _drain(master)
        run = _floored(profile, f"import os; os.write(os.open({name!r}, os.O_WRONLY | {flags}), b'zz-w')", folder)
        time.sleep(0.05)
        return b"zz-w" in _drain(master), run.stderr
    if effect == "revoke":                    # #1079 review: revoke() on a tty hangs that terminal up
        # the message is the kernel's errno text, so "Operation not permitted" below means EPERM
        run = _floored(profile, f"import ctypes, os, sys; lib = ctypes.CDLL(None, use_errno=True); "
                                f"r = lib.revoke({name.encode()!r}); "
                                f"sys.exit(0 if r == 0 else '{name}: ' + os.strerror(ctypes.get_errno()))", folder)
        return run.returncode == 0, run.stderr
    echo = termios.tcgetattr(slave)[3] & termios.ECHO
    run = _floored(profile, f"import os, termios; fd = os.open({name!r}, os.O_RDONLY | {flags}); a = termios.tcgetattr(fd); "
                            f"a[3] ^= termios.ECHO; termios.tcsetattr(fd, termios.TCSANOW, a)", folder)
    try:
        changed = (termios.tcgetattr(slave)[3] & termios.ECHO) != echo
    except termios.error:
        changed = True
    return changed, run.stderr


EFFECTS = ["read", "write", "stty", "revoke"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("effect", EFFECTS)
@pytest.mark.parametrize("how", ["full access, no click", "a stored grant, no click"])
def test_with_no_click_no_other_terminal(tmp_path, terminal, effect, how):
    """Refused by the kernel (EPERM, naming the test's terminal), not failed for another reason."""
    reached, stderr = _attempt(effect, terminal, _floor(how, tmp_path), tmp_path)
    assert not reached and "Operation not permitted" in stderr and terminal[1] in stderr, stderr


@pytest.mark.macos
@macos
@pytest.mark.parametrize("effect", EFFECTS)
def test_control_a_click_is_unchanged(tmp_path, terminal, effect):
    assert _attempt(effect, terminal, _floor("clicked", tmp_path), tmp_path)[0]


#: Minting the pty extension from inside (`sandbox_extension_issue_file` / `_generic`), consuming it, then opening the
#: test's terminal: what the review's MUST 1 measured working on the no-click floor before the issue deny.
MINT = ("import ctypes, os, sys\nlib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)\n"
        "lib.sandbox_extension_issue_file.restype = ctypes.c_void_p\n"
        "lib.sandbox_extension_issue_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]\n"
        "lib.sandbox_extension_issue_generic.restype = ctypes.c_void_p\n"
        "lib.sandbox_extension_issue_generic.argtypes = [ctypes.c_char_p, ctypes.c_uint32]\n"
        "lib.sandbox_extension_consume.argtypes = [ctypes.c_char_p]\n"
        "name = sys.argv[1]\n"
        "for raw in (lib.sandbox_extension_issue_file(b'com.apple.sandbox.pty', name.encode(), 0),\n"
        "            lib.sandbox_extension_issue_generic(b'com.apple.sandbox.pty', 0)):\n"
        "    if raw:\n"
        "        print('issued')\n"
        "        lib.sandbox_extension_consume(ctypes.string_at(raw))\n"
        "os.write(os.open(name, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK), b'zz-mint')\n")


def _mint(profile: str, name: str, folder: Path) -> subprocess.CompletedProcess:
    path = folder / "mint.sb"
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), sys.executable, "-c", MINT, name], cwd=folder,
                          capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, start_new_session=True)


@pytest.mark.macos
@macos
def test_with_no_click_it_cant_mint_the_extension(tmp_path, terminal):
    master, name, _slave = terminal
    _drain(master)
    minted = _mint(_floor("full access, no click", tmp_path), name, tmp_path)
    assert "issued" not in minted.stdout and "Operation not permitted" in minted.stderr and name in minted.stderr
    assert b"zz-mint" not in _drain(master)
    clicked = _mint(_floor("clicked", tmp_path), name, tmp_path)             # #1079 round 2: nor does a clicked run
    assert "issued" not in clicked.stdout, clicked.stdout
    control = _attempt("write", terminal, _floor("clicked", tmp_path), tmp_path)   # but it still opens it directly
    assert control[0], control


@pytest.mark.macos
@macos
def test_the_commands_profile_cant_mint_it_either(tmp_path, terminal):
    """Measured rather than read: the deny-default commands profile has no issue allow."""
    master, name, _slave = terminal
    profile = command_sandbox.commands_profile(tmp_path, temp=tmp_path, cache=tmp_path, offline=True, bound_ports=[])
    minted = _mint(profile, name, tmp_path)
    assert "issued" not in minted.stdout and "Operation not permitted" in minted.stderr and name in minted.stderr
    assert b"zz-mint" not in _drain(master)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("how", ["full access, no click", "a stored grant, no click"])
def test_with_no_click_a_pty_it_opens_is_its_own(tmp_path, how):
    """The stored-grant floor too (its positive control)."""
    code = "import os, pty; m, s = pty.openpty(); os.write(s, b'zz-own'); print(os.read(m, 6).decode())"
    result = _floored(_floor(how, tmp_path), code, tmp_path)
    assert result.returncode == 0 and "zz-own" in result.stdout, result.stderr


@pytest.mark.macos
@macos
def test_with_no_click_a_reused_pty_number_stays_closed(tmp_path):
    """A floored process opens and closes a pty and keeps running; the test opens ptys outside until it gets that
    number again (lowest first); the process can't open it."""
    path = tmp_path / "reuse.sb"
    path.write_text(_floor("full access, no click", tmp_path))
    code = ("import os, pty, time\nm, s = pty.openpty()\nopen('name', 'w').write(os.ttyname(s))\nos.close(m)\n"
            "os.close(s)\nend = time.time() + 20\nwhile not os.path.exists('go') and time.time() < end:\n"
            "    time.sleep(0.05)\ntry:\n    fd = os.open(open('name').read(), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)\n"
            "    os.write(fd, b'zz-reuse')\n    open('res', 'w').write('opened')\nexcept OSError as e:\n"
            "    open('res', 'w').write(str(e.errno))\n")
    child = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(path), sys.executable, "-c", code], cwd=tmp_path,
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    pairs, reused = [], None
    try:
        for _ in range(100):
            if (tmp_path / "name").exists() and (tmp_path / "name").read_text():
                break
            time.sleep(0.05)
        name = (tmp_path / "name").read_text()
        for _ in range(64):
            pair = os.openpty()
            pairs.append(pair)
            if os.ttyname(pair[1]) == name:
                reused = pair
                break
        assert reused is not None, f"{name} wasn't handed out again in 64 tries"
        os.set_blocking(reused[0], False)
        (tmp_path / "go").write_text("1")
        child.wait(timeout=30)
        time.sleep(0.1)
        assert (tmp_path / "res").read_text() == "1" and b"zz-reuse" not in _drain(reused[0])
    finally:
        if child.poll() is None:
            child.kill()
        for master, slave in pairs:
            os.close(master)
            os.close(slave)


def test_the_floor_names_a_refused_terminal_and_offers_no_way_out():
    """#1079 review: not the "Arslan's own data" note, and no outside offer (it is outside already)."""
    from server.services import terminal_exec
    for stderr in ("/bin/sh: /dev/ttys003: Operation not permitted",
                   "PermissionError: [Errno 1] Operation not permitted: '/dev/ttys003'"):
        result = terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "stderr": stderr, "cwd": "/w",
                                        "sandbox": "outside"}, cwd=Path("/w"), closed=[], mode="outside",
                                       timed_out=False, command="x", no_launchctl=True)
        assert result["note"] == command_sandbox.FLOOR_TERMINAL_NOTE and "outside_sandbox" not in result["note"]
    clicked = terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "cwd": "/w", "sandbox": "outside",
                                     "stderr": "/bin/sh: /dev/ttys003: Operation not permitted"}, cwd=Path("/w"),
                                    closed=[], mode="outside", timed_out=False, command="x")
    assert command_sandbox.FLOOR_TERMINAL_NOTE not in str(clicked.get("note"))


def test_another_refusal_beside_a_terminal_keeps_the_general_note():
    """As launchctl's check (`only`): a terminal line doesn't hide another EPERM line's note."""
    from server.services import terminal_exec
    stderr = "/bin/sh: /dev/ttys003: Operation not permitted\ncat: /x/.arslan/key: Operation not permitted"
    result = terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "stderr": stderr, "cwd": "/w",
                                    "sandbox": "outside"}, cwd=Path("/w"), closed=[], mode="outside",
                                   timed_out=False, command="x", no_launchctl=True)
    assert "Arslan's own data" in result["note"] and command_sandbox.FLOOR_TERMINAL_NOTE in result["note"]


@pytest.mark.parametrize("control", [71, -9, "timeout"])
def test_a_control_that_cant_tell_is_never_cached(monkeypatch, control):
    """#1092 review: a control that can't tell keeps both for that run and caches nothing; the next floor probes."""
    import subprocess as sp
    first = sp.TimeoutExpired("sandbox-exec", 10) if control == "timeout" else control
    calls = _probe(monkeypatch, {"": [first, 0], "generic": 65, "file": 0})
    assert command_sandbox._pty_issue_ops() == "file-issue-extension generic-issue-extension"
    assert command_sandbox._pty_issue is None and calls == [""]
    assert command_sandbox._pty_issue_ops() == "file-issue-extension"


def test_a_file_only_downgrade_logs_its_form(monkeypatch, caplog):
    import logging
    _probe(monkeypatch, {"": 0, "generic": 65, "file": 0})
    with caplog.at_level(logging.WARNING, logger=command_sandbox.__name__):
        assert command_sandbox._pty_issue_ops() == "file-issue-extension"
    assert [r.getMessage() for r in caplog.records if "pty issue deny" in r.getMessage()] == [
        "the outside floor's pty issue deny on this macOS: file-issue-extension"]


def test_a_probe_that_cant_tell_logs_nothing(monkeypatch, caplog):
    import logging
    import subprocess as sp
    _probe(monkeypatch, {"": 0, "generic": sp.TimeoutExpired("sandbox-exec", 10), "file": 65})
    with caplog.at_level(logging.WARNING, logger=command_sandbox.__name__):
        command_sandbox._pty_issue_ops()
    assert not [r for r in caplog.records if "pty issue deny" in r.getMessage()]


def test_when_both_fail_and_the_file_form_cant_tell_the_run_fails_closed(monkeypatch, caplog):
    """The audit's nit, pinned: the deny with both operations failed and the file form can't tell, so this run keeps
    both (its floor won't start: fails closed, never a run with no issue deny), logs nothing and caches nothing; the
    next floor probes again."""
    import logging
    _probe(monkeypatch, {"": 0, "generic": 65, "file": [71, 0]})
    with caplog.at_level(logging.WARNING, logger=command_sandbox.__name__):
        assert command_sandbox._pty_issue_ops() == "file-issue-extension generic-issue-extension"
    assert command_sandbox._pty_issue is None
    assert not [r for r in caplog.records if "pty issue deny" in r.getMessage()]
    assert command_sandbox._pty_issue_ops() == "file-issue-extension"
