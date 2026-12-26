"""0118: when a one-time task runs (v0.1.69).

`run_at` is the instant a task of kind "once" was made for, utc-naive. NULL for every task that repeats, so the rows
that exist need no change."""
from __future__ import annotations

import sqlalchemy as sa


def upgrade_sync(connection) -> None:
    found = sa.inspect(connection)
    if "scheduled_tasks" in found.get_table_names() and "run_at" not in {
            column["name"] for column in found.get_columns("scheduled_tasks")}:
        connection.exec_driver_sql("ALTER TABLE scheduled_tasks ADD COLUMN run_at DATETIME")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
