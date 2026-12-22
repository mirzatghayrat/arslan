"""0112 (v0.1.68): the user's own words lose the 14-day date Arslan put on them, once.

Until v0.1.68 a note naming an Arslan version got a review date 14 days ahead, the user's own words too
(memory_repository.VERSION_NOTE_REVIEW_DAYS), and was no longer used after it. The user, 2026-12-22: their own come back.
This step clears that date on them. A note that had left is marked `brought_back` (the version it has now), so the
Memory page can show what came back; an edit, a replacement or a pause makes a new version, which ends the mark by
itself. One whose date is still ahead never left: no mark.

Whose words they are is what the app asks (`memory.own_words`), asked of the record. Either
- a message of the user, still stored, asked to remember them word for word: one a source of the note names, or one sent
  while that turn ran; or
- the user wrote them over the note on the Memory page: their version is the user's, no accepted proposal made it, and it
  changed more than punctuation, case or white space.
What the record can't show stays as it is: the message is gone (its conversation deleted, its turn undone), Arslan put
it in other words, the note was Arslan's when the user asked for the same words, an edit of Arslan's the user accepted,
a request a resumed turn went on with (its source names no message).

The words are judged once per scope and kind, over all entries that hold them, and are left alone when the user decided
about them later: turned one off or deleted them, of any kind, set a date or an expiry on one that has passed. None
comes back while something about the words waits for the user's answer, or while they are in use anyway. Of several that
had left one comes back, the user's own, and of several of those the newest. Only active entries are read for whose
words they are, and changed: a request whose note was replaced is no request any more.

A record that can't be read leaves its words as they are, and never stops the app from starting: the log has the number of
them and the kinds of error, never a stored word. Any other fault, a write that fails for one, undoes the step as in any
migration, so it isn't recorded as done.

Idempotent: what it changed has no date any more. A new install has no notes. No text is changed.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_DAYS = timedelta(days=14)               # the rule's, as it was when this was written
_SAME_WRITE = timedelta(minutes=1)       # memory_repository._SAME_WRITE
_NEEDED = {"memory_entries", "memory_revisions", "memory_sources", "memory_proposals", "memory_deletions",
           "arslan_messages"}


def _rows(connection, sql: str, *args) -> list[dict]:
    return [dict(row) for row in connection.exec_driver_sql(sql, args).mappings()]


def _time(value) -> datetime | None:
    """Raises for what can't be read, here and in `_json`: `upgrade_sync` then leaves the words as they are."""
    return None if value is None else datetime.fromisoformat(value)


def _json(value) -> dict:
    value = None if value is None else json.loads(value)
    return value if isinstance(value, dict) else {}


def _app():
    """What the app asks of a message."""
    from arslan.companion.memory import own_words, same_but_punctuation
    from server.orchestrator.arslan import typed_text
    return own_words, same_but_punctuation, typed_text


class _Record:
    """What the store kept of one entry."""

    def __init__(self, connection, entry: dict):
        self.connection, self.entry = connection, entry
        self.date = _time(entry["review_at"])
        self.versions = _rows(connection, "SELECT * FROM memory_revisions WHERE entry_id = ? ORDER BY version", entry["id"])
        self.sources = _rows(connection, "SELECT * FROM memory_sources WHERE entry_id = ?", entry["id"])
        self.proposals = _rows(connection, "SELECT * FROM memory_proposals WHERE target_entry_id = ?", entry["id"])

    def arslans_date(self) -> bool:
        """memory_repository._users_date, the other way round: 14 days after Arslan wrote or proposed it, or the yes."""
        if self.date is None:
            return False

        def fits(value) -> bool:
            at = _time(value)
            return at is not None and self.date - _DAYS <= at <= self.date - _DAYS + _SAME_WRITE
        made = {row["id"]: row["created_at"] for row in self.versions}
        return any(source["source_kind"] != "manual" and fits(made.get(source["revision_id"])) for source in self.sources
                   ) or any(_json(row["provenance"]).get("source_kind", "user") != "user" and (
            fits(row["created_at"]) or row["status"] == "accepted" and fits(row["resolved_at"])) for row in self.proposals)

    def users_words(self) -> bool:
        _, same_but_punctuation, _ = _app()
        said = {row["id"]: row["content"] or "" for row in self.versions}
        words = said.get(self.entry["current_revision_id"])
        return bool(words) and (self._asked(words) or self._written(
            [same_but_punctuation(said[row["id"]], words) for row in self.versions]))

    def _asked(self, words: str) -> bool:
        """`memory_repository._own`, of the sources the note has."""
        own_words, _, typed_text = _app()
        return any(own_words(words, typed_text(row["content"]))
                   for ref in (_json(source["source_ref"]) for source in self.sources)
                   for column, name in (("id", "message_id"), ("run_id", "run_id")) for row in _rows(
                       self.connection, f"SELECT content FROM arslan_messages WHERE {column} = ? AND role = 'user' "
                       "AND conversation_id = ? AND coalesce(source, '') NOT IN ('brief', 'side_back')",
                       ref.get(name), ref.get("conversation_id")))

    def _written(self, same: list[bool]) -> bool:
        """The version that brought the current words (later ones, a pause or a changed setting, kept them: `same`)."""
        at = len(self.versions) - 1
        while at and same[at - 1]:
            at -= 1
        version = self.versions[at]
        return version["change_reason"] == "user_confirmed" and any(
            row["revision_id"] == version["id"] and row["source_kind"] == "manual" for row in self.sources) and not any(
            row["status"] == "accepted" and row["target_version"] == version["previous_version"] for row in self.proposals)


