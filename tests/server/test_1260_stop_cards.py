"""#1260: Stop during a turn that waits on a card must end cleanly.

Seen on the installed v0.1.66 betas: Stop while a card waited left the card on screen with its countdown
running; answering it then showed "Model error: Unknown message type" (and the error wiped the turn's steps).
The answer reached the server after the turn had ended, found no waiting card, and fell through to the
receive loop's catch-all error. Now Stop closes the turn's open cards in the window (`card_resolved`), and an
answer to a card that is no longer waiting is dropped quietly. A frame that is not a card answer at all still
gets the error.
"""
import time

import pytest

from server.services import approvals, run_registry, turn_journal
from tests.server.conftest import SOON_S, build_ws_client
from tests.server.test_run_command_confirm_flow import (
    _collect_until,
    _enable_shell,
    _stub_run_command_executor,
    _stub_tool_loop_adapter,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders):
        d.clear()
    turn_journal._active.clear()
    approvals._reset_for_tests()
    yield
    approvals._reset_for_tests()
    for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders):
        d.clear()
    turn_journal._active.clear()


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal):
    return build_ws_client(portal, tmp_path, monkeypatch, db_name="stop_cards.db")


@pytest.fixture
def shell(app_client, monkeypatch):
    _enable_shell(app_client, policy="ask_all")
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    return _stub_run_command_executor(monkeypatch)


def _wait(predicate, seconds=30.0):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        time.sleep(0.02)


def _until_ack(window) -> list[dict]:
    """Every frame up to the ack of a `session_ended` sent now: a fence that always answers."""
    window.send_json({"type": "session_ended", "conversation_id": "main"})
    return _collect_until(window, "session_ended_ack", max_frames=80)


def _stop_while_the_card_waits(app_client, window) -> tuple[dict, list[dict]]:
    window.receive_json()
    window.send_json({"type": "user_message", "content": "check the repo"})
    frames = _collect_until(window, "propose_run_command")
    run_id = next(f["run_id"] for f in frames if f.get("type") == "stream_start")
    card = frames[-1]
    assert app_client.post(f"/api/v1/runs/{run_id}/cancel").status_code == 202
    _wait(lambda: not run_registry.active_for("main"), SOON_S)
    return card, _until_ack(window)


def test_stop_closes_the_turns_open_card_in_the_window(app_client, shell):
    with app_client.websocket_connect("/ws/arslan/main") as window:
        card, after = _stop_while_the_card_waits(app_client, window)
    closed = [f for f in after if f.get("type") == "card_resolved" and f.get("call_id") == card["call_id"]]
    assert closed, "the card the stopped turn waited on is closed in the window"
    assert closed[0]["outcome"] != "expired", "a stopped card did not run out: no 'waiting for you' line"
    assert not [f for f in after if f.get("type") == "error"]
    assert card["call_id"] not in approvals.known_ids()
    assert shell.calls == []                                  # nothing ran without a yes


def test_an_answer_to_a_card_the_stopped_turn_left_is_dropped_quietly(app_client, shell):
    with app_client.websocket_connect("/ws/arslan/main") as window:
        card, _ = _stop_while_the_card_waits(app_client, window)
        for kind in ("cancel_run_command", "confirm_run_command"):
            window.send_json({"type": kind, "call_id": card["call_id"]})
            after = _until_ack(window)
            assert not [f for f in after if f.get("type") == "error"], f"{kind}: no 'Unknown message type'"
    assert shell.calls == [], "a late yes runs nothing"


def test_a_late_answer_with_no_turn_at_all_is_dropped_quietly_and_its_copy_closes(app_client):
    with app_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "confirm_action", "call_id": "gone-long-ago"})
        after = _until_ack(window)
    assert not [f for f in after if f.get("type") == "error"]
    # the window's copy, if it still shows one, closes: nothing waits on it any more
    assert {"type": "card_resolved", "call_id": "gone-long-ago", "outcome": "declined"} in after


def test_a_reply_of_another_kind_never_closes_a_card_that_still_waits(app_client, portal):
    """A shared card still waits (a background job's): a reply of the wrong kind for its id resolves nothing, and the
    window must not be told the card is closed, or its live card would vanish while the job still waits on it."""
    frame = {"type": "propose_schedule", "call_id": "job-card", "name": "n", "when": "daily", "prompt": ""}
    with app_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()

        async def open_it():
            return approvals.open_card("main", frame)
        pending = portal.call(open_it)
        window.send_json({"type": "confirm_run_command", "call_id": "job-card"})
        after = _until_ack(window)
        assert not [f for f in after if f.get("type") in ("card_resolved", "error")], after
        assert "job-card" in approvals.known_ids() and not pending.future.done()

        async def close_it():
            approvals.close_card(pending)
        portal.call(close_it)


def test_a_frame_that_is_no_card_answer_still_gets_the_error(app_client):
    with app_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "confirm_nothing_known", "call_id": "x"})
        frame = window.receive_json()
    assert frame["type"] == "error" and frame["code"] == "INVALID_INPUT"


def test_a_windows_own_card_that_runs_out_is_said_to_the_window(app_client, shell, monkeypatch):
    """The wait's clock stands still while the Mac sleeps, and the page's doesn't: only the server knows when it ends."""
    monkeypatch.setattr(approvals, "TIMEOUT_S", 0.4)
    with app_client.websocket_connect("/ws/arslan/main") as window:
        window.receive_json()
        window.send_json({"type": "user_message", "content": "check the repo"})
        card = _collect_until(window, "propose_run_command")[-1]
        assert _collect_until(window, "card_resolved")[-1] == {
            "type": "card_resolved", "call_id": card["call_id"], "outcome": "expired"}
        _wait(lambda: not run_registry.active_for("main"))
        assert [f for f in _until_ack(window) if f["type"] == "card_resolved"] == []
    assert shell.calls == []


async def test_stop_leaves_a_window_card_another_of_its_asks_still_waits_on():
    """The Stop branch of the window's copy (`_window_copy_after`): a card nothing waits on any more closes; one still
    registered because another ask of this same window waits on it stays (that ask's own end closes it)."""
    import asyncio
    from server.ws import arslan as ws_arslan
    loop = asyncio.get_running_loop()
    pending = approvals.Pending("own-card", "main", {"type": "propose_run_command", "call_id": "own-card"},
                                loop.create_future(), private=True, waiters=1)
    unanswered = {"approved": False, "remember": False, "scope": None, "note": "", "by": None}
    approvals._pending["own-card"] = pending                  # still registered: the window's other ask waits
    try:
        assert ws_arslan._window_copy_after(pending, unanswered, mine=1, typed=False, stopped=True) is None
    finally:
        approvals._pending.pop("own-card", None)
    pending.waiters = 0                                       # close_card unregistered it: nobody waits
    assert ws_arslan._window_copy_after(pending, unanswered, mine=0, typed=False, stopped=True) == "close"
    assert ws_arslan._window_copy_after(pending, unanswered, mine=0, typed=False, stopped=False) == "expired"
    for by, copy in (("mac", None), ("inbox", "close"), (approvals.UNKNOWN_SOURCE, "close")):      # answered elsewhere
        assert ws_arslan._window_copy_after(pending, {**unanswered, "by": by}, mine=0, typed=False, stopped=False) == copy
