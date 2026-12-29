"""T1 (the user's decision, 2026-12-12): tool results are kept the way Claude Code keeps them.

Within a turn nothing is cleared or trimmed until the request nears the model's window (Claude: the API's context
editing; every other provider: the tool loop's local bound, by the same numbers). Across turns the history replays what
the earlier turns' calls returned, not an outcome line, while it fits; near the limit the oldest results go first, and
compaction folds the oldest turns. What came from outside stays framed as outside content. Synthetic data only.
"""
import asyncio
import json

import pytest
from sqlalchemy import select

from arslan.context_budget import estimate_tokens
from arslan.llm import model_windows
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from server.db.models import ArslanMessage, ArslanSummary
from server.orchestrator import arslan, context_window, memory, tool_loop, turn_tools, untrusted
from server.services import turn_facts

PAGE = "Moonlit harbor ferry timetable: the 07:40 boat leaves from pier nine. "
LISTING = ["harbor-notes.md", "ferry-plan.md"]


# ── within a turn ──────────────────────────────────────────────────────────────────────────────────────────────────

def _clearing(model):
    provider = AnthropicProvider(model, api_key="k")
    messages = provider.build_trajectory_messages("S", [{"role": "user", "content": "hi"}])
    tools = [{"type": "function", "function": {"name": "web_search", "description": "d",
                                               "parameters": {"type": "object"}}}]
    return provider._payload(messages, 0.7, tools)["context_management"]["edits"][0]


@pytest.mark.parametrize("model, trigger, at_least", [
    ("claude-fable-5-2", 400_000, 100_000),        # W3: 1M at a flat price
    ("claude-opus-5-5", 400_000, 100_000),
    ("claude-haiku-5-5", 160_000, 40_000),         # 1M, but dearer past 100k input tokens
    ("claude-opus-4-5", 160_000, 40_000),          # 200k: 80% of the window, a quarter of that at once
])
def test_claudes_clearing_follows_the_model(model, trigger, at_least):
    edit = _clearing(model)
    assert edit["trigger"] == {"type": "input_tokens", "value": trigger}
    assert edit["clear_at_least"] == {"type": "input_tokens", "value": at_least}
    assert edit["keep"] == {"type": "tool_uses", "value": model_windows.KEEP_TOOL_USES} and model_windows.KEEP_TOOL_USES > 6


def test_only_anthropics_own_clearing_moved():
    """W3: the bound for local trimming stays at the shared cap on a 1M window (Gemini's price tier)."""
    assert model_windows.in_turn_trigger(1_048_576) == model_windows.IN_TURN_CAP == 160_000
    assert model_windows.clear_at_least(1_048_576) == 40_000


class _Deepseek:
    model, report_provider, base_url = "deepseek-chat", "deepseek", "https://api.deepseek.com"


def _state(convo):
    from server.orchestrator.turn_state import TurnState
    state = TurnState()
    state.adapter, state.convo, state.tool_trace, state.wired_keys = _Deepseek(), convo, [], set()
    state.pending_feedback, state.history_compacted, state.system, state.schemas = 0, False, "SYS", []
    state.recovery = type("R", (), {"legacy": False})()
    return state


def _results(count, chars):
    """`count` call groups of about `chars` characters of English each (a quarter as many estimated tokens)."""
    from arslan.llm import trajectory
    convo = [trajectory.request("research")]
    for i in range(count):
        convo.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]})
        convo.append(trajectory.tool_result(f"c{i}", "web_search", f"r{i} " + "word " * (chars // 5)))
    return convo


def test_another_provider_keeps_the_turns_results_until_it_nears_the_window():
    """DeepSeek (128k, no server-side clearing): 200k characters of English results (about 50k tokens) were trimmed
    at 64k characters; now they are kept, as Claude keeps them."""
    convo = _results(20, 10_000)
    state = _state(list(convo))
    tool_loop._fit_history(state, notes := [])
    assert len(state.convo) == len(convo) and not state.history_compacted and notes == []


def test_near_the_window_it_trims_a_lot_at_once_oldest_first():
    from server.orchestrator.model_step import _rendered_tokens
    convo = _results(30, 16_000)                    # about 120k estimated tokens: past 80% of 128k
    state = _state(list(convo))
    tool_loop._fit_history(state, [])
    bound = model_windows.in_turn_trigger(128_000)
    kept = _rendered_tokens(state.convo)
    assert state.history_compacted and kept <= bound - model_windows.clear_at_least(128_000) + 100
    assert state.convo[-1] is convo[-1] and convo[1] not in state.convo          # the oldest went, the newest stayed


# ── across turns ───────────────────────────────────────────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, content=None, tool_calls=None):
        self.content, self.tool_calls = content, tool_calls or []


class _Scripted:
    """chat()-based adapter: its replies in order; what each request carried."""

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        self.calls.append({"system": system, "user": user, "history": history})
        return self.replies.pop(0)


def _call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


class _Page:
    async def execute(self, args):
        return {"ok": True, "url": args["url"], "text": PAGE * 3}


class _Listing:
    async def execute(self, args):
        return {"ok": True, "entries": LISTING}


async def _two_turns(monkeypatch):
    from server.registry import executors
    adapter = _Scripted([
        _Resp(None, [_call("c1", "web_extract", {"url": "https://ferry.test/timetable"}),
                     _call("c2", "list_dir", {"path": "harbor"})]),
        _Resp("The first boat is at 07:40."),
        _Resp("Yes, from pier nine."),
    ])
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Page())
    monkeypatch.setitem(executors.EXECUTORS, "list_dir", _Listing())

    async def tools():
        return [{"key": "web_extract", "description": "read a page"}, {"key": "list_dir", "description": "list"}]

    async def no_facts(conversation_id, message):
        return []
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(turn_facts, "extract", no_facts)
    await arslan.handle_user_message("t1-two", "when is the first ferry?", lambda event: None)
    second = len(adapter.calls)
    await arslan.handle_user_message("t1-two", "and from which pier?", lambda event: None)
    return adapter.calls[second:]


def _sent_text(call):
    return json.dumps([call["history"], call["user"]], ensure_ascii=False)


async def test_turn_two_carries_what_turn_ones_calls_returned(execution_db, monkeypatch):
    requests = await _two_turns(monkeypatch)
    text = _sent_text(requests[0])
    assert "pier nine" in text and "ferry-plan.md" in text          # the results, not "web_extract …: ok"
    assert "harbor-notes.md" in text


async def test_an_outside_result_stays_framed_in_the_history(execution_db, monkeypatch):
    requests = await _two_turns(monkeypatch)
    history = [m for m in requests[0]["history"] if m.get("role") == "assistant"]
    replay = next(m["content"] for m in history if PAGE.strip() in str(m["content"]))
    opened = replay.index(untrusted.DELIM_OPEN)
    assert opened < replay.index("pier nine") < replay.index(untrusted.DELIM_CLOSE)
    assert turn_tools.CARRIED_OUTSIDE in replay
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(
            ArslanMessage.conversation_id == "t1-two", ArslanMessage.role == "arslan"))).scalars().first()
    assert "pier nine" not in row.content and "pier nine" not in row.display_content   # readers see the reply only


