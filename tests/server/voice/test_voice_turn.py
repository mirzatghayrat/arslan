"""A call over a real turn: the socket, the tool loop and a scripted model (no sound, no Google)."""
import json
import time

import pytest

from arslan.models import LLMResponse
from server.orchestrator import arslan, tool_loop
from server.services import run_registry, steering, turn_journal
from server.services.voice import call as calls
from tests.server.conftest import build_ws_client
from tests.server.test_k9b_steering import STEER, _call, _wire
from tests.server.test_run_command_confirm_flow import _collect_until
from tests.server.voice.test_voice_call import hung_up

CHAT = "voice-turn"


@pytest.fixture
def app_client(tmp_path, monkeypatch, portal):
    yield build_ws_client(portal, tmp_path, monkeypatch, db_name="voice.db")
    for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders,
              turn_journal._active, steering._open, steering._taken):
        d.clear()


class Model:
    def __init__(self):
        self.inputs = []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7, **kwargs):
        self.inputs.append(json.dumps([*(history or []), {"role": "user", "content": user}], ensure_ascii=False, default=str))
        if len(self.inputs) == 1:
            return LLMResponse(content="Let me look at that. ", usage={}, tool_calls=[_call("fixture_wait", {"tag": "a"}, "c1")])
        return LLMResponse(content="Here is the answer. ", tool_calls=[], usage={})


def drained(call, speeches: int = 1) -> list[dict]:
    """What there is once so many speeches have ended; each sentence reads the settings first."""
    out, until = [], time.monotonic() + 10
    while sum(c["c"] == "end" for c in list(call.out._queue)) < speeches:
        assert time.monotonic() < until, "no speech came to its end"
        time.sleep(0.01)
    while not call.out.empty():
        out.append(call.out.get_nowait())
    return out


def test_the_model_knows_of_the_call_and_of_the_stop_and_only_then_speaks_again(app_client, monkeypatch):
    model = Model()
    tool = _wire(monkeypatch, model)
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        assert tool.started.wait(5)
        spoken = drained(call)
        app_client.portal.call(call.heard, {"t": "stopped", "n": 1, "s": 1, "dropped": 1, "by": "voice"})
        ws.send_json({"type": "user_message", "content": STEER})
        _collect_until(ws, "queued")
        tool.release.set()
        _collect_until(ws, "stream_end")
    after = drained(call)
    app_client.portal.call(call.close)
    assert calls.CALL_NOTE in model.inputs[0] and "Let me look at that." not in model.inputs[0]
    assert "Reply language for this turn: English. " in model.inputs[0]          # the call's, not what his two words look like
    assert "stopped your spoken reply" in model.inputs[1] and "Let me look at that." in model.inputs[1]
    assert [(c["c"], c["n"], c.get("text")) for c in spoken] == [("say", 1, "Let me look at that."), ("end", 1, None)]
    assert [(c["c"], c["n"], c.get("text")) for c in after] == [("say", 2, "Here is the answer."), ("end", 2, None)]


def test_a_step_is_asked_only_when_what_was_written_before_it_is_through(app_client, monkeypatch):
    asked, step, caught_up = [], calls.Call.step, calls.Call.caught_up

    async def waited(call):
        await caught_up(call)
        asked.append("caught up")
    monkeypatch.setattr(calls.Call, "caught_up", waited)
    monkeypatch.setattr(calls.Call, "step", lambda call, run: asked.append("step") or step(call, run))
    tool = _wire(monkeypatch, Model())
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        assert tool.started.wait(5)
        tool.release.set()
        _collect_until(ws, "stream_end")
    app_client.portal.call(call.close)
    assert asked == ["caught up", "step"] * 2


def _graded(effect):
    async def effect_of(name, args):
        return effect
    return effect_of


class Thinker(Model):
    """Says how little it can think, as Gemini does; `asked` is the effort of each request."""
    def __init__(self):
        super().__init__()
        self.asked = []

    def least_effort(self):
        return "minimal"

    async def chat(self, *args, effort=None, **kwargs):
        self.asked.append(effort)
        return await super().chat(*args, **kwargs)


