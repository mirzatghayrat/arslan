"""Atomic v2 activation of an install not yet on memory v2: its legacy memory is copied into v2
(`memory_migration.migrate_legacy_sync`), and the store is switched on.

v0.1.66 (memory merge, migration 0104): activation no longer keeps the v1 tables as read-only `legacy_*` inputs behind
`user_facts` / `learnings` compatibility views. Nothing reads them any more, and 0104 drops what earlier activations
left."""
from sqlalchemy import text

from server.services.memory_migration import migrate_legacy_sync


def activate_sync(connection):
    phase = connection.execute(text("SELECT phase FROM memory_store_state WHERE id=1")).scalar()
    if phase == "active":
        return
    migrate_legacy_sync(connection)
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(runs)")}
    if "no_learning" in columns:
        # Existing attempts have no v2 privacy receipt. Keep their history, but
        # never retroactively authorize background reuse.
        connection.exec_driver_sql("UPDATE runs SET no_learning=1")
    # Only where the legacy expert preferences still exist: a new install has no `spawns` table since C7c-5b
    # (v0.1.64), and the `spawns(id)` stub C7c-5c leaves on an upgraded one has no `memory_facts`.
    spawn_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(spawns)")}
    if "memory_facts" in spawn_columns:
        _guard_spawn_preferences(connection)
    connection.exec_driver_sql(
        "CREATE VIRTUAL TABLE IF NOT EXISTS memory_entries_fts USING fts5(entry_id UNINDEXED, content)")
    connection.exec_driver_sql("DELETE FROM memory_entries_fts")
    connection.exec_driver_sql("""
        INSERT INTO memory_entries_fts(entry_id, content)
        SELECT e.id, r.content FROM memory_entries e JOIN memory_revisions r ON r.id=e.current_revision_id
        WHERE e.status!='deleted' AND e.sensitivity!='secret' AND r.content IS NOT NULL
    """)
    connection.execute(text("UPDATE memory_store_state SET phase='active' WHERE id=1"))


def _guard_spawn_preferences(connection):
    connection.exec_driver_sql("""
        CREATE TRIGGER guard_legacy_spawn_preferences BEFORE UPDATE OF memory_facts ON spawns
        WHEN COALESCE(NEW.memory_facts,'[]') != COALESCE(OLD.memory_facts,'[]')
          AND (SELECT phase FROM memory_store_state WHERE id=1) != 'maintenance'
        BEGIN SELECT RAISE(ABORT, 'legacy_memory_is_read_only'); END
    """)
    connection.exec_driver_sql("""
        CREATE TRIGGER guard_new_spawn_preferences BEFORE INSERT ON spawns
        WHEN COALESCE(NEW.memory_facts,'[]') != '[]'
          AND (SELECT phase FROM memory_store_state WHERE id=1) != 'maintenance'
        BEGIN SELECT RAISE(ABORT, 'legacy_memory_is_read_only'); END
    """)
