"""0109: drop `run_evaluations`, the old per-run score rows (v0.1.67).

The run-score display was removed (#1357) and no code reads or writes the table; the owner's decision, 2026-12-14,
is to delete it ("删掉"). Its rows stay in the upgrade backup the runner takes before any migration
(`prepare_upgrade_backup`). Nothing else changes: `runs` keeps its rows and its historic columns (`spawn_id`,
`overall_score`, `overall_badge`; dropping a column in SQLite needs a table rebuild, which is not asked for).

Idempotent: a database without the table (a second run) is left alone. 0007 still creates the table on a new
install (it makes any missing runs table); this then drops it.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    connection.exec_driver_sql("DROP INDEX IF EXISTS ix_run_evaluations_run_id")
    connection.exec_driver_sql("DROP TABLE IF EXISTS run_evaluations")


def downgrade_sync(connection) -> None:
    """Nothing to restore: no code reads the table, and its rows are in the upgrade backup."""
    return