@pytest.mark.parametrize("on_a_call", [True, False])
def test_only_a_turn_of_a_call_asks_the_model_to_think_less(app_client, monkeypatch, on_a_call):
    from server.services import task_service
    monkeypatch.setattr(task_service, "effect_of", _graded("read"))
    model = Thinker()
    _wire(monkeypatch, model).release.set()
    call = app_client.portal.call(calls.begin, CHAT, "call-1") if on_a_call else None
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        _collect_until(ws, "stream_end")
    if call:
        app_client.portal.call(call.close)
    assert model.asked == (["minimal"] * 2 if on_a_call else [None] * 2)


async def test_a_repeat_in_a_call_changes_what_it_says_and_keeps_the_rest():
    from server.orchestrator.model_call import TurnRecovery
    from server.orchestrator.model_step import _model_call

    async def sent(change, spoken=True):
        seen = {}

        class Adapter(Thinker):
            async def chat(self, *args, **kwargs):
                seen.update(kwargs)
                return LLMResponse(content="ok", tool_calls=[], usage={})
        state, ask = TurnRecovery(next_change=change), {"role": "user", "content": "hi"}
        await _model_call(Adapter(), "S", [ask], ask, tools=None, schemas=None, forced=False, state=state, spoken=spoken)
        return {k: seen.get(k) for k in ("effort", "max_tokens")}
    assert await sent({"max_tokens": 9}) == {"effort": "minimal", "max_tokens": 9}
    assert await sent({"effort": "low"}) == {"effort": "low", "max_tokens": None}
    assert await sent({}, spoken=False) == {"effort": None, "max_tokens": None}


@pytest.mark.parametrize("provider, model", [("gemini", "gemini-3.6-flash"), ("anthropic", "claude-opus-5-5"),
                                             ("openai", "gpt-5.6-terra")])
async def test_a_request_outside_a_call_is_what_it_was(monkeypatch, provider, model):
    """To each provider, as it leaves the Mac: nobody asks what the least thinking is, and nothing about it is in the body.
    On a call Gemini's differs by that one entry, and Claude's and OpenAI's by nothing."""
    import httpx

    from arslan.llm.adapter import LLMAdapter
    from server.orchestrator.model_call import TurnRecovery
    from server.orchestrator.model_step import _model_call

    async def body(spoken):
        sent = []

        def endpoint(request):
            sent.append(json.loads(request.content))
            return httpx.Response(401, json={"error": {"message": "no"}})
        adapter = LLMAdapter(provider, model, api_key="k")
        adapter._provider._transport = httpx.MockTransport(endpoint)
        ask = {"role": "user", "content": "hi"}
        with monkeypatch.context() as patch, pytest.raises(Exception, match="401|no"):
            if not spoken:
                patch.setattr(LLMAdapter, "least_effort", lambda self: pytest.fail("asked outside a call"))
            await _model_call(adapter, "S", [ask], ask, tools=None, schemas=None, forced=False, state=TurnRecovery(),
                              **({"spoken": True} if spoken else {}))
        return sent[0]
    on_a_call, outside = await body(True), await body(False)
    if provider == "gemini":
        assert on_a_call["generationConfig"].pop("thinkingConfig") == {"thinkingLevel": "minimal"}
        assert set(outside["generationConfig"]) == {"temperature", "maxOutputTokens"}
    assert on_a_call == outside


def test_the_note_of_a_call_says_where_a_secret_goes():
    assert "A password, key or code they have to see goes in a code block" in calls.CALL_NOTE


def test_without_a_call_the_model_is_told_nothing_of_one(app_client, monkeypatch):
    model = Model()
    _wire(monkeypatch, model).release.set()
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        _collect_until(ws, "stream_end")
    assert len(model.inputs) == 2 and "voice call" not in "".join(model.inputs)


def test_a_long_text_before_the_work_is_spoken_once(app_client, monkeypatch):
    """It goes out live, comes back as the step's note, and is folded away when the answer begins."""
    long = "Let me look at that, and then at the other one. " * 6

    class Streams(Model):
        def native_trajectory(self):
            return True

        async def chat_trajectory(self, system, messages, on_text=None, **_):
            reply = await self.chat(system, messages)
            reply.content = long if reply.tool_calls else reply.content
            for at in range(0, len(reply.content), 29):
                on_text(reply.content[at:at + 29])
            return reply

    _wire(monkeypatch, Streams()).release.set()
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    call.free = 1000                                            # as if he had heard them all
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        frames = _collect_until(ws, "stream_end")
    said = [(c["n"], c.get("text")) for c in drained(call, 2)]
    app_client.portal.call(call.close)
    assert any(f["type"] == "stream_restart" for f in frames)    # it did go out live
    assert said == [(1, long.split(".")[0] + ".")] * 6 + [(1, None), (2, "Here is the answer."), (2, None)]


