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
    Reply, Turn, booted_db_fixture, call, run_turn, turn_db_fixture)
from tests.server.test_turn_branches import LONG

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


async def _run_as_task(monkeypatch, turn_db, replies, *, task="job-x", acceptance=None, driver=None, **kwargs):
    """The scripted turn, inside a task row (a job, or a scheduled run on the host driver); returns the row."""
    turn = Turn()

    async def body(conversation, message, emit):
        await run_turn(turn, monkeypatch, turn_db, replies, budget=task_service.current_budget(), **kwargs)
        return turn.returned["final"]
    with pc.bind(pc.TaskMemoryContext(task_id=task, run_id="initial", conversation_id=task)):
        await task_service.run_turn(body, task, "the goal XYZ", lambda event: None, _acceptance=acceptance,
                                    **({"_driver": driver} if driver else {}))
    async with repository() as repo:
        return turn, await repo.get(task)


SAVE = call("write_file", {"path": "report.md", "content": "x"}, "w1")


async def test_a_job_that_saved_its_file_then_gets_empty_replies_ends_as_on_main(monkeypatch, turn_db):
    turn, row = await _run_as_task(monkeypatch, turn_db, [SAVE, Reply(""), Reply(""), Reply("")])
    assert "came back empty" in turn.returned["final"] and turn.returned["stop_reason"] is None
    assert row.pause_reason is None and row.phase == "succeeded"


async def test_a_job_that_saved_its_file_and_is_then_cut_is_held_unless_a_check_passes_the_file(monkeypatch, turn_db):
    turn, row = await _run_as_task(monkeypatch, turn_db, [SAVE, Reply("", finish="length")])
    assert turn.returned["stop_reason"] == "output_cut" and row.pause_reason == "output_cut"


@pytest.mark.parametrize("index", [0, 1, 2])
async def test_a_schedule_whose_runs_do_their_work_but_end_empty_is_not_paused(monkeypatch, turn_db, index):
    """Run after run (each is its own task row on the host driver): none of them is held, so the schedule's own
    pause after repeated held runs never comes."""
    _turn, row = await _run_as_task(monkeypatch, turn_db, [SAVE, Reply(""), Reply(""), Reply("")],
                                    task=f"sched-{index}", driver={"kind": "host"})
    assert row.pause_reason is None and row.phase == "succeeded"


async def test_a_deliverable_saved_this_turn_only_notes_the_cut_for_main_s_rule():
    from server.orchestrator import turn_answer
    from server.orchestrator.tool_loop import TurnState  # noqa: F401
    from types import SimpleNamespace
    runtime = SimpleNamespace(pause_reason=None, limit_reason=None)
    state = SimpleNamespace(stop_reason=None)
    turn_answer._note_ending(state, runtime, [{"tool": "write_file", "result": {"ok": True}}], "cut")
    assert runtime.limit_reason == "output_cut" and runtime.pause_reason is None and state.stop_reason == "output_cut"


async def test_a_cut_text_sent_back_by_a_check_and_then_repaired_ends_done(monkeypatch, turn_db):
    """The status belongs to the ending the turn really returns, not to a cut answer a repair replaced."""
    check = {"id": "mentions-goal", "description": "mentions XYZ", "evaluator": "deterministic",
             "rule": {"kind": "text", "contains": ["XYZ"]}}
    cut = Reply("a first part", finish="length")
    turn, row = await _run_as_task(monkeypatch, turn_db, [cut, cut, cut, Reply("XYZ is done.")], acceptance=[check])
    assert turn.returned["final"].startswith("XYZ is done.") and turn.returned["stop_reason"] is None
    assert row.pause_reason is None and row.phase == "succeeded"


async def test_a_job_whose_salvage_is_itself_cut_is_not_done(monkeypatch, turn_db):
    stub = Reply("好的，我这就去搜索。")
    turn, row = await _run_as_task(monkeypatch, turn_db, [stub, stub, stub, Reply("the first half", finish="length")])
    assert "not finished" in turn.returned["final"] and row.pause_reason == "output_cut"


@pytest.mark.parametrize("finish,reason", [("length", "output_cut")])
async def test_cut_text_that_streamed_ends_with_the_tail_and_the_status(monkeypatch, turn_db, finish, reason):
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, [Reply("A long streamed answer. " * 12, finish=finish)] * 3)
    assert turn.returned["stop_reason"] == reason
    assert turn.returned["final"].rstrip().endswith("for the rest.") and "not finished" in turn.returned["final"]


