"""The memory v1 tables as they were before v0.1.66, for tests of the historical migrations only.

Migration 0104 drops `user_facts`, `learnings` and everything behind them, and the app's models no longer define them.
The migrations that ran before it (0032, 0047's copy into v2, activation, 0103) still have to work on a database that
holds v1 rows, so their tests build those tables from this copy. Nothing outside tests imports it.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import declarative_base

V1Base = declarative_base()


class UserFact(V1Base):
    __tablename__ = "user_facts"

    id = Column(Integer, primary_key=True)
    content = Column(Text, nullable=False)
    source = Column(String(20), default="auto")
    sensitive = Column(Boolean, default=False)
    category = Column(String(30), nullable=True)
    label = Column(String(40), nullable=True)
    confidence = Column(Float, default=0.6)
    created_at = Column(DateTime, default=datetime.utcnow)
    valid_from = Column(DateTime, nullable=True)
    superseded_by = Column(Integer, nullable=True, index=True)
    provenance = Column(JSON, nullable=True)


class Learning(V1Base):
    __tablename__ = "learnings"

    id = Column(Integer, primary_key=True)
    content = Column(Text, nullable=False)
    label = Column(String(60), nullable=True)
    source_kind = Column(String(20), nullable=False)
    source_ref = Column(JSON, nullable=False)
    spawn_id = Column(Integer, nullable=True, index=True)
    confidence = Column(Float, default=0.6)
    created_at = Column(DateTime, default=datetime.utcnow)
    valid_from = Column(DateTime, nullable=True)
    superseded_by = Column(Integer, nullable=True, index=True)


def create_v1(connection) -> None:
    """Create the two v1 tables on a sync connection (`await conn.run_sync(create_v1)` from async code)."""
    V1Base.metadata.create_all(connection)


def activate_as_before_v0166(conn) -> None:
    """What activation did until v0.1.66 (memory_activation.py at v0.1.65): copy into v2, keep the v1 tables as
    read-only `legacy_` inputs behind guard triggers, put views of the same names over the copy, and build the index. The views are
    trimmed to two columns; what matters here is that they read memory_legacy_map and memory_sources, as the real
    ones did."""
    from server.services.memory_migration import migrate_legacy_sync
    migrate_legacy_sync(conn)
    for name in ("user_facts", "learnings"):
        conn.exec_driver_sql(f"ALTER TABLE {name} RENAME TO legacy_{name}")
        for action in ("INSERT", "UPDATE", "DELETE"):
            conn.exec_driver_sql(
                f"CREATE TRIGGER guard_legacy_{name}_{action.lower()} BEFORE {action} ON legacy_{name} "
                "WHEN (SELECT phase FROM memory_store_state WHERE id=1) != 'maintenance' "
                "BEGIN SELECT RAISE(ABORT, 'legacy_memory_is_read_only'); END")
        conn.exec_driver_sql(f"CREATE VIEW {name} AS SELECT CAST(m.source_key AS INTEGER) AS id, "
                             "(SELECT s.source_kind FROM memory_sources s WHERE s.entry_id = m.entry_id LIMIT 1) "
                             f"AS source_kind FROM memory_legacy_map m WHERE m.source_table='{name}'")
    conn.exec_driver_sql(
        "CREATE VIRTUAL TABLE IF NOT EXISTS memory_entries_fts USING fts5(entry_id UNINDEXED, content)")
    conn.exec_driver_sql("DELETE FROM memory_entries_fts")
    conn.exec_driver_sql(
        "INSERT INTO memory_entries_fts(entry_id, content) SELECT e.id, r.content FROM memory_entries e "
        "JOIN memory_revisions r ON r.id=e.current_revision_id "
        "WHERE e.status!='deleted' AND e.sensitivity!='secret' AND r.content IS NOT NULL")
    conn.exec_driver_sql("UPDATE memory_store_state SET phase='active' WHERE id=1")
