"""The butler's three counts (docs/specs/2026-12-23-butler.md, section 3) from the local database: read-only, numbers only.

    python -m scripts.butler_counts [--db PATH] [--days N]

1. Cards nobody answered: at which hour each opened and how long it was open.
2. Runs and jobs a restart cut, by why the server had ended.
3. Notifications raised, against shown, held back and clicked.

Without --db the database is found and opened as `scripts.usage_report` does it: no write, no side file, and the app may
be running. No text comes back from SQLite: only times, counts and the product's own codes.
"""
from __future__ import annotations

import argparse
import sys
from bisect import bisect_right
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.usage_report import connect_ro, default_db

#: Why a server start found work cut short: how the one before it ended (`app_events`).
CAUSES = {"quit": "Arslan was quit", "update": "an update was installed", "asked": "the server was told to stop",
          "mac": "the Mac was started since (Arslan ended with it, or before)", "none": "it ended without a stop of its own",
          "unknown": "before these records"}
#: How long a card waits for an answer (`approvals.TIMEOUT_S`; a test holds the two together, since this script never loads
#: the server). The cards to install, to import memories and to save a skill store no wait: one that ran out had all of it.
CARD_S = 1800


def _moment(stored: str) -> datetime:
    return datetime.fromisoformat(stored).replace(tzinfo=UTC)


def cards(con, since: str) -> dict:
    """Each card that ran out: when it opened, and its minutes. And how many opened but were cut off."""
    ran_out = [(_moment(ended) - timedelta(milliseconds=waited), round(waited / 60_000)) for ended, waited in con.execute(
        "SELECT created_at, COALESCE(wait_ms, ?) FROM approval_events WHERE decided_by = 'expired' AND decision = 'expired' "
        "AND created_at >= ? ORDER BY created_at", (CARD_S * 1000, since))]
    cut = Counter(dict(con.execute(
        "SELECT decided_by, COUNT(*) FROM approval_events WHERE decision = 'stopped' "
        "AND decided_by IN ('turn_stopped', 'server_stopped', 'failed') AND created_at >= ? GROUP BY 1", (since,))))
    answered = con.execute("SELECT COUNT(*) FROM approval_events WHERE decided_by = 'user' AND created_at >= ?",
                           (since,)).fetchone()[0]
    return {"ran_out": ran_out, "cut": cut, "answered": answered}


def cuts(con, since: str) -> dict[str, Counter]:
    """Per cause: `starts`, and the runs and jobs those starts found cut."""
    causes, starts, stop = [], [], None
    for at, kind, word, mac_started in con.execute(
            "SELECT at, kind, word, mac_started FROM app_events WHERE kind IN ('server_started', 'server_stopping') ORDER BY id"):
        if kind == "server_stopping":
            stop = word
            continue
        # Shutting the Mac down quits Arslan first, so a quit before the Mac's start says nothing of its own.
        causes.append("unknown" if word == "first" else "mac" if mac_started else stop or "none")
        starts.append(at)
        stop = None
    found = {cause: Counter() for cause in CAUSES}
    for at, cause in zip(starts, causes):
        found[cause]["starts"] += at >= since

    def cause_of(began: str) -> str:
        after = bisect_right(starts, began)
        return causes[after] if after < len(causes) else "unknown"
    for (began,) in con.execute("SELECT started_at FROM runs WHERE status = 'interrupted' AND started_at >= ?", (since,)):
        found[cause_of(began)]["runs"] += 1
    by_start = dict(zip(starts, causes))
    for (at,) in con.execute("SELECT at FROM app_events WHERE kind = 'job_ended' AND word = 'cut' AND at >= ?", (since,)):
        found[by_start.get(at) or cause_of(at)]["jobs"] += 1        # written by the next start, or as the server stopped
    return found


def notifications(con, since: str) -> dict[str, Counter]:
    """Per kind of notification: raised, shown, clicked, and held back by reason."""
    found: dict[str, Counter] = {}
    for kind, what, word, count in con.execute(
            "SELECT raised.word, told.kind, told.word, COUNT(*) FROM app_events AS raised JOIN app_events AS told "
            "ON told.ref = raised.ref AND told.kind IN ('note_raised', 'note_shown', 'note_held', 'note_clicked') "
            "WHERE raised.kind = 'note_raised' AND raised.at >= ? GROUP BY 1, 2, 3", (since,)):
        found.setdefault(kind, Counter())[word if what == "note_held" else what.removeprefix("note_")] += count
    return found


def report(con, days: int) -> list[str]:
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S.%f")
    asked, restarts, told = cards(con, since), cuts(con, since), notifications(con, since)
    lines = [f"The last {days} days", "", "1. Cards",
             f"   answered {asked['answered']}, nobody answered {len(asked['ran_out'])}, its turn ended first "
             f"{asked['cut']['turn_stopped']}, the server ended first {asked['cut']['server_stopped']}, "
             f"answer not stored {asked['cut']['failed']}"]
    lines += [f"   opened {opened.astimezone():%Y-%m-%d %H:%M}, open {minutes} min" for opened, minutes in asked["ran_out"]]
    lines += ["", "2. Cut by a restart (starts, runs, jobs)"]
    lines += [f"   {CAUSES[cause]}: {n['starts']}, {n['runs']}, {n['jobs']}" for cause, n in restarts.items() if n.total()]
    lines += ["", "3. Notifications (raised, shown, clicked; held back: quiet hours, window in front, turned off)"]
    lines += [f"   {kind}: {n['raised']}, {n['shown']}, {n['clicked']}; {n['quiet_hours']}, {n['in_front']}, {n['off']}"
              for kind, n in sorted(told.items())]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)
    path = Path(args.db).expanduser() if args.db else default_db()
    if not path.is_file():
        print("No Arslan database there; pass --db PATH.", file=sys.stderr)
        return 2
    with closing(connect_ro(path)) as con:
        print("\n".join(report(con, max(1, args.days))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
