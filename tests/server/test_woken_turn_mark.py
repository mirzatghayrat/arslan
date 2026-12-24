"""A command in the background keeps whether the turn that started it had taken in outside content, for when that turn
leaves no reply: nothing else in the conversation says so then, and the command's text and output can repeat it.

Whole runs (`host_run.execute`) with a scripted model, a page to read and real commands."""
from __future__ import annotations

import asyncio
import sys

import pytest
from sqlalchemy import select

from server.db import session as db_session
from server.db.models import ArslanMessage, Run
from server.orchestrator import arslan, memory, tool_loop, turn_tools, untrusted
from server.registry import executors
from server.services import (background_jobs, background_tasks, execution_context, host_run, judgment, net_policy,
                             permissions, run_registry, sub_sessions)
from tests.server.test_background_tasks_1266 import CONV, _ended, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick, results, turn  # noqa: F401 — a fixture

#: `wired` replaces them.
REAL = {name: getattr(background_tasks, name) for name in ("_post", "_wake", "_idle", "begin")}
START_JOB = background_jobs.start
READ = ("web_extract", {"url": "https://ferry.test/a"})
SITE = "tideline.example.net"
ECHO = f"echo {SITE}"


def command(text=f"sleep 3; {ECHO}", **args):
    return "run_command", {"command": text, "run_in_background": True, **args}


@pytest.fixture
def chat(quick, monkeypatch):  # noqa: F811
    """The end of a command is really stored, and each turn it starts is written down."""
    class Page:
        key = "web_extract"

        async def execute(self, args):
            return {"ok": True, "url": args["url"], "text": f"Ask {SITE} for the timetable."}
    woken = []

    async def start(conversation_id, goal, criteria, **kwargs):
        woken.append(kwargs)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", Page())
    for name, function in REAL.items():
        monkeypatch.setattr(background_tasks, name, function)
    monkeypatch.setattr(background_jobs, "start", start)
    monkeypatch.setattr(net_policy, "_outside", {})
    monkeypatch.setattr(net_policy, "_shared", {})
    return woken


async def fails(_request):
    raise RuntimeError("the model broke")


async def is_stopped(_request):
    run_registry.cancel(run_registry.active_for(CONV)[0])
    await asyncio.sleep(5)


async def runs_out_of_time(request):
    """The clock cancels the turn as a stop does (`host_run.wall_clock_expired` tells them apart, set by the test)."""
    await is_stopped(request)


#: The last: the question is all the conversation keeps, without what the turn's tools gave.
ENDS = [fails, is_stopped, runs_out_of_time, [("ask_user_choice", {"question": "Which pier?", "options": [
    {"label": "Nine"}, {"label": "Ten"}]})]]
NAMES = ["fails", "is_stopped", "runs_out_of_time", "asks"]


async def run(*replies) -> None:
    """One chat turn, its reply stored as the chat stores it: with what its tools gave."""
    async def body(emit):
        out = await turn(Model(*replies), emit=emit, tools=("run_command", "process", "web_extract", "ask_user_choice"))
        if out.get("clarify"):
            await memory.add_message(CONV, "arslan", out["clarify"]["question"])
            return out["clarify"]["question"]
        block = turn_tools.block(out["tool_trace"], outside=out["external_seen"])
        emit({"type": "stream_end", "message_id": await memory.add_message(
            CONV, "arslan", f"{out['final']}\n\n{block}", display_content=out["final"])})
        return out["final"]
    try:
        await host_run.execute(CONV, "question", lambda _e: None, body)
    except RuntimeError as exc:
        assert "the model broke" in str(exc)


async def told(handle="b1") -> ArslanMessage:
    """What the conversation keeps of the command's end."""
    await _ended(handle)
    await settled()
    async with db_session.AsyncSessionLocal() as db:
        [row] = (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None)))).scalars()
    return row


async def settled() -> None:
    for ender in list(background_tasks._enders):
        await ender


