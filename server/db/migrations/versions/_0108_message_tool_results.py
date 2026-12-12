"""0108 (T1, 2026-12-12): an answer keeps what its turn's tool calls returned.

The next turns' history replays a turn's tool results (Claude Code keeps them until it nears the window), not only an
outcome line per call (`<turn_tools>` in `content`, K2). A nullable `tool_results` TEXT column on `arslan_messages`
holds them (server/orchestrator/turn_tools.py `results`). Rows from before keep none: their history is as it was.
Idempotent; a database without the table is left alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "arslan_messages" not in tables:
        return
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(arslan_messages)")}
    if "tool_results" not in have:
        connection.exec_driver_sql("ALTER TABLE arslan_messages ADD COLUMN tool_results TEXT")


def downgrade_sync(connection) -> None:
    """The column stays: an older build ignores it."""
