"""v0.1.66 (Exec's bench): an Anthropic organization not entitled to one of the native request's betas answers it
403 `forbidden` ("Request not allowed"), while the same turn's legacy request, with no betas, is answered. Before this,
the 403 read as an auth failure and every native Claude request failed.

- param_heal drops every beta and its field at once and sends again; answered, that is remembered for the endpoint
  (model and key), so later requests carry none, and the turn's limits fall back to today's (#1112: no server-side
  trimming).
- Refused even without them, a native request is sent once more as the legacy one; answered, later turns start legacy.
- A 403 the legacy request gets too, a 401, or a 403 of another type stays the failure it was, and nothing is learned.
- The user gets one note naming what was refused.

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


@pytest.mark.parametrize("error", [FORBIDDEN, PERMISSION], ids=["forbidden", "permission_error"])
async def test_a_403_on_the_betas_is_answered_without_them_and_remembered(error):
    """Exec's sequence: the request with betas 403, the same without them 200."""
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
    assert notes == ["Your Anthropic account refused some newer request options (keeping the model's reasoning "
                     "across steps, clearing old tool results on Anthropic's side, progress updates between steps), "
                     "so Arslan is using its basic mode with this model: old tool results aren't cleared on "
                     "Anthropic's side, so the standard limits apply."]
    # The next turn: no 403 round trip, no betas, no note again; and #1112's limits are today's (no server trimming).
    before = len(api.sent)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done." and len(api.sent) == before + 1 and _betas(api.sent[-1]) == []
    assert notes == []
    assert not adapter._provider.trims_context_server_side()
    assert not _trims(adapter)


async def test_refused_natively_even_without_betas_it_goes_legacy_and_later_turns_start_there():
    api = _Api(lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    adapter = _adapter(api)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done."
    assert [_native(s["body"]) for s in api.sent] == [True, True, False]   # with betas, without, then legacy
    assert _betas(api.sent[1]) == [] and _betas(api.sent[2]) == []
    assert len(notes) == 1 and "the native step format" in notes[0]
    # Refused without the betas too: that is not recorded as the betas' problem (the coordinator's guard).
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")
    before = len(api.sent)
    result, notes = await _turn(adapter)
    assert result["final"] == "Done." and len(api.sent) == before + 1 and not _native(api.sent[-1]["body"])
    assert notes == []
    assert not _trims(adapter)


async def test_the_note_is_said_once_per_model_this_process():
    """Another key on the same model learns it again (its own endpoint), but the user isn't told twice."""
    _result, first = await _turn(_adapter(_Api(_refuses_betas()), key="first"))
    _result, second = await _turn(_adapter(_Api(_refuses_betas()), key="second"))
    assert len(first) == 1 and second == []


async def test_a_new_key_is_tried_natively_again():
    """The memory is the endpoint's (model and key): another key's account may be entitled."""
    api = _Api(lambda body, headers: (403, FORBIDDEN) if _native(body) else None)
    await _turn(_adapter(api, key="first"))
    ok = _Api(lambda body, headers: None)
    result, _notes = await _turn(_adapter(ok, key="second"))
    assert result["final"] == "Done." and _native(ok.sent[0]["body"]) and _betas(ok.sent[0])


@pytest.mark.parametrize("status, error, sends", [
    (403, FORBIDDEN, 3),          # refused legacy too: with betas, without, legacy; then it's the auth failure
    (401, AUTH, 1),               # a key's refusal: never resent
    (403, OTHER_403, 1),          # a 403 that isn't an account's refusal of an option: as before
])
async def test_what_isnt_an_options_refusal_fails_as_before_and_nothing_is_learned(status, error, sends):
    api = _Api(lambda body, headers: (status, error))
    adapter = _adapter(api)
    with pytest.raises(Exception) as failed:
        await _turn(adapter)
    assert str(status) in str(failed.value)
    assert len(api.sent) == sends
    assert model_step._REFUSES_NATIVE == set()
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")
    assert adapter._provider.trims_context_server_side() and _trims(adapter)
    from server.orchestrator import llm_errors
    shown = (await llm_errors.error_frame(failed.value))["message"]
    assert "basic mode" not in shown
    if error is FORBIDDEN:      # refused all the way down: model access, said with the model's name
        assert MODEL in shown and "may not have access to this model" in shown, shown


async def test_a_request_with_no_betas_is_never_resent_by_the_heal():
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    api = _Api(lambda body, headers: (403, FORBIDDEN))
    provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(api))
    with pytest.raises(httpx.HTTPStatusError):
        await provider.chat([{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}])
    assert len(api.sent) == 1 and _betas(api.sent[0]) == []


def test_the_note_reads_in_every_language():
    from server.services import runtime_messages
    for locale in ("en", "zh", "ja", "es", "de", "fr"):
        note = runtime_messages.basic_mode_note(["context_management", "native"], locale)
        assert "Anthropic" in note and "{" not in note
        assert runtime_messages.render("basic_mode_native", locale) in note


# ── #1120 high review ────────────────────────────────────────────────────────────────────────────────────────────────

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


@pytest.mark.parametrize("body", [_PARTIAL_THEN_REFUSED, _STARTED_THEN_REFUSED], ids=["after text", "before text"])
async def test_a_turn_whose_stream_is_refused_midway_doesnt_go_legacy_or_learn_anything(body):
    """Through a real turn: one request, nothing remembered, no note owed (model_step reads the mark too: before any
    text is shown, nothing else stops the turn from going legacy)."""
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
    assert model_step._REFUSES_NATIVE == set() and model_step.basic_mode_owed(adapter) is None
    assert not param_heal.refused(adapter._provider.endpoint_fingerprint(), "context_management")


async def test_a_turn_that_fails_after_learning_still_tells_the_next_one(monkeypatch):
    """The note is marked told only once emitted: a raise after the answer (`_recover_truncation`) can't swallow it."""
    original = model_step._recover_truncation
    failures = iter([RuntimeError("after the answer")])

    async def once_failing(*args, **kwargs):
        error = next(failures, None)
        if error is not None:
            raise error
        return await original(*args, **kwargs)
    monkeypatch.setattr(model_step, "_recover_truncation", once_failing)
    adapter = _adapter(_Api(_refuses_betas()))
    with pytest.raises(RuntimeError):
        await _turn(adapter)
    _result, notes = await _turn(adapter)
    assert len(notes) == 1 and "basic mode" in notes[0]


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
    assert note.startswith("Your OpenRouter account") and "OpenRouter's side" in note and "Anthropic" not in note
    assert "Your some-gateway account" in runtime_messages.basic_mode_note(["native"], "en", provider="some-gateway")
