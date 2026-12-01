"""B7 (v0.1.66): deleting a memory clears only the conversation summaries that may hold it.

Before, any deletion cleared every summary in every conversation. Now a summary is cleared when its parent tree
(a) has a receipt citing the entry, (b) is where the entry came from, or (c) has history older than the first receipt.
Run prompts are still all cleared."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, ArslanSummary, ContextReceiptRecord, Run
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository

T0 = datetime(2026, 11, 1)


@pytest.fixture
async def store(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    async with repository() as repo:
        entry = await repo.create(MemoryWrite(content="Prefers tea", scope=MemoryScope(kind="global")),
                                  MemoryActor(origin="user"))
    return execution_db, entry


def _receipt(conversation, used=(), at=T0, task="t", run="turn-x"):
    return ContextReceiptRecord(
        id=f"r-{conversation}-{task}", conversation_id=conversation, task_id=task, run_id=run, created_at=at,
        receipt={"id": "x", "task_id": task, "run_id": run, "memory_mode": "normal",
                 "used": [{"id": ref, "kind": "memory", "revision": 1} for ref in used]})


async def _conversation(db, conversation, *, at=T0 + timedelta(hours=1), parent=None, run_id=None):
    if parent is not None:
        db.add(ConversationContext(id=conversation, kind="side", parent_id=parent))
    message = ArslanMessage(conversation_id=conversation, role="user", content="hello", timestamp=at, run_id=run_id)
    db.add(message)
    await db.flush()
    db.add(ArslanSummary(conversation_id=conversation, summary=f"summary of {conversation}",
                         up_to_message_id=message.id))
    return message


async def _forget(entry):
    async with repository() as repo:
        await repo.delete_entry(entry["id"], entry["version"], MemoryActor(origin="user"))


async def _left(execution_db):
    async with execution_db() as db:
        return sorted((await db.scalars(select(ArslanSummary.conversation_id))).all())


async def test_only_the_summaries_that_may_hold_it_are_cleared(store):
    execution_db, entry = store
    async with execution_db() as db:
        db.add(_receipt("floor", at=T0))                                     # receipts began at T0
        await _conversation(db, "used")
        db.add(_receipt("used", used=[entry["id"]], at=T0 + timedelta(hours=2), task="t-used"))
        await _conversation(db, "parent")                                     # a side chat of it used the entry
        await _conversation(db, "child", parent="parent")
        db.add(_receipt("child", used=[entry["id"]], at=T0 + timedelta(hours=2), task="t-child"))
        await _conversation(db, "sibling", parent="parent")                   # reads the parent's history
        await _conversation(db, "kept")                                       # its turns never used the entry
        db.add(_receipt("kept", used=["another-entry"], at=T0 + timedelta(hours=2), task="t-kept"))
        await _conversation(db, "old", at=T0 - timedelta(days=30))           # history from before receipts
        db.add(Run(conversation_id="kept", system_prompt="prompt with memory", injected_kb="kb"))
        await db.commit()
    await _forget(entry)
    assert await _left(execution_db) == ["kept"]
    async with execution_db() as db:                                          # run prompts: still every one
        assert (await db.scalars(select(Run.system_prompt))).all() == [None]


async def test_the_conversation_a_memory_came_from_loses_its_summary(store):
    """(b): it was said there, not read from memory, so no receipt cites it; its messages are suppressed now, and
    an older summary that folded them in would bring it back."""
    execution_db, _ = store
    async with execution_db() as db:
        db.add(_receipt("floor", at=T0))
        source = await _conversation(db, "source")
        await _conversation(db, "elsewhere")
        await db.commit()
    async with repository() as repo:
        entry = await repo.create(MemoryWrite(content="Likes green", scope=MemoryScope(kind="global")),
                                  MemoryActor(origin="extractor", conversation_id="source", source_message_id=source.id))
    await _forget(entry)
    assert await _left(execution_db) == ["elsewhere"]


async def test_a_source_known_only_by_its_task_or_its_run(store):
    """A source's task id is found on that task's receipts; its run id (a runs.id) on the run's messages."""
    execution_db, _ = store
    async with execution_db() as db:
        db.add(_receipt("floor", at=T0))
        await _conversation(db, "by-task")
        db.add(_receipt("by-task", at=T0 + timedelta(hours=2), task="task-9"))
        run = Run(conversation_id="by-run")
        db.add(run)
        await db.flush()
        await _conversation(db, "by-run", run_id=run.id)
        await _conversation(db, "elsewhere")
        await db.commit()
    async with repository() as repo:
        first = await repo.create(MemoryWrite(content="Uses vim", scope=MemoryScope(kind="global")),
                                  MemoryActor(origin="extractor", task_id="task-9"))
        second = await repo.create(MemoryWrite(content="Uses fish", scope=MemoryScope(kind="global")),
                                   MemoryActor(origin="extractor", source_run_id=run.id))
    await _forget(first)
    assert await _left(execution_db) == ["by-run", "elsewhere"]
    await _forget(second)
    assert await _left(execution_db) == ["elsewhere"]


async def test_with_no_receipt_ever_written_every_summary_goes(store):
    execution_db, entry = store
    async with execution_db() as db:
        await _conversation(db, "a")
        await _conversation(db, "b")
        await db.commit()
    await _forget(entry)
    assert await _left(execution_db) == []
