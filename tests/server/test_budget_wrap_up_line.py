"""A turn that reaches its work budget (the soft limit) says so once, in one ordinary note line among its steps, and
names the limit; the line is in the stored run, so it is there after reopening."""
import time

import pytest
from sqlalchemy import delete

from arslan import execution_budget as eb
from server.db.models import Setting
from server.services import run_process, runtime_messages
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    Reply,
    Turn,
    booted_db_fixture,
    call,
    lane,
    run_turn,
    searches,
    turn_db_fixture,
)
from tests.server.test_run_process import _recorder, _step_row

LIMITS = {"model_requests": "model requests", "tool_calls": "tool calls", "tokens": "token use", "wall_seconds": "time"}


def _line(reason):
    return {"type": "note", "text": f"Reached the work budget ({LIMITS[reason]}); finishing with what it has."}


def _lines(turn):
    return [f for f in turn.frames if f["type"] == "note" and "work budget" in f["text"]]


def _uses(turn, budget, reason):
    """Each search uses 10 of `reason`; the soft limit is 15, so the second search reaches it."""
    def used():
        if reason == "wall_seconds":
            budget.started -= 10
        elif reason != "tool_calls":
            setattr(budget, reason, getattr(budget, reason) + 10)
    turn.hooks["web_search"] = [used]


def _budget(reason):
    return eb.Budget(eb.Limits(), soft=eb.Limits(**{reason: 2 if reason == "tool_calls" else 15}))


@pytest.mark.parametrize("reason", LIMITS)
async def test_the_turn_says_once_which_limit_it_reached(monkeypatch, turn_db, reason):
    turn, budget = Turn(), _budget(reason)
    _uses(turn, budget, reason)
    # Two more steps after the one that reached it (saving is allowed while wrapping up), then the answer.
    replies = [*searches(2), call("write_file", {"path": "a.md", "content": "x"}, "w1"),
               call("edit_file", {"path": "a.md", "old": "x", "new": "y"}, "w2"), Reply("Done.")]
    await run_turn(turn, monkeypatch, turn_db, replies, budget=budget)
    assert _lines(turn) == [_line(reason)]
    ran = [kind for kind in turn.log if kind in ("ran:web_search", "ran:write_file", "frame:note")]
    assert ran == ["ran:web_search", "ran:web_search", "frame:note", "ran:write_file"]     # when it switched


async def test_a_turn_below_its_budget_says_nothing(monkeypatch, turn_db):
    turn, budget = Turn(), _budget("tokens")
    _uses(turn, budget, "tokens")
    await run_turn(turn, monkeypatch, turn_db, [*searches(1), Reply("Done.")], budget=budget)
    assert budget.tokens == 10 and _lines(turn) == []


async def test_a_second_round_on_the_same_budget_does_not_say_it_again(monkeypatch, turn_db):
    budget = _budget("tool_calls")
    first, second = Turn(), Turn()
    await run_turn(first, monkeypatch, turn_db, [*searches(2), Reply("Done.")], budget=budget)
    async with turn_db() as db:
        await db.execute(delete(Setting))                      # run_turn writes its own
        await db.commit()
    await run_turn(second, monkeypatch, turn_db, [Reply("Done again.")], budget=budget)
    assert _lines(first) == [_line("tool_calls")] and _lines(second) == []


async def test_a_worker_inside_the_turn_leaves_the_line_to_the_turn(monkeypatch, turn_db):
    turn, budget = Turn(), _budget("tool_calls")
    await run_turn(turn, monkeypatch, turn_db, [*searches(2), Reply("Done.")], budget=budget, progress_lane=lane(turn))
    assert budget.soft_reached() and _lines(turn) == []


async def test_a_turn_that_ends_for_no_progress_is_not_said_to_have_reached_its_budget(monkeypatch, turn_db):
    """The same search over and over ends the research first; the budget passed on the way out is not the reason."""
    turn, budget = Turn(), eb.Budget(eb.Limits(), soft=eb.Limits(tool_calls=5))
    same = [call("web_search", {"query": "same"}, f"s{index}") for index in range(5)]      # a new result, then 4 stalled
    await run_turn(turn, monkeypatch, turn_db, [*same, Reply("Done.")], budget=budget)
    assert "Repeated actions made no progress" in turn.added(5)
    assert budget.soft_reached() and _lines(turn) == []


@pytest.mark.parametrize("more", [[], [call("write_file", {"path": "a.md", "content": "x"}, "w1")]],
                         ids=["then the answer", "then one more step"])
async def test_the_line_is_there_after_reopening(monkeypatch, turn_db, more):
    """Also before an answer that calls no tool: there is no step for the note to ride on then."""
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, [*searches(2), *more, Reply("Done.")], budget=_budget("tool_calls"))
    steps = [_step_row(step) for step in _recorder(turn.frames)._derive_steps("Done.")]
    shown = run_process.entries(steps, raw=False)
    assert [e["text"] for e in shown if e["kind"] == "note"] == [_line("tool_calls")["text"]]
    assert [e.get("tool") for e in shown] == ["web_search", "web_search", None, *(["write_file"] if more else [])]


def test_the_line_exists_in_every_language_and_names_the_limit():
    for locale in runtime_messages.MESSAGES:
        for reason in LIMITS:
            word = runtime_messages.render(f"limit_{reason}", locale)
            assert word in runtime_messages.render("budget_wrap_up", locale, reason=word)


def test_the_budget_names_the_limit_it_reached():
    budget = eb.Budget(eb.Limits(), soft=eb.Limits(tokens=10, wall_seconds=5))
    assert budget.soft_limit_reached() is None and not budget.soft_reached()
    budget.started = time.monotonic() - 6
    assert budget.soft_limit_reached() == "wall_seconds"
    budget.tokens = 10
    assert budget.soft_limit_reached() == "tokens" and budget.soft_reached()
    assert eb.Budget().soft_limit_reached() is None            # a budget with no wrap-up point
