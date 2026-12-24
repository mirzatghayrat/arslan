"""0116 (v0.1.69, the butler's records): what happened to the app itself.

`app_events`, one row per event (server/services/app_events.py; the columns are explained on `AppEvent` in
server/db/models.py). A new table only: `create_all` makes it on a new database, this on one from before. The card's
row from its opening needs no column: `approval_events` has room for its state. Idempotent; a database without `runs`
is left alone.
"""
from __future__ import annotations

#: Each text column, and the longest value it takes: an id, a version or a code, never a sentence.
_TEXTS = {"kind": 20, "conversation_id": 100, "ref": 100, "word": 20, "version": 32, "version_before": 32}


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "runs" not in tables:
        return
    checks = ", ".join(f"CONSTRAINT ck_app_events_{name} CHECK ({name} IS NULL OR (length({name}) <= {longest} "
                       f"AND {name} NOT GLOB '*[^A-Za-z0-9._:-]*'))" for name, longest in _TEXTS.items())
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS app_events ("
        "id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, at DATETIME NOT NULL, kind VARCHAR(20) NOT NULL, "
        "conversation_id VARCHAR(100), ref VARCHAR(100), word VARCHAR(20), version VARCHAR(32), "
        f"version_before VARCHAR(32), until DATETIME, mac_started BOOLEAN, {checks})")
    for name in ("at", "conversation_id", "ref"):
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS ix_app_events_{name} ON app_events ({name})")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
