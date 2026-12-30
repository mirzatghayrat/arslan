"""The history budget follows the model's context window (K2).

The window comes from a static table of model families, never from the model catalog cache: the
chat path does not read ModelCatalogCache (its docstring's rule; ⓪Plan, 2026-10-20).
"""
import pytest

from server.orchestrator import context_window as cw


@pytest.mark.parametrize("model,window", [
    ("deepseek-chat", 128_000), ("deepseek-reasoner", 128_000),
    ("claude-opus-5-6", 1_000_000), ("claude-sonnet-5-6", 1_000_000),
    ("claude-opus-5-5", 1_000_000), ("claude-sonnet-5-5", 1_000_000), ("claude-fable-5-2", 1_000_000),
    ("claude-mythos-5-2", 1_000_000), ("claude-haiku-5-5", 1_000_000), ("claude-opus-4-6", 1_000_000),
    ("claude-opus-4-5", 200_000), ("claude-sonnet-4-5", 200_000), ("claude-haiku-4-5", 200_000),
    ("claude-3-7-sonnet", 200_000), ("claude-next-9", 200_000),       # not in the table: the old, small guess
    ("gpt-4o-mini", 128_000), ("gpt-4.1", 1_047_576), ("gemini-2.5-pro", 1_048_576),
])
def test_a_known_family_gets_its_window_from_the_table(model, window):
    assert cw.window_for(model) == (window, "table")


def test_an_unknown_model_gets_the_conservative_default():
    assert cw.window_for("some-new-model-7b") == (cw.DEFAULT_WINDOW, "default")
    assert cw.window_for(None) == (cw.DEFAULT_WINDOW, "default")


def test_matching_ignores_case_and_provider_prefixes():
    assert cw.window_for("deepseek/DeepSeek-Chat") == (128_000, "table")


def test_a_small_local_model_gets_a_small_budget_but_never_less_than_today():
    window, source = cw.window_for("llama3.1:8b", provider="ollama")
    assert source == "local" and window <= 8192
    assert cw.FLOOR <= cw.history_budget(window) < cw.history_budget(cw.DEFAULT_WINDOW)
    assert cw.history_budget(2048) == cw.FLOOR


def test_a_big_window_is_capped():
    assert cw.history_budget(1_048_576) == cw.CAP


def test_a_middle_window_gets_its_fraction():
    assert cw.history_budget(32_000) == int(32_000 * cw.FRACTION)
    assert cw.FLOOR < cw.history_budget(32_000) < cw.CAP


def test_the_default_window_is_a_cloud_models_and_the_cap_bounds_cost():
    assert cw.DEFAULT_WINDOW == 128_000
    assert cw.history_budget(cw.DEFAULT_WINDOW) == 51_200 < cw.history_budget(1_048_576) == cw.CAP


class _Adapter:
    """v0.1.66 (7): a provider that clears old tool results itself (Claude's native path), where the history budget's
    48k cap applies; one that doesn't keeps 24k (test_limits_scale_with_model)."""
    def __init__(self, model):
        self.model = model
        self.native_trajectory = lambda: True
        self._provider = type("P", (), {"trims_context_server_side": staticmethod(lambda: True)})()


async def test_the_turn_budget_follows_the_turns_model(execution_db, monkeypatch):
    from server.orchestrator import memory, tool_loop
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _Adapter("claude-sonnet-5-5"))
    big = await memory.turn_budget("c")
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _Adapter("some-unknown-model"))
    small = await memory.turn_budget("c")
    assert big == cw.history_budget(200_000) > small == cw.history_budget(cw.DEFAULT_WINDOW)


async def test_the_run_records_where_the_window_came_from(execution_db, monkeypatch):
    from arslan.execution_budget import Budget, scope
    from server.orchestrator import memory, tool_loop
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)
    for model, source, window in (("deepseek-chat", "table", 128_000), ("mystery", "default", cw.DEFAULT_WINDOW)):
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda model=model: _Adapter(model))
        budget = Budget()
        with scope(budget):
            await memory.turn_budget("c")
        assert budget.snapshot()["history"] == {"window": window, "source": source,
                                                "budget": cw.history_budget(window)}


async def test_the_fixed_budget_fallback_wins(execution_db, monkeypatch):
    # Kept for v0.1.63 as the way back to the old fixed budget; deleted in v0.1.64 (card).
    from arslan.execution_budget import Budget, scope
    from server.orchestrator import memory, tool_loop
    monkeypatch.setenv("ARSLAN_WORKING_TOKEN_BUDGET", "1234")
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _Adapter("claude-sonnet-5-5"))
    budget = Budget()
    with scope(budget):
        assert await memory.turn_budget("c") == 1234
    assert budget.snapshot()["history"]["source"] == "fixed"


async def test_a_model_that_cannot_be_resolved_gets_todays_budget(execution_db, monkeypatch):
    from server.orchestrator import memory, tool_loop
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)

    def broken():
        raise RuntimeError("no provider configured")
    monkeypatch.setattr(tool_loop, "_get_adapter", broken)
    assert await memory.turn_budget("c") == cw.FLOOR