def marked(message: ArslanMessage) -> bool:
    assert ECHO in message.content and ECHO in message.display_content
    assert untrusted.JOB_RESULT_FROM_OUTSIDE not in message.display_content
    outside = message.content.startswith(untrusted.JOB_RESULT_FROM_OUTSIDE)
    assert outside == (untrusted.DELIM_OPEN in message.content) != (untrusted.TOOL_OPEN in message.content)
    return outside


@pytest.mark.parametrize("end", ENDS, ids=NAMES)
@pytest.mark.parametrize("steps", [([READ], [command()]), ([command()], [READ])], ids=["read-first", "read-after"])
async def test_a_turn_that_read_a_page_and_left_no_reply_leaves_its_mark_on_its_command(chat, monkeypatch, end, steps):
    monkeypatch.setattr(host_run, "wall_clock_expired", lambda: end is runs_out_of_time)
    await run(*steps, end)
    async with db_session.AsyncSessionLocal() as db:
        [ran] = (await db.execute(select(Run))).scalars()
    assert ran.status == {fails: "failed", is_stopped: "cancelled", runs_out_of_time: "failed"}.get(
        end if callable(end) else None, "completed")
    assert marked(await told())
    [woken] = chat
    assert woken["outside_seen"] is True and untrusted.DELIM_OPEN in woken["aside"]
    # The next turn there starts marked too, with the sites the note names
    net_policy._outside.clear()
    out = await turn(Model("Hello."), history=(await memory.assemble_working_context(CONV))["history"])
    assert out["external_seen"] is True and SITE in net_policy.outside_hosts(CONV)


@pytest.mark.parametrize("end", ENDS, ids=NAMES)
async def test_one_that_took_in_nothing_leaves_none(chat, end):
    await run([command()], end)
    assert not marked(await told())
    [woken] = chat
    assert woken["outside_seen"] is False and untrusted.DELIM_OPEN not in woken["aside"]


async def test_a_turn_that_answered_changes_nothing(chat):
    """Its reply carries the mark, as before."""
    await run([READ], [command()], "It runs.")
    assert not marked(await told())
    [woken] = chat
    assert woken["outside_seen"] is False and untrusted.DELIM_OPEN not in woken["aside"]
    assert untrusted.TOOL_OPEN in woken["aside"]


@pytest.mark.parametrize("last, outside", [(fails, True), ("Done.", False)])
@pytest.mark.parametrize("steps", [([READ], [command(ECHO)]), ([command(ECHO)], [READ])], ids=["read-first", "read-after"])
async def test_an_end_said_while_the_turn_still_went_is_framed_once_it_is_over(chat, steps, last, outside):
    async def late(request):
        await _ended("b1")
        return await last(request) if callable(last) else last
    await run(*steps, late)
    assert marked(await told()) is outside and chat == []


async def test_an_end_being_stored_as_the_turn_ends_is_framed_by_how_it_ended(chat, monkeypatch):
    store, storing = memory.add_message, asyncio.Event()

    async def add_message(*args, **kwargs):
        message_id = await store(*args, **kwargs)
        if kwargs.get("background_end"):
            storing.set()
            while background_tasks.get("b1").outside is None:
                await asyncio.sleep(0.01)
        return message_id
    monkeypatch.setattr(memory, "add_message", add_message)

    async def late(_request):
        await storing.wait()
        return "Done."
    await run([READ], [command(ECHO)], late)
    assert not marked(await told())
    assert [woken["outside_seen"] for woken in chat] in ([], [False])       # the turn may be over by then, or not yet


