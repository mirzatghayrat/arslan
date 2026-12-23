"""0113: whose words a note holds (`memory_revisions.origin`), from every way a note is written, and what the upgrade
can tell of the notes a real v0.1.67 stored. "owner" only when the user typed the words or they were noticed in what
the user typed; Arslan's words stay Arslan's when the user says yes to them; what isn't known is NULL."""
import dataclasses
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
import sqlalchemy as sa

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db import session as db_session
from server.db.migrations import runner
from server.db.migrations.versions._0113_note_origin_and_reads import upgrade_sync
from server.db.models import MemoryEntry, MemoryRevision
from server.orchestrator import memory
from server.services import backup, storage_boot
from server.services.memory_repository import repository
from server.services.task_context import explicit_save_digest

ARCHIVE = Path(__file__).parent / "fixtures" / "store_v0_1_67.zip"
USER = MemoryActor(origin="user")
NOTICED = MemoryActor(origin="extractor", auto_activate_noticed=True)
HOST = MemoryActor(origin="host", user_present=True, conversation_clean=True)
AWAY = MemoryActor(origin="host")                            # a preference of its own waits
TEXT = "Prefers oat milk"


def _write(text=TEXT, **more):
    return MemoryWrite(content=text, scope=MemoryScope(kind="global"), **more)


async def _create(actor, text=TEXT, **more):
    async with repository() as repo:
        return await repo.create(_write(text, **more), actor)


async def _revise(entry, text, actor=USER, **more):
    async with repository() as repo:
        return await repo.revise(entry["id"], entry["version"], _write(text, **more), actor)


async def _accept(made):
    async with repository() as repo:
        return await repo.resolve_proposal(made["proposal_id"], accept=True, actor=USER, sensitive_acknowledged=True)


async def _origin(entry) -> str | None:
    async with repository() as repo:
        row = await repo.db.get(MemoryEntry, entry["id"])
        return (await repo.db.get(MemoryRevision, row.current_revision_id)).origin


async def _asked(text) -> MemoryActor:
    """The user asks for these very words in a message, as `remember` gets it."""
    said = f"Remember that {text}"
    message = await memory.add_message("c-1", "user", said)
    return MemoryActor(origin="host", conversation_id="c-1", source_message_id=message, asked_message_id=message,
                       explicit_save_ref=f"message:{message}", explicit_save_digest=explicit_save_digest(said),
                       allow_global_save=True)


@pytest.mark.parametrize("actor, origin", [
    (USER, "owner"), (NOTICED, "owner"), (dataclasses.replace(NOTICED, auto_activate_noticed=False), "owner"),
    (HOST, "arslan"), (AWAY, "arslan"), (MemoryActor(origin="worker"), "arslan"),
], ids=["form", "noticed", "noticed-waiting", "about-you", "proposed", "worker"])
async def test_a_new_note_is_its_writers(execution_db, actor, origin):
    assert await _origin(await _create(actor)) == origin


async def test_words_the_user_asked_to_keep_are_theirs_and_arslans_wording_of_them_is_not(execution_db):
    asked = await _asked(TEXT)
    assert await _origin(await _create(asked)) == "owner"
    assert await _origin(await _create(asked, "The user likes oat milk best")) == "arslan"
    written = await _create(HOST, "Drinks coffee")
    assert await _origin(await _revise(written, TEXT + " in it", await _asked(TEXT + " in it"))) == "owner"


async def test_a_yes_to_other_punctuation_keeps_whose_the_words_are(execution_db):
    typed = await _create(USER)
    proposed = await _revise(typed, "prefers  oat milk.", HOST)
    assert proposed["proposal_id"] and await _origin(await _accept(proposed)) == "owner"
    written = await _create(HOST, "Drinks coffee")
    proposed = await _revise(written, "Drinks coffee!", dataclasses.replace(NOTICED, auto_activate_noticed=False))
    assert proposed["proposal_id"] and await _origin(await _accept(proposed)) == "arslan"