async def test_a_turn_whose_history_carries_outside_content_starts_marked(monkeypatch):
    adapter = _Scripted([_Resp("ok")])
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    stored = turn_tools.results([{"tool": "web_extract", "args": {"url": "https://ferry.test"},
                                  "result": {"ok": True}, "sent": untrusted.wrap_external(PAGE)}])
    row = type("Row", (), {"role": "arslan", "content": "Done.", "display_content": "Done.", "tool_results": stored})()
    history = [{"role": "user", "content": "q"}, {"role": "assistant", "content": memory._replayed(row)}]

    async def resolve():
        return []
    result = await tool_loop.run_native(system="s", user_content="and?", history=history, emit=lambda e: None,
                                        on_chunk=lambda c: None, resolve_tools=resolve)
    assert result["external_seen"] is True


def test_memory_and_screen_results_are_never_stored_and_a_long_one_is_cut_with_a_way_back():
    trace = [
        {"tool": "recall", "args": {"query": "q"}, "result": {"ok": True}, "sent": "MEMORY-TEXT"},
        {"tool": "desktop_look", "args": {"app": "Notes"}, "result": {"ok": True}, "sent": "SCREEN-TEXT"},
        {"tool": "read_file", "args": {"path": "big.txt"}, "result": {"ok": True},
         "sent": untrusted.wrap_tool_output("A" * 30_000 + "TAIL-END")},
    ]
    stored = turn_tools.results(trace)
    assert "MEMORY-TEXT" not in stored and "SCREEN-TEXT" not in stored
    rows = turn_tools.parsed(stored)
    assert "recall" not in [row["tool"] for row in rows]      # P3-2: a memory tool keeps no row at all
    body = rows[-1]["body"]
    assert len(body) <= turn_tools.STORED_RESULT_CHARS + 200 and body.endswith(untrusted.TOOL_CLOSE)
    assert "TAIL-END" in body and "read_file path=big.txt again" in body


def test_one_turns_stored_results_are_capped_newest_first():
    trace = [{"tool": "read_file", "args": {"path": f"f{i}"}, "result": {"ok": True},
              "sent": f"<{i}>" + "z" * 19_000} for i in range(12)]
    rows = turn_tools.parsed(turn_tools.results(trace))
    kept = [i for i, row in enumerate(rows) if row["body"]]
    assert kept == list(range(12 - len(kept), 12)) and 0 < len(kept) < 12
    assert sum(len(rows[i]["body"]) for i in kept) <= turn_tools.STORED_TURN_CHARS


# ── near the limit ─────────────────────────────────────────────────────────────────────────────────────────────────

async def _seed(cid, turns, *, start=0, body_words=600):
    for i in range(start, start + turns):
        await memory.add_message(cid, "user", f"question {i}")
        trace = [{"tool": "read_file", "args": {"path": f"doc{i}.md"}, "result": {"ok": True},
                  "sent": untrusted.wrap_tool_output(f"RESULT-{i} " + "word " * body_words)}]
        await memory.add_message(cid, "arslan", f"answer {i}\n\n{turn_tools.block(trace)}", display_content=f"answer {i}",
                                 tool_results=turn_tools.results(trace))


async def test_the_history_carries_every_turns_results_while_it_fits(execution_db):
    await _seed("t1-fit", 5)
    history = (await memory.assemble_working_context("t1-fit", budget=20_000))["history"]
    assert all(f"RESULT-{i} " in json.dumps(history) for i in range(5))


async def test_over_the_budget_the_oldest_turns_results_go_first(execution_db):
    await _seed("t1-over", 5)                                  # about 770 estimated tokens a turn
    ctx = await memory.assemble_working_context("t1-over", budget=2_200)
    replies = [m["content"] for m in ctx["history"] if m["role"] == "assistant"]
    assert len(replies) == 5                                  # every turn still there, with its outcome line
    assert all(f"read_file path=doc{i}.md" in replies[i] for i in range(5))
    carried = [i for i in range(5) if f"RESULT-{i} " in replies[i]]
    assert carried and carried == list(range(5 - len(carried), 5)) and len(carried) < 5 and ctx["truncated"]


class _Summarizer:
    def __init__(self):
        self.calls = []

    async def chat(self, system, user, **kwargs):
        self.calls.append(user)
        return type("Reply", (), {"content": "Goal: g\nProgress: p\nDecisions: d\nFiles touched: f\nNext steps: n"})()


async def test_compaction_waits_for_the_limit_then_folds_the_oldest_turns(execution_db, monkeypatch):
    summarizer = _Summarizer()
    monkeypatch.setattr(memory, "_get_adapter", lambda *_: summarizer)
    await _seed("t1-compact", 4)                               # about 3,100 tokens with the results: under 75% of 6k
    await memory.maybe_compact("t1-compact", budget=6_000)
    assert summarizer.calls == []
    await _seed("t1-compact", 4, start=4)                      # past it
    await memory.maybe_compact("t1-compact", budget=6_000)
    assert len(summarizer.calls) == 1
    assert "question 0" in summarizer.calls[0] and "RESULT-0" not in summarizer.calls[0]   # folded by outcome lines
    async with execution_db() as db:
        cutoff = (await db.execute(select(ArslanSummary.up_to_message_id))).scalar_one()
        rows = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1-compact",
                                                             ArslanMessage.role == "arslan"))).scalars().all()
    assert all(row.tool_results is None for row in rows if row.id <= cutoff)            # the folded ones dropped
    assert all(row.tool_results for row in rows if row.id > cutoff)
    history = (await memory.assemble_working_context("t1-compact", budget=6_000))["history"]
    assert "RESULT-0 " not in json.dumps(history) and "question 7" in json.dumps(history)


def test_the_history_budget_is_by_the_window_for_every_provider():
    assert context_window.history_budget(128_000) == 51_200
    assert context_window.history_budget(200_000) == 80_000
    assert context_window.history_budget(1_048_576) == context_window.CAP == 80_000
    assert context_window.history_budget(context_window.LOCAL_WINDOW) == 3_276


