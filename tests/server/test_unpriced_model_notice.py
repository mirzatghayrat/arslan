"""A model with no known price: the dollar cap can't count it, the user is told once, the other limits still hold."""
import pytest

from arslan import execution_budget as eb
from arslan.llm import prices, usage_sink
from server.orchestrator import tool_loop
from server.services import runtime_messages

USAGE = {"input_tokens": 1_000, "output_tokens": 100}


class _Adapter:
    def __init__(self, model, provider):
        self.model, self.report_provider = model, provider


@pytest.fixture(autouse=True)
def _fresh():
    tool_loop._UNPRICED_TOLD.clear()


async def _told(adapter, conversation="c1", host=True):
    frames = []
    await tool_loop._tell_unpriced(adapter, conversation, frames.append, host=host)
    return frames


def test_the_one_answer_for_unknown_priced_and_local_models():
    assert prices.is_unpriced("mystery-model-9", "custom") is True
    assert prices.is_unpriced("claude-sonnet-5", "anthropic") is False
    assert prices.is_unpriced("qwen2.5:0.5b", "ollama") is False        # local is free, not unpriced
    assert prices.is_unpriced("deepseek-r1", "dashscope") is True       # hosted: no price row
    assert prices.is_unpriced("", "custom") is False and prices.is_unpriced(None) is False


@pytest.mark.parametrize("cap", [10.0, None])                           # the dollar cap on or turned off
def test_an_unknown_model_still_stops_at_tokens_requests_and_time(cap, monkeypatch):
    def run(**limits):
        budget = eb.Budget(eb.Limits(**limits), usd_cap=cap)
        with eb.scope(budget):
            usage_sink.report(100, charged=100, usd=prices.usd_for_usage("mystery-model-9", USAGE, provider="custom"))
        assert (budget.usd, budget.unpriced_requests) == (0.0, 1)       # the receipt's spend records it
        return budget
    with pytest.raises(eb.BudgetExceeded, match="tokens"):
        run(tokens=100).model_request(10)
    steps = run(model_requests=1, tokens=1_000)
    steps.model_request(10)
    with pytest.raises(eb.BudgetExceeded, match="model_requests"):
        steps.model_request(10)
    slow = run(wall_seconds=5)
    monkeypatch.setattr(eb.time, "monotonic", lambda: slow.started + 6)
    with pytest.raises(eb.BudgetExceeded, match="wall_seconds"):
        slow.model_request(10)


async def test_the_notice_comes_for_an_unknown_model_once_per_conversation_and_model():
    adapter = _Adapter("mystery-model-9", "custom")
    first = await _told(adapter)
    assert len(first) == 1 and first[0]["type"] == "note" and "mystery-model-9" in first[0]["text"]
    assert await _told(adapter) == []                                   # the next message of the conversation
    assert len(await _told(adapter, conversation="c2")) == 1            # another conversation
    assert len(await _told(_Adapter("mystery-model-10", "custom"))) == 1   # another model in the first one
    assert await _told(adapter, conversation="c3", host=False) == []    # a delegated worker's turn


async def test_a_priced_model_and_an_ollama_model_get_no_notice():
    assert await _told(_Adapter("claude-sonnet-5", "anthropic")) == []
    assert await _told(_Adapter("qwen2.5:0.5b", "ollama")) == []


def test_the_notice_says_what_is_and_isnt_limited_in_every_language():
    en = runtime_messages.render("unpriced_model", "en", model="m-1")
    assert "no known price" in en and "usage (tokens)" in en and "requests" in en and "time" in en
    assert "doesn't work" not in en
    for locale in ("zh", "ja", "es", "de", "fr"):
        text = runtime_messages.render("unpriced_model", locale, model="m-1")
        assert "m-1" in text and text != en


async def test_the_pickers_ask_the_server(client):
    async def ask(provider, model):
        r = await client.get("/api/v1/settings/model-unpriced", params={"provider": provider, "model": model})
        assert r.status_code == 200, r.text
        return r.json()["unpriced"]
    assert await ask("custom", "mystery-model-9") is True
    assert await ask("anthropic", "claude-sonnet-5") is False
    assert await ask("ollama", "mystery-model-9") is False
