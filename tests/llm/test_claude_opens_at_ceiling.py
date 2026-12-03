"""v0.1.66 (Exec's E4 cost breakdown): Claude on Anthropic's own host opens at its 16,384 ceiling.

At 8,192 a long file write was cut, and the length-cut recovery then sent the whole request again at 16,384: the
cut tool call can't be continued, so every token of the first attempt was wasted (27% of one lim7b r2 run). Claude 4
and later all write at least 32k, and on Anthropic's host the reply streams, so the opening request asks for the
ceiling and a cut is never regenerated. Other Anthropic-protocol endpoints, older or unplaced Claude ids, and every
other provider keep their budgets. Every value is synthetic.
"""
from types import SimpleNamespace

import httpx
import pytest

from arslan.llm.providers import anthropic_provider
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from server.orchestrator import model_call as mc
from server.orchestrator import model_step

_PING = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "ping"}]
_REPLY = {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 1},
          "content": [{"type": "text", "text": "ok"}]}
THIRD_PARTY = "https://api.example.test/anthropic"


def _provider(model, base_url="", sent=None):
    def handler(request):
        if sent is not None:
            import json
            sent.append(json.loads(request.content))
        return httpx.Response(200, json=_REPLY)
    return AnthropicProvider(model=model, api_key="k", base_url=base_url, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("model", ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-4-5", "claude-opus-4-8",
                                   "claude-sonnet-4-20250514", "claude-fable-5-2", "us.anthropic.claude-sonnet-5-5"])
async def test_claude_4_and_later_on_anthropics_host_opens_at_the_ceiling(model):
    sent: list = []
    p = _provider(model, sent=sent)
    assert p.max_tokens == p.output_ceiling == 16_384
    await p.chat(list(_PING))
    assert sent[-1]["max_tokens"] == 16_384


@pytest.mark.parametrize("model, base_url", [
    ("claude-sonnet-5-5", THIRD_PARTY),               # another Anthropic-protocol endpoint: its limits are unknown
    ("claude-3-7-sonnet-20250219", ""),               # before Claude 4
    ("claude-3-5-haiku-20241022", ""),                # its maximum output is 8,192
    ("claude-x", ""),                                 # an id that can't be placed
    ("kimi-k2", ""),                                  # not Claude
])
def test_every_other_endpoint_or_model_keeps_its_opening_budget(model, base_url):
    p = _provider(model, base_url)
    assert (p.max_tokens, p.output_ceiling) == (8_192, 16_384)


def test_a_listed_first_party_proxy_counts_as_anthropics_host(monkeypatch):
    monkeypatch.setattr(anthropic_provider, "_FIRST_PARTY_HOSTS", frozenset({"127.0.0.1:8901"}))
    assert _provider("claude-sonnet-5-5", "http://127.0.0.1:8901/c/bench").max_tokens == 16_384
    assert _provider("claude-sonnet-5-5", "http://127.0.0.1:8902/c/bench").max_tokens == 8_192


async def _recover(provider):
    """A write cut at the opening budget: what the length-cut recovery sends again."""
    resent = []

    async def request(extra=None, max_tokens=None):
        resent.append(max_tokens)
        return SimpleNamespace(finish_reason="stop", tool_calls=[], content="done")

    cut = SimpleNamespace(finish_reason="length", content="",
                          tool_calls=[{"id": "c1", "name": "write_file", "arguments": '{"path": "report.html", "co'}])
    out = await model_step._recover_truncation(SimpleNamespace(_provider=provider), cut, request, mc.TurnRecovery(),
                                               remaining=lambda: 60.0)
    return out, resent


async def test_a_cut_write_on_anthropics_host_is_not_regenerated():
    out, resent = await _recover(_provider("claude-sonnet-5-5"))
    assert resent == [] and out.finish_reason == "length"     # the caller handles a cut call, as after a raise


async def test_a_cut_write_elsewhere_is_still_raised_once():
    out, resent = await _recover(_provider("claude-sonnet-5-5", THIRD_PARTY))
    assert resent == [16_384] and out.finish_reason == "stop"
