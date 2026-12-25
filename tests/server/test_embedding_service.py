"""Materials are embedded by the local model or not at all (#1378): no provider with a key ever gets their text."""
import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server import crypto
from server.db.models import Base, Collection, ProviderConfig, Setting
from server.services import embedding_service, ingest, local_embedding


class _Local:
    model_id = local_embedding.LOCAL_MODEL_ID

    async def embed(self, texts):
        return [[1.0, float(len(t))] for t in texts]


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'e.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.exec_driver_sql("CREATE VIRTUAL TABLE knowledge_chunks_fts USING fts5(text)")
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    monkeypatch.setattr(local_embedding, "_cache_dir", lambda: tmp_path / "models")
    async with m() as db:
        db.add(Collection(id=1, name="notes"))
        for identity, provider in enumerate(("zhipu", "qwen", "openai"), 1):
            db.add(ProviderConfig(id=identity, label=provider, provider=provider, model="x",
                                  api_key=crypto.encrypt("sk-test-12345678"), is_primary=identity == 1))
        await db.commit()
    yield m
    await engine.dispose()


@pytest.fixture
def network(monkeypatch):
    """Every request that would leave, at httpx's own transport."""
    sent = []

    async def handle(self, request):
        sent.append(str(request.url))
        raise httpx.ConnectError("no network in this test")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return sent


def test_vec_blob_roundtrip():
    vec = [0.1, -2.5, 3.25, 0.0]
    assert embedding_service.blob_to_vec(embedding_service.vec_to_blob(vec)) == pytest.approx(vec)


@pytest.mark.parametrize("stored", [None, "1", "2", "3", "99", "local"])
async def test_adding_a_material_sends_nothing_with_every_key_set_up(maker, network, stored):
    if stored:                      # the choice Settings used to keep: ignored
        async with maker() as db:
            db.add(Setting(key="embedding_config_id", value=stored))
            await db.commit()
    assert await ingest.ingest_text(None, "heron.txt", "heron contract, due in May", collection_id=1) == 1
    assert await embedding_service.embed_missing() == 0
    assert network == []
    async with maker() as db:
        assert (await db.execute(text("SELECT embedding, embedding_model FROM knowledge_chunks"))).all() == [(None, None)]


async def test_an_installed_local_model_is_used_without_a_choice(maker, network, monkeypatch):
    monkeypatch.setattr(local_embedding, "provider_if_ready", _Local)
    await ingest.ingest_text(None, "heron.txt", "heron contract", collection_id=1)
    async with maker() as db:
        assert (await db.execute(text("SELECT embedding_model FROM knowledge_chunks"))).scalars().all() == [_Local.model_id]
    assert network == []
