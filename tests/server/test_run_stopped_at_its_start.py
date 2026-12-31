"""A stop or a time limit that lands while a run is only just starting: a run whose row exists gets its end, and so does its
task's row, without which no later turn of the conversation is accepted. A job and a temporary turn say that they ended.

Nothing here waits for a clock. Every task made while a run starts counts its steps (one step: from one wait to the next),
and the stop lands at the end of the n-th, for every n until the run's own work has begun. Two starts go by first: what
they leave ready (compiled SQL, a connection) takes steps that the counted ones then don't have."""
import asyncio
import contextlib
import itertools
from collections.abc import Coroutine

import anyio
import pytest
from sqlalchemy import select

from arslan import execution_budget
from arslan.companion.contracts import TaskSpec
from server.db.models import CompanionTask, Run
from server.orchestrator import arslan
from server.services import (background_jobs, background_tasks, checkpoints, host_run, personal_context, run_registry, run_temp,
                             sub_sessions, task_service, temporary_turn)
from server.services.task_repository import TaskError, repository

pytestmark = pytest.mark.asyncio
names = itertools.count(1)


class _Counted(Coroutine):
    def __init__(self, inner, stepped):
        self.inner, self.stepped = inner, stepped

    def send(self, value):
        waits_for = self.inner.send(value)
        self.stepped()
        return waits_for

    def throw(self, *error):
        waits_for = self.inner.throw(*error)
        self.stepped()
        return waits_for

    def close(self):
        self.inner.close()

    def __await__(self):
        return self.inner.__await__()


@pytest.fixture
def left(monkeypatch):
    """What a run leaves behind goes with it: each of these is told of its end once."""
    told = {"over": [], "finish": [], "temp": []}
    over, finish, temp = background_tasks.over, checkpoints.finish, run_temp.finish

    async def finished(run_id):
        told["finish"].append(run_id)
        await finish(run_id)
    monkeypatch.setattr(background_tasks, "over", lambda run_id, **kw: (told["over"].append(run_id), over(run_id, **kw)))
    monkeypatch.setattr(checkpoints, "finish", finished)
    monkeypatch.setattr(run_temp, "finish", lambda run_id: (told["temp"].append(run_id), temp(run_id)))
    return told


async def _started(turn, conversation: str, step: int, stop, times: int = 1):
    """`turn(emit, body)` in a task and an anyio scope, `stop(task, clocks, conversation, scope)` at the end of its `step`-th
    step and at the next `times - 1`.
    Returns the task, the frames, whether the stop landed at all, and whether the run's own work began."""
    loop, frames, clocks, count, landed, began = asyncio.get_running_loop(), [], set(), itertools.count(1), [], []
    scope = anyio.CancelScope()

    async def body(_emit):
        began.append(True)
        await asyncio.Event().wait()

    async def scoped():
        with scope:
            return await turn(frames.append, body)

    def stepped() -> None:
        assert loop.time() < until, f"stopped at step {step}, it goes round for ever"       # raised in the task: it ends
        clocks.update(clock.timeout for clock in execution_budget._clocks.get())
        if len(landed) < times and next(count) >= step and (landed or not began) and stop(task, clocks, conversation, scope):
            landed.append(True)
    loop.set_task_factory(lambda loop, coro, **kw: asyncio.Task(_Counted(coro, stepped), loop=loop, **kw))
    until = loop.time() + 10
    task = asyncio.Task(_Counted(scoped(), stepped), loop=loop)
    try:
        while not task.done() and (landed or not began):
            assert loop.time() < until + 1, f"stopped at step {step}, it never ended"
            await asyncio.wait({task}, timeout=0.01)
    finally:
        loop.set_task_factory(None)
    if not landed:
        task.cancel()
        await asyncio.wait({task})
    return task, frames, bool(landed), began


def _a_bare_cancel(task, *_) -> bool:
    """As a quitting process ends its tasks: none of the ways to stop a run came first."""
    return task.cancel()


def _the_limit(_task, clocks, *_) -> bool:
    for clock in clocks:
        clock.reschedule(asyncio.get_running_loop().time())
    return bool(clocks)


def _the_runs_stop(_task, _clocks, conversation, _scope) -> bool:
    return any([run_registry.cancel(run_id) for run_id in run_registry.active_for(conversation)])


def _his_window_closes(_task, _clocks, _conversation, scope) -> bool:
    """A cancelled scope cancels again on every turn of the loop until its task is out of it."""
    scope.cancel()
    return True


