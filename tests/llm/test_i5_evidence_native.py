"""v0.1.66 item 5, #1115 review round 2: the evidence rules on the providers that keep each step's status in the
trajectory (Claude, Gemini: APPENDS_STATUS) go in once per turn, and every request of a source turn still carries one
copy: after the in-turn history is trimmed, after a fall back to the legacy rendering, and on the retry after a
protocol switch or a compaction. Real provider classes over a mock transport (no network, no key)."""
import json

import pytest

from server.orchestrator import tool_loop
from server.orchestrator.answer_rules import EVIDENCE_RULES
from tests.llm import test_k1_native_protocol as k1
from tests.llm.test_k1_native_protocol import END, claude_turn, gemini_turn, refusal, tool_reply

HEAD = json.dumps(EVIDENCE_RULES[:80], ensure_ascii=False)[1:-1]
native = k1.native            # the module's autouse fixture: the native protocol, no remembered heals


def copies(sent):
    return [json.dumps(body, ensure_ascii=False).count(HEAD) for body in sent]


class BigSearch(k1.Search):
    async def execute(self, args):
        return {"ok": True, "external": True, "summary": f"result-{args['query']} " + "x" * 4_000}


def gemini_calls(n):
    return [{"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "web_search", "args": {"query": f"q{i}"}, "id": f"fc{i}"},
         **({"thoughtSignature": "ts"} if i == 0 else {})}]}}]} for i in range(n)]


@pytest.mark.asyncio
async def test_a_step_whose_fit_trims_away_the_kept_copy_still_sends_one(monkeypatch):
    """The probe: Gemini, in-turn window lowered to 20k; the step whose fit dropped the kept status went out with
    none, and could be the answer."""
    monkeypatch.setattr(tool_loop, "_IN_TURN_CHARS", 20_000)
    result, sent = await gemini_turn(monkeypatch, [*gemini_calls(10), k1.GEMINI_END], BigSearch())
    assert result["final"] == "Done."
    assert copies(sent) == [0] + [1] * 10


@pytest.mark.asyncio
async def test_after_a_fall_back_to_legacy_every_request_carries_them(monkeypatch):
    """Claude refuses the native history on step 4 ("Invalid `signature`"): the retry and every later step use the
    legacy rendering, which skips the kept status blocks."""
    bound = ("messages.1.content.0: Invalid `signature` in `thinking` block. "
             "The block is bound to a different conversation.")
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               refusal(bound), tool_reply(("toolu_04", "four"), thinking=None),
               tool_reply(("toolu_05", "five"), thinking=None), END]
    result, sent, _ = await claude_turn(monkeypatch, replies)
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1, 1, 1, 1, 1]


@pytest.mark.asyncio
async def test_the_retry_after_a_compaction_carries_them(monkeypatch):
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               tool_reply(("toolu_04", "four")), refusal("prompt is too long: 250000 tokens > 200000 maximum"),
               END]
    result, sent, _ = await claude_turn(monkeypatch, replies, search=BigSearch())
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1, 1, 1, 1]


@pytest.mark.parametrize("refused", [
    refusal("prompt is too long: 250000 tokens > 200000 maximum"),                              # compaction
    refusal("messages.1.content.0: Invalid `signature` in `thinking` block. "                  # protocol switch
            "The block is bound to a different conversation."),
])
@pytest.mark.asyncio
async def test_a_retry_on_the_first_source_step_does_not_add_a_second_copy(monkeypatch, refused):
    """The refused request is the first to carry the rules, in this step's own status: the retry keeps that one copy
    and adds none (#1115 round 3: nothing pinned the guard; without it the retry carried two)."""
    replies = [tool_reply(("toolu_01", "one")), refused, END]
    result, sent, _ = await claude_turn(monkeypatch, replies)
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1]
