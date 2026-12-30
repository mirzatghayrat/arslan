"""v0.1.69, docs/specs/2026-12-23-slow-commands.md, rule 6: a command that was still running when the server stopped
is told once, in its conversation, at the next start.

A real command of a real turn, then the end of the server played through: after a crash nothing of the old server runs
any more, what it kept in memory is gone, and the next start has only the disk."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
import sys
import time

import pytest

from server.db import session as db_session
from server.orchestrator import memory
from server.services import background_tasks, run_redact, sub_sessions, tool_outputs
from server.ws import arslan as ws_arslan
from tests.server.test_background_tasks_1266 import CONV, HELD, _group_gone, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick  # noqa: F401 — a fixture
from tests.server.test_task_grants_end_with_their_task import _boot_until_the_seeders
from tests.server.test_slow_commands_reply import frames, line, reply, told  # noqa: F401 — a fixture

POST = background_tasks._post                    # `wired` replaces it
COMMAND = "sleep 60; echo Zebra"
FAILS = f"{HELD}; exit 3"         # with `ends_in_a_wait`
MAC = pytest.mark.skipif(sys.platform != "darwin", reason="start times come from macOS's libproc")


@pytest.fixture
async def running(frames, monkeypatch):  # noqa: F811
    """A turn has ended, and its command runs on."""
    monkeypatch.setattr(background_tasks, "_post", POST)
    await reply(Model([("run_command", {"command": COMMAND})]))
    task = background_tasks.get("b1")
    assert task.state == "running"
    yield task
    if not task.future.done():
        task.future.cancel()
        await asyncio.wait({task.future})
        await asyncio.sleep(0)                  # its end is a task of its own (`_ending`): not left to a closed loop
        await background_tasks.stop_all()


def crash(monkeypatch) -> None:
    async def gone(_task):
        pass
    monkeypatch.setattr(background_tasks, "_ended", gone)
    forgotten(monkeypatch)


def forgotten(monkeypatch) -> None:
    background_tasks._reset_for_tests()
    monkeypatch.setattr(run_redact, "_erased", set())


async def start() -> None:
    """What `main.lifespan` does with them, in its order."""
    background_tasks.boot_sweep()
    await background_tasks.tell_left()


def record() -> list[dict]:
    path = background_tasks._record_file()
    return json.loads(path.read_text()) if path.exists() else []


async def ends() -> list[dict]:
    return [row for row in await ws_arslan._history(CONV) if row.get("background_end")]


async def kill(task) -> None:
    os.killpg(task.group, signal.SIGKILL)
    await asyncio.wait({task.future}, timeout=10)


@pytest.mark.macos
@MAC
async def test_a_crash_is_told_once_and_the_command_that_outlived_it_is_stopped(running, monkeypatch):
    running.started = time.time() - 7200            # the Mac may have been off for most of that
    background_tasks._write_records()
    async with db_session.AsyncSessionLocal() as db:
        from server.db.models import RunStep
        step = await db.get(RunStep, (await _step_id(db)))
        step.ref = {**step.ref, "unfinished": {**step.ref["unfinished"], "started": running.started}}
        await db.commit()
    crash(monkeypatch)
    await start()
    assert _group_gone(running.group) and record() == []
    [end] = await ends()
    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(running.started))
    assert end["content"].startswith(
        f"Background command b1 (`{COMMAND}`): it was still running when Arslan stopped, and it was stopped "
        f"when Arslan started again. It had been running since {since}. What it printed until then is in ")
    assert end["background_end"]["stopped_by"] == "next_start" and end["background_end"]["ran_s"] is None
    assert not re.search(r"\d (s|min|h)\b", end["content"])                  # no length nobody measured
    [under] = await line()
    assert told([under]) == [(COMMAND, "stopped", "next_start")] and under["ran_s"] is None
    # The model reads the same at its next turn there
    context = (await memory.assemble_working_context(CONV))["history"]
    assert any("it was stopped when Arslan started again" in m["content"] for m in context)
    forgotten(monkeypatch)
    await start()
    assert len(await ends()) == 1


async def _step_id(db) -> int:
    from sqlalchemy import select

    from server.db.models import RunStep
    return await db.scalar(select(RunStep.id).where(RunStep.kind == "tool_call"))


async def test_one_that_was_gone_already_is_told_as_unseen_never_as_finished(running, monkeypatch):
    crash(monkeypatch)
    await kill(running)
    await start()
    [end] = await ends()
    assert ("it was no longer found when Arslan started again, and how it ended wasn't seen: it may have finished, "
            "or left something running. It had started at ") in end["content"]
    assert "exit code" not in end["content"] and "stopped" not in end["content"]
    assert (end["background_end"]["state"], end["background_end"]["stopped_by"]) == ("stopped", "app_gone")
    assert told(await line()) == [(COMMAND, "stopped", "app_gone")] and record() == []


@pytest.mark.macos
@MAC
async def test_one_whose_group_id_is_another_programs_now_is_told_and_that_program_goes_on(running, monkeypatch):
    crash(monkeypatch)
    rows = record()
    rows[0]["started"] -= 5
    background_tasks._record_file().write_text(json.dumps(rows))
    await start()
    assert not _group_gone(running.group)
    assert [end["background_end"]["stopped_by"] for end in await ends()] == ["app_gone"]


async def test_a_quit_is_told_at_the_next_start_with_how_long_it_ran(running, monkeypatch):
    await background_tasks.stop_all()
    assert await ends() == []
    forgotten(monkeypatch)
    await start()
    [end] = await ends()
    assert "it was stopped when Arslan closed, after" in end["content"] and 0 < end["background_end"]["ran_s"] < 60
    assert told(await line()) == [(COMMAND, "stopped", "app_quit")] and record() == []


@pytest.mark.parametrize("ending", ["a quit", "a crash"])
@pytest.mark.parametrize("mode", ["outside", "workspace", None])
async def test_one_that_ran_offline_is_told_so_at_the_next_start(running, monkeypatch, mode, ending):
    from server.services import terminal_exec
    if mode:
        running.mode, running.offline = mode, True
        background_tasks._write_records()
    if ending == "a quit":
        await background_tasks.stop_all()
        forgotten(monkeypatch)
    else:
        crash(monkeypatch)
        await kill(running)
    await start()
    [end] = await ends()
    how = {"outside": terminal_exec.RAN_OFFLINE_OUTSIDE, "workspace": terminal_exec.RAN_OFFLINE_INSIDE}.get(mode)
    assert end["content"].count(f"{how}.") == 1 if how else "network off" not in end["content"]


@pytest.mark.parametrize("kind, which", [("unread", "Arslan can't fully read"), ("git_config", "that runs alone")])
async def test_the_hour_is_told_at_the_next_start_with_the_kind_it_is_for(running, monkeypatch, kind, which):
    running.alone, running.hour, running.limit_s = kind, True, 3600
    await background_tasks.stop_all()                   # not said yet: on record
    rows = record()
    rows[0] |= {"state": "time_limit", "stopped_by": None}
    background_tasks._record_file().write_text(json.dumps(rows))
    forgotten(monkeypatch)
    await start()
    [end] = await ends()
    assert f"it was stopped at its time limit (60 min), which every command {which} has" in end["content"]


async def test_an_end_whose_message_was_lost_is_told_at_the_next_start(running, monkeypatch):
    """It ended by itself, and the server died before that was said."""
    async def lost(*_args, **_kw):
        raise OSError("disk full")
    monkeypatch.setattr(background_tasks, "_post", lost)
    await background_tasks.stop(running, by="user")
    await asyncio.wait({running.ender})
    assert [row["state"] for row in record()] == ["stopped"]
    forgotten(monkeypatch)
    monkeypatch.setattr(background_tasks, "_post", POST)
    await start()
    [end] = await ends()
    assert "the user stopped it after" in end["content"] and record() == []


@pytest.mark.parametrize("fails", ["_post", "_put"])
async def test_a_crash_while_it_is_being_told_neither_loses_nor_repeats_it(running, monkeypatch, fails):
    crash(monkeypatch)
    await kill(running)

    def dies(*_args, **_kw):
        raise OSError("the server died here")
    with monkeypatch.context() as patch:
        patch.setattr(background_tasks, fails, dies)
        await start()
    assert len(await ends()) == (0 if fails == "_post" else 1) and len(record()) == 1
    forgotten(monkeypatch)
    await start()
    assert len(await ends()) == 1 and record() == []
    assert told(await line()) == [(COMMAND, "stopped", "app_gone")]


async def test_a_run_erased_while_its_command_ran_leaves_only_what_stops_the_command(running, monkeypatch):
    await run_redact.redact_run(running.run_id)
    assert [set(row) for row in record()] in ([{"id", "group", "started"}], [])       # [] where no start time is read
    crash(monkeypatch)
    await start()
    assert await ends() == [] and await line() == [] and record() == []


async def test_an_erase_the_crash_cut_is_kept_to(running, monkeypatch):
    """The erase had marked the run, and hadn't reached this record yet."""
    crash(monkeypatch)
    tool_outputs.wait({running.run_id})
    await start()
    assert await ends() == [] and record() == []


