"""A browser action refused because another chat or job used the page is told apart from the model's own repeats: it
has its own count, in a row; three in a row end the turn with what is true (a status for a job); ProgressPolicy still
stops the model's own three identical failures, page changes included."""
import pytest

from server.services import background_jobs, runtime_messages, task_service  # noqa: F401
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    Reply, Turn, batch, booted_db_fixture, call, run_turn, table, turn_db_fixture)
from tests.server.test_unfinished_turn_status import _run_as_task

BUSY = {"ok": False, "external": False, "executed": False, "code": "browser_in_use",
        "error": "Not done: another chat or background task used Arslan's browser since your last look."}
MOVED = {"ok": False, "external": False, "executed": False, "code": "page_changed",
         "error": "Not done: the page you last saw is no longer the one open."}
OK = {"ok": True, "external": True, "text": "clicked", "summary": "click"}
CLICK = ("browser_click", {"element": "Buy", "ref": "e1"})
TOLD = runtime_messages.render("browser_busy", "en")


LOOKED = {"ok": True, "external": True, "text": "page", "summary": "look"}
NOLOOK = {"ok": False, "external": False, "executed": False, "code": "no_page",
          "error": "You haven't looked at the page Arslan's browser is on now."}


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


async def walk(monkeypatch, turn_db, steps, extra=("Done.",)):
    """Each step is a result for a browser_click, or LOOKED for a browser_look in between."""
    clicked = iter(step for step in steps if step is not LOOKED)
    replies = [call("browser_look", {}, f"c{n}") if step is LOOKED else call(*CLICK, f"c{n}")
               for n, step in enumerate(steps)] + [Reply(text) for text in extra]
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, replies, tools=table("browser_click", "browser_look"),
                   answers={"browser_click": lambda _a: dict(next(clicked)), "browser_look": LOOKED})
    return turn


async def test_a_success_between_interruptions_starts_the_count_again(monkeypatch, turn_db):
    turn = await walk(monkeypatch, turn_db, [BUSY, LOOKED, BUSY, LOOKED, OK, BUSY, LOOKED, BUSY])
    assert turn.returned["final"] == "Done." and turn.returned["stop_reason"] is None


async def test_three_interruptions_each_followed_by_a_look_end_the_turn_with_the_true_reason(monkeypatch, turn_db):
    turn = await walk(monkeypatch, turn_db, [BUSY, LOOKED, BUSY, LOOKED, BUSY], extra=("never asked",))
    assert TOLD in turn.returned["final"] and "another task" in TOLD and "continue" in TOLD
    assert turn.returned["stop_reason"] == "browser_busy" and len(turn.requests) == 5
    assert "repeated work without progress" not in turn.returned["final"]


async def test_one_interruption_then_actions_without_a_look_are_the_models_own_repeats(monkeypatch, turn_db):
    turn = await walk(monkeypatch, turn_db, [BUSY, NOLOOK, NOLOOK, NOLOOK], extra=("What is blocked.",))
    assert turn.returned["stop_reason"] == "task_no_progress" and TOLD not in turn.returned["final"]


async def test_three_actions_in_one_reply_after_one_interruption_do_not_end_the_turn_as_busy(monkeypatch, turn_db):
    clicked = iter([BUSY, NOLOOK, NOLOOK])
    turn = Turn()
    reply = batch(*[("browser_click", CLICK[1], f"p{n}") for n in range(3)])
    await run_turn(turn, monkeypatch, turn_db, [reply, Reply("Done.")], tools=table("browser_click"),
                   answers={"browser_click": lambda _a: dict(next(clicked))})
    assert turn.returned["stop_reason"] != "browser_busy" and turn.returned["final"] == "Done."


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
    steps = [BUSY, LOOKED, BUSY, LOOKED, BUSY]
    clicked = iter(step for step in steps if step is not LOOKED)
    replies = [call("browser_look", {}, f"c{n}") if step is LOOKED else call(*CLICK, f"c{n}")
               for n, step in enumerate(steps)]
    turn, row = await _run_as_task(monkeypatch, turn_db, replies, tools=table("browser_click", "browser_look"),
                                   answers={"browser_click": lambda _a: dict(next(clicked)), "browser_look": LOOKED})
    assert turn.returned["stop_reason"] == "browser_busy" and row.pause_reason == "browser_busy"
    assert row.phase != "succeeded"
