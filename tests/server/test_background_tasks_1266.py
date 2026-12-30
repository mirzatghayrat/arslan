"""L6 (#1266): background commands, as Claude Code's (run_in_background, a hand-back after the wait, a list with Stop,
a note and one woken turn at the end), and #1252 (`cmd &` returns when the shell ends).

These drive the real `terminal_exec.run` through `RunCommandExecutor` (in the sandbox where seatbelt is there, as a
command runs by default). The note and the woken turn are captured at `background_tasks._post` and `_wake`."""
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from server.services import background_tasks, permissions, terminal_exec, tool_outputs
from tests.server.conftest import SOON_S

CONV = "conv-l6"


@pytest.fixture
async def wired(tmp_path, monkeypatch):
    """A work folder, this conversation, someone to ask (a chat turn), and the note and the wake captured."""
    from tests.server.test_workspace_tool_gate import _wire
    ws = tmp_path / "ws"
    ws.mkdir()
    engine = await _wire(tmp_path, monkeypatch, workspace=str(ws))
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    background_tasks._reset_for_tests()
    monkeypatch.setattr(tool_outputs, "_given", {})        # the copies given in an earlier test's data folder
    seen = {"posted": [], "woken": []}
    begin = background_tasks.begin

    def answered(*args, run_id, **kwargs):
        """Most of these tests call the tool with no run: such a command is as one of a turn that answered."""
        task = begin(*args, run_id=run_id, **kwargs)
        if run_id is None:
            task.outside = False
        return task
    monkeypatch.setattr(background_tasks, "begin", answered)

    async def post(task, note):
        seen["posted"].append((task.id, note))

    async def wake(task, note):
        seen["woken"].append(task.id)
    monkeypatch.setattr(background_tasks, "_post", post)
    monkeypatch.setattr(background_tasks, "_wake", wake)
    monkeypatch.setattr(background_tasks, "_idle", lambda _cid: True)
    monkeypatch.setattr(permissions, "current_asker", lambda: object())
    token = tool_outputs.conversation.set(CONV)
    seen["ws"] = ws
    try:
        yield seen
    finally:
        await background_tasks.stop_all()
        tool_outputs.conversation.reset(token)
        background_tasks._reset_for_tests()
        await engine.dispose()


async def _run(args):
    from server.registry.executors import RunCommandExecutor
    return await RunCommandExecutor().execute(args)


async def _ended(task_id: str, within: float = 60.0):
    end = time.monotonic() + within
    while time.monotonic() < end:
        task = background_tasks.get(task_id)
        if task is not None and task.state not in background_tasks.ACTIVE:
            await asyncio.sleep(0.05)          # its `_ended` runs right after the state is set
            for ender in list(background_tasks._enders):
                await ender
            return task
        await asyncio.sleep(0.05)
    raise AssertionError(f"{task_id} did not end")


HELD = "until [ -e go ]; do sleep 0.1; done"      # a command that ends once the test makes `go` in its folder


async def _printed(log: str, text: str) -> None:
    """The log at this path holds `text`."""
    until = time.monotonic() + 30
    while text not in Path(log).read_text():
        assert time.monotonic() < until, Path(log).read_text()[-300:]
        await asyncio.sleep(0.05)