@pytest.mark.parametrize("whose,told", [({"steerable": True}, 2), ({}, 0), ({"steerable": True, "steer_key": "job-1"}, 0)])
async def test_only_the_conversations_own_turn_is_part_of_the_call(wdb, monkeypatch, whose, told):
    """A background job in the same conversation, one with a goal too, is not told of the call and says nothing in it."""
    model = Model()
    tool = _wire(monkeypatch, model)
    tool.release.set()
    call = await calls.begin(CHAT, "call-1")
    await tool_loop.run_native(system="S", user_content="two waits", history=[], emit=lambda e: None, on_chunk=lambda c: None,
                               resolve_tools=lambda: _table(), adapter_override=model, conversation_id=CHAT,
                               log_events=False, **whose)
    assert sum(calls.CALL_NOTE in text for text in model.inputs) == told and len(model.inputs) == 2
    assert bool(call.i) == bool(told)
    await hung_up(call)


async def _table():
    return [{"key": "fixture_wait", "description": "Waits for the test."}]


def test_words_of_a_call_are_stored_as_spoken_and_as_his_own(app_client, monkeypatch):
    """`source` stays empty, as for a typed message: anything in it would stop his words from teaching anything."""
    from sqlalchemy import select

    from server.db.models import ArslanMessage
    _wire(monkeypatch, Model()).release.set()
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "book the later train", "came_in": "spoken"})
        _collect_until(ws, "stream_end")

    async def row():
        async with app_client.db_maker() as db:
            return (await db.execute(select(ArslanMessage).where(ArslanMessage.role == "user"))).scalars().one()
    kept = app_client.portal.call(row)
    assert (kept.content, kept.came_in, kept.pasted_at, kept.source or None) == ("book the later train", "spoken", None, None)


class Chooses(Model):
    """Puts a question with choices on a card, though it was not offered one the second time."""
    def __init__(self, first):
        super().__init__()
        self.first, self.offered = first, []

    async def chat(self, *args, tools=None, **kwargs):
        self.offered.append({t["function"]["name"] for t in tools or []})
        if len(self.offered) == 1:
            return LLMResponse(content="", usage={}, tool_calls=[_call("ask_user_choice", self.first, "c1")])
        return LLMResponse(content="The red one or the blue one? ", tool_calls=[], usage={})


@pytest.mark.parametrize("on_a_call", [True, False])
def test_no_turn_of_a_call_ends_waiting_with_nothing_said(app_client, monkeypatch, on_a_call):
    model = Chooses({"question": "Which one?", "options": [{"label": "red"}, {"label": "blue"}]})
    _wire(monkeypatch, model)

    async def tools():
        return [{"key": key, "description": "For the test."} for key in ("fixture_wait", "ask_user_choice")]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    call = app_client.portal.call(calls.begin, CHAT, "call-1") if on_a_call else None
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "get me one of the two"})
        frames = _collect_until(ws, "stream_end" if on_a_call else "clarify_options")
    assert ("ask_user_choice" in model.offered[0]) is not on_a_call
    assert any(f["type"] == "clarify_options" for f in frames) is not on_a_call
    if call:
        spoken = drained(call)
        app_client.portal.call(call.close)
        assert [c.get("text") for c in spoken if c["c"] == "say"] == ["The red one or the blue one?"]


class Changes(Thinker):
    """Asks for a tool that changes something: at least effort for the wrong thing, at the usual effort for the right one."""
    async def chat(self, *args, effort=None, **kwargs):
        self.asked.append(effort)
        if len(self.asked) <= 2:
            tag = "wrong" if effort else "right"
            return LLMResponse(content="Let me do that now. ", usage={}, tool_calls=[_call("fixture_wait", {"tag": tag}, tag)])
        return LLMResponse(content="Here is the answer. ", tool_calls=[], usage={})


@pytest.mark.parametrize("effect, asked, ran", [
    ("external_write", ["minimal", None, "minimal"], ["right"]),
    ("local_write", ["minimal", None, "minimal"], ["right"]),
    ("read", ["minimal", "minimal", "minimal"], ["wrong", "wrong"]),
])
def test_what_changes_something_is_asked_again_at_the_usual_effort_and_runs_once(app_client, monkeypatch, effect, asked, ran):
    from server.services import task_service
    model = Changes()
    tool = _wire(monkeypatch, model)
    tool.release.set()

    monkeypatch.setattr(task_service, "effect_of", _graded(effect))
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        _collect_until(ws, "stream_end")
    app_client.portal.call(call.close)
    assert model.asked == asked and tool.ran == ran


