"""The dollar cap holds per request: the output limit really sent never costs more than the money left (v0.1.67).

Before, the cap was read only before a request, and Claude's 128,000-token output limit made one reply of a dear model
cost about $5, so a task ended near $15. Now every request passes `execution_budget.model_request`, which cuts the limit
to what the money left pays for after this request's own input, leaves the price of a closing answer while the run is
not yet wrapping up, and sends nothing below a floor. Real Anthropic provider, fake HTTP transport; values synthetic.
"""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from arslan import execution_budget as eb
from arslan.llm import prices
from arslan.llm.providers.anthropic_provider import AnthropicProvider

DEAR, CHEAP = "claude-fable-5-1", "claude-sonnet-5-5"
USER = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "word " * 20_000}]     # ~25k tokens
REPLY = {"id": "m", "type": "message", "role": "assistant", "model": "m", "stop_reason": "end_turn",
         "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1}, "content": [{"type": "text", "text": "ok"}]}


def provider(model, sent):
    def handler(request):
        sent.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json=REPLY)
    return AnthropicProvider(model=model, api_key="k", transport=httpx.MockTransport(handler))


async def limit_sent(model, budget, *, messages=USER, **kw):
    """The max_tokens that went out for one request under `budget`; None when no request went out."""
    sent: list = []
    with eb.scope(budget):
        try:
            await provider(model, sent).chat(list(messages), **kw)
        except eb.BudgetExceeded:
            pass
    return sent[0] if sent else None


def worst_cost(model, limit, messages=USER):
    """What the request costs if the reply uses the whole limit, the input at the plain price."""
    return prices.usd(model, 26_000, limit)


@pytest.mark.parametrize("model, spent", [(DEAR, 0.0), (DEAR, 6.0), (CHEAP, 0.0), (CHEAP, 9.0)])
async def test_the_limit_sent_never_costs_more_than_the_money_left(model, spent):
    budget = eb.run_budget()
    budget.usd = spent
    sent = await limit_sent(model, budget, max_tokens=128_000)
    assert sent is not None and worst_cost(model, sent) <= 10.0 - spent


async def test_a_cheap_model_early_keeps_the_full_limit_and_a_dear_one_late_does_not():
    assert await limit_sent(CHEAP, eb.run_budget(), max_tokens=128_000) == 128_000
    late = await limit_sent(DEAR, _spent(6.0), max_tokens=128_000)
    assert 4_096 < late < 128_000


def _spent(usd, cap=10.0):
    budget = eb.run_budget(usd_cap=cap)
    budget.usd = usd
    return budget


async def test_exactly_at_the_floor_it_is_sent_and_one_token_below_it_is_not(monkeypatch):
    seen = []
    real = prices.request_price
    monkeypatch.setattr(prices, "request_price", lambda *a: seen.append(real(*a)) or seen[-1])
    await limit_sent(DEAR, eb.run_budget(), max_tokens=128_000)             # what this very request is priced at
    base, _, per = seen[0]
    at_floor = _spent(10.0 - base - 4_096 * per - 1e-9)     # all the money left pays for exactly the floor
    below = _spent(10.0 - base - 4_095 * per + 1e-9)
    assert await limit_sent(DEAR, at_floor, max_tokens=128_000) == 4_096
    assert await limit_sent(DEAR, below, max_tokens=128_000) is None
    assert below.stop_reason == "usd" and below.model_requests == 0


async def test_below_the_floor_no_request_is_sent_and_the_message_names_the_spend_cap():
    from server.orchestrator import tool_loop
    from server.services import runtime_messages
    budget = _spent(9.99)
    assert await limit_sent(DEAR, budget, max_tokens=128_000) is None
    state = SimpleNamespace(plan=SimpleNamespace(items=[{"text": "write the report", "status": "in_progress"}]),
                            tool_trace=[{"tool": "write_file", "args": {"path": "a.md"}, "result": {"ok": True}}])

    async def english():
        return "en"
    runtime_messages_selected = runtime_messages.selected_locale
    runtime_messages.selected_locale = english
    try:
        with eb.scope(budget):
            text = await tool_loop._budget_closing([], None, 0.0, state)
    finally:
        runtime_messages.selected_locale = runtime_messages_selected
    assert text.startswith("I stopped here: this turn reached its work limit (dollar limit).")    # the old closing
    assert "write the report" in text                                                            # the plan's open step
    assert "“continue”" in text and "Dollar limit per task" in text and "Settings → Advanced" in text
    assert "output limit" not in text and "progress" not in text