async def test_a_note_brought_back_by_the_users_own_entry_is_theirs(execution_db):
    made = await _create(HOST)
    async with repository() as repo:
        await repo.set_status(made["id"], 1, "paused", USER)
    again = await _create(USER)
    assert (again["id"], again["status"]) == (made["id"], "active") and await _origin(again) == "owner"


async def test_a_yes_makes_nobodys_words_the_users(execution_db):
    assert await _origin(await _accept(await _create(AWAY))) == "arslan"
    typed = await _create(USER, "Drinks coffee")
    proposed = await _revise(typed, "Drinks coffee, says a page", HOST)
    assert await _origin(await _accept(proposed)) == "arslan"
    june = "The salary is due in June"
    proposed = await _revise(await _create(HOST, "Drinks tea"), june, await _asked(june))
    assert proposed["proposal_id"] and await _origin(await _accept(proposed)) == "owner"
    noticed = await _create(NOTICED, "The salary is due in May")
    assert noticed["status"] == "proposed" and await _origin(await _accept(noticed)) == "owner"


@pytest.mark.parametrize("text, kept", [(TEXT, True), ("prefers  oat milk.", True), ("Prefers soy milk", False)],
                         ids=["a setting", "punctuation", "other words"])
@pytest.mark.parametrize("actor, origin", [(HOST, "arslan"), (USER, "owner")], ids=["arslans", "theirs"])
async def test_an_edit_on_the_memory_page(execution_db, actor, origin, text, kept):
    made = await _create(actor)
    edited = await _revise(made, text, use_policy="cloud_allowed")
    assert edited["version"] == 2 and await _origin(edited) == (origin if kept else "owner")


async def test_turning_a_note_off_and_on_keeps_whose_it_is(execution_db):
    for text, actor, origin in ((TEXT, HOST, "arslan"), ("Drinks coffee", USER, "owner")):
        made = await _create(actor, text)
        for status in ("paused", "active"):
            async with repository() as repo:
                made = await repo.set_status(made["id"], made["version"], status, USER)
            assert await _origin(made) == origin


@pytest.mark.parametrize("shows", [None, True, False], ids=["plain", "in view", "hidden"])
async def test_the_very_words_of_arslans_note_asked_for_by_the_user_become_theirs(execution_db, shows):
    made = await _create(HOST)
    actor = await _asked(TEXT)

    async def answer(_entry_id):
        return shows

    async def known(_entry_id):
        return True
    async with repository() as repo:
        again = await repo.create(_write(), actor, **({} if shows is None else {"shows": answer, "known": known}))
    assert again["id"] == made["id"] and again["version"] == 1 and await _origin(made) == "owner"


async def test_the_same_words_again_by_arslan_change_nothing(execution_db):
    made = await _create(HOST)
    assert (await _create(HOST))["id"] == made["id"] and await _origin(made) == "arslan"
    typed = await _create(USER, "Drinks coffee")
    assert (await _create(HOST, "Drinks coffee"))["id"] == typed["id"] and await _origin(typed) == "owner"


async def test_a_note_said_again_in_other_words_keeps_its_own_origin(execution_db):
    """`merge_into`: the entry's words stay, so they stay whose they were."""
    made = await _create(HOST)
    async with repository() as repo:
        merged = await repo.merge_into(made["id"], 1, _write("Oat milk is preferred"), NOTICED)
    assert merged["merged"] and await _origin(made) == "arslan"


async def test_a_noticed_waiting_note_from_before_the_column_is_theirs_at_the_yes(execution_db):
    made = {who: await _create(actor, text) for who, actor, text in (
        ("owner", NOTICED, "The salary is due in May"), ("arslan", AWAY, TEXT))}
    async with repository() as repo:
        await repo.db.execute(sa.update(MemoryRevision).values(origin=None))
    for who, entry in made.items():
        assert await _origin(await _accept(entry)) == who


