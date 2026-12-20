"""There is no dollar limit (removed in v0.1.67). What a run spends is still recorded and shown; tokens, model
requests, tool calls and time are what stop it. Data saved while there was one still loads, and a run it stopped can
go on under the limits that remain.
"""
import asyncio
import json
import math

import httpx
import pytest

from arslan import execution_budget as eb
from arslan.llm import prices, usage_sink
from arslan.models import LLMResponse


# -- what a run spends is recorded --------------------------------------------------------------------------------

def test_usage_reports_charge_the_runs_dollars():
    budget = eb.run_budget()
    with eb.scope(budget):
        usage_sink.report(100, charged=100, usd=0.25)
        usage_sink.report(100, charged=100, usd=None)                   # a real response with no price
        usage_sink.report(100)                                          # a report that says nothing of price
    assert (budget.usd, budget.unpriced_requests) == (0.25, 1)


async def test_a_claude_response_charges_its_price_by_cache_tier(monkeypatch):
    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    monkeypatch.setattr(prices, "PRICES", {"claude-x": (4.0, 20.0)})
    monkeypatch.setattr(prices, "CACHE_PRICES", {"claude-x": (0.4, 5.0, 8.0)})
    reply = {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Done."}],
             "usage": {"input_tokens": 100_000, "cache_read_input_tokens": 200_000,
                       "cache_creation_input_tokens": 0, "output_tokens": 10_000}}

    def handler(request):
        json.loads(request.content)
        return httpx.Response(200, json=reply)
    adapter = LLMAdapter("anthropic", "claude-x")
    adapter._provider = AnthropicProvider("claude-x", api_key="k", transport=httpx.MockTransport(handler))
    budget = eb.run_budget()
    with eb.scope(budget):
        await adapter.chat("S", "hi")
    assert budget.usd == pytest.approx(0.4 + 0.08 + 0.2)


def test_an_unpriced_response_is_counted_and_the_token_limit_still_holds():
    budget = eb.Budget(eb.Limits(tokens=100))
    budget.charge_usd(None)
    assert (budget.usd, budget.unpriced_requests) == (0.0, 1)
    budget.tokens = 100
    with pytest.raises(eb.BudgetExceeded, match="tokens"):
        budget.model_request(10)


def test_the_snapshot_carries_the_spend():
    budget = eb.run_budget()
    budget.charge_usd(0.5)
    budget.charge_usd(None)
    snap = budget.snapshot()
    assert snap["spend"] == {"usd": 0.5, "unpriced_requests": 1}
    restored = eb.Budget.from_snapshot(snap)
    assert (restored.usd, restored.unpriced_requests) == (0.5, 1)


# -- only the other limits stop a run -----------------------------------------------------------------------------

class _Spends:
    """A model that never finishes: each request is counted, costs $500 and `tokens`, takes `seconds`, and plans a
    new item (so the no-progress stop never ends the run first). With no tools left to call it answers."""

    def __init__(self, tokens=0, seconds=0.0):
        self.tokens, self.seconds, self.calls = tokens, seconds, 0

    async def chat(self, system, user, history=None, tools=None, **kw):
        eb.model_request(100)
        self.calls += 1
        await asyncio.sleep(self.seconds)
        eb.charge_tokens(self.tokens)
        eb.charge_usd(500.0)
        plan = {"items": [{"text": f"part {self.calls}", "status": "in_progress"}]}
        return LLMResponse(usage={}, content=None, tool_calls=[{
            "id": f"p{self.calls}", "type": "function", "function": {"name": "update_plan", "arguments": plan}}])