async def test_migration_0108_adds_the_columns_once(execution_db):
    from server.db.migrations.versions._0108_message_tool_results import upgrade_sync

    def columns(c):
        return [r[1] for r in c.exec_driver_sql("PRAGMA table_info(arslan_messages)")]
    async with execution_db.kw["bind"].begin() as conn:
        for column in ("tool_results", "native_turn", "native_receipt"):      # a database from before 0108
            await conn.exec_driver_sql(f"ALTER TABLE arslan_messages DROP COLUMN {column}")
        assert not {"tool_results", "native_turn", "native_receipt"} & set(await conn.run_sync(columns))
        await conn.run_sync(upgrade_sync)
        await conn.run_sync(upgrade_sync)
        cols = await conn.run_sync(columns)
    assert [cols.count(c) for c in ("tool_results", "native_turn", "native_receipt")] == [1, 1, 1]


# ── T1b: earlier turns natively, byte for byte, to the model that ran them ─────────────────────────────────────────

def _use(call_id, url):
    return {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 10, "output_tokens": 5},
            "content": [{"type": "thinking", "thinking": "", "signature": f"sig-{call_id}"},
                        {"type": "tool_use", "id": call_id, "name": "web_extract", "input": {"url": url}}]}


def _end(text):
    return {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5},
            "content": [{"type": "text", "text": text}]}


def _claude(monkeypatch, sent, replies, model="claude-opus-5-5"):
    import httpx

    from arslan.llm.adapter import LLMAdapter
    from server.registry import executors

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))
    adapter = LLMAdapter("anthropic", model)
    adapter._provider = AnthropicProvider(model, api_key="k", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Page())

    async def tools():
        return [{"key": "web_extract", "description": "read a page"}]

    async def no_facts(conversation_id, message):
        return []
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(turn_facts, "extract", no_facts)


def _unmarked(value):
    if isinstance(value, dict):
        return {k: _unmarked(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_unmarked(v) for v in value]
    return value


async def _claude_turn_one(monkeypatch, cid, sent):
    from arslan.llm import param_heal
    param_heal.forget()
    _claude(monkeypatch, sent, [_use("toolu_01", "https://ferry.test/a"), _use("toolu_02", "https://ferry.test/b"),
                                _end("The first boat is at 07:40.")])
    await arslan.handle_user_message(cid, "when is the first ferry?", lambda event: None)
    return len(sent)


async def test_turn_two_starts_with_turn_ones_last_request_byte_for_byte(execution_db, monkeypatch):
    """Same endpoint, model and key: the new turn's first request is turn 1's last request, then turn 1's answer and
    the new message, so the prompt cache reads all of turn 1 (Claude Code's append-only conversation)."""
    sent: list[dict] = []
    first = await _claude_turn_one(monkeypatch, "t1b-same", sent)
    _claude(monkeypatch, sent, [_end("From pier nine.")])
    await arslan.handle_user_message("t1b-same", "and from which pier?", lambda event: None)
    last, opening = _unmarked(sent[first - 1]), _unmarked(sent[first])
    assert opening["system"] == last["system"] and opening["tools"] == last["tools"]
    prefix = opening["messages"][:len(last["messages"])]
    assert json.dumps(prefix, sort_keys=True) == json.dumps(last["messages"], sort_keys=True)
    after = opening["messages"][len(last["messages"]):]
    assert after[0]["role"] == "assistant" and "07:40" in json.dumps(after[0])
    assert after[-1]["role"] == "user" and "which pier" in json.dumps(after[-1])
    # and again a turn later, when turn 1's reply no longer ends the history (no cache marker on it): same bytes
    second = len(sent)
    _claude(monkeypatch, sent, [_end("Bring a coat.")])
    await arslan.handle_user_message("t1b-same", "anything else?", lambda event: None)
    last, opening = _unmarked(sent[second - 1]), _unmarked(sent[second])
    assert opening["messages"][:len(last["messages"])] == last["messages"]


async def test_another_model_gets_turn_one_as_text(execution_db, monkeypatch):
    """Another model (or endpoint, or key): turn 1's messages never go to it natively (thinking blocks and tool ids are
    the first model's); it gets the text replay, results included, framed as outside content."""
    sent: list[dict] = []
    first = await _claude_turn_one(monkeypatch, "t1b-other", sent)
    _claude(monkeypatch, sent, [_end("From pier nine.")], model="claude-sonnet-5-5")
    await arslan.handle_user_message("t1b-other", "and from which pier?", lambda event: None)
    opening = json.dumps(sent[first]["messages"], ensure_ascii=False)
    assert '"tool_use"' not in opening and "sig-toolu_01" not in opening
    assert "pier nine" in opening and untrusted.DELIM_OPEN in opening


async def test_a_store_write_the_receipt_doesnt_hold_keeps_turn_one_native(execution_db, monkeypatch):
    """Turn 1's receipt names what its context carried (here: nothing from the stores). A write it doesn't hold (a
    collection, a chunk, a practice: after-turn extraction or another conversation) leaves it current: turn 2 still
    reads it from the cache (max review of #1302: the store-wide digest sent it as text)."""
    from server.db.models import Collection, KnowledgeChunk, Lesson
    sent: list[dict] = []
    first = await _claude_turn_one(monkeypatch, "t1b-unrelated", sent)
    async with execution_db() as db:
        collection = Collection(name="harbor docs")
        db.add(collection)
        await db.flush()
        db.add(KnowledgeChunk(collection_id=collection.id, source="harbor.md", chunk_index=0, text="tides"))
        db.add(Lesson(situation="harbor", advice="check tides", polarity="do", source="detour", status="active"))
        await db.commit()
    _claude(monkeypatch, sent, [_end("From pier nine.")])
    await arslan.handle_user_message("t1b-unrelated", "and from which pier?", lambda event: None)
    assert '"tool_use"' in json.dumps(sent[first]["messages"])


@pytest.mark.parametrize("changed", ["card", "rules"])
async def test_another_card_or_folder_rules_send_turn_one_as_text(execution_db, monkeypatch, changed):
    """The project card and folder rules ride in each turn's context: a turn shown other ones than this turn's goes
    as text, which never carries them (max review of #1302, P3)."""
    from server.services import folder_rules
    texts = {"card": ["Card: harbor project A", "Card: harbor project B"], "rules": ["Rule: be brief", "Rule: be long"]}
    turn = {"n": 0}

    async def with_card(facts):
        return facts, texts["card"][turn["n"]] if changed == "card" else "Card: same"

    async def for_turn(conversation_id):
        return (texts["rules"][turn["n"]] if changed == "rules" else "Rule: same"), 0
    monkeypatch.setattr(arslan, "_with_project_card", with_card)
    monkeypatch.setattr(folder_rules, "for_turn", for_turn)
    sent: list[dict] = []
    first = await _claude_turn_one(monkeypatch, f"t1b-{changed}", sent)
    turn["n"] = 1
    _claude(monkeypatch, sent, [_end("From pier nine.")])
    await arslan.handle_user_message(f"t1b-{changed}", "and from which pier?", lambda event: None)
    opening = json.dumps(sent[first]["messages"], ensure_ascii=False)
    assert '"tool_use"' not in opening and "pier nine" in opening
    assert texts[changed][0] not in opening                 # turn 1's context doesn't come back


async def test_a_result_past_the_stored_cap_keeps_the_turn_as_text(execution_db, monkeypatch):
    sent: list[dict] = []

    class _Long:
        async def execute(self, args):
            return {"ok": True, "url": args["url"], "text": "harbor " * 4_000}       # 28k characters
    from arslan.llm import param_heal
    param_heal.forget()
    _claude(monkeypatch, sent, [_use("toolu_01", "https://ferry.test/a"), _end("Done.")])
    from server.registry import executors
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Long())
    await arslan.handle_user_message("t1b-long", "read it", lambda event: None)
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-long",
                                                            ArslanMessage.role == "arslan"))).scalars().one()
    assert row.native_turn is None and row.tool_results            # the text replay, cut to its cap, still goes


