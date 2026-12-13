"""v0.1.66 (Exec's bench): on one organization the native request, carrying newer options (betas), got 403 `forbidden`
("Request not allowed"), while the same turn's legacy request, with no betas, was answered. Before this, the 403 read as
an auth failure and every native Claude request failed.

- param_heal drops every beta and its field at once and sends again. Answered, that is one strike: the rest of that
  turn sends no betas, the next turn tries them once more, and a second strike in another turn is learned for the
  endpoint (model and key) and told (the audit: one stray 403, a route or region blip, costs only its turn). Only
  strikes in a row: a request answered while carrying the betas (or natively) clears the strike before it.
- Refused even without them, a native request is sent once more as the legacy one, with the same second strike.
- Never for an error inside a stream (the request was accepted), a 401, a 403 of another type, or a 403 the legacy
  request gets too: that stays the failure it was, said with the model's name and the provider's own words.
- One note per model and per thing refused, saying what was seen, not a guessed cause.

Synthetic requests only: a MockTransport stands in for the API; nothing leaves this machine.
"""
from __future__ import annotations

import json

import httpx
import pytest

from arslan.llm import param_heal
from server import config
from server.orchestrator import model_step, tool_loop

MODEL = "claude-sonnet-5-5"
FORBIDDEN = {"type": "error", "error": {"type": "forbidden", "message": "Request not allowed"}}
PERMISSION = {"type": "error", "error": {"type": "permission_error", "message": "Not allowed for this organization"}}
AUTH = {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}
OTHER_403 = {"type": "error", "error": {"type": "invalid_request_error", "message": "Request not allowed"}}
DONE = {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5},
        "content": [{"type": "text", "text": "Done."}]}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    param_heal.forget()
    model_step._REFUSES_NATIVE.clear()
    model_step._NATIVE_STRIKES.clear()
    model_step._TOLD_BASIC.clear()
    model_step._UNTOLD.clear()
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)
    from server.services import runtime_messages

    async def english():
        return "en"
    monkeypatch.setattr(runtime_messages, "selected_locale", english)
    yield
    param_heal.forget()
    model_step._REFUSES_NATIVE.clear()
    model_step._NATIVE_STRIKES.clear()
    model_step._TOLD_BASIC.clear()
    model_step._UNTOLD.clear()


def _native(body: dict) -> bool:
    """The native request marks the system's last block for the cache; the legacy one doesn't (K3)."""
    system = body.get("system")
    return isinstance(system, list) and any("cache_control" in block for block in system)


class _FreshTurn:
    legacy = False


def _trims(adapter) -> bool:
    """What #1112's limits key on (`model_step._server_trims` at a turn's start): False is today's limits."""
    return model_step._server_trims(adapter, _FreshTurn())


def _betas(sent: dict) -> list[str]:
    return [b for b in (sent["headers"].get("anthropic-beta") or "").split(",") if b]


class _Api:
    """Answers each request by `rule(body, headers)`: an error body with its status, or None for Done."""

    def __init__(self, rule):
        self.rule, self.sent = rule, []

    def __call__(self, request):
        body = json.loads(request.content)
        self.sent.append({"body": body, "headers": dict(request.headers)})
        refused = self.rule(body, request.headers)
        if refused is not None:
            status, error = refused
            return httpx.Response(status, json=error)
        return httpx.Response(200, json=DONE)


def _adapter(api: _Api, key: str = "k"):
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    adapter = LLMAdapter("anthropic", MODEL)
    adapter._provider = AnthropicProvider(MODEL, api_key=key, transport=httpx.MockTransport(api))
    return adapter


async def _turn(adapter) -> tuple[dict, list[str]]:
    notes: list[str] = []

    async def resolve():
        return []
    result = await tool_loop.run_native(
        system="S", user_content="hello", history=[], resolve_tools=resolve, adapter_override=adapter,
        emit=lambda e: notes.append(e["text"]) if e.get("type") == "note" else None, on_chunk=lambda c: None)
    return result, notes


def _refuses_betas(error=FORBIDDEN):
    return lambda body, headers: (403, error) if headers.get("anthropic-beta") else None


NOTE = ("Anthropic refused requests carrying newer options (keeping the model's reasoning across steps, clearing old "
        "tool results on Anthropic's side, progress updates between steps; HTTP 403) and answered without them, so "
        "Arslan is using its basic mode with this model: old tool results aren't cleared on Anthropic's side, so the "
        "standard limits apply. The cause can be the account or the network route.")


