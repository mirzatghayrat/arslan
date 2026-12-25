"""What the server does with a card a side chat's turn waits on, when its tab goes (v0.1.69).

A side chat reads only, yet one of its tools can ask: a file in another app's private data (SBX-5b). The window closes
the tab first, with six seconds of Undo, and deletes the side chat only then. So a tab that goes must leave the card
waiting, with the time it has left, for the tab that comes back; and the delete must end it with nothing allowed.
"""
import asyncio
import json
import time

import pytest
from sqlalchemy import select

from arslan.models import LLMResponse
from server.db.models import ApprovalEvent, ArslanMessage, PermissionGrant, PermissionRule, Setting
from server.orchestrator import tool_loop
from server.services import approvals, run_registry, side_chats, sub_sessions, turn_journal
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
def kept() -> dict:
    """The database's session maker, for reading what an answer left behind."""
    return {}


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal, home, kept):
    async def seed(maker):
        async with maker() as db:
            db.add_all([ArslanMessage(conversation_id=PARENT, role="user", content="a question"),
                        ArslanMessage(conversation_id=PARENT, role="arslan", content="an answer"),
                        Setting(key="workspace_dir", value=str(home))])
            await db.commit()
        kept["maker"] = maker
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


def _allowed(app_client, kept) -> list:
    """Every yes on record: standing rules, grants of a chat or a turn, and answered asks that were allowed."""
    async def read():
        async with kept["maker"]() as db:
            stored = [*(await db.execute(select(PermissionRule))).scalars(), *(await db.execute(select(PermissionGrant))).scalars()]
            events = (await db.execute(select(ApprovalEvent))).scalars()
            return stored + [e for e in events if e.decision == "allow"]
    return app_client.portal.call(read)


def _tab_goes(window, side) -> None:
    """The tab closes, and its socket with it. (Leaving the test client's `with` cancels the socket's whole handler,
    which no real server does, so everything after stays inside it.)"""
    window.close(1000)
    _wait(lambda: approvals.pending_cards(side) != [])


def test_a_tab_that_goes_leaves_the_card_waiting_and_the_tab_that_comes_back_gets_it(app_client, side, model, kept):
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
        assert [e.kind for e in _allowed(app_client, kept)] == ["app_data"], "for this once: no rule and no grant"


def test_deleting_the_side_chat_ends_the_card_at_once_with_nothing_allowed(app_client, side, model, kept):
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
        assert _allowed(app_client, kept) == []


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


def test_a_window_that_connects_while_it_waits_gets_only_its_own_conversation_s_card(app_client, side, model):
    other = app_client.post(f"/api/v1/conversations/{PARENT}/side-chats", json={}).json()["conversation_id"]
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        _tab_goes(window, side)
        for conversation, gets in ((PARENT, []), (other, []), (side, [card["call_id"]])):
            with app_client.websocket_connect(f"/ws/arslan/{conversation}") as late:
                late.send_json({"type": "session_ended", "conversation_id": conversation})
                frames = _collect_until(late, "session_ended_ack")
                assert [f["call_id"] for f in frames if f["type"] == "propose_action"] == gets, conversation
                late.close(1000)
        assert app_client.delete(f"/api/v1/conversations/{side}?side_chat=true").status_code == 200


def test_a_yes_from_the_phone_does_nothing(app_client, side, model, kept):
    """Another app's private data is for the Mac's own window; the phone can only say no."""
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        yes = {"type": "confirm_action", "call_id": card["call_id"], "scope": "once", "source": "phone"}
        for conversation in (side, PARENT):
            with app_client.websocket_connect(f"/ws/arslan/{conversation}") as phone:
                phone.send_json(yes)
                phone.send_json({"type": "session_ended", "conversation_id": conversation})
                _collect_until(phone, "session_ended_ack")
                assert _pending() == [(card["call_id"], side)], conversation
                phone.close(1000)
        assert model.turns == 1 and _allowed(app_client, kept) == []
        window.send_json({"type": "confirm_action", "call_id": card["call_id"], "scope": "once"})
        said = _collect_until(window, "stream_end")
        assert "read it" == "".join(f.get("content") or "" for f in said if f["type"] == "stream_chunk")


