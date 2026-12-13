"""0108 (T1, 2026-12-12): an answer keeps what its turn's tool calls returned.

The next turns' history replays a turn's tool results (Claude Code keeps them until it nears the window), not only an
outcome line per call (`<turn_tools>` in `content`, K2). A nullable `tool_results` TEXT column on `arslan_messages`
holds them (server/orchestrator/turn_tools.py `results`), and a nullable `native_turn` TEXT column the turn's messages as
the provider got them, replayed byte for byte to the same model (server/orchestrator/turn_replay.py), with its receipt
(ids, versions and hashes of the memory, knowledge, practices, card and rules its context carried, no text) on its own
in `native_receipt`, so erasing what a deleted memory or practice reached reads the small receipts only. Rows from
before keep none of them: their history is as it was.
Idempotent; a database without the table is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "arslan_messages" not in tables:
        return
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(arslan_messages)")}
    for column in ("tool_results", "native_turn", "native_receipt"):
        if column not in have:
            connection.exec_driver_sql(f"ALTER TABLE arslan_messages ADD COLUMN {column} TEXT")


def downgrade_sync(connection) -> None:
    """Nothing is undone here. An older build doesn't read a migrated database: it refuses it as
    `database_schema_unsupported` (migrations/runner.py), and the way back is the backup taken before the upgrade."""
