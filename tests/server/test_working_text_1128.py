"""#1128 (the user's decision, 2026-12-03, reversing K8a Q1 for this case): text from a step that also calls tools is
working text, never the answer, at any length.

Before, a step's text that passed the 160-character window went out as the answer and stayed there even when the step
then called tools: past Anthropic's server-side tool-result clearing, Claude's ~1,900-character "I need to save my
progress before context clears…" note led the stored reply, and was the whole reply when the run then hit its cap.
Now that text leaves the answer once the step's tool calls are known: a `stream_restart` labelled in the user's
language (the window folds it into a collapsed draft, the Bridge and the run record start over from `keep`), then a
`note` with the same text before the calls it introduced, as a short narration line always was. The reply is the last
step's text; at the cap it is the host's closing alone.

Driven through the real LLMAdapter on a DeepSeek-shaped streaming mock, as test_k8a_one_answer. Text is synthetic.
"""
import json

import httpx
import pytest

from arslan.llm.adapter import LLMAdapter
from server.orchestrator import tool_loop
from server.orchestrator.turn_stream import _TurnText
from server.services import run_recorder, runtime_messages
from tests.llm.test_stream_assembly_s7 import BASE, provider
from tests.server.test_k8a_one_answer import restarts, shown
from tests.server.test_k8a_streaming import PROSE, _reply

WORKING = runtime_messages.render("stream_working_text", "en")
SAVE_NOTE = ("I need to save my progress before context clears. Key findings so far: the first source lists three "
             "valleys, the second gives the mills' dates, the third is still to be read. ") * 3
ANSWER = "这条河向北流经三个山谷，沿途有两座小镇和一排老磨坊。" * 4


class _Search:
    async def execute(self, args):
        return {"ok": True, "results": ["hit"]}


@pytest.fixture
def turn(execution_db, monkeypatch):
    """One run_native turn; every frame and chunk in one ordered log."""
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)

    async def en():
        return "en"
    monkeypatch.setattr(runtime_messages, "selected_locale", en)       # the interface is in English
    from server.registry import executors as registry
    monkeypatch.setitem(registry.EXECUTORS, "web_search", _Search())

    async def run(replies, *, user_content="question", budget=None):
        bodies = []

        def handler(request):
            body = json.loads(request.content)
            bodies.append(body)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=replies[len(bodies) - 1])
        adapter = LLMAdapter("openai", "deepseek-v4-flash", api_key="k", base_url=BASE)
        adapter._provider = provider(handler)
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)

        async def resolve():
            return [{"key": "web_search", "description": "web_search"}]
        log: list[dict] = []

        async def go():
            return await tool_loop.run_native(
                system="S", user_content=user_content, history=[], emit=log.append, resolve_tools=resolve,
                on_chunk=lambda c: log.append({"type": "stream_chunk", "content": c}))
        if budget is None:
            return await go(), log, bodies
        from arslan.execution_budget import scope
        with scope(budget):
            return await go(), log, bodies
    return run


def _search(text):
    return _reply(text, tool=("web_search", {"query": "q"}))


async def test_working_text_that_went_out_leaves_the_answer_and_becomes_a_note(turn):
    result, log, _ = await turn([_search(SAVE_NOTE), _reply(PROSE)])
    [restart] = restarts(log)
    before = "".join(e["content"] for e in log[:log.index(restart)] if e["type"] == "stream_chunk")
    assert before.startswith(SAVE_NOTE[:100])                           # it went out while it was written
    assert restart == {"type": "stream_restart", "label": WORKING, "keep": ""}
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()
    assert "save my progress" not in result["final"]
    assert run_recorder.shown_text(log) == result["final"]               # the run record keeps the same answer
    [note] = [e for e in log if e["type"] == "note" and "save my progress" in e["text"]]
    # The note is the text the window folded (what the web store compares to show it once), before the call.
    assert note["text"] == before.strip()
    kinds = [e["type"] for e in log]
    assert kinds.index("stream_restart") < log.index(note) < kinds.index("tool_call")


async def test_the_note_is_what_went_out_never_tool_call_text_the_stream_held_back(turn):
    """The stream stops at a tool call written as text and never shows it; the note carries what went out, so the
    window's draft and the note are the same text (and the step shows no call text either way)."""
    result, log, _ = await turn([_search(SAVE_NOTE + '<tool_call>{"name": "x"}</tool_call> and more'), _reply(PROSE)])
    [note] = [e for e in log if e["type"] == "note" and "save my progress" in e["text"]]
    assert "tool_call" not in note["text"] and note["text"] == SAVE_NOTE.strip()
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()


async def test_every_working_step_goes_and_the_last_steps_text_is_the_reply(turn):
    result, log, _ = await turn([_search(SAVE_NOTE), _search(PROSE), _reply("The mills were built in 1820.")])
    assert [r["keep"] for r in restarts(log)] == ["", ""]
    assert result["final"] == shown(log) == "The mills were built in 1820."


async def test_short_narration_is_a_note_as_before_with_nothing_to_take_back(turn):
    result, log, _ = await turn([_search("Let me check that."), _reply(PROSE)])
    assert not restarts(log)
    assert any(e["type"] == "note" and e["text"] == "Let me check that." for e in log)
    assert result["final"] == shown(log) and result["final"].strip() == PROSE.strip()


async def test_at_the_cap_the_reply_is_the_closing_alone(turn):
    """#1128: the run stopped at its cap after the save-progress step, so the note was the whole stored reply."""
    from arslan.execution_budget import Budget, Limits
    result, log, bodies = await turn([_search(SAVE_NOTE), _reply(PROSE)], budget=Budget(Limits(model_requests=1)))
    assert len(bodies) == 1 and result["stop_reason"] == "task_budget_exhausted"
    assert result["final"] == shown(log) and "save my progress" not in result["final"]
    assert "work limit (model requests)" in result["final"]
    assert any(e["type"] == "note" and "save my progress" in e["text"] for e in log)


async def test_the_label_is_in_the_users_language_not_the_working_texts(turn):
    """The working note was English in a Chinese conversation (#1128): the label follows the user's message."""
    result, log, _ = await turn([_search(SAVE_NOTE), _reply(ANSWER)], user_content="这条河流经哪些地方？请详细说说。")
    [restart] = restarts(log)
    assert restart["label"] == runtime_messages.render("stream_working_text", "zh")
    assert result["final"] == shown(log) == ANSWER


def test_text_earlier_steps_showed_stays_only_this_steps_goes():
    """The restart keeps what earlier steps showed as the answer (a goal round's answer, a note after it)."""
    chunks, frames = [], []
    turn_text = _TurnText(chunks.append, lambda label, keep: frames.append((label, keep)))
    turn_text.append("The first round's answer.")
    turn_text.begin_step()
    turn_text.append("Working: " + SAVE_NOTE)
    assert turn_text.drop_step("label") == ("Working: " + SAVE_NOTE).strip()
    assert frames == [("label", "The first round's answer.")]
    assert turn_text.text == "The first round's answer." and turn_text.step_text == ""
    assert turn_text.drop_step("label") == "" and len(frames) == 1      # nothing of this step left: no frame