@pytest.mark.parametrize("error", [FORBIDDEN, PERMISSION], ids=["forbidden", "permission_error"])
async def test_a_403_on_the_betas_is_answered_without_them_and_learned_on_a_second_turn(error):
    """Exec's sequence: the request with betas 403, the same without them 200; learned only when a second turn sees it."""
    api = _Api(_refuses_betas(error))
    adapter = _adapter(api)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done."
    first, second = api.sent[0], api.sent[1]
    assert set(_betas(first)) == {"thinking-binding-controls-2026-08-01", "context-management-2025-06-27",
                                  "thinking-display-updates-2026-08-18"}
    assert _betas(second) == [] and "context_management" not in second["body"]
    assert "block_binding" not in json.dumps(second["body"]) and "display" not in json.dumps(second["body"])
    assert _native(second["body"])                    # only the betas went: still the native request
    assert notes == [] and _trims(adapter)            # one strike: nothing learned, nothing said
    result, notes = await _turn(adapter)              # the next turn tries them once more: the second strike
    assert len(api.sent) == 4 and _betas(api.sent[2]) and _betas(api.sent[3]) == []
    assert notes == [NOTE]
    before = len(api.sent)
    result, notes = await _turn(adapter)              # learned: no 403 round trip, no betas, no note again
    assert result["final"] == "Done." and len(api.sent) == before + 1 and _betas(api.sent[-1]) == []
    assert notes == []
    assert not adapter._provider.trims_context_server_side() and not _trims(adapter)    # #1112: today's limits


def _forbidden_error(request=None) -> httpx.HTTPStatusError:
    request = request or httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return httpx.HTTPStatusError("403", request=request, response=httpx.Response(403, json=FORBIDDEN, request=request))


async def test_after_one_strike_the_rest_of_the_turn_sends_no_betas_and_the_next_turn_tries_again():
    sent: list[dict] = []

    async def attempt(payload):
        sent.append(json.loads(json.dumps(payload)))
        if payload.get("_betas"):
            raise _forbidden_error()
        return DONE

    def payload():
        return {"_betas": ["context-management-2025-06-27"], "context_management": {"edits": []}, "model": MODEL}
    first_run = param_heal.Run()
    first_turn = param_heal.TURN.set(first_run)
    try:
        await param_heal.send("fp", payload(), attempt)
        assert param_heal.refused("fp", "context_management")     # for the rest of this turn (#1112's limits too)
        await param_heal.send("fp", payload(), attempt)          # a later step of the same turn
    finally:
        first_run.end()
        param_heal.TURN.reset(first_turn)
    assert [bool(p.get("_betas")) for p in sent] == [True, False, False]
    assert param_heal.take_notice("fp") == [] and not param_heal.refused("fp", "context_management")
    second_run = param_heal.Run()
    second_turn = param_heal.TURN.set(second_run)
    try:
        await param_heal.send("fp", payload(), attempt)
    finally:
        second_run.end()
        param_heal.TURN.reset(second_turn)
    assert [bool(p.get("_betas")) for p in sent[3:]] == [True, False]
    assert param_heal.refused("fp", "context_management") and param_heal.take_notice("fp") == ["context_management"]


TOOL_CALL = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 10, "output_tokens": 5},
             "content": [{"type": "tool_use", "id": "toolu_01", "name": "web_search", "input": {"query": "q"}}]}


async def test_a_turn_of_several_steps_is_one_strike(monkeypatch):
    """The tool loop sets the turn (`param_heal.TURN`): the step after a strike sends no betas, and a turn of two steps
    teaches nothing on its own."""
    from server.registry import executors

    class _Search:
        async def execute(self, args):
            return {"ok": True, "external": False, "summary": "found"}
    monkeypatch.setitem(executors.EXECUTORS, "web_search", _Search())
    replies = iter([TOOL_CALL, DONE])
    sent: list[dict] = []

    def api(request):
        sent.append(dict(request.headers))
        if request.headers.get("anthropic-beta"):
            return httpx.Response(403, json=FORBIDDEN)
        return httpx.Response(200, json=next(replies))
    adapter = _adapter(api)

    async def resolve():
        return [{"key": "web_search", "description": "Search the web"}]
    result = await tool_loop.run_native(system="S", user_content="look", history=[], resolve_tools=resolve,
                                        adapter_override=adapter, emit=lambda e: None, on_chunk=lambda c: None)
    assert result["final"] == "Done."
    assert [bool(h.get("anthropic-beta")) for h in sent] == [True, False, False]
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")