@pytest.mark.parametrize("limits, model, stopped_by, calls", [
    ({"tokens": 5_000}, _Spends(tokens=1_000), "tokens", 5),
    ({"model_requests": 4}, _Spends(), "model_requests", 4),
    ({"wall_seconds": 1.0}, _Spends(seconds=0.2), "wall_seconds", None),
], ids=["tokens", "requests", "time"])
async def test_a_run_far_past_the_old_cap_carries_on_until_another_limit_stops_it(monkeypatch, limits, model,
                                                                                  stopped_by, calls):
    from server.orchestrator import tool_loop
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)
    budget = eb.Budget(eb.Limits(**limits))

    async def tools():
        return [{"key": "update_plan", "description": "plan"}]

    async def made():
        return budget

    @eb.governed                                    # as a chat turn starts: it arms the wall clock
    async def turn():
        return await tool_loop.run_native(system="S", user_content="Plan it", history=[], emit=lambda e: None,
                                          on_chunk=lambda c: None, resolve_tools=tools)
    eb.use_budget_factory(made)
    try:
        if stopped_by == "wall_seconds":
            with pytest.raises(eb.BudgetExceeded, match=stopped_by):
                await turn()
        else:
            await turn()                            # a chat turn closes with what it did
    finally:
        eb.use_budget_factory(None)
    assert budget.stop_reason == stopped_by
    if calls:
        assert model.calls == calls
    assert budget.usd >= 1_000.0                    # past the $10 default and the $100 maximum there used to be


@pytest.mark.parametrize("name", ["model_requests", "tool_calls", "tokens", "wall_seconds"])
def test_each_soft_limit_wraps_a_run_up_and_money_never_does(name):
    budget = eb.run_budget()
    budget.charge_usd(1_000.0)
    assert not budget.soft_reached()
    soft = getattr(budget.soft, name)
    if name == "wall_seconds":
        budget.started -= soft
    else:
        setattr(budget, name, soft)
    assert budget.soft_reached()
    budget.check_request()                          # wrapping up, not stopped


@pytest.mark.parametrize("name", ["model_requests", "tool_calls", "tokens", "wall_seconds"])
def test_each_hard_limit_stops_a_run(name):
    budget = eb.run_budget()
    hard = getattr(budget.limits, name)
    assert hard == math.ceil(getattr(budget.soft, name) * eb.HARD_OVER_SOFT)
    if name == "wall_seconds":
        budget.started -= hard
    else:
        setattr(budget, name, hard)
    with pytest.raises(eb.BudgetExceeded, match=name):
        budget.tool() if name == "tool_calls" else budget.model_request(10)
    assert budget.stop_reason == name


# -- data saved while there was a dollar limit --------------------------------------------------------------------

def _stopped_by_money(**used) -> dict:
    """A budget as v0.1.66 saved it when its dollar limit stopped the run."""
    snap = eb.run_budget().snapshot()
    return {**snap, "used": {**snap["used"], **used}, "stop_reason": "usd", "monetary_limit": True,
            "spend": {"usd": 2.13, "usd_cap": 2.0, "unpriced_requests": 1}}


def test_an_old_snapshot_with_a_cap_loads_and_keeps_its_counts():
    old = _stopped_by_money(tokens=1234, model_requests=7)
    for snap in (old, {**old, "spend": {**old["spend"], "usd_cap": None}}, {**old, "stop_reason": None}):
        budget = eb.Budget.from_snapshot(snap)
        assert (budget.usd, budget.unpriced_requests, budget.tokens, budget.model_requests) == (2.13, 1, 1234, 7)
        assert budget.stop_reason is None
        assert budget.model_request(10) == 10
    before_spend = {k: v for k, v in old.items() if k != "spend"}
    assert eb.Budget.from_snapshot({**before_spend, "stop_reason": None}).usd == 0.0
    assert eb.Budget.from_snapshot({**old, "stop_reason": "tokens"}).stop_reason == "tokens"