def test_every_language_names_the_setting_and_how_to_go_on():
    from server.services import runtime_messages
    label = {"en": "Dollar limit per task", "zh": "每个任务的美元上限", "ja": "タスクごとのドル上限",
             "es": "Límite en dólares por tarea", "de": "Dollar-Limit pro Aufgabe", "fr": "Plafond en dollars par tâche"}
    for locale, name in label.items():
        assert name in runtime_messages.render("cut_off_spend_go", locale)
        assert runtime_messages.render("cut_off_spend", locale) != "cut_off_spend"


async def test_a_repeat_after_a_cut_never_passes_the_money_left():
    """The raise of #1401 goes through the same place: asked for 128,000 late in a task, it is cut again."""
    budget = _spent(6.0)
    first = await limit_sent(DEAR, budget, max_tokens=16_384)
    raised = await limit_sent(DEAR, _spent(6.0), max_tokens=128_000)
    assert first == 16_384 and raised < 128_000 and worst_cost(DEAR, raised) <= 4.0 - 0.2


async def test_a_cut_made_by_the_money_is_a_spend_cut_and_is_not_repeated():
    from server.orchestrator import model_call, model_step, turn_answer
    budget = _spent(6.0)
    assert await limit_sent(DEAR, budget, max_tokens=128_000) < 128_000 and budget.usd_clamped
    budget.usd = 9.9                  # and now the money left does not pay for a closing answer
    with eb.scope(budget):
        assert turn_answer._why(SimpleNamespace(finish_reason="length"), []) == "spend"
        assert model_step.repeat_change(SimpleNamespace(), model_call.TurnRecovery()) is None
    plain = eb.run_budget()
    await limit_sent(DEAR, plain, max_tokens=16_384)
    with eb.scope(plain):
        assert turn_answer._why(SimpleNamespace(finish_reason="length"), []) == "cut"


async def test_a_run_ends_with_its_closing_answer_inside_the_cap_for_the_dearest_model():
    """Each request spends its whole limit, at the worst. The last one is the wrap-up and fits the cap."""
    budget, grants = eb.run_budget(), []
    sent: list = []
    with eb.scope(budget):
        while True:
            soft = budget.soft_reached()
            try:
                await provider(DEAR, sent).chat(list(USER), max_tokens=128_000)
            except eb.BudgetExceeded:
                break
            grants.append((sent[-1], soft))
            budget.charge_usd(worst_cost(DEAR, sent[-1]))
    assert budget.usd <= 10.0 and grants[-1][1] and grants[-1][0] >= 4_096
    assert len(grants) >= 3 and budget.stop_reason == "usd"


async def test_the_worst_total_before_and_after_for_the_dearest_model():
    """Default $10 cap, $50 per million output tokens, every request using its whole limit: the worst place to start
    a request is just under the cap. Before: about $16.7 (here); after: never over $10, from any start."""
    before = 10.0 - 0.01 + worst_cost(DEAR, 128_000)
    after = 0.0
    for tenths in range(0, 100):
        sent = await limit_sent(DEAR, _spent(tenths / 10), max_tokens=128_000)
        after = max(after, tenths / 10 + (worst_cost(DEAR, sent) if sent else 0.0))
    assert 16.0 < before < 17.0 and after <= 10.0


async def test_a_model_with_no_known_price_is_limited_by_tokens_only_as_before():
    budget = _spent(9.99)
    assert await limit_sent("some-unpriced-model", budget, max_tokens=128_000) == 128_000
    assert budget.usd_clamped is False


@pytest.mark.parametrize("model", [DEAR, CHEAP])
async def test_a_tighter_cap_holds_too(model):
    ping = USER[:1] + [{"role": "user", "content": "ping"}]
    sent = await limit_sent(model, _spent(0.0, cap=0.5), messages=ping, max_tokens=128_000)
    assert sent is not None and 4_096 <= sent < 128_000 and prices.usd(model, 100, sent) <= 0.5


