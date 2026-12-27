"""A scheduled fire ended by its wall-time limit finishes its own run row (the single-flight gate).

The limit's cancel reaches `_fire_body` as CancelledError (which `except Exception` does not catch) and turns into
TimeoutError only outside it; before, the row stayed open and every later due fire was skipped as overlapping until
the app restarted. The limit here is the real one (task_service._run's asyncio.timeout) around a real `_fire`, with
only the model turn stubbed.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from arslan import execution_budget
from arslan.execution_budget import Budget, Limits
from server.db import session as db_session
from server.db.models import Base, ScheduledTask, ScheduledTaskRun
from server.orchestrator import arslan
from server.services import scheduler, task_service


@pytest.fixture
async def memdb(tmp_path, monkeypatch):
    # The app's own engine: on a bare one, a statement cut by the limit keeps the next write waiting until it fails.
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{tmp_path / 's.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", Session)
    yield Session
    for t in list(scheduler._tasks):
        t.cancel()
    scheduler._tasks.clear()
    await engine.dispose()


def _limit(monkeypatch, seconds: float) -> None:
    monkeypatch.setattr(task_service, "run_budget", lambda *_a, **_k: Budget(Limits(wall_seconds=seconds)))


async def _seed(Session, **overrides) -> int:
    fields = dict(name="report", prompt="do the report", schedule_kind="interval", interval_s=3600, enabled=True,
                  consecutive_failures=0, next_due_at=datetime.utcnow() - timedelta(minutes=1))
    fields.update(overrides)
    async with Session() as db:
        task = ScheduledTask(**fields)
        db.add(task)
        await db.commit()
        return task.id


async def _rows(Session, task_id):
    async with Session() as db:
        return list((await db.execute(select(ScheduledTaskRun).where(ScheduledTaskRun.task_id == task_id)
                                      .order_by(ScheduledTaskRun.id))).scalars().all())


async def _task(Session, task_id):
    async with Session() as db:
        return await db.get(ScheduledTask, task_id)


def _ends_in(seconds: float) -> None:
    """The run's own wall clocks end this soon from now. Called in the turn: a limit that short from the start could
    end on a busy machine before the fire has begun, when there is nothing to finish or to count."""
    clocks = execution_budget._clocks.get()
    assert clocks
    for clock in clocks:
        clock.timeout.reschedule(asyncio.get_running_loop().time() + seconds)


def _hang(monkeypatch, started: asyncio.Event | None = None):
    async def hang(conversation_id, user_message, emit, **kwargs):
        if started is not None:
            started.set()
        else:
            _ends_in(0.05)
        await asyncio.Event().wait()
    monkeypatch.setattr(arslan, "_handle_answer", hang)


async def _fire_once(Session, task_id):
    await scheduler._fire(await _task(Session, task_id))


async def test_time_limit_finishes_the_row_and_the_next_fire_runs(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)
    _hang(monkeypatch)
    with pytest.raises(TimeoutError):
        await _fire_once(memdb, task_id)

    rows = await _rows(memdb, task_id)
    assert [r.outcome for r in rows] == ["error"]
    assert "time limit" in rows[0].reason and rows[0].finished_at is not None
    assert not await scheduler.has_inflight(task_id)
    assert (await _task(memdb, task_id)).consecutive_failures == 1

    # The next due fire runs (it is not skipped as overlapping) and succeeds.
    async with memdb() as db:
        (await db.get(ScheduledTask, task_id)).next_due_at = datetime.utcnow() - timedelta(seconds=1)
        await db.commit()

    async def ok(conversation_id, user_message, emit, **kwargs):
        return "done"
    monkeypatch.setattr(arslan, "_handle_answer", ok)
    _limit(monkeypatch, 30)
    await scheduler.tick()
    for t in list(scheduler._tasks):
        await asyncio.gather(t, return_exceptions=True)
    assert [r.outcome for r in await _rows(memdb, task_id)] == ["error", "ok"]
    assert (await _task(memdb, task_id)).consecutive_failures == 0


async def test_three_time_limits_pause_the_task_once_each(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)
    _hang(monkeypatch)
    for _ in range(3):
        with pytest.raises(TimeoutError):
            await _fire_once(memdb, task_id)
    task = await _task(memdb, task_id)
    assert task.consecutive_failures == 3          # exactly one count per timeout: no double count
    assert task.enabled is False and "time limit" in (task.paused_reason or "")
    assert [r.outcome for r in await _rows(memdb, task_id)] == ["error"] * 3


async def test_a_stop_of_the_fire_finishes_the_row_uncounted_and_propagates(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)
    started = asyncio.Event()
    _hang(monkeypatch, started)
    fire = asyncio.ensure_future(_fire_once(memdb, task_id))
    await asyncio.wait_for(started.wait(), 10)
    fire.cancel()
    with pytest.raises(asyncio.CancelledError):
        await fire
    rows = await _rows(memdb, task_id)
    assert [r.outcome for r in rows] == ["error"]
    assert rows[0].reason == "cancelled"
    assert (await _task(memdb, task_id)).consecutive_failures == 0     # a cancel is not a failure
    assert not await scheduler.has_inflight(task_id)


async def test_a_fire_ending_normally_as_the_limit_is_reached_finishes_once(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)

    async def just_in_time(conversation_id, user_message, emit, **kwargs):
        _ends_in(0.05)
        await asyncio.sleep(0.045)
        return "done"
    monkeypatch.setattr(arslan, "_handle_answer", just_in_time)
    try:
        await _fire_once(memdb, task_id)
    except TimeoutError:
        pass
    rows = await _rows(memdb, task_id)
    assert len(rows) == 1 and rows[0].outcome in {"ok", "error"}
    assert (await _task(memdb, task_id)).consecutive_failures == (0 if rows[0].outcome == "ok" else 1)


async def test_an_error_while_recording_a_failure_still_closes_the_row(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)

    async def broken(conversation_id, user_message, emit, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(arslan, "_handle_answer", broken)
    real = scheduler.record_outcome
    calls = []

    async def flaky(*args, **kwargs):
        calls.append(kwargs.get("reason"))
        if len(calls) == 1:
            raise RuntimeError("db hiccup")
        return await real(*args, **kwargs)
    monkeypatch.setattr(scheduler, "record_outcome", flaky)
    with pytest.raises(RuntimeError, match="db hiccup"):      # still reported, but the row is not left open
        await _fire_once(memdb, task_id)
    rows = await _rows(memdb, task_id)
    assert [r.outcome for r in rows] == ["error"] and rows[0].reason == "db hiccup"
    assert (await _task(memdb, task_id)).consecutive_failures == 1


async def test_a_user_cancel_through_the_turn_keeps_its_reason_and_is_not_counted(memdb, monkeypatch):
    task_id = await _seed(memdb)
    _limit(monkeypatch, 30)

    async def cancelled_turn(conversation_id, user_message, emit, **kwargs):
        task_service.current().cancelled = True       # what a user's stop records on the run's task
    monkeypatch.setattr(arslan, "_handle_answer", cancelled_turn)
    await _fire_once(memdb, task_id)
    rows = await _rows(memdb, task_id)
    assert [(r.outcome, r.reason) for r in rows] == [("error", "cancelled by user")]
    assert (await _task(memdb, task_id)).consecutive_failures == 0
