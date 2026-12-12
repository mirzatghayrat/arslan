"""beta.4 (item 9): recall names each entry once, and leaves out the core sets the turn's memory block already shows.

Before, a recall hit carried its ids three times (`[id vN]` in its text, `hits[0].references`, and the whole
`receipt.used`), and "About you" / Arslan's notes, always in the turn's block, came back on every recall. The
receipt is still stored (the memory block's own record, `personal_context.record`); only the model's copy loses it.
No similarity merging: an entry is left out only when that exact entry at that version is in view.
"""
import json

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
from server.registry.memory_executors import RecallExecutor
from server.services import personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository

NOTE = "Homebrew lives in /opt/homebrew on this Mac"
FACT = "The build uses Homebrew's python for the docs"


@pytest.fixture
async def store(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    async with repository() as repo:
        note = await repo.create(MemoryWrite(content=NOTE, kind="experience", scope=MemoryScope(kind="global"),
                                             core="notes"), MemoryActor(origin="user"))
        fact = await repo.create(MemoryWrite(content=FACT, kind="preference", scope=MemoryScope(kind="global")),
                                 MemoryActor(origin="user"))
    return note, fact


def _ctx():
    return pc.TaskMemoryContext(task_id="t", run_id="r", conversation_id="c1", model_is_local=True, query="homebrew")


async def _recall(caller, *, block=False):
    token = set_caller(caller)
    try:
        with pc.bind(_ctx()):
            if block:           # the turn's memory block, as arslan.py assembles and records it
                personal = await pc.assemble("homebrew")
                assert NOTE in personal.text
                await pc.record(personal)
            return await RecallExecutor().execute({"query": "homebrew", "kind": "fact"})
    finally:
        reset_caller(token)


HOST = ToolCaller(actor="host", spawn_id=None, conversation_id="c1")


async def test_a_recall_names_each_entry_once(store):
    note, fact = store
    result = await _recall(HOST)
    text = json.dumps(result, ensure_ascii=False)
    for entry in (note, fact):
        assert text.count(entry["id"]) == 1, text
    assert "receipt" not in result and all("references" not in hit for hit in result["hits"])


async def test_the_receipt_is_still_stored(store):
    from server.db import session as db_session
    from server.db.models import ContextReceiptRecord
    note, fact = store
    await _recall(HOST)
    async with db_session.AsyncSessionLocal() as db:
        receipts = [row.receipt for row in (await db.execute(select(ContextReceiptRecord))).scalars()]
    assert any({ref["id"] for ref in r["used"]} == {note["id"], fact["id"]} for r in receipts), receipts


async def test_a_core_note_the_turns_block_shows_is_not_returned_again(store):
    note, fact = store
    result = await _recall(HOST, block=True)
    content = " ".join(hit["content"] for hit in result["hits"])
    assert FACT in content and NOTE not in content and note["id"] not in json.dumps(result)


async def test_without_the_block_a_recall_still_returns_the_core_note(store):
    result = await _recall(HOST)
    assert NOTE in " ".join(hit["content"] for hit in result["hits"])


async def test_a_specialist_still_gets_the_core_note_the_hosts_block_showed(store):
    """A specialist's prompt doesn't carry the host's block, so its recall isn't narrowed by it."""
    result = await _recall(ToolCaller(actor="spawn", spawn_id=5, conversation_id="c1"), block=True)
    assert NOTE in " ".join(hit["content"] for hit in result["hits"])


async def test_a_second_recall_still_returns_what_the_first_returned(store):
    """Only the turn's block counts as in view: a recall's own answer doesn't narrow the next one."""
    token = set_caller(HOST)
    try:
        with pc.bind(_ctx()):
            first = await RecallExecutor().execute({"query": "homebrew"})
            second = await RecallExecutor().execute({"query": "homebrew"})
    finally:
        reset_caller(token)
    assert NOTE in first["hits"][0]["content"] and NOTE in second["hits"][0]["content"]
