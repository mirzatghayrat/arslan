import json
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.db.session as db_session
from server.db.models import Base
from server.services import note_service


@pytest_asyncio.fixture
async def maker(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'n.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
        await c.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text)")

    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    return m


@pytest.mark.asyncio
async def test_crud_and_fts(maker):
    n = await note_service.create("OKX 模板", "参见 [[材料库]] 的 OKX", ["deck"])
    assert n.id and n.title == "OKX 模板"
    got = await note_service.get(n.id)
    assert got["title"] == "OKX 模板"
    # fts row exists → searchable via raw MATCH
    async with db_session.AsyncSessionLocal() as db:
        hit = (await db.execute(sa_text(
            "SELECT rowid FROM notes_fts WHERE text MATCH 'OKX'"))).first()
    assert hit is not None and hit[0] == n.id
    await note_service.update(n.id, title="OKX 模板 v2")
    assert (await note_service.get(n.id))["title"] == "OKX 模板 v2"
    await note_service.delete(n.id)
    assert await note_service.get(n.id) is None


def test_parse_links_and_backlinks():
    assert note_service.parse_links("看 [[A]] 和 [[B 笔记]] 还有 [[A]]") == ["A", "B 笔记"]
    assert note_service.parse_links("无链接") == []


@pytest.mark.asyncio
async def test_backlinks(maker):
    await note_service.create("目标", "", [])
    b = await note_service.create("来源", "引用 [[目标]]", [])
    bl = await note_service.backlinks("目标")
    assert any(x["id"] == b.id for x in bl)


class _FakeAdapter:
    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        class R:
            content = '{"suggestions":[{"target":"材料库","kind":"material","reason":"同讲 OKX"}],"tags":["okx","deck"]}'
        return R()


@pytest.mark.asyncio
async def test_suggest_links(maker, monkeypatch):
    monkeypatch.setattr(note_service, "_get_adapter", lambda: _FakeAdapter())
    n = await note_service.create("OKX 笔记", "关于 OKX 永续合约", [])
    out = await note_service.suggest_links(n["id"] if isinstance(n, dict) else n.id,
                                           candidate_labels=["材料库", "别的"])
    assert out["suggestions"][0]["target"] == "材料库"
    assert "okx" in out["tags"]


@pytest.mark.asyncio
async def test_suggest_fail_open(maker, monkeypatch):
    class _Boom:
        async def chat(self, *a, **k): raise RuntimeError("llm down")
    monkeypatch.setattr(note_service, "_get_adapter", lambda: _Boom())
    n = await note_service.create("x", "y", [])
    out = await note_service.suggest_links(n.id, candidate_labels=["a"])
    assert out == {"suggestions": [], "tags": []}


class _GenAdapter:
    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        class R:
            content = '{"notes":[{"title":"量子入门","content":"见 [[量子门]]","tags":["quantum"]},{"title":"量子门","content":"见 [[量子入门]]","tags":["quantum"]}]}'
        return R()


@pytest.mark.asyncio
async def test_generate_notes(maker, monkeypatch):
    monkeypatch.setattr(note_service, "_get_adapter", lambda: _GenAdapter())
    made = await note_service.generate_notes("量子计算", n=2)
    assert len(made) == 2 and made[0]["title"] == "量子入门"
    assert len(await note_service.list_notes()) == 2


@pytest.mark.asyncio
async def test_generate_fail_open(maker, monkeypatch):
    class _Boom:
        async def chat(self, *a, **k): raise RuntimeError("down")
    monkeypatch.setattr(note_service, "_get_adapter", lambda: _Boom())
    assert await note_service.generate_notes("x") == []


@pytest.mark.asyncio
async def test_link_suggestions_are_among_notes_and_no_material_or_memory_is_sent(client, monkeypatch):
    """v0.1.66 (memory merge, one API): POST /brain/notes/{id}/suggest handed every fact's text from the v1 views,
    sensitive ones included, to the model that suggests links. v0.1.69: nor does a material's name leave by that button."""
    from sqlalchemy import text as sa_text

    from server.db import session as db_session
    from server.db.models import Collection, KnowledgeChunk, Material, Note
    monkeypatch.setattr(db_session, "AsyncSessionLocal", client.db_maker)
    async with client.db_maker() as db:
        db.add_all([Note(id=1, title="Release checklist", content=""), Note(id=2, title="Press list", content="")])
        db.add(Collection(id=3, name="Docs"))
        await db.flush()
        db.add(Material(id=5, collection_id=3, name="handbook.md"))
        await db.flush()
        db.add(KnowledgeChunk(collection_id=3, material_id=5, source="handbook.md", chunk_index=0, text="x"))
        await db.commit()
    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.services.memory_repository import repository
    async with repository() as repo:
        await repo.create(MemoryWrite(content="Takes blood pressure pills", scope=MemoryScope(kind="global"),
                                      sensitivity="sensitive", sensitive_acknowledged=True), MemoryActor(origin="user"))
    async with client.db_maker() as db:                  # memory holds the text (the v1 views the old suggestions
        assert "Takes blood pressure pills" in str((await db.execute(sa_text(   # read went with 0104)
            "SELECT r.content FROM memory_entries e JOIN memory_revisions r ON r.id = e.current_revision_id"))).all())
    sent = []

    class _Model:
        async def chat(self, system, user):
            sent.append(system + user)
            return SimpleNamespace(content=json.dumps({"tags": [], "suggestions": [
                {"target": name, "kind": "note", "reason": "r"} for name in ("Press list", "handbook.md")]}))
    monkeypatch.setattr(note_service, "_get_adapter", _Model)
    answer = (await client.post("/api/v1/brain/notes/1/suggest")).json()
    assert "Press list" in sent[0] and "handbook" not in sent[0] and "blood pressure" not in sent[0]
    assert [row["target"] for row in answer["suggestions"]] == ["Press list"]    # a name it makes up is no link

    # A link to a material is his to write: it is kept as he wrote it.
    await client.patch("/api/v1/brain/notes/1", json={"content": "See [[handbook.md]]"})
    note = (await client.get("/api/v1/brain/notes/1")).json()
    assert note["content"] == "See [[handbook.md]]" and note_service.parse_links(note["content"]) == ["handbook.md"]
