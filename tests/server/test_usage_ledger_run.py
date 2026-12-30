"""The run a helper call was made for, on its `usage_ledger` row (the progress page adds those rows to the run's own cost).
Named only where it is certain; and a helper's tokens are never also in the run's own figure, so the two can be added."""
import asyncio
from types import SimpleNamespace

from sqlalchemy import select

from arslan.llm import usage_sink
from server.db.models import ArslanMessage, Run, UsageLedger
from server.orchestrator import memory
from server.services import judgment, lessons, titler, turn_facts
from tests.server.conftest import MockAdapter
from tests.server.test_arslan_loop import settle_after_turn
from tests.server.test_judgment import _Adapter, judge_with  # noqa: F401  (the fixture)
from tests.server.test_judgment_run_id import _a_turn
from tests.server.test_usage_ledger import _ReportingAdapter


async def _ledger(maker) -> list[tuple]:
    async with maker() as db:
        return [(r.scope, r.run_id, r.tokens_total) for r in (await db.execute(
            select(UsageLedger).order_by(UsageLedger.id))).scalars()]


class _Turn(MockAdapter):
    """The answer's own model: 1,000 in, 10 out."""
    async def chat(self, *args, **kw):
        usage_sink.report_detail(tokens_in=1000, tokens_out=10, model="claude-x", provider="anthropic")
        usage_sink.report(1010)
        return await super().chat(*args, **kw)


async def test_a_turns_fact_reading_names_the_turn_and_is_not_in_the_turns_own_tokens(execution_db, monkeypatch):
    from server.orchestrator import tool_loop

    async def facts_model():
        return _ReportingAdapter(content='{"facts": []}')                 # 100 in, 40 out
    monkeypatch.setattr(turn_facts, "_get_adapter", facts_model)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _Turn(stream_chunks=["ok"], chat_content="ok"))
    ours = SimpleNamespace(setattr=lambda *a: None)                       # `_a_turn` would set a model that reports nothing
    first = await _a_turn("c1", "I moved to Lisbon", ours)
    await settle_after_turn()
    second = await _a_turn("c1", "And I like tea", ours)
    await settle_after_turn()
    await asyncio.gather(*list(lessons._background))
    assert [r for r in await _ledger(execution_db) if r[0] == "memory_facts"] == [
        ("memory_facts", first, 140), ("memory_facts", second, 140)]
    async with execution_db() as db:
        runs = {r.id: (r.tokens_in, r.tokens_out) for r in (await db.execute(select(Run))).scalars()}
    assert runs == {first: (1000, 10), second: (1000, 10)}


async def test_a_judgment_made_inside_a_run_is_ledgered_to_it_and_left_out_of_its_own_tokens(execution_db, judge_with):  # noqa: F811
    class Reports(_Adapter):
        async def chat(self, *args, **kw):
            usage_sink.report_detail(tokens_in=30, tokens_out=3, model="m", provider="p")
            usage_sink.report(33)
            return await super().chat(*args, **kw)
    judge_with(Reports())
    from server.services import execution_context
    with usage_sink.collecting(), execution_context.bind_run(9):
        usage_sink.report(500)
        await judgment.judge("memory.worth", {"candidate": "x"})
        assert usage_sink.total() == 500
    await judgment.judge("memory.worth", {"candidate": "y"})              # no run is certain: none is named
    assert [r[1:] for r in await _ledger(execution_db)] == [(9, 33), (None, 33)]


async def test_a_compaction_and_a_lesson_name_the_turn_they_follow(execution_db, monkeypatch):
    async def lesson_model():
        return _ReportingAdapter(content='{"skip": true}')
    monkeypatch.setattr(lessons, "_detour_adapter", lesson_model)
    monkeypatch.setattr(memory, "_get_adapter", lambda *a: _ReportingAdapter(content="summary"))
    async with execution_db() as db:
        db.add_all([ArslanMessage(conversation_id="c", role=role, content="word " * 400) for role in ("user", "arslan") * 3])
        await db.commit()
    with judgment.of_run(4):
        await memory.maybe_compact("c", budget=200)
        await lessons.detour_candidates([{"failed": {}, "worked": {}, "quirk": False}], "x", "c")
    assert {r[:2] for r in await _ledger(execution_db)} == {("memory", 4), ("lessons", 4)}


async def test_a_title_names_the_conversations_only_run_and_none_when_there_are_several(execution_db, monkeypatch):
    async def model(conversation_id):
        return _ReportingAdapter(content="A title")
    monkeypatch.setattr(titler, "_adapter", model)
    await titler.generate_title("hello", "none-yet")
    async with execution_db() as db:
        only = Run(conversation_id="one", user_message="hello")
        db.add_all([only, Run(conversation_id="two", user_message="a"), Run(conversation_id="two", user_message="b")])
        await db.commit()
        only_id = only.id
    for conversation_id in ("one", "two", None):
        await titler.generate_title("hello", conversation_id)
    assert [r[:2] for r in await _ledger(execution_db)] == [
        ("titler", None), ("titler", only_id), ("titler", None), ("titler", None)]

