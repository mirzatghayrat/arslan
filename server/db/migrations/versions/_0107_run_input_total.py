"""0107 (beta.4, item 11): a run keeps its whole input, cache reads and writes included.

`runs.tokens_in` is the provider's input figure as reported; Anthropic's input_tokens leaves out the cache, so a long
cached run showed a few hundred input tokens (run-914: 232 for 46 steps). A nullable `input_total` column holds the
whole input (usage_sink's `input_total`). Runs from before keep none. Idempotent; a database without the table is left
alone.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "runs" not in tables:
        return
    have = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(runs)")}
    if "input_total" not in have:
        connection.exec_driver_sql("ALTER TABLE runs ADD COLUMN input_total INTEGER")


def downgrade_sync(connection) -> None:
    """The column stays: an older build ignores it."""