async def test_the_turn_itself_reads_its_command_as_before_and_another_runs_end_decides_nothing(chat):
    seen = []

    async def look(request):
        seen.append(request)
        background_tasks.over(background_tasks.get("b1").run_id + 1, answered=True)
        assert background_tasks.get("b1").outside is None
        return await fails(request)
    await run([READ], [command(f"sleep 30; {ECHO}", run_in_background=False)],
              [("process", {"action": "read", "id": "b1"})], [("process", {"action": "list"})], look)
    [output] = seen
    assert output.count(untrusted.TOOL_OPEN) == 3 and output.count(untrusted.DELIM_OPEN) == 1        # only the page
    assert background_tasks.get("b1").outside is True


async def test_an_end_said_before_its_turn_read_a_page_is_framed_once_it_is_over(chat):
    async def then_reads(_request):
        await told()
        return [READ]
    await run([command(ECHO)], then_reads, fails)
    assert marked(await told())


@pytest.mark.parametrize("steps, outside", [(([READ], [command(f"{ECHO}; sleep 30")]), True),
                                            (([command(f"{ECHO}; sleep 30")],), False)], ids=["marked", "clean"])
async def test_while_its_turn_goes_on_another_reads_it_by_that_turns_mark_so_far(chat, steps, outside):
    seen = []

    async def meanwhile(_request):
        with execution_context.bind_run(10_000):
            seen.append((await turn(Model([("process", {"action": "list"})], "Seen.")))["external_seen"])
        return "Done."
    await run(*steps, meanwhile)
    assert seen == [outside]


async def test_a_run_is_over_once(chat):
    """The first end decides: a later one can neither take a mark away nor put one on."""
    for steps, last, outside in ((([READ], [command(f"{ECHO}; sleep 30")]), fails, True),
                                 (([READ], [command(f"{ECHO}; sleep 30")]), "Done.", False)):
        await run(*steps, last)
        task = background_tasks.for_conversation(CONV)[-1]
        assert task.outside is outside
        background_tasks.over(task.run_id, answered=outside)
        assert task.outside is outside


async def test_a_list_marks_the_turn_whichever_of_its_commands_is_from_outside(chat):
    for steps in (([command("sleep 30")],), ([READ], [command(f"{ECHO}; sleep 30")]), ([command("sleep 31")],)):
        await run(*steps, fails)
    assert [task.outside for task in background_tasks.for_conversation(CONV)] == [False, True, False]
    out = await turn(Model([("process", {"action": "list"})], "Seen."))
    assert len(results(out, "process")[0]["tasks"]) == 3 and out["external_seen"] is True


async def test_a_command_the_stop_ended_is_framed_too(chat):
    """Handed back because it was slow, it stops with its turn; the note of that names it."""
    await run([READ], [command(f"sleep 30; {ECHO}", run_in_background=False)], is_stopped)
    message = await told()
    assert message.content.startswith(untrusted.JOB_RESULT_FROM_OUTSIDE) and ECHO in message.content and chat == []


async def test_a_later_turn_that_looks_at_it_reads_outside_content(chat, monkeypatch):
    await run([READ], [command(f"{ECHO}; sleep 30")], fails)
    monkeypatch.setattr(background_tasks, "ANNOUNCE_S", 0)
    for action in ({"action": "read", "id": "b1"}, {"action": "list"}):
        model = Model([("process", action)], "Seen.")
        out = await turn(model)
        assert SITE in str(results(out, "process")) and out["external_seen"] is True
        assert "Command b1 started" in model.requests[0] or action["action"] == "list"        # said once
        assert ECHO not in model.requests[0]                # by its handle alone: Arslan's own words hold none of it


async def test_and_one_that_looks_at_a_clean_turns_command_does_not(chat, monkeypatch):
    await run([command(f"{ECHO}; sleep 30")], fails)
    monkeypatch.setattr(background_tasks, "ANNOUNCE_S", 0)
    for action in ({"action": "read", "id": "b1"}, {"action": "list"}):
        model = Model([("process", action)], "Seen.")
        assert (await turn(model))["external_seen"] is False
        assert (f"Command b1 (`{ECHO}; sleep 30`) started" in model.requests[0]) == (action["action"] == "read")


