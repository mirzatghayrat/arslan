"""Once after the update to v0.1.69: the permission ledger's rows of conversations that were deleted before it go for good
(the owner's decision, 2026-12-25). Since v0.1.69 a delete takes them itself (`api/conversations.delete_conversation`).

DELETE-BY: v0.1.70, with its two calls in `main`: what an older version left is past its 90 days by then or soon after.
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import String, and_, cast, delete, func, literal, select
from sqlalchemy.dialects.sqlite import insert

from server.db import session as db_session
from server.db.models import ApprovalEvent, ScheduledTask, Setting
from server.services import sub_sessions

logger = logging.getLogger(__name__)

#: The setting that says it was done, written in the same transaction as the delete.
DONE = "ledger_cleared_of_deleted"
_work: asyncio.Task | None = None


def _of_a_deleted_one():
    """A row whose conversation carries the delete's mark, except what an existing scheduled task names."""
    named = ApprovalEvent.conversation_id
    tasks = select(func.coalesce(func.nullif(ScheduledTask.conversation_id, ""),      # as the scheduler names it
                                 literal("scheduled-") + cast(ScheduledTask.id, String)))
    return and_(named.in_(sub_sessions.tombstones()), named.not_in(tasks))


async def start() -> None:
    """Called before anything of this start can ask: only rows that are there by now are looked at."""
    global _work
    async with db_session.AsyncSessionLocal() as db:
        if await db.get(Setting, DONE) is not None:
            return
        newest = await db.scalar(select(func.max(ApprovalEvent.id))) or 0
    _work = asyncio.create_task(_clear(newest))


async def _clear(newest: int) -> None:
    """All of it or nothing: ended in the middle, the next start does it."""
    try:
        async with db_session.AsyncSessionLocal() as db:
            # first, for the write lock: what is a deleted conversation doesn't change under the delete
            await db.execute(insert(Setting).values(key=DONE, value="1").on_conflict_do_nothing())
            gone = (await db.execute(delete(ApprovalEvent).where(ApprovalEvent.id <= newest, _of_a_deleted_one())
                                     .execution_options(synchronize_session=False))).rowcount
            await db.commit()
        logger.info("permission ledger: %d row(s) of conversations deleted earlier cleared", gone)
    except Exception as exc:  # noqa: BLE001 — the next start tries again
        logger.warning("permission ledger: rows of conversations deleted earlier not cleared: %s", type(exc).__name__)


async def stop() -> None:
    global _work
    if _work is not None:
        _work.cancel()
        await asyncio.gather(_work, return_exceptions=True)
        _work = None
