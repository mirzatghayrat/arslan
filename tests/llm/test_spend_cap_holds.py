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
    assert "spend cap" in text and "write the report" in text and "a.md" in text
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
    from server.orchestrator import model_step, turn_answer
    budget = _spent(6.0)
    assert await limit_sent(DEAR, budget, max_tokens=128_000) < 128_000 and budget.usd_clamped
    with eb.scope(budget):
        assert turn_answer._why(SimpleNamespace(finish_reason="length"), []) == "spend"
        assert model_step.repeat_change(SimpleNamespace(), None) is None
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
