"""v0.1.65: a scheduled fire into a conversation that is busy with a turn.

The one-active-turn index (`uq_companion_active_conversation`) refuses the fire's start with `task_version_conflict`
before its body writes a run row. Before this fix the refusal escaped `scheduler._fire` as a crash, logged every tick.
Now the fire waits for the next tick: no run row, no failure counted, still due, and it fires once the conversation
is free. A "fire now" into a busy conversation becomes due, so the next tick fires it too.
"""
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import select

from server.db.models import ScheduledTask, ScheduledTaskRun
from server.orchestrator import arslan as arslan_mod
from server.services import scheduler, task_context

CID = "c-busy"


async def _task(db, due=None) -> ScheduledTask:
    async with db() as session:
        task = ScheduledTask(name="t", prompt="summarise", schedule_kind="interval", interval_s=900, enabled=True,
                             next_due_at=due or datetime.utcnow(), conversation_id=CID)
        session.add(task)
        await session.commit()
        await session.refresh(task)
    return task


async def _state(db, task_id):
    async with db() as session:
        runs = (await session.execute(select(ScheduledTaskRun))).scalars().all()
        task = await session.get(ScheduledTask, task_id)
    return [(run.outcome, run.reason) for run in runs], task


class _Busy:
    """A chat turn holding the conversation until the block ends."""

    async def __aenter__(self):
        held, self.release = asyncio.Event(), asyncio.Event()

        async def chat_body(sink):
            held.set()
            await self.release.wait()
        self.chat = asyncio.create_task(task_context.execute_entry(CID, "hello", lambda e: None, chat_body))
        await held.wait()

    async def __aexit__(self, *exc):
        self.release.set()
        await self.chat


async def test_a_fire_into_a_busy_conversation_waits_for_the_next_tick(execution_db, monkeypatch):
    fired = []

    async def fake_answer(conversation_id, user_message, emit, **kw):
        fired.append(user_message)
        return "done"
    monkeypatch.setattr(arslan_mod, "_handle_answer", fake_answer)
    task = await _task(execution_db)
    due = task.next_due_at
    async with _Busy():
        for _ in range(scheduler.PAUSE_AFTER_FAILURES + 1):   # more busy ticks than the auto-pause allows
            await scheduler._fire(task)                       # returns: no crash
        runs, row = await _state(execution_db, task.id)
        assert fired == [] and runs == []
        assert row.enabled and row.consecutive_failures == 0 and row.next_due_at == due
        assert [t.id for t in await scheduler.due_tasks(datetime.utcnow())] == [task.id]   # the next tick picks it up

    await scheduler._fire(row)                                 # the conversation is free now
    runs, row = await _state(execution_db, task.id)
    assert fired == ["summarise"] and runs == [("ok", "")]
    assert row.consecutive_failures == 0 and row.next_due_at > due


async def test_fire_now_into_a_busy_conversation_is_due_on_the_next_tick(execution_db, monkeypatch):
    async def fake_answer(conversation_id, user_message, emit, **kw):
        return "done"
    monkeypatch.setattr(arslan_mod, "_handle_answer", fake_answer)
    task = await _task(execution_db, due=datetime.utcnow() + timedelta(hours=1))
    assert await scheduler.due_tasks(datetime.utcnow()) == []
    async with _Busy():
        await scheduler._fire(task)                            # what fire-now runs
    runs, row = await _state(execution_db, task.id)
    assert runs == [] and row.consecutive_failures == 0
    assert [t.id for t in await scheduler.due_tasks(datetime.utcnow())] == [task.id]


async def test_a_conflict_after_the_fire_ran_is_not_read_as_busy(execution_db, monkeypatch):
    """task_repository maps a locked database and a version race to `task_version_conflict` too, and the turn's own
    writes after its body (a checkpoint, the finish) can raise it. That fire ran: it must not be made due again
    (review of #1010, M1)."""
    import pytest

    from server.services import task_service
    from server.services.task_repository import TaskError
    fired = []

    async def fake_answer(conversation_id, user_message, emit, **kw):
        fired.append(user_message)
        return "done"
    monkeypatch.setattr(arslan_mod, "_handle_answer", fake_answer)
    real = task_service.TaskRuntime.checkpoint

    async def checkpoint(self, reason, **kw):
        if reason == "attempt_output":
            raise TaskError("task_version_conflict")
        return await real(self, reason, **kw)
    monkeypatch.setattr(task_service.TaskRuntime, "checkpoint", checkpoint)
    task = await _task(execution_db)
    with pytest.raises(TaskError):
        await scheduler._fire(task)
    runs, row = await _state(execution_db, task.id)
    assert fired == ["summarise"] and runs == [("ok", "")]
    assert row.next_due_at > datetime.utcnow()
    assert await scheduler.due_tasks(datetime.utcnow()) == []