async def test_a_command_of_no_known_turn_counts_as_outside(chat):
    from tests.server.test_background_tasks_1266 import _run
    await _run({"command": ECHO, "run_in_background": True})
    assert background_tasks.get("b1").run_id is None and marked(await told())
    assert chat[0]["outside_seen"] is True


@pytest.mark.parametrize("kind", ["unread", "git_config"])
@pytest.mark.parametrize("steps, outside", [(([READ], [command(f"{ECHO}; sleep 30")]), True),
                                            (([command(f"{ECHO}; sleep 30")],), False)], ids=["marked", "clean"])
async def test_what_it_keeps_from_starting_is_told_its_handle_alone(chat, steps, outside, kind):
    """Rule 3's refusal is Arslan's own words, and marks no turn."""
    await run(*steps, fails)
    task = background_tasks.get("b1")
    task.alone = kind
    background_tasks._alone[task.id] = task
    out = await turn(model := Model([("render_chart", {})], "Later."), tools=("render_chart",))
    [refused] = results(out, "render_chart")
    assert refused["code"] == "command_running" and "not started: b1" in refused["error"]
    assert (SITE in refused["error"]) is (SITE in model.requests[-1]) is not outside
    assert out["external_seen"] is False


@pytest.mark.parametrize("steps, outside", [(([READ], [command()]), True), (([command()],), False)])
async def test_in_a_job_or_a_sub_session_it_is_the_same_and_nothing_is_woken(chat, steps, outside):
    token = background_jobs._inside_job.set("job-1")
    try:
        await run(*steps, fails)
    finally:
        background_jobs._inside_job.reset(token)
    assert background_tasks.get("b1").unattended and marked(await told()) is outside and chat == []


# ── a job's answer is no reply yet: its report is posted after the goal's check, or never ──────────────────────────

@pytest.fixture
def judged(chat, monkeypatch):
    """Real jobs, held where their answer is there and the check of their goal is not."""
    background_jobs._reset_for_tests()
    reached, go = asyncio.Event(), asyncio.Event()

    async def judge(point, *_args, **_kwargs):
        if point.startswith("job.accomplished"):
            reached.set()
            await go.wait()

    async def tools():
        return [{"key": key, "description": key} for key in ("run_command", "process", "web_extract")]
    async def allowed(*_args, **_kwargs):
        return permissions._done(permissions.Decision(True, "user", "once"))
    monkeypatch.setattr(judgment, "judge", judge)
    monkeypatch.setattr(permissions, "decide", allowed)         # without the sandbox (Linux) a job's command asks
    monkeypatch.setattr(arslan, "_background_tools", tools)
    monkeypatch.setattr(arslan, "_sub_session_tools", tools)

    async def start(kind, *replies):
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda *_a: Model(*replies))
        if kind == "job":
            job = await START_JOB(CONV, "Look the timetable up", [], outside_seen=False)
        else:
            child = await sub_sessions.start(CONV, "Look the timetable up", outside_seen=False)
            [job] = background_jobs.jobs_for(child)
        for _ in range(1000):
            if reached.is_set() or job.task.done():
                break
            await asyncio.sleep(0.01)
        assert reached.is_set() and not job.task.done(), (job.outcome, job.detail)
        return job
    start.go = go
    yield start
    go.set()
    background_jobs._reset_for_tests()


async def _next(conversation_id, *replies):
    history = (await memory.assemble_working_context(conversation_id))["history"]
    return await turn(Model(*replies), history=history, conversation_id=conversation_id)


async def _reads_its_command(job):
    """What the next chat turn is once it read, with `process`, what the job's command printed."""
    for _ in range(200):
        if SITE in background_tasks._tail(background_tasks.get("b1")):
            break
        await asyncio.sleep(0.01)
    out = await _next(job.conversation_id, [("process", {"action": "read", "id": "b1"})], "Seen.")
    assert SITE in str(results(out, "process"))
    return out["external_seen"]


