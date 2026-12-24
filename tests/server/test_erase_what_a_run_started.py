"""Erasing a run's details goes down to everything it started: background jobs, sub-sessions, the turn a background
command's end woke. What still runs is erased when it ends, in whatever order things end, and also after a crash. A goal, criteria and a brief no person typed go with them; what the user typed stays.

The jobs run for real (runner, task rows, tool loop) with a scripted model."""
import asyncio
import contextlib
import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from arslan.companion.contracts import TaskSpec
from arslan.models import LLMResponse
from server.db import session as db_session
from server.db.models import (ArslanMessage, CompanionTask, Judgment, Run, RunStep, ScheduledTask, ScheduledTaskRun, TaskAttempt,
                              TaskRevision)
from server.orchestrator import memory, run_trace, tool_loop, untrusted
from server.registry import task_tools
from server.services import (approvals, background_jobs, background_tasks, checkpoints, desktop_status, execution_context, hands_service, judgment, lessons, permissions,
                             personal_context, phone_reads, proactive_detectors, run_reaper, run_recorder, run_redact, runtime_messages, scheduler,
                             sub_sessions, task_service, tool_outputs)
from tests.server import test_erase_every_column as columns

TOLD = "ZzToldzZ"                               # in every text a tool wrote, and in nothing that stays
NONE = {"ended": 0, "going": 0, "older_unknown": False}
JUDGE = background_jobs._goal_not_reached


class _Model:
    """Answers "done" to all. By the brief or goal it finds in its request, it first starts a sub-session of that one with
    the brief `starts[brief]`, and keeps the request open until `hold[brief]` is set."""

    def __init__(self):
        self.starts, self.hold, self.asked = {}, {}, []

    async def chat(self, system, user, history=None, tools=None, temperature=0.7):
        text = json.dumps([user, history], ensure_ascii=False, default=str)
        self.asked.append(text)
        side = next((side for side in (*self.starts, *self.hold) if side in text), None)
        if side in self.starts:
            await sub_sessions.start(personal_context.current().conversation_id, self.starts.pop(side), outside_seen=False)
        if side in self.hold:
            await self.hold[side].wait()
        return LLMResponse(usage={}, content="done", tool_calls=[])


@pytest.fixture(autouse=True)
def _data(tmp_path, monkeypatch):
    """Its own folder: a conversation another file deleted leaves its mark in the shared one."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
async def model(client, tmp_path, monkeypatch):
    async def reached(job, text):
        return False
    scripted = _Model()
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: scripted)
    monkeypatch.setattr(background_jobs, "_goal_not_reached", reached)
    monkeypatch.setattr(sub_sessions, "POLL_SECONDS", 0.01)
    modules = (background_jobs, approvals, sub_sessions, background_tasks)
    for module in modules:
        module._reset_for_tests()
    yield scripted
    for gate in scripted.hold.values():
        gate.set()
    await _over()
    for module in modules:
        module._reset_for_tests()


async def _until(said, seconds=20.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not said():
        assert asyncio.get_running_loop().time() < deadline, "it didn't happen"
        await asyncio.sleep(0.01)


async def _over(*briefs):
    """Every job is over, the turn that sums up included; or those told one of `briefs`."""
    await _until(lambda: not [job for job in background_jobs.unreported() if not briefs or any(b in job.goal for b in briefs)]
                 and (briefs or not sub_sessions._summaries))


async def _open(conversation="c"):
    recorder = await run_recorder.RunRecorder.start(conversation_id=conversation, spawn_name="Arslan", user_message="hi", kind="host")
    recorder.made, recorder.chat = [], conversation
    return recorder


async def _call(recorder, name, args) -> dict:
    """A tool call of this run, for real; recorded as the tool loop does."""
    async def ask(frame):
        raise AssertionError("no card")
    context = personal_context.TaskMemoryContext(task_id="t", run_id=f"run:{recorder.run_id}", conversation_id=recorder.chat)
    executor = {"start_background_work": task_tools.StartBackgroundWorkExecutor, "start_sub_session": task_tools.StartSubSessionExecutor}[name]()
    with permissions.asking_with(ask), personal_context.bind(context), execution_context.bind_run(recorder.run_id):
        result = await executor.execute(args)
    for frame in ({"type": "tool_call", "tool": name, "args_summary": json.dumps(args)},
                  {"type": "tool_result", "tool": name, "ok": result["ok"], "summary": "ok"}):
        recorder.tee(lambda event: None)(frame)
    recorder.made.append((name, args, result))
    return result


async def _close(recorder) -> None:
    with run_trace.collecting():
        for name, args, result in recorder.made:
            run_trace.record(tool=name, args=args, result=json.dumps(result), ok=result["ok"], error=None, ms=1)
        await recorder.finalize(summary_message_id=None, full_output="Started.")


async def _turn(*calls, conversation="c"):
    """A run of the user's that made these calls, each a tool's name and arguments. Returns its id and the results."""
    recorder = await _open(conversation)
    results = [await _call(recorder, name, args) for name, args in calls]
    await _close(recorder)
    return recorder.run_id, results


async def _rows(client, table, *where):
    async with client.db_maker() as db:
        return list((await db.execute(select(table).where(*where).order_by(*table.__table__.primary_key))).scalars())


async def _runs_of(client, job_id) -> list[Run]:
    async with client.db_maker() as db:
        ids = {run for runs in (await db.execute(select(TaskAttempt.run_ids).where(TaskAttempt.task_id == job_id))).scalars() for run in runs}
    return await _rows(client, Run, Run.id.in_(ids))


def _job(told: str) -> background_jobs.Job:
    return next(job for job in background_jobs._jobs.values() if told in job.goal)


async def _erase(client, run_id) -> dict:
    """The question's numbers, which the click then gives too."""
    before = (await client.get(f"/api/v1/runs/{run_id}/redact")).json()["started"]
    got = (await client.post(f"/api/v1/runs/{run_id}/redact")).json()
    assert got["started"] == before
    return got


async def _holds(client, run_id) -> bool:
    """Whether the run's own row or steps still say what a tool told it."""
    [run] = await _rows(client, Run, Run.id == run_id)
    steps = await _rows(client, RunStep, RunStep.run_id == run_id)
    return TOLD in f"{run.user_message}{run.system_prompt}{[step.detail for step in steps]}"