async def test_compaction_drops_the_native_messages_of_the_turns_it_folds(execution_db, monkeypatch):
    sent: list[dict] = []
    await _claude_turn_one(monkeypatch, "t1b-fold", sent)
    summarizer = _Summarizer()
    monkeypatch.setattr(memory, "_get_adapter", lambda *_: summarizer)
    await _seed("t1b-fold", 6)
    async with execution_db() as db:
        first = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-fold",
                                                              ArslanMessage.role == "arslan"))).scalars().first()
    assert first.native_turn
    await memory.maybe_compact("t1b-fold", budget=6_000)
    async with execution_db() as db:
        first = await db.get(ArslanMessage, first.id)
    assert summarizer.calls and first.native_turn is None and first.tool_results is None


async def test_over_the_budget_a_native_turn_goes_as_text_first(execution_db, monkeypatch):
    """Native turns weigh more than their text replay (thinking blocks, JSON): over the budget, the oldest go to text
    before any tool result is dropped, and none is sent cut."""
    from server.orchestrator import turn_replay
    sent: list[dict] = []
    await _claude_turn_one(monkeypatch, "t1b-budget", sent)
    await memory.add_message("t1b-budget", "user", "and from which pier?")
    roomy = await memory.assemble_working_context("t1b-budget", budget=50_000)
    assert any(turn_replay.NATIVE in m for m in roomy["history"])
    native = next(m[turn_replay.NATIVE] for m in roomy["history"] if turn_replay.NATIVE in m)
    text = sum(estimate_tokens(m["content"]) for m in roomy["history"])
    tight = await memory.assemble_working_context("t1b-budget", budget=text + turn_replay.size(native) // 2)
    assert not any(turn_replay.NATIVE in m or turn_replay.TAIL in m for m in tight["history"])
    assert "pier nine" in json.dumps(tight["history"])                 # the results still go, as text


@pytest.mark.parametrize("correction", [None, "Nothing is running."])
async def test_a_reply_the_host_corrected_goes_as_text(execution_db, monkeypatch, correction):
    """The promise correction is the host's, not in the model's reply: the turn is replayed as text, so the next turns
    see the reply the user saw."""
    from arslan.llm import param_heal
    from server.orchestrator import promise_guard

    async def correct(full, *, conversation_id):
        return correction and {"correction": correction, "pattern": "made up", "corrected": False}
    monkeypatch.setattr(promise_guard, "correct", correct)
    param_heal.forget()
    _claude(monkeypatch, [], [_end("I'll look it up.")])
    await arslan.handle_user_message("t1b-corrected", "when is the first ferry?", lambda event: None)
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-corrected",
                                                            ArslanMessage.role == "arslan"))).scalars().one()
    assert (row.native_turn is None) == bool(correction)
    assert row.content == "I'll look it up." + (f"\n\n{correction}" if correction else "")


# ── max review of #1302: the receipt, outside content, erase at rest, credentials ──────────────────────────────────

@pytest.fixture
async def receipt_world(execution_db):
    """A memory entry, a knowledge chunk in the project's collection, a practice and a summary, all shown to one
    turn, and that turn's receipt (turn_replay.turn_receipt), built as arslan._answer_context builds it."""
    from dataclasses import replace

    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.db.models import Collection, KnowledgeChunk, Lesson, Project
    from server.orchestrator import turn_replay
    from server.services import lessons, personal_context
    from server.services.memory_migration import migrate_legacy_sync
    from server.services.memory_repository import repository
    from tests.server.v2_retrieval import hold
    async with execution_db.kw["bind"].begin() as conn:
        await conn.run_sync(migrate_legacy_sync)
    async with execution_db() as db:
        collection = Collection(name="harbor docs")
        db.add(collection)
        await db.flush()
        chunk = KnowledgeChunk(collection_id=collection.id, source="harbor.md", chunk_index=0, text="Pier nine opens 07:00")
        lesson = Lesson(situation="ferry questions", advice="give the pier", polarity="do", source="detour",
                        status="active")
        summary = ArslanSummary(conversation_id="world", summary="Earlier: ferries.", up_to_message_id=1)
        db.add_all([chunk, lesson, summary, Project(id="harbor", name="Harbor")])
        await hold(db, collection.id, project_id="harbor")
        await db.commit()
        ids = {"chunk": chunk.id, "lesson": lesson.id, "summary": summary.id, "collection": collection.id}
        chunk_row = (chunk.id, chunk.source, chunk.text)
        lesson_line = [lesson.id, turn_replay._hash(lesson.id, lessons.render(lesson))]
        summary_ref = ("world", summary.id, summary.updated_at.isoformat())
    async with repository() as repo:
        entry = await repo.create(MemoryWrite(content="Prefers window seats on ferries",
                                              scope=MemoryScope(kind="global", id=None)), MemoryActor(origin="user"))
    scope = personal_context.TaskMemoryContext(task_id="t", run_id="r", model_is_local=True, project_id="harbor",
                                               source_message_id=1)
    with personal_context.bind(scope):
        personal = await personal_context.assemble("window seats ferries", context=scope)
        assert any(ref.id == entry["id"] for ref in personal.receipt.used)
        receipt = await turn_replay.turn_receipt(personal=personal, card="Card: harbor", rules="Rules: brief",
                                                 chunks=[chunk_row], summary_ref=summary_ref)
    receipt["lessons"] = [lesson_line]
    return {"receipt": receipt, "scope": scope, "entry": entry, "ids": ids, "db": execution_db,
            "replace": replace}


