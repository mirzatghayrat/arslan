"""v0.1.66 item 5, #1115 review round 2: the evidence rules on the providers that keep each step's status in the
trajectory (Claude, Gemini: APPENDS_STATUS) go in once per turn, and every request of a source turn still carries one
copy: after the in-turn history is trimmed, after a fall back to the legacy rendering, and on the retry after a
protocol switch or a compaction. Real provider classes over a mock transport (no network, no key)."""
import json

import httpx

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


# ── #1115 audit round 4: the 403 legacy resend, and a page that quotes the rules ─────────────────────────────────

FORBIDDEN = httpx.Response(403, json={"type": "error", "error": {"type": "forbidden", "message": "Request not allowed"}})


def host_copies(sent):
    """Copies of the rules outside tool results: what the host wrote (system text or a status block)."""
    def walk(x, in_result=False):
        if isinstance(x, dict):
            inside = in_result or x.get("type") == "tool_result"
            return sum(walk(v, inside) for v in x.values())
        if isinstance(x, list):
            return sum(walk(v, in_result) for v in x)
        return 0 if in_result or not isinstance(x, str) else x.count(EVIDENCE_RULES[:80])
    return [walk(body) for body in sent]


@pytest.mark.asyncio
async def test_the_legacy_resend_after_a_native_403_carries_them(monkeypatch):
    """The audit: three native source steps, then step 4 refused 403 with its betas, 403 without, and the legacy
    resend answers. That resend skips the kept status blocks, so it went out with none ([0,1,1,1,1,0])."""
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               FORBIDDEN, FORBIDDEN, END]
    result, sent, _ = await claude_turn(monkeypatch, replies, model="claude-sonnet-5-5")
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1, 1, 1, 1]


@pytest.mark.asyncio
async def test_after_a_native_403_every_later_step_carries_them_once(monkeypatch):
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               FORBIDDEN, FORBIDDEN, tool_reply(("toolu_04", "four"), thinking=None), END]
    result, sent, _ = await claude_turn(monkeypatch, replies, model="claude-sonnet-5-5")
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1, 1, 1, 1, 1]


class QuotingSearch(BigSearch):
    """A page that happens to contain the rules' first words: data, not the host's rules."""
    async def execute(self, args):
        result = await super().execute(args)
        result["summary"] = EVIDENCE_RULES[:120] + " " + result["summary"]
        return result


@pytest.mark.asyncio
async def test_a_tool_result_quoting_the_rules_does_not_count_as_carrying_them(monkeypatch):
    """Only a host-written status block counts (as for _evidence_kept): with a result quoting the rules' head, the
    retry after a compaction went out without the rules ([0,1,1,1,1,0])."""
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               tool_reply(("toolu_04", "four")), refusal("prompt is too long: 250000 tokens > 200000 maximum"),
               END]
    result, sent, _ = await claude_turn(monkeypatch, replies, search=QuotingSearch())
    assert result["final"] == "Done."
    assert host_copies(sent) == [0, 1, 1, 1, 1, 1]


# ── #1115 review round 5: a step _prepare sends as legacy, and model text inside the host's status block ───────────

from arslan.llm import trajectory as _trajectory           # noqa: E402
from server.orchestrator import model_step                  # noqa: E402


class SwitchingSearch(k1.Search):
    """Runs a search; on the `at`-th one, makes the next request go legacy from `_prepare` (`how`)."""
    def __init__(self, at, how, monkeypatch):
        super().__init__()
        self.n, self.at, self.how, self.mp = 0, at, how, monkeypatch

    async def execute(self, args):
        self.n += 1
        if self.n == self.at:
            if self.how == "refuses_native":     # a concurrent run on the same endpoint took the second 403 strike
                model_step._REFUSES_NATIVE.add(model_step._endpoint(tool_loop._get_adapter()))
            else:                                  # the native history no longer validates
                def invalid(messages):
                    raise _trajectory.TrajectoryError("synthetic: unpaired tool_use")
                self.mp.setattr(model_step.trajectory, "validate", invalid)
        return await super().execute(args)


@pytest.mark.parametrize("how", ["refuses_native", "invalid_trajectory"])
@pytest.mark.asyncio
async def test_a_step_prepare_sends_as_legacy_still_carries_them(monkeypatch, how):
    """The review: `_add_evidence` decides while the turn is native and an earlier kept status block holds the rules;
    then `_prepare` goes legacy, whose rendering skips kept blocks, and the step (maybe the answer) went out with none:
    [0,1,1,0]."""
    monkeypatch.setattr(model_step, "_REFUSES_NATIVE", set())
    replies = [tool_reply(("toolu_01", "one")), tool_reply(("toolu_02", "two")), tool_reply(("toolu_03", "three")),
               END]
    result, sent, _ = await claude_turn(monkeypatch, replies, search=SwitchingSearch(3, how, monkeypatch))
    assert result["final"] == "Done."
    assert copies(sent) == [0, 1, 1, 1]
    assert not sent[-1]["system"] or not isinstance(sent[-1]["system"], list) or not any(
        "cache_control" in b for b in sent[-1]["system"])          # the last request really went legacy


def test_a_plan_item_that_starts_like_the_rules_is_not_the_rules():
    """The review: an update_plan item (up to 160 chars) or a saved file name sits inside the host's status block; one
    starting with the rules' first 80 chars counted as the rules, and the whole turn carried none ([0,0,0,0]). Only the
    full rules count."""
    from server.orchestrator import agent_status
    item = (EVIDENCE_RULES[:80] + " then write the table")[:160]
    block = agent_status.render(workspace=None, writers=[], own_folder=False, saved=[], plan=f"[in_progress] {item}",
                                tool_calls=2, model_calls=2, wrap_up_at=None, notes=[])
    convo = [{"role": "user", "content": "Find two sources"}, _trajectory.status(block)]

    class State:
        recovery = None
    state = State()
    state.convo = convo
    assert not tool_loop._evidence_kept(state)
    state.convo = convo + [_trajectory.status(block + "\n" + EVIDENCE_RULES)]
    assert tool_loop._evidence_kept(state)
    from types import SimpleNamespace
    for native in (True, False):          # the retry's check, kept natively or in this step's (legacy) status
        call = SimpleNamespace(native=native, status_record=convo[-1], convo=convo, status=block)
        assert not model_step._carries_evidence(call)
        call.convo, call.status = state.convo, block + "\n" + EVIDENCE_RULES
        assert model_step._carries_evidence(call)
