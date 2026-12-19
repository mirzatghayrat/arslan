"""A turn that ends cut, empty, declined or past the model's window is not a finished one: it carries that as a status
the job, the goal and the scheduled run read (`stop_reason`, the task's `pause_reason`), never as text. Its message
names no request, so a job's own "mentions" check cannot pass on it."""
import pytest

from arslan.models import LLMResponse
from server.orchestrator import tool_loop
from server.services import personal_context as pc
from server.services import background_jobs, task_service
from server.services.task_repository import repository
from tests.server.scripted_turn import (  # noqa: F401 — the fixtures
    Reply, Turn, booted_db_fixture, run_turn, turn_db_fixture)
from tests.server.test_turn_branches import LONG, call

GOAL = "Collect the invoices from the Downloads folder"


class _Ends:
    def __init__(self, finish):
        self.finish = finish

    async def chat(self, *args, **kwargs):
        return LLMResponse(content="", tool_calls=[], usage={}, finish_reason=self.finish)


@pytest.mark.parametrize("finish,status", [("stop", "empty_reply"), ("length", "output_cut"),
                                           ("content_filter", "model_declined"), ("context_length", "context_too_long")])
async def test_a_job_whose_turn_ends_with_nothing_is_never_done(execution_db, finish, status):
    """The job's own check ("the answer mentions the goal") passes on any text that quotes it; the message must not
    quote it, and the turn must say it did not finish."""
    seen = []

    async def no_tools():
        return []

    async def body(conversation, message, emit):
        result = await tool_loop.run_native(system="S", user_content=message, history=[], emit=lambda e: None,
                                            on_chunk=lambda c: None, resolve_tools=no_tools,
                                            adapter_override=_Ends(finish), log_events=False)
        seen.append(result)
        return result["final"]
    check = {"id": "mentions-goal", "description": "The answer mentions the goal", "evaluator": "deterministic",
             "rule": {"kind": "text", "contains": [GOAL]}}
    with pc.bind(pc.TaskMemoryContext(task_id="job-1", run_id="initial", conversation_id="job-1")):
        await task_service.run_turn(body, "job-1", GOAL, lambda event: None, _acceptance=[check])
    assert seen[0]["stop_reason"] == status and GOAL not in seen[0]["final"]
    async with repository() as repo:
        row = await repo.get("job-1")
    assert row.phase != "succeeded" and row.pause_reason == status


async def test_a_claim_on_screen_keeps_its_note_when_the_next_reply_is_cut(monkeypatch, turn_db):
    """A claim already shown stays, with the note that it could not be checked, and the message follows it."""
    turn = Turn()
    claim = "I searched everywhere"
    replies = [call("read_file", {"path": "a.md"}), Reply(f"{claim}. " + LONG), Reply(f"{claim} again. " + LONG),
               Reply(f"{claim} a third time. " + LONG, finish="length"), Reply(" more", finish="length"),
               Reply(" more", finish="length")]
    await run_turn(turn, monkeypatch, turn_db, replies)
    final = turn.returned["final"]
    from server.services import runtime_messages
    assert final.startswith(f"{claim} a third time.")
    assert runtime_messages.render("stream_unverified_note", "en") in final
    assert "output limit" in final and turn.returned["stop_reason"] == "output_cut"


async def _ended(finish, message, **kwargs):
    async def no_tools():
        return []

    async def body(conversation, text, emit):
        result = await tool_loop.run_native(system="S", user_content=text, history=[], emit=lambda e: None,
                                            on_chunk=lambda c: None, resolve_tools=no_tools,
                                            adapter_override=_Ends(finish), log_events=False)
        return result["final"]
    return await task_service.run_turn(body, "run-1", message, lambda event: None, **kwargs)


async def test_a_scheduled_or_host_run_that_ends_cut_is_not_a_success(execution_db):
    with pc.bind(pc.TaskMemoryContext(task_id="sched-1", run_id="initial", conversation_id="run-1")):
        await _ended("length", "Every morning, summarize the inbox", _driver={"kind": "host"})
    async with repository() as repo:
        row = await repo.get("sched-1")
    assert row.phase != "succeeded" and row.pause_reason == "output_cut"


async def test_a_goal_whose_turn_ends_cut_is_not_done(execution_db, monkeypatch):
    from tests.server import test_l7_goal_start as goal
    background_jobs._reset_for_tests()
    queued = []

    async def run(job):
        queued.append(job)
    monkeypatch.setattr(background_jobs, "_run", run)

    async def english():
        return "en"
    monkeypatch.setattr(goal.runtime_messages, "selected_locale", english)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: goal.Model())

    async def load(cid, **kwargs):
        return pc.TaskMemoryContext(task_id="g-1", run_id="turn-g", conversation_id=cid, no_memory=True, no_learning=True)
    monkeypatch.setattr(goal.task_context, "load", load)
    await goal._say(f"/goal {goal.PROMPT}")
    row = await goal._row(execution_db)
    async with repository() as repo:
        value = await repo.get(row.id)
    with pc.bind(pc.TaskMemoryContext(task_id=row.id, run_id="job", conversation_id=goal.CID, no_memory=True,
                                      no_learning=True)):
        await _ended("length", goal.PROMPT, _driver={"kind": "background", "goal": True}, _goal_row=row.id)
    async with repository() as repo:
        after = await repo.get(row.id)
    assert after.phase != "succeeded" and after.pause_reason == "output_cut", (value.phase, after.phase, after.pause_reason)
    background_jobs._reset_for_tests()
