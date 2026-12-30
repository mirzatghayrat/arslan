"""A task cancelled in the middle of a statement frees SQLite's write lock at once (0.1.61 PR 2c).

THE FAULT. A task's transaction INSERTs, then a SELECT in the same transaction is cancelled while
it runs (Stop on a job, a closed socket, a timeout). SQLAlchemy invalidates the connection and
closes it, but Python's `sqlite3` close is `sqlite3_close_v2`: while the cancelled SELECT's cursor
is still alive (the exception's traceback keeps it in a reference cycle) the connection stays open
as a "zombie" and keeps its transaction, and with it the write lock, until the garbage collector
finalizes that cursor. Meanwhile every other write waits the 5 s `busy_timeout` and then fails
with "database is locked" (CI 38293278888; the F1 section of PR 2's CI report).

THE FIX (`server/db/session.py`): when SQLAlchemy invalidates a connection because its task was
cancelled, the transaction is rolled back before the connection is closed. The rollback queues
behind the cancelled statement on aiosqlite's worker thread, so the lock is free as soon as that
statement ends, with no garbage collection.

A SECOND CANCEL (Stop pressed twice, Stop then the socket closing, or an anyio scope, which
re-delivers its cancel at every await) finds nothing to interrupt: the rollback and the close are
queued together and nobody waits for them (v0.1.69; test_db_cancelled_anywhere.py). So a connection
with the cancelled statement still alive is never checked back in. A statement that read a TABLE
keeps its read snapshot open: every later session on that connection would read frozen data, and
its writes would fail at once with "database is locked". The tests that pin this read a table;
`SELECT held()` reads none.

The cancelled statement here is a SELECT that waits on a gate the test holds, so the cancel lands
inside it for certain, and the test decides when it ends. The garbage collector is off throughout:
the lock must not depend on it.
"""
from __future__ import annotations

import asyncio
import gc
import sqlite3
import threading
import time

import aiosqlite
import anyio
import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from server.db import session as db_session
from server.db.models import Base
from server.db.session import build_engine
from server.services import permission_store
from tests.server.conftest import SOON_S


class _Gate:
    """A SQL function `held()` that blocks aiosqlite's worker thread until the test opens it."""

    def __init__(self) -> None:
        self.inside = threading.Event()
        self.open = threading.Event()

    def __call__(self) -> int:
        self.inside.set()
        self.open.wait(10)
        return 1


def _lock(path) -> str:
    """'free' when a fresh connection can take SQLite's write lock right now (no waiting)."""
    con = sqlite3.connect(path, timeout=0)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.rollback()
        return "free"
    except sqlite3.OperationalError as exc:
        return f"held ({exc})"
    finally:
        con.close()


async def _lock_within(path, seconds: float) -> str:
    deadline = time.monotonic() + seconds
    state = _lock(path)
    while state != "free" and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
        state = _lock(path)
    return state


@pytest.fixture
def no_gc():
    gc.disable()
    try:
        yield
    finally:
        gc.enable()
        gc.collect()           # a failing run must not leave its zombie's lock to the next test


@pytest.fixture
async def db(tmp_path):
    path = tmp_path / "cancelled.db"
    engine = build_engine(f"sqlite+aiosqlite:///{path}")
    gate = _Gate()

    @event.listens_for(engine.sync_engine, "connect")
    def _gate_function(dbapi_conn, _record):  # noqa: ANN001
        dbapi_conn.create_function("held", 0, gate)

    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)"))
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield path, engine, maker, gate
    finally:
        gate.open.set()
        await engine.dispose()


async def _cancel_inside_the_select(maker, gate, *, cancels: int = 1) -> asyncio.Task:
    """A transaction INSERTs, then its SELECT is cancelled while it runs. Returns the task, ended."""
    async def writer():
        async with maker() as session:
            await session.execute(text("INSERT INTO t (v) VALUES ('uncommitted')"))
            await session.execute(text("SELECT held()"))

    task = asyncio.create_task(writer())
    assert await asyncio.to_thread(gate.inside.wait, 5), "the SELECT never started"
    for _ in range(cancels):
        task.cancel()
        await asyncio.sleep(0.05)              # the cancel lands; the statement is still running
    gate.open.set()                            # the cancelled statement ends now
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)
    return task


