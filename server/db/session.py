"""Async SQLAlchemy engine, WAL pragmas, and session dependency."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator

from sqlalchemy import event, text
from sqlalchemy.exc import DatabaseError, OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.util.concurrency import in_greenlet

from server.config import settings

logger = logging.getLogger(__name__)


def build_engine(db_url: str, *, poolclass=None) -> AsyncEngine:
    """Create an async engine with SQLite concurrency pragmas applied.

    The tests' shared engines are built here too (tests/server/conftest.py), so they run SQLite
    the way the app does: WAL, where a reader left behind by a cancelled statement does not
    block the next writer's COMMIT, and with foreign keys enforced. `poolclass` is for them.
    """
    engine = create_async_engine(db_url, echo=False,
                                 **({"poolclass": poolclass} if poolclass is not None else {}))

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _record):  # noqa: ANN001
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        # What is deleted or overwritten is zeroed in the file, not only unlinked: "erased" holds for the bytes too
        # (run_redact), also for a row's earlier copies, which later writes leave behind in freed space.
        cursor.execute("PRAGMA secure_delete=ON")
        cursor.close()

    return install_cancel_rollback(engine)


def install_cancel_rollback(engine: AsyncEngine) -> AsyncEngine:
    """Give an engine the rollback below (`build_engine` does; so do the tests' own engines, so
    the app under test behaves as it does in production). Installing it twice is a no-op."""
    if not event.contains(engine.sync_engine, "invalidate", _roll_back_a_cancelled_transaction):
        event.listen(engine.sync_engine, "invalidate", _roll_back_a_cancelled_transaction)
    return engine


def _roll_back_a_cancelled_transaction(dbapi_conn, record, exception) -> None:  # noqa: ANN001
    """A task cancelled mid-statement frees SQLite's write lock at once, not when GC runs.

    On the cancel SQLAlchemy invalidates the connection and closes it, without a rollback. But
    Python's sqlite3 close is `sqlite3_close_v2`: while the cancelled statement's cursor is still
    alive (the CancelledError's traceback holds it in a reference cycle) the connection lives on
    as a zombie with its transaction open, and a transaction that has written holds the write
    lock. Every other write then waits `busy_timeout` and fails with "database is locked" until
    the garbage collector finalizes that cursor (0.1.61 PR 2c; PR 2's CI report, F1).

    So the transaction is rolled back here, before the close. The rollback queues on aiosqlite's
    worker thread behind the cancelled statement, and the close SQLAlchemy queues next comes after
    it, so the lock is free as soon as that statement ends. Nothing committed is touched: a COMMIT
    already queued runs first, and the rollback then finds no transaction. An invalidated
    connection never commits, so nothing is lost that the close would have kept.

    If the task is cancelled again while the rollback waits (Stop pressed twice, Stop then the
    socket closing, or an anyio scope, which re-delivers its cancel at every await), that
    CancelledError goes up as it is. The rollback is already queued and still frees the lock, but
    SQLAlchemy then skips the close and checks the connection back in with the cancelled statement
    alive until GC: a statement that read a table keeps its read snapshot, so the next sessions on
    that connection would read stale rows and their writes would fail at once ("database is
    locked"). So it is soft-invalidated first: recycled (closed, once) at its next checkout, never
    handed out again (PR 2c fix round 1). Outside a greenlet (the garbage collector's cleanup) no
    IO is possible, and nothing is done."""
    if not isinstance(exception, asyncio.CancelledError) or not in_greenlet():
        return
    try:
        dbapi_conn.rollback()
    except asyncio.CancelledError:
        record.invalidate(soft=True)           # cancelled again: recycle it at its next checkout
        raise
    except Exception:  # noqa: BLE001 — the close that follows still runs, as before
        logger.warning("rollback of a cancelled transaction failed", exc_info=True)


async def drop_index_pieces(session: AsyncSession) -> bool:
    """After an erase was committed: the search index only notes that a text is gone, and keeps its pieces until it merges them.
    Merged to the end, a few pages at a time, each its own transaction, so other writers get their turn. (Its `secure-delete`
    would take each out at once, but a message then takes 10 to 40 ms to change or delete, also with its chat.) False when it
    couldn't: the pieces are still there."""
    if not await session.scalar(text("SELECT 1 FROM sqlite_master WHERE name = 'arslan_messages_fts'")):
        return True
    pages, changed = -500, 2                         # below zero: what is merged already too, once
    try:
        while changed > 1:                           # as SQLite says to ask whether it is done
            before = await session.scalar(text("SELECT total_changes()"))
            await session.execute(text("INSERT INTO arslan_messages_fts(arslan_messages_fts, rank) VALUES ('merge', :pages)"),
                                  {"pages": pages})
            changed, pages = await session.scalar(text("SELECT total_changes()")) - before, 500
            await session.commit()
            await asyncio.sleep(0.11)                # a writer that waits asks again every 0.1 s, and gives up after 5 s
        return True
    except DatabaseError as exc:                     # locked, or the index is damaged: the texts and files still go
        await session.rollback()
        logger.warning("the search index couldn't be merged after an erase: %s", exc.orig)
        return False


async def drop_old_pages(session: AsyncSession) -> None:
    """After an erase was committed: the pages as they were before it can still stand in the write-ahead log. Moved into the
    database and cut off, unless someone is reading: then they go with a later checkpoint. The wait is short, since every
    other write waits meanwhile."""
    await session.execute(text("PRAGMA busy_timeout=250"))
    try:
        await session.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    except OperationalError as exc:                  # the erase itself stands
        logger.warning("the write-ahead log couldn't be cut after an erase: %s", exc.orig)
    finally:
        await session.execute(text("PRAGMA busy_timeout=5000"))


engine: AsyncEngine = build_engine(settings.db_url)
AsyncSessionLocal = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async DB session."""
    async with AsyncSessionLocal() as session:
        yield session
