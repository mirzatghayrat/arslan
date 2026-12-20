"""A model with no known price: one server answer says so, and the model pickers show a line from it."""
from arslan.llm import prices


def test_the_one_answer_for_unknown_priced_and_local_models():
    assert prices.is_unpriced("mystery-model-9", "custom") is True
    assert prices.is_unpriced("claude-sonnet-5", "anthropic") is False
    assert prices.is_unpriced("qwen2.5:0.5b", "ollama") is False        # local is free, not unpriced
    assert prices.is_unpriced("deepseek-r1", "dashscope") is True       # hosted: no price row
    assert prices.is_unpriced("", "custom") is False and prices.is_unpriced(None) is False


async def test_the_pickers_ask_the_server(client):
    async def ask(provider, model):
        r = await client.get("/api/v1/settings/model-unpriced", params={"provider": provider, "model": model})
        assert r.status_code == 200, r.text
        return r.json()["unpriced"]
    assert await ask("custom", "mystery-model-9") is True
    assert await ask("anthropic", "claude-sonnet-5") is False
    assert await ask("ollama", "mystery-model-9") is False