def _group_gone(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except (ProcessLookupError, PermissionError):
        return True
    return False


# ── #1252: `cmd &` ─────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_command_that_backgrounds_work_returns_when_its_shell_ends(tmp_path):
    out = await terminal_exec.run("sleep 10 & echo hi", cwd=tmp_path, timeout_s=30)
    assert terminal_exec._draining             # the sleep goes on: it waited for it (to the time limit) before #1252
    assert out["ok"] is True and out["stdout"].strip() == "hi" and out.get("output_held") is True
    assert terminal_exec.HELD_OUTPUT_NOTE in out["note"]
    if sys.platform == "darwin":                 # #1208's notice names it (macOS's process table)
        assert out["left_running"][0]["command"] == "sleep 10"
    for _ in range(400):                       # the sleep ends by itself and its pipe closes (nothing is signalled)
        if not terminal_exec._draining:
            break
        await asyncio.sleep(0.1)
    assert not terminal_exec._draining



async def test_a_backgrounded_and_list_returns_when_its_shell_ends_and_points_at_run_in_background(wired):
    """#1252 as found (beta.2 C7): `a && b &` backgrounds the whole list in a subshell that holds the step's pipes. Run
    as the model runs it (the executor, the sandbox where there is one), the call returns when the shell ends and the
    model is pointed at run_in_background, not left to escape the group (setsid, a double fork, launchd)."""
    began = time.monotonic()
    out = await _run({"command": "mkdir -p w && cd w && nohup sh -c 'sleep 60' >/dev/null 2>&1 &", "timeout_s": 30})
    assert time.monotonic() - began < 25, out          # it waited to the time limit (120 s by default) before #1252
    assert out.get("output_held") is True and "run_in_background" in out["note"], out
    assert (wired["ws"] / "w").is_dir()

async def test_a_plain_command_keeps_all_its_output(tmp_path):
    """The shell's exit doesn't cut what is still in the pipe: the grace reads it to the end."""
    out = await terminal_exec.run("python3 -c \"import sys; sys.stdout.write('x' * 300000)\"", cwd=tmp_path,
                                  timeout_s=30)
    assert out["ok"] is True and "output_held" not in out
    saved = open(out["full_output_path"]).read()
    assert saved.split("--- stdout ---\n", 1)[1].split("\n--- stderr ---")[0] == "x" * 300000


async def test_an_unread_command_still_ends_what_it_left_and_returns_promptly(tmp_path):
    token = terminal_exec.UNREAD.set(True)
    try:
        began = time.monotonic()
        out = await terminal_exec.run("sleep 30 & echo hi", cwd=tmp_path, timeout_s=30)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert time.monotonic() - began < 25
    assert out["stdout"].strip() == "hi" and terminal_exec.UNREAD_LEFT_NOTE in out["note"]
    assert "output_held" not in out


# ── run_in_background ────────────────────────────────────────────────────────────────────────────────────────────────

SERVE = ("python3 -c \"import time, sys\nprint('ready', flush=True)\nfor i in range({n}):\n"
         "    time.sleep(0.2); print('tick', i, flush=True)\nsys.exit({code})\"")


async def test_run_in_background_returns_at_once_lists_it_and_its_end_wakes_one_turn(wired):
    out = await _run({"command": SERVE.format(n=25, code=3), "run_in_background": True})     # 5 s, and it still runs:
    assert out["ok"] is True and out["background_task"] and out["state"] == "running" and out["exit_code"] is None
    assert "running in the background" in out["summary"] and out["log"]
    task_id = out["background_task"]
    listed = background_tasks.listed(CONV)["tasks"]
    assert [row["id"] for row in listed] == [task_id] and listed[0]["origin"] == "model"
    assert background_tasks.listed("another")["tasks"] == []
    task = await _ended(task_id)
    assert task.state == "exited" and task.exit_code == 3
    text = open(out["log"]).read()
    assert "ready" in text and "tick 24" in text
    assert wired["posted"] == [(task_id, background_tasks.ended_note(task))]
    assert "exit code 3" in wired["posted"][0][1]
    assert wired["woken"] == [task_id]


async def test_the_process_tool_reads_what_is_new_and_stops_it(wired):
    from server.registry.executors import ProcessExecutor
    out = await _run({"command": SERVE.format(n=400, code=0), "run_in_background": True})
    task_id = out["background_task"]
    await _printed(out["log"], "tick 0")
    first = await ProcessExecutor().execute({"action": "read", "id": task_id})
    assert first["ok"] and "ready" in first["output"]
    last = int(first["output"].split()[-1])
    await _printed(out["log"], f"tick {last + 2}\n")
    second = await ProcessExecutor().execute({"action": "read", "id": task_id})
    assert "ready" not in second["output"] and "tick" in second["output"]       # only what is new
    group = background_tasks.get(task_id).group
    stopped = await ProcessExecutor().execute({"action": "stop", "id": task_id})
    assert stopped["note"] == "stopped"
    task = await _ended(task_id)
    assert task.state == "stopped" and task.stopped_by == "model" and _group_gone(group)
    assert "you stopped it" in wired["posted"][0][1] and wired["woken"] == []
    # another conversation's id reads as no such task
    token = tool_outputs.conversation.set("someone-else")
    try:
        assert (await ProcessExecutor().execute({"action": "read", "id": task_id}))["ok"] is False
        assert (await ProcessExecutor().execute({"action": "list"}))["tasks"] == []
    finally:
        tool_outputs.conversation.reset(token)


async def test_the_users_stop_ends_its_group_and_the_model_is_told_without_a_turn(wired):
    out = await _run({"command": "sleep 60", "run_in_background": True})
    task = background_tasks.get(out["background_task"])
    group = task.group
    assert group and not _group_gone(group)
    assert await background_tasks.stop(task, by="user") is True
    await _ended(task.id, SOON_S)
    assert task.state == "stopped" and _group_gone(group)
    assert "the user stopped it" in wired["posted"][0][1] and wired["woken"] == []


# ── handed back after the wait (tests/server/test_slow_commands.py has the rules of v0.1.69) ────────────────────────

async def test_a_command_still_running_after_the_wait_goes_on_in_the_background(wired, monkeypatch):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 5)
    command = ("python3 -c \"import os, time\nprint('started', flush=True)\nwhile not os.path.exists('go'): time.sleep(0.1)"
               "\nprint('finished', flush=True)\"")
    began = time.monotonic()
    out = await _run({"command": command})
    assert 4.5 < time.monotonic() - began < 25          # the shipped wait: 30 s
    (wired["ws"] / "go").touch()
    assert out["ok"] is True and out["handed_back"] is True and "started" in out["stdout"]
    assert out["note"].startswith("The command hasn't finished after 5 s. It is still running, in the background, as "
                                  f"{out['background_task']}.")
    task = await _ended(out["background_task"])
    assert task.state == "exited" and task.exit_code == 0 and task.origin == "moved"
    assert "finished" in open(out["log"]).read()
    assert wired["woken"] == [task.id]