async def test_an_erase_before_it_could_be_told_takes_the_record(running, monkeypatch):
    crash(monkeypatch)
    background_tasks.boot_sweep()
    assert len(record()) == 1
    background_tasks.forget(running.run_id.__eq__)
    assert record() == [] and background_tasks._left == []


async def test_a_deleted_conversation_gets_nothing(running, monkeypatch):
    crash(monkeypatch)
    async with db_session.AsyncSessionLocal() as db:
        await sub_sessions.tombstone(db, [CONV])
        await db.commit()
    await start()
    assert await ends() == [] and record() == []


async def _in_its_call(monkeypatch, command: str) -> tuple[asyncio.Task, background_tasks.Task]:
    """A turn whose call still waits for its command."""
    from server.services import terminal_exec
    monkeypatch.setattr(background_tasks, "_post", POST)
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    made, real = [], background_tasks.begin
    monkeypatch.setattr(background_tasks, "begin", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    asked = asyncio.ensure_future(reply(Model([("run_command", {"command": command})])))
    while not (made and made[0].group):
        await asyncio.sleep(0.02)
    return asked, made[0]


@pytest.mark.macos
@MAC
async def test_a_crash_while_its_call_waited_is_told_too_and_the_command_stopped(frames, monkeypatch):  # noqa: F811
    asked, task = await _in_its_call(monkeypatch, "sleep 60; echo Zebra")
    try:
        [row] = record()
        assert (row["conversation_id"], row["group"], row["in_call"]) == (CONV, task.group, True)
        assert "Zebra" not in str(row) and background_tasks.listed(CONV)["tasks"] == []
        forgotten(monkeypatch)
        await start()
        assert _group_gone(task.group) and record() == []
        [end] = await ends()
        assert end["content"].startswith("Command b1: it was still running when Arslan stopped, and it was stopped "
                                         "when Arslan started again. It had been running since ")
    finally:
        await asyncio.wait({asked}, timeout=20)


@pytest.mark.parametrize("ending", ["ends", "its turn is stopped"])
async def test_a_command_that_ends_in_its_call_leaves_no_record(frames, wired, monkeypatch, ending):  # noqa: F811
    asked, _task = await _in_its_call(monkeypatch, HELD if ending == "ends" else "sleep 60")
    assert [row["id"] for row in record()] == ["b1"]
    if ending == "ends":
        (wired["ws"] / "go").touch()
    else:
        asked.cancel()
    await asyncio.wait({asked}, timeout=20)
    assert record() == [] and await ends() == []


async def test_what_a_quit_left_running_is_told_at_the_next_start(running, monkeypatch):
    from server.services import leftover_processes
    monkeypatch.setattr(leftover_processes, "left_by",
                        lambda *_a: [leftover_processes.Proc(4321, 1, 4321, time.time(), "Zebra --serve")])
    await background_tasks.stop_all()
    assert "Zebra" not in str(record())
    forgotten(monkeypatch)
    await start()
    [end] = await ends()
    assert "This command left a process running: pid 4321." in end["content"]


async def test_the_record_is_written_only_when_it_changed(running):
    os.utime(background_tasks._record_file(), (1, 1))
    background_tasks._write_records()
    assert background_tasks._record_file().stat().st_mtime == 1
    background_tasks._record_file().unlink()        # gone from under it: written again
    background_tasks._write_records()
    assert len(record()) == 1
    running.on_record = False
    background_tasks._write_records()
    assert record() == []
    running.on_record = True
    background_tasks._write_records()
    assert len(record()) == 1


@pytest.fixture
def ends_in_a_wait(wired, monkeypatch):  # noqa: F811
    """`FAILS` ends once a turn waits for it, however long the model took to ask for that."""
    wait = background_tasks.wait

    async def waits(*args, **kw):
        asyncio.get_running_loop().call_soon((wired["ws"] / "go").touch)        # runs when `wait` has begun to
        return await wait(*args, **kw)
    monkeypatch.setattr(background_tasks, "wait", waits)


CUT = ["the model fails", "the user stops it", "the server dies"]


@pytest.mark.parametrize("cut", CUT)
async def test_an_end_only_a_wait_saw_is_told_when_its_turn_has_no_answer(frames, monkeypatch, ends_in_a_wait, cut):  # noqa: F811
    monkeypatch.setattr(background_tasks, "_post", POST)
    await reply(Model([("run_command", {"command": FAILS})]))
    seen = []

    async def never(request):
        for ender in list(background_tasks._enders):        # everything its end does by itself is done
            await ender
        seen.append(("exit code 3" in request, [row["state"] for row in record()], await ends()))
        if cut == "the user stops it":
            raise asyncio.CancelledError
        if cut == "the server dies":
            crash(monkeypatch)
        raise RuntimeError("no answer")
    with contextlib.suppress(RuntimeError):
        await reply(Model([("process", {"action": "wait", "id": "b1"})], never))
    assert seen == [(True, ["exited"], [])]         # the wait gave it, and it is still on record
    for _ in range(2):
        for ender in list(background_tasks._enders):
            await ender
        if cut == "the server dies":
            await start()
        [end] = await ends()
        assert "it ended with exit code 3 after" in end["content"] and record() == []
        forgotten(monkeypatch)
        await start()                               # and never twice


async def test_an_end_a_wait_saw_is_told_by_the_answer_alone(frames, monkeypatch, ends_in_a_wait):  # noqa: F811
    monkeypatch.setattr(background_tasks, "_post", POST)
    await reply(Model([("run_command", {"command": FAILS})],
                      [("process", {"action": "wait", "id": "b1"})], "It failed."))
    for ender in list(background_tasks._enders):
        await ender
    assert await ends() == [] and record() == [] and not background_tasks.get("b1").going


@pytest.fixture
def chat(frames, monkeypatch, ends_in_a_wait):  # noqa: F811
    """The whole chat handler, with a scripted model: its turn's requests take the replies in order, any other request
    (a repair, the memory's) gets nothing."""
    from arslan.models import LLMResponse
    from server.orchestrator import arslan, tool_loop
    from server.services import lessons
    monkeypatch.setattr(background_tasks, "_post", POST)
    monkeypatch.setattr(lessons, "later", lambda coro: coro.close())
    monkeypatch.setattr(arslan, "_after_turn_later", lambda *_a, **_kw: None)

    async def tools():
        return [{"key": key, "description": key} for key in ("run_command", "process")]
    for name in ("_arslan_tools", "_callable_tools", "_quick_tools"):
        monkeypatch.setattr(arslan, name, tools)

    async def yes(*_args, **_kw):
        return True

    async def say(*replies, **kwargs) -> str:
        class Scripted(Model):
            async def chat(self, system, user, history=None, tools=None, **kw):
                if not tools:
                    return LLMResponse(content="", usage={})
                return await super().chat(system, user, history, **kw)

            def native_trajectory(self, *_args):
                return "shown" in replies

            async def chat_trajectory(self, system, messages, tools=None, on_text=None, **kw):
                if self.replies[:1] == ["shown"]:
                    return await _cut(None, on_text)
                return await self.chat(system, str(messages), tools=tools)
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Scripted(*replies))
        await arslan.handle_user_message(CONV, "How did it go?", lambda _e: None, confirm_command=yes, **kwargs)
        for ender in list(background_tasks._enders):
            await ender
        return [row["content"] for row in await ws_arslan._history(CONV)
                if row["role"] == "arslan" and not row.get("background_end")][-1]
    return say


