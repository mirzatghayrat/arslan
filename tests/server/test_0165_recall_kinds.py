"""v0.1.65: every kind recall offers returns what it names. `note` was in the enum and returned no hits; the user's
notes are memory entries (core "notes"), ranked with the rest by personal_context.assemble."""
import pytest

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
from server.registry import tool_defs
from server.registry.memory_executors import RecallExecutor
from server.services import personal_context as pc
from server.services.memory_repository import repository

NOTE = "Homebrew lives in /opt/homebrew on this Mac"


async def _recall(kind):
    token = set_caller(ToolCaller(actor="host", spawn_id=None, conversation_id="c"))
    try:
        with pc.bind(pc.TaskMemoryContext(task_id="t", run_id="r", model_is_local=True, query="homebrew")):
            args = {"query": "homebrew"} | ({"kind": kind} if kind else {})
            return (await RecallExecutor().execute(args))["hits"]
    finally:
        reset_caller(token)


@pytest.fixture
async def a_note(execution_db):
    async with repository() as repo:
        await repo.create(MemoryWrite(content=NOTE, kind="experience", scope=MemoryScope(kind="global"),
                                      core="notes"), MemoryActor(origin="user"))


@pytest.mark.parametrize("kind", [None, "fact", "learning", "note", "preference"])
async def test_a_memory_kind_returns_the_users_note(a_note, kind):
    hits = await _recall(kind)
    assert [hit["kind"] for hit in hits if hit["kind"] == "memory"] == ["memory"]
    assert NOTE in " ".join(hit["content"] for hit in hits)


async def test_material_returns_no_memory(a_note):
    assert [hit for hit in await _recall("material") if hit["kind"] == "memory"] == []


def test_the_offered_kinds_are_the_ones_tested():
    assert set(tool_defs.SCHEMAS["recall"]["properties"]["kind"]["enum"]) == {"fact", "material", "learning", "note"}
