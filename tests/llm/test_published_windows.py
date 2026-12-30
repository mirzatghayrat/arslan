"""A cloud model counts at its published window (the user's decision, 2026-12-30): by the file shipped with the app, then
its family, then 128,000. A model on the user's own machine keeps the small one. No network, no model."""
import importlib.util
from pathlib import Path

import pytest

from arslan.llm import model_windows
from arslan.llm.catalog import CATALOG
from arslan.llm.presets import NATIVE, PRESETS
from arslan.llm.published_windows import PUBLISHED
from server.orchestrator import context_window as cw

ROOT = Path(__file__).resolve().parents[2]
RELAY = "https://relay.example.com/v1"


def _script():
    spec = importlib.util.spec_from_file_location("refresh", ROOT / "scripts" / "refresh_published_windows.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("provider, model, window", [
    ("qwen", "qwen3.7-plus", 1_000_000), ("kimi", "kimi-k2.5", 262_144), ("zhipu", "glm-5-turbo", 202_752),
    ("minimax", "MiniMax-M2.7", 204_800), ("mistral", "mistral-medium-2604", 262_144),
    ("deepseek", "deepseek-v4-flash", 1_048_576), ("openai", "gpt-5.6-terra", 1_050_000),
    ("anthropic", "claude-opus-5-6", 1_000_000), ("anthropic", "claude-haiku-4-5", 200_000),
    ("gemini", "gemini-3.5-flash", 1_048_576), ("openrouter", "openai/gpt-5.6-terra", 1_050_000),
])
def test_a_models_window_is_the_published_one(provider, model, window):
    base_url = (PRESETS.get(provider) or NATIVE.get(provider))["base_url"]
    assert cw.window_for(model, provider=provider, base_url=base_url) == (window, "table")
    assert cw.window_for(model.upper(), provider=provider)[0] == window           # with no address, by the provider


@pytest.mark.parametrize("provider", sorted({*PRESETS, *NATIVE} - {"ollama"}))
def test_every_cloud_model_the_app_offers_has_a_big_window(provider):
    preset = PRESETS.get(provider) or NATIVE[provider]
    for model in {*CATALOG[provider]["models"], preset["default_model"]}:
        assert cw.window_for(model, provider=provider, base_url=preset["base_url"])[0] >= 128_000, model


@pytest.mark.parametrize("provider, model, base_url", [
    ("groq", "llama-3.3-70b-versatile", ""), ("mistral", "mistral-next", ""), ("qwen", "qwen3.7-plus-mine", ""),
    ("qwen", "my-qwen3.7-plus", ""), ("custom", "gemma-from-tomorrow", RELAY), ("custom", "phi", RELAY), ("openai", "", ""),
    ("qwen", None, "")])
def test_a_cloud_model_nobody_can_look_up_counts_as_128k(provider, model, base_url):
    """Llama and Mistral ids too, which counted as local whatever served them. And an id is never matched by a part."""
    assert cw.window_for(model, provider=provider, base_url=base_url) == (128_000, "default")


@pytest.mark.parametrize("provider, base_url", [
    ("ollama", ""), ("ollama", "http://192.168.1.9:11434/v1"), ("custom", "http://localhost:1234/v1"),
    ("custom", "http://gpu-box:8000/v1")])
@pytest.mark.parametrize("model", ["qwen3.7-plus", "llama3.3:70b", "kimi-k3", "unknown"])
def test_a_model_on_the_users_own_machine_keeps_the_small_window(provider, base_url, model):
    assert cw.window_for(model, provider=provider, base_url=base_url) == (8_192, "local")


def test_the_address_says_whose_list_counts(monkeypatch):
    monkeypatch.setattr(model_windows, "PUBLISHED", {"groq": {"m": 131_072}, "openrouter": {"m": 1_000_000}, "qwen": {}})
    window = model_windows.published
    assert window("m", provider="groq", base_url="") == 131_072
    assert window("m", provider="groq", base_url="https://openrouter.ai/api/v1") == 1_000_000
    assert window("m", provider="custom", base_url=RELAY) == 131_072               # a relay: the smallest anyone lists
    assert window("m", provider="qwen", base_url="") == 131_072                    # its own vendor doesn't list it (any more)
    assert window("m", provider=None, base_url="") is None                         # nothing says where it goes


def test_every_provider_is_known_by_its_own_address(monkeypatch):
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    from arslan.llm.providers.gemini_provider import GeminiProvider
    monkeypatch.setattr(model_windows, "PUBLISHED", {
        "openrouter": {"m": 100_000}, "anthropic": {"m": 200_000}, "gemini": {"m": 300_000}, "openai": {"m": 400_000}})
    window = model_windows.published
    assert window("m", provider="custom", base_url=AnthropicProvider.DEFAULT_BASE_URL) == 200_000
    assert window("m", provider="custom", base_url=GeminiProvider.DEFAULT_BASE_URL) == 300_000
    assert window("m", provider="custom", base_url="https://api.openai.com/v1") == 400_000
    assert window("m", provider="custom", base_url="not an address") == 100_000


def test_a_dated_id_and_a_routed_one_are_the_model_itself_and_a_free_one_is_not(monkeypatch):
    monkeypatch.setattr(model_windows, "PUBLISHED", {
        "openrouter": {"a/m": 1_000_000, "a/m:free": 65_536}, "openai": {"gpt-9": 900_000, "gpt-9-2026-01-02": 500_000}})
    window = model_windows.published
    assert window("a/m:nitro", provider="openrouter") == window("a/m:online", provider="openrouter") == 1_000_000
    assert window("a/m:free", provider="openrouter") == 65_536
    assert window("a/m:batch", provider="openrouter") is None
    assert window("gpt-9-2026-01-02", provider="openai") == 500_000                # listed itself
    assert window("gpt-9-2026-05-06", provider="openai") == window("gpt-9-20260506", provider="openai") == 900_000
    assert window("gpt-9-0506", provider="openai") is None                         # four digits: may be another model


