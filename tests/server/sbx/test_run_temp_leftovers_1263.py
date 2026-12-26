"""#1263 (v0.1.66-beta.3): a run's temp folder isn't removed while a process its commands started is alive, also one
that left the command's process group (`setsid`, a double fork, a program that daemonizes itself), and it goes once
none is: at the run's end (`run_temp.finish`), at a command's end outside any run, at a later run's end, and at the next
start (`run_temp.sweep`).

Measured with real seatbelt (`terminal_exec.run(sandbox=True)`): a leftover writes a file in the run's folder every
0.2 s and logs each failure, as a dev server's temp files would. Each row is built so that only one identity can see its
leftover: the inherited hold (`run_temp.hold`; its environment has no TMPDIR) or the TMPDIR in its environment (every
inherited descriptor closed). Only this test's own leftovers are ever signalled, each by the pid it wrote, checked
against its token first.
"""
from __future__ import annotations

import asyncio
import fcntl
import os
import shutil
import signal
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, leftover_processes, run_temp, terminal_exec
from tests.server.conftest import SOON_S

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
TOKEN = f"T1263{uuid.uuid4().hex[:8]}"

#: The leftover: leaves the command's group (`setsid`) or double-forks, optionally closes every inherited descriptor,
#: then writes a file in the run's folder (named on its command line, so one with no TMPDIR still writes there).
WRITER = """\
import os, sys, time
mode, folder, log, pidfile, close = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "close"
if mode == "doublefork":
    if os.fork():
        os._exit(0)
    os.setsid()
    if os.fork():
        os._exit(0)
else:
    os.setsid()
if close:
    os.closerange(3, 4096)
open(pidfile, "w").write(str(os.getpid()))
for i in range(600):
    try:
        with open(os.path.join(folder, "dev-server.tmp"), "w") as f:
            f.write(str(i))
        r = "ok"
    except OSError as e:
        r = f"fail {e.errno}"
    with open(log, "a") as f:
        f.write(r + "\\n")
    time.sleep(0.2)
"""


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    """A runs' root of this test's own (a second data folder's), so a sweep sees only this test's folders."""
    from server import config
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "own-data")
    run_temp._reset_for_tests()
    yield
    run_temp._reset_for_tests()
    shutil.rmtree(run_temp.root(), ignore_errors=True)


class Leftover:
    def __init__(self, work: Path, name: str):
        self.name = name
        self.log, self.pidfile = work / f"{name}.log", work / f"{name}.pid"

    def line(self, mode: str, *, env: bool = True, close: bool = False) -> str:
        unset = "/usr/bin/env -u TMPDIR " if not env else ""
        args = f'{mode} "$TMPDIR" {self.log} {self.pidfile} {"close" if close else "keep"} {TOKEN}-{self.name}'
        return f"{unset}{sys.executable} writer.py {args} >/dev/null 2>&1 & sleep 1; echo started"

    def writes(self) -> tuple[int, int]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return len(lines), sum(line.startswith("fail") for line in lines)

    def stop(self) -> None:
        """SIGKILL this test's own leftover (its pid, checked against its token), then until it is gone."""
        if not self.pidfile.exists():
            return
        pid = int(self.pidfile.read_text())
        if f"{TOKEN}-{self.name}" in (leftover_processes._argv(pid) or ""):
            os.kill(pid, signal.SIGKILL)
        for _ in range(200):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        raise AssertionError(f"leftover {pid} never went")


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "W"
    folder.mkdir()
    (folder / "writer.py").write_text(WRITER)
    made: list[Leftover] = []

    def leftover(name: str) -> Leftover:
        made.append(Leftover(folder, name))
        return made[-1]
    yield folder, leftover
    for one in made:
        one.stop()


