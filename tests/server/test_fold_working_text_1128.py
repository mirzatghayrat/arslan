"""#1128 (the owner's decision, 2026-12-13: FOLD): text written in a step that also calls tools is working text.

It still goes out live; once the step turns out to call tools it is taken back with the existing `stream_restart`
frame (empty `keep`) when the next text arrives, and it goes out as a `note`, so the run record keeps it as that
step's `narration` (the window's step list, after a reload too). The reply is the last step's text. Until 2026-12-13
only text under the 160-character window took that path; longer text stayed in front of the answer, and a
"save my progress before context clears" note could be most of a reply, or all of it at a cost cap.

The owner's hard requirement: a turn that shows a proper answer today never falls to the "reply continue" fallback.
So when the last step leaves nothing (synthesis from the findings gives nothing, a budget stop, a stream cut after
text went out), the latest folded step text that passes the answer checks is the reply's text, followed by what the
turn ended with before (the kept note, the budget closing, the interrupted line).

Rows T1-T9 are the investigation's main-vs-head table; driven through the real LLMAdapter on a DeepSeek-shaped
streaming mock, as test_k8a_streaming. Text is synthetic.
"""
import json

import httpx
import pytest

from arslan.execution_budget import Budget, Limits, scope
from arslan.llm.adapter import LLMAdapter
from server.orchestrator import tool_loop
from server.services import runtime_messages
from tests.llm.test_stream_assembly_s7 import BASE, provider
from tests.server.test_k8a_streaming import PROSE, _reply

#: A working line past the window: what the step is doing, no promise and no claim (it passes the answer checks).
WORK = ("Both reports are open now and their tables differ by exactly one row; the first one seems to count the "
        "header line as a station, so the next read is the raw file to see which of the two totals is right. ") * 2
#: #1128's shape: the note Sonnet writes for itself around a server-side clearing (paraphrased, synthetic).
SAVE = ("I need to save my progress before context clears. Key findings so far: "
        + "the first source lists twelve gauges on the upper river and the second confirms nine of them; " * 16)
#: Text before a tool call written as text: what goes out is a short promise, which fails the answer checks.
PROMISE_CUT = "Let me search the web for that now. " + '{"tool": "web_search", "args": {"query": "' + "x" * 300 + '"}}'
SEARCH = ("web_search", {"query": "q"})
AGAIN = ("web_search", {"query": "r"})
WORKING = runtime_messages.render("stream_working_notes", "en")
KEPT = runtime_messages.render("stream_unverified_note", "en")
INTERRUPTED = runtime_messages.render("stream_interrupted", "en")
#: The "reply continue" fallback (answer_salvage._fallback_message), in English.
CONTINUE = runtime_messages.render("round_incomplete", "en")


class _Search:
    async def execute(self, args):
        return {"ok": True, "results": [{"title": "Gauges", "snippet": "the upper river has twelve gauges",
                                         "url": "https://example.org/gauges"}]}


@pytest.fixture
def turn(execution_db, monkeypatch):
    """One run_native turn; every frame and chunk in one ordered log. `requests` caps the turn's model requests."""
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)

    async def en():
        return "en"
    monkeypatch.setattr(runtime_messages, "selected_locale", en)

    async def run(replies, *, requests=None):
        bodies = []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            reply = replies[len(bodies) - 1]
            if not body.get("stream"):                    # a non-streamed helper call (synthesis)
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": reply},
                                                              "finish_reason": "stop"}], "usage": {}})
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=reply)
        adapter = LLMAdapter("openai", "deepseek-v4-flash", api_key="k", base_url=BASE)
        adapter._provider = provider(handler)
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
        from server.registry import executors as registry
        monkeypatch.setitem(registry.EXECUTORS, "web_search", _Search())

        async def resolve():
            return [{"key": "web_search", "description": "web_search"}]
        log: list[dict] = []

        async def go():
            return await tool_loop.run_native(
                system="S", user_content="How many gauges are on the upper river?", history=[], emit=log.append,
                resolve_tools=resolve, on_chunk=lambda c: log.append({"type": "stream_chunk", "content": c}))
        if requests is None:
            result = await go()
        else:
            with scope(Budget(Limits(model_requests=requests))):
                result = await go()
        return result, log, bodies
    return run


