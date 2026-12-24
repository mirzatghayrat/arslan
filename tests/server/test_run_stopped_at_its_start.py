"""A stop or a time limit that lands while a run is only just starting: a run whose row exists gets its end.

Nothing here waits for a clock. Every task made while a run starts counts its steps (one step: from one wait to the next),
and the stop lands at the end of the n-th, for every n until the run's own work has begun."""
import asyncio
import itertools
from collections.abc import Coroutine

import pytest
from sqlalchemy import select

from arslan import execution_budget
from server.db.models import CompanionTask, Run
from server.services import background_tasks, checkpoints, host_run, personal_context, run_registry, run_temp, task_service
from server.services.task_repository import TaskError, repository

pytestmark = pytest.mark.asyncio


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
    """`turn(emit, body)` in a task, `stop(task, clocks)` at the end of its `step`-th step and at the next `times - 1`.
    Returns the task, the frames, whether the stop landed at all, and whether the run's own work began."""
    loop, frames, clocks, count, landed, began = asyncio.get_running_loop(), [], set(), itertools.count(1), [], []

    async def body(_emit):
        began.append(True)
        await asyncio.Event().wait()

    def stepped() -> None:
        clocks.update(clock.timeout for clock in execution_budget._clocks.get())
        if len(landed) < times and next(count) >= step and (landed or not began) and stop(task, clocks, conversation):
            landed.append(True)
    loop.set_task_factory(lambda loop, coro, **kw: asyncio.Task(_Counted(coro, stepped), loop=loop, **kw))
    task = asyncio.Task(_Counted(turn(frames.append, body), stepped), loop=loop)
    until = loop.time() + 10
    try:
        while not task.done() and (landed or not began):
            assert loop.time() < until, f"stopped at step {step}, it never ended"
            await asyncio.wait({task}, timeout=0.01)
    finally:
        loop.set_task_factory(None)
    if not landed:
        task.cancel()
        await asyncio.wait({task})
    return task, frames, bool(landed), began


def _his_stop(task, _clocks, _conversation) -> bool:
    return task.cancel()


def _the_limit(_task, clocks, _conversation) -> bool:
    for clock in clocks:
        clock.reschedule(asyncio.get_running_loop().time())
    return bool(clocks)


def _the_runs_stop(_task, _clocks, conversation) -> bool:
    return any([run_registry.cancel(run_id) for run_id in run_registry.active_for(conversation)])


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
    (_his_stop, 1, (asyncio.CancelledError,), "cancelled", None),
    (_his_stop, 2, (asyncio.CancelledError,), "cancelled", None),
    (_the_runs_stop, 1, (type(None),), "cancelled", None),
    (_the_limit, 1, (TimeoutError, execution_budget.BudgetExceeded), "failed", "task_budget_exhausted")])
@pytest.mark.parametrize("way", [_alone, _in_a_task])
async def test_wherever_a_stop_lands_in_a_runs_start_its_row_gets_its_end(execution_db, left, way, stop, times, ends, status,
                                                                          error):
    rows = 0
    for step in itertools.count(1):
        conversation = f"c{step}"
        for told in left.values():
            told.clear()
        task, frames, landed, began = await _started(lambda emit, body, cid=conversation: way(cid, emit, body), conversation, step, stop,
                                              times)
        if not landed:
            break
        where = f"stopped at step {step}"
        assert isinstance(asyncio.CancelledError() if task.cancelled() else task.exception(), ends), where
        for run in await _runs(execution_db, conversation):
            rows += 1
            assert (run.status, run.error_text, run.ended_at is not None) == (status, error, True), where
            assert [e["run_id"] for e in frames if e["type"] == "run_cancelled"] == [run.id], where
            assert all(told == [run.id] for told in left.values()), (where, left)
        assert stop is _the_limit or not began, f"{where}, its work began"      # a limit's cancel comes a turn later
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
    assert [e["run_id"] for e in frames if e["type"] == "run_cancelled"] == [run.id]
    async with execution_db() as db:
        assert (await db.scalar(select(CompanionTask.phase))) == "cancelled"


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
