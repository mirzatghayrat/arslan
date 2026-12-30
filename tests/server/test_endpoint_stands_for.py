"""ARSLAN_ENDPOINT_STANDS_FOR, for the bench: a metering proxy on this Mac counts as the provider it forwards to, so the
models are measured with the windows a user gets. One direction only, and never in the desktop app."""
import logging

import pytest

from arslan.llm import locality, model_windows
from arslan.llm.adapter import LLMAdapter
from server.orchestrator import context_window, memory

VAR = "ARSLAN_ENDPOINT_STANDS_FOR"
PROXY = "http://127.0.0.1:8902/c/a-label"


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(model_windows, "_STAND_INS", model_windows._stand_ins({VAR: "127.0.0.1:8902=api.deepseek.com"}))


def _adapter(base_url=PROXY, model="deepseek-v4-flash", provider="custom"):
    return LLMAdapter("openai", model, api_key="k", base_url=base_url, report_provider=provider)


def test_a_listed_proxy_has_the_windows_of_its_provider(listed):
    assert memory._window_of(_adapter())[:2] == (1_048_576, "table")              # the provider's own list
    assert memory._window_of(_adapter(model="deepseek-of-tomorrow"))[:2] == (128_000, "table")      # its family
    assert memory._window_of(_adapter(model="tomorrow"))[:2] == (128_000, "default")


def test_whose_list_counts_follows_from_it_too(listed, monkeypatch):
    monkeypatch.setattr(model_windows, "PUBLISHED", {"deepseek": {"m": 900_000}, "minimax": {"m": 500_000}})
    assert model_windows.published("m", provider="custom", base_url=PROXY) == 900_000
    assert model_windows.published("m", provider="custom", base_url="http://127.0.0.1:8903") == 500_000


def test_without_it_a_proxy_on_this_mac_is_a_server_of_the_users_own():
    assert model_windows._STAND_INS == {} and model_windows.stands_for(PROXY) == PROXY
    assert memory._window_of(_adapter())[:2] == (8_192, "local")


@pytest.mark.parametrize("base_url", ["http://127.0.0.1:8903/c/x", "http://127.0.0.1/c/x", "http://localhost:8902/c/x",
                                      "http://127.0.0.1:89021", "http://192.168.1.9:8902", "http://127.0.0.1:x"])
def test_another_address_is_not_the_listed_one(listed, base_url):
    assert model_windows.stands_for(base_url) == base_url
    assert context_window.window_for("deepseek-v4-flash", provider="custom", base_url=base_url)[1] == "local" \
        or base_url.endswith(":x")


async def test_what_is_learned_there_is_learned_of_the_provider(listed, execution_db):
    await context_window.refused(_adapter(), 200_000)
    real = _adapter("https://api.deepseek.com", provider="deepseek")
    assert memory._window_of(real)[:2] == memory._window_of(_adapter())[:2] == (200_000, "learned")
    assert memory._window_of(_adapter("http://127.0.0.1:8902/c/another"))[0] == 200_000


@pytest.mark.parametrize("entry", [
    "127.0.0.1:8902", "=api.deepseek.com", "127.0.0.1:8902=", "127.0.0.1=api.deepseek.com", "127.0.0.1:x=api.deepseek.com",
    "http://127.0.0.1:8902=api.deepseek.com", "127.0.0.1:8902=https://api.deepseek.com", "127.0.0.1:8902=a.com=b.com",
    "127.0.0.1:8902/c=api.deepseek.com", "user:pw@127.0.0.1:8902=api.deepseek.com",
    # the left side is not on this Mac
    "api.deepseek.com:443=api.openai.com", "192.168.1.9:8902=api.deepseek.com", "relay.example.com:8902=api.deepseek.com",
    # the right side is not in the cloud
    "127.0.0.1:8902=127.0.0.1", "127.0.0.1:8902=localhost", "127.0.0.1:8902=192.168.1.9", "127.0.0.1:8902=nas.local",
    "127.0.0.1:8902=gpu-box", "127.0.0.1:8902=127.0.0.1.", "127.0.0.1:8902=a.localhost", "127.0.0.1:8902=127.0.0.1:11434",
])
def test_an_entry_that_is_not_this_mac_for_the_cloud_is_left_out_with_a_line(entry, caplog):
    with caplog.at_level(logging.WARNING):
        found = model_windows._stand_ins({VAR: f"{entry}, 127.0.0.1:8900=api.moonshot.cn"})
    assert found == {"127.0.0.1:8900": "https://api.moonshot.cn/v1"}               # and the next one still counts
    assert len(caplog.records) == 1 and "entry 1 ignored" in caplog.text and entry not in caplog.text


