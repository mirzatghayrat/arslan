"""A background job that still waits for a slot when the server's process goes (quitting the app kills it) is told once in
its conversation at the next start, as one that was cut is, and is never started again by itself.

A restart is a copy of the database taken while the job waits, the old process's work thrown away, and main.py's boot
passes run on the copy (`test_sub5a_lifecycle.restart`). The jobs, their rows and who starts them are the real ones, with
a scripted model. Sub-sessions and their summary: test_sub5a_lifecycle; goals: test_l7_goal_resume; erased runs:
test_erase_what_a_run_started."""
import asyncio
import sqlite3
import time
from types import SimpleNamespace

import aiosqlite
import pytest
from sqlalchemy import event, select

from server.db.companion_models import ConversationContext
from server.db.models import CompanionTask, ProactiveItem, Run, TaskAttempt, TaskRevision
from server.registry.task_tools import StartBackgroundWorkExecutor
from server.services import (background_jobs, background_tasks, conversation_busy, desktop_status, execution_context, permissions,
                             personal_context, phone_reads, phone_stats, proactive_service, progress, run_registry, runtime_messages,
                             sub_sessions, task_context, task_service)
from server.services.task_repository import TaskRepository
from tests.server.conftest import SOON_S, begun
from tests.server.test_proactive_service import cand, found, ingest
from tests.server.test_s64_0_outside_content_gaps import memory  # noqa: F401  (the fixture)
from tests.server.test_sub4_report import _Model, _steps, _wait, runs  # noqa: F401  (the fixture)
from tests.server.test_sub5a_lifecycle import _fresh, _said, restart  # noqa: F401  (the fixtures)

CHAT, HOLDER, HOLDS, GOAL = "c-chat", "c-holder", "Holds the only slot", "Tidy my notes"


async def _rows(db, table=CompanionTask, *where):
    async with db() as session:
        return list((await session.scalars(select(table).where(*where))).all())


async def _mine(db, job):
    return await _rows(db, CompanionTask, CompanionTask.id == job.job_id)


def _note(goal=GOAL, key="job_not_begun"):
    return runtime_messages.render(key, "en", goal=goal[:200]), "interrupted"


@pytest.fixture
async def full(runs, monkeypatch):  # noqa: F811
    """Every slot is taken: there is one, and a job of another conversation holds it until `full.hold[HOLDS]` is set."""
    monkeypatch.setattr(background_jobs, "MAX_CONCURRENT", 1)
    model = _Model({HOLDS: _steps(final="held"), GOAL: _steps(final="tidied")})
    model.hold[HOLDS] = asyncio.Event()
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    await background_jobs.start(HOLDER, HOLDS, [], outside_seen=False)
    await _wait(lambda: model.requests[HOLDS])
    return model


async def _waits(job):
    """The job has done all it does before its slot."""
    await asyncio.sleep(0.01)                                                   # it begins to
    await _wait(lambda: not background_jobs._line.locked())
    assert job.phase == "queued"
    return job


# -- who starts one ----------------------------------------------------------------------------------------------------

async def _by_the_tool(db=None, monkeypatch=None):
    async def ask(frame):
        raise AssertionError("no card")
    ctx = personal_context.TaskMemoryContext(task_id="t", run_id="turn-t", conversation_id=CHAT)
    with permissions.asking_with(ask), personal_context.bind(ctx), execution_context.bind_run(None):
        result = await StartBackgroundWorkExecutor().execute({"goal": GOAL, "criteria": []})
    assert result["ok"] and result["queued"]
    return background_jobs._jobs[result["job_id"]]


async def _by_a_commands_end(db, monkeypatch):
    await background_tasks._wake(background_tasks.Task(id="bt-1", conversation_id=CHAT, command="npm test", cwd="/", run_id=None,
                                                       unattended=False, state="exited"), "It ended.")
    return background_jobs.jobs_for(CHAT)[0]


async def _by_an_accepted_suggestion(db, monkeypatch):
    async def configured():
        return True
    monkeypatch.setattr(proactive_service, "model_configured", configured)
    await ingest(found(cand(1, goal=GOAL)))
    [item] = await _rows(db, ProactiveItem)
    return background_jobs._jobs[(await proactive_service.accept(item.id, CHAT))["job_id"]]