@pytest.mark.parametrize("look", ["read", RuntimeError("the database is busy")])
def test_one_call_that_may_change_something_is_enough_to_ask_again(app_client, monkeypatch, look):
    """A read in front of it makes no difference, and a call that cannot be judged counts as a change."""
    from server.services import task_service
    first = ["look", "change"] if look == "read" else ["look"]

    class Several(Thinker):
        async def chat(self, *args, effort=None, **kwargs):
            self.asked.append(effort)
            tags = (first, ["right"], [])[min(len(self.asked), 3) - 1]
            return LLMResponse(content="" if tags else "Here is the answer. ", usage={},
                               tool_calls=[_call("fixture_wait", {"tag": tag}, tag) for tag in tags])

    async def effect_of(name, args):
        if args.get("tag") != "look":
            return "external_write"
        if look != "read":
            raise look
        return look
    model = Several()
    tool = _wire(monkeypatch, model)
    tool.release.set()
    monkeypatch.setattr(task_service, "effect_of", effect_of)
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        _collect_until(ws, "stream_end")
    app_client.portal.call(call.close)
    assert model.asked == ["minimal", None, "minimal"] and tool.ran == ["right"]


def test_what_he_heard_before_the_second_asking_stays_in_the_window(app_client, monkeypatch):
    from server.services import task_service
    heard = "I am clearing the old folder now, it takes a moment. "

    class Streams(Thinker):
        def native_trajectory(self):
            return True

        async def chat_trajectory(self, system, messages, on_text=None, effort=None, **_):
            self.asked.append(effort)
            text = heard if len(self.asked) == 1 else "Better not. "
            for at in range(0, len(text), 9):
                on_text(text[at:at + 9])
            return LLMResponse(content=text, usage={},
                               tool_calls=[_call("fixture_wait", {"tag": "first"}, "c1")] if text == heard else [])
    model = Streams()
    tool = _wire(monkeypatch, model)
    tool.release.set()
    monkeypatch.setattr(task_service, "effect_of", _graded("external_write"))
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        frames = _collect_until(ws, "stream_end")
    app_client.portal.call(call.close)
    assert [f["text"] for f in frames if f["type"] == "note"] == [heard.strip()] and tool.ran == []


@pytest.mark.parametrize("second", ["another", "none", "fails"])
def test_the_first_call_never_runs_whatever_the_second_asking_gives(app_client, monkeypatch, second):
    """Only what the second one asks for can run: here another tool, nothing at all, or no answer."""
    from server.services import task_service

    class Second(Thinker):
        async def chat(self, *args, effort=None, **kwargs):
            self.asked.append(effort)
            if len(self.asked) == 1:
                return LLMResponse(content="Let me do that now. ", usage={}, tool_calls=[_call("fixture_wait", {"tag": "first"}, "c1")])
            if len(self.asked) == 2 and second == "fails":
                raise ValueError("no answer")
            if len(self.asked) == 2 and second == "another":
                return LLMResponse(content="", usage={}, tool_calls=[_call("fixture_other", {"tag": "second"}, "c2")])
            return LLMResponse(content="Better not. ", tool_calls=[], usage={})
    model = Second()
    tool = _wire(monkeypatch, model)
    tool.release.set()
    other = type(tool)()
    other.release.set()

    async def tools():
        return [{"key": key, "description": "For the test."} for key in ("fixture_wait", "fixture_other")]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(arslan, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop.EXECUTORS, "fixture_other", other)
    monkeypatch.setattr(task_service, "effect_of", _graded("external_write"))
    call = app_client.portal.call(calls.begin, CHAT, "call-1")
    with app_client.websocket_connect(f"/ws/arslan/{CHAT}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": "two waits"})
        frames, ends = [], ("stream_end", "error")
        while not frames or frames[-1]["type"] not in ends:
            frames.append(ws.receive_json())
    app_client.portal.call(call.close)
    assert tool.ran == [] and other.ran == (["second"] if second == "another" else [])
    assert model.asked[:2] == ["minimal", None]
    assert "first" not in json.dumps([f for f in frames if f["type"].startswith("tool")])
