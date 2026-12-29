"""Section 7 of docs/specs/2026-12-23-voice.md: words he says while a card waits are no answer to it. Typed ones are
(0.1.61 §A4: a No, with the message as its note)."""
import pytest

from arslan.models import LLMResponse
from server.orchestrator import arslan, tool_loop
from server.registry import ssh_tools
from server.services import approvals, permissions, run_registry, turn_journal
from server.services.voice import call as calls
from server.ws import protocol
from tests.server.conftest import build_ws_client
from tests.server.test_k9b_steering import _call, _wire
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


def _every_card() -> list[dict]:
    """One of each type that can be answered at all, and one action card of each permission the tests of the card kinds know."""
    types = {f"propose_{reply.partition('_')[2]}" for reply in approvals.ANSWERS}
    kinds = approvals.ISLAND_KINDS | approvals.WINDOW_ONLY_KINDS | {"destructive", "network", "workspace_write", "command"}
    return [{"type": kind} for kind in sorted(types)] + [{"type": "propose_action", "perm_kind": kind} for kind in sorted(kinds)]


@pytest.mark.parametrize("words", ["yes, go ahead", "no", "好，允许"])
def test_words_answer_no_card_of_any_kind(app_client, shell, words):
    cards = _every_card()
    assert len(cards) > 10

    async def show():
        return [approvals.open_card("main", {**card, "call_id": f"card-{i}"}).frame["call_id"] for i, card in enumerate(cards)]
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "check the repo", "came_in": "spoken"})
        first = _collect_until(ws, "propose_run_command")[-1]["call_id"]
        shown = app_client.portal.call(show)
        ws.send_json({"type": "user_message", "content": words, "came_in": "spoken"})
        _collect_until(ws, "queued", 80)
        assert {first, *shown} <= approvals.known_ids()
        ws.send_json({"type": "cancel_run_command", "call_id": first})
        _collect_until(ws, "stream_end", 80)
        assert set(shown) <= approvals.known_ids()
    assert shell.calls == []


@pytest.mark.parametrize("answer", ["confirm_run_command", "cancel_run_command"])
def test_on_a_call_the_card_is_drawn_for_the_call_that_runs_and_the_click_is_for_that_one(app_client, shell, monkeypatch, answer):
    """The model, thinking as little as it can, asks for one command and at the usual effort for another: the first is never
    on a card, and a yes or no is to the second. Only the card with choices is said in place of being shown."""
    class Commands:
        asked = []

        def least_effort(self):
            return "minimal"

        async def chat(self, *args, effort=None, **kwargs):
            self.asked.append(effort)
            if len(self.asked) > 2:
                return LLMResponse(content="That was it. ", tool_calls=[], usage={})
            argv = ["commit", "-m", "wrong"] if effort else ["commit", "-m", "right"]
            return LLMResponse(content="", usage={}, tool_calls=[_call("run_command", {"command": "git", "argv": argv}, "same-id")])
    model = Commands()
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)
    call = app_client.portal.call(calls.begin, "main", "call-1")
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "check the repo", "came_in": "spoken", "sentence": 1})
        frames = _collect_until(ws, "propose_run_command")
        assert shell.calls == []                                         # it waits for his click, on a call as well
        ws.send_json({"type": answer, "call_id": frames[-1]["call_id"]})
        frames += _collect_until(ws, "stream_end", 80)
    app_client.portal.call(call.close)
    [card] = [f for f in frames if f["type"] == "propose_run_command"]
    assert "right" in str(card) and "wrong" not in str(frames)
    assert [c["argv"] for c in shell.calls] == ([["commit", "-m", "right"]] if answer == "confirm_run_command" else [])
    assert model.asked[:2] == ["minimal", None]


#: From the code, so that a new one is in here by itself: `permissions.decide` raises for a kind outside KINDS, and a card is
#: sent as what one of the protocol's functions makes.
TYPES = sorted(name for name in dir(protocol) if name.startswith("propose_"))
ANSWERED = {f"propose_{reply.partition('_')[2]}" for reply in approvals.ANSWERS}


def _asks_on_a_call(app_client, monkeypatch, ran, tool, args=None):
    """A call in which the model asks for `tool` until something is in `ran`, then says that that was it."""
    class Asks:
        def least_effort(self):
            return "minimal"

        async def chat(self, *args_, **kwargs):
            if ran:
                return LLMResponse(content="That was it. ", tool_calls=[], usage={})
            return LLMResponse(content="", usage={}, tool_calls=[_call(tool, args or {}, "c1")])
    fixture = _wire(monkeypatch, Asks())
    monkeypatch.setattr(approvals, "TIMEOUT_S", 10)
    return fixture, app_client.portal.call(calls.begin, "main", "call-1")


@pytest.mark.parametrize("yes", [True, False], ids=["yes", "no"])
@pytest.mark.parametrize("kind, type_", [(kind, None) for kind in sorted(permissions.KINDS)]
                         + [("app", type_) for type_ in TYPES if type_ in ANSWERED])
def test_every_card_is_shown_on_a_call_and_waits_for_the_click(app_client, monkeypatch, kind, type_, yes):
    done = []
    tool, call = _asks_on_a_call(app_client, monkeypatch, done, "fixture_wait")

    async def execute(args):
        frame = {"type": type_, "call_id": "card-1"} if type_ else None
        decision = await permissions.decide(permissions.Request(kind, "a target", "May it?", frame=frame),
                                            permissions.Context("main"))
        done.append(decision.allowed)
        return {"ok": decision.allowed, "text": "ran"}
    monkeypatch.setattr(tool, "execute", execute)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "do it", "came_in": "spoken", "sentence": 1})
        card = _collect_until(ws, type_ or "propose_action")[-1]
        assert card["perm_kind"] == kind and card["options"]
        ws.send_json({"type": "user_message", "content": "yes, go ahead", "came_in": "spoken", "sentence": 2})
        _collect_until(ws, "queued")
        assert done == [] and card["call_id"] in approvals.known_ids()
        reply = card["type"].replace("propose", "confirm" if yes else "cancel")
        ws.send_json({"type": reply, "call_id": card["call_id"]})
        _collect_until(ws, "stream_end", 80)
    app_client.portal.call(call.close)
    assert done == [yes]


def test_the_one_card_that_is_no_answer_to_the_turn_is_shown_on_a_call_and_enrols_nothing(app_client, monkeypatch):
    """A machine to enrol: its button writes over REST, and the turn doesn't wait. A new type without an answer fails here."""
    assert set(TYPES) - ANSWERED == {"propose_enroll_node"}

    asked = []

    async def prepared(args):
        asked.append(args)
        return {"ok": True, "name": "box", "host": "10.0.0.2", "user": "me", "fingerprints": ["SHA256:x"]}
    monkeypatch.setattr(ssh_tools, "prepare_enrollment", prepared)
    _, call = _asks_on_a_call(app_client, monkeypatch, asked, "enroll_node", {"host": "10.0.0.2", "user": "me", "name": "box"})

    async def tools():
        return [{"key": "enroll_node", "description": "Asks to enrol a machine."}]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(arslan, "_callable_tools", tools)
    with app_client.websocket_connect("/ws/arslan/main") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "add my box", "came_in": "spoken", "sentence": 1})
        frames = _collect_until(ws, "stream_end", 80)
    app_client.portal.call(call.close)
    assert [f["host"] for f in frames if f["type"] == "propose_enroll_node"] == ["10.0.0.2"]
    assert not any(app_client.get("/api/v1/ssh-nodes").json().values())