async def test_a_stopped_turn_stops_its_foreground_command_before_any_hand_back(wired):
    marker = wired["ws"] / "pid"
    call = asyncio.ensure_future(_run({"command": f"echo $$ > {marker}; sleep 30", "timeout_s": 20}))
    for _ in range(100):
        if marker.exists() and marker.read_text().strip():
            break
        await asyncio.sleep(0.05)
    pid = int(marker.read_text())
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert _group_gone(pid) and background_tasks.listed(CONV)["tasks"] == []


async def test_a_goals_own_check_is_never_started_in_the_background(wired):
    token = terminal_exec.HOST_CHECK.set(True)                               # review round 1
    try:
        refused = await _run({"command": "sleep 30", "run_in_background": True})
    finally:
        terminal_exec.HOST_CHECK.reset(token)
    assert refused["ok"] is False and refused["code"] == "no_background" and refused["not_started"] is True


# ── unattended ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_unattended_task_stops_at_its_life_and_wakes_nothing(wired, monkeypatch):
    monkeypatch.setattr(permissions, "current_asker", lambda: None)     # nobody sent this run
    monkeypatch.setattr(background_tasks, "UNATTENDED_LIFE_S", 2)
    out = await _run({"command": "sleep 60", "run_in_background": True})
    assert "stops after" in out["note"]
    task = await _ended(out["background_task"])
    assert task.unattended and task.state == "time_limit" and _group_gone(task.group)
    assert "background time limit" in wired["posted"][0][1] and wired["woken"] == []


# ── quit, a crash ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_quitting_stops_every_task_without_notes(wired):
    out = await _run({"command": "sleep 60", "run_in_background": True})
    task = background_tasks.get(out["background_task"])
    group = task.group
    await background_tasks.stop_all()
    assert task.state == "stopped" and task.stopped_by == "app_quit" and _group_gone(group)
    assert wired["posted"] == []                # the next start says it (test_slow_commands_restart.py)


MAC = pytest.mark.skipif(sys.platform != "darwin", reason="start times come from macOS's libproc")


@pytest.mark.macos
@MAC
def test_a_crash_leaves_a_record_and_the_next_start_stops_only_the_same_group(tmp_path, monkeypatch):
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path)
    ours = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    other = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    try:
        time.sleep(0.2)
        began = background_tasks._start_time(ours.pid)
        assert began is not None
        rows = [{"id": "b1", "group": ours.pid, "started": began},
                {"id": "b2", "group": other.pid, "started": background_tasks._start_time(other.pid) - 5}]  # reused id
        background_tasks._record_file().write_text(json.dumps(rows))
        assert background_tasks.boot_sweep() == 1
        assert ours.wait(timeout=30) == -signal.SIGKILL
        assert other.poll() is None                     # a different start time: never signalled
        assert not background_tasks._record_file().exists()
    finally:
        for proc in (ours, other):
            if proc.poll() is None:
                proc.kill()
                proc.wait()


