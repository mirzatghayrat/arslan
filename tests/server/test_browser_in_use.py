"""A browser action refused because another chat or job used the page is told apart from the model's own repeats: it
has its own count, in a row; three in a row end the turn with what is true (a status for a job); ProgressPolicy still
stops the model's own three identical failures, page changes included."""
import pytest

from server.services import background_jobs, runtime_messages, task_service  # noqa: F401
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    Reply, Turn, booted_db_fixture, call, run_turn, table, turn_db_fixture)
from tests.server.test_unfinished_turn_status import _run_as_task

BUSY = {"ok": False, "external": False, "executed": False, "code": "browser_in_use",
        "error": "Not done: another chat or background task used Arslan's browser since your last look."}
MOVED = {"ok": False, "external": False, "executed": False, "code": "page_changed",
         "error": "Not done: the page you last saw is no longer the one open."}
OK = {"ok": True, "external": True, "text": "clicked", "summary": "click"}
CLICK = ("browser_click", {"element": "Buy", "ref": "e1"})
TOLD = runtime_messages.render("browser_busy", "en")


def clicks(count):
    return [call(*CLICK, f"c{n}") for n in range(count)]


def answers(*results):
    queue = list(results)
    return {"browser_click": lambda _args: dict(queue.pop(0))}


async def go(monkeypatch, turn_db, results, extra=("Done.",), **own):
    turn = Turn()
    replies = clicks(len(results)) + [Reply(text) for text in extra]
    await run_turn(turn, monkeypatch, turn_db, replies, tools=table("browser_click"), answers=answers(*results), **own)
    return turn


async def test_a_success_between_interruptions_starts_the_count_again(monkeypatch, turn_db):
    turn = await go(monkeypatch, turn_db, [BUSY, BUSY, OK, BUSY, BUSY])
    assert turn.returned["final"] == "Done." and turn.returned["stop_reason"] is None
    assert turn.tools_ran == ["browser_click"] * 5


async def test_three_interruptions_in_a_row_end_the_turn_with_the_true_reason(monkeypatch, turn_db):
    turn = await go(monkeypatch, turn_db, [BUSY] * 3, extra=("never asked",))
    assert TOLD in turn.returned["final"] and "another task" in TOLD and "continue" in TOLD
    assert turn.returned["stop_reason"] == "browser_busy" and turn.tools_ran == ["browser_click"] * 3
    assert "repeated work without progress" not in turn.returned["final"] and len(turn.requests) == 3


@pytest.mark.parametrize("failure", [MOVED, {"ok": False, "error": "browser: another chat or background task used "
                                                                   "Arslan's browser"}], ids=["page changed", "page text"])
async def test_the_models_own_failure_three_times_stops_as_before(monkeypatch, turn_db, failure):
    turn = await go(monkeypatch, turn_db, [failure] * 3, extra=("What is blocked.",))
    assert turn.returned["stop_reason"] == "task_no_progress" and turn.requests[-1]["tool_choice"] == "none"
    assert turn.returned["final"] == "What is blocked."


async def test_a_result_that_only_says_it_was_an_interruption_changes_nothing(monkeypatch, turn_db):
    """The count follows the host's code, not words: a page's text inside a successful read is just text."""
    page = {**OK, "text": "Another chat or background task used Arslan's browser. " * 3}
    turn = await go(monkeypatch, turn_db, [page] * 3)
    assert turn.returned["stop_reason"] != "browser_busy"


@pytest.mark.parametrize("results,stop", [([BUSY, MOVED, BUSY, MOVED], None), ([MOVED, BUSY, MOVED, BUSY, MOVED],
                                                                                "task_no_progress")])
async def test_the_two_causes_are_counted_apart(monkeypatch, turn_db, results, stop):
    turn = await go(monkeypatch, turn_db, results, extra=("Done.",))
    assert turn.returned["stop_reason"] == stop and TOLD not in turn.returned["final"]


async def test_a_job_ends_with_a_status_it_reads_not_with_text(monkeypatch, turn_db):
    turn, row = await _run_as_task(monkeypatch, turn_db, clicks(3), tools=table("browser_click"),
                                   answers=answers(BUSY, BUSY, BUSY))
    assert turn.returned["stop_reason"] == "browser_busy" and row.pause_reason == "browser_busy"
    assert row.phase != "succeeded"
