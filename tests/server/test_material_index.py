"""v0.1.69: a project's materials are found by their words, in Chinese and Japanese too; talk that no material answers brings
none; and the index (migration 0117) fills itself from the stored passages, whatever happened to it."""
import asyncio
import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from arslan.runtime_policy import ProgressPolicy
from evals.material_search import measure
from server.db.companion_models import Project
from server.db.migrations import runner
from server.db.models import Collection
from server.orchestrator.tool_caller import ToolCaller
from server.services import backup, ingest, knowledge, material_index, memory_tools_v2
from server.services import personal_context as pc
from tests.server.v2_retrieval import context

LEASE = "乙方于签约当日支付押金 12,400 元。合同期满、房屋验收无损坏后，甲方应在七个工作日内无息退还。"
BOILER = "热水器应安装在通风良好的厨房。若三次点火失败，机器会锁定并显示 E1，请关闭燃气阀，等待五分钟后重试。"
MINUTES = "阿岚把 API gateway 从 REST 换成了 gRPC，平均延迟从 180 ms 降到 45 ms。"
ORDER = "订单号ＡＢ－２０４７：型号ＫＸ－９００ 激光打印机３台，送货至二号仓库。"
RULES = "燃えるゴミは火曜日と金曜日の朝八時までに出してください。インターネットは無料で使えます。"
HANDBOOK = "Every employee has 27 days of paid holiday. Keep receipts for anything over 15 pounds."
TEXTS = {"lease": LEASE, "boiler": BOILER, "minutes": MINUTES, "order": ORDER, "rules": RULES, "handbook": HANDBOOK}


@pytest.fixture
async def world(execution_db):
    async with execution_db() as db:
        db.add_all([Collection(id=1, name="mine"), Collection(id=2, name="loose"), Project(id="p-test", name="p-test")])
        await db.commit()
    for source, words in TEXTS.items():
        await ingest.ingest_text(None, source, words, collection_id=1, project_id="p-test")
    return execution_db


async def _found(query, **kwargs) -> list[str]:
    with pc.bind(context()):
        return [source for source, _text in await knowledge.retrieve_scoped(query, spawn_id=None, **kwargs)]


async def _recall(query, **ctx) -> dict:
    with pc.bind(context(**ctx)):
        return await memory_tools_v2.recall({"query": query, "kind": "material"}, ToolCaller(actor="host", spawn_id=None, conversation_id="c"))


async def _rows(db, statement) -> list[tuple]:
    async with db() as session:
        return [tuple(row) for row in (await session.execute(text(statement))).all()]


# ── what is found ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("question, source", [
    ("押金什么时候退给我？", "lease"),                         # one word of two characters is all they share
    ("热水器上面写着 E1，怎么办", "boiler"),
    ("gateway 现在的延迟是多少", "minutes"),                   # Chinese with an English word
    ("AB-2047 是什么型号？", "order"),                         # full-width letters and digits in the material
    ("ＧＲＰＣ 是谁换的？", "minutes"),                        # and in the question
    ("ゴミは何曜日に出せばいいですか", "rules"),
    ("インターネットは有料ですか", "rules"),
    ("Is a receipt needed?", "handbook"),                      # receipts
    ("热？", "boiler"),                                         # one character
])
async def test_a_question_in_ordinary_words_finds_its_passage(world, question, source):
    assert (await _found(question))[:1] == [source]


@pytest.mark.parametrize("message", [
    "ok", "continue", "Thanks, that is great!", "can you make it shorter?", "What is the weather in Berlin tomorrow?",
    "好的", "继续", "谢谢，很好", "改短一点", "明天北京天气怎么样？", "ありがとう、とても良いです", "", "？！", "12"])
async def test_talk_brings_nothing(world, message):
    assert await _found(message) == []


async def test_only_what_fits_comes_and_never_more_than_five(world):
    assert await _found("押金什么时候退给我？") == ["lease"]            # not five because there are six
    for at in range(8):
        await ingest.ingest_text(None, f"copy{at}", f"押金的说明 {at}", collection_id=1, project_id="p-test")
    assert len(await _found("押金什么时候退给我？")) == 5