async def _by_the_phone(db, monkeypatch):
    return background_jobs._jobs[(await phone_reads.start_task(GOAL, ["It is tidy"]))["job_id"]]


@pytest.mark.parametrize("starts", [_by_the_tool, _by_an_accepted_suggestion, _by_the_phone])
async def test_a_job_that_waited_for_a_slot_when_the_server_went_is_told_once_and_never_started(
        runs, full, restart, monkeypatch, starts):  # noqa: F811
    job = await _waits(await starts(runs, monkeypatch))
    pushed = []
    monkeypatch.setattr(desktop_status, "push", lambda kind, **kw: pushed.append((kind, kw["conversation_id"], kw["outcome"])))
    db = await restart()
    assert await _said(db, job.conversation_id) == [_note(job.goal)]
    assert await _said(db, HOLDER) == [_note(HOLDS, "job_interrupted")]                    # that one had begun
    assert [one for one in pushed if one[1] == job.conversation_id][-1:] == [
        ("turn_finished", job.conversation_id, "needs_review")]                            # and the shell, as for one that was cut
    [row] = await _mine(db, job)
    assert (row.phase, row.pause_reason) == ("cancelled", "process_interrupted")
    again = await restart()
    assert await _said(again, job.conversation_id) == [_note(job.goal)]
    await asyncio.sleep(0.1)
    assert background_jobs._jobs == {} and full.requests[GOAL] == []


async def test_a_woken_turn_that_waited_is_not_told_of_since_the_commands_end_is(runs, full, restart, monkeypatch):  # noqa: F811
    job = await _waits(await _by_a_commands_end(runs, monkeypatch))
    pushed = []
    monkeypatch.setattr(desktop_status, "push", lambda kind, **kw: kw["summary"] and pushed.append(kw["conversation_id"]))
    db = await restart()
    assert (await _said(db, HOLDER), await _said(db, CHAT)) == ([_note(HOLDS, "job_interrupted")], [])
    assert pushed == [HOLDER] and await _mine(db, job) == []


@pytest.mark.parametrize("locale", runtime_messages.MESSAGES)
async def test_what_a_woken_turn_is_to_do_is_told_to_the_model_and_shown_nowhere(runs, restart, monkeypatch, locale):  # noqa: F811
    """Its card, the island, the run list, the budget note and the note of a restart that cut it name it in his language."""
    async def his_language():
        return locale
    monkeypatch.setattr(runtime_messages, "selected_locale", his_language)
    title, frames, shown = runtime_messages.render("command_ended_goal", locale), [], []
    model = _Model({title: _steps(final="It failed.")})
    model.hold[title] = asyncio.Event()
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    monkeypatch.setattr(desktop_status, "push", lambda kind, **kw: shown.append(kw.get("title")))
    real = desktop_status.working
    monkeypatch.setattr(desktop_status, "working", lambda cid, **kw: shown.append(kw["title"]) or real(cid, **kw))
    run_registry.attach_sink(CHAT, frames.append)
    try:
        job = await _by_a_commands_end(runs, monkeypatch)
        await _wait(lambda: model.requests[title])
        asked = str(model.requests[title][0]["user"])
        assert background_tasks.WOKEN in asked and "It ended." in asked
        db = await restart()                                                    # it had begun, so it is told
        assert await _said(db, CHAT) == [
            (runtime_messages.render("job_interrupted", locale, goal=title), "interrupted")]
        [run], [spec] = await _rows(db, Run, Run.conversation_id == CHAT), await _rows(
            db, TaskRevision, TaskRevision.task_id == job.job_id)
        assert (run.user_message, spec.spec["instruction"], job.goal) == (title, title, title)
        assert title in await background_jobs._budget_note(job) and shown and set(shown) == {title}
        assert any(frame.get("goal") == title for frame in frames)
        assert background_tasks.WOKEN not in str(frames)
    finally:
        run_registry.detach_sink(CHAT, frames.append)


