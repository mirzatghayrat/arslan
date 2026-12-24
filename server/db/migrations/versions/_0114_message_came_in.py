"""0114 (v0.1.69): how a message of the user's came in, and where pasted text is (`ArslanMessage.came_in`, `pasted_at`).

Two nullable columns on `arslan_messages`. Every message from before stays NULL: not known. Idempotent; a database
without the table is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(arslan_messages)")}
    for name, kind in (("came_in", "VARCHAR(10)"), ("pasted_at", "TEXT")):
        if have and name not in have:
            connection.exec_driver_sql(f"ALTER TABLE arslan_messages ADD COLUMN {name} {kind}")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