async def _runs(db, conversation: str) -> list[Run]:
    async with db() as session:
        return list((await session.scalars(select(Run).where(Run.conversation_id == conversation))).all())


def _alone(conversation, emit, body):
    return host_run.execute(conversation, "question", emit, body)


async def _in_a_task(conversation, emit, body):
    """As a chat turn is started: its row is linked to its task's (`TaskRuntime.link_run`)."""
    context = personal_context.TaskMemoryContext(task_id=f"task-{conversation}", run_id="first", conversation_id=conversation)
    with personal_context.bind(context):
        return await task_service.run_turn(lambda cid, message, sink: host_run.execute(cid, message, sink, body),
                                           conversation, "question", emit)


@pytest.mark.parametrize("stop,times,ends,status,error", [
    (_a_bare_cancel, 1, (asyncio.CancelledError,), "cancelled", "process_interrupted"),
    (_a_bare_cancel, 2, (asyncio.CancelledError,), "cancelled", "process_interrupted"),
    (_the_runs_stop, 1, (type(None),), "cancelled", None),
    (_his_window_closes, 1, (type(None),), "cancelled", "process_interrupted"),
    (_the_limit, 1, (TimeoutError, execution_budget.BudgetExceeded), "failed", "task_budget_exhausted")])
@pytest.mark.parametrize("way", [_alone, _in_a_task])
async def test_wherever_a_stop_lands_in_a_runs_start_its_row_gets_its_end(execution_db, left, way, stop, times, ends, status,
                                                                          error):
    rows = 0
    for step in itertools.chain((9999, 9999), itertools.count(1)):
        conversation = f"c{next(names)}"
        for told in left.values():
            told.clear()
        task, frames, landed, began = await _started(lambda emit, body, cid=conversation: way(cid, emit, body), conversation, step, stop,
                                              times)
        if step == 9999:
            continue
        if not landed:
            break
        where = f"stopped at step {step}"
        assert isinstance(asyncio.CancelledError() if task.cancelled() else task.exception(), ends), where
        for run in await _runs(execution_db, conversation):
            rows += 1
            assert (run.status, run.error_text, run.ended_at is not None) == (status, error, True), where
            if stop is _his_window_closes:          # nobody is there to be told, and what comes after the row may be cut
                continue
            by = "user" if stop is _the_runs_stop else "limit" if stop is _the_limit else "shutdown"
            assert [(e["run_id"], e["by"]) for e in frames if e["type"] == "run_cancelled"] == [(run.id, by)], where
            assert all(told == [run.id] for told in left.values()), (where, left)
        # a limit's cancel, and a scope's, comes a turn later
        assert stop in (_the_limit, _his_window_closes) or not began, f"{where}, its work began"
        assert not run_registry.active_for(conversation), where
    assert rows > 1 and step > 5, "no stop landed after the row was there"


async def test_a_stop_that_was_written_down_first_still_ends_the_run_as_stopped(execution_db, left, monkeypatch):
    """`task_service.cancel` writes the task's row, then cancels its work: in between, the task takes no run any more."""
    real, frames = task_service.TaskRuntime.link_run, []

    async def link(self, run_id):
        async with repository() as repo:
            await repo.cancel(self.task_id)
        await real(self, run_id)
    monkeypatch.setattr(task_service.TaskRuntime, "link_run", link)

    async def body(_emit):
        raise AssertionError("the work of a stopped run began")
    assert await _in_a_task("c", frames.append, body) is None
    [run] = await _runs(execution_db, "c")
    assert (run.status, run.error_text) == ("cancelled", None)
    assert [(e["run_id"], e["by"]) for e in frames if e["type"] == "run_cancelled"] == [(run.id, "user")]
    async with execution_db() as db:
        assert (await db.scalar(select(CompanionTask.phase))) == "cancelled"


async def test_a_stop_of_the_task_is_his_too(execution_db, left):
    """The Stop of a task's own card, which names the task and no run."""
    frames, began = [], asyncio.Event()

    async def body(_emit):
        began.set()
        await asyncio.Event().wait()
    turn = asyncio.create_task(_in_a_task("c", frames.append, body))
    await asyncio.wait({asyncio.create_task(began.wait())}, timeout=10)
    async with execution_db() as db:
        task_id = await db.scalar(select(CompanionTask.id))
    await task_service.cancel(task_id)
    await asyncio.wait({turn}, timeout=10)
    assert [e["by"] for e in frames if e["type"] == "run_cancelled"] == ["user"]
    [run] = await _runs(execution_db, "c")
    assert (run.status, run.error_text) == ("cancelled", None)