async def test_a_deleted_note_keeps_no_origin(execution_db):
    made = await _create(USER)
    async with repository() as repo:
        await repo.delete_entry(made["id"], 1, USER)
    assert await _origin(made) is None


# -- a store and an archive that v0.1.67 itself wrote (fixtures/make_store_v0_1_67.py) ------------------------------

#: What 0113 can tell of its notes. Each confirmed "user_form" but the second, third and fourth.
OF_V67 = {
    "Typed in the form": "owner", "Noticed in a message": "owner", "Asked for word for word": "owner",
    "Written by Arslan": None, "Proposed by Arslan, accepted": None, "Proposed by Arslan, waiting": None,
    "Noticed, waiting: the salary": None, "Noticed, accepted: the salary": "owner",
    "The owner wrote other words over it": "owner", "Written by Arslan, saved unchanged": None,
    "Arslan's words over a typed note, accepted": None, "Typed, then turned off": "owner", None: None,
}


async def _boot(path: Path) -> None:
    engine = db_session.build_engine(f"sqlite+aiosqlite:///{path}")
    try:
        await storage_boot.initialize(engine)
    finally:
        await engine.dispose()


def _origins(path: Path) -> dict:
    with closing(sqlite3.connect(path)) as db:
        return dict(db.execute("SELECT r.content, r.origin FROM memory_entries e JOIN memory_revisions r "
                               "ON r.id = e.current_revision_id"))


def _reads(path: Path) -> tuple[list, list]:
    with closing(sqlite3.connect(path)) as db:
        return (db.execute("SELECT conversation_id, read_to FROM memory_reads ORDER BY read_to").fetchall(),
                db.execute("SELECT conversation_id, id FROM arslan_messages WHERE role = 'user' "
                           "ORDER BY id").fetchall())


def _unpack(folder: Path) -> Path:
    folder.mkdir()
    with zipfile.ZipFile(ARCHIVE) as archive:
        archive.extract("arslan.db", folder)
    with closing(sqlite3.connect(folder / "arslan.db")) as db:
        assert db.execute("SELECT max(version) FROM schema_version").fetchone() == ("0110",)
        assert "origin" not in [row[1] for row in db.execute("PRAGMA table_info(memory_revisions)")]
    return folder / "arslan.db"


async def test_the_upgrade_of_a_v0167_store_tells_the_users_words_from_accepted_ones(tmp_path):
    path = _unpack(tmp_path / "profile")
    await _boot(path)
    assert _origins(path) == OF_V67
    marks, said = _reads(path)
    assert marks == said and len(said) == 12                  # everything said before the upgrade counts as read
    with closing(sqlite3.connect(path)) as db:                # an older version of a note stays unknown
        assert db.execute("SELECT count(*) FROM memory_revisions r JOIN memory_entries e ON e.id = r.entry_id "
                          "WHERE r.id != e.current_revision_id AND r.origin IS NOT NULL").fetchone() == (0,)
        db.execute("INSERT INTO arslan_messages (conversation_id, role, content, timestamp) "
                   "VALUES ('c-music', 'user', 'said since', '2026-12-23 10:00:00.000000')")
        db.commit()
    await _boot(path)
    assert _origins(path) == OF_V67 and _reads(path)[0] == marks    # once


@pytest.mark.parametrize("current", [False, True], ids=["alone", "beside the store it replaces"])
async def test_a_v0167_archive_is_restored_and_opened(tmp_path, current):
    """A restore reads and writes the unpacked store before its migrations: the new column and table aren't there
    yet."""
    beside = {}
    if current:
        beside = {"current_db_path": _unpack(tmp_path / "profile")}
        await _boot(beside["current_db_path"])
    restored = tmp_path / "restored"
    backup.restore(ARCHIVE, restored, **beside)
    await _boot(restored / "arslan.db")
    with closing(sqlite3.connect(restored / "arslan.db")) as db:
        assert db.execute("SELECT max(version) FROM schema_version").fetchone() == (runner.head(),)
        assert dict(db.execute("SELECT status, count(*) FROM memory_entries GROUP BY status")) == {
            "quarantined": len(OF_V67) - 1, "deleted": 1}
    marks, said = _reads(restored / "arslan.db")
    assert marks == said and set(_origins(restored / "arslan.db").values()) == {None}   # its confirmations are gone