def test_nothing_set_or_empty_is_no_entry(caplog):
    assert model_windows._stand_ins({}) == model_windows._stand_ins({VAR: " , "}) == {} and not caplog.records


def test_a_provider_settings_doesnt_know_goes_by_its_host():
    assert model_windows._stand_ins({VAR: " LocalHost:8902 = API.Example.com "}) == {
        "localhost:8902": "https://api.example.com"}


def test_a_cloud_address_never_becomes_a_local_one_and_locality_is_not_asked(listed):
    assert model_windows.stands_for("https://api.deepseek.com") == "https://api.deepseek.com"
    assert locality.loopback_endpoint(PROXY) and not locality.local_model("custom", PROXY)
    assert context_window.window_for("m", provider="ollama", base_url=PROXY) == (8_192, "local")


# ── what a request to the provider's own address looks like ────────────────────────────────────────────────────────

_ADDRESSES = [PROXY, "http://localhost:1234/v1", "https://api.deepseek.com", "https://api.deepseek.com/v1",
              "https://api.openai.com/v1", "https://openrouter.ai/api/v1", "https://relay.example.com/v1", ""]


async def _requests(base_url: str, model: str) -> dict:
    """Each of the four places by what goes over the wire: the streaming of a step with tools, the limit a request opens at,
    the one it is raised to after a cut, and the short critique; for this address and model."""
    import httpx

    from arslan.llm import request_policy
    from arslan.llm.providers.openai_provider import OpenAIProvider
    sent = []

    def handler(request):
        sent.append(request.content)
        if b'"stream": true' in request.content or b'"stream":true' in request.content:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"},
                                                      "finish_reason": "stop"}], "usage": {}})
    provider = OpenAIProvider(model=model, api_key="k", base_url=base_url, transport=httpx.MockTransport(handler))
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "q"}]
    tools = [{"type": "function", "function": {"name": "t", "description": "d", "parameters": {"type": "object"}}}]
    await provider.chat(messages, tools=tools, stream=provider.streams_tool_calls())
    await provider.chat(messages)
    await provider.chat(messages, max_tokens=provider.output_ceiling)
    token = request_policy.bounded_critique.set(True)
    try:
        await provider.chat(messages)
    finally:
        request_policy.bounded_critique.reset(token)
    return dict(zip(("streaming", "opening limit", "raised limit", "critique"), sent, strict=True))


@pytest.mark.parametrize("place", ["streaming", "opening limit", "raised limit", "critique"])
@pytest.mark.parametrize("model", ["deepseek-v4-flash", "deepseek-of-tomorrow"])
async def test_a_listed_proxy_gets_the_requests_of_its_provider(listed, monkeypatch, model, place):
    real = (await _requests("https://api.deepseek.com", model))[place]
    assert (await _requests(PROXY, model))[place] == real
    monkeypatch.setattr(model_windows, "_STAND_INS", {})
    unlisted = (await _requests(PROXY, model))[place]
    if model == "deepseek-v4-flash" and place != "opening limit" or model != "deepseek-v4-flash" and place != "critique":
        assert unlisted != real                                                    # the place does look at the address


@pytest.mark.parametrize("place", ["streaming", "opening limit", "raised limit", "critique"])
@pytest.mark.parametrize("base_url", _ADDRESSES)
async def test_without_it_every_request_is_what_it_was(monkeypatch, base_url, place):
    """Byte for byte what the code sent when these places read the address itself."""
    from arslan.llm import output_budget
    from arslan.llm.providers import openai_provider
    for model in ("deepseek-v4-flash", "deepseek-of-tomorrow", "gpt-5.6-terra", "someone-new"):
        now = await _requests(base_url, model)
        with monkeypatch.context() as before:
            for module in (output_budget, openai_provider):
                before.setattr(module, "stands_for", lambda address: address)
            assert now[place] == (await _requests(base_url, model))[place]