# -- down the chain ------------------------------------------------------------------------------------------------------

async def _said(client) -> list[str]:
    """The columns of any table that still hold what a tool told one of these jobs, but for those that stay (no person typed
    it), whether or not the row says whose it is; and the marks."""
    async with client.db_maker() as db:
        held = await columns.held(db, TOLD) - (columns.stays() - {"runs.user_message"})
    return sorted(held) + sorted(map(str, tool_outputs.waiting())) + [job.job_id for job in background_jobs._jobs.values() if TOLD in job.goal]


async def test_three_levels_go_down_and_the_one_still_going_goes_when_it_ends(client, model):
    one, two = f"First {TOLD}", f"Second {TOLD}"
    model.starts[one], model.hold[two] = two, asyncio.Event()
    run_id, [begun] = await _turn(("start_sub_session", {"brief": one}))
    await _until(lambda: any(two in job.goal and job.runs for job in background_jobs.active()))
    await _over(one)
    first, second = _job(one), _job(two)
    [first_run], [second_run] = await _runs_of(client, first.job_id), await _runs_of(client, second.job_id)
    assert [background_jobs.started_by(job.job_id) for job in (first, second)] == [run_id, first_run.id]
    assert await _holds(client, first_run.id)

    assert await _erase(client, run_id) == {"redacted": True, "outputs": "later", "started": NONE | {"ended": 1, "going": 1}}
    assert not await _holds(client, first_run.id)
    [brief], [left] = [await _rows(client, ArslanMessage, ArslanMessage.conversation_id == job.conversation_id, ArslanMessage.role == "user")
                       for job in (first, second)]
    assert (brief.display_content, left.content) == (run_redact.ERASED, two)          # it is told what it was told until it ends
    assert background_jobs._jobs.get(first.job_id) is None and _job(two).phase == "running"             # and never stopped
    assert tool_outputs.waiting() == {first_run.id, second_run.id}

    model.hold[two].set()
    await _over()
    await run_redact.tidy()                          # the next minute
    assert await _said(client) == []
    answers = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == second.conversation_id, ArslanMessage.role == "arslan")
    assert [answer.display_content or answer.content for answer in answers] == ["done"]


def _args(tool, told):
    return tool, {"brief": told} if tool == "start_sub_session" else {"goal": told, "criteria": []}


@contextlib.asynccontextmanager
async def _killed():
    """This process is gone with all it had in memory, and the next one starts as `main` does, up to the sweep."""
    cut = [job.task for job in background_jobs.unreported()]
    background_jobs._jobs.clear()
    run_redact._going.clear()
    run_redact._erased.clear()
    await run_reaper.mark_interrupted_runs()
    await task_service.recover_interrupted()
    assert await background_jobs.report_interrupted() == len(cut)
    await run_redact.tidy()
    yield
    for task in cut:
        task.cancel()
    await asyncio.gather(*cut, return_exceptions=True)


@pytest.mark.parametrize("tool", ["start_sub_session", "start_background_work"])
@pytest.mark.parametrize("how", ["one", "all"])
@pytest.mark.parametrize("ends", ["before the run", "after it", "with the app"])
async def test_what_an_erased_run_starts_after_the_click_goes_too_whatever_ends_first(client, model, tool, how, ends):
    told, recorder = f"Late {TOLD}", await _open()
    if how == "all":
        assert (await client.post("/api/v1/runs/redact-all")).json() == {"redacted": 1, "outputs": "later"}
    else:
        assert (await _erase(client, recorder.run_id))["outputs"] == "later"
    if ends != "before the run":
        model.hold[told] = asyncio.Event()
    assert (await _call(recorder, *_args(tool, told)))["ok"]
    if ends == "before the run":
        await _over()
    else:
        await _until(lambda: told in str(model.asked))
    await _close(recorder)
    if ends == "with the app":
        async with _killed():
            assert await _said(client) == []
            [note] = await _rows(client, ArslanMessage, ArslanMessage.job_outcome == "interrupted")
            assert f"before it finished: {run_redact.ERASED}. Nothing more" in f"{note.content}"
            assert note.display_content in note.content and note.display_content != note.content
        return
    if ends == "after it":
        assert (await _said(client))[-1].startswith("job-by-run")                    # it goes on, and is told what it was told
        model.hold[told].set()
        await _over()
    await run_redact.tidy()
    assert await _said(client) == []