def test_the_file_has_the_providers_of_settings_and_windows_that_make_sense():
    script = _script()
    assert set(PUBLISHED) == {*PRESETS, *NATIVE} - {"ollama"} == set(script.SOURCES)
    for ids in PUBLISHED.values():
        assert ids and all(model == model.lower() and script.SMALLEST <= window <= script.LARGEST
                           for model, window in ids.items())


def test_the_script_takes_only_what_makes_sense_and_the_smaller_of_two():
    script = _script()

    def models(**windows):
        return {"models": {name: {"tool_call": True, "limit": {"context": window}} for name, window in windows.items()}}
    lists = {name: models(ok=200_000) for names in script.SOURCES.values() for name in names}
    lists["openai"] = models(Fine=128_000, zero=0, tiny=4_096, huge=10_000_001, missing=None, words="128k", yes=True)
    lists["openai"]["models"]["embed"] = {"tool_call": False, "limit": {"context": 128_000}}
    lists["zhipuai"], lists["zai"] = models(glm=202_752, one=131_072), models(glm=200_000, two=65_536)
    taken, left_out = script.windows(lists)
    assert taken["openai"] == {"fine": 128_000}
    assert [line.split(":")[0].removeprefix("openai/") for line in left_out] == [
        "zero", "tiny", "huge", "missing", "words", "yes"]
    assert taken["zhipu"] == {"glm": 200_000, "one": 131_072, "two": 65_536}
    written: dict = {}
    exec(script.render(taken, sha256="0" * 64, day="2026-01-01"), written)          # noqa: S102 — the script's own text
    assert written["PUBLISHED"] == taken
    del lists["groq"]
    with pytest.raises(KeyError):
        script.windows(lists)


# ── what a refusal states ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, stated", [
    # DeepSeek, Together, vLLM behind a relay
    ("This model's maximum context length is 131072 tokens. However, you requested 140000 tokens (107232 in the messages, "
     "32768 in the completion). Please reduce the length of the messages or completion.", (131_072, 140_000)),
    # OpenRouter
    ("This endpoint's maximum context length is 1,048,576 tokens. However, you requested about 1,100,000 tokens (1,000,000 "
     "of text input, 100,000 in the output).", (1_048_576, 1_100_000)),
    # OpenAI, by code and by its newer sentence
    ("This model's maximum context length is 128000 tokens. However, your messages resulted in 130536 tokens.",
     (128_000, 130_536)),
    ('{"error":{"message":"Your input exceeds the context window of this model.","code":"context_length_exceeded"}}', None),
    # Mistral
    ("Prompt contains 40971 tokens and 0 draft tokens, too large for model with 32768 maximum context length",
     (32_768, 40_971)),
    # Alibaba Cloud's two
    ("<400> InternalError.Algo.InvalidParameter: Range of input length should be [1, 129024]", (129_024, 0)),
    ("Request validation failed: request->getInputTokenNum() must be smaller than max_model_seq_len_, 270000 vs 262144",
     (262_144, 270_000)),
    # Moonshot, documented and as it answers
    ("Input token length too long", None),
    ("Invalid request: Your request exceeded model token limit: 262144 (requested: 300000)", (262_144, 300_000)),
    # Zhipu, in both languages
    ('{"error":{"code":"1261","message":"Prompt \\u8d85\\u957f"}}'.encode().decode("unicode_escape"), None),
    ('{"error": {"code": "1261", "message": "Prompt too long"}}', None),
    ('{"error":{"code":1261,"message":"another wording"}}', None), ("Prompt \u8d85\u957f", None),
    # MiniMax
    ("invalid params, context window exceeds limit (2013)", None),
    # Anthropic, Google
    ("prompt is too long: 250000 tokens > 200000 maximum", (200_000, 250_000)),
    ("input length and `max_tokens` exceed context limit: 188240 + 21333 > 200000", (200_000, 0)),
    ("The input token count (1200000) exceeds the maximum number of tokens allowed (1048576).", (1_048_576, 1_200_000)),
])
def test_each_vendors_refusal_is_known_for_what_it_is(text, stated):
    import httpx

    from server.orchestrator import llm_errors, model_call
    response = httpx.Response(400, request=httpx.Request("POST", "https://api.example.com/v1/chat/completions"))
    error = httpx.HTTPStatusError(f"Client error '400 Bad Request'\n{text}", request=response.request, response=response)
    assert model_call.classify(error) == ("context", 400) and llm_errors.classify(text) == "context"
    assert model_windows.stated_limit(str(error)) == stated


@pytest.mark.parametrize("status, text", [
    (413, "Request too large for model `m` on tokens per minute (TPM): Limit 6000, Requested 7000, please reduce your "
          "message size and try again."),
    (400, "Request validation failed: Input token number is 0"),
    (429, "Too many tokens per day, please wait before trying again."),
])
def test_another_limit_is_not_taken_for_the_window(status, text):
    import httpx

    from server.orchestrator import llm_errors, model_call
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.example.com/v1"))
    error = httpx.HTTPStatusError(text, request=response.request, response=response)
    assert model_call.classify(error)[0] != "context" and llm_errors.classify(text) != "context"


def test_too_many_tokens_is_the_window_only_in_a_refusal_of_the_request():
    import httpx

    from server.orchestrator import model_call
    request = httpx.Request("POST", "https://api.example.com/v1")
    error = httpx.HTTPStatusError("too many tokens", request=request, response=httpx.Response(400, request=request))
    assert model_call.classify(error) == ("context", 400)
