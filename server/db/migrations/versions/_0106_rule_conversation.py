"""0106 (v0.1.66, remembered sites): an "Always" rule keeps the conversation it was given in.

Settings › Remembered answers shows each remembered answer with when it was made and in which conversation (the
restriction review's loosening 1). `permission_rules` had `created_at` and `created_from` but no conversation, so a
nullable `conversation_id` column is added. Rules made before (apps) keep none. Idempotent; a database without the table
is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "permission_rules" not in tables:
        return
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(permission_rules)")}
    if "conversation_id" not in have:
        connection.exec_driver_sql("ALTER TABLE permission_rules ADD COLUMN conversation_id VARCHAR(100)")


def downgrade_sync(connection) -> None:
    """The column stays: an older build ignores it."""