@pytest.mark.parametrize("tool", ["start_sub_session", "start_background_work"])
@pytest.mark.parametrize("how", ["one", "all"])
@pytest.mark.parametrize("click", ["while it waits", "after the restart"])
async def test_what_an_erased_run_started_goes_too_when_the_app_went_before_it_began(client, model, monkeypatch, tool, how, click):
    monkeypatch.setattr(background_jobs, "MAX_CONCURRENT", 0)                          # none gets its turn
    run_id, _ = await _turn(_args(tool, f"Never {TOLD}"))
    job = _job(TOLD)
    await _until(lambda: not background_jobs._line.locked())

    async def erase():
        return (await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact")).json()
    if click == "while it waits":
        assert (await erase())["outputs"] == "later"
    async with _killed():
        if click == "after the restart":
            got = await erase()
            assert got["outputs"] == "erased"
            if how == "one":                                                               # it has a record, that never ran
                assert got["started"] == NONE | {"ended": 1}
        assert await _said(client) == []
        [note] = await _rows(client, ArslanMessage, ArslanMessage.job_outcome == "interrupted")
        assert note.conversation_id == job.conversation_id
        assert f"when Arslan restarted: {run_redact.ERASED}. Nothing was done" in note.content
    background_jobs._slots.release()                                                       # for the turn that sums up


@pytest.mark.parametrize("then", ["the app goes while it waits", "it ends", "it is stopped", "the app goes while it runs"])
async def test_erase_all_takes_a_waiting_job_that_no_run_started(client, model, monkeypatch, then):
    """An accepted suggestion's: no run's end would erase it later. What it is told stays with it until its own run ends."""
    monkeypatch.setattr(background_jobs, "MAX_CONCURRENT", 0)
    await _turn()
    job = await background_jobs.start("c", goal := f"Follow up {TOLD}", [], outside_seen=True)
    await asyncio.sleep(0.01)
    await _until(lambda: not background_jobs._line.locked())
    assert (await client.post("/api/v1/runs/redact-all")).json() == {"redacted": 1, "outputs": "later"}
    assert await _said(client) == [job.job_id]                                         # only this process still knows it
    if "it waits" in then:
        async with _killed():
            assert await _said(client) == []
            [note] = await _rows(client, ArslanMessage, ArslanMessage.job_outcome == "interrupted")
            assert f"when Arslan restarted: {run_redact.ERASED}. Nothing was done" in note.content
        return
    if then != "it ends":
        model.hold[goal] = asyncio.Event()
    background_jobs._slots.release()
    if then != "it ends":
        await _until(lambda: goal in str(model.asked))
    if "it runs" in then:
        async with _killed():
            [note] = await _rows(client, ArslanMessage, ArslanMessage.job_outcome == "interrupted")
            assert f"before it finished: {run_redact.ERASED}. Nothing more" in note.content
    else:
        if then == "it is stopped":
            background_jobs.stop("c", job.job_id)
        await _over()
        assert job.outcome == ("done" if then == "it ends" else "stopped") and goal in str(model.asked)
        await run_redact.tidy()                                                        # the next minute
    [run] = await _runs_of(client, job.job_id)
    [row] = await _rows(client, TaskRevision, TaskRevision.task_id == job.job_id)
    assert (run.user_message, row.spec["instruction"]) == (run_redact.ERASED,) * 2
    assert await _said(client) == [] and tool_outputs.waiting() == set()


async def test_a_job_started_after_erase_all_keeps_its_details(client, model):
    await _turn()
    assert (await client.post("/api/v1/runs/redact-all")).json()["outputs"] == "erased"
    job = await background_jobs.start("c", f"Follow up {TOLD}", [], outside_seen=True)
    await _over()
    await run_redact.tidy()
    assert (await _runs_of(client, job.job_id))[0].user_message == job.goal


def _cut_note(key, goal):
    note = runtime_messages.render(key, "en", goal=goal[:200], what="tokens", used=2, limit=1, steps=3)
    return note, ("out_of_budget" if key == "job_out_of_budget" else "interrupted")


@pytest.mark.parametrize("key", ["job_interrupted", "job_not_begun", "job_out_of_budget"])
async def test_an_erase_leaves_the_note_of_another_run_whose_goal_begins_the_same(client, model, key):
    first, _ = await _turn(_args("start_background_work", "Translate chapter 1"))
    await _turn(_args("start_background_work", "Translate chapter 12"))
    await _over()
    for goal in ("Translate chapter 1", "Translate chapter 12"):
        note, outcome = _cut_note(key, goal)
        await memory.add_message("c", "arslan", untrusted.job_result(note), display_content=note, job_outcome=outcome)
        await memory.add_message("c", "arslan", note, job_outcome=outcome)             # of a job known clean
    await _erase(client, first)
    [erased, other] = [_cut_note(key, goal)[0] for goal in (run_redact.ERASED, "Translate chapter 12")]
    assert [(row.content, row.display_content) for row in await _rows(client, ArslanMessage, ArslanMessage.job_outcome == outcome)] == [
        (untrusted.job_result(erased), erased), (erased, None), (untrusted.job_result(other), other), (other, None)]


@pytest.mark.parametrize("key", ["job_interrupted", "job_not_begun", "job_out_of_budget"])
@pytest.mark.parametrize("word", [untrusted._MARKER_KEYWORD, untrusted._TOOL_KEYWORD])
async def test_a_goal_that_holds_a_marker_goes_from_what_later_turns_read_too(client, model, key, word):
    goal = f"Find who writes {word} {TOLD}"
    run_id, _ = await _turn(_args("start_background_work", goal))
    await _over()
    note, outcome = _cut_note(key, goal)
    closing = f"{word} stays outside content"
    await memory.add_message("c", "arslan", untrusted.job_result(f"{note}\n\n{closing}"), display_content=f"{note}\n\n{closing}",
                             job_outcome=outcome)
    await _erase(client, run_id)
    [row] = await _rows(client, ArslanMessage, ArslanMessage.job_outcome == outcome)
    assert row.display_content == f"{_cut_note(key, run_redact.ERASED)[0]}\n\n{closing}"
    assert row.content == untrusted.job_result(row.display_content) and await _said(client) == []


@pytest.mark.parametrize("tool", ["start_sub_session", "start_background_work"])
@pytest.mark.parametrize("how", ["one", "all"])
async def test_the_islands_list_forgets_the_goal_of_a_job_that_never_began(client, model, monkeypatch, tool, how):
    desktop_status._reset_for_tests()
    monkeypatch.setattr(background_jobs, "MAX_CONCURRENT", 0)
    run_id, _ = await _turn(_args(tool, f"Never {TOLD}"))
    await _until(lambda: not background_jobs._line.locked())
    async with _killed():
        assert TOLD in str(desktop_status.island_feed()["events"])
        await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact")
        assert TOLD not in str(desktop_status.island_feed()["events"])
    background_jobs._slots.release()                                                   # for the turn that sums up


@pytest.mark.parametrize("how", ["one", "all"])
@pytest.mark.parametrize("stopped", ["before the click", "after it"])
async def test_the_brief_of_a_sub_session_that_never_began_goes_and_no_other(client, model, monkeypatch, stopped, how):
    monkeypatch.setattr(background_jobs, "MAX_CONCURRENT", 0)                          # none gets its turn
    other, _ = await _turn(("start_sub_session", {"brief": "Another one's brief"}), conversation="d")
    [theirs] = background_jobs._jobs.values()
    run_id, [begun] = await _turn(("start_sub_session", {"brief": f"Never {TOLD}"}))
    job = _job(TOLD)
    if how == "one":                                                                   # cut as well, but not this run's
        background_jobs.stop(theirs.conversation_id, theirs.job_id)
        await _over("Another one's brief")
    if stopped == "before the click":
        background_jobs.stop(job.conversation_id, job.job_id)
        await _over(TOLD)
    got = (await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact")).json()
    assert got["outputs"] == ("erased" if stopped == "before the click" and how == "one" else "later")
    if how == "one":                                                                   # stopped before it began, it has no record
        assert got["started"] == NONE | ({"going": 1} if stopped == "after it" else {"older_unknown": True})
    if stopped == "after it":
        assert TOLD in str([row.content for row in await _rows(client, ArslanMessage)])
        background_jobs.stop(job.conversation_id, job.job_id)
        await _over(TOLD)
        await run_redact.tidy()
    assert [name for name in await _said(client) if not name.isdigit()] == []
    [brief] = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == begun["sub_session_id"])
    assert brief.display_content == run_redact.ERASED and str(run_id) not in await _said(client)
    [left] = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == theirs.conversation_id)
    assert left.display_content == "Another one's brief"                                      # its run wasn't erased, or it still waits
    theirs.task.cancel()
    background_jobs._slots.release()                                                  # for the turns that sum up