def shown(log: list[dict]) -> str:
    """What every joiner keeps (the window, the Bridge, the run record): the restart's `keep`, then the chunks."""
    text = ""
    for event in log:
        if event["type"] == "stream_restart":
            text = event["keep"]
        elif event["type"] == "stream_chunk":
            text += event["content"]
    return text


def restarts(log: list[dict]) -> list[dict]:
    return [e for e in log if e["type"] == "stream_restart"]


def notes(log: list[dict]) -> list[str]:
    return [e["text"] for e in log if e["type"] == "note"]


def narrations(log: list[dict]) -> list:
    """Each recorded tool step's narration, as the run record keeps it for the step list after a reload."""
    from datetime import datetime, timedelta
    from server.services.run_recorder import RunRecorder
    rec = RunRecorder(run_id=1, started_at=datetime(2026, 12, 13, 12), spawn_name="Arslan", kind="host")
    rec._events = [(datetime(2026, 12, 13, 12) + timedelta(seconds=i), e)
                   for i, e in enumerate(e for e in log if e["type"] != "stream_chunk")]
    steps = rec._derive_steps("answer")
    return [s["detail"].get("narration") for s in steps if s["kind"] == "tool_call"]


async def test_t1_working_text_folds_into_the_steps_and_the_reply_is_the_last_step(turn):
    """Main: WORK + PROSE. Head: PROSE; WORK went out live, was taken back once, and is the step's narration."""
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply(PROSE)])
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()
    assert restarts(log) == [{"type": "stream_restart", "label": WORKING, "keep": ""}]
    first_chunk = next(i for i, e in enumerate(log) if e["type"] == "stream_chunk")
    assert first_chunk < next(i for i, e in enumerate(log) if e["type"] == "tool_call")     # still live
    assert notes(log) == [WORK.strip()] and narrations(log) == [WORK.strip()]


async def test_t1_a_long_save_progress_note_is_folded_out_of_the_reply(turn):
    """#1128's run: the note in front of the answer (1,600+ characters). It stays whole in the step list."""
    result, log, _ = await turn([_reply(SAVE, tool=SEARCH), _reply("", tool=AGAIN), _reply(PROSE)])
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()
    assert "save my progress" not in result["final"]
    assert len(SAVE) > 1500 and narrations(log)[0] == SAVE.strip() and len(restarts(log)) == 1


# An empty step is asked again twice with the same conversation (turn_answer.finish); empty a third time, the user is told
# so in one plain message (no synthesis request, no digest ending "reply continue"). Text already shown stays above it.


async def test_t2_an_empty_last_step_keeps_the_working_text_and_says_the_reply_was_empty(turn):
    """Main: WORK + the findings digest with its "reply continue" line. Head: WORK + the plain message."""
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply(""), _reply(""), _reply("")])
    assert result["final"] == shown(log) and result["final"].startswith(WORK.strip())
    assert "came back empty" in result["final"] and "Reply “continue”" in result["final"] and not restarts(log)
    assert CONTINUE not in result["final"]


async def test_t3_an_empty_last_step_is_never_followed_by_a_synthesis_request(turn):
    """Main: WORK + S from a third request. Head: no third request; the working text and the plain message."""
    synthesis = "The upper river has twelve gauges; the second source confirms nine of them."
    result, log, bodies = await turn([_reply(WORK, tool=SEARCH), _reply(""), _reply(""), _reply(""), synthesis])
    assert synthesis not in result["final"] and len(bodies) == 4 and "came back empty" in result["final"]


