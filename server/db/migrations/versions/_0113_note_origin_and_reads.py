"""0113 (v0.1.69): whose words a note holds, and up to where the user's messages were read for notes
(docs/specs/2026-12-22-saving-notes.md, sections 2 and 3).

`memory_revisions.origin`: 'owner' when the user typed the text or it was noticed in what they typed, 'arslan' when
Arslan wrote it, also after the user accepted it; NULL when that isn't known, which counts as not theirs. A note
stored before this step gets 'owner' only where its confirmation says so and the record agrees: a yes to Arslan's
words and a setting changed on Arslan's note were stored as the user's own form too, so `user_form` alone doesn't
tell. Every other one stays NULL, and so do its older versions.

`memory_reads`: one row per reading, the newest message it covered (`memory_history.read_to`). What was said before
this step counts as read, a row for each message, as if each turn had read its own: so an undo leaves the earlier ones
read. Where learning or memory is off now, as passed over (`MemoryRead.passed`). A turn whose reading failed just
before the upgrade is not caught up on.

A note whose record can't be read keeps NULL and never stops the app from starting; the log has the number and the
kinds of error, never a stored word. Idempotent. No text is changed.
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

_CONFIRMED = ("user_form", "explicit_user_request", "auto_noticed", "legacy_user_edit", "legacy_manual")


def _columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}


def _rows(connection, sql: str, *args) -> list[dict]:
    return [dict(row) for row in connection.exec_driver_sql(sql, args).mappings()]


def _json(value) -> dict:
    value = None if value is None else json.loads(value)
    return value if isinstance(value, dict) else {}


def _his(connection, entry: dict) -> bool:
    """Whether the version that brought the note's current words was the user's; later ones, a pause or a changed
    setting, kept them."""
    from arslan.companion.memory import same_but_punctuation
    versions = _rows(connection, "SELECT id, version, previous_version, content FROM memory_revisions "
                     "WHERE entry_id = ? AND version <= ? ORDER BY version", entry["id"], entry["version"])
    words, at = versions[-1]["content"], len(versions) - 1
    if not words:
        return False
    while at and same_but_punctuation(versions[at - 1]["content"] or "", words):
        at -= 1
    brought = versions[at]
    for source in _rows(connection, "SELECT source_kind, source_ref, author FROM memory_sources "
                        "WHERE revision_id = ?", brought["id"]):
        if "merged" in _json(source["source_ref"]):
            continue                                         # said again: it brought no words
        if source["source_kind"] == "manual":
            yes = [_json(row["provenance"]) for row in _rows(
                connection, "SELECT provenance FROM memory_proposals WHERE target_entry_id = ? "
                "AND status = 'accepted' AND target_version IS ?", entry["id"], brought["previous_version"])]
            return all(said.get("source_kind") in ("user", "extractor") or said.get("own_words") is True
                       for said in yes)
        return (source["source_kind"] == "extractor"
                or source["source_kind"] == "user_message" and entry["confirmation_kind"] == "explicit_user_request"
                or source["source_kind"] == "legacy" and source["author"] == "user")
    return False


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "arslan_messages" in tables:
        connection.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS memory_reads (conversation_id VARCHAR(100) NOT NULL, "
            "read_to INTEGER NOT NULL, passed BOOLEAN DEFAULT '0' NOT NULL, PRIMARY KEY (conversation_id, read_to))")
        off = ("conversation_id IN (SELECT id FROM conversation_contexts WHERE no_learning OR no_memory)"
               if "conversation_contexts" in tables else "0")
        connection.exec_driver_sql(
            "INSERT OR IGNORE INTO memory_reads (conversation_id, read_to, passed) "
            f"SELECT conversation_id, id, {off} FROM arslan_messages WHERE role = 'user'")
    if "memory_revisions" not in tables:
        return
    if "origin" not in _columns(connection, "memory_revisions"):
        connection.exec_driver_sql("ALTER TABLE memory_revisions ADD COLUMN origin VARCHAR(10)")
    if not {"memory_entries", "memory_sources", "memory_proposals"} <= tables:
        return
    unread = []
    for entry in _rows(connection, "SELECT id, version, current_revision_id, confirmation_kind FROM memory_entries "
                       "WHERE status != 'deleted' AND confirmation_kind IN "
                       f"({', '.join('?' * len(_CONFIRMED))})", *_CONFIRMED):
        try:
            his = _his(connection, entry)
        except Exception as exc:  # noqa: BLE001 — as above; the error's own text can quote a stored word
            unread.append(type(exc).__name__)
            continue
        if his:
            connection.exec_driver_sql("UPDATE memory_revisions SET origin = 'owner' WHERE id = ? AND origin IS NULL",
                                       (entry["current_revision_id"],))
    if unread:
        logger.warning("0113: whose words %d of the notes hold could not be read (%s)", len(unread),
                       ", ".join(sorted(set(unread))))


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