async def test_a_judgment_of_a_job_that_called_no_tool_names_its_run(client, model, monkeypatch):
    """It is given the goal and the answer, and can still be at it when its run is erased."""
    async def adapter():
        return model
    monkeypatch.setattr(background_jobs, "_goal_not_reached", JUDGE)
    monkeypatch.setattr(judgment, "_adapter", adapter)
    run_id, _ = await _turn(("start_background_work", {"goal": f"Sum up {TOLD}", "criteria": []}))
    await _over()
    [judged] = await _rows(client, Judgment, Judgment.point == "job.accomplished")
    [run] = await _runs_of(client, judged.ref)
    assert judged.run_id == run.id and TOLD in str(judged.state)
    await _erase(client, run_id)
    assert await _said(client) == []


@pytest.mark.parametrize("how", ["one", "all"])
@pytest.mark.parametrize("when", ["while it went", "after its answer", "while it is judged", "as it is stored"])
async def test_what_is_judged_about_a_run_after_its_erase_is_stored_without_texts(client, model, monkeypatch, when, how):
    """Whether a recalled practice was followed is asked after the turn, with the turn's calls."""
    async def adapter():
        return model
    monkeypatch.setattr(judgment, "_adapter", adapter)
    model.hold[TOLD] = gate = asyncio.Event()
    recorder = await _open()

    async def locked(*args, real=run_redact._erase, **kwargs):
        ids = await real(*args, **kwargs)                    # it has the write lock, and hasn't said whose texts go
        gate.set()
        await asyncio.sleep(0.3)
        return ids
    if when == "as it is stored":
        monkeypatch.setattr(run_redact, "_erase", locked)

    async def judged():
        with judgment.of_run(recorder.run_id):
            await lessons.record_applied([{"id": 1, "text": "Look first"}], [
                {"tool": "run_command", "args": {"command": TOLD}, "result": {"ok": True}}], ok=True, conversation_id="c")

    async def erase():
        await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{recorder.run_id}/redact")
    if when == "while it went":
        await erase()
    await _close(recorder)
    if when == "after its answer":
        await erase()
    asking = asyncio.create_task(judged())
    if when in ("while it is judged", "as it is stored"):
        await _until(lambda: TOLD in str(model.asked))
        await erase()
    gate.set()
    await asking
    [row] = await _rows(client, Judgment, Judgment.point == "memory.applied")
    assert row.run_id == recorder.run_id and row.ref == "lesson:1" and await _said(client) == []


async def test_the_note_of_a_job_out_of_budget_loses_the_goal_and_an_answer_keeps_its_words(client, model, monkeypatch):
    goal = f"Too long {TOLD}"
    run_id, [begun] = await _turn(("start_background_work", {"goal": goal, "criteria": []}))
    await _over()
    job = _job(goal)
    for locale in runtime_messages.MESSAGES:
        async def selected(locale=locale):
            return locale
        monkeypatch.setattr(runtime_messages, "selected_locale", selected)
        for outside in (True, False):
            job.outcome, job.outside_seen, job.closing = "out_of_budget", outside, "What it did."
            await background_jobs._report(job, "")
    await background_jobs._report(job, "The answer: done, as far as I got")
    notes = [ArslanMessage.job_outcome == "out_of_budget"]
    before = [(row.content, row.display_content) for row in await _rows(client, ArslanMessage, *notes)]
    await _erase(client, run_id)
    after = [(row.content, row.display_content) for row in await _rows(client, ArslanMessage, *notes)]
    assert len(after) == 2 * len(runtime_messages.MESSAGES) + 1 and TOLD in str(before)
    assert after == [tuple(text and text.replace(goal, run_redact.ERASED) for text in row) for row in before]


async def test_a_job_that_was_cut_before_it_had_a_run_loses_its_goal_too(client):
    run_id, _ = await _turn()
    async with client.db_maker() as db:
        db.add(CompanionTask(id=(task := f"job-by-run{run_id}-{uuid.uuid4()}"), conversation_id="c", phase="cancelled", budget={},
                             attempt_id="a", privacy={"driver": {"kind": "background"}}))
        await db.flush()
        db.add_all([TaskAttempt(id="a", task_id=task, number=1, spec_revision=1, status="cancelled", run_ids=[]),
                    TaskRevision(task_id=task, revision=1, spec={"instruction": TOLD, "acceptance": []})])
        await db.commit()
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 1}
    assert await _said(client) == []


async def test_a_later_turn_of_a_sub_session_takes_no_brief_with_it(client, model):
    """Woken by a command's end there: erasing that turn leaves the first one's brief, whose run isn't erased."""
    _, [begun] = await _turn(("start_sub_session", {"brief": f"Build it {TOLD}"}))
    await _over()
    child = begun["sub_session_id"]
    by = (await _runs_of(client, _job("Build it").job_id))[0].id
    woken = await background_jobs.start(child, "A command ended.", [], outside_seen=True, by_run=by)
    await _over()
    await _erase(client, (await _runs_of(client, woken.job_id))[0].id)
    [brief] = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == child, ArslanMessage.role == "user")
    [spec] = [row.spec for row in await _rows(client, TaskRevision, TaskRevision.task_id == woken.job_id)]
    assert TOLD in brief.content and spec["instruction"] == run_redact.ERASED