async def test_refused_natively_even_without_betas_it_goes_legacy_and_two_turns_make_it_stick():
    api = _Api(lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    adapter = _adapter(api)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done."
    assert [_native(s["body"]) for s in api.sent] == [True, True, False]   # with betas, without, then legacy
    assert _betas(api.sent[1]) == [] and _betas(api.sent[2]) == []
    assert notes == []
    result, notes = await _turn(adapter)
    assert [_native(s["body"]) for s in api.sent[3:]] == [True, True, False]
    assert len(notes) == 1 and "the native step format" in notes[0]
    # Refused without the betas too: never recorded as the betas' problem (the coordinator's guard).
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")
    before = len(api.sent)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done." and len(api.sent) == before + 1 and not _native(api.sent[-1]["body"])
    assert notes == [] and not _trims(adapter)


async def test_each_thing_refused_is_told_once_per_model():
    """The betas, then later the native request: two notes (the audit: a later downgrade is never silent); another
    key on the same model, refusing the same, isn't told again."""
    rule = {"now": _refuses_betas()}
    api = _Api(lambda body, headers: rule["now"](body, headers))
    adapter = _adapter(api, key="first")
    told = [note for _ in range(2) for note in (await _turn(adapter))[1]]
    assert told == [NOTE]
    rule["now"] = lambda body, headers: (403, FORBIDDEN) if _native(body) else None
    told = [note for _ in range(2) for note in (await _turn(adapter))[1]]
    assert len(told) == 1 and "the native step format" in told[0]
    other = _adapter(_Api(_refuses_betas()), key="second")
    assert [note for _ in range(2) for note in (await _turn(other))[1]] == []


async def test_a_new_key_is_tried_natively_again():
    """The memory is the endpoint's (model and key): another key's account may be entitled."""
    api = _Api(lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    first = _adapter(api, key="first")
    await _turn(first)
    await _turn(first)
    ok = _Api(lambda body, headers: None)
    result, _notes = await _turn(_adapter(ok, key="second"))
    assert result["final"] == "Done." and _native(ok.sent[0]["body"]) and _betas(ok.sent[0])


@pytest.mark.parametrize("status, error, sends", [
    (403, FORBIDDEN, 3),          # refused legacy too: with betas, without, legacy; then it's the auth failure
    (401, AUTH, 1),               # a key's refusal: never resent
    (403, OTHER_403, 1),          # a 403 that isn't a refusal of an option: as before
])
async def test_what_isnt_an_options_refusal_fails_as_before_and_nothing_is_learned(status, error, sends):
    api = _Api(lambda body, headers: (status, error))
    adapter = _adapter(api)
    with pytest.raises(Exception) as failed:
        await _turn(adapter)
    assert str(status) in str(failed.value)
    assert len(api.sent) == sends
    assert model_step._REFUSES_NATIVE == set() and model_step._NATIVE_STRIKES == {}
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")
    assert adapter._provider.trims_context_server_side() and _trims(adapter)
    from server.orchestrator import llm_errors
    shown = (await llm_errors.error_frame(failed.value))["message"]
    assert "basic mode" not in shown
    if error is FORBIDDEN:      # refused all the way down: said with the model's name, then the provider's words
        assert MODEL in shown and "identity verification" in shown, shown
        assert shown.endswith('The provider said: "Request not allowed"'), shown


async def test_a_model_the_account_cant_use_is_a_404_said_as_such():
    missing = {"type": "error", "error": {"type": "not_found_error", "message": f"model: {MODEL}"}}
    api = _Api(lambda body, headers: (404, missing))
    with pytest.raises(Exception) as failed:
        await _turn(_adapter(api))
    assert len(api.sent) == 1
    from server.orchestrator import llm_errors
    shown = (await llm_errors.error_frame(failed.value))["message"]
    assert f"has no model {MODEL} for this account (404)" in shown and f'said: "model: {MODEL}"' in shown, shown


def test_the_providers_own_words_are_capped_and_cleaned():
    from server.orchestrator import llm_errors
    body = json.dumps({"type": "error", "error": {"type": "permission_error",
                                                   "message": "Verify‮ your\nidentity​\tat \x1b[31m" + "x" * 400}})
    said = llm_errors._provider_said(f"HTTP 403\n{body}")
    assert said.startswith("Verify your identity at [31m") and said.endswith("…")
    assert len(said) == llm_errors.SAID_CAP + 1 and not any(ord(ch) < 32 or ch in "‮​" for ch in said)
    assert llm_errors._provider_said("no body at all") == ""


async def test_a_request_with_no_betas_is_never_resent_by_the_heal():
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    api = _Api(lambda body, headers: (403, FORBIDDEN))
    provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(api))
    with pytest.raises(httpx.HTTPStatusError):
        await provider.chat([{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}])
    assert len(api.sent) == 1 and _betas(api.sent[0]) == []


def test_every_beta_the_provider_sends_has_a_field_the_heal_drops():
    """A beta with no field of its own couldn't be learned refused and would be sent, and refused, on every request."""
    from arslan.llm.providers import anthropic_provider
    sent = {value for name, value in vars(anthropic_provider).items() if name.endswith("_BETA")}
    assert sent == set(param_heal._BETA_OF.values())
    assert set(param_heal._BETA_OF) <= set(param_heal._DROPPABLE)


def test_the_note_reads_in_every_language():
    from server.services import runtime_messages
    for locale in ("en", "zh", "ja", "es", "de", "fr"):
        note = runtime_messages.basic_mode_note(["context_management", "native"], locale)
        assert "Anthropic" in note and "{" not in note and "403" in note
        assert runtime_messages.render("basic_mode_native", locale) in note


# ── #1120 high review and audit ─────────────────────────────────────────────────────────────────────────────────────

def _sse(frames) -> str:
    return "".join(f"event: {kind}\ndata: {json.dumps(data)}\n\n" for kind, data in frames)


_START = ("message_start", {"type": "message_start", "message": {
    "id": "m", "type": "message", "role": "assistant", "content": [], "model": MODEL, "stop_reason": None,
    "usage": {"input_tokens": 1, "output_tokens": 0}}})
_REFUSED_FRAME = ("error", {"type": "error", "error": {"type": "permission_error", "message": "Not allowed"}})
_PARTIAL_THEN_REFUSED = _sse([
    _START,
    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0,
                             "delta": {"type": "text_delta", "text": "PARTIAL "}}),
    _REFUSED_FRAME])
