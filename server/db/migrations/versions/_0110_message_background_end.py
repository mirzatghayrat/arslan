"""0110 (2026-12-20): the notice of a background command's end is marked.

A nullable `background_end` TEXT column on `arslan_messages` holds the program's own record of the command that ended
(server/services/background_tasks.py `_post`), so the window draws that notice as one quiet event line and not as a
message from Arslan, also after a reload or a restart. It is NULL on every other row, and on notices from before: those
look as they did. Display only; the text the model reads (`content`) is unchanged.
Idempotent; a database without the table is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "arslan_messages" not in tables:
        return
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(arslan_messages)")}
    if "background_end" not in have:
        connection.exec_driver_sql("ALTER TABLE arslan_messages ADD COLUMN background_end TEXT")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
