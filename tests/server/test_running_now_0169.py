"""v0.1.69 (W7 6.2): the `process` tool's `running`, Arslan's own answer to "what is running", with no card.

The marker: processes this test starts itself carry it in their arguments, environment and working folder, and it may
appear nowhere, also not from one this conversation started: of that one the command shows as the model wrote it."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from server.orchestrator import untrusted
from server.registry.executors import ProcessExecutor
from server.services import command_sandbox, peer_process, run_redact, running_now, task_service, terminal_exec, tool_outputs
from tests.server.test_background_tasks_1266 import CONV, _run, wired  # noqa: F401 — the fixture
from tests.server.test_step_sandbox_stop_and_key import _recorded_steps

only_macos = pytest.mark.skipif(sys.platform != "darwin", reason="reads libproc")
MARK = "zzmarker-7f3a"
SLEEPER = "import sys, time; print('up', flush=True); time.sleep(20)"


@pytest.fixture(autouse=True)
def _nothing_kept(monkeypatch):
    monkeypatch.setattr(running_now, "_started", {})
    monkeypatch.setattr(running_now, "SAMPLE_S", 0.1)
    monkeypatch.setattr(running_now, "ROWS", 10_000)        # this Mac may run any number of Pythons


@pytest.fixture
def start(tmp_path):
    """Starts a process that carries the marker in its arguments, its environment and its working folder."""
    going = []

    def one(code: str = SLEEPER, *, program: str = sys.executable, **kw):
        folder = tmp_path / f"{MARK}-folder"
        folder.mkdir(exist_ok=True)
        proc = subprocess.Popen([program, "-c", code, f"--{MARK}"], cwd=folder, stdout=subprocess.PIPE,
                                env={**os.environ, "ZZ_MARK": MARK}, **kw)
        going.append(proc)
        assert proc.stdout.readline() == b"up\n"
        return proc
    yield one
    for proc in going:
        proc.kill()
        proc.wait()


async def _ask(**args) -> dict:
    return await ProcessExecutor().execute({"action": "running", **args})


def _row(answer: dict, pid: int) -> dict | None:
    return next((row for row in answer["processes"] if row["pid"] == pid), None)


def _name() -> str:
    """This Python's own process name, as macOS gives it."""
    return next(p.name for p in running_now._table() if p.pid == os.getpid())


# ── what it says, and never says ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@only_macos
async def test_another_process_shows_name_number_cpu_memory_and_ports_and_nothing_else(wired, start):  # noqa: F811
    proc = start("import socket, sys, time; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(); "
                 "print('up', flush=True); time.sleep(20)")
    for sort in running_now.SORTS:
        answer = await _ask(sort=sort, name=_name())
        row = _row(answer, proc.pid)
        assert set(row) == {"pid", "name", "cpu_percent", "memory_mb", "ports"} and row["memory_mb"] > 1
        assert MARK not in json.dumps(answer)


@pytest.mark.macos
@only_macos
async def test_the_marker_reaches_no_surface(wired, start, caplog, tmp_path):  # noqa: F811
    """The result, the model's text, the window's frame, the stored step and its view, the log, a saved copy."""
    from server.orchestrator.tool_loop import _record_tool_result
    from server.services import run_process
    caplog.set_level(logging.DEBUG)
    proc = start()
    answer = await _ask(name=_name())
    assert _row(answer, proc.pid)
    frames, trace, convo = [], [], []
    args = {"action": "running", "name": _name()}
    _record_tool_result("process", args, answer, frames.append, trace, "", convo)
    steps, _ = _recorded_steps(answer, tool="process")
    view = run_process.plain("process", args, answer, ok=True, summary=frames[0]["summary"])
    everything = "\n".join([json.dumps(answer), json.dumps(frames), repr(trace), repr(convo), repr(steps), repr(view),
                            caplog.text])
    assert str(proc.pid) in repr(convo) and MARK not in everything
    assert frames[0]["summary"] == "ok" and frames[0]["review"] is None         # the window's frame names no process
    saved = [p for p in (tmp_path / "data").rglob("*") if p.is_file()]
    assert not any(MARK.encode() in p.read_bytes() for p in saved)


