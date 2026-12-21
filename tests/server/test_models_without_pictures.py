"""A model that takes a picture in the request and drops it without an error (`model_step._TAKES_NO_PICTURES`) gets
the text read off the picture on this Mac, from its first request on, and is marked as a refusal marks it. Every
picture here is synthetic."""
from __future__ import annotations

import json

import httpx
import pytest

from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.orchestrator import model_step, tool_loop
from server.services import ocr_fallback, ocr_vision, pasted_images
from tests.server.test_arslan_loop import maker  # noqa: F401 — the fixture
from tests.server.test_pasted_images_across_turns import (  # noqa: F401 — fixtures and helpers
    OPENAI_DONE, RED, _pictures, _turn, data_dir, picture)


def _wire(monkeypatch, model: str, provider: str = "deepseek") -> list[dict]:
    sent: list[dict] = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=OPENAI_DONE)
    adapter = LLMAdapter("openai", model, api_key="k", base_url="https://api.deepseek.com/v1", report_provider=provider)
    adapter._provider = OpenAIProvider(model=model, api_key="k", base_url="https://api.deepseek.com/v1",
                                       transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    return sent


@pytest.fixture(autouse=True)
def reads(monkeypatch):
    seen: list[bytes] = []

    def read_locally(data, **kw):
        seen.append(data)
        return "INVOICE 4721", ocr_vision.OK

    async def en():
        return "en"
    monkeypatch.setattr(ocr_fallback, "read_locally", read_locally)
    monkeypatch.setattr(ocr_fallback, "current_ui_language", en)
    return seen


async def test_a_listed_model_never_gets_the_picture_and_the_conversation_is_marked(maker, monkeypatch, data_dir, reads):  # noqa: F811
    sent = _wire(monkeypatch, "deepseek-v4-pro")
    events = await _turn("np-1", "what is it?", [picture(RED)])
    assert not [e for e in events if e.get("type") == "error"], events
    assert len(sent) == 1, "a failed request came first"
    assert not _pictures(sent[0]), "the picture went to a model that drops it"
    text = json.dumps(sent[0])
    assert "INVOICE 4721" in text and "not available" in text and "model that takes pictures" in text
    assert "if the user's request needs that" in text  # only when the request needs more than the text
    assert pasted_images.refused("np-1", pasted_images.model_key(
        LLMAdapter("openai", "deepseek-v4-pro", api_key="k", base_url="https://api.deepseek.com/v1")))
    assert len(reads) == 1


@pytest.mark.parametrize("model", ["DeepSeek-V4-Pro", "deepseek/deepseek-v4-pro", "deepseek-v4-pro-20261201"])
async def test_the_id_matches_in_any_case_with_a_prefix_or_a_date(maker, monkeypatch, data_dir, model):  # noqa: F811
    sent = _wire(monkeypatch, model)
    await _turn("np-2", "what is it?", [picture(RED)])
    assert sent and not _pictures(sent[0]) and "INVOICE 4721" in json.dumps(sent[0])


async def test_flash_still_gets_the_picture(maker, monkeypatch, data_dir, reads):  # noqa: F811
    sent = _wire(monkeypatch, "deepseek-v4-flash")
    await _turn("np-3", "what is it?", [picture(RED)])
    assert _pictures(sent[0]) == [RED] and not reads


async def test_the_same_model_name_at_another_provider_is_not_listed(maker, monkeypatch, data_dir, reads):  # noqa: F811
    sent = _wire(monkeypatch, "deepseek-v4-pro", provider="openrouter")
    await _turn("np-4", "what is it?", [picture(RED)])
    assert _pictures(sent[0]) == [RED] and not reads


async def test_a_turn_without_a_picture_is_unchanged(maker, monkeypatch, data_dir, reads):  # noqa: F811
    sent = _wire(monkeypatch, "deepseek-v4-pro")
    await _turn("np-5", "hello")
    assert len(sent) == 1 and not _pictures(sent[0]) and not reads
    assert "INVOICE 4721" not in json.dumps(sent[0]) and "[picture:" not in json.dumps(sent[0])
    assert model_step._TAKES_NO_PICTURES == {("deepseek", "deepseek-v4-pro")}