async def _limit(_request):
    from arslan import execution_budget
    budget = execution_budget.current()
    budget.model_requests = budget.limits.model_requests
    return [("process", {"action": "read", "id": "b1"})]


async def _picture(_request):
    raise RuntimeError("this model does not support image input")


async def _cut(_request, show=None):
    from arslan.models import LLMResponse
    text = "The build ran for a while before it ended, " * 6 if show else "It ended with"
    if show:
        show(text)
    return LLMResponse(content=text, usage={}, finish_reason="length")


#: How a turn can end with a text of Arslan's own: (what the model does after its wait, words of that text).
CLOSED = {"its work limit": ([_limit], "reached its work limit"),
          "a refused picture": ([_picture] * 2, "could not read the picture"),
          "empty replies": ([""] * 6, "came back empty"),
          "a reply cut short": ([_cut] * 6, "was cut off at the model"),
          "a long one, already on screen": (["shown"], "was cut off at the model"),
          "a tool call written as text": (['{"tool": "process", "arguments": {}}'] * 6, "Findings so far")}


@pytest.mark.parametrize("closed", CLOSED)
async def test_an_end_only_a_wait_saw_is_told_when_arslan_wrote_the_reply(chat, closed):
    await chat([("run_command", {"command": FAILS})], "It is still running.")
    picture = {"images": [{"media_type": "image/png", "data": "iVBORw0KGgo="}]} if "picture" in closed else {}
    then, words = CLOSED[closed]
    assert words in await chat([("process", {"action": "wait", "id": "b1"})], *then, **picture)
    assert background_tasks.get("b1").exit_code == 3
    [end] = await ends()
    assert "it ended with exit code 3 after" in end["content"] and record() == []


