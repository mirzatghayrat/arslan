"""Ingest: where a material goes."""
import pytest
import pytest_asyncio
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server.db.migrations.versions import _0117_material_words as material_words
import server.db.session as db_session
from server.db.models import Base, Collection


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'i.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(material_words.upgrade_sync)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    async with m() as s:
        s.add(Collection(id=9, name="资料库"))
        await s.commit()
    return m


async def test_ingest_into_collection(maker):
    from server.services import ingest
    n = await ingest.ingest_text(None, "a.txt", "共享资料内容", collection_id=9)
    assert n == 1
    async with maker() as s:
        result = (await s.execute(sa_text(
            "SELECT spawn_id, collection_id FROM knowledge_chunks"))).one()
    assert result == (None, 9)


async def test_ingest_requires_exactly_one_target(maker):
    from server.services import ingest
    with pytest.raises(ValueError):
        await ingest.ingest_text(1, "a", "x", collection_id=9)
    with pytest.raises(ValueError):
        await ingest.ingest_text(None, "a", "x")