async def test_a_weaker_passage_stays_out_beside_a_much_better_one(world):
    await ingest.ingest_text(None, "other", "打印机在三楼。", collection_id=1, project_id="p-test")
    assert await _found("二号仓库的激光打印机型号") == ["order"]
    assert await _found("二号仓库的激光打印机型号", asked_for=True) == ["order"]


async def test_the_best_comes_first_however_late_it_was_added(world):
    await ingest.ingest_text(None, "late", "车位也有押金，钥匙另算。", collection_id=1, project_id="p-test")
    assert await _found("押金 验收 车位 钥匙", asked_for=True) == ["late", "lease"]


async def test_the_question_in_a_long_message_still_finds_its_passage(world):
    message = ("我正在整理下个月的开支，想做一张表把固定要付的钱都列出来，排好先后，再画一张图给家里人看。"
               "顺便帮我看一下：押金在房屋验收以后，要过几个工作日才会退还？")
    assert await _found(message) == ["lease"]


async def test_a_text_pasted_whole_is_looked_up_by_its_two_ends(world, monkeypatch):
    long = "押金 " + " ".join(f"zq{n}" for n in range(5000)) + " gRPC"
    words = list(material_index.asked_words(long))
    assert len(words) == 2 * material_index.ASKED and words[0] == "押金" and words[-1] == "grpc"
    assert set(await _found(long, asked_for=True)) == {"lease", "minutes"}


async def test_another_collection_is_never_searched(world):
    await ingest.ingest_text(None, "loose", LEASE, collection_id=2)
    assert await _found("押金什么时候退给我？") == ["lease"]


async def test_the_labelled_set_is_found_as_well_as_when_the_rules_were_made(monkeypatch):
    """The numbers of the change (evals/material_search), a little room below each: before it, 6 of 28 Chinese questions
    found their passage, and 26 of 28 English everyday and unrelated messages brought some."""
    from server.db import session as db_session
    monkeypatch.setattr(db_session, "AsyncSessionLocal", None)                # the measurement opens its own store
    result = await measure.measure()
    found = {key: cell["found"] / cell["n"] for key, cell in result.items() if key != "stored"}
    assert min(found["words", lang] for lang in ("zh", "en", "ja")) >= 0.9 and found["long", "zh"] == found["long", "en"] == 1
    talk = [cell for key, cell in result.items() if key != "stored" and key[0] in measure.NO_ANSWER]
    assert sum(cell["some"] for cell in talk) <= 12 and sum(cell["n"] for cell in talk) == 128
    worded = [cell for key, cell in result.items() if key != "stored" and key[0] in ("reworded", "other-language")]
    assert sum(cell["again"][1] for cell in worded) >= 32 and sum(cell["n"] for cell in worded) == 36


async def test_a_persons_own_search_takes_every_word_and_leaves_nothing_out(world, monkeypatch):
    from server.api import brain
    async def refs(q):
        return [row["title"] for row in (await brain.brain_search(q=q, limit=20))["results"]]
    assert await refs("押金") == ["lease"]
    assert await refs("every") == ["handbook"]                 # an everyday word, when it is all that was typed
    assert set(await refs("二号仓库的激光打印机 押金")) == {"order", "lease"}


# ── the model asks again ───────────────────────────────────────────────────────────────────────────────────────────

async def test_recall_takes_any_word_and_says_when_nothing_holds_them(world):
    assert [hit["source"] for hit in (await _recall("支付方式 现金 信用卡 银行转账 发票抬头 押金"))["hits"]] == ["lease"]
    assert await _found("支付方式 现金 信用卡 银行转账 发票抬头 押金") == []       # as a message it shares too little
    missed = await _recall("房东 保证金")
    assert missed["hits"] == [] and "other words" in missed["note"]
    assert "note" not in await _recall("押金")
    async with world() as db:                                   # nothing to look in: nothing to try again
        await db.execute(text("DELETE FROM project_materials"))
        await db.commit()
    assert "note" not in await _recall("房东 保证金")
    assert "note" not in await _recall("房东 保证金", project_id=None)


async def test_a_turn_that_goes_on_missing_is_ended_by_the_rule_for_repeats(world):
    """The line holds nothing of the query, so each miss is the same result again."""
    policy = ProgressPolicy()
    for at, words in enumerate(("房东", "保证金", "退钱", "多久", "何时")):
        assert not policy.stopped, at
        policy.observe("recall", {"query": words}, await _recall(words))
    assert policy.stopped_by == "no_progress_reads"


