"""Adding a material and searching for one send nothing out (#1378), whatever provider has a key."""
import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server.db.migrations.versions import _0117_material_words as material_words
import server.db.session as db_session
from server import crypto
from server.db.models import Base, Collection, ProviderConfig, Setting
from server.services import ingest, material_index


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'e.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(material_words.upgrade_sync)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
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


@pytest.mark.parametrize("stored", [None, "1", "99", "local"])
async def test_a_material_and_a_question_stay_on_this_mac(maker, network, stored):
    if stored:                      # the choice of an embeddings provider Settings kept until v0.1.69: ignored
        async with maker() as db:
            db.add(Setting(key="embedding_config_id", value=stored))
            await db.commit()
    assert await ingest.ingest_text(None, "heron.txt", "heron contract, due in May", collection_id=1) == 1
    assert [row[1] for row in await material_index.find("the heron contract", "1=1", {}, limit=5)] == ["heron.txt"]
    assert network == []