async def _run(command: str, work: Path, run_id: int | None) -> None:
    if run_id is None:
        result = await terminal_exec.run(command, cwd=work, sandbox=True, offline=True, timeout_s=30)
    else:
        with execution_context.bind_run(run_id):
            result = await terminal_exec.run(command, cwd=work, sandbox=True, offline=True, timeout_s=30)
    assert result["ok"] and result["stdout"].strip() == "started", result


async def _writes_on(leftover: Leftover, seconds: float = 1.2) -> None:
    """The leftover keeps writing in its folder, with no failure, for `seconds` after the moment judged."""
    before, _ = leftover.writes()
    await asyncio.sleep(seconds)
    after, failed = leftover.writes()
    assert failed == 0 and after > before, (leftover.name, before, after, failed)


# ── real seatbelt: kept while a leftover lives, removed once none is ────────────────────────────────────────────────

ROWS = {        # how it leaves its group, and which identity alone can see it
    "setsid-hold-only": dict(mode="setsid", env=False, close=False),           # no TMPDIR: only the hold
    "doublefork-hold-only": dict(mode="doublefork", env=False, close=False),   # no TMPDIR: only the hold
    "setsid-tmpdir-only": dict(mode="setsid", env=True, close=True),           # no descriptor: only TMPDIR
    "doublefork-tmpdir-only": dict(mode="doublefork", env=True, close=True),   # no descriptor: only TMPDIR
}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("row", sorted(ROWS))
async def test_at_the_runs_end_a_leftover_that_left_its_group_keeps_the_folder_until_it_is_gone(work, row):
    folder, leftover = work
    one = leftover(row)
    await _run(one.line(**ROWS[row]), folder, 6301)
    path = run_temp.folder(6301)
    assert not any(run_temp._alive(g) for g in run_temp._groups(path))      # it left every recorded group
    run_temp.finish(6301)
    assert path.is_dir() and run_temp._record(path).exists(), "removed under a live leftover"
    await _writes_on(one)
    one.stop()
    run_temp.finish(None)                               # a later run's end tries it again
    assert not path.exists() and not run_temp._record(path).exists() and not run_temp._hold_file(path).exists()


@pytest.mark.macos
@macos
@pytest.mark.parametrize("row", sorted(ROWS))
async def test_at_the_next_start_a_leftover_keeps_the_folder_and_the_sweep_after_it_removes_it(work, row):
    folder, leftover = work
    one = leftover(row)
    await _run(one.line(**ROWS[row]), folder, 6302)
    path = run_temp.folder(6302)
    run_temp.finish(6302)
    run_temp._folders.clear()                           # a new start: nothing of the last one in memory
    run_temp._kept.clear()
    assert run_temp.sweep() == 0 and path.is_dir() and run_temp._record(path).exists()
    await _writes_on(one)
    one.stop()
    run_temp._kept.clear()
    assert run_temp.sweep() == 1 and not path.exists()


@pytest.mark.macos
@macos
async def test_a_command_outside_any_run_keeps_its_folder_while_its_leftover_lives(work):
    folder, leftover = work
    one = leftover("one-off")
    await _run(one.line("setsid", env=False), folder, None)
    kept = sorted(run_temp._kept)
    assert len(kept) == 1 and kept[0].is_dir()
    await _writes_on(one)
    one.stop()
    run_temp.finish(None)
    assert not kept[0].exists()


@pytest.mark.macos
@macos
async def test_a_run_with_nothing_left_still_removes_its_folder_at_its_end(work):
    folder, _ = work
    with execution_context.bind_run(6303):
        result = await terminal_exec.run('echo hi > "$TMPDIR/x"; echo done', cwd=folder, sandbox=True, offline=True,
                                         timeout_s=30)
    assert result["ok"], result
    path = run_temp.folder(6303)
    assert run_temp._hold_file(path).exists()           # its command started with a hold
    run_temp.finish(6303)
    assert not path.exists() and not run_temp._hold_file(path).exists() and not run_temp._kept