@pytest.mark.parametrize("change, still_current", [
    ("nothing", True), ("another memory entry saved", True), ("entry paused", False), ("entry text edited", False),
    ("entry expired", False), ("entry past review", False), ("sensitivity tightened", False),
    ("use policy tightened", False), ("memory turned off", False), ("chunk id reused", False),
    ("chunk left the project", False), ("practice stale", False), ("practice edited", False),
    ("summary cleared", False), ("another card", False), ("other folder rules", False),
])
async def test_a_native_turn_is_current_while_its_own_receipt_is(receipt_world, change, still_current):
    from datetime import datetime, timedelta

    from sqlalchemy import delete, update

    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.db.models import KnowledgeChunk, Lesson, MemoryEntry, MemoryRevision, ProjectMaterial
    from server.orchestrator import turn_replay
    from server.services import personal_context
    from server.services.memory_repository import repository
    world, entry_id = receipt_world, receipt_world["entry"]["id"]
    receipt, scope, ids = world["receipt"], world["scope"], world["ids"]
    now = dict(receipt)
    entry_change = {"entry paused": {"status": "paused"},
                    "entry expired": {"expires_at": datetime.utcnow() - timedelta(days=1)},
                    "entry past review": {"review_at": datetime.utcnow() - timedelta(days=1)},
                    "sensitivity tightened": {"sensitivity": "secret"},
                    "use policy tightened": {"use_policy": "never"}}.get(change)
    async with world["db"]() as db:
        if entry_change:
            await db.execute(update(MemoryEntry).where(MemoryEntry.id == entry_id).values(**entry_change))
        elif change == "entry text edited":
            current = await db.get(MemoryEntry, entry_id)
            await db.execute(update(MemoryRevision).where(MemoryRevision.id == current.current_revision_id)
                             .values(content="Prefers aisle seats on ferries"))
        elif change == "chunk id reused":
            await db.execute(update(KnowledgeChunk).where(KnowledgeChunk.id == ids["chunk"])
                             .values(source="other.md", text="Another document's words"))
        elif change == "chunk left the project":
            await db.execute(delete(ProjectMaterial).where(ProjectMaterial.project_id == "harbor"))
        elif change == "practice stale":
            await db.execute(update(Lesson).where(Lesson.id == ids["lesson"]).values(status="stale"))
        elif change == "practice edited":
            await db.execute(update(Lesson).where(Lesson.id == ids["lesson"]).values(advice="give the time"))
        elif change == "summary cleared":
            await db.execute(delete(ArslanSummary).where(ArslanSummary.id == ids["summary"]))
        await db.commit()
    if change == "another memory entry saved":
        async with repository() as repo:
            await repo.create(MemoryWrite(content="Likes harbor walks", scope=MemoryScope(kind="global", id=None)),
                              MemoryActor(origin="user"))
    if change == "memory turned off":
        scope = world["replace"](scope, no_memory=True)
    if change == "another card":
        now["card"] = turn_replay._hash("Card: another project")
    if change == "other folder rules":
        now["rules"] = turn_replay._hash("Rules: long")
    with personal_context.bind(scope):
        assert await turn_replay.receipt_current(receipt, now) is still_current


def _native_row(receipt: dict, text: str) -> str:
    from server.orchestrator import turn_replay
    return json.dumps({"v": turn_replay.VERSION, "protocol": "anthropic", "endpoint": "e", "receipt": receipt,
                       "outside": False, "off_list": False,
                       "messages": [{"role": "user", "content": text}, {"role": "assistant", "content": "ok"}]})


async def test_deleting_a_memory_erases_the_turns_that_carried_it_at_rest(receipt_world):
    """P1-2: Delete takes the memory's text out of every turn kept for native replay whose receipt holds it; a turn
    whose receipt doesn't hold it stays, and so do kept tool results (no memory tool keeps a row, P3-2)."""
    from arslan.companion.memory import MemoryActor
    from server.services.memory_repository import repository
    world = receipt_world
    entry = world["entry"]
    other = dict(world["receipt"], memory={"instance": None, "items": []}, summary=None)
    results = json.dumps({"v": 1, "calls": [{"line": "- read_file: ok", "tool": "read_file", "body": "page",
                                             "outside": False}], "more": 0, "outside": False})
    # written as a real answer is (memory.add_message's Core insert, delta check of #1302)
    rows = (await memory.add_message("world", "arslan", "a",
                                     native_turn=_native_row(world["receipt"], "Prefers window seats on ferries")),
            await memory.add_message("world", "arslan", "b", native_turn=_native_row(other, "x")),
            await memory.add_message("world", "arslan", "c", tool_results=results))
    async with repository() as repo:
        await repo.delete_entry(entry["id"], entry["version"], MemoryActor(origin="user"))
    async with world["db"]() as db:
        held, kept, noted = [await db.get(ArslanMessage, row) for row in rows]
    assert (held.native_turn, held.native_receipt) == (None, None)
    assert kept.native_turn is not None and noted.tool_results == results


@pytest.mark.parametrize("native", [True, False])
async def test_what_a_memory_tool_returned_never_reaches_a_later_turn(execution_db, monkeypatch, native):
    """P1-1: memory_note's listing hands stored memory to this turn's model only; neither the text replay nor the
    native one carries it to turn 2, so deleting the entry leaves no copy behind."""
    from arslan.llm import param_heal
    from server.orchestrator import turn_replay
    from server.registry import executors

    class _Notes:
        async def execute(self, args):
            return {"ok": True, "entries": [{"id": "m1", "content": "Private note: allergic to shellfish"}]}
    if not native:
        monkeypatch.setattr(turn_replay, "_provider_target", lambda adapter: None)
    param_heal.forget()
    sent: list[dict] = []
    reply = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1},
             "content": [{"type": "tool_use", "id": "toolu_n", "name": "memory_note",
                          "input": {"action": "list", "set": "about_you"}}]}
    _claude(monkeypatch, sent, [reply, _end("Noted.")])
    monkeypatch.setitem(executors.EXECUTORS, "memory_note", _Notes())

    async def tools():
        return [{"key": "memory_note", "description": "notes"}]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    await arslan.handle_user_message("t1b-notes", "what do you know?", lambda event: None)
    assert "shellfish" in json.dumps(sent[-1])                    # turn 1 itself saw it
    first = len(sent)
    _claude(monkeypatch, sent, [_end("Fine.")])
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    await arslan.handle_user_message("t1b-notes", "thanks", lambda event: None)
    assert "shellfish" not in json.dumps(sent[first:])


async def test_a_turn_that_searched_other_conversations_is_not_stored_natively(execution_db, monkeypatch):
    """capture's own check (turn_tools._carried): a turn with a call that carries other conversations' words is never
    kept for native replay, even when its result is short and on the list."""
    from arslan.llm import param_heal
    from server.registry import executors

    class _Search:
        async def execute(self, args):
            return {"ok": True, "results": [{"snippet": "from another chat"}]}
    param_heal.forget()
    sent: list[dict] = []
    reply = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1},
             "content": [{"type": "tool_use", "id": "toolu_s", "name": "conversation_search", "input": {"q": "x"}}]}
    _claude(monkeypatch, sent, [reply, _end("Found it.")])
    monkeypatch.setitem(executors.EXECUTORS, "conversation_search", _Search())

    async def tools():
        return [{"key": "conversation_search", "description": "search"}]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    await arslan.handle_user_message("t1b-search", "find it", lambda event: None)
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-search",
                                                            ArslanMessage.role == "arslan"))).scalars().one()
    assert row.native_turn is None


