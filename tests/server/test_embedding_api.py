"""Embedding ops endpoints: status, reindex trigger, local model download."""
from __future__ import annotations

import importlib

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.migrations.versions._0009_knowledge import upgrade_sync
from server.db.models import Base


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    """Async HTTP client backed by an in-memory SQLite DB with FTS5 set up."""
    monkeypatch.setenv("ARSLAN_API_TOKEN", "")
    monkeypatch.setenv("ARSLAN_DB_PATH", str(tmp_path / "kb.db"))
    monkeypatch.setenv("ARSLAN_SPAWNS_DIR", str(tmp_path / "spawns"))

    import server.config as config

    importlib.reload(config)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(upgrade_sync)

    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", maker)

    from server.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        c.db_maker = maker  # type: ignore[attr-defined]
        yield c
    await engine.dispose()


async def test_status_shape(client):
    r = await client.get("/api/v1/embedding/status")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"model", "embedded", "pending", "total", "reindex", "local_model"}
    assert body["model"] is None
    assert body["local_model"]["status"] in ("unavailable", "absent", "ready", "downloading", "error")


async def test_reindex_returns_accepted(client):
    r = await client.post("/api/v1/embedding/reindex")
    assert r.status_code == 200
    assert r.json()["started"] in (True, False)  # no provider → False, never crashes


async def test_what_waits_is_what_the_local_model_would_still_index(client, monkeypatch):
    """A vector an API made before #1378 can't be searched with, so it waits too. With no local model nothing waits:
    the words of every material are searched, and the Memory page says the index is up to date."""
    from sqlalchemy import text as sa_text

    from server.services import local_embedding

    async with client.db_maker() as s:
        await s.execute(sa_text("INSERT INTO collections (id, name) VALUES (1, 'notes')"))
        # Two rows already embedded under the OLD model, one never embedded.
        await s.execute(sa_text(
            "INSERT INTO knowledge_chunks (collection_id, source, chunk_index, text, embedding, embedding_model) "
            "VALUES (1,'a',0,'x',:b,'old-model'), (1,'a',1,'y',:b,'old-model'), (1,'a',2,'z',NULL,NULL)"),
            {"b": b"\x00\x00\x80?"})
        await s.commit()

    monkeypatch.setattr(local_embedding, "provider_if_ready", lambda: None)
    body = (await client.get("/api/v1/embedding/status")).json()
    assert (body["model"], body["embedded"], body["pending"], body["total"]) == (None, 0, 0, 3)

    monkeypatch.setattr(local_embedding, "provider_if_ready", local_embedding.LocalEmbeddingProvider)
    body = (await client.get("/api/v1/embedding/status")).json()
    assert body["model"] == local_embedding.LOCAL_MODEL_ID
    assert (body["embedded"], body["pending"], body["total"]) == (0, 3, 3)


async def test_installing_the_local_model_indexes_the_materials_already_there(client, monkeypatch):
    import asyncio

    from sqlalchemy import text as sa_text

    from server.api import embedding
    from server.services import local_embedding
    async with client.db_maker() as s:
        await s.execute(sa_text("INSERT INTO collections (id, name) VALUES (1, 'notes')"))
        await s.execute(sa_text("INSERT INTO knowledge_chunks (collection_id, source, chunk_index, text) "
                                "VALUES (1,'a',0,'x')"))
        await s.commit()
    installed = []

    class Local:
        model_id = local_embedding.LOCAL_MODEL_ID

        async def embed(self, texts):
            return [[1.0] for _ in texts]

    async def download():
        installed.append(True)
    monkeypatch.setattr(local_embedding, "download_local_model", download)
    monkeypatch.setattr(local_embedding, "provider_if_ready", lambda: Local() if installed else None)
    assert (await client.post("/api/v1/embedding/download-model")).json()["started"] is True
    await asyncio.gather(*list(embedding._bg_tasks))
    async with client.db_maker() as s:
        assert (await s.execute(sa_text("SELECT embedding_model FROM knowledge_chunks"))).scalars().all() == [Local.model_id]


async def test_download_model_kicks_state(client, monkeypatch):
    from server.services import local_embedding as le
    # Isolate the module-level state dict to this test so the fake download's
    # mutation doesn't leak into other test files sharing this process.
    monkeypatch.setattr(le, "_state", dict(le._state), raising=False)
    async def fake_dl():
        le._state.update(status="downloading", error=None)
    monkeypatch.setattr(le, "download_local_model", fake_dl)
    r = await client.post("/api/v1/embedding/download-model")
    assert r.status_code == 200
    body = r.json()
    assert body["started"] is True
    # Prove the response carries the download-status contract (a synchronous
    # read): {status: {status: <enum>, error: ...}}.
    assert body["status"]["status"] in ("unavailable", "absent", "downloading", "ready", "error")
    assert "error" in body["status"]