async def test_the_models_own_reply_through_the_chat_tells_it_alone(chat):
    await chat([("run_command", {"command": FAILS})], "It is still running.")
    shown = await chat([("process", {"action": "wait", "id": "b1"})], "It failed with exit code 3.")
    assert shown.startswith("It failed with exit code 3.") and await ends() == [] and record() == []


async def test_a_reply_that_was_never_stored_is_no_answer(chat, monkeypatch):
    from server.orchestrator import turn_replay
    await chat([("run_command", {"command": FAILS})], "It is still running.")

    async def broken(*_args, **_kw):
        raise RuntimeError("after the model's text was accepted")
    monkeypatch.setattr(turn_replay, "capture", broken)
    await chat([("process", {"action": "wait", "id": "b1"})], "It failed.")
    assert len(await ends()) == 1


async def test_a_run_cut_while_the_undo_record_closes_loses_no_end(frames, monkeypatch, ends_in_a_wait):  # noqa: F811
    from server.services import checkpoints
    monkeypatch.setattr(background_tasks, "_post", POST)
    await reply(Model([("run_command", {"command": FAILS})]))
    closing, kept = asyncio.Event(), []

    async def slow(_run_id):
        await closing.wait()

    async def fails(*_args, **_kw):
        kept.append(len(record()))          # what a crash at this moment would leave on disk
        raise RuntimeError("not stored")
    monkeypatch.setattr(checkpoints, "commands_ended", slow)
    monkeypatch.setattr(background_tasks, "_post", fails)

    async def down(_request):
        raise RuntimeError("no answer")
    with contextlib.suppress(RuntimeError):
        await reply(Model([("process", {"action": "wait", "id": "b1"})], down))
    closing.set()
    for ender in list(background_tasks._enders):
        await ender
    assert kept == [1] and len(record()) == 1
    monkeypatch.setattr(background_tasks, "_post", POST)
    forgotten(monkeypatch)
    await start()
    assert len(await ends()) == 1


