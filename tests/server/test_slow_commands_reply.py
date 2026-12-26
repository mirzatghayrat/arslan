"""v0.1.69, docs/specs/2026-12-23-slow-commands.md, rule 6: an unfinished command cannot be hidden.

A whole run (`host_run.execute`) with a scripted model and real commands; what the window shows is read as it reads it
after a reload, from the conversation's history."""
from __future__ import annotations

import asyncio

import pytest

from server.db import session as db_session
from server.orchestrator import memory, run_trace
from server.services import background_tasks, host_run, run_recorder, run_redact, run_registry
from server.ws import arslan as ws_arslan
from tests.server.conftest import SOON_S
from tests.server.test_background_tasks_1266 import CONV, HELD, _ended, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick, turn  # noqa: F401 — a fixture


@pytest.fixture
def frames(quick):  # noqa: F811
    """What an open window is sent about unfinished commands."""
    seen = []

    def sink(event):
        if event.get("type") == "unfinished_commands":
            seen.append(event)
    run_registry.attach_sink(CONV, sink)
    yield seen
    run_registry.detach_sink(CONV, sink)


async def reply(model: Model) -> None:
    """One chat turn, its answer stored as the chat stores it."""
    async def body(emit):
        out = await turn(model, emit=emit)
        emit({"type": "stream_end", "message_id": await memory.add_message(CONV, "arslan", out["final"])})
        return out["final"]
    await host_run.execute(CONV, "question", lambda _e: None, body)


async def line() -> list[dict]:
    """The commands named under the last reply, after a reload."""
    rows = [row for row in await ws_arslan._history(CONV) if row.get("process")]
    return rows[-1]["process"].get("commands", [])


def quick_one(monkeypatch):
    """A step that runs `true` with the ordinary wait: a busy Mac can take longer than these tests' own."""
    async def step(_request):
        from server.services import terminal_exec
        monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
        return [("run_command", {"command": "true"})]
    return step


def told(commands: list[dict]) -> list[tuple]:
    return [(c["command"], c["state"], c["stopped_by"]) for c in commands]


async def test_a_reply_names_a_command_that_still_runs_until_it_ends(frames, wired, monkeypatch):  # noqa: F811
    await reply(Model([("run_command", {"command": HELD})], quick_one(monkeypatch), "All done."))
    assert told(await line()) == [(HELD, "running", None)]
    [now] = frames
    assert told(now["commands"]) == [(HELD, "running", None)] and now["run_id"]
    (wired["ws"] / "go").touch()
    await _ended("b1")
    assert await line() == [] and frames[-1] == {**now, "commands": []}


async def test_one_started_in_the_background_is_named_too(frames):
    await reply(Model([("run_command", {"command": "sleep 30", "run_in_background": True})]))
    assert told(await line()) == [("sleep 30", "running", None)]


async def test_a_reply_names_a_command_its_limit_stopped(frames):
    await reply(Model([("run_command", {"command": "sleep 60", "timeout_s": 5})]))
    await _ended("b1")
    [stopped] = await line()
    assert told([stopped]) == [("sleep 60", "time_limit", None)] and 4 < stopped["ran_s"] < 50
    assert frames[-1]["commands"] == [stopped]


async def test_and_one_stopped_at_its_limit_before_it_was_handed_back(frames, monkeypatch):
    from server.services import terminal_exec
    monkeypatch.setattr(terminal_exec, "WAIT_S", 20)
    await reply(Model([("run_command", {"command": "sleep 60", "timeout_s": 5})]))
    assert told(await line()) == [("sleep 60", "time_limit", None)]


async def test_a_command_the_model_stopped_and_replaced_gets_no_line(frames, monkeypatch):
    await reply(Model([("run_command", {"command": "sleep 60"})], [("process", {"action": "stop", "id": "b1"})],
                      quick_one(monkeypatch)))
    assert background_tasks.get("b1").state == "stopped" and await line() == []


async def test_a_command_the_user_stopped_on_the_background_page_is_named_once(frames, wired):  # noqa: F811
    """By the message of its end, so the reply's own line goes."""
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    assert told(await line()) == [("sleep 60", "running", None)]
    await background_tasks.stop(background_tasks.get("b1"), by="user")
    await _ended("b1", SOON_S)
    assert await line() == [] and frames[-1]["commands"] == []
    [(_, end)] = [row[:2] for row in wired["posted"]]
    assert "sleep 60" in end and "the user stopped it" in end


async def test_a_command_that_ends_while_the_steps_are_written_is_not_left_running(frames, monkeypatch):
    """Its end found no step yet to write itself on."""
    real = run_recorder.RunRecorder._merge_tool_trace

    def merge(self, steps):
        real(self, steps)
        background_tasks.get("b1").state = "exited"
    monkeypatch.setattr(run_recorder.RunRecorder, "_merge_tool_trace", merge)
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    task = background_tasks._tasks.pop("b1")              # only what is stored counts
    try:
        assert await line() == []
    finally:                                              # it does still run: left alone, it ends in a later test
        task.state = "running"
        background_tasks._tasks["b1"] = task