def test_the_island_can_only_decline_it_and_that_closes_the_tab_s_card(app_client, side, model, kept):
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        row, = approvals.all_pending()
        assert (row["conversation_id"], row["island_ok"]) == (side, False)
        url = f"/api/v1/approvals/{card['call_id']}/answer"
        assert app_client.post(url, json={"approve": True, "source": "island"}).status_code == 403
        assert _pending() == [(card["call_id"], side)], "a refused yes leaves it waiting"
        assert app_client.post(url, json={"approve": False, "source": "island"}).status_code == 200
        frames = _collect_until(window, "stream_end")
        closed, = [f for f in frames if f["type"] == "card_resolved"]
        assert (closed["call_id"], closed["outcome"]) == (card["call_id"], "declined")
        assert "did not read it" == "".join(f.get("content") or "" for f in frames if f["type"] == "stream_chunk")
        assert _allowed(app_client, kept) == []


def test_an_answer_in_the_tab_takes_it_off_the_island(app_client, side, model):
    with app_client.websocket_connect(f"/ws/arslan/{side}") as window:
        card = _ask(window)
        window.send_json({"type": "confirm_action", "call_id": card["call_id"], "scope": "once"})
        _collect_until(window, "stream_end")
        assert approvals.all_pending() == []
        late = app_client.post(f"/api/v1/approvals/{card['call_id']}/answer", json={"approve": False, "source": "island"})
        assert late.status_code == 404


QUOTE = "> From the side chat: the total is 42\n\nPut that in the report."


class _ParentStillAtWork(_ReadsThenAnswers):
    """The parent's turn, known by the quote, is held in its model call until `go`; the side chat's turn asks as before."""

    def __init__(self, path: str):
        super().__init__(path)
        self.at_work = self.go = False

    async def chat(self, system, messages, *args, **kwargs):
        if "the total is 42" not in json.dumps(messages):
            return await super().chat(system, messages, *args, **kwargs)
        self.at_work = True
        while not self.go:
            await asyncio.sleep(0.02)
        return LLMResponse(content="it is in the report", usage={}, tool_calls=[])


def test_deleting_the_side_chat_leaves_its_main_chat_s_turn_alone(app_client, home, kept, monkeypatch, side):
    """The turn holds a reply brought back from the side chat being deleted, and goes on to its end."""
    model = _ParentStillAtWork(str(home / "Library/Messages/chat.txt"))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)

    with app_client.websocket_connect(f"/ws/arslan/{side}") as window, app_client.websocket_connect(f"/ws/arslan/{PARENT}") as main:
        card = _ask(window)
        main.receive_json()
        main.send_json({"type": "user_message", "content": QUOTE, "from_side_chat": side})
        _wait(lambda: model.at_work)
        working = run_registry.active_for(PARENT)
        assert working and run_registry.active_for(side)
        _tab_goes(window, side)
        assert app_client.delete(f"/api/v1/conversations/{side}?side_chat=true").status_code == 200
        assert _pending() == [] and card["call_id"] not in approvals.known_ids() and not run_registry.active_for(side)
        assert run_registry.active_for(PARENT) == working, "the same turn, still at work"
        model.go = True
        frames = _collect_until(main, "stream_end")
        assert "it is in the report" == "".join(f.get("content") or "" for f in frames if f["type"] == "stream_chunk")
        assert not [f for f in frames if f["type"] in ("run_cancelled", "error")]

    async def said():
        async with kept["maker"]() as db:
            return [(m.role, m.source) for m in (await db.execute(select(ArslanMessage).where(
                ArslanMessage.conversation_id == PARENT).order_by(ArslanMessage.id))).scalars()][-2:]
    assert app_client.portal.call(said) == [("user", side_chats.BACK_SOURCE), ("arslan", None)]
