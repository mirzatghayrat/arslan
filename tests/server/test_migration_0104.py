"""0104 (v0.1.66, memory merge): memory v1 is dropped, and the v1 proposals nothing answers any more are dismissed.

Three starting points: a new install (booted the way the app boots), an install activated before v0.1.66 (v1 behind
read-only `legacy_` tables, guard triggers and views; rebuilt here the way that activation left it), and an install
never activated (its memory still in v1 tables). Every value is synthetic.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import insert

from server.db.migrations.versions._0104_drop_v1_memory import upgrade_sync as drop_v1
from server.db.models import MemoryProposal
from server.db.session import build_engine
from server.services import storage_boot
from server.services.memory_migration import migrate_legacy_sync
from tests.server.conftest import _legacy_schema
from tests.server.v1_memory_tables import Learning, UserFact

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


def _activate_as_before_v0166(conn) -> None:
    """What activation did until v0.1.66 (memory_activation.py at v0.1.65): copy into v2, keep the v1 tables as
    read-only `legacy_` inputs behind guard triggers, and put views of the same names over the copy. The views are
    trimmed to their id column; what matters here is that they depend on memory_legacy_map."""
    migrate_legacy_sync(conn)
    for name in ("user_facts", "learnings"):
        conn.exec_driver_sql(f"ALTER TABLE {name} RENAME TO legacy_{name}")
        for action in ("INSERT", "UPDATE", "DELETE"):
            conn.exec_driver_sql(
                f"CREATE TRIGGER guard_legacy_{name}_{action.lower()} BEFORE {action} ON legacy_{name} "
                "WHEN (SELECT phase FROM memory_store_state WHERE id=1) != 'maintenance' "
                "BEGIN SELECT RAISE(ABORT, 'legacy_memory_is_read_only'); END")
        conn.exec_driver_sql(f"CREATE VIEW {name} AS SELECT CAST(m.source_key AS INTEGER) AS id "
                             f"FROM memory_legacy_map m WHERE m.source_table='{name}'")
    conn.exec_driver_sql("UPDATE memory_store_state SET phase='active' WHERE id=1")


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
        _activate_as_before_v0166(conn)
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