# -- goals: the round runs on every ending, so a met goal is complete and an unmet one is not --------------------------

def _cut_or_empty(finish):
    from arslan.models import LLMResponse
    from tests.server import test_l7_goal_round as goal

    def build(usage, content):
        return LLMResponse(usage=usage, content=content, finish_reason=finish)
    return goal, build


@pytest.mark.parametrize("finish", ["stop", "length"], ids=["empty reply", "cut reply"])
async def test_a_goal_that_saved_its_file_and_ends_empty_or_cut_is_complete(execution_db, monkeypatch, tmp_path, finish):
    goal, build = _cut_or_empty(finish)
    monkeypatch.setattr(goal, "LLMResponse", build)

    def replies(n):
        (tmp_path / "notes.md").write_text(goal.PHRASE)       # the work is on disk; the reply says nothing
        return ""
    result, task, record, rounds, _ = await goal._goal_turn(goal._goal(), monkeypatch, tmp_path, replies)
    assert record.status == "complete" and task.phase == "succeeded" and task.pause_reason is None


@pytest.mark.parametrize("finish", ["stop", "length"], ids=["empty reply", "cut reply"])
async def test_a_goal_not_met_that_ends_empty_or_cut_is_not_complete_and_stops_at_its_round_limit(
        execution_db, monkeypatch, tmp_path, finish):
    goal, build = _cut_or_empty(finish)
    monkeypatch.setattr(goal, "LLMResponse", build)
    result, task, record, rounds, _ = await goal._goal_turn(goal._goal(), monkeypatch, tmp_path, lambda n: "")
    assert record.status != "complete" and task.phase != "succeeded"
    assert rounds <= 8, rounds


async def test_a_goal_whose_cut_round_is_followed_by_the_work_is_done(execution_db, monkeypatch, tmp_path):
    from arslan.models import LLMResponse
    from tests.server import test_l7_goal_round as goal
    monkeypatch.setattr(goal, "LLMResponse", lambda usage, content: LLMResponse(
        usage=usage, content=content, finish_reason="stop" if content == "Done." else "length"))

    def replies(n):             # round 1: text and its two continuations, all cut; round 2 does the work
        if n > 3:
            (tmp_path / "notes.md").write_text(goal.PHRASE)
        return "Done." if n > 3 else "A first part. "
    result, task, record, rounds, _ = await goal._goal_turn(goal._goal(), monkeypatch, tmp_path, replies)
    assert (record.status, rounds, task.phase, task.pause_reason, result["stop_reason"]) == (
        "complete", 2, "succeeded", None, None)


# -- the true reason ---------------------------------------------------------------------------------------------------

def test_the_reason_is_the_models_limit_arslans_work_limit_the_window_or_a_refusal(monkeypatch):
    from types import SimpleNamespace
    from server.orchestrator import model_step, turn_answer
    reply = lambda finish: SimpleNamespace(finish_reason=finish)  # noqa: E731
    monkeypatch.setattr(model_step, "_output_clamped", lambda: False)
    assert [turn_answer._why(reply(f), []) for f in ("length", "context_length", "content_filter", "stop")] == [
        "cut", "window", "declined", "empty"]
    monkeypatch.setattr(model_step, "_output_clamped", lambda: True)
    assert turn_answer._why(reply("length"), []) == "clamp"


@pytest.mark.parametrize("finish,words,status", [("length", "model’s output limit", "output_cut"),
                                                 ("context_length", "too long for this model", "context_too_long")])
async def test_cut_text_names_the_true_reason_and_carries_its_status(monkeypatch, turn_db, finish, words, status):
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, [Reply("A long answer. " * 12, finish=finish)] * 3)
    assert words in turn.returned["final"] and turn.returned["stop_reason"] == status


async def test_cut_text_from_arslans_own_work_limit_names_that_limit(monkeypatch, turn_db):
    from server.orchestrator import model_step
    monkeypatch.setattr(model_step, "_output_clamped", lambda: True)
    turn = Turn()
    await run_turn(turn, monkeypatch, turn_db, [Reply("A long answer. " * 12, finish="length")] * 3)
    assert "own work limit" in turn.returned["final"] and "output limit" not in turn.returned["final"]
    assert turn.returned["stop_reason"] == "task_budget_exhausted"
