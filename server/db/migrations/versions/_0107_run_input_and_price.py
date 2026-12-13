"""0107 (beta.4, items 11 and #1299): a run keeps its whole input and its price; a ledger row keeps its price.

`runs.tokens_in` and `usage_ledger.tokens_in` are the provider's input figure as reported; Anthropic's input_tokens
leaves out the cache, so a long cached run showed a few hundred input tokens (run-914: 232 for 46 steps), and the usage
pages, pricing tokens_in and tokens_out alone, left out its cache reads and writes. Nullable columns:
`runs.input_total` (the whole input, usage_sink's `input_total`); `runs.usd` and `usage_ledger.usd` (the dollars
by cache tier, as the chat footer sums them: `usage_sink.priced`); and `runs.priced` and `usage_ledger.priced` (1: the
row was written with that price, so a NULL `usd` means unknown). Rows from before keep none (priced NULL) and are
priced from their tokens as before.
Idempotent; a database without a table is left alone.
"""
from __future__ import annotations

_COLUMNS = {"runs": (("input_total", "INTEGER"), ("usd", "REAL"), ("priced", "INTEGER")),
            "usage_ledger": (("usd", "REAL"), ("priced", "INTEGER"))}


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table, columns in _COLUMNS.items():
        if table not in tables:
            continue
        have = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
        for name, ddl in columns:
            if name not in have:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def downgrade_sync(connection) -> None:
    """Nothing is undone here. An older build doesn't read a migrated database: it refuses it as
    `database_schema_unsupported` (migrations/runner.py), and the way back is the backup taken before the upgrade."""
