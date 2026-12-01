import dataclasses
import datetime as dt

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.config as config
import server.db.session as db_session
from server.api import brain
from server.db.models import Base
from server.services import brain_usage


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'brain.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    return m


def _leaves(node):
    kids = node.get("children") or []
    if not kids:
        yield node
    for k in kids:
        yield from _leaves(k)


@pytest.mark.asyncio
async def test_brain_tree_lists_materials_and_notes_with_usage(maker):
    now = dt.datetime.utcnow()
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(sa_text("INSERT INTO collections (id, name, created_at) VALUES (1,'c',:ts)"),
                         {"ts": now})
        await db.execute(sa_text(
            "INSERT INTO knowledge_chunks (collection_id, source, chunk_index, text, created_at) "
            "VALUES (1, 'okx.pdf', 0, '正文', :ts)"), {"ts": now})
        await db.execute(sa_text(
            "INSERT INTO notes (title, content, tags, created_at, updated_at) "
            "VALUES ('OKX 模板', '参见材料库', '[]', :ts, :ts)"), {"ts": now})
        await db.commit()
    await brain_usage.record("material", "material:coll:1:okx.pdf", used_ref="conv-x")

    body = await brain.brain_tree()
    assert [b["kind"] for b in body["branches"]] == ["material", "note"]
    for b in body["branches"]:
        for leaf in _leaves(b):
            assert "usage_count" in leaf and "provenance" in leaf

    mat = next(b for b in body["branches"] if b["kind"] == "material")
    assert mat["children"][0]["usage_count"] == 1
    assert mat["children"][0]["value"] == 2  # 1 + usage_count, never 0


@pytest.mark.asyncio
async def test_brain_entry_material_excerpt(maker):
    now = dt.datetime.utcnow()
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(sa_text("INSERT INTO collections (id, name, created_at) VALUES (2,'c2',:ts)"),
                         {"ts": now})
        await db.execute(sa_text(
            "INSERT INTO knowledge_chunks (collection_id, source, chunk_index, text, created_at) "
            "VALUES (2, 'doc.pdf', 0, 'CHUNK ONE', :ts)"), {"ts": now})
        await db.commit()

    entry = await brain.brain_entry("material", "material:coll:2:doc.pdf")
    assert "CHUNK ONE" in entry["excerpt"]
    assert entry["provenance"] == "fed"


@pytest.mark.parametrize(("kind", "ref"), [("profile", "fact:1"), ("learning", "learning:1"), ("note", "note:1"),
                                       ("material", "material:coll:x:doc.pdf"), ("material", "material:other:1:a")])
@pytest.mark.asyncio
async def test_brain_entry_is_for_materials_only(maker, kind, ref):
    """v0.1.66: a memory entry is read through /memory/entries/{id}; a note opens in /brain/notes/{id}.

    A spawn's chunk sits under (spawn 1, "a"): the old handler read any scope that wasn't `coll` as a spawn, so it
    answered `material:other:1:a` with that chunk. Only `coll` and `spawn` are scopes now."""
    from fastapi import HTTPException
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(sa_text(
            "INSERT INTO knowledge_chunks (spawn_id, source, chunk_index, text, created_at) "
            "VALUES (1, 'a', 0, 'SPAWN CHUNK', :ts)"), {"ts": dt.datetime.utcnow()})
        await db.commit()
    with pytest.raises(HTTPException) as refused:
        await brain.brain_entry(kind, ref)
    assert refused.value.status_code == 404


# --- auth gating (brain reads user profile/facts/notes structure) ----------
# require_auth reads config.settings at call time, so swapping the frozen
# Settings for one with a token set (auto-restored by monkeypatch) exercises
# the "token configured" path without importlib.reload contaminating globals.


@pytest.mark.asyncio
async def test_brain_requires_auth_when_token_set(maker, monkeypatch):
    monkeypatch.setattr(config, "settings",
                        dataclasses.replace(config.settings, api_token="secret-tok"))
    from server.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/v1/brain/tree")
    assert r.status_code in (401, 403)


@pytest.mark.asyncio
async def test_brain_open_when_token_unset(maker):
    # Default test env leaves ARSLAN_API_TOKEN unset -> require_auth is a no-op.
    from server.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/v1/brain/tree")
    assert r.status_code == 200