async def test_a_write_cancelled_mid_select_frees_the_lock_at_once_without_gc(db, no_gc):
    path, engine, maker, gate = db
    async with maker() as session:                       # committed before: must survive
        await session.execute(text("INSERT INTO t (v) VALUES ('committed')"))
        await session.commit()
    await _cancel_inside_the_select(maker, gate)
    assert await _lock_within(path, SOON_S) == "free"
    assert engine.sync_engine.pool.checkedout() == 0
    # Another write goes through at once, and only the committed row is there.
    async with maker() as session:
        await asyncio.wait_for(session.execute(text("INSERT INTO t (v) VALUES ('after')")), SOON_S)
        await session.commit()
        rows = (await session.execute(text("SELECT v FROM t ORDER BY id"))).scalars().all()
    assert rows == ["committed", "after"]


async def test_a_second_cancel_while_the_statement_runs_still_frees_the_lock(db, no_gc):
    """Stop, then the socket closes: the task is cancelled again while the rollback stands behind
    the statement in the worker thread's queue. The lock is still freed, the task still ends
    cancelled, and nothing is left checked out for the garbage collector."""
    path, engine, maker, gate = db
    await _cancel_inside_the_select(maker, gate, cancels=2)
    assert await _lock_within(path, SOON_S) == "free"
    assert engine.sync_engine.pool.checkedout() == 0
    async with maker() as session:
        await asyncio.wait_for(session.execute(text("INSERT INTO t (v) VALUES ('after')")), SOON_S)
        await session.commit()
        assert (await session.execute(text("SELECT v FROM t"))).scalars().all() == ["after"]


async def test_a_commit_already_on_its_way_is_kept_when_its_task_is_cancelled(db, no_gc, monkeypatch):
    """Committed data is never lost: the cancel lands while the COMMIT itself is on aiosqlite's
    worker thread. The rollback queues behind it, so it finds no transaction to undo."""
    path, _engine, maker, gate = db
    real_commit = aiosqlite.Connection.commit

    async def held_commit(self):
        if not gate.inside.is_set():
            def commit():
                gate()                            # the COMMIT has reached the worker; then it runs
                return self._conn.commit()
            return await self._execute(commit)
        return await real_commit(self)

    monkeypatch.setattr(aiosqlite.Connection, "commit", held_commit)

    async def writer():
        async with maker() as session:
            await session.execute(text("INSERT INTO t (v) VALUES ('committing')"))
            await session.commit()

    task = asyncio.create_task(writer())
    assert await asyncio.to_thread(gate.inside.wait, 5), "the COMMIT never started"
    task.cancel()
    await asyncio.sleep(0.05)
    gate.open.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)
    assert await _lock_within(path, SOON_S) == "free"
    async with maker() as session:
        assert (await session.execute(text("SELECT v FROM t"))).scalars().all() == ["committing"]


@pytest.mark.parametrize("cancels", [1, 2])
async def test_no_connection_is_closed_twice(db, no_gc, monkeypatch, cancels):
    """The cancelled connection is closed once, however often its task is cancelled. Then `dispose` closes the rest,
    each once. Both of aiosqlite's ways to close go through its `stop`."""
    path, engine, maker, gate = db
    closes: dict[int, int] = {}
    real_stop = aiosqlite.Connection.stop

    def counting_stop(self):
        closes[id(self)] = closes.get(id(self), 0) + 1
        return real_stop(self)

    monkeypatch.setattr(aiosqlite.Connection, "stop", counting_stop)
    await _cancel_inside_the_select(maker, gate, cancels=cancels)
    assert await _lock_within(path, SOON_S) == "free"
    async with maker() as session:
        await session.execute(text("SELECT 1"))
    await engine.dispose()
    assert len(closes) == 2 and set(closes.values()) == {1}, closes


async def test_the_busy_timeout_stays_five_seconds(db):
    _path, engine, _maker, _gate = db
    async with engine.connect() as conn:
        assert (await conn.execute(text("PRAGMA busy_timeout"))).scalar_one() == 5000


# ── fix round 1: a second cancel never hands out a connection that holds a read snapshot ──────

