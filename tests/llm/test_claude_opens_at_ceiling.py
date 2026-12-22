"""A streamed Claude request on Anthropic's own host opens at the model's documented maximum output (v0.1.66: 16,384).

At 8,192 a long file write was cut, and the length-cut recovery then sent the whole request again at 16,384: the
cut tool call can't be continued, so every token of the first attempt was wasted (27% of one lim7b r2 run). The
turn's own steps (`chat_trajectory`) stream there, under the idle watchdog, so they ask for all the model
can write and a cut is never regenerated. A non-streamed request (`LLMAdapter.chat`: the helper roles and the legacy-protocol rollback)
keeps 8,192: it waits for its first byte under httpx's 300 s timeout, and a long reply at 16,384 could outrun it.
Other Anthropic-protocol endpoints, older or unplaced Claude ids, non-Claude models on a listed proxy, and every other
provider keep their budgets. Every value is synthetic.
"""
import json
from types import SimpleNamespace

import httpx
import pytest

from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers import anthropic_provider
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from server.orchestrator import model_call as mc
from server.orchestrator import model_step

_PING = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "ping"}]
_REPLY = {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
          "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1},
          "content": [{"type": "text", "text": "ok"}]}
THIRD_PARTY = "https://api.example.test/anthropic"
PROXY = "http://127.0.0.1:8901/c/bench"


def _sse():
    def event(kind, **body):
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **body})}\n\n"
    start = {**_REPLY, "content": [], "stop_reason": None}
    return "".join([event("message_start", message=start),
                    event("content_block_start", index=0, content_block={"type": "text", "text": ""}),
                    event("content_block_delta", index=0, delta={"type": "text_delta", "text": "ok"}),
                    event("content_block_stop", index=0),
                    event("message_delta", delta={"stop_reason": "end_turn", "stop_sequence": None},
                          usage={"output_tokens": 1}),
                    event("message_stop")]).encode()


