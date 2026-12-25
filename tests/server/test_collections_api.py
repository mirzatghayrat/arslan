"""Collections CRUD + ingest + spawn binding endpoints."""
from __future__ import annotations

import importlib

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.migrations.versions._0117_material_words import upgrade_sync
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


async def test_collection_crud_and_ingest(client):
    r = await client.post("/api/v1/collections", json={"name": "保险资料", "description": "合同们"})
    assert r.status_code == 200
    cid = r.json()["id"]

    r = await client.post(f"/api/v1/collections/{cid}/ingest",
                          json={"source": "条款.txt", "text": "第三条:报销上限五百元"})
    assert r.status_code == 200 and r.json()["chunks_added"] >= 1

    r = await client.get("/api/v1/collections")
    body = r.json()
    assert body[0]["name"] == "保险资料" and body[0]["chunks"] >= 1

    r = await client.get(f"/api/v1/collections/{cid}/knowledge")
    assert r.json()[0]["source"] == "条款.txt"

    r = await client.patch(f"/api/v1/collections/{cid}", json={"name": "保险库"})
    assert r.status_code == 200 and r.json()["name"] == "保险库"

    async with client.db_maker() as s:
        assert (await s.execute(sa_text(
            "SELECT COUNT(*) FROM knowledge_words WHERE knowledge_words MATCH '五百'"))).scalar_one() == 1
    r = await client.delete(f"/api/v1/collections/{cid}/knowledge", params={"source": "条款.txt"})
    assert r.json()["deleted"] >= 1
    async with client.db_maker() as s:
        n = (await s.execute(sa_text(
            "SELECT COUNT(*) FROM knowledge_words"))).scalar_one()
        assert n == 0


async def test_delete_collection_cascades(client):
    cid = (await client.post("/api/v1/collections", json={"name": "临时"})).json()["id"]
    await client.post(f"/api/v1/collections/{cid}/ingest", json={"source": "x", "text": "独特词汇烎"})
    r = await client.delete(f"/api/v1/collections/{cid}")
    assert r.status_code == 200 and r.json()["chunks_removed"] == 1
    async with client.db_maker() as s:
        n = (await s.execute(sa_text("SELECT COUNT(*) FROM knowledge_chunks"))).scalar_one()
        assert n == 0
        n = (await s.execute(sa_text(
            "SELECT COUNT(*) FROM knowledge_words"))).scalar_one()
        assert n == 0


# Moved from test_knowledge_api.py when the per-spawn knowledge route went (C7c,
# v0.1.64): the same ingest paths, driven through the collections route that stays.
async def _collection(client) -> int:
    return (await client.post("/api/v1/collections", json={"name": "ingest"})).json()["id"]


async def test_ingest_file_upload(client):
    cid = await _collection(client)
    files = {"file": ("notes.txt", b"hello knowledge", "text/plain")}
    r = await client.post(f"/api/v1/collections/{cid}/ingest", files=files)
    assert r.status_code == 200 and r.json()["chunks_added"] == 1


async def test_ingest_unsupported_file_400(client):
    cid = await _collection(client)
    files = {"file": ("archive.zip", b"PK\x03\x04", "application/zip")}
    r = await client.post(f"/api/v1/collections/{cid}/ingest", files=files)
    assert r.status_code == 400


async def test_ingest_url_private_rejected_400(client):
    """The body is asserted too: the private-address check refused it, not a failed lookup."""
    cid = await _collection(client)
    r = await client.post(
        f"/api/v1/collections/{cid}/ingest",
        json={"url": "http://169.254.169.254/latest/meta-data/"},
    )
    assert r.status_code == 400
    assert r.json() == {"detail": "url refused: blocked address (local network)"}