async def test_what_is_on_disk_holds_no_word_of_the_command(running):
    raw = background_tasks._record_file().read_text()
    assert "Zebra" not in raw and "sleep" not in raw
    assert set(record()[0]) == {"id", "group", "started", "conversation_id", "run_id", "began", "log", "outside"}


async def test_erasing_the_run_after_it_was_told_takes_the_command_from_the_message(running, monkeypatch):
    crash(monkeypatch)
    await kill(running)
    await start()
    await run_redact.redact_run(running.run_id)
    [end] = await ends()
    assert "Zebra" not in str(end) and end["background_end"]["log"] is None


async def test_a_turn_the_crash_cut_is_told_by_the_handle_alone_and_an_erase_takes_its_log(running, monkeypatch):
    """No step of that turn was written, so nothing holds the command's words."""
    from sqlalchemy import delete

    from server.db.models import RunStep
    crash(monkeypatch)
    await kill(running)
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(delete(RunStep))
        await db.commit()
    await start()
    [end] = await ends()
    assert end["content"].startswith("Background command b1: it was no longer found") and end["background_end"]["log"]
    await run_redact.redact_run(running.run_id)
    [end] = await ends()
    assert end["background_end"]["log"] is None and "background-" not in end["content"]


async def test_a_new_command_never_has_the_handle_of_one_that_is_told(running, monkeypatch):
    crash(monkeypatch)
    await start()
    task = background_tasks.begin("true", conversation_id=CONV, cwd=".", run_id=None, unattended=False,
                                  background=True)
    assert task.id == "b2"


async def test_the_server_tells_them_as_it_starts_while_the_marks_of_a_waiting_erase_stand(
        execution_db, tmp_path, monkeypatch):
    from server import main
    from server.registry import seeder
    boot = _boot_until_the_seeders(monkeypatch, tmp_path, execution_db)
    order = []

    class Over(BaseException):
        pass

    async def nothing(*_args, **_kw):
        pass

    async def tell_left():
        order.append("told")

    async def tidy():
        order.append("erases finished")
        raise Over
    monkeypatch.setattr(seeder, "seed_registry", nothing)
    monkeypatch.setattr(main, "_boot_skills", nothing)
    monkeypatch.setattr(main, "_boot_mcp", nothing)
    monkeypatch.setattr(background_tasks, "boot_sweep", lambda: order.append("swept") or 0)
    monkeypatch.setattr(background_tasks, "tell_left", tell_left)
    monkeypatch.setattr(run_redact, "tidy", tidy)
    with pytest.raises(Over):
        await boot()
    assert order == ["swept", "told", "erases finished"]