async def _cancelled_while_reading(maker, gate, engine, *, kind: str, how: str,
                                   table: str = "t") -> None:
    """A session (a writer that INSERTed first, or a plain reader) is cancelled while its SELECT
    reads a TABLE: twice by `task.cancel()`, or once by an anyio deadline, which re-delivers the
    cancel at every await until its scope is left. Waits until the session's shielded close ends."""
    async def work():
        async with maker() as session:
            if kind == "writer":
                await session.execute(text("INSERT INTO t (v) VALUES ('uncommitted')"))
            await session.execute(text(f"SELECT held() FROM {table}"))      # a table read

    if how == "two_cancels":
        task = asyncio.create_task(work())
        assert await asyncio.to_thread(gate.inside.wait, 5), "the SELECT never started"
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0.05)
        gate.open.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
    else:
        async def opener():
            assert await asyncio.to_thread(gate.inside.wait, 5), "the SELECT never started"
            await asyncio.sleep(0.15)            # the deadline passes while the SELECT runs
            gate.open.set()
        opening = asyncio.create_task(opener())
        with anyio.move_on_after(0.05) as scope:
            await work()
        assert scope.cancelled_caught
        await opening
    for _ in range(100):
        if engine.sync_engine.pool.checkedout() == 0:
            break
        await asyncio.sleep(0.02)
    assert engine.sync_engine.pool.checkedout() == 0


@pytest.mark.parametrize("how", ["two_cancels", "anyio_deadline"])
@pytest.mark.parametrize("kind", ["writer", "reader"])
async def test_the_pool_never_hands_out_a_cancelled_statements_snapshot(db, no_gc, kind, how):
    """After the cancel, another connection commits a row. The next users of the pool must see it,
    and their writes must go through (on the poisoned connection they read the old snapshot and
    failed at once with "database is locked")."""
    path, engine, maker, gate = db
    async with maker() as session:                       # one committed row, so the SELECT reads it
        await session.execute(text("INSERT INTO t (v) VALUES ('committed')"))
        await session.commit()
    await _cancelled_while_reading(maker, gate, engine, kind=kind, how=how)
    assert await _lock_within(path, SOON_S) == "free"
    con = sqlite3.connect(path)                          # another task commits meanwhile
    con.execute("INSERT INTO t (v) VALUES ('external')")
    con.commit()
    con.close()
    for _ in range(2):                                   # the next users of the pool
        async with maker() as session:
            seen = (await session.execute(text("SELECT v FROM t ORDER BY id"))).scalars().all()
            assert seen[:2] == ["committed", "external"], seen
            await asyncio.wait_for(session.execute(text("INSERT INTO t (v) VALUES ('next')")), SOON_S)
            await session.commit()


async def test_a_rule_removed_after_a_doubly_cancelled_read_is_gone_for_the_next_check(db, no_gc):
    """What the poisoned connection meant for permissions: an "Always" rule exists, a read session
    is cancelled twice mid-SELECT, then the user removes the rule (another connection commits the
    delete). The next permission check must not find the removed rule — on the stale snapshot it
    did, and the step went ahead without a card."""
    path, engine, maker, gate = db
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with maker() as session:
        await permission_store.add_rule(session, "app", "com.apple.Notes", label="Notes",
                                        created_from="settings")
        await session.commit()
    await _cancelled_while_reading(maker, gate, engine, kind="reader", how="two_cancels",
                                   table="permission_rules")
    con = sqlite3.connect(path)                          # the user removes the rule in Settings
    con.execute("DELETE FROM permission_rules WHERE kind = 'app' AND target = 'com.apple.Notes'")
    con.commit()
    con.close()
    async with maker() as session:
        assert await permission_store.find_rule(session, "app", "com.apple.Notes") is None


# ── fix round 1 (R3): every engine the app runs on in the tests ends its connections as production does ──

def _survives_cancels(engine) -> bool:
    return (engine.dialect.do_terminate, engine.dialect.do_rollback) == (db_session._end, db_session._roll_back)


async def test_the_api_tests_engine_survives_cancels(client):
    assert _survives_cancels(client.db_maker.kw["bind"])


def test_the_window_tests_engine_survives_cancels(portal, tmp_path, monkeypatch):
    from tests.server.conftest import build_ws_client
    app_client = build_ws_client(portal, tmp_path, monkeypatch, db_name="rollback.db")
    assert _survives_cancels(app_client.db_maker.kw["bind"])
