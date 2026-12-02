"""0105 (v0.1.66): the judgment ledger's rows from before JUDGE1 that hold a lesson's words go, on every upgrade path.

JUDGE1 (v0.1.64, the user, 2026-10-31) made the judge record a digest for each field of a `redact` point, and deleting a
lesson delete its rows. Rows written before that can still hold lesson text: a `redact` point's row with a field that
isn't a digest, and any row naming a lesson that is gone (`memory.applied` keeps its text; DELETE /lessons answers 404
for a lesson already deleted, so nothing else can remove them). Lesson ids are reused, so a row older than the lesson
that now has its id counts as gone too.

v0.1.64 and v0.1.65 cleaned this at every boot (`judgment.drop_unredacted`). That missed an install that skips from
v0.1.63 or earlier straight to v0.1.66: its rows would reach Activity (`judgment.recent`) until the 90-day prune, late
January 2027 for the last of them (review of #1070). As a migration it runs once on every path, and the boot code goes.

The redact points are frozen here as they were when this was written; a point added later records digests from its
first row. Idempotent: on a second run, or a database already cleaned at boot, nothing matches. A new install has no
rows. A database without the tables is left alone.
"""
from __future__ import annotations

import json
import re

_REDACT_POINTS = ("memory.conflict", "memory.contradicts", "memory.merge", "memory.same", "memory.worth")
_DIGEST = re.compile(r"sha256:[0-9a-f]{16}")      # exactly what `judge` keeps for a `redact` point's field
_BATCH = 500


def _plain(state) -> bool:
    if isinstance(state, str):
        try:
            state = json.loads(state)
        except ValueError:
            return True                            # unreadable: it can't be shown to hold only digests
    if not isinstance(state, dict):
        return state is not None
    return any(not (isinstance(v, str) and _DIGEST.fullmatch(v)) for v in state.values())


def upgrade_sync(connection) -> None:
    tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "judgments" not in tables:
        return
    marks = ", ".join("?" for _ in _REDACT_POINTS)
    rows = connection.exec_driver_sql(f"SELECT id, state FROM judgments WHERE point IN ({marks})",  # noqa: S608
                                      _REDACT_POINTS).fetchall()
    plain = [row_id for row_id, state in rows if _plain(state)]
    for start in range(0, len(plain), _BATCH):
        part = plain[start:start + _BATCH]
        connection.exec_driver_sql(f"DELETE FROM judgments WHERE id IN ({', '.join('?' for _ in part)})",  # noqa: S608
                                   tuple(part))
    if "lessons" in tables:
        connection.exec_driver_sql(
            "DELETE FROM judgments WHERE ref LIKE 'lesson:%' AND NOT EXISTS (SELECT 1 FROM lessons "
            "WHERE 'lesson:' || lessons.id = judgments.ref AND lessons.created_at <= judgments.created_at)")


def downgrade_sync(connection) -> None:
    """Nothing to restore: the rows are in the upgrade backup the runner takes first (`prepare_upgrade_backup`)."""
    return