async def test_a_run_its_task_does_not_take_is_a_failed_one(execution_db, left, monkeypatch):
    async def link(self, run_id):
        raise TaskError("task_version_conflict")
    monkeypatch.setattr(task_service.TaskRuntime, "link_run", link)

    async def body(_emit):
        raise AssertionError("its work began")
    with pytest.raises(TaskError, match="task_version_conflict"):
        await _in_a_task("c", lambda _event: None, body)
    [run] = await _runs(execution_db, "c")
    assert (run.status, run.error_text) == ("failed", "task_version_conflict") and left["temp"] == [run.id]


async def test_a_stop_as_the_row_cannot_be_written_is_still_a_stop(execution_db, monkeypatch):
    asked, answer = asyncio.Event(), asyncio.Event()

    async def start(**_kwargs):
        asked.set()
        await answer.wait()
        raise RuntimeError("database is locked")
    monkeypatch.setattr(host_run.run_recorder.RunRecorder, "start", start)
    task = asyncio.create_task(host_run.execute("c", "question", lambda _event: None, None))
    await asked.wait()
    task.cancel()
    await asyncio.sleep(0)
    answer.set()
    await asyncio.wait({task})
    assert task.cancelled()


def _context(conversation: str, task: str):
    return personal_context.bind(personal_context.TaskMemoryContext(task_id=task, run_id="first", conversation_id=conversation))


async def _waiting(conversation: str, driver: dict) -> CompanionTask:
    """A task that waits: a goal for its Start, any other one to be resumed."""
    async with repository() as repo:
        await repo.create(TaskSpec.model_validate({
            "id": f"task-{conversation}", "scope": {"kind": "task", "owner_id": "local", "task_id": f"task-{conversation}"},
            "instruction": "question", "locale": "en", "memory_mode": "disabled",
            "acceptance": [task_service.ANSWER_DELIVERED]}), conversation, privacy={
                "no_learning": True, "cloud_memory_allowed": False, "allow_sensitive": False, "driver": driver})
        row = await repo.get(f"task-{conversation}")
        if "goal" in driver:
            await repo.park_goal(row.id, {})
        else:
            await repo._advance(row, "state_changed", changes={"phase": "waiting_user", "pause_reason": "task_input_required"})
        return row


async def _a_turn(conversation, _row, emit, body):
    return await _in_a_task(conversation, emit, body)


async def _a_resumed_turn(conversation, row, emit, body):
    return await task_service.resume_turn(row.id, row.version, conversation, emit)


async def _a_resumed_entry(conversation, row, emit, body):
    with _context(conversation, row.id):
        return await task_service.resume_entry(row.id, row.version, conversation, "question", emit,
                                               lambda sink: host_run.execute(conversation, "question", sink, body),
                                               ctx=personal_context.current())


async def _a_started_goal(conversation, row, emit, body):
    with _context(conversation, row.id):
        return await task_service.run_turn(lambda cid, message, sink: host_run.execute(cid, message, sink, body),
                                           conversation, "question", emit, _goal_row=row.id)


HOST, GOAL = {"kind": "host"}, {"kind": "background", "goal": True}


@pytest.mark.parametrize("stop,ends", [(_a_bare_cancel, ("cancelled", "user_cancelled")),
                                       (_his_window_closes, ("cancelled", "user_cancelled")),
                                       (_the_limit, ("waiting_user", "task_budget_exhausted"))])
@pytest.mark.parametrize("way,before", [(_a_turn, None), (_a_resumed_turn, HOST), (_a_resumed_entry, HOST), (_a_started_goal, GOAL)])
async def test_wherever_a_stop_lands_in_a_tasks_start_the_next_turn_is_accepted(execution_db, monkeypatch, way, before, stop, ends):
    """Under a clock of its own, as a chat turn runs (`governed`)."""
    ended = 0
    for step in itertools.chain((9999, 9999), itertools.count(1)):
        conversation, works = f"t{next(names)}", []
        row = await _waiting(conversation, before) if before else None

        def turn(emit, body, cid=conversation, row=row, works=works):
            works.append(body)
            return execution_budget.governed(way)(cid, row, emit, body)

        async def answer(cid, message, emit, works=works, **_kwargs):
            return await host_run.execute(cid, message, emit, works[0])
        monkeypatch.setattr(arslan, "_handle_answer", answer)              # what `resume_turn` runs
        task, _, landed, _ = await _started(turn, conversation, step, stop)
        if step == 9999:
            continue
        if not landed:
            break
        if stop is _his_window_closes and task_service._KEPT:       # what writes the end outlives a turn cancelled so
            await asyncio.wait(set(task_service._KEPT))
        async with execution_db() as db:
            now = (await db.execute(select(CompanionTask.phase, CompanionTask.pause_reason).where(
                CompanionTask.conversation_id == conversation))).all()
        where = f"stopped at step {step}: {now}"
        started = now and (row is None or tuple(now[0]) != (row.phase, row.pause_reason))
        assert not started or tuple(now[0]) == ends, where
        ended += bool(started)
        assert not task_service.active(f"task-{conversation}"), where

        async def fine(_emit):
            return "fine"
        with _context(conversation, f"next-{conversation}"):
            assert await task_service.run_turn(lambda cid, message, sink: host_run.execute(cid, message, sink, fine),
                                               conversation, "And now?", lambda _event: None) == "fine", where
    assert ended > 5 and step > 20, "no stop landed after the row was there"


