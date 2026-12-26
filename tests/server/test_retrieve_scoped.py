"""retrieve_scoped: the ONLY retrieval gate. Memory v2 scope (the materials the turn's project holds)."""
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server.db.migrations.versions import _0117_material_words as material_words
import server.db.session as db_session
from server.db.models import Base, Collection, KnowledgeChunk
from server.services import personal_context as pc

from .v2_retrieval import context, hold


async def _add_chunk(s, cid, *, spawn_id=None, collection_id=None, source, text):
    row = KnowledgeChunk(id=cid, spawn_id=spawn_id, collection_id=collection_id,
                         source=source, chunk_index=0, text=text)
    s.add(row)
    await s.flush()


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'r.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(material_words.upgrade_sync)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    async with m() as s:
        s.add(Collection(id=10, name="绑定库"))
        s.add(Collection(id=11, name="别人的库"))
        # spawn-1 well / collection-10 / collection-11 / spawn-2 well. The wells are rows an upgraded install
        # still has (spawn_id set, no Spawn model or foreign key since C7c-5b; C7c-5c moves them).
        await _add_chunk(s, 100, spawn_id=1, source="well.txt", text="猫粮 深井资料")
        await _add_chunk(s, 101, collection_id=10, source="shared.pdf", text="猫粮 共享资料")
        await _add_chunk(s, 102, collection_id=11, source="other.pdf", text="猫粮 未绑定资料")
        await _add_chunk(s, 103, spawn_id=2, source="w2.txt", text="猫粮 别的分身深井")
        await hold(s, 10)                             # the turn's project holds collection 10's only
        await s.commit()
    return m


def _texts(chunks):
    return [t for _, t in chunks]


async def _retrieve(query, *, ctx=None, spawn_id=None, k=10):
    from server.services import knowledge
    with pc.bind(ctx or context()):
        return await knowledge.retrieve_scoped(query, spawn_id=spawn_id, k=k)


async def test_a_turn_sees_its_projects_materials_only_never_wells(maker):
    texts = _texts(await _retrieve("猫粮"))
    assert any("共享资料" in t for t in texts)          # collection 10, in the project
    assert not any("未绑定" in t for t in texts)        # collection 11, not in it
    assert not any("深井" in t for t in texts)          # an expert's own well: never


async def test_no_context_no_project_or_another_expert_retrieves_nothing(maker):
    from server.services import knowledge
    assert await knowledge.retrieve_scoped("猫粮", spawn_id=None, k=10) == []          # no context bound
    assert await _retrieve("猫粮", ctx=context(project_id=None)) == []                 # no project
    assert await _retrieve("猫粮", spawn_id=1) == []                                   # not this turn's expert
    assert await _retrieve("猫粮", ctx=context(no_memory=True)) == []


def test_knowledge_block_carries_source():
    from server.services.knowledge import knowledge_block
    block = knowledge_block([("合同.pdf", "第三条:...")])
    assert "[合同.pdf]" in block and "第三条" in block
    assert knowledge_block([]) == ""
