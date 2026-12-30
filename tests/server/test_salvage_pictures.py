"""The two salvage requests (answer_salvage) carry the turn's pictures as the turn's last request did: as the text read
off them where the model doesn't take pictures, as pictures where it does. Checked on the bodies sent. Every picture
here is synthetic."""
from __future__ import annotations

import json

import httpx
import pytest

from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.orchestrator import answer_rules, tool_loop
from server.services import ocr_fallback, ocr_vision
from tests.server.test_arslan_loop import maker  # noqa: F401 — the fixture
from tests.server.test_pasted_images_across_turns import (  # noqa: F401 — fixtures and helpers
    GREEN, RED, UNKNOWN_REFUSALS, _pictures, _turn, data_dir, picture)

PROMISE = "Let me search for that."
KNOWN = (400, {"error": {"message": "unknown variant `image_url`, expected `text`"}})
UNKNOWN = UNKNOWN_REFUSALS["not-supported-400"][1:]


def _reply(text="", calls=None):
    message = {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {})}
    return httpx.Response(200, json={"id": "c", "object": "chat.completion", "model": "m",
                                     "choices": [{"index": 0, "message": message,
                                                  "finish_reason": "tool_calls" if calls else "stop"}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})


def _wire(monkeypatch, *, model="deepseek-chat", refusal=None, tool=False) -> list[dict]:
    """A model that only promises while it has tools, and answers once it has none (a salvage). `refusal`: how it
    answers a body with a picture; `tool`: it calls one tool first."""
    sent: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if refusal is not None and _pictures(body):
            return httpx.Response(refusal[0], json=refusal[1])
        if not body.get("tools"):
            return _reply("It says 4721.")
        if tool and not any(m["role"] == "tool" for m in body["messages"]):
            return _reply(calls=[{"id": "c1", "type": "function",
                                  "function": {"name": "list_my_capabilities", "arguments": "{}"}}])
        return _reply(PROMISE)
    adapter = LLMAdapter("openai", model, api_key="k", base_url="https://api.deepseek.com/v1", report_provider="deepseek")
    adapter._provider = OpenAIProvider(model=model, api_key="k", base_url="https://api.deepseek.com/v1",
                                       transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    monkeypatch.setattr(answer_rules, "SHORT_PROMPT_MODELS", ())      # W2: the promise guard is off on the short prompt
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


PLAIN, FINDINGS = "Answer the user's message directly", "You are writing the FINAL answer"


def _salvage(sent: list[dict], tool: bool = False) -> tuple[dict, dict]:
    """The turn's last request before the salvage, and the salvage."""
    at = next(i for i, body in enumerate(sent) if (FINDINGS if tool else PLAIN) in json.dumps(body["messages"][0]))
    return sent[at - 1], sent[at]


CASES = {"listed": {"model": "deepseek-v4-pro"}, "refused": {"refusal": KNOWN},
         "refused in unknown words": {"refusal": UNKNOWN}}
BOTH = pytest.mark.parametrize("tool", [False, True], ids=["plain", "findings"])


@pytest.mark.parametrize("case", list(CASES))
@BOTH
async def test_a_picture_read_as_text_goes_to_the_salvage_as_that_text(maker, monkeypatch, data_dir, reads,  # noqa: F811
                                                                       case, tool):
    sent = _wire(monkeypatch, tool=tool, **CASES[case])
    events = await _turn("sv-1", "what does it say?", [picture(RED)])
    assert not [e for e in events if e.get("type") == "error"], events
    last, salvage = _salvage(sent, tool)
    assert not _pictures(last) and "INVOICE 4721" in json.dumps(last)
    assert not _pictures(salvage) and RED not in json.dumps(salvage), "the picture was sent again"
    assert "INVOICE 4721" in json.dumps(salvage) and "what does it say?" in json.dumps(salvage)
    assert len(reads) == 1


@BOTH
async def test_an_earlier_turns_picture_goes_as_it_went_in_the_turn(maker, monkeypatch, data_dir, tool):  # noqa: F811
    """The conversation's model changed to one that refuses pictures, and this turn has none of its own."""
    _wire(monkeypatch)
    await _turn("sv-2", "look", [picture(GREEN)])
    sent = _wire(monkeypatch, refusal=KNOWN, tool=tool)
    await _turn("sv-2", "what did it say?")
    last, salvage = _salvage(sent, tool)
    assert _pictures(sent[0]) == [GREEN] and not _pictures(last) and "INVOICE 4721" in json.dumps(last)
    assert not _pictures(salvage) and "INVOICE 4721" in json.dumps(salvage)


async def test_an_earlier_picture_taken_out_after_a_refusal_in_unknown_words_stays_out(maker, monkeypatch,  # noqa: F811
                                                                                       data_dir, reads):  # noqa: F811
    _wire(monkeypatch)
    await _turn("sv-3", "look", [picture(GREEN)])
    sent = _wire(monkeypatch, refusal=UNKNOWN)
    await _turn("sv-3", "what did it say?")
    last, salvage = _salvage(sent)
    assert _pictures(sent[0]) == [GREEN] and not _pictures(last) and not _pictures(salvage)
    assert "INVOICE 4721" not in json.dumps(last) + json.dumps(salvage) and not reads


@BOTH
async def test_a_model_that_takes_pictures_gets_them_in_the_salvage_as_pictures(maker, monkeypatch, data_dir,  # noqa: F811
                                                                                reads, tool):
    _wire(monkeypatch)
    await _turn("sv-4", "look", [picture(GREEN)])
    sent = _wire(monkeypatch, tool=tool)
    await _turn("sv-4", "and this?", [picture(RED)])
    last, salvage = _salvage(sent, tool)
    assert _pictures(last) == _pictures(salvage) == [GREEN, RED] and not reads
    parts = [part for m in salvage["messages"]
             for part in (m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}])]
    words = json.dumps([part for part in parts if part["type"] == "text"])
    assert "and this?" in words and RED not in words, "a picture's base64 was sent as words"


async def test_a_turn_without_a_picture_is_salvaged_as_before(maker, monkeypatch, data_dir, reads):  # noqa: F811
    sent = _wire(monkeypatch, refusal=KNOWN)
    await _turn("sv-5", "hello")
    _last, salvage = _salvage(sent)
    assert isinstance(salvage["messages"][-1]["content"], str) and not reads
