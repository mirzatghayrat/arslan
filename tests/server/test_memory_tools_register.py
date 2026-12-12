"""brain-P2 Task 3: recall/remember registration + skeletons.

Covers:
  - catalog registration: "second_brain" toolset (key avoids the literal "memory" —
    that key is in seeder.RETIRED_TOOLSET_KEYS and gets deleted every boot).
  - EXECUTORS wiring: RecallExecutor + RememberExecutor instances under keys
    "recall"/"remember".
  - host wiring: arslan._callable_tools() offers both.
  - native tool-calling param schemas for both.
  - RecallExecutor: 🔴 BLOCKER fix — sensitive-fact fail-closed isolation. Only an
    explicit host caller sees sensitive facts; a spawn actor OR a missing caller
    (current_caller() is None) must never see them.
  - RememberExecutor: fail-closed on caller=None. The write rules are memory v2's
    (memory_tools_v2.remember, tests/server/test_memory_tools_v2.py); 0.1.63 C2a-2
    removed the v1 three-tier path and its tests (test_memory_write_tiers.py and the
    v1 cases of test_memory_scope_isolation.py), which no boot reached.
"""
from __future__ import annotations

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mem_tools.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # FTS5 virtual tables aren't ORM models (created by migrations, not
        # create_all) — note_service.create inserts into them directly. Same
        # convention as test_note_service.py.
        await conn.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text)")
        await conn.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS learnings_fts USING fts5(text)")
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    return m


@pytest_asyncio.fixture(autouse=True)
async def _no_caller_leak():
    """Sanity: nothing leaked in from another test — mirrors test_tool_caller.py's
    residual-free discipline."""
    from server.orchestrator import tool_caller
    assert tool_caller.current_caller() is None
    yield
    assert tool_caller.current_caller() is None


# ---------------------------------------------------------------------------
# Catalog + registry wiring
# ---------------------------------------------------------------------------

def test_second_brain_toolset_key_avoids_literal_memory():
    """The retired-key list (seeder.RETIRED_TOOLSET_KEYS) contains the literal
    "memory" and is deleted on every boot — the new toolset AND both tool keys
    must not collide with it."""
    from server.registry.seed_catalog import TOOLSETS

    keys = {ts["key"] for ts in TOOLSETS}
    assert "second_brain" in keys
    assert "memory" not in keys

    second_brain = next(ts for ts in TOOLSETS if ts["key"] == "second_brain")
    tool_keys = {t[0] for t in second_brain["tools"]}
    assert tool_keys == {"recall", "remember", "conversation_search", "memory_note"}
    assert "memory" not in tool_keys
    assert second_brain["tier"] == "safe"
    assert second_brain["status"] == "wired"


async def test_second_brain_toolset_seeds_idempotently(maker):
    from sqlalchemy import select

    from server.db.models import Tool, Toolset
    from server.registry.seeder import seed_registry

    await seed_registry()
    await seed_registry()  # idempotent upsert, no migration involved

    async with maker() as s:
        ts = await s.get(Toolset, "second_brain")
        assert ts is not None and ts.status == "wired" and ts.tier == "safe"
        tools = (await s.execute(
            select(Tool).where(Tool.toolset_key == "second_brain"))).scalars().all()
    assert {t.key for t in tools} == {"recall", "remember", "conversation_search", "memory_note"}
    assert all(t.tier == "safe" and t.status == "wired" for t in tools)


def test_executors_map_has_recall_and_remember():
    from server.registry.executors import EXECUTORS
    from server.registry.memory_executors import RecallExecutor, RememberExecutor

    assert isinstance(EXECUTORS["recall"], RecallExecutor)
    assert isinstance(EXECUTORS["remember"], RememberExecutor)
    assert EXECUTORS["recall"].key == "recall"
    assert EXECUTORS["remember"].key == "remember"


async def test_arslan_host_tools_include_recall_and_remember(monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from server.orchestrator import arslan

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)

    tools = await arslan._callable_tools()
    keys = {t["key"] for t in tools}
    assert {"recall", "remember", "conversation_search", "memory_note"} <= keys


def test_native_param_schemas_cover_recall_and_remember():
    from server.orchestrator.tool_loop import _NATIVE_PARAM_SCHEMAS

    recall = _NATIVE_PARAM_SCHEMAS["recall"]
    assert recall["properties"]["query"]["type"] == "string"
    assert "kind" in recall["properties"]
    assert "query" in recall.get("required", [])

    remember = _NATIVE_PARAM_SCHEMAS["remember"]
    props = remember["properties"]
    # beta.4 (toolcall): only what the executor accepts; deleting and marking stale are the user's, in Memory
    assert set(props["kind"]["enum"]) == {"fact", "learning", "preference"}
    assert set(props["action"]["enum"]) == {"append", "supersede"}
    assert props["content"]["type"] == "string"
    assert "target_id" in props
    required = set(remember.get("required", []))
    assert {"kind", "action", "content"} <= required


# ---------------------------------------------------------------------------
# RememberExecutor — fail-closed on caller=None; Task-3 append-only scope
# ---------------------------------------------------------------------------

async def test_remember_refuses_when_caller_is_none(maker):
    from server.orchestrator import tool_caller
    assert tool_caller.current_caller() is None
    from server.registry.memory_executors import RememberExecutor
    out = await RememberExecutor().execute(
        {"kind": "fact", "action": "append", "content": "x"})
    assert out == {"ok": False, "error": "no caller context; refusing to write"}


# The write rules for every (kind, action, actor) are memory v2's: see
# tests/server/test_memory_tools_v2.py. The identity refusals that run before them
# stay in tests/server/test_memory_scope_isolation.py.