async def test_two_helpers_asking_together_can_pass_the_cap_by_the_money_left_at_most():
    """Parallel requests of one budget (or of sub-sessions sharing a tree limit) read the same money left before either
    is charged, so together they may spend up to twice it. Each alone stays inside; the cap is passed by one request."""
    budget = _spent(6.0)
    sent: list = []
    with eb.scope(budget):
        await asyncio.gather(*(provider(DEAR, sent).chat(list(USER), max_tokens=128_000) for _ in range(2)))
    left = 4.0
    assert all(worst_cost(DEAR, n) <= left for n in sent) and sum(worst_cost(DEAR, n) for n in sent) <= 2 * left


async def test_a_shared_tree_limit_counts_too():
    budget = eb.run_budget()
    budget.shared_usd = (28.0, 30.0)               # the others spent $28 of the tree's $30
    sent = await limit_sent(DEAR, budget, max_tokens=128_000)
    assert sent is None or worst_cost(DEAR, sent) <= 2.0


async def test_no_cap_no_clamp():
    assert await limit_sent(DEAR, eb.run_budget(usd_cap=None), max_tokens=128_000) == 128_000


async def test_the_other_providers_pass_the_same_place():
    """OpenAI-compatible and Gemini requests are limited the same way (a priced model, late in a task)."""
    from arslan.llm.providers.gemini_provider import GeminiProvider
    from arslan.llm.providers.openai_provider import OpenAIProvider
    seen: list = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body.get("max_tokens") or body.get("max_completion_tokens")
                    or body["generationConfig"]["maxOutputTokens"])
        reply = ({"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                  "usage": {"prompt_tokens": 3, "completion_tokens": 1}} if "choices" not in request.url.path and
                 "generateContent" not in request.url.path else
                 {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]})
        return httpx.Response(200, json=reply)
    transport = httpx.MockTransport(handler)
    for make, out_price in ((lambda: OpenAIProvider(model="gpt-5.6-sol", api_key="k", transport=transport), 20e-6),
                            (lambda: GeminiProvider(model="gemini-2.5-pro", api_key="k", transport=transport), 10e-6)):
        seen.clear()
        with eb.scope(_spent(9.7, cap=10.0)):
            try:
                await make().chat(list(USER))
            except eb.BudgetExceeded:
                pass
        assert seen and seen[0] * out_price <= 0.3 and seen[0] < 65_536


async def test_the_run_wraps_up_early_when_the_money_left_pays_for_only_about_one_closing_answer():
    """A $0.50 cap on a dear model: a closing answer costs about $0.2, so wrap-up starts before cap / 1.5."""
    ping = USER[:1] + [{"role": "user", "content": "ping"}]
    for model, wraps in ((DEAR, True), (CHEAP, False)):
        budget = _spent(0.0, cap=0.5)
        await limit_sent(model, budget, messages=ping, max_tokens=128_000)
        budget.usd = 0.2                                  # under 0.5 / 1.5
        assert budget.soft_reached() is wraps


# --- review of #1403: answers cut with money left, blame, messages sent mid-turn, cards, every path -------------

BIG = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "word " * 100_000}]     # ~125k tokens


def _cut_provider(model, sent, out):
    """Replies cut at the limit: `out(limit)` output tokens, then a finished reply for a continuation."""
    def handler(request):
        limit = json.loads(request.content)["max_tokens"]
        sent.append(limit)
        cut = len(sent) == 1
        return httpx.Response(200, json={**REPLY, "stop_reason": "max_tokens" if cut else "end_turn",
                                         "usage": {"input_tokens": 3, "output_tokens": out(limit) if cut else 5}})
    return AnthropicProvider(model=model, api_key="k", transport=httpx.MockTransport(handler))


