"""0104 (v0.1.66, memory merge): memory v1 is dropped, and the v1 proposals nothing answers any more are dismissed.

Three starting points: a new install (booted the way the app boots), an install activated before v0.1.66 (v1 behind
read-only `legacy_` tables, guard triggers and views; rebuilt here the way that activation left it), and an install
never activated (its memory still in v1 tables). And the hold: a v1 row with no v2 copy keeps all of v1 (review of
PR4). Every value is synthetic.
"""
from __future__ import annotations

import json

import pytest
import sqlalchemy as sa
from sqlalchemy import insert

from server.db.migrations.versions._0104_drop_v1_memory import upgrade_sync as drop_v1
from server.db.models import MemoryProposal
from server.db.session import build_engine
from server.services import storage_boot
from tests.server.conftest import _legacy_schema
from tests.server.v1_memory_tables import Learning, UserFact, activate_as_before_v0166

V1 = {"user_facts", "learnings", "legacy_user_facts", "legacy_learnings", "learnings_fts", "memory_legacy_map",
      "brain_usage_events"}


def _engine(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'arslan.db'}")
    with engine.begin() as conn:
        _legacy_schema(conn)
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS brain_usage_events (id INTEGER PRIMARY KEY, kind TEXT, "
                             "ref_key TEXT, used_at DATETIME, used_ref TEXT)")
        conn.exec_driver_sql("INSERT INTO brain_usage_events (kind, ref_key, used_at) "
                             "VALUES ('learning', 'learning:1', '2026-11-01 09:00:00')")
        conn.execute(insert(UserFact), [{"id": 1, "content": "Synthetic preference: short answers",
                                         "source": "manual", "sensitive": False,
                                         "provenance": {"source_kind": "manual"}}])
        conn.execute(insert(Learning), [{"id": 1, "content": "Synthetic lesson: cite the source",
                                         "source_kind": "distill", "source_ref": {"run_id": 1}}])
        conn.execute(insert(MemoryProposal), [
            {"kind": "append_suspect", "table_name": "user_facts", "old_id": 1, "status": "pending", "reason": "v1"},
            {"kind": "delete_suspect", "table_name": "notes", "old_id": 3, "status": "pending", "reason": "v1"},
            {"kind": "supersede_suspect", "table_name": "learnings", "old_id": 1, "status": "accepted",
             "reason": "answered"},
            {"kind": "memory_v2", "table_name": "memory_entries", "old_id": None, "status": "pending", "reason": "v2"},
        ])
    return engine


def _state(engine) -> dict:
    with engine.connect() as conn:
        objects = dict(conn.exec_driver_sql("SELECT name, type FROM sqlite_master").all())
        return {
            "v1": sorted(n for n in objects if n in V1 or n.startswith(("learnings_fts", "legacy_"))),
            "guards": sorted(n for n, t in objects.items() if t == "trigger" and n.startswith("guard_legacy_")
                             and n != "guard_legacy_spawn_preferences"),
            "phase": conn.exec_driver_sql("SELECT phase FROM memory_store_state WHERE id=1").scalar(),
            "contents": sorted(conn.exec_driver_sql(
                "SELECT r.content FROM memory_entries e JOIN memory_revisions r ON r.id=e.current_revision_id")
                .scalars()),
            "proposals": sorted(conn.exec_driver_sql(
                "SELECT kind, status, resolved_at IS NOT NULL FROM memory_proposals").all()),
        }


AFTER = {
    "v1": [], "guards": [], "phase": "active",
    "contents": ["Synthetic lesson: cite the source", "Synthetic preference: short answers"],
    "proposals": [("append_suspect", "dismissed", 1), ("delete_suspect", "dismissed", 1),
                  ("memory_v2", "pending", 0), ("supersede_suspect", "accepted", 0)],
}


def test_an_install_activated_before_v0166_loses_v1_and_keeps_its_memory(tmp_path):
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        activate_as_before_v0166(conn)
    before = _state(engine)
    assert V1 <= set(before["v1"]) and len(before["guards"]) == 6 and before["contents"] == AFTER["contents"]
    with engine.begin() as conn:
        drop_v1(conn)
    assert _state(engine) == AFTER
    with engine.begin() as conn:          # idempotent: nothing left to drop or dismiss
        drop_v1(conn)
    assert _state(engine) == AFTER
    engine.dispose()


def test_an_install_never_activated_is_copied_before_v1_goes(tmp_path):
    engine = _engine(tmp_path)
    assert _state(engine)["phase"] != "active" and _state(engine)["contents"] == []
    with engine.begin() as conn:
        drop_v1(conn)
    assert _state(engine) == AFTER
    engine.dispose()


def test_a_failed_upgrade_leaves_v1_in_place(tmp_path):
    engine = _engine(tmp_path)
    before = _state(engine)
    try:
        with engine.begin() as conn:
            drop_v1(conn)
            raise RuntimeError("synthetic boot failure")
    except RuntimeError:
        pass
    assert _state(engine) == before
    engine.dispose()


async def test_a_new_install_has_no_v1(tmp_path):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")
    try:
        await storage_boot.initialize(engine)
    finally:
        await engine.dispose()
    sync = sa.create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    with sync.connect() as conn:
        names = set(conn.exec_driver_sql("SELECT name FROM sqlite_master").scalars())
        assert V1 & names == set()
        assert conn.exec_driver_sql("SELECT 1 FROM schema_version WHERE version='0104'").scalar() == 1
    sync.dispose()