async def test_a_limit_that_comes_as_the_turn_has_ended_waiting_is_said_as_the_limit(execution_db, monkeypatch):
    """The turn asked the user something and its end is written: the clock then runs out, and the row stays as it is."""
    clocks = []

    @contextlib.asynccontextmanager
    async def then_the_limit():
        async with repository() as repo:
            yield repo
            ended = clocks and (await repo.get("task-c")).phase == "waiting_user"
        if ended:                                       # committed
            clocks.pop().timeout.reschedule(asyncio.get_running_loop().time())
            await asyncio.Event().wait()
    monkeypatch.setattr(task_service, "repository", then_the_limit)

    async def turn():
        async def asks(_emit):
            clocks.extend(execution_budget._clocks.get()[:1])
            task_service.current().pause_reason = "task_input_required"
            return "Which one?"
        return await _in_a_task("c", lambda _event: None, asks)
    with pytest.raises((TimeoutError, execution_budget.BudgetExceeded)):
        await execution_budget.governed(turn)()
    async with execution_db() as db:
        assert (await db.execute(select(CompanionTask.phase, CompanionTask.pause_reason))).all() == [
            ("waiting_user", "task_input_required")]


async def test_a_resume_that_cannot_read_what_was_asked_starts_nothing(execution_db, monkeypatch):
    row = await _waiting("c", HOST)

    async def unread(*_args):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(task_service, "_asked_in", unread)
    with pytest.raises(RuntimeError):
        await task_service.resume_turn(row.id, row.version, "c", lambda _event: None)
    async with execution_db() as db:
        assert (await db.execute(select(CompanionTask.phase, CompanionTask.version))).all() == [("waiting_user", row.version)]


async def test_a_delete_waits_for_a_run_it_stopped_before_its_first_step(execution_db, monkeypatch):
    tee, deletes = host_run.run_recorder.RunRecorder.tee, []

    async def delete():
        await sub_sessions._stop_for_delete(["c"], None, None)
        return run_registry.active_for("c")

    def then_deleted(self, emit):               # in line before the run's own task, which is made right after this
        deletes.append(asyncio.create_task(delete()))
        return tee(self, emit)
    monkeypatch.setattr(host_run.run_recorder.RunRecorder, "tee", then_deleted)

    async def body(_emit):
        raise AssertionError("the work of a stopped run began")
    assert await host_run.execute("c", "question", lambda _event: None, body) is None
    assert await deletes[0] == []
    assert [run.status for run in await _runs(execution_db, "c")] == ["cancelled"]


async def test_a_job_stopped_before_its_first_step_ends_as_stopped(execution_db, monkeypatch):
    async def waits(_job):
        raise AssertionError("it got in line")
    monkeypatch.setattr(background_jobs, "_write_down", waits)
    job = background_jobs.start_placed("c", "Tidy my notes", [], (None, None), outside_seen=False)
    assert background_jobs.stop("c", job.job_id)
    await asyncio.wait({job.task}, timeout=10)
    assert (job.phase, job.outcome) == ("finished", "stopped") and not job.runs


async def test_a_temporary_turn_stopped_before_its_first_step_says_so_once(monkeypatch):
    register, frames = run_registry.register, []

    def and_stop(run_id, conversation_id, task, **kwargs):
        register(run_id, conversation_id, task, **kwargs)
        task.cancel()
    monkeypatch.setattr(run_registry, "register", and_stop)
    assert await temporary_turn.execute("c", "question", frames.append) is None
    assert [frame["type"] for frame in frames] == ["run_cancelled"] and not run_registry.active_for("c")