async def _recover(budget, sent, *, after=None):
    from server.orchestrator import model_call, model_step
    p = _cut_provider(DEAR, sent, lambda limit: limit)
    with eb.scope(budget):
        first = await p.chat(list(BIG), max_tokens=128_000)
        budget.note_output(first.usage["output_tokens"])
        if after:
            after(budget)
        state = model_call.TurnRecovery()
        adapter = SimpleNamespace(_provider=SimpleNamespace(output_ceiling=128_000, max_tokens=8_192,
                                                            streamed_max_tokens=128_000))

        async def request(extra=None, max_tokens=None):
            return await p.chat(list(BIG) + (extra or []), max_tokens=max_tokens)
        return await model_step._recover_truncation(adapter, first, request, state, lambda: 100.0)


async def test_an_answer_cut_by_the_money_is_continued_while_a_closing_answer_is_affordable():
    """A dear model with 125k tokens of context, $5 spent: the first limit is cut by the money, and the cut answer
    is still continued (before this PR it was); every limit sent stays inside the money left."""
    sent: list = []
    budget = _spent(4.66)
    resp = await _recover(budget, sent)
    assert len(sent) == 2 and resp.finish_reason == "stop"
    assert all(worst_cost(DEAR, n, BIG) <= 10.0 - 4.66 for n in sent) and sent[0] < 128_000


async def test_with_no_money_for_a_closing_answer_the_cut_answer_is_not_continued():
    sent: list = []
    resp = await _recover(_spent(4.66), sent, after=lambda b: setattr(b, "usd", 9.5))
    assert len(sent) == 1 and resp.finish_reason == "length"


async def test_a_reply_that_ended_at_the_endpoints_own_lower_limit_is_not_blamed_on_the_money():
    from server.orchestrator import model_step, turn_answer
    sent: list = []
    budget = _spent(3.0)
    p = _cut_provider(DEAR, sent, lambda limit: 16_384)
    with eb.scope(budget):
        first = await p.chat(list(BIG), max_tokens=128_000)
        assert budget.usd_clamped and sent[0] > 16_384
        budget.note_output(first.usage["output_tokens"])        # what the adapter does with every reply
        assert turn_answer._why(SimpleNamespace(finish_reason="length"), []) == "cut"
        assert model_step._output_clamped() is False
        budget.note_output(sent[0])                              # a reply that used up what the money allowed
        budget.last_output_clamped = budget.usd_clamped = True
        assert turn_answer._why(SimpleNamespace(finish_reason="length"), []) == "spend"


async def test_the_adapter_tells_the_budget_how_much_the_reply_used():
    from arslan.llm.adapter import LLMAdapter
    sent: list = []
    adapter = LLMAdapter("anthropic", DEAR, api_key="k")
    adapter._provider = _cut_provider(DEAR, sent, lambda limit: 16_384)
    budget = _spent(3.0)
    with eb.scope(budget):
        await adapter.chat("SYS", "word " * 100_000, max_tokens=128_000)
    assert sent[0] > 16_384 and budget.last_output_clamped is False and budget.usd_clamped is False


def test_a_message_sent_mid_turn_is_not_read_when_its_request_would_not_go():
    """Before it is marked read, the same money check the request itself will meet: a stop here hands it back."""
    from server.orchestrator import tool_loop
    budget = _spent(9.0)
    budget.closing_usd = 2.0                       # the price of a closing answer at the last request
    with pytest.raises(eb.BudgetExceeded):
        tool_loop._check_before_steers(budget)
    enough = _spent(5.0)
    enough.closing_usd = 2.0
    tool_loop._check_before_steers(enough)         # money enough: it goes


def test_a_job_card_names_the_money_and_the_real_amount():
    from server.services import background_jobs
    base = {"limits": {}, "used": {}, "soft_limits": {}, "stop_reason": None}
    stopped = background_jobs.budget_stop_of({**base, "stop_reason": "usd", "spend": {"usd": 7.6, "usd_cap": 10.0}},
                                             pause_reason="task_budget_exhausted", tier="standard")
    assert stopped["used"] == "$7.60" and stopped["limit"] == "$10.00"
    early = background_jobs.budget_stop_of(
        {**base, "spend": {"usd": 4.7, "usd_cap": 10.0, "closing_usd": 2.7}},
        pause_reason="task_budget_exhausted", tier="standard")
    assert early["reason"] == "usd" and early["used"] == "$4.70" and early["limit"] == "$10.00"     # the real cap


