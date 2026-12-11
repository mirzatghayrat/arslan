"""L6 (#1266): background commands, as Claude Code's (run_in_background, a move at the time limit, a list with Stop,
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

import pytest

from server.services import background_tasks, permissions, terminal_exec, tool_outputs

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


async def _ended(task_id: str, within: float = 20.0):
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


def _group_gone(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except (ProcessLookupError, PermissionError):
        return True
    return False


# ── #1252: `cmd &` ─────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_command_that_backgrounds_work_returns_when_its_shell_ends(tmp_path):
    began = time.monotonic()
    out = await terminal_exec.run("sleep 6 & echo hi", cwd=tmp_path, timeout_s=30)
    took = time.monotonic() - began
    assert took < 4.5, took                    # it waited for the sleep (to the time limit) before #1252
    assert out["ok"] is True and out["stdout"].strip() == "hi" and out.get("output_held") is True
    assert terminal_exec.HELD_OUTPUT_NOTE in out["note"]
    if sys.platform == "darwin":                 # #1208's notice names it (macOS's process table)
        assert out["left_running"][0]["command"] == "sleep 6"
    for _ in range(100):                       # the sleep ends by itself and its pipe closes (nothing is signalled)
        if not terminal_exec._draining:
            break
        await asyncio.sleep(0.1)
    assert not terminal_exec._draining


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
    assert time.monotonic() - began < 8
    assert out["stdout"].strip() == "hi" and terminal_exec.UNREAD_LEFT_NOTE in out["note"]
    assert "output_held" not in out


# ── run_in_background ────────────────────────────────────────────────────────────────────────────────────────────────

SERVE = ("python3 -c \"import time, sys\nprint('ready', flush=True)\nfor i in range({n}):\n"
         "    time.sleep(0.2); print('tick', i, flush=True)\nsys.exit({code})\"")


async def test_run_in_background_returns_at_once_lists_it_and_its_end_wakes_one_turn(wired):
    began = time.monotonic()
    out = await _run({"command": SERVE.format(n=10, code=3), "run_in_background": True})
    assert time.monotonic() - began < 5
    assert out["ok"] is True and out["background_task"] and out["state"] == "running" and out["exit_code"] is None
    assert "running in the background" in out["summary"] and out["log"]
    task_id = out["background_task"]
    listed = background_tasks.listed(CONV)["tasks"]
    assert [row["id"] for row in listed] == [task_id] and listed[0]["origin"] == "model"
    assert background_tasks.listed("another")["tasks"] == []
    task = await _ended(task_id)
    assert task.state == "exited" and task.exit_code == 3
    text = open(out["log"]).read()
    assert "ready" in text and "tick 9" in text
    assert wired["posted"] == [(task_id, background_tasks.ended_note(task))]
    assert "exit code 3" in wired["posted"][0][1]
    assert wired["woken"] == [task_id]


async def test_the_process_tool_reads_what_is_new_and_stops_it(wired):
    from server.registry.executors import ProcessExecutor
    out = await _run({"command": SERVE.format(n=400, code=0), "run_in_background": True})
    task_id = out["background_task"]
    await asyncio.sleep(1.0)
    first = await ProcessExecutor().execute({"action": "read", "id": task_id})
    assert first["ok"] and "ready" in first["output"]
    await asyncio.sleep(0.6)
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
    await _ended(task.id)
    assert task.state == "stopped" and _group_gone(group)
    assert "the user stopped it" in wired["posted"][0][1] and wired["woken"] == []


# ── the move at the time limit ───────────────────────────────────────────────────────────────────────────────────────

async def test_a_command_still_running_at_its_time_limit_moves_to_the_background(wired):
    command = ("python3 -c \"import time\nprint('started', flush=True)\ntime.sleep(7)\nprint('finished', "
               "flush=True)\"")
    began = time.monotonic()
    out = await _run({"command": command, "timeout_s": 5})
    assert 4.5 < time.monotonic() - began < 9
    assert out["ok"] is True and out["moved"] is True and "started" in out["stdout"]
    assert out["note"].startswith("Command did not complete within its 5 s time limit and was moved to the "
                                  f"background as {out['background_task']}.")
    task = await _ended(out["background_task"])
    assert task.state == "exited" and task.exit_code == 0 and task.origin == "moved"
    assert "finished" in open(out["log"]).read()
    assert wired["woken"] == [task.id]


async def test_sleep_is_stopped_at_its_time_limit_not_moved(wired):
    out = await _run({"command": "sleep 8", "timeout_s": 5})
    assert out.get("code") == "time_limit" and "background_task" not in out
    assert background_tasks.listed(CONV)["tasks"] == []


async def test_a_stopped_turn_stops_its_foreground_command_before_any_move(wired):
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


@pytest.mark.parametrize("hold", ["git_config", "unread"])
async def test_nothing_outlives_the_call_under_git_config_or_when_unread(wired, hold):
    var = terminal_exec.GIT_CONFIG if hold == "git_config" else terminal_exec.UNREAD
    token = var.set(True)
    try:
        refused = await _run({"command": "sleep 30", "run_in_background": True})
        assert refused["ok"] is False and refused["code"] == "no_background" and refused["not_started"] is True
        assert background_tasks.movable("python3 -c 1") is False
    finally:
        var.reset(token)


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
    assert wired["posted"] == [] and not background_tasks._record_file().exists()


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
        assert ours.wait(timeout=5) == -signal.SIGKILL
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
    assert rows == [{"id": task.id, "group": task.group, "started": task.group_started}]
    await background_tasks.stop(task, by="user")
    await _ended(task.id)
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