async def test_an_accepted_suggestion_stays_accepted_and_its_conversation_says_what_became_of_it(runs, full, restart, monkeypatch):  # noqa: F811
    job = await _waits(await _by_an_accepted_suggestion(runs, monkeypatch))
    db = await restart()
    [item] = await _rows(db, ProactiveItem)
    assert (item.status, item.job_id, item.conversation_id) == ("accepted", job.job_id, CHAT)
    assert await _said(db, CHAT) == [_note()]


# -- the end of the wait -----------------------------------------------------------------------------------------------

async def test_a_job_that_gets_its_slot_has_the_one_row_it_always_had(runs, full, restart):  # noqa: F811
    job = await _waits(await _by_the_tool())
    [waits] = await _mine(runs, job)
    assert (waits.phase, waits.version, "cloud_memory_default" in waits.privacy) == ("queued", 1, False)
    full.hold[HOLDS].set()
    await asyncio.wait_for(job.task, 10)
    [row], [attempt] = await _mine(runs, job), await _rows(runs, TaskAttempt, TaskAttempt.task_id == job.job_id)
    assert (row.phase, attempt.id, "cloud_memory_default" in row.privacy) == ("succeeded", row.attempt_id, True)
    assert len(await _rows(runs, TaskRevision, TaskRevision.task_id == job.job_id)) == 1
    db = await restart()
    assert await _said(db, CHAT) == [("tidied", "done")]


@pytest.mark.parametrize("when", ["at once", "while it waits"])
async def test_a_job_stopped_before_it_began_is_not_told_as_interrupted_later(runs, full, restart, when):  # noqa: F811
    job = await _by_the_tool()
    if when == "while it waits":
        await _waits(job)
        assert len(await _mine(runs, job)) == 1
    else:
        await asyncio.sleep(0)                                                  # it is being written down
    assert background_jobs.stop(CHAT, job.job_id)
    await asyncio.wait_for(job.task, 10)
    assert job.outcome == "stopped" and await _mine(runs, job) == []
    assert await _rows(runs, TaskRevision, TaskRevision.task_id == job.job_id) == []
    assert await _said(await restart(), CHAT) == []


async def test_a_job_whose_wait_ends_with_the_process_not_by_a_stop_is_told(runs, full, restart):  # noqa: F811
    """A server that ends in order cancels what is left: nobody stopped this job."""
    job = await _waits(await _by_the_tool())
    job.task.cancel()
    await asyncio.wait_for(job.task, 10)
    assert await _said(await restart(), CHAT) == [_note()]


async def test_a_job_that_failed_before_it_began_is_not_told_twice(runs, full, restart, monkeypatch):  # noqa: F811
    job = await _waits(await _by_the_tool())

    async def refused(*args, **kwargs):
        raise RuntimeError("no context")
    monkeypatch.setattr(task_context, "load", refused)
    full.hold[HOLDS].set()
    await asyncio.wait_for(job.task, 10)
    assert job.outcome == "blocked" and await _mine(runs, job) == []
    assert await _said(await restart(), CHAT) == []


async def test_a_start_that_is_refused_says_that_it_failed(runs, full, monkeypatch):  # noqa: F811
    """Its project was archived while it waited, say: the start is rolled back, and the waiting row with it."""
    async def refused(self, *args, **kwargs):
        raise task_service.TaskError("project_not_available")
    job = await _waits(await _by_the_tool())
    monkeypatch.setattr(TaskRepository, "start", refused)
    full.hold[HOLDS].set()
    await asyncio.wait_for(job.task, 10)
    assert (job.frame()["outcome"], job.frame()["detail"]) == ("blocked", "task_execution_failed")
    assert await _mine(runs, job) == []


async def test_a_stop_that_the_database_answers_with_its_own_error_still_ends_the_job(runs, monkeypatch):  # noqa: F811
    """Two stops almost together: the second ends the roll-back of the first with an error in place of the cancel."""
    writing = asyncio.Event()

    async def cut(*args):
        writing.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise task_service.TaskError("task_version_conflict") from None
    model = _Model({GOAL: _steps(final="tidied")})
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    monkeypatch.setattr(task_service, "record_waiting", cut)
    job = await background_jobs.start(CHAT, GOAL, [], outside_seen=False)       # every slot is free
    await writing.wait()
    assert background_jobs.stop(CHAT, job.job_id)
    await asyncio.wait_for(job.task, 10)
    assert job.outcome == "stopped" and model.requests[GOAL] == []


