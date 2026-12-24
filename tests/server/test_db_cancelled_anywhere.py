"""However often a task is cancelled, and wherever that lands, the pool gets its connection back (v0.1.69).

THE FAULT. A cancel makes SQLAlchemy roll back and close the connection, and it waited for both. A cancel that landed
in one of those waits left the pool's own bookkeeping half done: the connection stayed checked out for good (15 of them
and the server has no database until a restart), or a closed one went back and failed the next write with "no active
connection", or a close() waited for ever beside the stop() that ended its worker thread.

THE INVARIANT. After any number of cancels at any points: no connection is checked out, the next write goes through, what
the write had not committed is gone, no task is left waiting, every worker thread ends, and so does the loop.

It holds in the one place where a connection goes back (`server/db/session.py`), so no caller has to cancel only once.
The garbage collector is off while a write is cancelled, and the write's CancelledError is kept, as a log or a traceback's
own reference cycle would: the pool may need neither to be gone.
"""
from __future__ import annotations

import asyncio
import gc
import random
import threading
import time

import aiosqlite
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from server.db.session import build_engine

ROWS = 3                                # a write's rows: all of them are there, or none


async def _write(maker, kept: list | None = None) -> None:
    try:
        async with maker() as session:
            for _ in range(ROWS):
                await session.execute(text("INSERT INTO t (x) VALUES (:x)"), {"x": "a" * 500})
                await session.execute(text("SELECT count(*) FROM t"))
            await session.commit()
    except asyncio.CancelledError as exc:
        if kept is not None:
            kept.append(exc)
        raise


async def _settled(engine) -> None:
    """What the cancelled task left to itself (a session's close runs in a task of its own) is over soon, or never."""
    until = time.monotonic() + 3
    while (left := asyncio.all_tasks() - {asyncio.current_task()}) or engine.pool.checkedout():
        assert time.monotonic() < until, f"{engine.pool.status()}; tasks left: {left}"
        await asyncio.sleep(0.001)


async def _holds(engine, maker) -> None:
    await _settled(engine)
    await asyncio.wait_for(_write(maker), 3)
    async with maker() as session:
        assert (await session.execute(text("SELECT count(*) FROM t"))).scalar_one() % ROWS == 0


async def _all_closed(engine, threads: int) -> None:
    await engine.dispose()
    gc.collect()                        # a connection cut while it was being opened was never the pool's
    until = time.monotonic() + 3
    while threading.active_count() > threads:
        assert time.monotonic() < until, "a connection's worker thread is still there"
        await asyncio.sleep(0.01)


def _in_a_loop_of_its_own(work, *, limit: float) -> None:
    """asyncio.run(work()), which has to return: a close that waits for ever keeps it from ending."""
    ended: list = []

    def run() -> None:
        try:
            ended.append(asyncio.run(work()))
        except BaseException as exc:  # noqa: BLE001 — raised again below, in the test's own thread
            ended.append(exc)
    gc.collect()
    gc.disable()
    try:
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(limit)
        assert not thread.is_alive(), "the loop did not end"
    finally:
        gc.enable()
        gc.collect()
    if isinstance(ended[0], BaseException):
        raise ended[0]


@pytest.fixture
def steps(monkeypatch):
    """Calls `steps.on(n)` as the n-th request goes to the database driver: each is a point where a cancel can land."""
    class Steps:
        n, on = 0, staticmethod(lambda n: None)
    real = aiosqlite.Connection._execute

    async def counted(self, *args, **kwargs):
        Steps.n += 1
        Steps.on(Steps.n)
        return await real(self, *args, **kwargs)
    monkeypatch.setattr(aiosqlite.Connection, "_execute", counted)
    return Steps


@pytest.mark.parametrize("cancels", [1, 2, 3])
def test_a_write_cancelled_at_any_step_gives_its_connection_back(tmp_path, steps, cancels):
    """At each request of a write, the ones that open its connection too, with 0 to 3 turns of the loop between two
    cancels."""
    path = tmp_path / "each.db"

    async def one(step: int, gap: int) -> bool:
        kept, threads = [], threading.active_count()
        engine = build_engine(f"sqlite+aiosqlite:///{path}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        reached = asyncio.Event()
        steps.n, steps.on = 0, lambda n: reached.set() if n == step else None
        task = asyncio.create_task(_write(maker, kept))
        first = asyncio.create_task(reached.wait())
        await asyncio.wait({task, first}, return_when=asyncio.FIRST_COMPLETED)
        first.cancel()
        steps.on = lambda n: None
        hit = not task.done()
        for _ in range(cancels):
            task.cancel()
            for _ in range(gap):
                await asyncio.sleep(0)
        await asyncio.wait({task}, timeout=3)
        assert task.done(), f"cancelled at step {step}, the write never ended"
        del task, first                 # they hold the error, too
        try:
            await _holds(engine, maker)
            kept.clear()
            await _all_closed(engine, threads)
        except Exception as exc:  # noqa: BLE001 — said with the point it came from
            raise AssertionError(f"cancelled {cancels} times at step {step}, {gap} turns apart: {exc!r}") from exc
        return hit

    async def work() -> None:
        engine = build_engine(f"sqlite+aiosqlite:///{path}")
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, x TEXT)"))
        await engine.dispose()
        for gap in range(4 if cancels > 1 else 1):
            step = 1
            while await one(step, gap):
                step += 1
            assert step > 25, "the write has fewer steps than this test was written for"

    _in_a_loop_of_its_own(work, limit=90)


@pytest.mark.parametrize("cancels", [1, 2, 3])
def test_writes_cancelled_at_random_points_leave_a_whole_pool(tmp_path, cancels):
    """Many at once, more than the pool has connections, so some are cancelled in the pool's queue. The loop is left with
    writes still being cancelled."""
    chance, kept = random.Random(7), []

    async def work() -> None:
        threads = threading.active_count()
        engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'random.db'}")
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, x TEXT)"))

        async def cancelled() -> None:
            task = asyncio.create_task(_write(maker, kept))
            await asyncio.sleep(chance.random() * 0.03)
            for _ in range(cancels):
                task.cancel()
                for _ in range(chance.randrange(4)):
                    await asyncio.sleep(0)
            await asyncio.wait({task}, timeout=10)
            assert task.done(), "a cancelled write never ended"
        for _ in range(15):
            await asyncio.gather(*(cancelled() for _ in range(20)))
            await _holds(engine, maker)
        kept.clear()
        await _all_closed(engine, threads)
        last = [asyncio.create_task(_write(maker)) for _ in range(20)]
        await asyncio.sleep(0.01)
        for task in last:
            task.cancel()

    _in_a_loop_of_its_own(work, limit=90)
