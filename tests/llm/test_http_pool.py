"""One HTTP client per model provider and endpoint (arslan/llm/http_pool.py, v0.1.66).

The connection is shared between requests (and between adapters, which are built per call); the key, the headers
and the timeout stay per request; a client never crosses providers, endpoints or event loops. Synthetic endpoints
(`.invalid`) and keys only; no request leaves the machine (a MockTransport answers).
"""
import asyncio

import httpx
import pytest

from arslan.llm import http_pool
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from arslan.llm.providers.gemini_provider import GeminiProvider
from arslan.llm.providers.openai_provider import OpenAIProvider

URL = "https://models.example.invalid/v1"


@pytest.fixture(autouse=True)
def _empty_pool():
    http_pool._clients.clear()
    yield
    http_pool._clients.clear()


async def _lent(provider) -> httpx.AsyncClient:
    async with provider._client() as client:
        return client


async def test_adapters_built_per_call_share_one_open_client():
    first = await _lent(OpenAIProvider(model="m", api_key="sk-a", base_url=URL))
    second = await _lent(OpenAIProvider(model="m", api_key="sk-b", base_url=URL + "/"))
    assert first is second and not first.is_closed            # leaving `async with` returns it, open


async def test_a_client_never_crosses_providers_or_endpoints():
    lent = [await _lent(OpenAIProvider(model="m", base_url=URL)),
            await _lent(AnthropicProvider(model="m", base_url=URL)),
            await _lent(GeminiProvider(model="m", base_url=URL)),
            await _lent(OpenAIProvider(model="m", base_url="https://other.example.invalid/v1")),
            await _lent(OpenAIProvider(model="m", base_url="http://models.example.invalid/v1"))]
    assert len({id(client) for client in lent}) == len(lent)


async def test_a_loopback_endpoint_keeps_ignoring_proxy_settings():
    local = await _lent(OpenAIProvider(model="m", base_url="http://127.0.0.1:11434/v1"))
    remote = await _lent(OpenAIProvider(model="m", base_url=URL))
    assert local.trust_env is False and remote.trust_env is True
    assert local.follow_redirects is False and remote.follow_redirects is False


def test_a_client_never_crosses_event_loops():
    provider = OpenAIProvider(model="m", base_url=URL)
    first, second = asyncio.run(_lent(provider)), asyncio.run(_lent(provider))
    assert first is not second
    assert len(http_pool._clients) == 1                      # the finished loop's client was dropped


async def test_each_request_carries_its_own_key_and_headers_through_one_client(monkeypatch):
    seen: list[httpx.Request] = []
    made: list[httpx.AsyncClient] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"content": [], "stop_reason": "end_turn", "usage": {}})

    def pooled(**kwargs):
        made.append(real(transport=httpx.MockTransport(handler), **kwargs))
        return made[-1]

    monkeypatch.setattr(http_pool.httpx, "AsyncClient", pooled)
    await AnthropicProvider(model="m", api_key="sk-ant-first", base_url=URL)._post({"model": "m", "_betas": ["b1"]})
    await AnthropicProvider(model="m", api_key="sk-ant-second", base_url=URL)._post({"model": "m"})
    assert len(made) == 1                                    # one client, two requests
    assert [r.headers.get("x-api-key") for r in seen] == ["sk-ant-first", "sk-ant-second"]
    assert [r.headers.get("anthropic-beta") for r in seen] == ["b1", None]
    assert "x-api-key" not in made[0].headers               # nothing per request is kept on the client


async def test_an_injected_transport_gets_a_client_of_its_own_closed_after():
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    provider = OpenAIProvider(model="m", base_url=URL, transport=transport)
    first = await _lent(provider)
    second = await _lent(provider)
    assert first is not second and first.is_closed and second.is_closed
    assert http_pool._clients == {}


async def test_shutdown_closes_the_loops_clients():
    lent = await _lent(OpenAIProvider(model="m", base_url=URL))
    await http_pool.aclose_all()
    assert lent.is_closed and http_pool._clients == {}
    assert await _lent(OpenAIProvider(model="m", base_url=URL)) is not lent    # a later request opens a new one
