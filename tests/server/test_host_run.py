"""Host and spawn execution share real Run storage and cancellation semantics."""
import asyncio

import pytest
from sqlalchemy import select

from arslan.llm import usage_sink
from server.db.models import Run, RunStep
from server.services import execution_context, host_run, run_registry
from tests.server.conftest import SOON_S

pytestmark = pytest.mark.asyncio


async def test_host_run_persists_trace_usage_and_output(execution_db, monkeypatch):
    events = []

    async def body(emit):
        assert execution_context.current_run_id() is not None
        emit({"type": "stream_start", "source": "arslan"})
        emit({"type": "tool_call", "tool": "run_python", "args": {}})
        emit({"type": "tool_result", "tool": "run_python", "ok": True, "result": "42"})
        emit({"type": "stream_chunk", "content": "answer"})
        usage_sink.report(30)
        usage_sink.report_detail(tokens_in=20, tokens_out=10, model="test", provider="test")
        emit({"type": "stream_end", "message_id": None})
        return "answer"

    assert await host_run.execute("host-test", "question", events.append, body) == "answer"
    async with execution_db() as db:
        run = (await db.execute(select(Run))).scalar_one()
        steps = (await db.execute(select(RunStep))).scalars().all()
    assert run.kind == "host" and run.status == "completed"
    assert run.final_output == "answer" and run.task_tokens == 30
    assert (run.tokens_in, run.tokens_out) == (20, 10)
    assert len([e for e in events if e["type"] == "stream_start"]) == 1
    assert all(e["run_id"] == run.id for e in events)
    assert steps
    assert not run_registry.active_for("host-test")
    assert execution_context.current_run_id() is None


async def test_host_cancel_preserves_partial_and_caller(execution_db):
    entered = asyncio.Event()
    events = []

    async def body(emit):
        emit({"type": "stream_chunk", "content": "partial"})
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(host_run.execute("host-cancel", "question", events.append, body))
    await entered.wait()
    run_id = run_registry.active_for("host-cancel")[0]
    snapshot = run_registry.journal_snapshots("host-cancel")[0][1]
    assert snapshot[0]["run_id"] == run_id
    assert run_registry.cancel(run_id)
    assert await asyncio.wait_for(task, SOON_S) is None
    async with execution_db() as db:
        run = await db.get(Run, run_id)
    assert run.status == "cancelled" and run.final_output == "partial"
    assert events[-1] == {"type": "run_cancelled", "run_id": run_id, "by": "user"}
    assert not run_registry.active_for("host-cancel") and not run_registry._stopped


async def test_outer_cancel_is_not_swallowed(execution_db):
    entered = asyncio.Event()

    async def body(emit):
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(host_run.execute("outer-cancel", "question", lambda ev: None, body))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not run_registry.active_for("outer-cancel")


async def test_a_host_run_keeps_its_whole_input_cache_included(execution_db):
    """beta.4 (item 11): Anthropic's input_tokens leaves out cache reads and writes (run-914: 232 for 46 steps). The
    run keeps the provider's figure in `tokens_in` (priced as before) and the whole input in `input_total`."""
    async def body(emit):
        usage_sink.report_detail(tokens_in=232, tokens_out=900, model="claude-x", provider="anthropic",
                                 input_total=48_232, cache_read=46_000, cache_write=2_000)
        return "answer"

    await host_run.execute("host-cache", "question", lambda e: None, body)
    async with execution_db() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert (run.tokens_in, run.input_total, run.tokens_out) == (232, 48_232, 900)


OPUS = "claude-opus-5-5"
#: 232 uncached input, 2M cache reads, 100k cache writes (5 minutes), 900 output, at claude-opus-5-5's rates
#: ($4 in, $0.20 cache read, $5 cache write 5m, $20 out per million).
CACHED = {"input_tokens": 232, "cache_read_input_tokens": 2_000_000, "cache_creation_input_tokens": 100_000,
          "output_tokens": 900}
CACHED_USD = (232 * 4 + 2_000_000 * 0.20 + 100_000 * 5 + 900 * 20) / 1_000_000


async def test_a_host_run_keeps_its_price_by_cache_tier(execution_db):
    """beta.4 (#1299 follow-up): the run's dollars are its responses' prices by cache tier, as the chat footer
    sums them (`usage_sink.priced`); pricing `tokens_in` alone left out the cache reads and writes."""
    from arslan.llm import prices
    assert prices.usd_for_usage(OPUS, CACHED) == pytest.approx(CACHED_USD)

    async def body(emit):
        usage_sink.report_detail(tokens_in=232, tokens_out=900, model=OPUS, provider="anthropic",
                                 input_total=2_100_232, cache_read=2_000_000, cache_write=100_000,
                                 usd=prices.usd_for_usage(OPUS, CACHED))
        return "answer"

    await host_run.execute("host-usd", "question", lambda e: None, body)
    async with execution_db() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.usd == pytest.approx(CACHED_USD) and run.priced is True
    assert run.usd > 10 * prices.usd(OPUS, 232, 900)            # the old price, from tokens_in alone


async def test_an_estimated_host_run_keeps_no_price(execution_db):
    async def body(emit):
        usage_sink.report_detail(tokens_in=None, tokens_out=None, model=OPUS, provider="anthropic")
        return "answer"

    await host_run.execute("host-est", "question", lambda e: None, body)
    async with execution_db() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.usd is None and run.priced is True          # written with its price: unknown, not the token formula