@pytest.mark.macos
@only_macos
async def test_the_kernel_is_never_asked_for_a_processs_arguments(wired, start, monkeypatch):  # noqa: F811
    """This conversation's own one included."""
    from server.services import leftover_processes
    for name in ("_argv", "_environ", "cwd", "_table", "processes"):
        monkeypatch.setattr(leftover_processes, name, lambda *a, **kw: pytest.fail("not read here"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("no program is run"))
    assert not hasattr(running_now, "_argv")
    proc, own = start(), start()
    running_now.keep(CONV, None, "srv", [(own.pid, peer_process.started_at(own.pid))])
    answer = await _ask(name=_name())
    assert _row(answer, proc.pid) and _row(answer, own.pid)["started_here"] is True and MARK not in json.dumps(answer)


@pytest.mark.macos
@only_macos
async def test_arslan_itself_is_left_out_and_that_is_said(wired):  # noqa: F811
    answer = await _ask(name=_name())
    assert _row(answer, os.getpid()) is None and answer["note"].startswith("Arslan itself is left out.")
    assert _row(await _ask(name="launchd"), 1)         # an ancestor of every app, and not Arslan


@pytest.mark.macos
@only_macos
async def test_another_users_process_shows_its_name_and_number_only(wired):  # noqa: F811
    """macOS refuses the read: said as not known, never as 0."""
    answer = await _ask(name="launchd")
    assert _row(answer, 1) == {"pid": 1, "name": "launchd"}
    assert "another user's process" in answer["note"]


# ── this conversation's own ─────────────────────────────────────────────────────────────────────────────────────

async def _until(check, within: float = 30.0):
    end = time.monotonic() + within
    while time.monotonic() < end:
        if (found := await check()):
            return found
        await asyncio.sleep(0.05)
    raise AssertionError("not seen in time")


async def _listed(pid: int) -> dict:
    """The answer once `pid` is in it: a program that only starts can have another name for a moment."""
    async def there():
        answer = await _ask(name=_name())
        return _row(answer, pid) and answer
    return await _until(there)


def _started(answer: dict) -> list[dict]:
    return [row for row in answer["processes"] if "started_here" in row]


#: Prints its number, then waits: as a program of its own (a session, its output closed) or in its shell's group.
CODE = ("import os, sys, time; open(sys.argv[1], 'a').write(str(os.getpid()) + chr(10)); time.sleep(20)")


async def _pid_in(path: Path) -> int:
    async def there():
        return path.exists() and path.read_text().endswith("\n") and path.read_text()
    return int((await _until(there)).split()[-1])


@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("command", ["{py} {code} {box} \"$ZZ\"", "({py} {code} {box} \"$ZZ\" &)"],
                         ids=["shell", "shell ended"])
async def test_what_a_background_command_started_shows_that_command_as_written(wired, start, command):  # noqa: F811
    """`$ZZ` expands to the marker: the process has it as an argument, the text the model wrote doesn't."""
    stranger = start()
    script, box = wired["ws"] / "srv.py", wired["ws"] / "pid"
    script.write_text(CODE)
    written = "ZZ=$(printf zz; printf marker-7f3a); " + command.format(py=sys.executable, code=script, box=box)
    started = await _run({"command": written, "run_in_background": True})
    assert started.get("ok"), started
    pid = await _pid_in(box)

    async def seen():
        return "started_here" in (_row(await _ask(name=_name()), pid) or {})
    await _until(seen)
    answer = await _ask(name=_name())
    row = _row(answer, pid)
    assert row["started_here"] is True and "descends_from_started" not in row
    assert row["command_as_written"] == terminal_exec.brief(written) and row["command_as_written"].startswith("ZZ=$(printf")
    assert _started(answer) == [row] and set(_row(answer, stranger.pid)) <= {"pid", "name", "cpu_percent", "memory_mb"}
    assert MARK not in json.dumps(answer)
    token = tool_outputs.conversation.set("another-conversation")
    try:
        other = json.dumps(await _ask(name=_name()))
        assert str(pid) in other and "started_here" not in other and "ZZ=" not in other
    finally:
        tool_outputs.conversation.reset(token)


#: An app or a server that a command launches (the double fork gives its own child away to launchd), which later starts
#: a program for somebody else, with what that one typed.
APP = """
import os, subprocess, sys, time
from pathlib import Path
box = Path(sys.argv[1])
if os.fork(): os._exit(0)
os.setsid()
if sys.argv[2] == "handed over" and os.fork(): os._exit(0)
null = os.open("/dev/null", os.O_RDWR)
for fd in (0, 1, 2): os.dup2(null, fd)
(box / "app").write_text(f"{os.getpid()}\\n")
end = time.time() + 15
while time.time() < end and not (box / "ask").exists(): time.sleep(0.05)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)", (box / "ask").read_text()],
                         start_new_session=sys.argv[3] == "apart")
(box / "child").write_text(f"{child.pid}\\n")
child.wait()
"""


@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("group", ["apart", "in its group"])
@pytest.mark.parametrize("kind", ["leads its session", "handed over"])
async def test_what_he_starts_later_in_an_app_a_command_opened_only_descends(wired, tmp_path, kind, group):  # noqa: F811
    app, box = tmp_path / "app.py", wired["ws"]
    app.write_text(APP)
    result = await _run({"command": f"{sys.executable} {app} {box} '{kind}' '{group}' ; sleep 0.6"})
    assert result["ok"], result
    opened = await _pid_in(box / "app")
    (box / "part").write_text(MARK)
    os.rename(box / "part", box / "ask")
    child = await _pid_in(box / "child")
    answer = await _listed(child)
    for pid in (opened, child):
        assert _row(answer, pid)["descends_from_started"] is True
        assert not {"started_here", "command_as_written"} & set(_row(answer, pid))
    assert "isn't yours to stop" in answer["note"]
    assert MARK not in json.dumps(answer) and "app.py" not in json.dumps(answer)


@pytest.mark.macos
@only_macos
async def test_what_a_finished_command_left_in_its_group_is_started_here(wired):  # noqa: F811
    script, box = wired["ws"] / "srv.py", wired["ws"] / "pid"
    script.write_text(CODE)
    written = f"{sys.executable} {script} {box} >/dev/null 2>&1 & sleep 0.5"
    assert (await _run({"command": written}))["ok"]
    pid = await _pid_in(box)                    # before the list is read: a slow machine starts it late
    row = _row(await _listed(pid), pid)
    assert row["started_here"] is True and row["command_as_written"] == terminal_exec.brief(written)


@pytest.mark.macos
@only_macos
async def test_stop_takes_no_number_of_this_list(wired, start):  # noqa: F811
    """`stop` ends this conversation's background commands, by their own id, as before."""
    proc = start()
    running_now.keep(CONV, None, "srv", [(proc.pid, peer_process.started_at(proc.pid))])
    assert _row(await _ask(name=_name()), proc.pid)["started_here"] is True
    for number in (proc.pid, str(proc.pid)):
        refused = await ProcessExecutor().execute({"action": "stop", "id": number})
        assert refused["ok"] is False and "no background task" in refused["error"]
    assert proc.poll() is None


@pytest.mark.macos
@only_macos
async def test_an_erased_runs_process_shows_no_command(wired, start, monkeypatch):  # noqa: F811
    proc = start()
    running_now.keep(CONV, 41, "serve --port 9", [(proc.pid, peer_process.started_at(proc.pid))])
    assert _row(await _ask(name=_name()), proc.pid)["command_as_written"] == "serve --port 9"
    monkeypatch.setattr(run_redact, "_erased", {41})
    row = _row(await _ask(name=_name()), proc.pid)
    assert row["started_here"] is True and "command_as_written" not in row


@pytest.mark.macos
@only_macos
async def test_a_reused_number_is_not_this_conversations(wired, start):  # noqa: F811
    proc = start()
    running_now._started[(proc.pid, peer_process.started_at(proc.pid) - 5)] = (CONV, None, "srv", True)
    answer = await _ask(name=_name())
    assert _row(answer, proc.pid) and _started(answer) == []


@pytest.mark.macos
@only_macos
async def test_a_group_one_made_for_itself_after_it_was_kept_is_not_the_commands(wired, tmp_path):  # noqa: F811
    code = ("import os,subprocess,sys,time;from pathlib import Path;b=Path(sys.argv[1]);(b/'late').write_text(f'{os.getpid()}\\n')\n"
            "while not (b/'go').exists(): time.sleep(0.05)\n"
            "os.setsid();c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'])\n"
            "(b/'born').write_text(f'{c.pid}\\n');c.wait()")
    box = wired["ws"]
    (box / "late.py").write_text(code)
    assert (await _run({"command": f"{sys.executable} late.py {box} >/dev/null 2>&1 & sleep 0.5"}))["ok"]
    late = await _pid_in(box / "late")
    assert _row(await _ask(name=_name()), late)["started_here"] is True
    (box / "go").touch()
    born = await _pid_in(box / "born")          # before the list is read: a slow machine starts it late
    row = _row(await _listed(born), born)
    assert row["descends_from_started"] is True and not {"started_here", "command_as_written"} & set(row)


@pytest.mark.parametrize("command, shown", [
    ("serve --token hunter2hunter2 --port 9", "serve --token [secret removed] --port 9"),
    ("x" * 100 + " ghp_" + "Ab3dE" * 8 + " --port 9", "x" * 100 + " [secret removed]…"),       # the cut goes through the key
    ("a\n  b", "a b"), ("w " * 60, ("w " * 60).strip()), ("w " * 61, "w " * 58 + "w…"),
    ("w " * 180 + "ghp_" + "Ab3dE" * 40, "w " * 58 + "w…")])
def test_a_command_is_shown_without_its_secrets(command, shown):
    assert terminal_exec.brief(command) == shown


def test_nothing_is_kept_without_a_conversation(monkeypatch):
    monkeypatch.setattr(running_now, "_started", {})
    for conversation in (None, ""):
        running_now.keep(conversation, 1, "srv", [(os.getpid(), 1.0)])
    assert running_now._started == {}


def _proc(pid, ppid, pgid, start):
    return running_now._Proc(pid, ppid, pgid, "x", start)


def test_what_a_command_started_and_what_only_descends(monkeypatch):
    monkeypatch.setattr(running_now, "_started", {(10, 100.0): (CONV, 1, "a", True), (50, 100.0): ("other", 2, "b", True),
                                                  (70, 1.0): (CONV, 3, "c", True), (30, 200.0): (CONV, 4, None, True),
                                                  (90, 300.0): (CONV, 5, "d", False)})
    procs = [_proc(10, 1, 10, 100.0), _proc(11, 10, 10, 101.0),                 # its shell, and one in its group
             _proc(13, 1, 10, 103.0),                       # in its group, its parent gone
             _proc(12, 11, 12, 102.0), _proc(9, 12, 12, 104.0),     # one that left the group, and what that one started
             _proc(16, 1, 12, 105.0),                       # in a descendant's group, its parent gone: can't be told
             _proc(30, 1, 30, 200.0), _proc(31, 30, 30, 201.0),     # found by its marker, and what it started
             _proc(50, 1, 50, 100.0), _proc(51, 50, 50, 101.0),     # another conversation's
             _proc(70, 1, 70, 100.0),                       # the number was given out again
             _proc(90, 1, 90, 300.0), _proc(91, 90, 90, 301.0),     # one that made a group of its own after it was kept
             _proc(80, 10, 80, None)]                       # another user's
    started, descends = (CONV, 1, "a", True), (CONV, 1, None, False)
    assert running_now._own(list(reversed(procs)), CONV) == {
        10: started, 11: started, 13: started, 12: descends, 9: descends, 30: (CONV, 4, None, True), 31: (CONV, 4, None, False),
        90: (CONV, 5, "d", False), 91: (CONV, 5, None, False)}
    assert running_now._own(procs, None) == {} and running_now._own(procs, "") == {}


# ── what a process can do to the answer ─────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@only_macos
async def test_a_process_that_ends_while_it_is_read_and_a_zombie_are_left_out(wired, start, monkeypatch):  # noqa: F811
    zombie = subprocess.Popen(["/usr/bin/true"])
    proc = start()
    real, name = running_now._table, _name()
    tables = []

    def ends():
        tables.append(real())
        if len(tables) == 2:            # it is in the list just read, and ends before its use is
            proc.kill()
            proc.wait()
        return tables[-1]
    monkeypatch.setattr(running_now, "_table", ends)
    try:
        answer = await _ask(name=name)
        assert answer["ok"] and any(p.pid == proc.pid for p in tables[1]) and _row(answer, proc.pid) is None
        assert not any(p.pid == zombie.pid for table in tables for p in table)
    finally:
        zombie.wait()


@pytest.mark.macos
@only_macos
async def test_a_name_with_odd_characters_stays_one_plain_name(wired, start, tmp_path):  # noqa: F811
    """A new line, a colour code and a direction mark in a program's file name: this Python under another name."""
    real = Path(sys.executable).resolve()
    program = tmp_path / "bin" / "zq\n\x1b[31m\u202e\"},x"
    program.parent.mkdir()
    (tmp_path / "lib").symlink_to(real.parent.parent / "lib")
    try:
        os.link(real, program)
    except OSError:
        pytest.skip("this Python can't be linked here")
    proc = subprocess.Popen([str(program), "-c", SLEEPER], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PYTHONHOME": str(real.parent.parent)})
    try:
        if proc.stdout.readline() != b"up\n":
            pytest.skip("this Python doesn't run under another name")
        answer = await _ask(name="zq")
        name = _row(answer, proc.pid)["name"]
        assert name.startswith("zq") and name.isprintable() and '"},x' in name
    finally:
        proc.kill()
        proc.wait()


def _table_of(monkeypatch, count: int, own=()):
    procs = [_proc(n, 1, n, float(n)) for n in range(1, count + 1)]
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(running_now, "_table", lambda: procs)
    reads: dict[int, int] = {}

    def use(pid):
        reads[pid] = reads.get(pid, -1) + 1             # the CPU used between the two readings: its number
        return (reads[pid] * pid * 1e3, (count - pid + 1) * 1048576, pid, reads[pid] * 1_000_000)
    monkeypatch.setattr(running_now, "_use", use)
    monkeypatch.setattr(running_now, "_ports", lambda pid: [40000 - pid] if pid % 2 else [])
    monkeypatch.setattr(peer_process, "started_at", lambda pid: float(pid))
    monkeypatch.setattr(running_now, "_ours", lambda procs: {1})
    running_now._started.update({(pid, float(pid)): (CONV, None, f"cmd-{pid} " + "w " * 2500, True) for pid in own})


def test_a_very_long_list_is_cut_and_sorted_by_what_is_asked(monkeypatch):
    monkeypatch.setattr(running_now, "ROWS", 20)
    _table_of(monkeypatch, 5000, own=range(2, 400))
    answer = running_now.read("cpu", "", CONV)
    pids = [row["pid"] for row in answer["processes"]]
    assert pids[:20] == list(range(5000, 4980, -1)) and answer["processes"][0]["cpu_percent"] == 500.0
    assert len(pids) == 30 and all(pid < 400 for pid in pids[20:])       # this conversation's own that didn't make it
    assert answer["more"] == 4970
    from server.orchestrator import context_window
    assert len(json.dumps(answer)) < 8000 <= context_window.current().result_chars          # never saved to a file
    assert all(len(row["command_as_written"]) == 118 for row in answer["processes"][20:])
    memory = running_now.read("memory", "", None)["processes"]
    assert [row["pid"] for row in memory] == list(range(1, 21))
    ports = running_now.read("port", "", None)["processes"]
    assert [row["ports"][0] for row in ports] == list(range(35001, 35041, 2)), ports[:2]


def test_a_number_given_out_again_between_the_two_readings_has_no_cpu(monkeypatch):
    _table_of(monkeypatch, 3)
    use, reads = running_now._use, []

    def reused(pid):
        cpu, memory, began, at = use(pid)
        reads.append(pid)
        return cpu, memory, began + (pid == 2 and reads.count(2) > 1), at
    monkeypatch.setattr(running_now, "_use", reused)
    rows = {row["pid"]: row for row in running_now.read("cpu", "", None)["processes"]}
    assert "cpu_percent" not in rows[2] and "cpu_percent" in rows[1] and "cpu_percent" in rows[3]


@pytest.mark.parametrize("where", ["_table", "_use", "_ports"])
async def test_an_error_says_nothing_of_what_was_read(monkeypatch, caplog, where):
    caplog.set_level(logging.DEBUG)
    _table_of(monkeypatch, 3)

    def breaks(*_):
        raise OSError(f"{MARK} in an error's text")
    monkeypatch.setattr(running_now, where, breaks)
    answer = await _ask()
    assert answer == {"ok": False, "error": "Arslan couldn't read what is running"} and MARK not in caplog.text


@pytest.mark.macos
@only_macos
async def test_a_refused_or_empty_list_is_said_never_shown_as_nothing_running(monkeypatch):
    class Refuses:
        def __getattr__(self, name):
            return lambda *a: 0
    monkeypatch.setattr(peer_process, "_libproc", lambda: Refuses())
    assert await _ask() == {"ok": False, "error": "Arslan couldn't read what is running"}


# ── the rules around it ─────────────────────────────────────────────────────────────────────────────────────────

async def test_it_is_a_read_and_its_answer_is_outside_content():
    """So plan mode has it, and asking again runs again. A process chooses its own name."""
    assert await task_service.effect_of("process", {"action": "running"}) == "read"
    assert await task_service.effect_of("process", {"action": "stop", "id": "b1"}) == "local_write"
    assert untrusted.counts_as_external("process", {"action": "running"}) is True
    assert untrusted.from_the_web("process", {"action": "running"}) is False


async def test_an_unknown_sort_is_refused():
    assert (await _ask(sort="args"))["error"] == "sort is one of cpu, memory, port"


def test_one_reading_at_a_time(monkeypatch):
    """One that hangs holds one thread: the next waits a while, is refused, and starts no reading of its own."""
    _table_of(monkeypatch, 3)
    table, going, go_on, tables = running_now._table, threading.Event(), threading.Event(), []

    def hangs():
        tables.append(1)
        going.set()
        go_on.wait(10)
        return table()
    monkeypatch.setattr(running_now, "_table", hangs)
    monkeypatch.setattr(running_now, "WAIT_S", 0.1)
    first = threading.Thread(target=running_now.read, args=("cpu", "", None))
    first.start()
    try:
        assert going.wait(30)
        with pytest.raises(running_now.Unreadable):
            running_now.read("cpu", "", None)
        assert tables == [1]
    finally:
        go_on.set()
        first.join()
    assert running_now.read("cpu", "", None)["ok"]          # and it is free again
    monkeypatch.setattr(running_now, "_table", lambda: (_ for _ in ()).throw(OSError("x")))
    for _ in range(2):                                      # also after one that failed
        with pytest.raises(OSError):
            running_now.read("cpu", "", None)


@pytest.mark.macos
@only_macos
def test_a_port_that_only_connects_is_not_listened_on():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        with socket.create_connection(server.getsockname()) as client:
            ports = running_now._ports(os.getpid())
            assert server.getsockname()[1] in ports and client.getsockname()[1] not in ports


# ── a command that asks ─────────────────────────────────────────────────────────────────────────────────────────

SAID = [("/bin/bash: /bin/ps: Operation not permitted", "ps"), ("/bin/bash: line 2: /usr/bin/top: Operation not permitted", "top"),
        ("sh: /bin/ps: Operation not permitted", "ps in sh"), ("build.sh: line 3: /bin/ps: Operation not permitted", "script"),
        ("env: ps: Operation not permitted", "env"), ("zsh:1: operation not permitted: ps", "zsh"),
        ("-e:1:in ``': Operation not permitted - ps (Errno::EPERM)", "ruby"), ("Error: spawnSync ps EPERM", "node"),
        ("  File \"subprocess.py\", line 2156, in _execute_child\nPermissionError: [Errno 1] Operation not permitted: 'ps'",
         "python"),
        ("sysmon request failed with error: sysmond service not found\npgrep: Cannot get process list", "pgrep")]


@pytest.mark.parametrize("said", [said for said, _ in SAID], ids=[name for _, name in SAID])
@pytest.mark.parametrize("exit_code", [0, 1])
@pytest.mark.parametrize("mode", ["workspace", "outside"])
def test_a_command_that_asks_what_is_running_is_told_what_answers(tmp_path, said, exit_code, mode):
    result = _explained(tmp_path, said, exit_code, mode)
    assert result["note"].endswith("It shows the user no card.") and 'action "running"' in result["note"]


@pytest.mark.parametrize("said", [
    "cp: /Users/x/Shared/ps: Operation not permitted",                          # a file of that name
    "PermissionError: [Errno 1] Operation not permitted: 'ps'",                 # an open() of one
    "/bin/bash: /usr/bin/crontab: Operation not permitted", "ps: illegal option -- z", ""])
def test_any_other_failure_is_not_told(tmp_path, said):
    assert 'action "running"' not in (_explained(tmp_path, said, 1, "workspace").get("note") or "")


async def test_no_note_names_process_where_the_model_cant_use_it(tmp_path, monkeypatch):
    """A sub-session is offered no `process`; a run that wraps up may still call it."""
    from types import SimpleNamespace
    from server.orchestrator import tool_batch
    from server.services import sub_sessions
    seen = []

    async def runs(*_args, **_kw):
        seen.append(_explained(tmp_path, "/bin/bash: /bin/ps: Operation not permitted", 1, "workspace").get("note") or "")
        return {}
    monkeypatch.setattr(tool_batch, "_run_tool", runs)
    monkeypatch.setattr(tool_batch, "_tool_turn", lambda *a: None)
    request = SimpleNamespace(emit=None)
    call = SimpleNamespace(name="run_command", args={"command": "x"})
    for keys, wrap_up in (({"run_command", "process"}, False), (set(sub_sessions.TOOLS), False),
                          ({"run_command", "process"}, True)):
        state = SimpleNamespace(tool_trace=[], convo=[], budget=None, wired_keys=keys)
        await tool_batch._execute(request, state, SimpleNamespace(reads=None, wrap_up=wrap_up), 0, call, "")
    assert ['action "running"' in note for note in seen] == [True, False, True] and all(seen)
    assert terminal_exec.PROCESS_USABLE.get() is True


def _explained(tmp_path, said: str, exit_code: int, mode: str) -> dict:
    result = {"ok": exit_code == 0, "exit_code": exit_code, "sandbox": mode, "stdout": "", "stderr": said + "\n",
              **({} if exit_code == 0 else {"error": f"exit code {exit_code}"})}
    return terminal_exec.explain(result, cwd=tmp_path, closed=[], mode=mode, timed_out=False, command="x")


@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("command", ["pgrep -x zzz", "echo ps", "launchd-ps 2>/dev/null"])
async def test_one_that_works_or_asks_nothing_is_not_told(tmp_path, command):
    result = await terminal_exec.run(command, cwd=tmp_path, timeout_s=20, sandbox=command != "pgrep -x zzz")
    assert 'action "running"' not in (result.get("note") or ""), result


@pytest.mark.macos
@only_macos
@pytest.mark.parametrize("command", ["ps -p 1 -o pid=", "ps -p 1 -o pid= | head -1", "top -l 1 -n 0", "pgrep -x zzz",
                                     "ps aux 2>/dev/null | grep zzz", "pgrep -x zzz 2>/dev/null",
                                     "/bin/ps aux 2>/dev/null | grep zzz"])
async def test_real_ones_in_the_sandbox_are_told(tmp_path, command):
    result = await terminal_exec.run(command, cwd=tmp_path, timeout_s=20, sandbox=True, offline=True)
    assert result["sandbox"] == "workspace" and 'action "running"' in result["note"], result


@pytest.mark.parametrize("command, mode_bits, told", [("ps aux", 0o4555, True), ("ps aux", 0o555, False),
                                                      ("crontab -l", 0o4555, False)])
def test_a_quiet_refusal_is_known_by_the_programs_own_file(tmp_path, monkeypatch, command, mode_bits, told):
    """A `ps` without the bit (a Mac's own build of another one) starts, so its silence is its answer."""
    program = tmp_path / command.split()[0]
    program.write_text("#!/bin/sh\n")
    program.chmod(mode_bits)
    monkeypatch.setattr(command_sandbox, "path_so_far", lambda: str(tmp_path))
    result = {"ok": False, "exit_code": 1, "sandbox": "workspace", "stdout": "", "stderr": ""}
    assert command_sandbox.asked_what_runs(result, command) is told
