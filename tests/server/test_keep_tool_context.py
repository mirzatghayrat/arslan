"""T1 (the user's decision, 2026-12-12): tool results are kept the way Claude Code keeps them.

Within a turn nothing is cleared or trimmed until the request nears the model's window (Claude: the API's context
editing; every other provider: the tool loop's local bound, by the same numbers). Across turns the history replays what
the earlier turns' calls returned, not an outcome line, while it fits; near the limit the oldest results go first, and
compaction folds the oldest turns. What came from outside stays framed as outside content. Synthetic data only.
"""
import json

import pytest
from sqlalchemy import select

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


@pytest.mark.parametrize("window, trigger, at_least", [
    (100_000, 80_000, 20_000),                     # 80% of the window, a quarter of that at once
    (200_000, 160_000, 40_000),                    # Claude today
    (1_000_000, 160_000, 40_000),                  # capped: the long-context price tier
])
def test_claudes_clearing_scales_with_the_models_window(monkeypatch, window, trigger, at_least):
    monkeypatch.setitem(model_windows.FAMILIES, "claude", window)
    edit = _clearing("claude-opus-5-5")
    assert edit["trigger"] == {"type": "input_tokens", "value": trigger}
    assert edit["clear_at_least"] == {"type": "input_tokens", "value": at_least}
    assert edit["keep"] == {"type": "tool_uses", "value": model_windows.KEEP_TOOL_USES} and model_windows.KEEP_TOOL_USES > 6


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
    body = turn_tools.parsed(stored)[2]["body"]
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


async def test_migration_0108_adds_the_column_once(execution_db):
    from server.db.migrations.versions._0108_message_tool_results import upgrade_sync
    async with execution_db.kw["bind"].begin() as conn:
        await conn.run_sync(upgrade_sync)
        await conn.run_sync(upgrade_sync)
        cols = await conn.run_sync(lambda c: [r[1] for r in c.exec_driver_sql("PRAGMA table_info(arslan_messages)")])
    assert cols.count("tool_results") == 1