@pytest.mark.macos
@macos
async def test_a_leftover_that_kept_its_group_still_keeps_the_folder(work):
    """`nohup … &`: unchanged, by its group."""
    folder, _ = work
    with execution_context.bind_run(6304):
        await terminal_exec.run("nohup sleep 30 >/dev/null 2>&1 & echo started", cwd=folder, sandbox=True,
                                offline=True, timeout_s=30)
    path = run_temp.folder(6304)
    run_temp.finish(6304)
    assert path.is_dir()
    for group in run_temp._groups(path):
        os.killpg(group, signal.SIGKILL)                # this test's own command's group
    for _ in range(200):
        if not any(run_temp._alive(g) for g in run_temp._groups(path)):
            break
        await asyncio.sleep(0.05)
    run_temp.finish(None)
    assert not path.exists()


# ── can't tell: kept ────────────────────────────────────────────────────────────────────────────────────────────────

def _ended_run(key: int) -> Path:
    """A run whose one command started (recorded, with a hold) and whose group is gone."""
    path = run_temp.folder(key)
    run_temp.started(key, 2 ** 22 + 12345)              # a group id no live process has
    os.close(run_temp.hold(key))
    return path


def test_a_hold_that_cant_be_read_keeps_the_folder():
    path = _ended_run(6305)
    os.chmod(run_temp._hold_file(path), 0)
    try:
        run_temp.finish(6305)
        assert path.is_dir() and path in run_temp._kept
    finally:
        os.chmod(run_temp._hold_file(path), 0o600)
    run_temp.finish(None)
    assert not path.exists()


def test_a_process_list_that_cant_be_read_keeps_the_folder(monkeypatch):
    path = _ended_run(6306)

    def unreadable():
        raise leftover_processes.Unreadable("test")
    monkeypatch.setattr(leftover_processes, "processes", unreadable)
    run_temp.finish(6306)
    assert path.is_dir() and path in run_temp._kept
    monkeypatch.undo()
    run_temp.finish(None)
    assert not path.exists()


def test_a_run_whose_hold_couldnt_be_made_keeps_its_folder_for_this_start(monkeypatch):
    path = run_temp.folder(6307)
    real_open = os.open

    def refuse(file, *args, **kw):
        if str(file).endswith(".hold"):
            raise PermissionError("test")
        return real_open(file, *args, **kw)
    monkeypatch.setattr(os, "open", refuse)
    assert run_temp.hold(6307) is None
    monkeypatch.undo()
    run_temp.finish(6307)
    assert path.is_dir() and path in run_temp._kept


def test_by_tmpdir_only_a_process_started_since_the_runs_first_command_counts(monkeypatch):
    path = _ended_run(6308)
    first = min(start for start, _ in run_temp._records(path).values())
    before = leftover_processes.Proc(pid=os.getpid() + 1, ppid=1, pgid=1, started=first - 60, command="x")
    monkeypatch.setattr(leftover_processes, "processes", lambda: [before])
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda pid: str(path))
    run_temp.finish(6308)
    assert not path.exists()                            # started before the run: not the run's
    path = _ended_run(6309)
    first = min(start for start, _ in run_temp._records(path).values())
    since = leftover_processes.Proc(pid=os.getpid() + 1, ppid=1, pgid=1, started=first + 1, command="x")
    monkeypatch.setattr(leftover_processes, "processes", lambda: [since])
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda pid: str(path) + "/")
    run_temp.finish(6309)
    assert path.is_dir() and path in run_temp._kept


def test_the_sweep_removes_a_hold_whose_folder_is_gone():
    base = run_temp.root()
    base.mkdir(mode=0o700, exist_ok=True)
    stray = base / "run-gone-x.hold"
    stray.write_text("")
    assert run_temp.sweep() == 0 and not stray.exists()