async def test_each_chat_is_read_once(client, model, monkeypatch):
    await _turn(*[("start_background_work", {"goal": f"Part {n} {TOLD}", "criteria": []}) for n in range(5)])
    await _over()
    reads = []

    def seen(conn, cursor, statement, parameters, context, many):
        if statement.startswith("SELECT arslan_messages.id") and "arslan_messages.role = ?" in statement and "job_outcome IN" in statement:
            reads.append(parameters)
    engine = client.db_maker.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", seen)
    await run_redact.redact_all()
    event.remove(engine, "before_cursor_execute", seen)
    assert len(reads) == 1 and await _said(client) == []


# -- "all", in batches ----------------------------------------------------------------------------------------------------

def _between_batches(monkeypatch, do):
    """Batches of one run, and `do` after each with its number."""
    count = iter(range(99))

    async def then(seconds):
        await do(next(count))
    monkeypatch.setattr(run_redact, "_BATCH", 1)
    monkeypatch.setattr(run_redact, "asyncio", SimpleNamespace(sleep=then))            # its only use there


@pytest.mark.parametrize("then", ["goes on", "is overtaken", "is killed"])
@pytest.mark.parametrize("how", ["one", "all"])
async def test_a_job_that_ends_while_the_erase_is_at_it_is_erased_later(client, model, monkeypatch, how, then):
    """Its run had ended, the job was still being judged when the texts went. "Killed" is before the erase is through;
    "overtaken": the minute's try takes the mark meanwhile."""
    asked, gate, commit, merge = asyncio.Event(), asyncio.Event(), run_redact._commit_erase, db_session.drop_index_pieces

    async def judging(job, text):
        asked.set()
        await gate.wait()
        return False
    monkeypatch.setattr(background_jobs, "_goal_not_reached", judging)
    run_id, _ = await _turn(("start_background_work", {"goal": f"Sum up {TOLD}", "criteria": []}))
    await asked.wait()

    async def texts_gone(db, runs):
        if runs is None and then == "is killed":
            raise KeyboardInterrupt
        await commit(db, runs)
        if how == "all" and not gate.is_set():
            gate.set()
            await _over()

    async def merging(db):
        if not gate.is_set():
            gate.set()
            await _over()
            if then == "is killed":
                raise KeyboardInterrupt
            if then == "is overtaken":
                await run_redact.tidy()
        return await merge(db)
    monkeypatch.setattr(run_redact, "_commit_erase", texts_gone)
    monkeypatch.setattr(db_session, "drop_index_pieces", merging)
    erase = run_redact.redact_all if how == "all" else lambda: run_redact.redact_run(run_id)
    if then == "is killed":
        with pytest.raises(KeyboardInterrupt):
            await erase()
        async with _killed():
            assert await _said(client) == []
    else:
        got = await erase()
        assert (got[1] if how == "all" else got["outputs"]) == ("erased" if how == "all" else "later")
        await run_redact.tidy()
        assert await _said(client) == [] and tool_outputs.waiting() == set()


async def test_a_run_that_begins_after_the_last_batch_loses_nothing(client, model, monkeypatch):
    late = {}

    async def nothing(batch):
        pass

    async def erase_none(db, runs, of=run_redact._commit_erase):
        if runs is None:                                     # the last batch is done
            run = await _open("late")
            with execution_context.bind_run(run.run_id):
                late.update(run=run, copy=tool_outputs.save(TOLD, label="web_search"))
            late["command"] = background_tasks._tasks["b5"] = background_tasks.Task(
                id="b5", conversation_id="late", command=TOLD, cwd="/", run_id=run.run_id, unattended=False, state="exited")
            hands_service.trace({"run_id": run.run_id, "app": TOLD, "op": "click", "conversation": "late", "outcome": "ok"})
            async with client.db_maker() as other:                                     # its sub-session's brief is stored, its job not yet begun
                child = (await sub_sessions.create_child(other, "late")).id
                other.add(ArslanMessage(conversation_id=child, role="user", content=TOLD, source=sub_sessions.BRIEF_SOURCE))
                await other.commit()
        await of(db, runs)
    monkeypatch.setattr(run_redact, "_commit_erase", erase_none)
    _between_batches(monkeypatch, nothing)
    await _turn(), await _turn()
    assert await run_redact.redact_all() == (2, "erased")
    assert len(tool_outputs.copies()) == 1 and background_tasks.get("b5") is late["command"]
    assert (await _rows(client, ArslanMessage, ArslanMessage.source == sub_sessions.BRIEF_SOURCE))[0].content == TOLD
    assert TOLD in str(hands_service.read_trace()) and tool_outputs.waiting() == set() and not run_redact.erased_going(late["run"].run_id)
    await _close(late["run"])


@pytest.mark.parametrize("at", ["it is noted for undo", "its end is being stored", "its turn is being woken"])
@pytest.mark.parametrize("how", ["one", "all"])
async def test_a_command_whose_end_is_being_told_at_the_click_leaves_no_text(client, model, monkeypatch, how, at):
    """It has ended, so it no longer runs; its words are in no message yet, or the turn it wakes has no place yet."""
    where, name = {"it is noted for undo": (checkpoints, "note_command"), "its end is being stored": (memory, "add_message"),
                   "its turn is being woken": (background_jobs, "start")}[at]
    there, go, real = asyncio.Event(), asyncio.Event(), getattr(where, name)

    async def held(*args, **kwargs):
        there.set()
        await go.wait()
        return await real(*args, **kwargs)
    run_id, _ = await _turn()
    task = background_tasks.Task(id="b7", conversation_id="c", command=TOLD, cwd="/", run_id=run_id, unattended=False)
    task.future = asyncio.get_running_loop().create_future()
    with execution_context.bind_run(run_id):
        background_tasks.to_background(task, moved=False)
    task.log.write(TOLD.encode())
    monkeypatch.setattr(where, name, held)
    task.future.set_result({"exit_code": 0})
    await there.wait()
    got = (await client.post("/api/v1/runs/redact-all" if how == "all" else f"/api/v1/runs/{run_id}/redact")).json()
    assert got["outputs"] == "later"
    await run_redact.tidy()                                                            # the minute's try comes too early
    go.set()
    await task.ender
    if at == "its turn is being woken":                                                # that turn is a job: the next minute
        await _over()
        await run_redact.tidy()
    assert tool_outputs.waiting() == set() and await _said(client) == [] and background_tasks.get("b7") is None
    assert list(tool_outputs.outputs_dir().iterdir()) == []


