"""0112 (v0.1.68): the user's own words lose the 14-day date Arslan put on them, once.

Until v0.1.68 a note naming an Arslan version got a review date 14 days ahead, the user's own words too
(memory_repository.VERSION_NOTE_REVIEW_DAYS), and was no longer used after it. The user, 2026-12-22: their own come back.
This step clears that date on them. A note that had left is marked `brought_back` (the version it has now), so the
Memory page can show what came back; an edit, a replacement or a pause makes a new version, which ends the mark by
itself. One whose date is still ahead never left: no mark.

Whose words they are is what `memory.own_words` asks, asked of the record. Either
- a message of the user, still stored, asked to remember them word for word: a source of the note names the message as
  a request to remember (`explicit_save_ref`), and it was saved as one (source kind "user_message") or the message's
  text says so read again; or
- the user wrote them over the note on the Memory page: their version is the user's and no accepted proposal made it.
What the record can't show stays as it is: the message is gone (its conversation deleted, its turn undone), Arslan put
it in other words, the note was Arslan's when the user asked for the same words, an edit of Arslan's the user accepted.

The words are judged once per scope and kind, over all entries that hold them, and are left alone when the user decided
about them later: turned one off, set a date or an expiry on one that has passed, deleted them. Of several that had left
one comes back, and none while the words are in use anyway. Only active entries are changed.

Idempotent: what it changed has no date any more. A new install has no notes. No text is changed.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

_DAYS = timedelta(days=14)               # the rule's, as it was when this was written
_SAME_WRITE = timedelta(minutes=1)       # memory_repository._SAME_WRITE
_NEEDED = {"memory_entries", "memory_revisions", "memory_sources", "memory_proposals", "memory_deletions",
           "arslan_messages"}


def _rows(connection, sql: str, *args) -> list[dict]:
    return [dict(row) for row in connection.exec_driver_sql(sql, args).mappings()]


def _time(value) -> datetime | None:
    """None for what can't be read, here and in `_json`: it shows nothing, and it must not stop the app from starting."""
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _json(value) -> dict:
    try:
        value = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class _Record:
    """What the store kept of one entry."""

    def __init__(self, connection, entry: dict):
        self.connection, self.entry = connection, entry
        self.date = _time(entry["review_at"])
        self.versions = _rows(connection, "SELECT * FROM memory_revisions WHERE entry_id = ? ORDER BY version", entry["id"])
        self.sources = _rows(connection, "SELECT * FROM memory_sources WHERE entry_id = ?", entry["id"])
        self.proposals = _rows(connection, "SELECT * FROM memory_proposals WHERE target_entry_id = ?", entry["id"])

    def arslans_date(self) -> bool:
        """memory_repository._users_date, the other way round: 14 days after something Arslan wrote, or the user's yes."""
        if self.date is None:
            return False

        def fits(value) -> bool:
            at = _time(value)
            return at is not None and self.date - _DAYS <= at <= self.date - _DAYS + _SAME_WRITE
        made = {row["id"]: row["created_at"] for row in self.versions}
        for source in self.sources:
            merged = _json(source["source_ref"]).get("merged")
            if source["source_kind"] != "manual" and (fits(made.get(source["revision_id"])) or (
                    isinstance(merged, dict) and merged.get("review_at") and fits(source["observed_at"]))):
                return True
        return any(_json(row["provenance"]).get("source_kind", "user") != "user" and (
            fits(row["created_at"]) or row["status"] == "accepted" and fits(row["resolved_at"])) for row in self.proposals)

    def users_words(self) -> bool:
        from arslan.companion.content_policy import normalized_memory
        said = {row["id"]: normalized_memory(row["content"] or "") for row in self.versions}
        words = said.get(self.entry["current_revision_id"])
        return bool(words) and (self._asked(words, said) or self._written(words, said))

    def _asked(self, words: str, said: dict) -> bool:
        from server.orchestrator.arslan import typed_text
        from server.services.task_context import explicit_save_digest
        for source in self.sources:
            ref = _json(source["source_ref"])
            message_id = ref.get("message_id")
            if message_id is None or ref.get("explicit_save_ref") != f"message:{message_id}":
                continue
            message = _rows(self.connection, "SELECT content FROM arslan_messages WHERE id = ? AND role = 'user' "
                            "AND conversation_id = ?", message_id, ref.get("conversation_id"))
            if message and (
                    source["source_kind"] == "user_message" and said.get(source["revision_id"]) == words
                    or explicit_save_digest(typed_text(message[0]["content"])) == hashlib.sha256(words.encode()).hexdigest()):
                return True
        return False

    def _written(self, words: str, said: dict) -> bool:
        """The version that brought the current words (later ones, a pause or a changed setting, kept them)."""
        at = len(self.versions) - 1
        while at and said[self.versions[at - 1]["id"]] == words:
            at -= 1
        version = self.versions[at]
        return at > 0 and version["change_reason"] == "user_confirmed" and any(
            row["revision_id"] == version["id"] and row["source_kind"] == "manual" for row in self.sources) and not any(
            row["status"] == "accepted" and row["target_version"] == version["previous_version"] for row in self.proposals)


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "memory_entries" not in tables:
        return
    if "brought_back" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(memory_entries)")}:
        connection.exec_driver_sql("ALTER TABLE memory_entries ADD COLUMN brought_back INTEGER")
    if not _NEEDED <= tables:
        return
    now = datetime.utcnow()
    dated = _rows(connection, "SELECT DISTINCT owner_id, kind, scope_kind, scope_id, normalized_hash FROM memory_entries "
                  "WHERE status = 'active' AND review_at IS NOT NULL AND normalized_hash IS NOT NULL")
    for key in dated:
        records = [_Record(connection, row) for row in _rows(
            connection, "SELECT * FROM memory_entries WHERE owner_id = ? AND kind = ? AND scope_kind = ? AND scope_id IS ? "
            "AND normalized_hash = ? AND status != 'deleted' ORDER BY created_at DESC, id", *key.values())]
        deleted = _rows(connection, "SELECT id FROM memory_deletions WHERE content_digest = ? AND scope_kind = ? "
                        "AND scope_key = ?", key["normalized_hash"], key["scope_kind"], key["scope_id"] or "")
        if deleted or any(
                record.entry["status"] == "paused"
                or (ends := _time(record.entry["expires_at"])) and ends <= now
                or record.date and record.date <= now and not record.arslans_date() for record in records) or not any(
                record.users_words() for record in records):
            continue
        active = [record for record in records if record.entry["status"] == "active"]
        for record in active:
            if record.arslans_date() and record.date > now:
                connection.exec_driver_sql("UPDATE memory_entries SET review_at = NULL WHERE id = ?", (record.entry["id"],))
        if all(record.date and record.date <= now for record in active):
            connection.exec_driver_sql("UPDATE memory_entries SET review_at = NULL, brought_back = version WHERE id = ?",
                                       (active[0].entry["id"],))


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database. The dates are in the backup the
    runner takes before an upgrade."""