async def test_t4_a_budget_stop_keeps_the_working_text_before_the_closing(turn):
    """Main and head: WORK + the budget closing (text written in a tool step is not lost at a cap)."""
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply("", tool=AGAIN)], requests=2)
    assert result["stop_reason"] == "task_budget_exhausted" and result["final"] == shown(log)
    assert result["final"].startswith(WORK.strip()) and "work limit" in result["final"]


async def test_t4_a_budget_stop_takes_the_latest_step_text_that_passes_the_checks(turn):
    """Main: WORK + PROMISE_CUT's promise + closing. Head: WORK + closing (the promise fails the answer checks)."""
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply(PROMISE_CUT, tool=AGAIN)], requests=2)
    assert result["stop_reason"] == "task_budget_exhausted" and result["final"] == shown(log)
    assert result["final"].startswith(WORK.strip()) and "Let me search" not in result["final"]
    assert "work limit" in result["final"]


async def test_t4_a_budget_stop_with_no_usable_step_text_is_the_closing_alone(turn):
    """Main: the promise + closing. Head: the closing."""
    result, log, _ = await turn([_reply(PROMISE_CUT, tool=SEARCH), _reply("", tool=AGAIN)], requests=2)
    assert result["stop_reason"] == "task_budget_exhausted" and result["final"] == shown(log)
    assert "Let me search" not in result["final"] and result["final"].startswith("I stopped here")


async def test_t5_no_working_text_and_an_empty_step_is_the_plain_message_not_the_digest(turn):
    result, log, _ = await turn([_reply("", tool=SEARCH), _reply(""), _reply(""), _reply("")])
    assert result["final"] == shown(log) and "came back empty" in result["final"] and CONTINUE not in result["final"]
    assert not restarts(log)


async def test_t6_a_short_line_stays_a_note_as_before(turn):
    result, log, _ = await turn([_reply("Checking the gauges list.", tool=SEARCH), _reply(PROSE)])
    assert result["final"].strip() == PROSE.strip() and not restarts(log)
    assert notes(log) == ["Checking the gauges list."] and narrations(log) == ["Checking the gauges list."]


async def test_t7_a_bounced_promise_then_the_answer(turn):
    """Main: WORK + PROSE. Head: PROSE."""
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply("Let me search that again."), _reply(PROSE)])
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()


async def test_t8_working_text_that_fails_the_checks_never_stands_in_for_the_answer(turn):
    """Main: the promise + the digest. Head: the plain message alone (the promise was taken back)."""
    result, log, _ = await turn([_reply(PROMISE_CUT, tool=SEARCH), _reply(""), _reply(""), _reply("")])
    assert result["final"] == shown(log) and "Let me search" not in result["final"] and "came back empty" in result["final"]
    assert len(restarts(log)) == 1


async def test_t9_a_stream_cut_after_the_next_text_went_out_ends_with_that_text(turn):
    """Main: WORK + PROSE-part + interrupted. Head: PROSE-part + interrupted."""
    result, log, bodies = await turn([_reply(WORK, tool=SEARCH), _reply(PROSE, stop=None, done=False)])
    assert result["stop_reason"] == "model_error_after_text" and result["final"] == shown(log)
    assert result["final"].endswith(INTERRUPTED) and "Both reports" not in result["final"]
    assert result["final"].startswith(PROSE[:100]) and len(bodies) == 2


async def test_t9_a_stream_cut_before_the_next_text_showed_anything_keeps_the_working_text(turn):
    """Main and head: WORK + interrupted (the cut step showed nothing: it opened with a tool call written as text)."""
    cut = '{"tool": "web_search", "args": {"query": "' + "y" * 300
    result, log, _ = await turn([_reply(WORK, tool=SEARCH), _reply(cut, stop=None, done=False)])
    assert result["stop_reason"] == "model_error_after_text" and result["final"] == shown(log)
    assert result["final"] == WORK + "\n\n" + INTERRUPTED


def test_the_working_label_has_every_language():
    for locale in ("en", "zh", "ja", "es", "de", "fr"):
        label = runtime_messages.render("stream_working_notes", locale)
        assert label and label != "stream_working_notes"


