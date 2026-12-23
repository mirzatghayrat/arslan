"""0114 (v0.1.69): how a message of the user's came in (`ArslanMessage.came_in`).

A nullable `came_in` column on `arslan_messages`. Every message from before stays NULL: not known. Idempotent; a
database without the table is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(arslan_messages)")}
    if have and "came_in" not in have:
        connection.exec_driver_sql("ALTER TABLE arslan_messages ADD COLUMN came_in VARCHAR(10)")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
