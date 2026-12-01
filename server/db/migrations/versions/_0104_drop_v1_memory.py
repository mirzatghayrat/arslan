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
3. The guard triggers, the two views (or the never-activated tables), `legacy_user_facts`, `legacy_learnings`,
   `learnings_fts` (0025's index over learnings, never read), `memory_legacy_map` and `brain_usage_events` (the
   graph's usage log, only read by its timeline) are dropped.
Each step is idempotent: a database without one of these has nothing to drop.
"""
from __future__ import annotations

from datetime import datetime

_V1 = ("user_facts", "learnings")


def _objects(connection) -> dict[str, str]:
    """name -> 'table' / 'view' / 'trigger' for what the database holds."""
    return dict(connection.exec_driver_sql("SELECT name, type FROM sqlite_master").all())


def upgrade_sync(connection) -> None:
    objects = _objects(connection)
    if "memory_store_state" in objects:
        phase = connection.exec_driver_sql("SELECT phase FROM memory_store_state WHERE id=1").scalar()
        if phase != "active":
            from server.services.memory_activation import activate_sync
            activate_sync(connection)
    if "memory_proposals" in objects:
        connection.exec_driver_sql(
            "UPDATE memory_proposals SET status='dismissed', resolved_at=? "
            "WHERE status='pending' AND kind != 'memory_v2'", (datetime.utcnow().isoformat(sep=" "),))
    objects = _objects(connection)
    for name, kind in objects.items():
        if kind == "trigger" and name.startswith(("guard_legacy_user_facts_", "guard_legacy_learnings_")):
            connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS "{name}"')
    for name in _V1:
        if objects.get(name) == "view":
            connection.exec_driver_sql(f"DROP VIEW {name}")
        elif objects.get(name) == "table":
            connection.exec_driver_sql(f"DROP TABLE {name}")      # a never-activated install's, copied in step 1
    for name in ("legacy_user_facts", "legacy_learnings", "learnings_fts", "memory_legacy_map", "brain_usage_events"):
        connection.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