# ── #1128's second half: the step status says a clearing needs nothing from the user ──────────────────────────────

@pytest.fixture
def native(monkeypatch):
    """As test_k1_native_protocol's: the native protocol, no strike left from another test."""
    from arslan.llm import param_heal
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)
    param_heal.forget()
    yield
    param_heal.forget()


def _copies(sent: list[dict]) -> list[int]:
    return [json.dumps(body, ensure_ascii=False).count(tool_loop.CLEARED_NOTE) for body in sent]


async def test_claude_hears_once_that_cleared_results_need_no_save(monkeypatch, native):
    """Claude's context editing clears old results server-side: from the first step after a tool ran, every request
    carries the note once (the kept status block), never stacked a copy per step."""
    from tests.llm import test_k1_native_protocol as k1
    replies = [k1.tool_reply(("toolu_01", "one")), k1.tool_reply(("toolu_02", "two")),
               k1.tool_reply(("toolu_03", "three")), k1.END]
    result, sent, _ = await k1.claude_turn(monkeypatch, replies)
    assert result["final"] == "Done." and _copies(sent) == [0, 1, 1, 1]


async def test_a_provider_that_does_not_clear_is_not_told(monkeypatch, native):
    from tests.llm import test_k1_native_protocol as k1
    result, sent = await k1.gemini_turn(monkeypatch, [k1.GEMINI_CALLS, k1.GEMINI_END], k1.Search(external=False))
    assert result["final"] == "Done." and _copies(sent) == [0, 0]


async def test_t9_a_stream_cut_after_working_text_that_fails_the_checks_ends_interrupted_alone(turn):
    """Main: the promise + interrupted. Head: interrupted (the promise was taken back)."""
    cut = '{"tool": "web_search", "args": {"query": "' + "y" * 300
    result, log, _ = await turn([_reply(PROMISE_CUT, tool=SEARCH), _reply(cut, stop=None, done=False)])
    assert result["stop_reason"] == "model_error_after_text" and result["final"] == shown(log)
    assert result["final"] == INTERRUPTED and len(restarts(log)) == 1


# ── #1128 review (P1): folded text is never cut, in the live note or in the step ────────────────────────────────────

#: A whole answer written in a tool-calling step, longer than any note cap (the review's probe: 5,429 characters).
LONG = "Gauge %d sits below the weir on the upper river and reports every fifteen minutes. "
LONG = "".join(LONG % i for i in range(70))


async def test_a_long_answer_in_a_tool_step_is_kept_whole_in_the_steps(turn):
    """Main kept all of it in the reply; head moves it to the step, so it must arrive there whole, live and saved."""
    from server.orchestrator import tool_batch
    assert len(LONG) > tool_batch.NOTE_CAP
    result, log, _ = await turn([_reply(LONG, size=200, tool=SEARCH), _reply("Done, saved.")])
    assert result["final"] == shown(log) == "Done, saved."
    assert notes(log) == [LONG.strip()] and narrations(log) == [LONG.strip()]


def test_progress_updates_never_crowd_a_folded_text_out_of_its_step():
    """K8b's progress updates ride on the same step as the folded text; each is bounded on its own, the step keeps
    every one of them and the folded text whole."""
    from server.orchestrator import tool_batch
    updates = ["Reading the gauge list. " * 160, "Comparing the two tables. " * 150]
    assert all(len(u) <= tool_batch.NOTE_CAP for u in updates)
    log = [*({"type": "note", "text": u.strip()} for u in updates), {"type": "note", "text": LONG.strip()},
           {"type": "tool_call", "tool": "web_search", "args_summary": "{}"},
           {"type": "tool_result", "tool": "web_search", "ok": True, "summary": "ok"}]
    [narration] = narrations(log)
    assert narration == "\n\n".join([*(u.strip() for u in updates), LONG.strip()])
    assert len(narration) > 3 * tool_batch.NOTE_CAP
