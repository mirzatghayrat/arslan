"""Tests for the native GeminiProvider (Tier 2)."""
import json

import httpx
import pytest

from arslan.llm import output_fallback, param_heal
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.gemini_provider import GeminiProvider


def test_provider_name_and_default_base_url():
    p = GeminiProvider(model="gemini-2.0-flash", api_key="k")
    assert p.provider_name == "gemini"
    assert p.base_url == GeminiProvider.DEFAULT_BASE_URL


def test_to_contents_maps_roles_and_splits_system():
    p = GeminiProvider(model="gemini-2.0-flash")
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "yo"},
    ]
    system, contents = p._to_contents(messages)
    assert system == "SYS"
    assert contents == [
        {"role": "user", "parts": [{"text": "hi"}]},
        {"role": "model", "parts": [{"text": "yo"}]},  # assistant -> model
    ]


def test_parse_response_joins_parts():
    p = GeminiProvider(model="gemini-2.0-flash")
    data = {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": "Hello "}, {"text": "world"}]}}
        ],
        "usageMetadata": {"totalTokenCount": 7},
    }
    resp = p._parse_response(data)
    assert resp.content == "Hello world"
    assert resp.usage["totalTokenCount"] == 7


async def test_chat_sends_gemini_format():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                  "usageMetadata": {"totalTokenCount": 2}},
        )

    p = GeminiProvider(model="gemini-2.0-flash", api_key="g-key",
                       transport=httpx.MockTransport(handler))
    resp = await p.chat(
        [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}],
        temperature=0.4,
    )

    assert resp.content == "ok"
    assert ":generateContent" in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "g-key"
    assert captured["payload"]["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert captured["payload"]["contents"][0]["role"] == "user"


async def test_chat_stream_yields_text_deltas():
    sse = (
        'data: {"candidates":[{"content":{"parts":[{"text":"He"}]}}]}\n\n'
        'data: {"candidates":[{"content":{"parts":[{"text":"llo"}]}}]}\n\n'
    )

    def handler(request):
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    p = GeminiProvider(model="gemini-2.0-flash", api_key="k",
                       transport=httpx.MockTransport(handler))
    out = []
    async for piece in p.chat_stream([{"role": "user", "content": "hi"}]):
        out.append(piece)
    assert "".join(out) == "Hello"


def test_adapter_registers_gemini_provider():
    adapter = LLMAdapter("gemini", "gemini-2.0-flash", api_key="k")
    assert isinstance(adapter._provider, GeminiProvider)


def test_the_least_a_model_can_think_is_known_only_for_listed_models_on_googles_host():
    kinds = {("gemini-3.6-flash", ""): "minimal", ("gemini-3.5-flash", ""): "minimal", ("gemini-3.8-flash", ""): "low",
             ("gemini-3.1-pro-preview", ""): "low", ("gemini-2.5-flash", ""): None, ("gemini-9-new", ""): None,
             ("gemini-3.6-flash", "https://proxy.example.com/v1beta"): None}
    for (model, base), expected in kinds.items():
        adapter = LLMAdapter("gemini", model, api_key="k", base_url=base or None)
        assert adapter.least_effort() == expected, (model, base)
        assert adapter.lowers_effort() is False          # so a cut request is repeated as before (repeat_change)
    assert LLMAdapter("anthropic", "claude-opus-5-5", api_key="k").least_effort() is None


def _thinking(refusals=()):
    """An adapter whose endpoint answers with each of `refusals` (a 400) first, and the thinking each request asked for."""
    asked, left = [], list(refusals)

    def handler(request):
        asked.append(json.loads(request.content)["generationConfig"].get("thinkingConfig"))
        if left:
            return httpx.Response(400, json={"error": {"code": 400, "message": left.pop(0), "status": "INVALID_ARGUMENT"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})
    adapter = LLMAdapter("gemini", "gemini-3.6-flash", api_key="k")
    adapter._provider = GeminiProvider("gemini-3.6-flash", api_key="k", transport=httpx.MockTransport(handler))
    return adapter, asked


async def test_only_a_request_that_asks_for_the_least_carries_a_level():
    adapter, asked = _thinking()
    sent = output_fallback.track()
    await adapter.chat("S", "hi", effort="minimal")
    assert sent["effort"] == "minimal"                   # in the turn's receipt, as it went out
    await adapter.chat_trajectory("S", [{"role": "user", "content": "hi"}], effort="minimal")
    await adapter.chat("S", "hi")
    await adapter.chat("S", "hi", effort="low")          # the level of a repeat on another provider: not sent here
    assert asked == [{"thinkingLevel": "minimal"}, {"thinkingLevel": "minimal"}, None, None]


@pytest.mark.parametrize("said", ["Thinking level MINIMAL is not supported for this model.",
                                  "Invalid value at 'generation_config.thinking_config.thinking_level'"])
async def test_a_level_the_model_refuses_costs_one_resend_and_is_not_sent_again(said):
    param_heal.forget()
    try:
        adapter, asked = _thinking([said])
        assert (await adapter.chat("S", "hi", effort="minimal")).content == "ok"
        await adapter.chat("S", "hi", effort="minimal")
        assert asked == [{"thinkingLevel": "minimal"}, None, None]
    finally:
        param_heal.forget()


async def test_another_refusal_keeps_the_level_and_is_raised():
    adapter, asked = _thinking(["Request contains an invalid argument."])
    with pytest.raises(httpx.HTTPStatusError):
        await adapter.chat("S", "hi", effort="minimal")
    assert asked == [{"thinkingLevel": "minimal"}]