async def test_a_command_that_ends_after_its_runs_batch_leaves_no_text(client, model, monkeypatch):
    woken = []

    async def wake(task, note):
        woken.append(note)
    monkeypatch.setattr(background_tasks, "_wake", wake)
    run_id, _ = await _turn()
    await _turn()
    task = background_tasks.Task(id="b7", conversation_id="c", command=TOLD, cwd="/", run_id=run_id, unattended=False)
    task.future = asyncio.get_running_loop().create_future()
    with execution_context.bind_run(run_id):
        background_tasks.to_background(task, moved=False)
    task.log.write(TOLD.encode())

    async def end(batch):
        if batch == 0:
            assert tool_outputs.waiting() == {run_id}                                  # marked with its batch, not at the end
            task.future.set_result({"exit_code": 0})
            await _until(lambda: task.ender is not None)
            await task.ender
    _between_batches(monkeypatch, end)
    assert await run_redact.redact_all() == (2, "erased") and task.ender.done()
    assert await _said(client) == [] and woken == [] and list(tool_outputs.outputs_dir().iterdir()) == []


async def test_an_erase_that_failed_as_its_run_ended_is_tried_again_after_the_last_batch(client, model, monkeypatch):
    going = await _open()
    await _turn()
    redact = run_redact._redact

    async def fails(runs):
        raise OSError("disk full")

    async def end(batch):
        if batch == 0:
            with monkeypatch.context() as full:
                full.setattr(run_redact, "_redact", fails)
                await _close(going)
            assert tool_outputs.waiting() == {going.run_id} and run_redact._redact is redact
    _between_batches(monkeypatch, end)
    assert await run_redact.redact_all() == (2, "erased")
    assert tool_outputs.waiting() == set() and await _said(client) == []


async def test_a_cut_between_two_batches_loses_nothing_of_those_done(client, model, monkeypatch):
    """The first run still goes when the app is killed; what it left goes at the next start, and the second one's stays."""
    going = await _open()
    other, _ = await _turn()
    for run_id in (going.run_id, other):
        with execution_context.bind_run(run_id):
            tool_outputs.save(TOLD, label="web_search")

    async def cut(batch):
        raise KeyboardInterrupt
    _between_batches(monkeypatch, cut)
    with pytest.raises(KeyboardInterrupt):
        await run_redact.redact_all()
    assert tool_outputs.waiting() == {going.run_id}
    async with _killed():
        assert [run for _, run in tool_outputs.copies()] == [other] and tool_outputs.waiting() == set()


async def test_a_crash_between_the_commit_and_the_files_is_made_good_at_start(client, model, monkeypatch):
    run_id, _ = await _turn()
    with execution_context.bind_run(run_id):
        tool_outputs.save(TOLD, label="web_search")

    def cut(*args, **kwargs):
        raise KeyboardInterrupt
    with monkeypatch.context() as crash:
        crash.setattr(run_redact, "_erase_files", cut)
        with pytest.raises(KeyboardInterrupt):
            await run_redact.redact_run(run_id)
    assert tool_outputs.waiting() == {run_id} and len(tool_outputs.copies()) == 1
    async with _killed():
        assert list(tool_outputs.outputs_dir().iterdir()) == []


# -- a schedule's run ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("own_chat", [True, False])
@pytest.mark.parametrize("when", ["after it paused", "while the last one goes"])
async def test_why_a_schedule_paused_loses_the_error_text_of_an_erased_run(client, model, when, own_chat):
    async with client.db_maker() as db:
        db.add(task := ScheduledTask(name="Morning", prompt="Look", schedule_kind="interval", interval_s=3600, enabled=True,
                                     conversation_id="sched" if own_chat else None))
        await db.commit()
        task_id = task.id
        chat = task.conversation_id or f"scheduled-{task_id}"

    async def fire(erase=False):
        recorder = await _open(chat)
        if erase:
            await run_redact.redact_run(recorder.run_id)
        await _close(recorder)
        async with client.db_maker() as db:
            db.add(row := ScheduledTaskRun(task_id=task_id))
            await db.commit()
        await scheduler.record_outcome(task_id, False, row_id=row.id, run_id=recorder.run_id, reason=f"it said {TOLD}: 50%_ " + "x" * 600)
        return recorder.run_id
    during = when.startswith("while")
    runs = [await fire(), await fire(), await fire(erase=during)]
    if not during:
        [task] = await _rows(client, ScheduledTask)
        assert TOLD in task.paused_reason and TOLD in str([row.content for row in await _rows(client, ArslanMessage)])
        await run_redact.redact_run(runs[-1])
    [task] = await _rows(client, ScheduledTask)
    [notice] = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == chat)
    fires = await _rows(client, ScheduledTaskRun)
    assert (task.enabled, task.paused_reason) == (False, f"连续失败 3 次:{run_redact.ERASED}")
    assert notice.content == f"定时任务「Morning」连续失败 3 次,已自动暂停:{run_redact.ERASED}"
    assert [TOLD in (row.reason or "") for row in fires] == [True, True, False]


async def test_the_inbox_proposes_no_erased_work(client, model):
    async with client.db_maker() as db:
        for n, goal in enumerate((run_redact.ERASED, "Sort the notes")):
            db.add(CompanionTask(id=f"job-{n}", conversation_id="c", phase="failed", budget={}, spec_revision=1, attempt_id=f"a{n}",
                                 privacy={"driver": {"kind": "background"}}, updated_at=datetime(2026, 1, 5)))
            await db.flush()
            db.add(TaskRevision(task_id=f"job-{n}", revision=1, spec={"instruction": goal, "acceptance": []}))
        await db.commit()
    found = await proactive_detectors.job_followups(proactive_detectors.Context(
        now=datetime(2026, 1, 5) + proactive_detectors.SETTLE + timedelta(minutes=1), config=None))
    assert [one.candidate.params["goal"] for one in found] == ["Sort the notes"]


