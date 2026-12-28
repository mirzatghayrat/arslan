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

from server.config import settings

logger = logging.getLogger(__name__)


def build_engine(db_url: str, *, poolclass=None) -> AsyncEngine:
    """Create an async engine with SQLite concurrency pragmas applied.

    The tests' shared engines are built here too (tests/server/conftest.py), so they run SQLite
    the way the app does: WAL, where a reader left behind by a cancelled statement does not
    block the next writer's COMMIT, and with foreign keys enforced. `poolclass` is for them.
    """
    engine = create_async_engine(db_url, echo=False, hide_parameters=True,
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

    _survive_cancels(engine.dialect)
    return engine


def _survive_cancels(dialect) -> None:  # noqa: ANN001
    """A connection goes back to its pool whole or closed, however often its task is cancelled and wherever that lands.

    SQLAlchemy runs both of these in the middle of the pool's bookkeeping, and as it has them, both wait. A cancel in such
    a wait left the bookkeeping half done: the connection stayed checked out for good, or a closed one went back and failed
    the next write with "no active connection". So the close waits for nothing, and a rollback that is cut takes its
    connection back first, which has no wait either."""
    dialect.do_terminate = _end
    dialect.do_rollback = _roll_back


def _end(connection) -> None:  # noqa: ANN001
    """Ends a connection nobody will use again: its rollback and its close are put in its worker thread's queue, and that is
    all.

    The rollback comes first, since Python's sqlite3 close is `sqlite3_close_v2`: while the cancelled statement's cursor
    lives (the CancelledError's traceback holds it in a reference cycle) a closed connection lives on as a zombie with its
    transaction, and with it the write lock, until the garbage collector runs; every other write would wait `busy_timeout`
    and fail with "database is locked". In the queue both come after the statement that was cut, so the lock is free as soon
    as that ends. A COMMIT already queued runs first, and the rollback finds no transaction.

    `stop` is aiosqlite's own end without a wait (0.22.1). Its close() beside it would never return. `_tx` is its queue, a
    private name that SQLAlchemy's dialect uses too: tests/server/test_db_cancelled_anywhere.py fails when it is gone."""
    driver = connection.driver_connection
    driver._tx.put_nowait((None, lambda: driver._conn.rollback()))
    driver.stop()


def _roll_back(connection) -> None:  # noqa: ANN001
    """The pool rolls a connection back as it returns, and a cancel there leaves it checked out: SQLAlchemy lets the
    CancelledError out before the check-in. `invalidate` ends the connection and checks it in."""
    try:
        connection.rollback()
    except asyncio.CancelledError as exc:
        connection.invalidate(exc)
        raise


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
