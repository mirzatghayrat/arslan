"""Whether anything runs in a conversation (#490 review), for the endpoints that change what a conversation is or
how it remembers: turning a quick question into a chat (server/api/phone.py) and the window's context switches
(server/api/companion.py).

A chat turn holds the conversation's turn lock from before it loads its context and stores its message, and it
registers its run only later, so the lock is what covers that window; a background job or a task may run on after
a turn ends. turn_undo keeps its own check: it asks about one turn's runs and tasks, not the conversation's.
"""
from __future__ import annotations

from sqlalchemy import select

from server.db.task_models import CompanionTask


async def busy(db, conversation_id: str, *, holding_lock: bool = False) -> bool:
    from server.services import background_jobs, run_registry
    from server.ws import arslan as ws_arslan
    lock = ws_arslan._turn_locks.get(conversation_id)
    if (not holding_lock and lock is not None and lock.locked()) or run_registry.active_for(conversation_id):
        return True
    if any(job.phase != "finished" for job in background_jobs.jobs_for(conversation_id)):
        return True
    return bool(await db.scalar(select(CompanionTask.id).where(
        CompanionTask.conversation_id == conversation_id, CompanionTask.phase.in_(("running", "verifying"))).limit(1)))


async def hold_below(db, conversation_id: str, held: list) -> bool:
    """Before a conversation moves to another project: takes the turn locks of what goes with it (its sub-sessions at any
    depth, its side chats) into `held`, for the caller to release after its commit. False when one of them runs."""
    from server.db.models import ConversationContext
    from server.services import sub_sessions
    from server.ws import arslan as ws_arslan
    below = (await sub_sessions.tree(db, conversation_id))[1:]
    below += (await db.scalars(select(ConversationContext.id).where(
        ConversationContext.parent_id == conversation_id, ConversationContext.kind == sub_sessions.SIDE))).all()
    locks = [ws_arslan._turn_lock(cid) for cid in below]
    if any(lock.locked() for lock in locks):
        return False
    for lock in locks:                       # free, so none of these waits: nothing starts between the check and here
        await lock.acquire()
        held.append(lock)
    for cid in below:
        if await busy(db, cid, holding_lock=True):
            return False
    return True
