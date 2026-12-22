"""Erasing a run's details goes down to the work it started that has ended: background jobs, sub-sessions, the turn a
background command's end woke. A goal, criteria and a brief no person typed go with them; what the user typed stays.

The jobs run for real (runner, task rows, tool loop) with a scripted model."""
import asyncio
import json
import uuid

import pytest
from sqlalchemy import select

from arslan.companion.contracts import TaskSpec
from arslan.models import LLMResponse
from server.db.models import ArslanMessage, CompanionTask, Run, RunStep, TaskAttempt, TaskRevision
from server.orchestrator import tool_loop, untrusted
from server.registry import task_tools
from server.services import (approvals, background_jobs, background_tasks, execution_context, permissions, personal_context,
                             phone_reads, run_recorder, run_redact, sub_sessions, tool_outputs)

TOLD = "ZzToldzZ"                               # in every text a tool wrote, and in nothing that stays
NONE = {"ended": 0, "going": 0, "older_unknown": False}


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


@pytest.fixture
async def model(client, tmp_path, monkeypatch):
    async def reached(job, text):
        return False
    scripted = _Model()
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: scripted)
    monkeypatch.setattr(background_jobs, "_goal_not_reached", reached)
    monkeypatch.setattr(sub_sessions, "POLL_SECONDS", 0.01)
    modules = (background_jobs, approvals, sub_sessions, background_tasks)
    for module in modules:
        module._reset_for_tests()
    run_redact._going.clear()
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


async def _turn(*calls, conversation="c"):
    """A run of the user's that made these calls, each a tool's name and arguments. Returns its id and the results."""
    async def ask(frame):
        raise AssertionError("no card")
    recorder = await run_recorder.RunRecorder.start(conversation_id=conversation, spawn_name="Arslan", user_message="hi", kind="host")
    context = personal_context.TaskMemoryContext(task_id="t", run_id=f"run:{recorder.run_id}", conversation_id=conversation)
    results = []
    with permissions.asking_with(ask), personal_context.bind(context), execution_context.bind_run(recorder.run_id):
        for name, args in calls:
            executor = {"start_background_work": task_tools.StartBackgroundWorkExecutor,
                        "start_sub_session": task_tools.StartSubSessionExecutor}[name]()
            results.append(await executor.execute(args))
            for event in ({"type": "tool_call", "tool": name, "args_summary": json.dumps(args)},
                          {"type": "tool_result", "tool": name, "ok": results[-1]["ok"], "summary": "ok"}):
                recorder.tee(lambda event: None)(event)
    await recorder.finalize(summary_message_id=None, full_output="Started.")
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

async def test_three_levels_go_down_to_the_one_still_going_which_is_left(client, model):
    one, two = f"First {TOLD}", f"Second {TOLD}"
    model.starts[one], model.hold[two] = two, asyncio.Event()
    run_id, [begun] = await _turn(("start_sub_session", {"brief": one}))
    await _until(lambda: any(two in job.goal and job.runs for job in background_jobs.active()))
    await _over(one)
    first, second = _job(one), _job(two)
    [first_run], [second_run] = await _runs_of(client, first.job_id), await _runs_of(client, second.job_id)
    assert [background_jobs.started_by(job.job_id) for job in (first, second)] == [run_id, first_run.id]
    assert await _holds(client, first_run.id)

    assert await _erase(client, run_id) == {"redacted": True, "outputs": "erased", "started": NONE | {"ended": 1, "going": 1}}
    assert not await _holds(client, first_run.id) and await _holds(client, second_run.id)
    [brief], [left] = [await _rows(client, ArslanMessage, ArslanMessage.conversation_id == job.conversation_id, ArslanMessage.role == "user")
                       for job in (first, second)]
    assert (brief.display_content, left.content) == (run_redact.ERASED, two)
    assert background_jobs._jobs.get(first.job_id) is None and tool_outputs.waiting() == set()          # no mark for the one left

    model.hold[two].set()
    await _over(two)
    await run_redact.tidy()
    assert await _holds(client, second_run.id)
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 2}
    assert not await _holds(client, second_run.id)
    answers = await _rows(client, ArslanMessage, ArslanMessage.conversation_id == second.conversation_id, ArslanMessage.role == "arslan")
    assert [answer.display_content or answer.content for answer in answers] == ["done"]


async def test_what_ended_below_one_still_going_is_erased_and_it_isnt(client, model):
    one, two = f"First {TOLD}", f"Second {TOLD}"
    model.starts[one], model.hold[one] = two, asyncio.Event()
    run_id, _ = await _turn(("start_sub_session", {"brief": one}))
    await _until(lambda: any(two in job.goal for job in background_jobs._jobs.values()))
    await _over(two)
    first, second = _job(one), _job(two)
    assert (await _erase(client, run_id))["started"] == NONE | {"ended": 1, "going": 1}
    [below] = await _runs_of(client, second.job_id)
    [spec] = [row.spec for row in await _rows(client, TaskRevision, TaskRevision.task_id == first.job_id)]
    assert not await _holds(client, below.id) and one in spec["instruction"] and background_jobs._jobs[first.job_id] is first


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
        assert await run_redact.started(db, one) == ({one, two, three}, NONE | {"ended": 4})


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
        assert (await run_redact.started(db, old.id))[1] == NONE | {"older_unknown": True}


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
