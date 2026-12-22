"""Each model request on a turn's receipt says how many pictures it carried, counted in the body that was sent, and how
many went as the text this Mac read off them instead: "the model says it got no picture" is answered from the record.
Counts only. Every picture here is synthetic."""
from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

import server.db.session as db_session
from arslan.llm import output_fallback, trajectory
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from arslan.llm.providers.gemini_provider import GeminiProvider
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.db.models import ContextReceiptRecord
from tests.llm.test_k1b_anthropic_context import END
from tests.server.test_arslan_loop import maker  # noqa: F401 — the fixture
from tests.server.test_models_without_pictures import _wire as _wire_deepseek
from tests.server.test_models_without_pictures import reads  # noqa: F401 — the fixture
from tests.server.test_pasted_images_across_turns import (  # noqa: F401 — fixtures and helpers
    BLUE, GREEN, OPENAI_DONE, RED, _pictures, _turn, _wire, data_dir, picture)

pytestmark = pytest.mark.usefixtures("reads")


async def _requests(cid: str) -> list[dict]:
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(ContextReceiptRecord).where(
            ContextReceiptRecord.conversation_id == cid).order_by(ContextReceiptRecord.created_at))).scalars()
        return [entry for row in rows for entry in row.receipt.get("requests") or ()]


def _counts(entries: list[dict]) -> list[tuple]:
    return [(entry["images"], entry["pictures_read"]) for entry in entries]


@pytest.mark.parametrize("protocol", ["anthropic", "openai"])
async def test_a_picture_that_was_sent_is_counted_on_each_request_that_carried_it(maker, monkeypatch, data_dir,  # noqa: F811
                                                                                  protocol):
    sent = _wire(monkeypatch, protocol)
    await _turn("rp-1", "what are these?", [picture(RED), picture(GREEN)])
    await _turn("rp-1", "and now?")                                         # the earlier pictures go again
    await _turn("rp-2", "hello")
    assert [len(_pictures(body)) for body in sent] == [2, 2, 0]
    assert _counts(await _requests("rp-1")) == [(2, 0), (2, 0)] and _counts(await _requests("rp-2")) == [(0, 0)]


async def test_a_model_that_drops_pictures_is_recorded_with_the_text_it_got(maker, monkeypatch, data_dir):  # noqa: F811
    sent = _wire_deepseek(monkeypatch, "deepseek-v4-pro")
    await _turn("rp-3", "what is it?", [picture(RED)])
    await _turn("rp-3", "are you sure?")                                    # the stored turn goes again, text and count
    assert [len(_pictures(body)) for body in sent] == [0, 0]
    assert all(json.dumps(body).count("INVOICE 4721") == 1 for body in sent)
    assert _counts(await _requests("rp-3")) == [(0, 1), (0, 1)]


async def test_an_earlier_picture_that_goes_as_its_text_from_the_history_is_counted(maker, monkeypatch, data_dir):  # noqa: F811
    _wire(monkeypatch, "openai")
    await _turn("rp-6", "what is it?", [picture(RED)])                       # this model sees it
    sent = _wire_deepseek(monkeypatch, "deepseek-v4-pro")
    await _turn("rp-6", "and now?")                                         # this one gets the text, read as it goes
    await _turn("rp-6", "are you sure?")                                    # the history is built with the text
    assert [json.dumps(body).count("INVOICE 4721") for body in sent] == [1, 1]
    assert _counts(await _requests("rp-6")) == [(1, 0), (0, 1), (0, 1)]


async def test_after_a_refusal_the_answered_request_is_recorded_as_it_went(maker, monkeypatch, data_dir):  # noqa: F811
    sent = _wire(monkeypatch, "openai", refuse_images=True)
    await _turn("rp-4", "what is it?", [picture(RED), picture(BLUE)])
    assert [len(_pictures(body)) for body in sent] == [2, 0]
    assert _counts(await _requests("rp-4")) == [(0, 2)]


async def test_the_record_holds_counts_never_the_picture_its_name_or_where_it_is(maker, monkeypatch, data_dir):  # noqa: F811
    _wire(monkeypatch, "openai")
    await _turn("rp-5", "what is it?", [picture(RED, name="payslip.png")])
    entry, = await _requests("rp-5")
    assert set(entry) == {"history", "finish", "kind", "output_limit", "effort", "images", "pictures_read"}
    assert type(entry["images"]) is int and type(entry["pictures_read"]) is int
    written = json.dumps(entry)
    assert "payslip" not in written and RED not in written and str(data_dir) not in written


# ── a tool's picture, in each provider's own shape ──────────────────────────────────────────────────────────────────

GEMINI_DONE = {"candidates": [{"content": {"role": "model", "parts": [{"text": "Done."}]}, "finishReason": "STOP"}],
               "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}}


@pytest.mark.parametrize("provider, model, done", [
    (AnthropicProvider, "claude-opus-5-5", END), (OpenAIProvider, "gpt-6", OPENAI_DONE),
    (GeminiProvider, "gemini-3.6-flash", GEMINI_DONE)])
async def test_a_tools_picture_is_counted_and_a_calls_arguments_are_not(provider, model, done):
    adapter = LLMAdapter("openai", model, api_key="k")
    adapter._provider = provider(model=model, api_key="k", base_url="https://example.test/v1",
                                 transport=httpx.MockTransport(lambda request: httpx.Response(200, json=done)))
    arguments = {"content": [{"type": "image", "inline_data": {}}]}
    call = {"id": "c1", "name": "shoot", "arguments_raw": json.dumps(arguments), "arguments": arguments}
    image = {"type": "image", "mime_type": "image/png", "data": RED}
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "look"}, image]},
        trajectory.assistant("", [call]),
        trajectory.tool_result("c1", "shoot", '{"type": "image"}', images=[image, image])]
    sent = output_fallback.track()
    await adapter.chat_trajectory("SYS", messages)
    assert sent["images"] == 3


def test_a_result_left_out_for_size_no_longer_counts_as_read():
    call = {"id": "c1", "name": "shoot", "arguments_raw": "{}", "arguments": {}}
    result = {**trajectory.tool_result("c1", "shoot", "x" * 5_000), trajectory.PICTURES_READ: 1}
    group = [trajectory.assistant("", [call]), result]
    assert trajectory.pictures_read(group) == 1
    assert trajectory.pictures_read(trajectory.shrink_group(group, 1_000, lambda g: len(json.dumps(g)))) == 0


@pytest.mark.parametrize("provider", [AnthropicProvider, OpenAIProvider, GeminiProvider])
def test_the_count_on_a_message_never_reaches_a_provider(provider):
    """The history of a request with no tools goes as it is, not through the trajectory's rendering."""
    history = [{"role": "user", "content": "hi", trajectory.PICTURES_READ: 1}]
    built = provider(model="m", api_key="k").build_messages("SYS", "next", history)
    assert built[1] == {"role": "user", "content": "hi"}