def test_the_hold_is_close_on_exec_in_the_server():
    """Only the command it is passed to (`pass_fds`) inherits it, nothing else Arslan starts."""
    run_temp.folder(6310)
    fd = run_temp.hold(6310)
    try:
        assert fcntl.fcntl(fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
    finally:
        os.close(fd)


# ── #1286 review round 1 ────────────────────────────────────────────────────────────────────────────────────────────

#: A server's way of starting a worker: Python's `subprocess` with a session of its own (close_fds, so no hold passes
#: on), a `/bin/sh` loop (macOS hides its environment) that works from inside the run's folder. Only its working folder
#: tells whose it is.
SPAWNER = """\
import subprocess, sys
folder, log, pidfile = sys.argv[1], sys.argv[2], sys.argv[3]
loop = f'cd "{folder}" && while :; do echo x > dev-server.tmp 2>/dev/null && echo ok >> {log} || echo fail >> {log}; ' \\
       'sleep 0.2; done'
child = subprocess.Popen(["/bin/sh", "-c", loop], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(pidfile, "w").write(str(child.pid))
"""


@pytest.mark.macos
@macos
async def test_a_shell_loop_a_server_started_in_its_own_session_keeps_the_folder_by_its_working_folder(
        work, monkeypatch):
    """The property holds on every macOS: kept while the loop lives, removed once it's gone. Which identity finds it
    is the runner's: this Mac hides `/bin/sh`'s environment, CI's macOS runner (run 48930519287) reads it, so the loop
    is found by its TMPDIR there. The second half hides the environment on every runner, so the working folder alone
    is what keeps it."""
    folder, leftover = work
    (folder / "spawner.py").write_text(SPAWNER)
    one = leftover("sh-loop")
    one.stop = lambda: _stop_by_cwd(one, path)          # a macOS program: its argv can't be read, its cwd can
    await _run(f'{sys.executable} spawner.py "$TMPDIR" {one.log} {one.pidfile} {TOKEN}; sleep 1; echo started',
               folder, 6320)
    path = run_temp.folder(6320)
    pid = int(one.pidfile.read_text())
    assert run_temp._held(path) is False                # Python's subprocess passed no hold on
    seen = run_temp._Uses().why(path) or ""
    if leftover_processes._tmpdir(pid) is None:
        assert seen.endswith(", working folder)"), seen
    else:                                               # this runner reads the shell's environment
        assert seen.endswith(", TMPDIR)"), f"gives {seen!r}, before the working folder"
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda _pid: None)     # as where macOS hides it
    assert (run_temp._Uses().why(path) or "").endswith(", working folder)")   # the loop or its `sleep`
    run_temp.finish(6320)
    assert path.is_dir(), "removed under a live shell loop working in it"
    await _writes_on(one)
    one.stop()
    run_temp.finish(None)
    assert not path.exists()


def _stop_by_cwd(one: Leftover, path: Path) -> None:
    """This test's own shell loop: its session (its pid), signalled only while its working folder is the run's. It has
    gone when the whole group has: the loop's `sleep` can outlive the shell by a moment, in the same working folder."""
    if not one.pidfile.exists():
        return
    pid = int(one.pidfile.read_text())
    if leftover_processes.cwd(pid) == str(path):
        os.killpg(pid, signal.SIGKILL)
    for _ in range(200):
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:          # macOS's answer while only its dead wait to be collected
            pass
        time.sleep(0.05)
    raise AssertionError(f"shell loop {pid} never went")


def test_a_hold_taken_exclusive_by_a_command_never_stops_the_server(tmp_path):
    """A command may take its inherited descriptor's lock exclusive; the run's next command starts at once, without a
    hold, and the folder is kept for this start."""
    path = run_temp.folder(6321)
    os.close(run_temp.hold(6321))
    taken = os.open(run_temp._hold_file(path), os.O_RDONLY)
    fcntl.flock(taken, fcntl.LOCK_EX)
    try:
        began = time.monotonic()
        assert run_temp.hold(6321) is None
        assert time.monotonic() - began < SOON_S           # the lock is held until the test ends
        run_temp.finish(6321)
        assert path.is_dir() and path in run_temp._kept
    finally:
        os.close(taken)
    run_temp.finish(None)                               # a later run's end, same start: still kept
    assert path.is_dir()
    run_temp._folders.clear()
    run_temp._kept.clear()
    run_temp._unheld_kept.clear()                       # the next start judges it
    assert run_temp.sweep() == 1 and not path.exists()