# ── the index ──────────────────────────────────────────────────────────────────────────────────────────────────────

INDEXED = "SELECT rowid, words FROM knowledge_words ORDER BY rowid"
KEPT = ("SELECT id, collection_id, spawn_id, material_id, source, chunk_index, text, origin_label, created_at FROM knowledge_chunks ORDER BY id",
        "SELECT * FROM collections ORDER BY id", "SELECT * FROM projects ORDER BY id",
        "SELECT * FROM materials ORDER BY id", "SELECT * FROM project_materials ORDER BY material_id")


def _sql(path, *statements) -> list:
    with closing(sqlite3.connect(path)) as db:
        out = [db.execute(statement).fetchall() for statement in statements]
        db.commit()
        return out


def _age(path):
    """The store as v0.1.68 left it: the old index with every passage in it, a vector for each, 0117 not run."""
    _sql(path, "DROP TRIGGER knowledge_words_deleted", "DROP TRIGGER knowledge_words_changed", "DROP TABLE knowledge_words",
         "CREATE VIRTUAL TABLE knowledge_chunks_fts USING fts5(text)",
         "INSERT INTO knowledge_chunks_fts (rowid, text) SELECT id, text FROM knowledge_chunks",
         "ALTER TABLE knowledge_chunks ADD COLUMN embedding BLOB", "ALTER TABLE knowledge_chunks ADD COLUMN embedding_model VARCHAR(80)",
         "UPDATE knowledge_chunks SET embedding = X'0000803F', embedding_model = 'm'",
         "DELETE FROM schema_version WHERE version = '0117'")


def _open(path):
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            runner.prepare_upgrade_backup(connection)
            Project.metadata.create_all(connection)
            return runner.apply_pending(connection)
    finally:
        engine.dispose()


async def test_the_update_touches_no_passage_and_a_search_before_the_fill_is_done_finds_everything(world, tmp_path):
    path = tmp_path / "execution.db"
    index = await _rows(world, INDEXED)
    _age(path)
    before = _sql(path, *KEPT)
    assert _open(path) == ["0117"]
    assert _sql(path, *KEPT) == before and before[0]
    assert not _sql(path, "SELECT name FROM sqlite_master WHERE name LIKE 'knowledge_chunks_fts%'")[0]
    assert not {"embedding", "embedding_model"} & {row[1] for row in _sql(path, "PRAGMA table_info(knowledge_chunks)")[0]}
    assert _sql(path, INDEXED) == [[]]                                      # the start waits for nothing
    assert await _found("押金什么时候退给我？") == ["lease"]                 # the search does
    assert await _rows(world, INDEXED) == index
    assert await material_index.complete() == 0
    assert _sql(path, "PRAGMA integrity_check") == [[("ok",)]]


async def test_a_fill_that_was_cut_off_goes_on_without_double_rows(world, tmp_path, monkeypatch):
    monkeypatch.setattr(material_index, "BATCH", 2)
    index = await _rows(world, INDEXED)
    _age(tmp_path / "execution.db")
    _open(tmp_path / "execution.db")
    real, seen = material_index.index_words, []

    def dies(passage):                                                      # in the middle of the second batch
        seen.append(passage)
        if len(seen) == 4:
            raise RuntimeError("quit")
        return real(passage)
    monkeypatch.setattr(material_index, "index_words", dies)
    with pytest.raises(RuntimeError):
        await material_index.complete()
    assert await _rows(world, INDEXED) == index[:2]
    monkeypatch.setattr(material_index, "index_words", real)
    assert await material_index.complete() == len(index) - 2
    assert await _rows(world, INDEXED) == index


