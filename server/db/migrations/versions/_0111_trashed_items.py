"""0111 (2026-12-22): what the delete tool moved to the Mac's Trash.

`trashed_items`, one row per item (server/services/move_to_trash.py; the columns are explained on `TrashedItem` in
server/db/models.py). A new table only: `create_all` makes it on a new database, this on one from before.
Idempotent; a database without `runs` is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "runs" not in tables:
        return
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS trashed_items ("
        "id INTEGER NOT NULL PRIMARY KEY, "
        "run_id INTEGER NOT NULL, "
        "path TEXT NOT NULL, trash_path TEXT NOT NULL, inode VARCHAR(20) NOT NULL, is_folder BOOLEAN NOT NULL, "
        "confirmed BOOLEAN NOT NULL, copy VARCHAR(10) NOT NULL, size BIGINT, moved_at DATETIME NOT NULL, "
        "FOREIGN KEY(run_id) REFERENCES runs (id) ON DELETE CASCADE)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_trashed_items_run_id ON trashed_items (run_id)")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