# -- review of PR4, P1: the drop waits until every v1 row has its v2 copy (the user's condition) ----------------------

BOGUS = "00000000-0000-4000-8000-0000000000ff"
DAMAGE = {
    # a v1 row no copy was ever made of (written under 'maintenance', past the guard triggers)
    "an unmapped row": ("UPDATE memory_store_state SET phase='maintenance' WHERE id=1",
                        "INSERT INTO legacy_user_facts (id, content, source, sensitive, provenance) "
                        "VALUES (50, 'Synthetic: never copied', 'manual', 0, '{}')",
                        "UPDATE memory_store_state SET phase='active' WHERE id=1"),
    "a lost map row": ("DELETE FROM memory_legacy_map WHERE source_table='learnings'",),
    "a map row to a missing entry": (f"UPDATE memory_legacy_map SET entry_id='{BOGUS}' WHERE source_table='user_facts'",),
}
HELD = {"an unmapped row": {"user_facts": 1}, "a lost map row": {"learnings": 1},
        "a map row to a missing entry": {"user_facts": 1}}


def _reports(engine) -> list:
    with engine.connect() as conn:
        return [json.loads(s) for (s,) in conn.exec_driver_sql(
            "SELECT summary FROM memory_migration_reports WHERE source_version='0104'")]


@pytest.mark.parametrize("damage", list(DAMAGE))
def test_a_v1_row_without_a_v2_copy_holds_the_whole_drop(tmp_path, damage):
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        activate_as_before_v0166(conn)
        for statement in DAMAGE[damage]:
            conn.exec_driver_sql(statement)
    before = _state(engine)
    for _ in range(2):                    # a second run holds again and leaves one marker
        with engine.begin() as conn:
            drop_v1(conn)
        after = _state(engine)
        # Only the two views go (they hold no rows, and would break a later table rebuild): round 2 of the review.
        held = [n for n in before["v1"] if n not in ("user_facts", "learnings")]
        assert (after["v1"], after["guards"], after["contents"]) == (held, before["guards"], before["contents"])
        assert after["proposals"] == AFTER["proposals"]
        assert _reports(engine) == [{"v1_drop": "held", "uncopied_rows": HELD[damage]}]
    engine.dispose()


async def test_a_held_install_still_boots(tmp_path):
    """The hold never fails the boot: 0104 is recorded, v1 stays, and the marker says why."""
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        activate_as_before_v0166(conn)
        for statement in DAMAGE["an unmapped row"]:
            conn.exec_driver_sql(statement)
    engine.dispose()
    booted = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'arslan.db'}")
    try:
        await storage_boot.initialize(booted)
    finally:
        await booted.dispose()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'arslan.db'}")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT 1 FROM schema_version WHERE version='0104'").scalar() == 1
        assert conn.exec_driver_sql("SELECT content FROM legacy_user_facts WHERE id=50").scalar() == (
            "Synthetic: never copied")
    assert _reports(engine) == [{"v1_drop": "held", "uncopied_rows": {"user_facts": 1}}]
    assert V1 - {"user_facts", "learnings"} <= set(_state(engine)["v1"])
    engine.dispose()


def _held(tmp_path):
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        activate_as_before_v0166(conn)
        for statement in DAMAGE["an unmapped row"]:
            conn.exec_driver_sql(statement)
    with engine.begin() as conn:
        drop_v1(conn)
    return engine


async def test_deleting_a_memory_on_a_held_install_erases_its_v1_row(tmp_path, monkeypatch):
    """Round 2 of the review: a held install keeps v1, so a delete erases the entry's v1 row too, or its text would
    go into the next upgrade backup."""
    from arslan.companion.memory import MemoryActor
    from server.db import session as db_session
    from server.services.memory_repository import repository
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    engine = _held(tmp_path)
    with engine.connect() as conn:
        entry_id, version = conn.exec_driver_sql(
            "SELECT e.id, e.version FROM memory_legacy_map m JOIN memory_entries e ON e.id = m.entry_id "
            "WHERE m.source_table = 'user_facts' AND m.source_key = '1'").one()
    engine.dispose()
    booted = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'arslan.db'}")
    monkeypatch.setattr(db_session, "AsyncSessionLocal",
                        async_sessionmaker(booted, class_=AsyncSession, expire_on_commit=False))
    try:
        async with repository() as repo:
            await repo.delete_entry(entry_id, version, MemoryActor(origin="user"))
    finally:
        await booted.dispose()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'arslan.db'}")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM legacy_user_facts WHERE id = 1").scalar() == 0
        assert conn.exec_driver_sql("SELECT count(*) FROM legacy_user_facts WHERE id = 50").scalar() == 1
        assert conn.exec_driver_sql("SELECT phase FROM memory_store_state").scalar() == "active"
    engine.dispose()


def test_a_held_install_can_still_rebuild_a_table(tmp_path):
    """A view over the map left in place would fail a later rebuild of a memory table ("error in view")."""
    engine = _held(tmp_path)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        sql = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='memory_sources'").scalar()
        conn.exec_driver_sql(sql.replace("memory_sources", "memory_sources_new", 1))
        conn.exec_driver_sql("INSERT INTO memory_sources_new SELECT * FROM memory_sources")
        conn.exec_driver_sql("DROP TABLE memory_sources")
        conn.exec_driver_sql("ALTER TABLE memory_sources_new RENAME TO memory_sources")
    engine.dispose()