async def test_two_fills_at_once_and_a_deletion_between_leave_what_is_stored(world, tmp_path, monkeypatch):
    monkeypatch.setattr(material_index, "BATCH", 1)
    _age(tmp_path / "execution.db")
    _open(tmp_path / "execution.db")

    async def deletes():
        async with world() as db:
            await db.execute(text("DELETE FROM knowledge_chunks WHERE source IN ('lease', 'rules')"))
            await db.commit()
    await asyncio.gather(material_index.complete(), material_index.complete(), deletes(), ingest.ingest_text(
        None, "late", "押金 later", collection_id=1, project_id="p-test"))
    stored = await _rows(world, "SELECT id FROM knowledge_chunks ORDER BY id")
    assert [(row[0],) for row in await _rows(world, INDEXED)] == stored
    assert len(stored) == len(TEXTS) - 2 + 1


async def test_a_passage_that_goes_or_changes_takes_its_words_along(world):
    async with world() as db:
        await db.execute(text("UPDATE knowledge_chunks SET text = '车位在地下一层' WHERE source = 'lease'"))
        await db.commit()
    assert await _found("押金什么时候退给我？") == []
    assert await _found("车位在哪里？") == ["lease"]
    async with world() as db:
        await db.execute(text("DELETE FROM collections WHERE id = 1"))      # and the passages with it (the foreign key)
        await db.commit()
    assert await _rows(world, "SELECT id FROM knowledge_chunks") == await _rows(world, INDEXED) == []


async def test_a_search_that_cannot_fill_the_index_says_so_and_never_that_there_is_nothing(world, tmp_path, monkeypatch):
    _age(tmp_path / "execution.db")
    _open(tmp_path / "execution.db")

    def broken(_passage):
        raise OperationalError("insert", {}, Exception("database is locked"))
    monkeypatch.setattr(material_index, "index_words", broken)
    with pytest.raises(OperationalError):
        await _recall("押金")


async def test_the_start_waits_for_nothing_and_a_stop_leaves_the_rest_for_the_next(world, tmp_path, monkeypatch):
    index = await _rows(world, INDEXED)
    _age(tmp_path / "execution.db")
    _open(tmp_path / "execution.db")
    monkeypatch.setattr(material_index, "BATCH", 1)
    material_index.start()
    while not (some := await _rows(world, INDEXED)):
        await asyncio.sleep(0.01)
    await material_index.stop()
    assert material_index._filling is None
    assert some and len(await _rows(world, INDEXED)) < len(index)
    monkeypatch.setattr(material_index, "BATCH", 200)
    material_index.start()
    await material_index._filling
    assert await _rows(world, INDEXED) == index


async def test_an_older_archive_restores_with_a_full_index(world, tmp_path):
    index = await _rows(world, INDEXED)
    old, archive = tmp_path / "old.db", tmp_path / "old.zip"
    with closing(sqlite3.connect(tmp_path / "execution.db")) as db, closing(sqlite3.connect(old)) as copy:
        db.backup(copy)
    _age(old)
    backup.create(tmp_path, archive, db_path=old)
    backup.restore(archive, tmp_path / "restored")
    restored = tmp_path / "restored" / "arslan.db"
    assert _open(restored) == ["0117"]
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from server.db import session as db_session
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{restored}")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db_session, "AsyncSessionLocal", async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))
        assert await material_index.complete() == len(index)
    await engine.dispose()
    assert _sql(restored, INDEXED) == [index]


def test_the_number_between_may_come_before_or_after(tmp_path, monkeypatch):
    """0116 is another lane's: this one runs without it, and it runs when it comes later, on a store that has 0117."""
    ran = []
    without = [entry for entry in runner.MIGRATIONS if entry[0] != "0116"]
    at = [version for version, _ in without].index("0117")
    both = [*without[:at], ("0116", lambda connection: ran.append("0116")), *without[at:]]
    for name, first, then in (("later", without, ["0116"]), ("together", both, [])):
        ran.clear()
        monkeypatch.setattr(runner, "MIGRATIONS", first)
        assert "0117" in _open(tmp_path / f"{name}.db")
        monkeypatch.setattr(runner, "MIGRATIONS", both)
        assert _open(tmp_path / f"{name}.db") == then
        assert ran == ["0116"]
        assert _open(tmp_path / f"{name}.db") == []


async def test_nothing_else_writes_the_index():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    names = {str(path.relative_to(root)) for path in (root / "server").rglob("*.py") if "knowledge_words" in path.read_text(encoding="utf-8")}
    assert names == {"server/services/material_index.py", "server/db/migrations/versions/_0117_material_words.py"}