def _judge(connection, one: int, now: datetime) -> tuple[list[str], str | None]:
    """Of the words of the entry in row `one`, in its scope and of its kind: the entries that lose a date ahead, and the
    one that comes back. Reads only."""
    [key] = _rows(connection, "SELECT owner_id, scope_kind, scope_id, normalized_hash, kind FROM memory_entries "
                  "WHERE rowid = ?", one)
    if not isinstance(key["normalized_hash"], str):
        raise TypeError                                      # nothing he decided about the words could be found by it
    everywhere = _rows(connection, "SELECT * FROM memory_entries WHERE owner_id = ? AND scope_kind = ? AND scope_id IS ? "
                       "AND normalized_hash = ? AND status != 'deleted' ORDER BY created_at DESC, id", *list(key.values())[:4])
    if any(entry["status"] in ("paused", "quarantined") for entry in everywhere) or _rows(
            connection, "SELECT id FROM memory_deletions WHERE content_digest = ? AND scope_kind = ? AND scope_key = ?",
            key["normalized_hash"], key["scope_kind"], key["scope_id"] or ""):
        return [], None
    active = [_Record(connection, entry) for entry in everywhere if entry["status"] == "active" and entry["kind"] == key["kind"]]
    if any((ends := _time(record.entry["expires_at"])) and ends <= now
           or record.date and record.date <= now and not record.arslans_date() for record in active):
        return [], None
    his = [record for record in active if record.users_words()]
    if not his:
        return [], None
    waits = any(entry["status"] == "proposed" or _rows(
        connection, "SELECT id FROM memory_proposals WHERE target_entry_id = ? AND status = 'pending'", entry["id"])
        for entry in everywhere)
    back = not waits and all(record.date and record.date <= now for record in active)
    ahead = [record.entry["id"] for record in active if record.date and record.date > now and record.arslans_date()]
    return ahead, his[0].entry["id"] if back else None


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "memory_entries" not in tables:
        return
    if "brought_back" not in {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(memory_entries)")}:
        connection.exec_driver_sql("ALTER TABLE memory_entries ADD COLUMN brought_back INTEGER")
    if not _NEEDED <= tables:
        return
    now, unread = datetime.utcnow(), []
    _app()                                                   # here, where a fault that is no record's undoes the step
    for (one,) in connection.exec_driver_sql(
            "SELECT min(rowid) FROM memory_entries WHERE status = 'active' AND review_at IS NOT NULL "
            "AND normalized_hash IS NOT NULL GROUP BY owner_id, kind, scope_kind, scope_id, normalized_hash").fetchall():
        try:
            ahead, back = _judge(connection, one, now)
        except Exception as exc:  # noqa: BLE001 — see the module docstring; the error's own text can quote a stored word
            unread.append(type(exc).__name__)
            continue
        for entry_id in ahead:
            connection.exec_driver_sql("UPDATE memory_entries SET review_at = NULL WHERE id = ?", (entry_id,))
        if back:
            connection.exec_driver_sql("UPDATE memory_entries SET review_at = NULL, brought_back = version WHERE id = ?",
                                       (back,))
    if unread:
        logger.warning("0112: %d of the dated notes could not be read and stay as they are (%s)", len(unread),
                       ", ".join(sorted(set(unread))))


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database. The dates are in the backup the
    runner takes before an upgrade."""
