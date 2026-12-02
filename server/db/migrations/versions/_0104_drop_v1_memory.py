"""0104 (v0.1.66, memory merge): memory v1 goes. Its compatibility layer and the v1 rows behind it are dropped.

Memory v2 has been the only memory since v0.1.40. Activation kept the v1 tables as read-only recovery inputs
(`legacy_user_facts`, `legacy_learnings`, guarded by triggers), `user_facts` / `learnings` views over them for the
graph, and `memory_legacy_map` (which v1 row became which entry). The graph and `/facts` are gone (#1051, #1055,
#1063), so nothing reads them. The user decided to drop them (2026-12-01), knowing that some v1 detail exists only
there: the credential text of rows marked restricted, provenance keys outside the allowlist, invalid confidence values,
the raw `sensitive` and `source` columns, and dangling or cyclic `superseded_by` links.

In order, inside the boot's transaction:
1. An install never activated (its memory still in v1 tables) is activated first, so its rows are copied into v2
   before their tables go (`memory_activation.activate_sync`; a new install passes through it with nothing to copy).
2. Pending v1 proposals (`kind != 'memory_v2'`: the graph's curation cards, notes appends and deletions included)
   are dismissed. Nothing lists or answers them any more; the rows stay for audit.
3. The `user_facts` / `learnings` views go: they hold no rows, and a view left in place breaks a later table rebuild.
   Then every v1 row must have its v2 copy: a `memory_legacy_map` row whose entry is in `memory_entries` (the user's
   condition for the drop). If any has none, nothing else is dropped. The v1 tables and the map stay (a delete on a
   held install erases its entry's v1 row, `memory_repository._erase_v1_copy`), the count is logged, and a
   `memory_migration_reports` row (`source_version` '0104', counts only) records the hold, so the question goes back
   to the user. 0104 is recorded either way: a later migration decides what happens to a held install.
4. Otherwise the never-activated tables `user_facts` / `learnings`, `legacy_user_facts` and `legacy_learnings` (their guard
   triggers go with them: SQLite drops a table's triggers with the table), `learnings_fts` (0025's index over
   learnings, never read), `memory_legacy_map` and `brain_usage_events` (the graph's usage log, only read by its
   timeline) are dropped.
Each step is idempotent: a database without one of these has nothing to drop.

The v1-only detail stays in the upgrade backup the runner takes before this migration (`prepare_upgrade_backup`)
until that backup is pruned: only the newest three are kept (`upgrade_backup.py`). After that it is gone.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

_V1 = ("user_facts", "learnings")


def _objects(connection) -> dict[str, str]:
    """name -> 'table' / 'view' / 'trigger' for what the database holds."""
    return dict(connection.exec_driver_sql("SELECT name, type FROM sqlite_master").all())


def _uncopied(connection, objects: dict[str, str]) -> dict[str, int]:
    """v1 rows with no v2 copy, per v1 table: no map row, or a map row whose entry is missing. The rows live in
    `legacy_<name>` once activated, in `<name>` before (a view of that name reads the map, so it is never counted)."""
    counts = {}
    for name in _V1:
        source = next((t for t in (f"legacy_{name}", name) if objects.get(t) == "table"), None)
        if source is None:
            continue
        if "memory_legacy_map" in objects:
            counts[name] = connection.exec_driver_sql(
                f"SELECT count(*) FROM {source} v WHERE NOT EXISTS (SELECT 1 FROM memory_legacy_map m "
                "JOIN memory_entries e ON e.id = m.entry_id "
                "WHERE m.source_table = ? AND m.source_key = CAST(v.id AS TEXT))", (name,)).scalar()
        else:
            counts[name] = connection.exec_driver_sql(f"SELECT count(*) FROM {source}").scalar()
    return {name: n for name, n in counts.items() if n}


def upgrade_sync(connection) -> None:
    objects = _objects(connection)
    if "memory_store_state" in objects:
        phase = connection.exec_driver_sql("SELECT phase FROM memory_store_state WHERE id=1").scalar()
        if phase != "active":
            from server.services.memory_activation import activate_sync
            activate_sync(connection)
    now = datetime.utcnow().isoformat(sep=" ")
    if "memory_proposals" in objects:
        connection.exec_driver_sql(
            "UPDATE memory_proposals SET status='dismissed', resolved_at=? "
            "WHERE status='pending' AND kind != 'memory_v2'", (now,))
    objects = _objects(connection)
    uncopied = _uncopied(connection, objects)
    for name in _V1:
        if objects.get(name) == "view":
            # The views hold no rows, and one left in place breaks a later table rebuild ("error in view"): they go
            # even when the drop is held (review of PR4, round 2).
            connection.exec_driver_sql(f"DROP VIEW {name}")
    if uncopied:
        logger.warning("memory v1 kept: %d row(s) have no v2 copy (%s); nothing dropped",
                       sum(uncopied.values()), ", ".join(f"{k}={v}" for k, v in sorted(uncopied.items())))
        if "memory_migration_reports" in objects:
            connection.exec_driver_sql("DELETE FROM memory_migration_reports WHERE source_version = '0104'")
            connection.exec_driver_sql(
                "INSERT INTO memory_migration_reports (source_version, summary, created_at) VALUES ('0104', ?, ?)",
                (json.dumps({"v1_drop": "held", "uncopied_rows": uncopied}), now))
        return
    for name in _V1:
        if objects.get(name) == "table":
            connection.exec_driver_sql(f"DROP TABLE {name}")      # a never-activated install's, copied in step 1
    for name in ("legacy_user_facts", "legacy_learnings", "learnings_fts", "memory_legacy_map", "brain_usage_events"):
        connection.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