async def test_a_second_stop_as_the_database_connection_closes_hangs_nothing(runs, monkeypatch):  # noqa: F811
    """There the driver's thread could go without an answer to the job, which then held the line for good."""
    model = _Model({goal: _steps(final="ok") for goal in (GOAL, "The next one")})
    monkeypatch.setattr("server.orchestrator.tool_loop._get_adapter", lambda: model)
    real, second = aiosqlite.Connection.stop, []

    def closing(self):
        if not second:
            second.append(True)
            asyncio.get_running_loop().call_soon(background_jobs.stop, CHAT, job.job_id)
        return real(self)
    monkeypatch.setattr(aiosqlite.Connection, "stop", closing)
    lock = sqlite3.connect(runs.kw["bind"].url.database, isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")                                             # so the row's write is on its way
    writes = []
    event.listen(runs.kw["bind"].sync_engine, "before_cursor_execute",
                 lambda *args: writes.append(args[2]) if args[2].startswith(("INSERT", "UPDATE")) else None)
    job = await background_jobs.start(CHAT, GOAL, [], outside_seen=False)
    await begun(lambda: writes, "the row's write")
    assert background_jobs._line.locked() and background_jobs.stop(CHAT, job.job_id)
    await asyncio.sleep(0.1)
    lock.close()
    done, _ = await asyncio.wait({job.task}, timeout=5)
    after = await background_jobs.start(CHAT, "The next one", [], outside_seen=False)
    began, _ = await asyncio.wait({after.task}, timeout=5)
    assert second and done and began and (job.outcome, after.outcome) == ("stopped", "done")
    assert job.task.cancelling() == 1                                           # with two it hung mostly, not always


async def test_a_stop_counts_again_after_a_second(runs, monkeypatch):  # noqa: F811
    """Should the first one have been lost."""
    clock, lost = SimpleNamespace(monotonic=lambda: clock.now, time=time.time, now=5.0), []
    waits = []

    async def deaf(*args):
        waits.append(True)
        while len(lost) < 3:
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                lost.append(clock.now)
        raise asyncio.CancelledError
    monkeypatch.setattr(background_jobs, "time", clock)
    monkeypatch.setattr(task_service, "record_waiting", deaf)
    job = await background_jobs.start(CHAT, GOAL, [], outside_seen=False)
    await begun(lambda: waits, "the job")
    for clock.now in (5.0, 5.9, 6.1, 6.9, 7.2):
        assert background_jobs.stop(CHAT, job.job_id)
        await asyncio.sleep(0.01)
    done, _ = await asyncio.wait({job.task}, timeout=5)                         # `wait_for` would cancel it once more
    assert lost == [5.0, 6.1, 7.2] and done and job.outcome == "stopped"


async def test_a_stop_does_not_wait_for_a_database_another_program_holds_and_its_row_goes_after(runs, full, restart, monkeypatch):  # noqa: F811
    free, tries, real = asyncio.Event(), [], TaskRepository.drop_waiting

    async def held(self, task_id):
        tries.append(task_id)
        if len(tries) == 1:
            await free.wait()
            raise task_service.TaskError("task_version_conflict")               # as `repository` says of a locked database
        await real(self, task_id)
    monkeypatch.setattr(TaskRepository, "drop_waiting", held)
    job = await _waits(await _by_the_tool())
    assert background_jobs.stop(CHAT, job.job_id)
    done, _ = await asyncio.wait({job.task}, timeout=SOON_S)
    free.set()
    assert done and job.outcome == "stopped"
    await asyncio.gather(*task_service._KEPT, return_exceptions=True)
    assert await _mine(runs, job) == [] and await _said(await restart(), CHAT) == []


async def test_jobs_get_their_slots_in_the_order_they_were_started(runs, full):  # noqa: F811
    order = []
    for n in range(6):
        await background_jobs.start(f"c-{n}", f"Job {n}", [], outside_seen=False)
    real = background_jobs._execute

    async def execute(job):
        order.append(job.goal)
        return await real(job)
    background_jobs._execute, jobs = execute, background_jobs.active()
    try:
        full.hold[HOLDS].set()
        await asyncio.gather(*(job.task for job in jobs))
    finally:
        background_jobs._execute = real
    assert order == [f"Job {n}" for n in range(6)]


async def test_a_job_that_cannot_be_written_down_runs_all_the_same(runs, full, monkeypatch):  # noqa: F811
    async def refused(*args):
        raise task_service.TaskError("task_version_conflict")
    monkeypatch.setattr(task_service, "record_waiting", refused)
    job = await _waits(await _by_the_tool())
    full.hold[HOLDS].set()
    await asyncio.wait_for(job.task, 10)
    assert job.outcome == "done"


async def test_the_waiting_row_is_the_strictest_and_only_a_waiting_one_is_dropped(runs, full):  # noqa: F811
    job = await _waits(await _by_the_tool())
    [row] = await _mine(runs, job)
    assert row.privacy == {"no_learning": True, "allow_sensitive": False,
                           "driver": {"kind": "background"}}
    [began] = await _rows(runs, CompanionTask, CompanionTask.phase == "running")
    for task_id in (began.id, job.job_id):
        await task_service.forget_waiting(task_id)
    assert [one.id for one in await _rows(runs)] == [began.id] == [one.task_id for one in await _rows(runs, TaskRevision)]


async def test_a_summary_turns_row_and_what_it_says_of_its_sub_sessions_are_written_together(runs, monkeypatch):  # noqa: F811
    async def fails(*args):
        raise RuntimeError("the app went")
    monkeypatch.setitem(sub_sessions._summing, "job-sum", ["c-sub"])
    monkeypatch.setattr(sub_sessions, "_set_state", fails)
    with pytest.raises(RuntimeError):
        await task_service.record_waiting("job-sum", CHAT, "Sum up", [task_service.ANSWER_DELIVERED])
    assert await _rows(runs) == []


# -- conversations that get nothing ------------------------------------------------------------------------------------

async def test_a_deleted_conversation_gets_nothing(runs, full, restart):  # noqa: F811
    """The app went between the delete and the end of the job it stopped."""
    job = await _waits(await _by_the_tool())
    async with runs() as session:
        await sub_sessions.tombstone(session, [CHAT])
        await session.commit()
    db = await restart()
    assert await _said(db, CHAT) == [] and (await _mine(db, job))[0].phase == "cancelled"


async def test_a_temporary_conversations_job_leaves_no_row(runs, full):  # noqa: F811
    async with runs() as session:
        session.add(ConversationContext(id=CHAT, temporary=True))
        await session.commit()
    assert await _mine(runs, await _waits(await _by_the_tool())) == []


# -- who reads the row -------------------------------------------------------------------------------------------------

async def test_what_reads_task_rows_takes_a_waiting_job_for_one_and_then_for_an_interrupted_one(runs, full, restart):  # noqa: F811
    job = await _waits(await _by_the_phone(None, None))
    cid = job.conversation_id

    async def read(db):
        phone_stats._reset_for_tests()
        async with db() as session:
            return ({"running": cid in (await progress.running_now(session)).conversations,
                     "stuck": (await progress.stuck(session)).why.get(("conversation", cid)),
                     "busy": await conversation_busy.busy(session, cid),
                     "spent": await sub_sessions.tree_spend(session, [cid]),
                     "phone": [task["state"] for task in (await phone_stats.blocks(session))["outcomes"]["today"]["tasks"]
                               if task["conversation_id"] == cid]},
                    (await phone_reads.describe(session, [cid]))[cid])
    seen, listed = await read(runs)
    assert seen == {"running": True, "stuck": None, "busy": True, "spent": 0.0, "phone": []}
    assert listed["state"] == "working"
    seen, listed = await read(await restart())
    assert seen == {"running": False, "stuck": "interrupted", "busy": False, "spent": 0.0, "phone": ["unfinished"]}
    assert (listed["state"], listed["outcome"]) == ("unfinished", "interrupted")
