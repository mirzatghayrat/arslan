"""Section 7 of docs/specs/2026-12-23-voice.md: words he says while a card waits are no answer to it. Typed ones are
(0.1.61 §A4: a No, with the message as its note)."""
import pytest

from server.services import approvals, run_registry, turn_journal
from tests.server.conftest import build_ws_client
from tests.server.test_run_command_confirm_flow import (
    _collect_until,
    _enable_shell,
    _stub_run_command_executor,
    _stub_tool_loop_adapter,
)


@pytest.fixture(autouse=True)
def _clean():
    def clear():
        for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders):
            d.clear()
        turn_journal._active.clear()
        approvals._reset_for_tests()
    clear()
    yield
    clear()


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal):
    return build_ws_client(portal, tmp_path, monkeypatch, db_name="spoken_card.db")


@pytest.fixture
def shell(app_client, monkeypatch):
    monkeypatch.setattr(approvals, "TIMEOUT_S", 10)             # what is left waiting fails in seconds
    _enable_shell(app_client, policy="ask_all")
    _stub_tool_loop_adapter(monkeypatch, "git", ["status"])
    return _stub_run_command_executor(monkeypatch)


def _asked(ws, content, came_in):
    ws.receive_json()                                           # history
    ws.send_json({"type": "user_message", "content": "check the repo", "came_in": "spoken"})
    card = _collect_until(ws, "propose_run_command")[-1]
    ws.send_json({"type": "user_message", "content": content, "came_in": came_in})
    return card


@pytest.mark.parametrize("words", ["yes, go ahead", "no", "what does it do?"])
def test_what_he_says_leaves_the_card_and_his_click_runs_it_once(app_client, shell, words):
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        card = _asked(ws, words, "spoken")
        assert _collect_until(ws, "queued")[-1] == {"type": "queued"}
        assert card["call_id"] in approvals.known_ids()
        ws.send_json({"type": "confirm_run_command", "call_id": card["call_id"]})
        frames = _collect_until(ws, "stream_end")
        assert [f["ok"] for f in frames if f.get("type") == "tool_result"] == [True]
        assert {"type": "dequeued", "inserted": True} in frames          # and the turn reads what he said
    assert len(shell.calls) == 1


@pytest.mark.parametrize("came_in", ["typed", "pasted", None])
def test_a_typed_message_still_answers_it_no(app_client, shell, came_in):
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        _asked(ws, "no, the other repo", came_in)
        frames = _collect_until(ws, "stream_end")
        assert [f["ok"] for f in frames if f.get("type") == "tool_result"] == [False]
        _collect_until(ws, "stream_end")                                 # its own turn
    assert shell.calls == []