def test_a_tmpdir_a_command_crafted_never_makes_a_runs_end_or_a_start_raise(monkeypatch):
    """A chain of links as a leftover's TMPDIR (realpath raised RecursionError on it): nothing is resolved."""
    crafter = _ended_run(6322)
    chain = crafter / "l0"
    for i in range(1500):
        (crafter / f"l{i}").symlink_to(crafter / f"l{i + 1}")
    victim = _ended_run(6323)
    first = min(start for start, _ in run_temp._records(crafter).values())
    proc = leftover_processes.Proc(pid=os.getpid() + 1, ppid=1, pgid=1, started=first + 1, command="x")
    monkeypatch.setattr(leftover_processes, "processes", lambda: [proc])
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda pid: str(chain))
    monkeypatch.setattr(leftover_processes, "cwd", lambda pid: str(chain))
    run_temp.finish(6323)
    run_temp.finish(6322)
    assert not victim.exists()                          # not the victim's: gone
    assert crafter.is_dir() and crafter in run_temp._kept      # inside the crafter's own folder: its
    run_temp._folders.clear()
    run_temp._kept.clear()
    assert run_temp.sweep() == 0 and crafter.is_dir()


def test_whatever_goes_wrong_judging_a_folder_keeps_it_and_never_raises(monkeypatch):
    path = _ended_run(6324)

    def broken(_path):
        raise RuntimeError("test")
    monkeypatch.setattr(run_temp, "_records", broken)
    run_temp.finish(6324)
    assert path.is_dir() and path in run_temp._kept
    run_temp._folders.clear()
    run_temp._kept.clear()
    assert run_temp.sweep() == 0 and path.is_dir()


@pytest.mark.parametrize("how", ["tmpdir-inside", "cwd", "cwd-inside"])
def test_a_process_whose_tmpdir_or_working_folder_is_in_the_folder_keeps_it(monkeypatch, how):
    path = _ended_run(6325)
    first = min(start for start, _ in run_temp._records(path).values())
    proc = leftover_processes.Proc(pid=os.getpid() + 1, ppid=1, pgid=1, started=first + 1, command="x")
    named = {"tmpdir-inside": str(path / "sub") + "/", "cwd": str(path), "cwd-inside": str(path / "a" / "b")}[how]
    monkeypatch.setattr(leftover_processes, "processes", lambda: [proc])
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda pid: named if how.startswith("tmpdir") else "/elsewhere")
    monkeypatch.setattr(leftover_processes, "cwd", lambda pid: named if how.startswith("cwd") else "/")
    run_temp.finish(6325)
    assert path.is_dir() and path in run_temp._kept
    monkeypatch.setattr(leftover_processes, "_tmpdir", lambda pid: str(path) + "-other")   # a sibling's name: not it
    monkeypatch.setattr(leftover_processes, "cwd", lambda pid: str(path) + "x/y")
    run_temp.finish(None)
    assert not path.exists()


def test_a_start_keeps_the_own_cache_of_a_run_it_keeps(tmp_path):
    base = run_temp.root()
    base.mkdir(mode=0o700, exist_ok=True)
    held = Path(tempfile.mkdtemp(dir=base)).resolve()
    run_temp._record(held).write_text(f"{os.getpgrp()}\n")              # this test's own group: alive
    cache = run_temp.run_cache(held)
    cache.mkdir(parents=True)
    (cache / "pkg").write_text("x")
    assert run_temp.sweep() == 0 and held.is_dir() and (cache / "pkg").exists()
    run_temp._record(held).write_text("")
    run_temp._kept.clear()
    assert run_temp.sweep() == 1 and not held.exists() and not cache.exists()
