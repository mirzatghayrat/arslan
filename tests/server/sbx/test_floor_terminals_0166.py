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

OPS = "file-read* file-read-data file-write* file-write-data file-ioctl"
TTYS = '(regex #"^/dev/ttys[0-9]+$")'
BSD = '(regex #"^/dev/(pty|tty)[p-w][0-9a-f]$")'
LINES = [f"(deny {OPS} {TTYS} {BSD})", f"(allow file-read-metadata {TTYS} {BSD})",
         f'(allow {OPS} (require-all {TTYS} (extension "com.apple.sandbox.pty")))']


def _terminal_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if TTYS in line or BSD in line]


def _floor(how: str, folder: Path) -> str:
    """The outside floor for a run let out by `how`."""
    return {"clicked": lambda: command_sandbox.minimal_profile(offline=True),
            "full access, no click": lambda: command_sandbox.minimal_profile(offline=True, no_launchctl=True),
            "a stored grant, no click": lambda: command_sandbox.minimal_profile(offline=True, run_later_in=folder),
            }[how]()


# ── the profile's text (every CI job) ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["full access, no click", "a stored grant, no click"])
def test_a_run_let_out_with_no_click_reaches_no_other_terminal(tmp_path, how):
    assert _terminal_lines(_floor(how, tmp_path)) == LINES


def test_a_clicked_run_is_unchanged(tmp_path):
    assert _terminal_lines(_floor("clicked", tmp_path)) == []


def test_it_comes_with_the_launchctl_deny(tmp_path):
    """The same condition as launchctl's (the user's "same rule"): wherever one is in the floor, so is the other."""
    for how in ("clicked", "full access, no click", "a stored grant, no click"):
        text = _floor(how, tmp_path)
        assert ('(deny process-exec (literal "/bin/launchctl")' in text) == bool(_terminal_lines(text)), how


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


def _reached(effect: str, terminal, profile: str, folder: Path) -> bool:
    """Whether `effect` on the test's terminal got through under `profile`."""
    master, name, slave = terminal
    flags = "os.O_NOCTTY | os.O_NONBLOCK"
    if effect == "read":
        os.write(master, b"zz-secret\n")
        time.sleep(0.05)
        _drain(master)
        return "zz-secret" in _floored(profile, f"import os; print(os.read(os.open({name!r}, os.O_RDONLY | {flags}), 9))",
                                       folder).stdout
    if effect == "write":
        _drain(master)
        _floored(profile, f"import os; os.write(os.open({name!r}, os.O_WRONLY | {flags}), b'zz-w')", folder)
        time.sleep(0.05)
        return b"zz-w" in _drain(master)
    echo = termios.tcgetattr(slave)[3] & termios.ECHO
    _floored(profile, f"import os, termios; fd = os.open({name!r}, os.O_RDONLY | {flags}); a = termios.tcgetattr(fd); "
                      f"a[3] ^= termios.ECHO; termios.tcsetattr(fd, termios.TCSANOW, a)", folder)
    return (termios.tcgetattr(slave)[3] & termios.ECHO) != echo


@pytest.mark.macos
@macos
@pytest.mark.parametrize("effect", ["read", "write", "stty"])
def test_no_click_no_other_terminal_and_a_click_unchanged(tmp_path, terminal, effect):
    assert not _reached(effect, terminal, _floor("full access, no click", tmp_path), tmp_path)
    assert not _reached(effect, terminal, _floor("a stored grant, no click", tmp_path), tmp_path)
    assert _reached(effect, terminal, _floor("clicked", tmp_path), tmp_path)            # the user's click: unchanged


@pytest.mark.macos
@macos
def test_with_no_click_a_pty_it_opens_is_its_own(tmp_path):
    code = "import os, pty; m, s = pty.openpty(); os.write(s, b'zz-own'); print(os.read(m, 6).decode())"
    result = _floored(_floor("full access, no click", tmp_path), code, tmp_path)
    assert result.returncode == 0 and "zz-own" in result.stdout, result.stderr