async def test_a_task_the_old_limit_stopped_says_so_until_resumed_and_then_ends_on_another_limit(execution_db):
    """It goes on with its counts kept, and once tokens stop it, a further resume is refused: it can't go round."""
    from server.services.task_repository import Progress, TaskError, repository
    from tests.server.test_task_repository import spec
    old = _stopped_by_money(tokens=1234)
    async with repository() as repo:
        await repo.create(spec(), "conversation")
        row = await repo.get("task-one")
        old["id"] = row.budget["id"]
        old["limits"] = row.budget["limits"]
        await repo._advance(row, "state_changed", changes={"budget": old, "phase": "waiting_user",
                                                           "pause_reason": "task_budget_exhausted"})
    async with repository() as repo:
        shown = await repo.present(await repo.get("task-one"))
        assert (shown["budget"]["stop_reason"], shown["budget"]["spend"]["usd_cap"]) == ("usd", 2.0)
        started = await repo.start("task-one", shown["version"], explicit_resume=True)
    budget = eb.Budget.from_snapshot(started["budget"])
    assert (budget.stop_reason, budget.tokens, budget.usd) == (None, 1234, 2.13)
    budget.charge_usd(50.0)
    budget.tokens = budget.limits.tokens
    with pytest.raises(eb.BudgetExceeded, match="tokens"):
        budget.model_request(10)
    async with repository() as repo:
        await repo.checkpoint("task-one", started["state"]["run_id"], budget.snapshot(), Progress())
        ended = await repo.finish("task-one", started["state"]["run_id"], phase="waiting_user",
                                  reason="task_budget_exhausted")
        assert ended["budget"]["stop_reason"] == "tokens"
        with pytest.raises((TaskError, eb.BudgetExceeded), match="task_budget_exhausted|tokens"):
            await repo.start("task-one", ended["version"], explicit_resume=True)


async def test_a_task_past_its_token_limit_is_not_started_again(execution_db):
    from server.services.task_repository import TaskError, repository
    from tests.server.test_task_repository import spec
    budget = eb.run_budget()
    budget.tokens = eb.Limits().tokens
    async with repository() as repo:
        created = await repo.create(spec(), "conversation", budget_snapshot=budget.snapshot())
        with pytest.raises(TaskError, match="task_budget_exhausted"):
            await repo.start("task-one", created["version"])


def test_a_jobs_dollar_stop_shows_dollars():
    from server.services import background_jobs
    stop = background_jobs.budget_stop_of({"stop_reason": "usd", "spend": {"usd": 0.1149, "usd_cap": 0.1}},
                                          pause_reason="task_budget_exhausted", tier="standard")
    assert stop == {"reason": "usd", "used": "$0.11", "limit": "$0.10", "tier": "standard"}


@pytest.mark.parametrize("locale", ["en", "zh", "ja", "es", "de", "fr"])
async def test_a_job_stopped_by_the_old_limit_says_so_in_dollars(monkeypatch, locale):
    from server.services import background_jobs, runtime_messages

    async def selected():
        return locale
    monkeypatch.setattr(runtime_messages, "selected_locale", selected)
    job = background_jobs.Job(job_id="j", conversation_id="c", goal="collect prices", acceptance=[])
    job.budget_stop = {"reason": "usd", "used": "$0.11", "limit": "$0.10", "tier": "standard"}
    note = await background_jobs._budget_note(job)
    assert "$0.11" in note and "$0.10" in note and runtime_messages.render("budget_usd", locale) in note


# -- settings -----------------------------------------------------------------------------------------------------

async def test_stored_cap_settings_still_load_and_limit_nothing(client, monkeypatch):
    """The settings v0.1.66 stored stay in the table, unread. The window reads a missing switch as on, so GET says
    off."""
    from server.db import session as db_session
    from server.db.models import Setting
    from server.services import settings_service
    monkeypatch.setattr(db_session, "AsyncSessionLocal", client.db_maker)
    async with client.db_maker() as db:
        db.add_all([Setting(key="task_usd_cap", value="5"), Setting(key="task_usd_cap_enabled", value="true")])
        await db.commit()
    got = (await client.get("/api/v1/settings")).json()
    assert got["task_usd_cap_enabled"] is False and "task_usd_cap" not in got
    budget = await settings_service.run_budget_from_settings()
    budget.charge_usd(1_000.0)
    assert budget.soft == eb.tier_limits() and not budget.soft_reached() and budget.model_request(10) == 10


async def test_a_put_from_todays_window_with_the_cap_is_accepted_and_keeps_its_other_settings(client):
    from server.db.models import Setting
    r = await client.put("/api/v1/settings", json={"task_usd_cap": "5", "task_usd_cap_enabled": True,
                                                   "background_job_budget": "ample"})
    assert r.status_code == 200, r.text
    got = (await client.get("/api/v1/settings")).json()
    assert (got["background_job_budget"], got["task_usd_cap_enabled"]) == ("ample", False)
    async with client.db_maker() as db:
        assert await db.get(Setting, "task_usd_cap") is None
