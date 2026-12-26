"""0117 (v0.1.69): a project's materials are found by the words in them, also Chinese and Japanese ones.

The index over them held each passage as it stands, and SQLite takes a whole run of Chinese for one word, so a question
found next to nothing. The new one (`knowledge_words`) holds the words `services/material_index` cuts a passage into. It is
made here, empty, and filled from the stored passages after the start; a search waits for what is missing. The old index
goes: it held nothing the passages don't. So do the vectors a passage had from a local embedding model or, before #1378,
from a provider's: nothing makes or reads them any more. No passage, name or link is touched.

The triggers keep it true whoever writes: a passage that is deleted leaves the index in the same transaction, and one
whose text changes leaves it until its new words are in.
"""
from __future__ import annotations

_STATEMENTS = (
    "DROP TABLE IF EXISTS knowledge_chunks_fts",
    # Words only, no places: single words are looked up, never phrases. `porter` takes "receipts" for "receipt".
    "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_words USING fts5(words, tokenize='porter unicode61', detail=none)",
    "CREATE TRIGGER IF NOT EXISTS knowledge_words_deleted AFTER DELETE ON knowledge_chunks BEGIN "
    "DELETE FROM knowledge_words WHERE rowid = old.id; END",
    "CREATE TRIGGER IF NOT EXISTS knowledge_words_changed AFTER UPDATE OF text ON knowledge_chunks BEGIN "
    "DELETE FROM knowledge_words WHERE rowid = old.id; END",
)


def upgrade_sync(connection) -> None:
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(knowledge_chunks)")}
    for name in ("embedding", "embedding_model"):
        if name in columns:
            connection.exec_driver_sql(f"ALTER TABLE knowledge_chunks DROP COLUMN {name}")
    for statement in _STATEMENTS:
        connection.exec_driver_sql(statement)


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