_STARTED_THEN_REFUSED = _sse([_START, _REFUSED_FRAME])          # accepted, then refused before any text
# The audit's: the frame's message text itself holds the words a body would (`"type": "forbidden"`).
_STARTED_THEN_REFUSED_IN_ITS_WORDS = _sse([_START, ("error", {"type": "error", "error": {
    "type": "permission_error", "message": 'Request not allowed {"type": "forbidden"}'}})])


def _streams_then_refuses(request, body=_PARTIAL_THEN_REFUSED):
    """The reviewer's sequence: the API accepted the request (and its betas), wrote, then sent an error frame."""
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


async def test_an_error_inside_a_stream_is_never_healed_or_learned():
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    sent = []

    def api(request):
        sent.append(request)
        return _streams_then_refuses(request)
    provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(api))
    payload_betas = {"_betas": ["context-management-2025-06-27"], "context_management": {"edits": []},
                     "model": MODEL, "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]}
    with pytest.raises(httpx.HTTPStatusError) as raised:
        await param_heal.send(provider.endpoint_fingerprint(), payload_betas,
                              lambda p: provider._chat_streamed(p, None))
    assert raised.value.response.status_code == 403 and param_heal.in_stream(raised.value)
    assert len(sent) == 1
    assert not param_heal.refused(provider.endpoint_fingerprint(), "context_management")
    assert param_heal.take_notice(provider.endpoint_fingerprint()) == []


@pytest.mark.parametrize("body", [_PARTIAL_THEN_REFUSED, _STARTED_THEN_REFUSED, _STARTED_THEN_REFUSED_IN_ITS_WORDS],
                         ids=["after text", "before text", "before text, in a body's words"])
async def test_a_turn_whose_stream_is_refused_midway_doesnt_go_legacy_or_learn_anything(body):
    """Through a real turn: one request, nothing remembered, no note owed (model_step reads the mark too)."""
    sent = []

    def api(request):
        sent.append(request)
        return _streams_then_refuses(request, body)
    adapter = _adapter(api)
    try:
        await _turn(adapter)
    except Exception:  # noqa: BLE001 — the refusal may surface as the turn's error; what matters is below
        pass
    assert len(sent) == 1
    assert model_step._NATIVE_STRIKES == {} and model_step.basic_mode_owed(adapter) is None
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")


async def test_a_turn_that_fails_after_learning_still_tells_the_next_one(monkeypatch):
    """The note is marked told only once emitted: a raise after the answer (`_recover_truncation`) can't swallow it."""
    original = model_step._recover_truncation
    calls = {"n": 0}

    async def failing_on_the_second(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:                        # the turn that learns (the second strike) fails after its answer
            raise RuntimeError("after the answer")
        return await original(*args, **kwargs)
    monkeypatch.setattr(model_step, "_recover_truncation", failing_on_the_second)
    adapter = _adapter(_Api(_refuses_betas()))
    await _turn(adapter)
    with pytest.raises(RuntimeError):
        await _turn(adapter)
    _result, notes = await _turn(adapter)
    assert notes == [NOTE]


def test_a_model_with_no_id_is_told_per_endpoint():
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    keys = set()
    for key in ("one", "two"):
        adapter = LLMAdapter("anthropic", MODEL)
        adapter._provider = AnthropicProvider("", api_key=key)
        adapter.model = ""
        keys.add(model_step._note_key(adapter))
    assert len(keys) == 2 and "" not in keys


def test_the_note_names_the_calls_provider():
    from server.services import runtime_messages
    note = runtime_messages.basic_mode_note(["native"], "en", provider="openrouter")
    assert note.startswith("OpenRouter refused requests") and "OpenRouter's side" in note and "Anthropic" not in note
    assert note.endswith("The cause can be the account or the network route.")
    assert runtime_messages.basic_mode_note(["native"], "en", provider="some-gateway").startswith("some-gateway ")


# ── with #1112's limits (merged): a strike drops them for the rest of the turn, a learned refusal starts there ───────

class _BigSearch:
    async def execute(self, args):
        return {"ok": True, "external": False, "summary": "x" * 20_000 + "THE-END"}


async def _a_turn_with_a_big_result(adapter_api, monkeypatch) -> list[dict]:
    """One turn: a tool call whose result is 20,000 characters, then the answer. Every request's body, in order."""
    from server.registry import executors
    monkeypatch.setitem(executors.EXECUTORS, "web_search", _BigSearch())
    replies = iter([TOOL_CALL, DONE])
    bodies: list[dict] = []

    def api(request):
        bodies.append(json.loads(request.content))
        refused = adapter_api(request)
        return refused if refused is not None else httpx.Response(200, json=next(replies))
    adapter = _adapter(api)

    async def resolve():
        return [{"key": "web_search", "description": "Search the web"}]
    result = await tool_loop.run_native(system="S", user_content="look", history=[], resolve_tools=resolve,
                                        adapter_override=adapter, emit=lambda e: None, on_chunk=lambda c: None)
    assert result["final"] == "Done."
    return bodies


async def test_a_strike_drops_the_raised_limits_from_that_calls_results_on(monkeypatch):
    """#1112 raises a tool result's cut to 32,000 on Claude's trimming path. The betas refused in this call: that
    path is gone for the rest of the turn, so this call's own tool result is cut at today's 8,000."""
    from server.orchestrator import context_window
    bodies = await _a_turn_with_a_big_result(
        lambda request: httpx.Response(403, json=FORBIDDEN) if request.headers.get("anthropic-beta") else None,
        monkeypatch)
    carried = json.dumps(bodies[-1])
    assert "THE-END" in carried and "x" * (context_window.Limits().result_chars + 1) not in carried


async def test_without_a_refusal_the_raised_limits_hold(monkeypatch):
    bodies = await _a_turn_with_a_big_result(lambda request: None, monkeypatch)
    assert "x" * 20_000 + "THE-END" in json.dumps(bodies[-1])           # 32,000 on the trimming path: whole


async def test_a_learned_refusal_starts_the_next_turn_at_todays_limits(monkeypatch):
    """Through #1112's own reading (`memory.limits_for_adapter`, `turn_budget`), not `_server_trims` alone."""
    from server.orchestrator import context_window, memory
    adapter = _adapter(_Api(_refuses_betas()))

    async def this_adapter(**kwargs):
        return adapter
    monkeypatch.setattr(tool_loop, "_adapter_for_turn", this_adapter)
    assert memory.limits_for_adapter(adapter) == context_window.limits_for(200_000)
    assert await memory.turn_budget("c-403") == 80_000
    await _turn(adapter)                               # one strike: nothing learned, the next turn is still raised
    assert memory.limits_for_adapter(adapter) == context_window.limits_for(200_000)
    await _turn(adapter)                               # the second: learned
    assert memory.limits_for_adapter(adapter) == context_window.Limits()
    # T1: the history budget is by the window whoever trims (the in-turn bound then trims locally, by the same window)
    assert await memory.turn_budget("c-403") == 80_000
    assert context_window.current() == context_window.Limits()


# ── #1120 audit read: strikes in a row only, the provider's long words, a nested run's turn ─────────────────────────

async def test_two_stray_403s_with_answered_turns_between_them_teach_nothing():
    """The audit's run: a stray 403, clean turns that carried the betas and were answered, then another stray 403.
    An answered request that carried the betas clears the strike: only two strikes in a row are learned."""
    rule = {"now": _refuses_betas()}
    api = _Api(lambda body, headers: rule["now"](body, headers))
    adapter = _adapter(api)
    fingerprint = adapter._provider.endpoint_fingerprint()
    told = []
    for refusing in (True, False, False, True):
        rule["now"] = _refuses_betas() if refusing else (lambda body, headers: None)
        result, notes = await _turn(adapter)
        assert result["final"] == "Done."
        told += notes
    assert told == [] and _trims(adapter) and not param_heal.refused(fingerprint, "context_management")
    assert _betas(api.sent[-2]) and _betas(api.sent[-1]) == []       # the last stray: refused, then answered without
    rule["now"] = _refuses_betas()                                   # and the strike right after it is the second
    _result, notes = await _turn(adapter)
    assert notes == [NOTE] and param_heal.refused(fingerprint, "context_management")


async def test_two_stray_native_403s_with_answered_native_turns_between_them_teach_nothing():
    rule = {"refusing": True}
    api = _Api(lambda body, headers: (403, FORBIDDEN) if rule["refusing"] and _native(body) else None)
    adapter = _adapter(api)
    told = []
    for refusing in (True, False, False, True):
        rule["refusing"] = refusing
        result, notes = await _turn(adapter)
        assert result["final"] == "Done."
        told += notes
    assert told == [] and model_step._REFUSES_NATIVE == set() and _trims(adapter)
    assert [_native(s["body"]) for s in api.sent[-3:]] == [True, True, False]
    _result, notes = await _turn(adapter)                            # the strike right after it is the second
    assert len(notes) == 1 and "the native step format" in notes[0] and not _trims(adapter)


async def test_a_request_answered_without_the_betas_clears_no_strike():
    """Only an answered request that CARRIED the betas says the account takes them: one the turn's strike sent without
    them (or one that never had any) proves nothing."""
    async def answered(payload):
        return DONE

    async def refusing(payload):
        if payload.get("_betas"):
            raise _forbidden_error()
        return DONE

    def payload(betas=True):
        if not betas:
            return {"model": MODEL}
        return {"model": MODEL, "_betas": ["context-management-2025-06-27"], "context_management": {"edits": []}}

    async def turn(*requests):
        run = param_heal.Run()
        token = param_heal.TURN.set(run)
        try:
            for attempt, body in requests:
                await param_heal.send("fp", body, attempt)
        finally:
            run.end()
            param_heal.TURN.reset(token)
    await turn((refusing, payload()), (answered, payload()))    # a strike, then a step sent without the betas
    await turn((answered, payload(betas=False)))                # a turn whose request carries no beta at all
    await turn((refusing, payload()))                           # the second strike in a row
    assert param_heal.refused("fp", "context_management")


@pytest.mark.parametrize("empty", [False, True], ids=["a reply", "an empty reply"])
async def test_a_streamed_answer_with_the_betas_clears_a_stray_strike_too(empty):
    """As the turn test above, for param_heal.stream: settled at its first item, or at its end when it has none."""
    state = {"refusing": True}

    async def attempt(payload):
        if state["refusing"] and payload.get("_betas"):
            raise _forbidden_error()
        if not empty:
            yield "Done."

    async def turn(refusing):
        state["refusing"] = refusing
        run = param_heal.Run()
        token = param_heal.TURN.set(run)
        try:
            body = {"model": MODEL, "_betas": ["context-management-2025-06-27"], "context_management": {"edits": []}}
            async for _item in param_heal.stream("fp", body, attempt):
                pass
        finally:
            run.end()
            param_heal.TURN.reset(token)
    for refusing in (True, False, True):
        await turn(refusing)
    assert not param_heal.refused("fp", "context_management")
    await turn(True)
    assert param_heal.refused("fp", "context_management")


async def test_a_long_message_from_the_provider_is_shown_clipped():
    """The audit's run: a ~440-character message pushed the body past the 500-character excerpt, and the note showed
    none of it. It is read from the whole body, then cut at SAID_CAP."""
    words = "Your organization's policy does not allow this request. " * 8
    long = {"type": "error", "error": {"type": "forbidden", "message": words.strip()}}
    api = _Api(lambda body, headers: (403, long))
    with pytest.raises(Exception) as failed:
        await _turn(_adapter(api))
    from server.orchestrator import llm_errors
    shown = (await llm_errors.error_frame(failed.value))["message"]
    assert 'The provider said: "Your organization\'s policy does not allow this request.' in shown, shown
    assert shown.endswith('…"'), shown


async def test_a_run_inside_a_turn_has_its_own_turn_and_gives_the_outer_one_back():
    """A run_native started inside a turn (awaited in the same task) counts strikes as its own run, never the outer
    one's, and the outer turn's run is back when it ends. The two overlap, so their strikes are one (#1124 review): the
    outer run's strike and the nested run's teach nothing; a run after both ended is the second."""
    outer = param_heal.Run()
    token = param_heal.TURN.set(outer)
    api = _Api(_refuses_betas())
    adapter = _adapter(api)
    fingerprint = adapter._provider.endpoint_fingerprint()
    try:
        param_heal._strikes[fingerprint] = [outer]               # the outer turn already saw one strike
        _result, notes = await _turn(adapter)                    # the nested run: its own strike, at the same time
        assert param_heal.TURN.get() is outer
        assert _betas(api.sent[0])                              # it tried the betas: not the outer turn's strike
        assert notes == []
    finally:
        outer.end()
        param_heal.TURN.reset(token)
    assert not param_heal.refused(fingerprint, "context_management")      # outside both runs: nothing learned
    _result, notes = await _turn(adapter)
    assert notes == [NOTE] and param_heal.refused(fingerprint, "context_management")


# ── #1124 review: one blip seen by two runs at once is one strike ───────────────────────────────────────────────────

def _overlapping(rule, runs: int = 2):
    """An API whose first `runs` requests are held until all of them have arrived: the runs overlap for certain."""
    import asyncio
    arrived, held = [0], asyncio.Event()
    sent: list[dict] = []

    async def handler(request):
        body = json.loads(request.content)
        sent.append({"body": body, "headers": dict(request.headers)})
        arrived[0] += 1
        if arrived[0] <= runs:
            if arrived[0] == runs:
                held.set()
            await held.wait()
        refused = rule(body, request.headers)
        return httpx.Response(*refused[:1], json=refused[1]) if refused is not None else httpx.Response(200, json=DONE)
    return handler, sent


@pytest.mark.parametrize("what", ["betas", "native"])
async def test_two_runs_at_once_under_one_refusal_are_one_strike(what):
    """The audit's run: two turns on one endpoint started together under one refusal sent four requests and learned.
    A second strike counts only if its run began after the first strike's run ended: these two overlap, so nothing is
    learned and nothing said; the next run that strikes, after both ended, is the second."""
    import asyncio
    rule = _refuses_betas() if what == "betas" else (lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    handler, sent = _overlapping(rule)
    adapter = _adapter(handler)
    fingerprint = adapter._provider.endpoint_fingerprint()
    (first, first_notes), (second, second_notes) = await asyncio.gather(_turn(adapter), _turn(adapter))
    assert first["final"] == second["final"] == "Done."
    assert first_notes == second_notes == []
    assert _trims(adapter) and model_step._REFUSES_NATIVE == set()
    assert not param_heal.refused(fingerprint, "context_management")
    _result, notes = await _turn(adapter)                       # back to back with them: the second strike
    assert len(notes) == 1 and not _trims(adapter)


def _beta_payload() -> dict:
    return {"model": MODEL, "_betas": ["context-management-2025-06-27"], "context_management": {"edits": []}}


async def _refusing_attempt(payload):
    if payload.get("_betas"):
        raise _forbidden_error()
    return DONE


async def test_a_run_that_began_before_the_first_strikes_run_ended_is_not_its_second():
    """The order, exactly: the first run strikes and ends, but the second had already begun, so its strike is the same
    blip. Only a run begun after the end counts."""
    async def strike_in(run):
        token = param_heal.TURN.set(run)
        try:
            await param_heal.send("fp", _beta_payload(), _refusing_attempt)
        finally:
            param_heal.TURN.reset(token)
    first, second = param_heal.Run(), param_heal.Run()
    await strike_in(first)
    first.end()
    await strike_in(second)
    second.end()
    assert not param_heal.refused("fp", "context_management")
    third = param_heal.Run()
    await strike_in(third)
    third.end()
    assert param_heal.refused("fp", "context_management")


async def test_requests_outside_a_run_are_runs_of_their_own():
    """Outside the tool loop each request is its own run, from its send to its answer: two at once are one strike, two
    one after the other are two."""
    import asyncio
    held, arrived = asyncio.Event(), [0]

    async def held_refusal(payload):
        if payload.get("_betas"):
            arrived[0] += 1
            if arrived[0] == 2:
                held.set()
            await held.wait()
            raise _forbidden_error()
        return DONE
    await asyncio.gather(param_heal.send("fp", _beta_payload(), held_refusal),
                         param_heal.send("fp", _beta_payload(), held_refusal))
    assert not param_heal.refused("fp", "context_management")
    await param_heal.send("fp", _beta_payload(), _refusing_attempt)
    assert param_heal.refused("fp", "context_management")


async def test_a_model_call_outside_a_run_is_a_run_of_its_own():
    """model_step's native strike outside the tool loop (a caller with no `TURN`): each call is its own run, ended when
    counted, so two calls one after the other are two strikes."""
    from server.orchestrator import model_call as mc
    api = _Api(lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    adapter = _adapter(api)

    async def call():
        request = {"role": "user", "content": "hello"}
        return await tool_loop._model_call(adapter, "S", [request], request, tools=None, schemas=[], forced=False,
                                           state=mc.TurnRecovery())
    await call()
    assert model_step._REFUSES_NATIVE == set()
    await call()
    assert model_step._REFUSES_NATIVE == {adapter._provider.endpoint_fingerprint()}


@pytest.mark.parametrize("kind", ["overloaded_error", "invalid_request_error"])
async def test_a_request_accepted_with_the_betas_clears_the_strike_even_if_its_stream_then_fails(kind, monkeypatch):
    """#1124 review: on the native streamed path the reply is assembled before param_heal settles it. A request that
    carried the betas, got 200 and started its stream, was accepted with them, even if the stream then fails: the
    strike before it was a stray one, and the next stray 403 is a first strike again."""
    from server.orchestrator import model_call as mc

    async def no_wait(_seconds):
        return None
    monkeypatch.setattr(mc, "sleep", no_wait)
    failing = _sse([_START, ("error", {"type": "error", "error": {"type": kind, "message": "try again"}})])
    phase = {"now": "refuse"}

    def api(request):
        if phase["now"] == "refuse" and request.headers.get("anthropic-beta"):
            return httpx.Response(403, json=FORBIDDEN)
        if phase["now"] == "fail":
            return httpx.Response(200, text=failing, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=DONE)
    adapter = _adapter(api)
    fingerprint = adapter._provider.endpoint_fingerprint()
    await _turn(adapter)                                        # a stray 403: the first strike
    phase["now"] = "fail"
    with pytest.raises(Exception):
        await _turn(adapter)                                    # accepted with the betas, then failed in its stream
    phase["now"] = "refuse"
    _result, notes = await _turn(adapter)                       # another stray 403: a first strike again
    assert notes == [] and _trims(adapter)
    assert not param_heal.refused(fingerprint, "context_management")


@pytest.mark.parametrize("kind", ["overloaded_error", "invalid_request_error"])
async def test_a_native_request_accepted_then_failed_in_its_stream_clears_the_native_strike(kind, monkeypatch):
    """#1126 review, the native side of the test above: a native request that got 200 and started its stream was
    accepted natively, even if the stream then fails and the turn with it. The native strike before it was a stray one;
    the next stray native 403 is a first strike again, not "two in a row"."""
    from server.orchestrator import model_call as mc

    async def no_wait(_seconds):
        return None
    monkeypatch.setattr(mc, "sleep", no_wait)
    failing = _sse([_START, ("error", {"type": "error", "error": {"type": kind, "message": "try again"}})])
    phase = {"now": "refuse"}

    def api(request):
        native = _native(json.loads(request.content))
        if phase["now"] == "refuse" and native:
            return httpx.Response(403, json=FORBIDDEN)
        if phase["now"] == "fail":
            return httpx.Response(200, text=failing, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=DONE)
    adapter = _adapter(api)
    await _turn(adapter)                                        # a stray native 403: answered as legacy, strike 1
    phase["now"] = "fail"
    with pytest.raises(Exception):
        await _turn(adapter)                                    # accepted natively, then failed in its stream
    phase["now"] = "refuse"
    _result, notes = await _turn(adapter)                       # another stray native 403: a first strike again
    assert notes == [] and model_step._REFUSES_NATIVE == set() and _trims(adapter)