async def _turn_two_outside(execution_db, monkeypatch, cid, **turn_one) -> dict:
    """Turn 2's own stored flags, after a turn 1 (on Claude's native path) shaped by `turn_one`."""
    from arslan.llm import param_heal
    param_heal.forget()
    sent: list[dict] = []
    if turn_one.pop("web", False):
        _claude(monkeypatch, sent, [_use("toolu_01", "https://ferry.test/a"), _end("Read it.")])
    else:
        _claude(monkeypatch, sent, [_end("Read it.")])
    await arslan.handle_user_message(cid, "read this", lambda event: None, **turn_one)
    first = len(sent)
    _claude(monkeypatch, sent, [_end("Sure.")])
    await arslan.handle_user_message(cid, "thanks", lambda event: None)
    assert '"role": "assistant"' in json.dumps(sent[first]["messages"][:2])       # turn 1 went natively
    async with execution_db() as db:
        rows = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == cid,
                                                             ArslanMessage.role == "arslan")
                                 .order_by(ArslanMessage.id))).scalars().all()
    return json.loads(rows[-1].native_turn)


async def test_a_turn_sending_an_attachment_turn_natively_starts_marked(execution_db, monkeypatch):
    """P1-3: turn 1's request carried an attachment; turn 2 sends it again natively, so it read outside content too."""
    flags = await _turn_two_outside(execution_db, monkeypatch, "t1b-attach",
                                    attached_context="Attached page: the ferry leaves at 07:40")
    assert flags["outside"] is True


async def test_with_the_tool_summary_off_a_native_turn_still_marks_the_next(execution_db, monkeypatch):
    """P1-3: with ARSLAN_TURN_TOOL_SUMMARY=off no tool results are stored as text, but the native turn carries the
    page, and its own flag marks the turn that sends it."""
    monkeypatch.setenv("ARSLAN_TURN_TOOL_SUMMARY", "off")
    flags = await _turn_two_outside(execution_db, monkeypatch, "t1b-off", web=True)
    assert flags["outside"] is True


def test_an_outside_result_past_the_kept_lines_still_marks_the_replay():
    """P1-3: only the first STORED_LINES calls keep a line, but the outside flag is over every call: a page read at
    call 101 marks the turn that replays the others' results."""
    trace = [{"tool": "list_dir", "args": {"path": f"/tmp/d{i}"}, "result": {"ok": True}, "sent": f"entries {i}"}
             for i in range(turn_tools.STORED_LINES)]
    trace.append({"tool": "web_extract", "args": {"url": "https://ferry.test/late"}, "result": {"ok": True},
                  "sent": "late page"})
    stored = turn_tools.results(trace, outside=False)
    assert json.loads(stored)["outside"] is True
    history = [{"role": "assistant", "content": turn_tools.render(stored)}]
    assert turn_tools.carried_outside(history)


async def test_a_call_the_credential_screen_refused_keeps_its_turn_out_of_native_replay(execution_db, monkeypatch):
    """P2: tool_loop._admit refuses a call whose arguments carry a credential, but the model's message still holds
    them: the turn is not kept for native replay, so they are never stored."""
    from arslan.llm import param_heal
    param_heal.forget()
    sent: list[dict] = []
    secret = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1},
              "content": [{"type": "tool_use", "id": "toolu_c", "name": "web_extract",
                           "input": {"url": "https://ferry.test/a", "password": "fixture-" + "x" * 12}}]}
    _claude(monkeypatch, sent, [secret, _end("I can't send that.")])
    await arslan.handle_user_message("t1b-cred", "log in", lambda event: None)
    async with execution_db() as db:
        row = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-cred",
                                                            ArslanMessage.role == "arslan"))).scalars().one()
    assert row.native_turn is None
    assert "fixture-" not in (row.tool_results or "")


def test_a_result_with_a_credential_keeps_no_body():
    token = "Bearer " + "f1xture" * 4
    trace = [{"tool": "read_file", "args": {"path": "/tmp/notes.txt"}, "result": {"ok": True},
              "sent": f"config: {token}"}]
    rows = json.loads(turn_tools.results(trace))["calls"]
    assert rows[0]["body"] is None and token not in json.dumps(rows)


async def test_retention_and_redact_all_clear_what_answers_kept_for_later(execution_db):
    """P2: an answer's kept tool results and native turn are run detail: the retention sweep clears them past the
    window, "redact all" clears them all."""
    from datetime import datetime, timedelta

    from server.services import run_redact
    async with execution_db() as db:
        old = ArslanMessage(conversation_id="keep", role="arslan", content="a", tool_results="{}", native_turn="{}",
                            timestamp=datetime.utcnow() - timedelta(days=40))
        new = ArslanMessage(conversation_id="keep", role="arslan", content="b", tool_results="{}", native_turn="{}")
        db.add_all([old, new])
        await db.commit()
        ids = (old.id, new.id)
    await run_redact.sweep(30)
    async with execution_db() as db:
        old, new = [await db.get(ArslanMessage, row) for row in ids]
    assert (old.tool_results, old.native_turn) == (None, None) and new.native_turn == "{}" and new.tool_results
    await run_redact.redact_all()
    async with execution_db() as db:
        new = await db.get(ArslanMessage, ids[1])
    assert (new.tool_results, new.native_turn) == (None, None)


async def test_undoing_the_turn_that_taught_a_memory_erases_the_turns_that_carried_it(receipt_world):
    """P1-2: undo (forget_turns) takes back an entry the undone turn taught: every kept turn whose receipt holds it goes."""
    from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
    from server.services.memory_repository import repository
    world = receipt_world
    async with repository() as repo:
        taught = await repo.create(MemoryWrite(content="Takes the early ferry", scope=MemoryScope(kind="global")),
                                   MemoryActor(origin="user", conversation_id="world", source_message_id=77))
    receipt = dict(world["receipt"], memory={"instance": None, "items": [[taught["id"], taught["version"], "h"]]})
    row = await memory.add_message("world", "arslan", "a", native_turn=_native_row(receipt, "Takes the early ferry"))
    kept = await memory.add_message("world", "arslan", "b", native_turn=_native_row(world["receipt"], "x"))
    async with repository() as repo:
        assert await repo.forget_turns("world", {77}, set()) == 1
    async with world["db"]() as db:
        assert (await db.get(ArslanMessage, row)).native_turn is None
        assert (await db.get(ArslanMessage, kept)).native_turn is not None