async def test_what_he_typed_in_a_sub_session_stays_with_its_turn(client, model):
    brief = f"Look at the list {TOLD}"
    run_id, [begun] = await _turn(("start_sub_session", {"brief": brief}))
    await _over()
    child = begun["sub_session_id"]
    async with client.db_maker() as db:
        typed = ArslanMessage(conversation_id=child, role="user", content="And shorter, please.")
        db.add(typed)
        db.add(own := Run(conversation_id=child, kind="host", user_message="And shorter, please.", status="completed",
                          system_prompt="his own turn's"))
        await db.commit()
        typed, own = typed.id, own.id
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 1}
    said = {row.id: row.display_content or row.content for row in await _rows(client, ArslanMessage, ArslanMessage.conversation_id == child)}
    assert said[typed] == "And shorter, please." and "done" in said.values() and TOLD not in str(said)
    [his] = await _rows(client, Run, Run.id == own)
    assert (his.user_message, his.system_prompt) == ("And shorter, please.", "his own turn's")


async def test_all_is_as_it_was_and_reaches_every_goal_and_brief(client, model, monkeypatch):
    monkeypatch.setattr(run_redact, "_BATCH", 1)
    goal, brief = f"Sort the files {TOLD}", f"Find a title {TOLD}"
    await _turn(("start_background_work", {"goal": goal, "criteria": []}),
                ("start_sub_session", {"brief": brief}))
    await _over()
    got = (await client.post("/api/v1/runs/redact-all")).json()
    assert got == {"redacted": len(await _rows(client, Run)), "outputs": "erased"}
    for table in (Run, RunStep, TaskRevision, ArslanMessage):
        assert TOLD not in str([vars(row) for row in await _rows(client, table)]), table
    assert background_jobs._jobs == {}


async def test_a_circle_in_the_marks_ends(client):
    async with client.db_maker() as db:
        runs = [Run(conversation_id="c", user_message="q", status="completed") for _ in range(3)]
        db.add_all(runs)
        await db.commit()
        one, two, three = (run.id for run in runs)
        for by, run in ((one, two), (two, one), (two, three), (three, three)):
            task = f"job-by-run{by}-{uuid.uuid4()}"
            db.add(CompanionTask(id=task, conversation_id="c", phase="succeeded", budget={}, attempt_id=(attempt := uuid.uuid4().hex)))
            await db.flush()
            db.add(TaskAttempt(id=attempt, task_id=task, number=1, spec_revision=1, status="succeeded", run_ids=[run]))
        await db.commit()
        assert await run_redact.started(db, {one}) == ({one, two, three}, NONE | {"ended": 4})


# -- the mark ------------------------------------------------------------------------------------------------------------

def test_a_mark_is_a_number_and_nothing_else():
    tail = str(uuid.uuid4())
    assert background_jobs.started_by(f"job-by-run12-{tail}") == 12
    for other in (f"job-{tail}", f"job-by-run-{tail}", f"job-by-run12x-{tail}", f"job-by-run-1-{tail}", f"x job-by-run12-{tail}",
                  f"job-by-run12-{tail}\n", f"job-by-run12-{tail}x", "job-by-run12-", f"job-by-run١٢-{tail}",
                  f"job-sub-summary-{tail}", f"job-sub-summary-job-by-run12-{tail}", ""):
        assert background_jobs.started_by(other) is None, other


async def test_the_mark_is_the_servers_whatever_a_call_says(client, model):
    """And whoever matches on a job's id reads it as an ordinary job's."""
    forged = f"job-by-run999-{uuid.uuid4()}"
    run_id, [begun] = await _turn(("start_background_work", {"goal": forged, "criteria": [], "by_run": 999, "job_id": forged}))
    assert background_jobs.started_by(begun["job_id"]) == run_id and len(begun["job_id"]) <= 80
    assert not sub_sessions.is_summary(begun["job_id"])
    await _over()
    typed = await phone_reads.start_task("Water the plants", [])
    await _over()
    async with client.db_maker() as db:
        ids = [row.id for row in (await db.execute(select(CompanionTask))).scalars()]
    assert sorted(background_jobs.started_by(one) is not None for one in ids) == [False, True], typed


async def test_work_from_before_the_mark_is_said_to_be_unknown(client, model):
    run_id, [begun] = await _turn(("start_background_work", {"goal": f"Sort {TOLD}", "criteria": []}))
    await _over()
    async with client.db_maker() as db:
        db.add(RunStep(run_id=run_id, seq=9, kind="tool_call", ref={"tool": "start_background_work", "ok": True}, detail={}))
        db.add(RunStep(run_id=run_id, seq=10, kind="tool_call", ref={"tool": "start_background_work", "ok": False}, detail={}))
        await db.commit()
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 1, "older_unknown": True}
    async with client.db_maker() as db:             # nor does an older command's end say whose it was
        old = Run(conversation_id="d", user_message="q", status="completed")
        db.add(old)
        await db.commit()
        db.add(ArslanMessage(conversation_id="d", role="arslan", content="x", background_end=json.dumps({"id": "b1"})))
        await db.commit()
        assert (await run_redact.started(db, {old.id}))[1] == NONE | {"older_unknown": True}


# -- what no person typed ------------------------------------------------------------------------------------------------

