"""Answer-path prompt layout (spec 2026-07-13 reorder; 0.1.63 K3).

Nails the regression this exists to prevent: the timestamp, and every other per-turn input, must
never live in the cached system prompt. Since K3 the system carries none of them at all; they ride
in the turn's reference block (`_turn_context`) at the start of the request.
"""
import re
import time
from datetime import datetime, timedelta

import pytest

from arslan.llm.cached_system import CachedSystem
from server.orchestrator import answer_rules, arslan


def _freeze_utcnow(monkeypatch, when: datetime):
    """Freeze arslan's ``datetime.utcnow()`` to a fixed instant for _now_line()."""
    class _DT(datetime):
        @classmethod
        def utcnow(cls):
            return when
    monkeypatch.setattr(arslan, "datetime", _DT)


def _ctx(**kw):
    base = dict(facts="", summary="", kb_block="")
    base.update(kw)
    return arslan._turn_context(**base)


def test_per_turn_inputs_go_to_the_turn_context_never_the_system(monkeypatch):
    monkeypatch.setattr(arslan, "_now_line", lambda: "\n\nDATE=2026-07-13 (Monday). guidance")
    a = _ctx(facts="Known facts: likes tea", summary="talked about A", kb_block="\n\nKB: doc1")
    monkeypatch.setattr(arslan, "_now_line", lambda: "\n\nDATE=2026-12-31 (Wednesday). guidance")
    b = _ctx(addendum="CLARIFY: ask what they mean", facts="Known facts: likes coffee",
             summary="talked about B", kb_block="\n\nKB: doc2")
    system = arslan._build_answer_system()
    assert isinstance(system, CachedSystem) and str(system) == arslan._ANSWER_STABLE_PREFIX
    for poison in ("DATE=", "likes tea", "likes coffee", "talked about", "KB:", "CLARIFY"):
        assert poison not in system
    assert all(piece in a for piece in ("DATE=2026-07-13", "likes tea", "talked about A", "KB: doc1"))
    assert all(piece in b for piece in ("DATE=2026-12-31", "likes coffee", "talked about B", "KB: doc2", "CLARIFY"))


def test_static_guards_are_all_in_the_stable_prefix():
    s = arslan._build_answer_system()
    for guard in (answer_rules.WHO_ARSLAN_IS, answer_rules.WHAT_THE_REQUEST_CALLS_FOR, answer_rules.HOW_YOU_WORK,
                  answer_rules.YOUR_TOOLS, answer_rules.WHAT_YOU_WRITE, answer_rules.HONESTY, answer_rules.SAFETY,
                  answer_rules.ABOUT_YOURSELF):
        assert guard in s.stable


def test_a_resumed_tasks_notes_go_in_the_turn_context():
    # A resumed task's notes (task_service.resume_turn) hold this task's saved progress: per turn.
    assert "ADDENDUM-XYZ" in _ctx(addendum="ADDENDUM-XYZ")
    assert "ADDENDUM-XYZ" not in arslan._build_answer_system()


def test_the_mcp_status_line_is_per_turn():
    assert "MCP servers not available" in _ctx(mcp_line="\n\nMCP servers not available right now: rea: still starting.")


def test_all_dynamic_content_present_and_date_line_last():
    full = _ctx(facts="Known facts: uses xhs", summary="prior chat", kb_block="\n\nKB block here")
    # 0.1.48: no expert roster in the prompt any more (one Arslan); K3 removed the roster lookup too.
    assert "Your team" not in full
    assert "uses xhs" in full
    assert "prior chat" in full
    assert "KB block here" in full
    # The date line is LAST (after the KB block).
    assert full.index("Current date") > full.index("KB block here")


def test_now_line_is_hour_level_not_minute_and_not_date_only(monkeypatch, zone):
    # The UTC half of the line (spec 2026-07-13 + L1 adversarial-review fix): the HOUR must be present (date-only broke
    # boundary timezone conversion), floored to :00 and called an hour. The minute is in this Mac's own time after it
    # (v0.1.69: the model said 23:00 at 23:28); the block is built once per turn, so it costs no cache.
    zone("UTC")
    _freeze_utcnow(monkeypatch, datetime(2026, 7, 13, 14, 37))
    line = arslan._now_line()
    assert re.search(r"\d{4}-\d{2}-\d{2}", line)                    # date present
    assert re.search(r"Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday", line)  # weekday
    utc, own = line.split("This Mac's clock")
    assert "14:00" in utc and "the hour only" in utc                # UTC HOUR present, floored
    assert "14:37" not in utc                                       # so that it isn't read as the time it is
    assert "14:37" in own                                           # the minute is the user's own time's
    # Behavior-preserving guidance retained (and now actually supportable — the hour is there).
    assert "Do NOT search the web for the current date/time" in line
    assert "today" in line and "now" in line
    assert "timezone" in line


_UTC_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):00")


