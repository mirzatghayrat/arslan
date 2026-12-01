"""turn_facts.save_facts: what a turn noticed is stored as memory entries, through the repository alone.

v0.1.66 (memory merge): the v1 facts layer (memory_compat, the /facts routes) is gone; these tests moved here from
test_memory_compat.py and keep its gates."""
import pytest
from sqlalchemy import select

from server.db.models import MemorySource
from server.orchestrator import memory
from server.services import personal_context as pc
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository
from server.services.turn_facts import save_facts
from tests.server.memory_seed import active_contents, add_manual_fact


@pytest.fixture
async def active_memory(execution_db):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    return execution_db


async def test_extraction_cannot_claim_manual_authority(active_memory):
    facts = [{"content": "Use examples", "source": "manual"}]
    assert await save_facts(facts) == []                       # no trusted task context: nothing is stored
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True)):
        created = await save_facts(facts)
        assert created[0].status == "proposed"
        assert await memory.facts_text(include_sensitive=True) == ""
    assert await active_contents() == []


async def test_legacy_prompt_helper_obeys_trusted_task_scope(active_memory):
    await add_manual_fact("Use compact answers")
    assert await memory.facts_text(include_sensitive=True) == ""
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, query="Answer the question")):
        assert "Use compact answers" in await memory.facts_text()
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", no_memory=True)):
        assert await memory.facts_text(include_sensitive=True) == ""


async def test_extraction_honors_learning_and_secret_gates(active_memory):
    for controls in ({"no_learning": True}, {"temporary": True}):
        with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a", **controls)):
            assert await save_facts([{"content": "Remember this"}]) == []
    with pc.bind(pc.TaskMemoryContext(task_id="task-a", run_id="run-a")):
        assert await save_facts([{"content": "password=veryprivatevalue"}]) == []


async def test_a_near_duplicate_noticed_fact_is_not_saved_twice(active_memory):
    """D1 (0.1.55): two almost identical facts minutes apart were both saved."""
    ctx = pc.TaskMemoryContext(task_id="task-a", run_id="run-a", model_is_local=True, auto_activate_noticed=True)
    with pc.bind(ctx):
        first = await save_facts([{"content": "用户关注并比较 Hermes、OpenClaw 等各类 AI agent 的取舍"}])
        again = await save_facts([{"content": "用户关注并比较 Hermes、OpenClaw 等各类 AI agent 的取舍。"},
                                  {"content": "用户在做一款水利调度解谜游戏"}])
    assert len(first) == 1
    assert [f.content for f in again] == ["用户在做一款水利调度解谜游戏"]


async def test_a_noticed_fact_records_the_turn_it_came_from(active_memory):
    """B1 provenance: the conversation, message, run and task of the turn, from the bound context (the extractor's
    old `provenance=` argument was never stored, and is gone)."""
    message_id = await memory.add_message("conv-p", "user", "I like tea")
    ctx = pc.TaskMemoryContext(task_id="task-p", run_id="run-p", conversation_id="conv-p", model_is_local=True,
                               auto_activate_noticed=True, source_message_id=message_id)
    with pc.bind(ctx):
        [fact] = await save_facts([{"content": "The user likes tea"}])
    assert (fact.status, fact.content, fact.version) == ("active", "The user likes tea", 1)
    async with repository() as repo:
        [source] = (await repo.db.execute(select(MemorySource).where(MemorySource.entry_id == fact.entry_id))).scalars()
    assert source.source_kind == "extractor"
    assert source.source_ref == {"task_id": "task-p", "message_id": message_id, "conversation_id": "conv-p"}
    assert source.created_at is not None


def test_the_wire_frame_keeps_what_undo_needs():
    """D1: the socket rebuilds event frames (ws/arslan._to_frame); fact_saved used to
    keep only the text, so the chat line had nothing to undo with."""
    from server.ws.arslan import _to_frame
    frame = _to_frame({"type": "fact_saved", "content": "你关注 Hermes", "sensitive": False,
                       "entry_id": "e-1", "version": 1})
    assert frame == {"type": "fact_saved", "content": "你关注 Hermes", "sensitive": False,
                     "entry_id": "e-1", "version": 1}