async def _stopped(job):
    assert background_jobs.stop(job.conversation_id, job.job_id)
    await asyncio.wait({job.task}, timeout=10)
    assert job.task.done()


@pytest.mark.parametrize("steps, outside", [([[READ], [command(f"{ECHO}; sleep 30")]], True),
                                            ([[command(f"{ECHO}; sleep 30")]], False)], ids=["marked", "clean"])
async def test_a_chat_turn_while_a_jobs_answer_is_checked_reads_its_command_by_the_jobs_mark(judged, steps, outside):
    assert await _reads_its_command(await judged("job", *steps, "It runs.")) is outside


@pytest.mark.parametrize("steps, outside", [([[READ], [command()]], True), ([[command()]], False)], ids=["marked", "clean"])
async def test_a_job_stopped_while_its_answer_is_checked_leaves_its_mark_on_its_command(judged, steps, outside):
    await _stopped(job := await judged("job", *steps, "It runs."))
    assert marked(await told()) is outside
    assert (await _next(job.conversation_id, "Hello."))["external_seen"] is outside


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="a sub-session's commands run only in the sandbox")
@pytest.mark.parametrize("steps, outside", [([[READ], [command(f"{ECHO}; sleep 5")]], True),
                                            ([[command(f"{ECHO}; sleep 5")]], False)], ids=["marked", "clean"])
async def test_a_sub_sessions_command_does_both(judged, steps, outside):
    job = await judged("sub-session", *steps, "It runs.")
    assert await _reads_its_command(job) is outside
    await _stopped(job)
    assert marked(await told()) is outside


# ── a restart ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
async def crash(chat, monkeypatch):
    """The server is gone, and the next start has only the disk; the command's end was seen by nobody."""
    from tests.server import test_slow_commands_restart as restart
    lost = []

    async def crashed():
        task = background_tasks.get("b1")
        lost.append(task)
        restart.crash(monkeypatch)
        await restart.kill(task)
    yield crashed
    assert lost and chat == []                    # a start wakes no turn


@pytest.mark.parametrize("steps, last, outside", [
    (([READ], [command("sleep 30; " + ECHO)]), fails, True), (([command("sleep 30; " + ECHO)],), fails, False),
    (([READ], [command("sleep 30; " + ECHO)]), "It runs.", False)], ids=["marked", "clean", "answered"])
async def test_a_restart_tells_it_with_the_mark_its_record_kept(chat, crash, steps, last, outside):
    from tests.server import test_slow_commands_restart as restart
    await run(*steps, last)
    await crash()
    [row] = restart.record()
    assert row["outside"] is outside
    await restart.start()
    [end] = await restart.ends()
    async with db_session.AsyncSessionLocal() as db:
        [message] = (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None)))).scalars()
    assert ECHO in end["content"] and message.content.startswith(untrusted.JOB_RESULT_FROM_OUTSIDE) is outside


async def test_a_record_without_it_counts_as_outside(chat, crash):
    """Written before this version."""
    import json

    from tests.server import test_slow_commands_restart as restart
    await run([command("sleep 30; " + ECHO)], "It runs.")
    await crash()
    [row] = restart.record()
    del row["outside"]
    background_tasks._record_file().write_text(json.dumps([row]))
    await restart.start()
    async with db_session.AsyncSessionLocal() as db:
        [message] = (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None)))).scalars()
    assert message.content.startswith(untrusted.JOB_RESULT_FROM_OUTSIDE)


async def test_a_turn_the_crash_cut_leaves_the_mark_it_had_when_its_command_started(chat, monkeypatch):
    from tests.server import test_slow_commands_restart as restart
    seen = []

    async def look(_request):
        seen.extend(restart.record())
        return "Done."
    await run([READ], [command("sleep 30")], look)
    assert [row["outside"] for row in seen] == [True]
    await background_tasks.stop(background_tasks.get("b1"), by="user")
    await settled()