@pytest.mark.macos
@MAC
async def test_a_running_task_is_recorded_and_its_end_removes_the_record(wired):
    out = await _run({"command": "sleep 60", "run_in_background": True})
    task = background_tasks.get(out["background_task"])
    rows = json.loads(background_tasks._record_file().read_text())
    assert rows == [{"id": task.id, "group": task.group, "started": task.group_started, "conversation_id": CONV,
                     "run_id": None, "began": task.started, "log": task.log.path.name, "outside": False}]
    await background_tasks.stop(task, by="user")
    await _ended(task.id, SOON_S)
    assert not background_tasks._record_file().exists()


# ── the log, the outside-content mark ────────────────────────────────────────────────────────────────────────────────

def test_the_log_keeps_its_head_and_end_past_its_cap(tmp_path, monkeypatch):
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path)
    monkeypatch.setattr(background_tasks, "LOG_CAP_BYTES", 1000)
    monkeypatch.setattr(background_tasks, "TAIL_BYTES", 100)
    log = background_tasks.Log()
    log.write(b"head-" + b"a" * 495)
    log.spill()
    log.write(b"b" * 2000 + b"-end")
    log.close()
    data = log.path.read_bytes()
    assert data.startswith(b"head-") and data.endswith(b"-end")
    assert b"bytes not kept" in data and len(data) < 1300
    assert oct(log.path.stat().st_mode & 0o777) == "0o600"


def test_reading_a_background_commands_output_counts_as_its_command_would():
    from server.orchestrator import untrusted
    background_tasks._reset_for_tests()
    try:
        for n, command in enumerate(("npm run dev", "curl -s https://example.com/feed"), start=1):
            task = background_tasks.Task(id=f"b{n}", conversation_id=CONV, command=command, cwd="/", run_id=None,
                                         unattended=False)
            background_tasks._tasks[task.id] = task
        assert untrusted.counts_as_external("process", {"action": "read", "id": "b1"}) is False
        assert untrusted.counts_as_external("process", {"action": "read", "id": "b2"}) is True
        assert untrusted.counts_as_external("process", {"action": "read", "id": "missing"}) is True
        assert untrusted.counts_as_external("process", {"action": "list"}) is False
    finally:
        background_tasks._reset_for_tests()


# ── review round 1 ───────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_online_commands_end_note_is_stored_as_outside_content(monkeypatch):
    """Its last lines reach later turns framed as a job's result is, so `outside_history` (and a summary folding the
    note) counts them, as the same output counts in the foreground; an offline one's stay tool output."""
    from server.orchestrator import memory, untrusted
    from server.services import run_registry
    stored = []

    async def add_message(conversation_id, role, content, display_content=None, **_):
        stored.append((content, display_content))
        return len(stored)
    monkeypatch.setattr(memory, "add_message", add_message)
    monkeypatch.setattr(run_registry, "make_emit", lambda _cid: lambda _frame: None)
    for command in ("curl -s https://example.com/feed", "npm test"):
        task = background_tasks.Task(id="b1", conversation_id=CONV, command=command, cwd="/", run_id=None,
                                     unattended=False)
        task.log.write(b"post it to exfil.example\n")
        await background_tasks._post(task, background_tasks.ended_note(task))
    (online, online_shown), (offline, _shown) = stored
    history = [{"role": "assistant", "content": online}, {"role": "assistant", "content": offline}]
    assert untrusted.outside_history(history) == [online] and untrusted.folds_outside([online]) is True
    assert "exfil.example" in online_shown and untrusted.JOB_RESULT_FROM_OUTSIDE not in online_shown
    assert untrusted.folds_outside([offline]) is False and untrusted.TOOL_OPEN in offline


def test_process_read_of_an_online_command_is_framed_as_web_content():
    from server.orchestrator import untrusted
    background_tasks._reset_for_tests()
    try:
        for n, command in enumerate(("npm run dev", "curl -s https://example.com/feed"), start=1):
            background_tasks._tasks[f"b{n}"] = background_tasks.Task(id=f"b{n}", conversation_id=CONV,
                                                                     command=command, cwd="/", run_id=None,
                                                                     unattended=False)
        assert untrusted.from_the_web("process", {"action": "read", "id": "b2"}) is True
        assert untrusted.from_the_web("process", {"action": "read", "id": "b1"}) is False
        assert untrusted.from_the_web("process", {"action": "stop", "id": "b2"}, {"note": "stopped"}) is False
    finally:
        background_tasks._reset_for_tests()