async def _steps() -> list[dict]:
    from sqlalchemy import select

    from server.db.models import RunStep
    async with db_session.AsyncSessionLocal() as db:
        return [step.ref for step in (await db.execute(select(RunStep).where(
            RunStep.kind == "tool_call").order_by(RunStep.id))).scalars()]


@pytest.mark.parametrize("starts", ["after the turn", "in the turn", "and ends in the turn"])
async def test_a_command_that_starts_after_it_was_handed_back_still_says_where_it_ran(frames, monkeypatch, starts):
    """It waited longer than its call did."""
    from sqlalchemy import select

    from server.db.models import RunStep
    launch, go = background_tasks.launch, asyncio.Event()

    def later(task, start):
        async def waits():
            await go.wait()
            return await start()
        return launch(task, waits)
    monkeypatch.setattr(background_tasks, "launch", later)

    async def says(_request):
        go.set()
        await background_tasks.get("b1").spawned.wait()
        if starts == "and ends in the turn":
            await _ended("b1")
        return "Done."

    async def stored():
        async with db_session.AsyncSessionLocal() as db:
            [step] = (await db.scalars(select(RunStep).where(RunStep.kind == "tool_call"))).all()
        return step.ref.get("ran_in"), "not_started" in step.detail
    await reply(Model([("run_command", {"command": "sleep 1"})], "Done." if starts == "after the turn" else says))
    ran = ("sandbox", "allowed", "sandbox_off")
    where, not_started = await stored()                     # as the turn's record has it, before the command's end
    assert (where in ran, not_started) == ((False, True) if starts == "after the turn" else (True, False))
    go.set()
    await _ended("b1")
    where, not_started = await stored()
    assert where in ran and not not_started


async def test_a_turn_cut_short_stops_what_it_handed_back_and_leaves_what_was_meant_to_run_on(frames, monkeypatch):
    """Not by the user, whose Stop ends both (test_stop_ends_commands.py)."""
    from server.services import terminal_exec

    cutting = []

    async def once_it_runs(run_id):
        while not any(task.command == "sleep 62" for task in background_tasks._in_call.values()):
            await asyncio.sleep(0.05)
        run_registry.cancel(run_id)

    async def stop(_request):
        monkeypatch.setattr(terminal_exec, "WAIT_S", 60)
        cutting.append(asyncio.create_task(once_it_runs(run_registry.active_for(CONV)[0])))
        return [("run_command", {"command": "sleep 62"})]
    await reply(Model([("run_command", {"command": "sleep 60"}),
                       ("run_command", {"command": "sleep 61", "run_in_background": True})], stop))
    assert background_tasks.get("b1").stopped_by == "run_end" and background_tasks.get("b2").state == "running"
    assert told([ref["unfinished"] for ref in await _steps()]) == [
        ("sleep 60", "stopped", "run_end"), ("sleep 61", "running", None), ("sleep 62", "stopped", "run_end")]


async def test_erasing_the_runs_details_takes_the_line(frames):
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    assert await line()
    await run_redact.redact_run(frames[0]["run_id"])
    assert await line() == [] and "sleep 60" not in str(await _steps())


async def test_a_command_of_a_server_that_is_gone_is_never_shown_as_running(frames):
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    task = background_tasks._tasks.pop("b1")
    background_tasks._tasks["b1"] = background_tasks.Task("b1", CONV, "another", ".", 999, False, state="running")
    try:
        assert told(await line()) == [("sleep 60", "stopped", "app_gone")]
    finally:
        background_tasks._tasks["b1"] = task


async def test_how_a_handed_back_command_ended_is_never_put_on_a_later_call(quick):  # noqa: F811
    """What the runner notes for the progress page as a command ends belongs to that command's call alone."""
    from server.registry.executors import RunCommandExecutor
    from server.services import terminal_exec
    real = terminal_exec.explain

    def explain(result, **kw):
        run_trace.note_denial("eperm")
        return real(result, **kw)
    with pytest.MonkeyPatch.context() as patch, run_trace.collecting():
        patch.setattr(terminal_exec, "explain", explain)
        await RunCommandExecutor().execute({"command": "sleep 3"})
        run_trace.record(tool="run_command", args={}, result={}, ok=True, error=None, ms=1)
        await _ended("b1")
        run_trace.record(tool="read_file", args={}, result={}, ok=True, error=None, ms=1)
        patch.setattr(terminal_exec, "WAIT_S", 30)          # a busy Mac can take longer than this test's own wait
        await RunCommandExecutor().execute({"command": "true"})
        run_trace.record(tool="run_command", args={}, result={}, ok=True, error=None, ms=1)
        first, second, third = run_trace.snapshot()
    assert first["unfinished"]["state"] == "running" and "denial" not in first and "denial" not in second
    assert third["denial"] == "eperm" and third["ran_in"] and first["ran_in"]
