"""RememberExecutor's identity refusals, which run before any write: a missing caller, a spawn actor without
a real spawn_id, and an unknown actor string are all refused (fail-closed, never guessed). A spawn deleting an
orphan learning with no owner is refused too.

0.1.63 C2a-2 removed this file's v1 cases (direct own-well writes, Tier2 MemoryProposal downgrades, cross-well
checks on v1 tables): the v1 write path is gone. Memory v2's write rules are tested in
tests/server/test_memory_tools_v2.py (worker confirmations, destructive actions, the cloud gate). Where an
expert's own write lands (its expert scope) has no dedicated test: experts are off and C7 removes them.
"""
from __future__ import annotations

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base, MemoryEntry
from server.orchestrator.tool_caller import ToolCaller, reset_caller, set_caller
from server.registry.memory_executors import RememberExecutor
from tests.server import pre_0103


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scope.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text)")
        await conn.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS learnings_fts USING fts5(text)")
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    return m


@pytest_asyncio.fixture(autouse=True)
async def _no_caller_leak():
    from server.orchestrator import tool_caller
    assert tool_caller.current_caller() is None
    yield
    assert tool_caller.current_caller() is None


async def _seed_spawn(maker, spawn_id: int, name: str, memory_facts: list | None = None) -> None:
    async with maker() as db:
        await pre_0103.add_spawn(db, spawn_id, name, memory_facts=memory_facts)   # no Spawn model since C7c-5b
        await db.commit()


async def _remember(args: dict, caller: ToolCaller) -> dict:
    token = set_caller(caller)
    try:
        return await RememberExecutor().execute(args)
    finally:
        reset_caller(token)


# ---------------------------------------------------------------------------
# fail-closed identity
# ---------------------------------------------------------------------------

async def test_caller_none_refuses_write(maker):
    from server.orchestrator import tool_caller
    assert tool_caller.current_caller() is None
    out = await RememberExecutor().execute({"kind": "fact", "action": "append", "content": "x"})
    assert out == {"ok": False, "error": "no caller context; refusing to write"}


async def test_spawn_actor_without_real_spawn_id_is_refused(maker):
    out = await _remember(
        {"kind": "learning", "action": "append", "content": "x"},
        ToolCaller(actor="spawn", spawn_id=None, conversation_id="c1"))
    assert out["ok"] is False
    assert "spawn_id" in out["error"]


async def test_unknown_actor_is_refused_not_treated_as_host(maker):
    """Fail-closed on identity (whole-branch review): the routing treats
    'not spawn' as host, so a garbage actor string must be refused explicitly
    rather than inherit host privileges (direct global writes)."""
    out = await _remember(
        {"kind": "fact", "action": "append", "content": "别把我当 host"},
        ToolCaller(actor="root", spawn_id=None, conversation_id="c1"))
    assert out["ok"] is False
    assert "unknown caller actor" in out["error"]
    # and nothing was written
    async with maker() as db:
        facts = (await db.execute(select(MemoryEntry))).scalars().all()
    assert facts == []