def _provider(model, base_url="", sent=None):
    def handler(request):
        body = json.loads(request.content)
        if sent is not None:
            sent.append(body)
        if body.get("stream"):
            return httpx.Response(200, content=_sse(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_REPLY)
    return AnthropicProvider(model=model, api_key="k", base_url=base_url, transport=httpx.MockTransport(handler))


async def _caps(provider, sent):
    """What a non-streamed request and a streamed one declare."""
    await provider.chat(list(_PING))
    await provider.chat(list(_PING), stream=True)
    return [body["max_tokens"] for body in sent]


@pytest.mark.parametrize("model, cap", [
    ("claude-sonnet-5-5", 128_000), ("claude-opus-5-5", 128_000), ("claude-opus-4-8", 128_000),
    ("claude-fable-5-2", 128_000), ("claude-mythos-5-2", 128_000), ("claude-haiku-5-5", 128_000),
    ("claude-opus-5-6", 128_000), ("claude-sonnet-5-6", 128_000),
    ("us.anthropic.claude-sonnet-5-5", 128_000),
    ("claude-haiku-4-5", 64_000), ("claude-haiku-4-5-20251001", 64_000), ("claude-sonnet-4-5-20250929", 64_000),
    ("claude-opus-5-9", 32_768),                      # newer than the table: as an unknown model elsewhere
    ("claude-sonnet-4-20250514", 16_384), ("claude-opus-4-1-20250805", 16_384),      # retired: as before
])
async def test_a_streamed_request_on_anthropics_host_opens_at_the_documented_maximum(model, cap):
    sent: list = []
    p = _provider(model, sent=sent)
    assert (p.max_tokens, p.streamed_max_tokens, p.output_ceiling) == (8_192, cap, 16_384)
    assert await _caps(p, sent) == [8_192, cap]


def test_every_claude_model_arslan_lists_has_a_documented_cap():
    from arslan.llm import output_budget, prices
    from arslan.llm.catalog import models_for
    listed = {m for m in [*models_for("anthropic"), *prices.PRICES] if m.startswith("claude-")}
    assert len(listed) > 5 and listed <= set(output_budget.CLAUDE_MAX_OUTPUT), listed


async def test_an_explicit_max_tokens_is_sent_as_given():
    sent: list = []
    await _provider("claude-opus-5-5", sent=sent).chat(list(_PING), stream=True, max_tokens=5_000)
    assert sent[-1]["max_tokens"] == 5_000


def _refusing(replies, sent, model="claude-opus-5-5"):
    """Answers with each of `replies` in turn, then normally."""
    def handler(request):
        sent.append(json.loads(request.content))
        return replies.pop(0) if replies else httpx.Response(200, content=_sse(),
                                                             headers={"content-type": "text/event-stream"})
    return AnthropicProvider(model=model, api_key="k", transport=httpx.MockTransport(handler))


_REFUSAL = {"type": "error", "error": {"type": "invalid_request_error", "message":
            "max_tokens: 128000 > 64000, which is the maximum allowed number of output tokens for this model"}}


async def test_a_refused_cap_is_sent_once_more_at_8192_and_remembered():
    sent: list = []
    p = _refusing([httpx.Response(400, json=_REFUSAL)], sent)
    assert (await p.chat(list(_PING), stream=True)).content == "ok"
    await p.chat(list(_PING), stream=True)
    assert [body["max_tokens"] for body in sent] == [128_000, 8_192, 8_192]


async def test_an_error_inside_a_started_reply_is_never_sent_again_as_a_refused_cap():
    started = _sse().split(b"event: content_block_stop")[0]
    broken = started + f"event: error\ndata: {json.dumps(_REFUSAL)}\n\n".encode()
    sent: list = []
    text: list = []
    p = _refusing([httpx.Response(200, content=broken, headers={"content-type": "text/event-stream"})], sent)
    with pytest.raises(httpx.HTTPStatusError):
        await p.chat(list(_PING), stream=True, on_text=text.append)
    assert len(sent) == 1 and text == ["ok"]


async def test_a_long_silent_write_kept_alive_by_pings_outlasts_the_idle_limit(monkeypatch):
    """A large tool argument may arrive only when it is complete; pings in between keep the watchdog quiet, and
    there is no total limit: 20 pings a minute apart."""
    from arslan.llm import anthropic_stream, stream_assembly
    clock = {"t": 0.0}
    monkeypatch.setattr(stream_assembly, "monotonic", lambda: clock["t"])
    frames = _sse().decode().split("\n\n")

    class Slow:
        request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

        async def aiter_lines(self):
            for frame in [frames[0], *['data: {"type": "ping"}'] * 20, *frames[1:]]:
                clock["t"] += 60.0
                for line in frame.splitlines():
                    yield line
    assert (await anthropic_stream.assemble(Slow()))["content"][0]["text"] == "ok"
    assert clock["t"] > stream_assembly.IDLE_S * 10


async def test_a_non_streamed_helper_request_keeps_8192_on_anthropics_host():
    """LLMAdapter.chat (router, compaction, synthesis, vision, the legacy rollback) never streams."""
    sent: list = []
    adapter = LLMAdapter("anthropic", "claude-opus-5-5", api_key="k")
    adapter._provider = _provider("claude-opus-5-5", sent=sent)
    await adapter.chat("S", "hi")
    assert [body["max_tokens"] for body in sent] == [8_192] and "stream" not in sent[0]


async def test_the_turns_streamed_step_opens_at_the_documented_maximum_through_the_adapter():
    sent: list = []
    adapter = LLMAdapter("anthropic", "claude-opus-5-5", api_key="k")
    adapter._provider = _provider("claude-opus-5-5", sent=sent)
    await adapter.chat_trajectory("S", [{"role": "user", "content": "write the report"}])
    assert sent[0].get("stream") is True and sent[0]["max_tokens"] == 128_000


@pytest.mark.parametrize("model, base_url", [
    ("claude-sonnet-5-5", THIRD_PARTY),               # another Anthropic-protocol endpoint: its limits are unknown
    ("claude-3-7-sonnet-20250219", ""),               # before Claude 4
    ("claude-3-5-haiku-20241022", ""),                # its maximum output is 8,192
    ("claude-x", ""),                                 # an id that can't be placed
    ("kimi-k2", ""),                                  # not Claude
])
async def test_every_other_endpoint_or_model_keeps_its_opening_budget(model, base_url):
    sent: list = []
    p = _provider(model, base_url, sent)
    assert (p.max_tokens, p.streamed_max_tokens, p.output_ceiling) == (8_192, 8_192, 16_384)
    await p.chat(list(_PING), stream=True)
    assert sent[-1]["max_tokens"] == 8_192


@pytest.mark.parametrize("model, streamed", [("claude-sonnet-5-5", 128_000), ("kimi-k2", 8_192),
                                             ("glm-4.6", 8_192)])
def test_a_listed_first_party_proxy_counts_as_anthropics_host_for_claude_only(monkeypatch, model, streamed):
    monkeypatch.setattr(anthropic_provider, "_FIRST_PARTY_HOSTS", frozenset({"127.0.0.1:8901"}))
    assert _provider(model, PROXY).streamed_max_tokens == streamed
    assert _provider(model, "http://127.0.0.1:8902/c/bench").streamed_max_tokens == 8_192


async def _recover(provider, streamed):
    """A write cut at the opening budget: what the length-cut recovery sends again."""
    resent = []

    async def request(extra=None, max_tokens=None):
        resent.append(max_tokens)
        return SimpleNamespace(finish_reason="stop", tool_calls=[], content="done")

    cut = SimpleNamespace(finish_reason="length", content="",
                          tool_calls=[{"id": "c1", "name": "write_file", "arguments": '{"path": "report.html", "co'}])
    out = await model_step._recover_truncation(SimpleNamespace(_provider=provider), cut, request, mc.TurnRecovery(),
                                               lambda: 60.0, streamed=streamed)
    return out, resent


async def test_a_cut_streamed_write_on_anthropics_host_is_not_regenerated():
    out, resent = await _recover(_provider("claude-sonnet-5-5"), streamed=True)
    assert resent == [] and out.finish_reason == "length"     # the caller handles a cut call, as after a raise


@pytest.mark.parametrize("base_url, streamed", [("", False), (THIRD_PARTY, True), (THIRD_PARTY, False)])
async def test_a_cut_request_that_opened_at_8192_is_still_raised_once(base_url, streamed):
    out, resent = await _recover(_provider("claude-sonnet-5-5", base_url), streamed=streamed)
    assert resent == [16_384] and out.finish_reason == "stop"


async def test_a_bounded_critiques_short_cap_is_kept_when_streamed():
    from arslan.llm.request_policy import CRITIQUE_MAX_OUTPUT_TOKENS, bounded_critique
    sent: list = []
    p = _provider("claude-haiku-4-5", sent=sent)       # thinks only when asked: the short cap applies
    token = bounded_critique.set(True)
    try:
        await p.chat(list(_PING), stream=True)
    finally:
        bounded_critique.reset(token)
    assert sent[-1]["max_tokens"] == CRITIQUE_MAX_OUTPUT_TOKENS