def test_the_money_left_survives_a_restart_with_the_closing_price():
    budget = eb.run_budget()
    budget.usd, budget.closing_usd = 4.7, 2.7
    assert eb.Budget.from_snapshot(budget.snapshot()).soft_reached()


async def test_every_path_that_sends_a_charged_request_passes_the_price_check(monkeypatch):
    """One test for all: each entry point of each provider, and the native searches, with $0.30 left on a dear model,
    sends a limit its money pays for (a path that skipped the price check would send its full default)."""
    from arslan.llm import anthropic_search, deepseek_search
    from arslan.llm.providers.gemini_provider import GeminiProvider
    from server.registry import search_providers
    sent: list = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body.get("max_tokens") or body.get("max_completion_tokens")
                    or body["generationConfig"]["maxOutputTokens"])
        return httpx.Response(500, json={})
    transport = httpx.MockTransport(handler)
    ping = [{"role": "user", "content": "ping"}]
    from arslan.llm.providers.openai_provider import OpenAIProvider
    anth = lambda: AnthropicProvider(model=DEAR, api_key="k", transport=transport)      # noqa: E731
    oai = lambda: OpenAIProvider(model="gpt-5.6-sol", api_key="k", transport=transport)  # noqa: E731
    gem = lambda: GeminiProvider(model="gemini-2.5-pro", api_key="k", transport=transport)  # noqa: E731

    async def drain(provider):
        async for _ in provider.chat_stream(list(ping)):
            pass
    paths = [(anth, 50e-6, lambda p: p.chat(list(ping))), (anth, 50e-6, lambda p: p.chat(list(ping), stream=True)),
             (anth, 50e-6, drain), (oai, 20e-6, lambda p: p.chat(list(ping))), (oai, 20e-6, drain),
             (gem, 10e-6, lambda p: p.chat(list(ping))), (gem, 10e-6, lambda p: p.chat(list(ping), stream=True)),
             (gem, 10e-6, drain)]
    for make, out_price, call in paths:
        sent.clear()
        with eb.scope(_spent(9.7)):
            try:
                await call(make())
            except Exception:       # noqa: BLE001 — the fake endpoint answers 500; only the limit sent matters
                pass
        assert sent and sent[0] * out_price <= 0.3, (make, call, sent)
    asked: list = []

    async def fake_search(*_a, max_tokens, **_k):
        asked.append(max_tokens)
        return {}
    for module, provider_class in ((anthropic_search, search_providers.AnthropicNativeProvider),
                                   (deepseek_search, search_providers.DeepSeekNativeProvider)):
        monkeypatch.setattr(module, "native_search", fake_search)
        monkeypatch.setattr(search_providers, "_account_usage", lambda *a, **k: None)
        asked.clear()
        with eb.scope(_spent(9.9999)):          # $0.0001 left: the 2,048 a search asks for is not affordable
            try:
                await provider_class("http://x", "k").search("q")
            except (eb.BudgetExceeded, Exception):      # noqa: BLE001
                pass
        assert asked == [] or asked[0] < provider_class.MAX_TOKENS


async def test_gemini_thinking_counts_as_output_when_the_reply_is_blamed():
    """Gemini reports thinking apart from the answer; a reply that spent the money's limit on thinking is the money's."""
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.providers.gemini_provider import GeminiProvider
    seen: list = []

    def handler(request):
        limit = json.loads(request.content)["generationConfig"]["maxOutputTokens"]
        seen.append(limit)
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": "x"}]},
                                                         "finishReason": "MAX_TOKENS"}],
                                         "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5,
                                                           "thoughtsTokenCount": limit - 5}})
    adapter = LLMAdapter("gemini", "gemini-2.5-pro", api_key="k")
    adapter._provider = GeminiProvider(model="gemini-2.5-pro", api_key="k", transport=httpx.MockTransport(handler))
    budget = _spent(9.7)
    with eb.scope(budget):
        await adapter.chat("SYS", "ping")
    assert seen[0] < 65_536 and budget.usd_clamped and budget.last_output_clamped