@pytest.mark.parametrize(
    "utc, offset_hours, tz_name, expected_local_date",
    [
        # THE regression case: UTC 07-12 23:30, Beijing (+8) has ALREADY rolled to 07-13.
        # A date-only line ("07-12") made this unanswerable; the hour makes it derivable.
        (datetime(2026, 7, 12, 23, 30), 8, "Beijing", "2026-07-13"),
        # New York (-5), early UTC: local is still the PREVIOUS day.
        (datetime(2026, 7, 13, 3, 30), -5, "New York", "2026-07-12"),
        # Los Angeles (-8), early UTC: previous day, larger negative offset.
        (datetime(2026, 7, 13, 4, 30), -8, "Los Angeles", "2026-07-12"),
        # Same-day control (+8, midday UTC): no boundary crossing.
        (datetime(2026, 7, 13, 12, 30), 8, "Beijing midday", "2026-07-13"),
        # Same-day control (-5, midday UTC).
        (datetime(2026, 7, 13, 15, 0), -5, "New York midday", "2026-07-13"),
    ],
)
def test_now_line_carries_utc_hour_for_boundary_tz_conversion(
    monkeypatch, utc, offset_hours, tz_name, expected_local_date
):
    """The now-line must carry enough (the UTC hour) for the model to derive EVERY user's
    LOCAL date correctly, including across the UTC day boundary. Product serves all timezones,
    so the test proves multiple whole-hour zones — not just UTC. We extract the injected UTC
    date+hour and confirm applying the offset yields the known-correct local date; a date-only
    line has no hour to extract and this test would fail at the regex, pinning the regression."""
    _freeze_utcnow(monkeypatch, utc)
    line = arslan._now_line()
    m = _UTC_RE.search(line)
    assert m, f"now-line must carry UTC date + hour for tz conversion, got: {line!r}"
    y, mo, d, h = (int(g) for g in m.groups())
    utc_from_line = datetime(y, mo, d, h)
    local = utc_from_line + timedelta(hours=offset_hours)
    assert local.strftime("%Y-%m-%d") == expected_local_date, (
        f"{tz_name} (UTC{offset_hours:+d}) at {utc} → derived {local.date()}, "
        f"expected {expected_local_date}"
    )


@pytest.fixture
def zone(monkeypatch):
    def at(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield at
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("name,utc,here", [
    ("Asia/Shanghai", datetime(2026, 7, 12, 23, 30), "2026-07-13 07:30 (Monday), UTC+08:00."),
    ("America/New_York", datetime(2026, 7, 13, 3, 30), "2026-07-12 23:30 (Sunday), UTC-04:00."),
    ("America/New_York", datetime(2026, 12, 13, 3, 30), "2026-12-12 22:30 (Saturday), UTC-05:00."),     # winter time
    ("Asia/Kolkata", datetime(2026, 7, 13, 14, 37), "2026-07-13 20:07 (Monday), UTC+05:30."),
    ("UTC", datetime(2026, 7, 13, 14, 37), "2026-07-13 14:37 (Monday), UTC+00:00."),
])
def test_now_line_gives_this_macs_own_time_too(monkeypatch, zone, name, utc, here):
    zone(name)
    _freeze_utcnow(monkeypatch, utc)
    line = arslan._now_line()
    assert f"the user's own time: {here}" in line
    assert f"UTC): {utc:%Y-%m-%d %H}:00" in line                    # the UTC hour stays, first
    _freeze_utcnow(monkeypatch, utc.replace(second=59))
    assert arslan._now_line() == line                               # it changes once a minute, no more


@pytest.mark.parametrize("name,utc,here", [
    ("Asia/Shanghai", datetime(2026, 7, 12, 23, 28, 41), "2026-07-13 07:28 (Monday), UTC+08:00."),
    ("America/New_York", datetime(2026, 7, 13, 3, 59, 59), "2026-07-12 23:59 (Sunday), UTC-04:00."),
    ("Asia/Kolkata", datetime(2026, 7, 13, 14, 37), "2026-07-13 20:07 (Monday), UTC+05:30."),
])
def test_now_line_gives_this_macs_own_time_to_the_minute(monkeypatch, zone, name, utc, here):
    """"What time is it?" and "in three minutes" need the minute: with the hour alone the model said 23:00 at 23:28."""
    zone(name)
    _freeze_utcnow(monkeypatch, utc)
    line = arslan._now_line()
    assert f"the user's own time: {here}" in line
    assert "when this turn started" in line and "to the minute" in line
    assert line.index("UTC): ") < line.index("own time: ")          # the UTC hour stays, first, and says it is one
    assert f"UTC): {utc:%Y-%m-%d %H}:00 ({utc:%A}), the hour only." in line
    # another place's time is worked out from the time that has its minutes, half-hour zones included
    assert "convert from the user's own time and its UTC offset" in line