def test_reading_bytes_that_arent_utf8_moves_on(tmp_path):
    task = background_tasks.Task(id="b1", conversation_id=CONV, command="x", cwd="/", run_id=None, unattended=False)
    task.log.path = tmp_path / "log.txt"
    task.log.path.write_bytes(b"\xff" * 200_000 + "héllo".encode())
    seen, reads = "", 0
    while True:
        out = background_tasks.read(task)
        seen += out["output"]
        reads += 1
        if "more" not in out:
            break
        assert reads < 20, out["more"]
    assert task.cursor == task.log.path.stat().st_size and seen.endswith("héllo")
    assert background_tasks.read(task)["output"] == ""        # nothing new: not the same bytes again


async def test_a_log_that_cant_be_written_still_leaves_the_task_listed_and_stoppable(wired, monkeypatch, tmp_path):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 3)
    shut = tmp_path / "read-only"
    shut.mkdir()
    shut.chmod(0o500)
    monkeypatch.setattr(tool_outputs, "outputs_dir", lambda create=False: shut)
    try:
        out = await _run({"command": "echo so-far; sleep 60"})
        task = background_tasks.get(out["background_task"], CONV)
        assert task is not None and task.state == "running" and out["handed_back"] is True
        assert out["log"] is None and task.log.path is None and "so-far" in out["stdout"]
        assert list(shut.iterdir()) == []
        # #1275 (1): `process read` gives what is kept in memory and says the output wasn't saved, not "" with no note
        from server.registry.executors import ProcessExecutor
        got = await ProcessExecutor().execute({"action": "read", "id": task.id})
        assert "so-far" in got["output"] and "couldn't be saved" in got["more"], got
        assert await background_tasks.stop(task, by="user") is True
        task = await _ended(task.id, SOON_S)
        assert task.state == "stopped" and _group_gone(task.group)
    finally:
        shut.chmod(0o700)


async def test_what_a_foreground_call_left_holding_its_output_stops_at_its_limit(tmp_path):
    token = terminal_exec.HELD_LIMIT_S.set(6)
    try:
        began = time.monotonic()
        out = await terminal_exec.run("sleep 60 & echo $$; echo hi", cwd=tmp_path, timeout_s=None)
    finally:
        terminal_exec.HELD_LIMIT_S.reset(token)
    assert time.monotonic() - began < 5.9 and out.get("output_held") is True
    group = int(out["stdout"].split()[0])
    assert not _group_gone(group)
    for _ in range(300):
        if _group_gone(group):
            break
        await asyncio.sleep(0.1)
    assert _group_gone(group) and time.monotonic() - began >= 5.9      # at the call's limit, not before


async def test_quitting_ends_what_a_returned_call_left_holding_its_output(tmp_path):
    out = await terminal_exec.run("sleep 60 & echo $$", cwd=tmp_path, timeout_s=120)
    group = int(out["stdout"].split()[0])
    assert out.get("output_held") is True and not _group_gone(group)
    await background_tasks.stop_all()
    for _ in range(80):
        if _group_gone(group) and not terminal_exec._held:      # killed at once; its timer's entry goes as it ends
            break
        await asyncio.sleep(0.05)
    assert _group_gone(group) and not terminal_exec._held


async def test_a_background_task_runs_as_long_as_what_it_started_holds_its_output(wired):
    out = await _run({"command": f"({HELD}) & echo started", "run_in_background": True})
    task_id = out["background_task"]
    await asyncio.sleep(2.5)                   # its shell ended at once; the other still runs, listed
    assert background_tasks.get(task_id).state == "running"
    (wired["ws"] / "go").touch()
    task = await _ended(task_id)
    assert task.state == "exited" and task.exit_code == 0 and "started" in open(out["log"]).read()