async def test_a_goal_and_criteria_a_tool_wrote_go_and_what_they_led_to_stays(client, model):
    criteria = [{"description": f"It names {TOLD}", "kind": "mentions", "target": TOLD},
                {"description": f"Saved in {TOLD}", "kind": "file_saved", "target": f"/tmp/{TOLD}.md", "minimum": 2},
                {"description": f"Read {TOLD}", "kind": "sources_read", "target": TOLD}, {"description": f"Look {TOLD}", "kind": "glance"},
                {"description": f"Judge {TOLD}"}]
    run_id, [begun] = await _turn(("start_background_work", {"goal": f"Write it up {TOLD}", "criteria": criteria}))
    await _over()
    job = begun["job_id"]
    [before] = await _rows(client, CompanionTask, CompanionTask.id == job)
    was = [row.spec for row in await _rows(client, TaskRevision, TaskRevision.task_id == job)]
    await _erase(client, run_id)
    [after] = await _rows(client, CompanionTask, CompanionTask.id == job)
    specs = [row.spec for row in await _rows(client, TaskRevision, TaskRevision.task_id == job)]
    assert TOLD in str(was) and TOLD not in str(specs) and (after.phase, after.results) == (before.phase, before.results)
    for spec, old in zip(specs, was, strict=True):
        assert spec["instruction"] == run_redact.ERASED and TaskSpec.model_validate(spec)
        assert [(c["id"], c["evaluator"], (c["rule"] or {}).get("kind"), (c["rule"] or {}).get("minimum")) for c in spec["acceptance"]] == [
            (c["id"], c["evaluator"], (c["rule"] or {}).get("kind"), (c["rule"] or {}).get("minimum")) for c in old["acceptance"]]
    assert all(run.user_message == run_redact.ERASED for run in await _runs_of(client, job))


async def test_a_goal_the_user_typed_stays(client, model):
    """From the phone, with its criteria; and one the model passed on in his own words, whose criteria are its own."""
    await phone_reads.start_task("Water the plants\nin the hall", ["All of them"])
    async with client.db_maker() as db:
        db.add(ArslanMessage(conversation_id="c", role="user", content="Please sort my notes by year."))
        await db.commit()
    run_id, _ = await _turn(("start_background_work", {"goal": "sort my notes by year.", "criteria": [{"description": TOLD}]}))
    await _over()
    await client.post("/api/v1/runs/redact-all")
    specs = [row.spec for row in await _rows(client, TaskRevision)]
    assert {spec["instruction"]: [check["description"] for check in spec["acceptance"][1:]] for spec in specs} == {
        "Water the plants in the hall": ["All of them"], "sort my notes by year.": [run_redact.ERASED]}
    assert {run.user_message for run in await _rows(client, Run)} == {"hi", "Water the plants in the hall", "sort my notes by year."}


async def test_a_goal_given_with_the_command_stays_with_its_criteria(client):
    """`/goal`: the user's words in full, though no message holds them."""
    spec = {"instruction": "Ship it", "acceptance": [{"id": "criterion-1", "description": "It builds", "evaluator": "host"}]}
    async with client.db_maker() as db:
        db.add(run := Run(conversation_id="c", user_message="Ship it", status="completed"))
        db.add(CompanionTask(id="job-goal", conversation_id="c", phase="succeeded", budget={}, attempt_id="a",
                             privacy={"driver": {"kind": "background", "goal": True}}))
        await db.flush()
        db.add_all([TaskAttempt(id="a", task_id="job-goal", number=1, spec_revision=1, status="succeeded", run_ids=[run.id]),
                    TaskRevision(task_id="job-goal", revision=1, spec=spec)])
        await db.commit()
    background_jobs._jobs["job-goal"] = background_jobs.Job("job-goal", "c", "Ship it", [], phase="finished", goal_spec=object(),
                                                            runs={run.id})
    await run_redact.redact_all()
    assert [row.spec for row in await _rows(client, TaskRevision)] == [spec]
    assert [row.user_message for row in await _rows(client, Run)] == ["Ship it"] and "job-goal" in background_jobs._jobs
    background_jobs._reset_for_tests()


async def test_a_job_at_work_keeps_its_goal_until_it_ends(client, model):
    """Its own run is erased while it goes: it is told what it was told, and then that goes too."""
    goal = f"Slow {TOLD}"
    model.hold[goal] = asyncio.Event()
    run_id, [begun] = await _turn(("start_background_work", {"goal": goal, "criteria": [{"description": TOLD}]}))
    await _until(lambda: model.asked and _job(goal).runs)
    [run] = await _runs_of(client, begun["job_id"])
    assert (await _erase(client, run.id))["outputs"] == "later"
    [row] = await _rows(client, TaskRevision, TaskRevision.task_id == begun["job_id"])
    assert row.spec["instruction"] == goal
    model.hold[goal].set()
    await _over()
    await run_redact.tidy()                          # the next minute
    [row] = await _rows(client, TaskRevision, TaskRevision.task_id == begun["job_id"])
    assert TOLD not in str(row.spec) and not await _holds(client, run.id) and background_jobs._jobs == {}
    assert (await _rows(client, CompanionTask))[0].phase == "waiting_user" and tool_outputs.waiting() == set()


async def test_a_brief_from_outside_keeps_saying_that_it_was(client, model):
    """A later turn there still starts as having read outside content."""
    run_id, [begun] = await _turn(("start_sub_session", {"brief": f"Do {TOLD}"}))
    await _over()
    where = (ArslanMessage.conversation_id == begun["sub_session_id"], ArslanMessage.role == "user")
    [was] = await _rows(client, ArslanMessage, *where)
    await _erase(client, run_id)
    [brief] = await _rows(client, ArslanMessage, *where)
    assert was.content.startswith(untrusted.USER_FRAMES) and brief.content.startswith(untrusted.USER_FRAMES)
    assert TOLD not in f"{brief.content}{brief.display_content}"


async def test_a_woken_turn_is_told_how_the_command_went_and_stores_none_of_it(client, model):
    run_id, _ = await _turn()
    task = background_tasks.Task(id="b7", conversation_id="c", command=f"make {TOLD}", cwd="/", run_id=run_id, unattended=False,
                                 state="exited", exit_code=3, ended=0.0, started=0.0)
    task.log.write(f"last line {TOLD}".encode())
    await background_tasks._wake(task, background_tasks.ended_note(task))
    await _over()
    assert f"last line {TOLD}" in model.asked[-1] and f"make {TOLD}" in model.asked[-1] and "exit code 3" in model.asked[-1]
    [job] = background_jobs._jobs.values()
    [woken] = await _runs_of(client, job.job_id)
    assert background_jobs.started_by(job.job_id) == run_id and TOLD not in woken.user_message
    assert TOLD not in str([row.spec for row in await _rows(client, TaskRevision)]) and TOLD not in str(job.frame())
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 1}
