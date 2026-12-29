"""0119: `conversation_titles`, what each conversation is called (v0.1.69).

Until now no title was stored here: the window kept its own, and the iPhone was shown the first message's beginning, so a
rename on the Mac never reached it. A table of its own: not every conversation has a `conversation_contexts` row.

It starts empty: the window hands over the names it holds (`POST /conversations/titles`).

Add-only: a new table; reverting the code that reads it needs nothing back. Idempotent.
"""
from __future__ import annotations


def upgrade_sync(connection) -> None:
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS conversation_titles ("
        "conversation_id VARCHAR(100) NOT NULL PRIMARY KEY, "
        "title VARCHAR(200) NOT NULL, "
        "\"by\" VARCHAR(10) NOT NULL, "
        "updated_at DATETIME NOT NULL)")


def downgrade_sync(connection) -> None:
    """Leaving the table is harmless: older code never reads it."""
    return