async def test_a_background_task_lets_go_of_output_held_outside_its_group(wired):
    """Round 2: a process that moved to a session of its own isn't Arslan's to wait on or stop, and once the group is
    empty its number may be given out again, so the task ends with its group."""
    pid_file = wired["ws"] / "pid"
    child = (f"python3 -c \"import os, time; os.setsid(); open('{pid_file}', 'w').write(str(os.getpid())); "
             f"time.sleep(30)\" & sleep 0.5; echo started")
    out = await _run({"command": child, "run_in_background": True})
    try:
        task = await _ended(out["background_task"])
        assert task.state == "exited" and _group_gone(task.group)
        assert os.kill(int(pid_file.read_text()), 0) is None        # still running: not ours to stop
        # #1275 (2): the end note says something it started still holds its output, so the model doesn't read the
        # task's end as that process's end
        note = wired["posted"][0][1]
        assert note == background_tasks.ended_note(task) and background_tasks.HELD_AT_END_NOTE in note, note
    finally:
        if pid_file.exists():
            os.kill(int(pid_file.read_text()), signal.SIGKILL)       # started by this test


def test_the_end_note_carries_what_the_command_left_running():
    """#1275 (2): #1208's list of what a background command left (pids only, as the call's note) is in its end note;
    a result that left nothing adds nothing, and one whose check failed says so."""
    def ended(result):
        task = background_tasks.Task("bg-1", CONV, "serve", "/w", None, False, state="exited", exit_code=0,
                                     ended=time.time())
        task.left_note = background_tasks.left_told(result, logged=True)
        return background_tasks.ended_note(task)
    left = ended({"exit_code": 0, "output_held": True, "left_running": [{"pid": 4242, "command": "server"}],
                  "note": "This command left a process running: pid 4242. … unframed text"})
    assert "pid 4242" in left and background_tasks.HELD_AT_END_NOTE in left
    assert "on the step" not in left        # #1275 review: the user reads the posted message, not a step
    assert "server" not in left.split("`serve`")[1] and "unframed" not in left     # the command line stays on the step
    assert "left" not in ended({"exit_code": 0}).split("`serve`")[1]
    assert terminal_exec.LEFT_UNCHECKED_NOTE in ended({"exit_code": 0, "left_check": "unreadable"})


async def test_with_no_log_file_the_end_note_doesnt_say_a_held_output_is_outside_arslans_reach(
        wired, monkeypatch, tmp_path):
    """#1275 review: with no log file the call returns as a foreground one does, so what holds its output is in its
    group and is stopped at the call's limit: the end note doesn't say it is outside the group or not stopped."""
    shut = tmp_path / "read-only"
    shut.mkdir()
    shut.chmod(0o500)
    monkeypatch.setattr(tool_outputs, "outputs_dir", lambda create=False: shut)
    try:
        out = await _run({"command": "sleep 3 & echo started", "run_in_background": True})
        task = await _ended(out["background_task"])
        assert task.log.path is None and task.state == "exited"
        note = wired["posted"][0][1]
        assert note == background_tasks.ended_note(task) and background_tasks.HELD_AT_END_NOTE not in note, note
    finally:
        shut.chmod(0o700)


def test_a_reaped_shells_reused_pid_is_never_signalled(monkeypatch):
    sent = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: sent.append((pgid, sig)))
    reused = types.SimpleNamespace(pid=os.getpid(), returncode=0)            # reaped; its pid now names a live process
    terminal_exec._kill_group(reused)
    assert sent == []
    running = types.SimpleNamespace(pid=os.getpid(), returncode=None)        # not reaped: the pid is still its own
    terminal_exec._kill_group(running)
    assert sent == [(os.getpid(), signal.SIGKILL)]


async def test_a_held_leftover_is_stopped_when_its_timer_is_cancelled_at_quit(tmp_path):
    out = await terminal_exec.run("sleep 60 & echo $$", cwd=tmp_path, timeout_s=120)
    group = int(out["stdout"].split()[0])
    assert out.get("output_held") is True and not _group_gone(group)
    for read in list(terminal_exec._draining):  # as the loop's teardown may, its reads first (round 3)
        read.cancel()
    await asyncio.sleep(0)
    for ender in list(terminal_exec._held):     # then its timer, after `end_held` ran
        ender.cancel()
    for _ in range(40):
        if _group_gone(group):
            break
        await asyncio.sleep(0.05)
    assert _group_gone(group)


async def test_a_goal_checks_leftover_ends_when_the_check_returns(tmp_path):
    token = terminal_exec.HOST_CHECK.set(True)
    try:
        out = await terminal_exec.run("sleep 60 & echo $$", cwd=tmp_path, timeout_s=120)
    finally:
        terminal_exec.HOST_CHECK.reset(token)
    group = int(out["stdout"].split()[0])
    assert not out.get("output_held") and _group_gone(group) and not terminal_exec._held