async def test_history_admission_uses_the_turns_budget(execution_db):
    from arslan.context_budget import estimate_tokens
    from server.orchestrator import memory
    for i in range(10):
        await memory.add_message("w", "user", f"{i} " + "word " * 400)
    small = await memory.assemble_working_context("w", budget=1200)
    large = await memory.assemble_working_context("w", budget=4000)
    assert len(large["history"]) > len(small["history"])
    assert sum(estimate_tokens(m["content"]) for m in small["history"]) <= 1200
    assert large["history"][-1]["content"].startswith("9")


class _Reply:
    content, tool_calls = "ok", []


class _Recording:
    def __init__(self, model):
        self.model, self.histories = model, []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        self.histories.append(list(history or []))
        return _Reply()


async def test_a_real_turn_carries_history_by_its_models_window(execution_db, monkeypatch):
    from server.orchestrator import arslan, memory, tool_loop
    from server.services import turn_facts
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)

    async def no_facts(conversation_id, message):
        return []
    monkeypatch.setattr(turn_facts, "extract", no_facts)
    carried = {}
    for model in ("claude-sonnet-5-5", "some-unknown-model"):
        cid = f"window-{model}"
        for i in range(30):
            await memory.add_message(cid, "user" if i % 2 == 0 else "arslan", f"{i} " + "word " * 2_000)
        adapter = _Recording(model)
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda adapter=adapter: adapter)
        await arslan.handle_user_message(cid, "and next?", lambda event: None)
        carried[model] = len(adapter.histories[0])
    assert carried["claude-sonnet-5-5"] > carried["some-unknown-model"] > 0        # 30 messages, about 75,000 tokens


def test_a_model_served_by_ollama_gets_a_small_window_whatever_its_name():
    # ③Hands' review: deepseek-r1:8b through Ollama matched the 128k family; Ollama serves far less.
    assert cw.window_for("deepseek-r1:8b", provider="ollama") == (cw.LOCAL_WINDOW, "local")
    assert cw.window_for("deepseek-chat", provider="deepseek") == (128_000, "table")


async def test_a_turn_on_ollama_gets_the_small_budget(execution_db, monkeypatch):
    from server.orchestrator import memory, tool_loop
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)
    # Built as llm_factory builds it: the ollama preset becomes the "openai" wire protocol, and only
    # report_provider still says "ollama" (③Hands' review: a stubbed provider_name hid that).
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.presets import expand_preset
    provider, model, base_url = expand_preset("ollama", "deepseek-r1:8b", "")
    adapter = LLMAdapter(provider, model, api_key="", base_url=base_url, report_provider="ollama")
    assert adapter.provider_name != "ollama"
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    assert await memory.turn_budget("c") == cw.history_budget(cw.LOCAL_WINDOW)


async def test_a_malformed_fixed_budget_is_ignored(execution_db, monkeypatch):
    from server.orchestrator import memory, tool_loop
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _Adapter("claude-sonnet-5-5"))
    for value in ("lots", "0", "-5"):
        monkeypatch.setenv("ARSLAN_WORKING_TOKEN_BUDGET", value)
        assert await memory.turn_budget("c") == cw.history_budget(200_000)
        assert memory._token_budget() == cw.FLOOR


@pytest.mark.parametrize("base_url", [
    "http://localhost:1234/v1",          # LM Studio
    "http://127.0.0.1:8080/v1",          # llama.cpp server
    "http://192.168.1.20:8000/v1",       # vLLM on the LAN
    "http://100.101.102.103:8000/v1",    # over Tailscale
    "http://gpu-box:8000/v1",            # a machine on the LAN by its name
    "http://studio.local:1234/v1",
])
def test_a_self_hosted_openai_compatible_server_gets_the_small_window(base_url):
    """③Hands' K2a review: LM Studio, llama.cpp and local vLLM serve a small context by default, but
    they connect as "OpenAI-compatible", so the model's name decided (deepseek-r1 → 128k)."""
    assert cw.window_for("deepseek-r1-distill-qwen-32b", provider="custom", base_url=base_url) == (
        cw.LOCAL_WINDOW, "local")


@pytest.mark.parametrize("base_url", ["https://api.deepseek.com/v1", "https://8.8.8.8/v1", ""])
def test_a_cloud_endpoint_keeps_its_models_window(base_url):
    assert cw.window_for("deepseek-chat", provider="deepseek", base_url=base_url) == (128_000, "table")


async def test_a_turn_on_a_self_hosted_server_gets_the_small_budget(execution_db, monkeypatch):
    from server.orchestrator import memory, tool_loop
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)
    # Built as llm_factory builds a custom config: the base_url is the only sign it is self-hosted.
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.presets import expand_preset
    provider, model, base_url = expand_preset("custom", "deepseek-r1-distill-qwen-32b", "http://localhost:1234/v1")
    adapter = LLMAdapter(provider, model, api_key="", base_url=base_url, report_provider="custom")
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    assert await memory.turn_budget("c") == cw.history_budget(cw.LOCAL_WINDOW)