async def test_an_archive_of_this_version_brings_the_origins_along(execution_db, tmp_path):
    for actor, text in ((USER, TEXT), (HOST, "Drinks coffee")):
        await _create(actor, text)
    backup.create(tmp_path, tmp_path / "new.zip", db_path=tmp_path / "execution.db")
    backup.restore(tmp_path / "new.zip", tmp_path / "restored")
    assert _origins(tmp_path / "restored" / "arslan.db") == {TEXT: "owner", "Drinks coffee": "arslan"}


@pytest.mark.parametrize("kind, author, confirmed, origin", [
    ("legacy", "user", "legacy_manual", "owner"), ("legacy", "arslan", "legacy_manual", None),
    ("user_message", "arslan", "explicit_user_request", "owner"), ("user_message", "arslan", "legacy_manual", None),
])
async def test_the_upgrade_asks_who_brought_the_words_and_what_was_confirmed(
        tmp_path, kind, author, confirmed, origin):
    path = _unpack(tmp_path / "profile")
    with closing(sqlite3.connect(path)) as db:
        [(entry, revision)] = db.execute("SELECT e.id, r.id FROM memory_entries e JOIN memory_revisions r "
                                         "ON r.id = e.current_revision_id WHERE r.content = 'Typed in the form'")
        db.execute("UPDATE memory_sources SET source_kind = ?, author = ? WHERE revision_id = ?",
                   (kind, author, revision))
        db.execute("UPDATE memory_entries SET confirmation_kind = ? WHERE id = ?", (confirmed, entry))
        db.commit()
    await _boot(path)
    assert _origins(path) == {**OF_V67, "Typed in the form": origin}


async def test_what_was_said_where_learning_is_off_at_the_upgrade_is_passed_over(tmp_path):
    path = _unpack(tmp_path / "profile")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO conversation_contexts (id, owner_id, no_memory, no_learning, temporary, "
                   "cloud_memory_allowed, allow_sensitive, version, created_at, updated_at) "
                   "VALUES ('c-garden', 'local', 0, 1, 0, 0, 0, 1, '2026-12-01', '2026-12-01')")
        db.commit()
    await _boot(path)
    with closing(sqlite3.connect(path)) as db:
        assert set(db.execute("SELECT DISTINCT conversation_id, passed FROM memory_reads")) == {
            ("c-garden", 1), ("c-music", 0)}


async def test_a_note_whose_record_cannot_be_read_stays_unknown_and_stops_nothing(tmp_path, caplog):
    path = _unpack(tmp_path / "profile")
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE memory_sources SET source_ref = '{broken' WHERE entry_id = (SELECT e.id "
                   "FROM memory_entries e "
                   "JOIN memory_revisions r ON r.id = e.current_revision_id WHERE r.content = 'Typed in the form')")
        db.commit()
    await _boot(path)
    assert _origins(path) == {**OF_V67, "Typed in the form": None}
    [line] = [record.getMessage() for record in caplog.records if "0113" in record.getMessage()]
    assert "1 of the notes" in line and "Typed" not in line


def test_a_database_without_these_tables_is_left_alone(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_sync(conn)
        assert conn.exec_driver_sql("SELECT name FROM sqlite_master").all() == []
        conn.exec_driver_sql("CREATE TABLE memory_revisions (id TEXT PRIMARY KEY)")
        upgrade_sync(conn)
        upgrade_sync(conn)
        assert [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(memory_revisions)")] == ["id", "origin"]
    engine.dispose()