async def test_a_backup_restore_erases_every_kept_turn(execution_db):
    """P1-2: a restore clears every summary and run prompt; it clears every kept turn and kept result too."""
    from server.services.memory_migration import migrate_legacy_sync
    from server.services.memory_restore import mark_restored_sync
    async with execution_db() as db:
        db.add(ArslanMessage(id=401, conversation_id="old", role="arslan", content="a", tool_results="{}",
                             native_turn="{}"))
        await db.commit()
    async with execution_db.kw["bind"].begin() as connection:
        await connection.run_sync(migrate_legacy_sync)
        await connection.run_sync(mark_restored_sync)
    async with execution_db() as db:
        row = await db.get(ArslanMessage, 401)
    assert (row.tool_results, row.native_turn) == (None, None)


async def test_a_turn_whose_own_message_is_kept_from_the_history_never_goes_natively(execution_db, monkeypatch):
    """A turn's stored messages start with its own user message; where that message isn't in the history (a deleted
    memory's source is kept from any model), the turn must not be tagged onto whatever message comes before it."""
    from server.orchestrator import turn_replay
    sent: list[dict] = []
    await memory.add_message("t1b-own", "user", "an older question nobody answered")
    await _claude_turn_one(monkeypatch, "t1b-own", sent)
    assert any(turn_replay.NATIVE in m for m in (await memory.assemble_working_context("t1b-own"))["history"])
    async with execution_db() as db:
        own = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "t1b-own",
                                                            ArslanMessage.content == "when is the first ferry?")
                                )).scalars().one()
        await db.delete(own)
        await db.commit()
    history = (await memory.assemble_working_context("t1b-own"))["history"]
    assert not any(turn_replay.NATIVE in m for m in history)


# ── cloud audit of #1302 ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("native", [True, False])
async def test_redacting_one_run_clears_what_its_answer_kept_and_the_next_turn_goes_without(
        execution_db, monkeypatch, native):
    """P2-A: redacting a single run leaves no raw copy of its tool results at rest, and none reaches a later turn."""
    from server.db.models import Run
    from server.orchestrator import turn_replay
    from server.services import run_redact
    if not native:
        monkeypatch.setattr(turn_replay, "_provider_target", lambda adapter: None)
    sent: list[dict] = []
    await _claude_turn_one(monkeypatch, "redact-one", sent)
    assert "pier nine" in json.dumps(sent[-1])
    async with execution_db() as db:
        answer = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "redact-one",
                                                               ArslanMessage.role == "arslan"))).scalars().one()
        assert (answer.native_turn if native else answer.tool_results) is not None
        assert (answer.native_receipt is not None) is native         # a real turn's row has its receipt
        if answer.run_id is None:                    # run_recorder sets it at finalize
            run = Run(conversation_id="redact-one", user_message="when is the first ferry?")
            db.add(run)
            await db.flush()
            answer.run_id = run.id
        await db.commit()
        run_id, row_id = answer.run_id, answer.id
    await run_redact.redact_run(run_id)
    async with execution_db() as db:
        answer = await db.get(ArslanMessage, row_id)
    assert (answer.tool_results, answer.native_turn, answer.native_receipt) == (None, None, None)
    first = len(sent)
    _claude(monkeypatch, sent, [_end("Sure.")])
    await arslan.handle_user_message("redact-one", "thanks", lambda event: None)
    assert "pier nine" not in json.dumps(sent[first:])


@pytest.mark.parametrize("native", [True, False])
async def test_a_turn_whose_history_replays_an_off_list_result_is_off_the_list(execution_db, monkeypatch, native):
    """P2-B: list_dir is off INB2's allowlist; a turn whose history replays what it returned is off the list on both
    paths, so an "about you" memory it writes waits for review instead of taking effect."""
    from arslan.llm import param_heal
    from server.orchestrator import turn_replay
    from server.registry import executors
    if not native:
        monkeypatch.setattr(turn_replay, "_provider_target", lambda adapter: None)
    seen: list[bool] = []
    real = turn_replay.capture

    async def watched(request, state, *, known_local, **marks):
        seen.append(known_local)
        return await real(request, state, known_local=known_local, **marks)
    monkeypatch.setattr(turn_replay, "capture", watched)
    param_heal.forget()
    sent: list[dict] = []
    listing = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1},
               "content": [{"type": "tool_use", "id": "toolu_l", "name": "list_dir", "input": {"path": "harbor"}}]}
    _claude(monkeypatch, sent, [listing, _end("Two files.")])
    monkeypatch.setitem(executors.EXECUTORS, "list_dir", _Listing())

    async def tools():
        return [{"key": "list_dir", "description": "list"}]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    await arslan.handle_user_message("off-list", "what is in harbor?", lambda event: None)
    first = len(sent)
    _claude(monkeypatch, sent, [_end("Sure.")])
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    await arslan.handle_user_message("off-list", "thanks", lambda event: None)
    assert "harbor-notes.md" in json.dumps(sent[first:])          # turn 2 does carry the listing
    assert seen == [False, False]                                  # turn 1 took it in; turn 2 replays it


@pytest.mark.parametrize("held, read", [("a page", True), ("an attached text", True), ("a listing", False)])
async def test_a_turn_sent_natively_marks_the_next_by_what_its_own_messages_hold(execution_db, monkeypatch, held, read):
    """With a page or an attached text in them the next turn is given it again, and its reply says so. Those of a turn that only followed
    one that read mark the next turn too, and its reply doesn't."""
    from arslan.llm import param_heal
    from server.orchestrator import turn_replay
    from server.registry import executors
    param_heal.forget()
    marks, real = [], turn_replay.marks

    def watched(history, adapter):
        marks.append(real(history, adapter)[:2])
        return *marks[-1], False, ""
    monkeypatch.setattr(turn_replay, "marks", watched)
    attached = held == "an attached text"
    _claude(monkeypatch, [], [*([] if attached else [_use("toolu_1", "https://ferry.test/a")]), _end("At 07:40.")])
    if not read:
        monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Listing())
        monkeypatch.setattr(untrusted, "counts_as_external", lambda *_: False)
    with untrusted.carried(not read, by=untrusted.FOLLOWED):
        await arslan.handle_user_message("native-mark", "when is the first ferry?", lambda event: None,
                                         attached_context=PAGE if attached else None)
    _claude(monkeypatch, [], [_end("Sure.")])
    await arslan.handle_user_message("native-mark", "thanks", lambda event: None)
    async with execution_db() as db:
        reply = (await db.scalars(select(ArslanMessage).where(ArslanMessage.role == "arslan")
                                  .order_by(ArslanMessage.id.desc()).limit(1))).one()
    assert marks == [(False, False), (True, read)] and turn_tools.says_it_read(reply.content) is read


