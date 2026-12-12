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
import time
import uuid
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, leftover_processes, run_temp, terminal_exec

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
