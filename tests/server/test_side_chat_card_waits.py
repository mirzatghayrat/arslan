"""What the server does with a card a side chat's turn waits on, when its tab goes (v0.1.69).

A side chat reads only, yet one of its tools can ask: a file in another app's private data (SBX-5b). The window closes
the tab first, with six seconds of Undo, and deletes the side chat only then. So a tab that goes must leave the card
waiting, with the time it has left, for the tab that comes back; and the delete must end it with nothing allowed.
"""
import json
import time

import pytest

from arslan.models import LLMResponse
from server.db.models import ArslanMessage, Setting
from server.orchestrator import tool_loop
from server.services import approvals, run_registry, sub_sessions, turn_journal
from tests.server.conftest import build_ws_client
from tests.server.test_run_command_confirm_flow import _collect_until

PARENT = "c-parent"
SECRET = "private words"


class _ReadsThenAnswers:
    """Asks for one file in another app's data, then answers with what came back."""

    def __init__(self, path: str):
        self.path, self.turns = path, 0

    async def chat(self, system, messages, *args, **kwargs):
        self.turns += 1
        if self.turns == 1:
            return LLMResponse(content="", usage={}, tool_calls=[{"id": "call_1", "type": "function", "function": {
                "name": "read_file", "arguments": json.dumps({"path": self.path})}}])
        return LLMResponse(content="read it" if SECRET in json.dumps(messages) else "did not read it", tool_calls=[], usage={})


def _reset():
    for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders):
        d.clear()
    turn_journal._active.clear()
    approvals._reset_for_tests()
    sub_sessions._reset_for_tests()


@pytest.fixture(autouse=True)
def _clean():
    _reset()
    yield
    _reset()


@pytest.fixture
def home(monkeypatch, tmp_path):
    """A scratch HOME, so no one's own data is read."""
    home = tmp_path / "home"
    (home / "Library/Messages").mkdir(parents=True)
    home = home.resolve()
    (home / "Library/Messages/chat.txt").write_text(SECRET)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("server.services.workspace_paths._home", lambda: home)
    return home


@pytest.fixture
def model(home, monkeypatch):
    fake = _ReadsThenAnswers(str(home / "Library/Messages/chat.txt"))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: fake)
    return fake


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal, home):
    async def seed(maker):
        async with maker() as db:
            db.add_all([ArslanMessage(conversation_id=PARENT, role="user", content="a question"),
                        ArslanMessage(conversation_id=PARENT, role="arslan", content="an answer"),
                        Setting(key="workspace_dir", value=str(home))])
            await db.commit()
    return build_ws_client(portal, tmp_path, monkeypatch, seed, db_name="side_card.db")


@pytest.fixture
def side(app_client) -> str:
    made = app_client.post(f"/api/v1/conversations/{PARENT}/side-chats", json={})
    assert made.status_code in (200, 201), made.text
    return made.json()["conversation_id"]


def _wait(predicate, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        time.sleep(0.02)


def _ask(window) -> dict:
    window.receive_json()                                           # history
    window.send_json({"type": "user_message", "content": "what does that chat say?"})
    return _collect_until(window, "propose_action")[-1]


def _pending() -> list[tuple[str, str]]:
    return [(c["call_id"], c["conversation_id"]) for c in approvals.all_pending()]


def _tab_goes(window, side) -> None:
    """The tab closes, and its socket with it. (Leaving the test client's `with` cancels the socket's whole handler,
    which no real server does, so everything after stays inside it.)"""
    window.close(1000)
    _wait(lambda: approvals.pending_cards(side) != [])


def test_a_tab_that_goes_leaves_the_card_waiting_and_the_tab_that_comes_back_gets_it(app_client, side, model):
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        assert (card["kind"], card["target"], card["options"]) == ("app_data_file", "Messages", ["once"])
        _tab_goes(window, side)
        assert _pending() == [(card["call_id"], side)]
        with app_client.websocket_connect(f"/ws/arslan/{side}") as back:
            again = _collect_until(back, "propose_action")
            assert again[0]["type"] == "history" and again[-1]["call_id"] == card["call_id"]
            assert abs(again[-1]["expires_at"] - card["expires_at"]) <= 1, "the time it has left, not a new half hour"
            back.send_json({"type": "confirm_action", "call_id": card["call_id"], "scope": "once"})
            said = _collect_until(back, "stream_end")
        assert "read it" == "".join(f.get("content") or "" for f in said if f["type"] == "stream_chunk")
        assert _pending() == []


def test_deleting_the_side_chat_ends_the_card_at_once_with_nothing_allowed(app_client, side, model):
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        _tab_goes(window, side)
        started = time.monotonic()
        gone = app_client.delete(f"/api/v1/conversations/{side}?side_chat=true")
        assert gone.status_code == 200, gone.text
        assert time.monotonic() - started < 10, "not the card's half hour"
        assert _pending() == [] and card["call_id"] not in approvals.known_ids()
        assert not run_registry.active_for(side)
        assert model.turns == 1, "nothing was read, and the model was asked nothing more"
        yes = {"type": "confirm_action", "call_id": card["call_id"], "scope": "once"}
        assert app_client.portal.call(approvals.answer, yes) is False, "a late yes allows nothing"


def test_the_card_reaches_no_window_of_the_main_chat(app_client, side, model):
    with app_client.websocket_connect(f"/ws/arslan/{PARENT}") as main:
        main.receive_json()
        with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
            card = _ask(window)
            _tab_goes(window, side)               # shared now, and still the side chat's
            main.send_json({"type": "session_ended", "conversation_id": PARENT})
            frames = _collect_until(main, "session_ended_ack")
            assert not [f for f in frames if f.get("call_id") == card["call_id"]]
            assert app_client.delete(f"/api/v1/conversations/{side}?side_chat=true").status_code == 200