@pytest.mark.parametrize("how, marked", [("stopped", False), ("failed", False), ("empty", True)])
async def test_a_turn_that_ends_without_a_reply_on_the_native_path(execution_db, monkeypatch, how, marked):
    """Stopped or failed after a page: no message, so nothing of it is sent again. Replies with nothing in them: Arslan's
    closing words carry the page and the line, as text."""
    from arslan.llm import param_heal
    param_heal.forget()
    ends, run_native = [], tool_loop.run_native

    async def watched(**kwargs):
        ends.append(await run_native(**kwargs))
        return ends[-1]
    monkeypatch.setattr(tool_loop, "run_native", watched)

    class Replies(list):
        def pop(self, _index):
            if self:
                return super().pop(0)
            if how == "stopped":
                raise asyncio.CancelledError
            if how == "failed":
                raise RuntimeError("the provider failed")
            return {**_end(""), "content": []}
    sent: list[dict] = []
    _claude(monkeypatch, sent, Replies([_use("toolu_1", "https://ferry.test/a")]))
    await arslan.handle_user_message("no-reply", "when is the first ferry?", lambda event: None)
    first = len(sent)
    _claude(monkeypatch, sent, [_end("Sure.")])
    await arslan.handle_user_message("no-reply", "thanks", lambda event: None)
    assert ("pier nine" in json.dumps(sent[first:])) is marked and ends[-1]["external_seen"] is marked


def test_a_listing_of_only_allowlisted_or_bodiless_calls_keeps_a_turn_on_the_list():
    rows = [{"tool": "update_plan", "body": "plan"}, {"tool": "list_dir", "body": None}]
    assert not turn_tools.keeps_off_list(rows)
    assert turn_tools.keeps_off_list([*rows, {"tool": "list_dir", "body": "a.md"}])


async def test_deleting_a_practice_erases_the_turns_that_carried_it_at_rest(receipt_world):
    """P3-1: deleting a lesson takes it out of every turn kept for native replay whose receipt holds it (JUDGE1: no row
    elsewhere still holds its words); a turn whose receipt doesn't hold it stays."""
    from server.api import lessons as lessons_api
    world = receipt_world
    other = dict(world["receipt"], lessons=[])
    rows = (await memory.add_message("world", "arslan", "a", native_turn=_native_row(world["receipt"], "give the pier")),
            await memory.add_message("world", "arslan", "b", native_turn=_native_row(other, "x")))
    await lessons_api.delete_lesson(world["ids"]["lesson"])
    async with world["db"]() as db:
        held, kept = [await db.get(ArslanMessage, row) for row in rows]
    assert (held.native_turn, held.native_receipt) == (None, None) and kept.native_turn is not None


async def test_a_kept_turn_without_a_readable_receipt_goes_on_any_delete(receipt_world):
    """What a kept turn this version can't read, or one written without its receipt, might hold is unknown, so a delete
    erases it; one whose receipt doesn't name what was deleted stays."""
    from server.orchestrator import turn_replay
    unreadable = await memory.add_message("world", "arslan", "a", native_turn='{"v": 99}')
    good = await memory.add_message("world", "arslan", "b", native_turn=_native_row(receipt_world["receipt"], "x"))
    async with receipt_world["db"]() as db:
        bare = ArslanMessage(conversation_id="world", role="arslan", content="c",
                             native_turn=_native_row(receipt_world["receipt"], "y"))      # no receipt column
        db.add(bare)
        await db.commit()
        assert (await db.get(ArslanMessage, unreadable)).native_receipt == "unreadable"
        await turn_replay.forget(db, lessons=[12345])
        await db.commit()
        rows = [await db.get(ArslanMessage, row) for row in (unreadable, bare.id, good)]
        for row in rows:
            await db.refresh(row)
    assert [row.native_turn is None for row in rows] == [True, True, False]


def _compatible(monkeypatch, sent, replies, model="deepseek-chat"):
    """An OpenAI-compatible endpoint (DeepSeek's protocol) over a mock transport."""
    import httpx

    from arslan.llm.adapter import LLMAdapter
    from arslan.llm.providers.openai_provider import OpenAIProvider
    _claude(monkeypatch, sent, [])

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))
    adapter = LLMAdapter("deepseek", model)
    adapter._provider = OpenAIProvider(model, api_key="k", base_url="https://deepseek.test/v1",
                                       transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)


def _compatible_use(call_id, url):
    return {"choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None, "tool_calls": [{"id": call_id, "type": "function", "function": {
            "name": "web_extract", "arguments": json.dumps({"url": url})}}]}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def _compatible_end(text):
    return {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


async def test_an_openai_compatible_endpoint_replays_turn_one_natively_and_another_model_gets_text(
        execution_db, monkeypatch):
    """P3-4 (cost bar for non-Claude models): DeepSeek and OpenAI cache by byte-identical prefix too, so the same
    endpoint and model get turn 1's messages as they went (up to the last result, which carried that step's status);
    another model gets the text replay."""
    from arslan.llm import param_heal
    param_heal.forget()
    sent: list[dict] = []
    _compatible(monkeypatch, sent, [_compatible_use("call_1", "https://ferry.test/a"),
                                    _compatible_use("call_2", "https://ferry.test/b"), _compatible_end("07:40.")])
    await arslan.handle_user_message("compat", "when is the first ferry?", lambda event: None)
    first = len(sent)
    _compatible(monkeypatch, sent, [_compatible_end("Pier nine.")])
    await arslan.handle_user_message("compat", "and from which pier?", lambda event: None)
    last, opening = sent[first - 1]["messages"], sent[first]["messages"]
    assert opening[:len(last) - 1] == last[:-1]                    # all of turn 1 but its last request's status
    assert opening[len(last) - 1]["role"] == "tool" and opening[len(last) - 1]["tool_call_id"] == "call_2"
    assert opening[len(last)]["content"] == "07:40." and "which pier" in json.dumps(opening[-1])
    other = len(sent)
    _compatible(monkeypatch, sent, [_compatible_end("Bring a coat.")], model="deepseek-reasoner")
    await arslan.handle_user_message("compat", "anything else?", lambda event: None)
    opening = json.dumps(sent[other]["messages"], ensure_ascii=False)
    assert '"tool_calls"' not in opening and "pier nine" in opening and untrusted.DELIM_OPEN in opening


def test_a_command_the_proxy_saw_reach_a_site_is_kept_as_outside():
    """#1299: a site the proxy recorded makes a command's output outside content whatever its text; the kept row and
    the turn's value say so, and the replay is framed."""
    stored = turn_tools.results([{"tool": "run_command", "args": {"command": "make"}, "result": {
        "ok": True, "net_reached": ["pkg.example.test"]}, "sent": untrusted.wrap_tool_output("built")}])
    assert turn_tools.parsed(stored)[0]["outside"] is True and json.loads(stored)["outside"] is True
