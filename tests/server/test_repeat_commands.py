"""An action that succeeded may run again in the same run of its task, whatever its tool: a key pressed again, a test or a
build after an edit. Each run passes the same gates and cards as the first. What the action journal still refuses to
repeat: an unknown outcome, and an action an earlier attempt of a resumed task already finished."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from arslan.companion.contracts import TaskSpec
from server.db.models import Setting, TaskAction, TaskEvent
from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.registry import executors
from server.services import checkpoints, command_sandbox, host_run, permissions, task_service
from server.services.task_repository import TaskError, repository
from tests.server.scripted_turn import booted_db_fixture, turn_db_fixture  # noqa: F401 — fixtures
from tests.server.test_job_checks_0159 import check, command_result, disk, home, outcome  # noqa: F401 — fixtures
from tests.server.test_s1_mcp_approval import Asker, mcp, no, yes  # noqa: F401 — the fixture
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, ws  # noqa: F401 — fixtures
from tests.server.test_task_service import run

TESTS = {"command": "python3 -m pytest -q"}


async def test_a_command_that_succeeded_can_run_again(execution_db, disk):  # noqa: F811
    _, refused = await outcome(*[("run_command", TESTS, command_result(0))] * 3)
    assert refused == [None, None, None]
    async with execution_db() as db:
        [action] = (await db.execute(select(TaskAction))).scalars().all()      # one row per intent, used again
    assert (action.effect, action.status, action.version) == ("external_write", "succeeded", 9)


@pytest.mark.parametrize("tool,arguments", [
    ("write_file", {"path": "a.md", "content": "x"}), ("ssh_run", {"host": "h", "command": "make"}),
    ("mcp_9__send_message", {"text": "hi"}), ("run_python", {"code": "print(1)"})])
async def test_any_other_tool_that_succeeded_can_run_again(execution_db, disk, tool, arguments):  # noqa: F811
    _, refused = await outcome(*[(tool, arguments, {"ok": True})] * 2)
    assert refused == [None, None]
    async with execution_db() as db:
        [action] = (await db.execute(select(TaskAction))).scalars().all()
        finished = (await db.scalars(select(TaskEvent.payload).where(TaskEvent.kind == "action_finished"))).all()
    assert (action.status, action.version) == ("succeeded", 6)
    assert [event["status"] for event in finished] == ["succeeded"] * 2        # each run keeps its own record


@pytest.mark.parametrize("tool,arguments,unknown", [
    ("run_command", TESTS, command_result(-15, error="exit code -15")),
    ("mcp_9__send_message", {"text": "hi"}, {"ok": False, "error": "connection lost"})])
async def test_a_repeat_whose_outcome_is_unknown_is_not_repeated_again(execution_db, disk, tool, arguments,  # noqa: F811
                                                                       unknown):
    done = {"ok": True, "exit_code": 0}
    task, refused = await outcome((tool, arguments, done), (tool, arguments, unknown), (tool, arguments, done))
    assert refused == [None, None, "task_reconciliation_required"]
    assert (task.phase, task.pause_reason) == ("waiting_user", "task_reconciliation_required")


SEND = ("mcp_9__send_message", {"text": "hi"}, "external_write")
WRITE = ("write_file", {"path": "a.md", "content": "x"}, "local_write")
COMMAND = ("run_command", TESTS, "external_write")


async def _task(tool="run_command", arguments=TESTS, effect="external_write"):
    """A running task with one finished run of the action in it; returns what starts that action again."""
    spec = TaskSpec.model_validate({"id": "again", "instruction": "Build it", "locale": "en",
                                    "scope": {"kind": "task", "owner_id": "local", "task_id": "again"},
                                    "acceptance": [check("text", contains=["Done"]).model_dump()]})
    async with repository() as repo:
        created = await repo.create(spec, "again")
        await repo.start(spec.id, created["version"])

    async def prepare():
        async with repository() as repo:
            attempt = (await repo.get("again")).attempt_id
            action = await repo.prepare_action("again", attempt, tool_key=tool, arguments=arguments, effect=effect)
            await repo.action_started("again", attempt, action["id"], arguments=arguments)
            return attempt, action["id"]
    attempt, action_id = await prepare()
    async with repository() as repo:
        await repo.action_finished("again", attempt, action_id, status="succeeded")
    return prepare


@pytest.mark.parametrize("action", [COMMAND, SEND, WRITE], ids=["command", "send", "write"])
async def test_a_resumed_task_does_not_do_an_earlier_attempts_finished_action_again(execution_db, action):
    prepare = await _task(*action)
    async with repository() as repo:                                   # the app quits, and the user resumes the task
        await repo.recover_interrupted()
        await repo.start("again", (await repo.get("again")).version, explicit_resume=True)
    with pytest.raises(TaskError, match="task_action_already_completed"):
        await prepare()


async def test_a_repeat_cut_short_by_a_quit_is_unknown_and_blocks_the_resume(execution_db):
    prepare = await _task()
    await prepare()                                                    # running again when the app quits
    async with repository() as repo:
        await repo.recover_interrupted()
    async with execution_db() as db:
        assert (await db.execute(select(TaskAction))).scalar_one().status == "uncertain"
    with pytest.raises(TaskError, match="task_reconciliation_required"):
        async with repository() as repo:
            await repo.start("again", (await repo.get("again")).version, explicit_resume=True)


async def test_another_action_started_meanwhile_does_not_lose_the_success(execution_db):
    """Two calls of one batch run side by side: the repeat of a send, and after it a first write. The repeat never ran,
    so the send stays done, whatever the newest event of the task says."""
    again = await _task(*SEND)
    attempt, send = await again()
    async with repository() as repo:
        await repo.prepare_action("again", attempt, tool_key=WRITE[0], arguments=WRITE[1], effect=WRITE[2])
    async with repository() as repo:
        await repo.action_finished("again", attempt, send, status="failed", error_code="not_run")
    async with execution_db() as db:
        assert (await db.get(TaskAction, send)).status == "succeeded"


async def test_a_repeat_that_did_nothing_keeps_the_proof_of_the_success_and_its_own_ending(execution_db):
    from arslan.companion.contracts import ResourceRef
    first, review = (ResourceRef(id=f"proof:{n}", kind="document", revision=1, locator=f"/{n}") for n in (1, 2))
    again = await _task(*SEND)
    for ended in ({"status": "succeeded", "evidence": (first,)}, {"status": "failed", "error_code": "not_run"}):
        attempt, send = await again()
        async with repository() as repo:
            await repo.action_finished("again", attempt, send, **ended)
    async with execution_db() as db:
        row = await db.get(TaskAction, send)
    assert row.status == "succeeded" and [proof["id"] for proof in row.evidence] == ["proof:1"]
    await again()                                                      # running when the app quits; a review: not applied
    async with repository() as repo:
        await repo.recover_interrupted()
    async with execution_db() as db:
        version = (await db.get(TaskAction, send)).version
    async with repository() as repo:
        await repo.reconcile_action("again", send, expected_version=version, applied=False, evidence=(review,))
    async with execution_db() as db:
        assert (await db.get(TaskAction, send)).status == "succeeded"
        told = (await db.scalars(select(TaskEvent.payload).where(TaskEvent.kind == "action_reconciled"))).one()
    assert told["status"] == "not_applied"


async def test_a_repeated_command_passes_the_gate_and_its_card_again(execution_db, monkeypatch):
    """The card is asked before each run, and a No to a repeat runs nothing."""
    answers, cards, ran, results = [True, True, False], [], [], []

    async def yes(*_a, **_kw):
        return True

    async def card(command, argv, **_kw):
        cards.append(command)
        return answers[len(cards) - 1]

    class Executor:
        async def execute(self, args):
            ran.append(args["command"])
            return {"ok": True, "exit_code": 0, "stdout": f"run {len(ran)}", "stderr": "", "sandbox": "workspace"}

    async def tools():
        return [{"key": "run_command", "description": "run"}]
    command_sandbox._reset_for_tests()
    permissions._reset_for_tests()
    monkeypatch.setattr(command_gate, "_asks_for_everything", yes)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", Executor())

    async def function(conversation, message, emit):
        async def body(sink):
            for _ in answers:
                results.append(await tool_loop._run_tool("run_command", dict(TESTS), "{}", ToolTurn(
                    resolve_tools=tools, emit=emit, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=card, conversation_id=conversation)))
            return "Done"
        return await host_run.execute(conversation, message, emit, body)
    await run(function)
    assert [r["ok"] for r in results] == [True, True, False], results
    assert len(cards) == 3 and ran == [TESTS["command"]] * 2


def test_the_refusal_names_an_earlier_run_the_only_case_left():
    from server.orchestrator.tool_execute import _REFUSED_STEP
    assert "in an earlier run of this task" in _REFUSED_STEP["task_action_already_completed"]


async def _calls(*calls, **turn):
    """The calls, one after another, through every gate of the real tool path in one task; their results. A function
    among them is called in its turn."""
    results = []
    keys = sorted({step[0] for step in calls if not callable(step)})

    async def tools():
        return [{"key": key, "description": key} for key in keys]

    async def function(conversation, message, emit):
        async def body(sink):
            for step in calls:
                if callable(step):
                    step()
                    continue
                results.append(await tool_loop._run_tool(step[0], dict(step[1]), "{}", ToolTurn(
                    resolve_tools=tools, emit=emit, tool_timeout_s=20, tool_trace=[], convo=[],
                    conversation_id=conversation, **turn)))
            return "Done"
        return await host_run.execute(conversation, message, emit, body)
    await run(function)
    return results


async def test_each_repeat_of_an_external_tool_brings_its_own_card(mcp):  # noqa: F811
    """Two tools of one server, repeated with no grant: a card every time; a No to a repeat never reaches the server."""
    _, sent = mcp
    asker = Asker(yes(), yes(), yes(), yes(), no())
    write, delete = ("mcp_2__write_file", {"path": "/a"}), ("mcp_2__delete_file", {"path": "/a"})
    with permissions.asking_with(asker):
        results = await _calls(write, delete, write, delete, write)
    assert [result["ok"] for result in results] == [True] * 4 + [False]
    assert [frame["perm_kind"] for frame in asker.frames] == ["mcp_tool", "destructive"] * 2 + ["mcp_tool"]
    assert [name for name, _ in sent] == ["write_file", "delete_file"] * 2


class _Press:
    def __init__(self, answer):
        self.answer, self.runs = answer, 0

    async def execute(self, args):
        self.runs += 1
        return {"ok": True, "summary": self.answer(self.runs)}


async def _presses(monkeypatch, db, database, replies, answer):
    from tests.server.scripted_turn import Reply, Turn, run_turn, table
    key, press, turn = "mcp_9__press_key", _Press(answer), Turn()
    monkeypatch.setitem(executors.EXECUTORS, key, press)

    async def function(conversation, message, emit):
        await run_turn(turn, monkeypatch, database, [*replies(key), *[Reply("The page is at the end.")] * 3],
                       tools=table(key), budget=task_service.current_budget(), answers={})
        return turn.returned["final"]
    await run(function)
    async with db() as session:
        from server.db.models import CompanionTask
        task = (await session.scalars(select(CompanionTask))).one()
    return turn, press, task


def _one_by_one(count):
    from tests.server.scripted_turn import call
    return lambda key: [call(key, {"key": "ArrowRight"}, f"p{n}") for n in range(count)]


async def test_a_key_pressed_eight_times_goes_through_while_each_press_changes_the_page(monkeypatch, turn_db):
    turn, press, task = await _presses(monkeypatch, turn_db, turn_db, _one_by_one(8), lambda n: f"slide {n}")
    assert press.runs == 8 and turn.returned["stop_reason"] is None and task.pause_reason != "task_no_progress"


async def test_a_key_that_changes_nothing_still_ends_as_no_progress(monkeypatch, turn_db):
    """What stops an endless loop of the same succeeding action: the same result twelve times after the first."""
    turn, press, task = await _presses(monkeypatch, turn_db, turn_db, _one_by_one(20), lambda n: "pressed")
    assert press.runs == 13 and turn.returned["stop_reason"] == task.pause_reason == "task_no_progress"


async def test_two_identical_calls_in_one_batch_each_keep_their_own_result(monkeypatch, turn_db):
    from tests.server.scripted_turn import batch

    def both(key):
        return [batch((key, {"key": "ArrowRight"}, "first"), (key, {"key": "ArrowRight"}, "second"))]
    turn, press, _ = await _presses(monkeypatch, turn_db, turn_db, both, lambda n: f"slide {n}")
    told = {message["tool_call_id"]: str(message["content"]) for message in turn.requests[-1]["messages"]
            if message.get("role") == "tool"}
    assert "slide 1" in told["first"] and "slide 2" in told["second"] and press.runs == 2
    assert "slide 2" not in told["first"] and "slide 1" not in told["second"]
    async with turn_db() as db:
        events = (await db.scalars(select(TaskEvent.kind).where(TaskEvent.kind.like("action_%"))
                                   .order_by(TaskEvent.sequence))).all()
        assert (await db.scalars(select(TaskAction))).one().status == "succeeded"
    assert events == ["action_prepared", "action_started", "action_finished"] * 2       # in turn, never mixed


async def test_an_identical_call_while_the_first_still_runs_is_refused_and_changes_nothing(execution_db):
    """Not a batch (its writes run in turn): two callers at the same moment. The first keeps its row and its result."""
    started, release, ran = asyncio.Event(), asyncio.Event(), []

    async def function(conversation, message, emit):
        async def body(sink):
            runtime = task_service.current()

            async def send(arguments):
                ran.append(arguments)
                started.set()
                await release.wait()
                return {"ok": True, "summary": f"sent {len(ran)}"}
            first = asyncio.create_task(runtime.execute_tool(*SEND[:2], send))
            await started.wait()
            with pytest.raises(TaskError, match="task_reconciliation_required"):
                await runtime.execute_tool(*SEND[:2], send)
            release.set()
            assert (await first)["summary"] == "sent 1"
            assert (await runtime.execute_tool(*SEND[:2], send))["summary"] == "sent 2"
            assert runtime.reconciliation_required is False
            return "Done"
        return await host_run.execute(conversation, message, emit, body)
    await run(function)
    async with execution_db() as db:
        action = (await db.scalars(select(TaskAction))).one()
    assert len(ran) == 2 and (action.status, action.version) == ("succeeded", 6)


# Undo keeps its own copy of the folder per run and never reads the action's row, which a repeat uses again.

@pytest.fixture
async def folder(execution_db, ws):  # noqa: F811
    async with execution_db() as db:
        db.add(Setting(key="workspace_dir", value=str(ws)))
        await db.commit()
    return ws


async def _undo(db):
    from server.db.models import Run
    async with db() as session:
        run_id = (await session.scalars(select(Run.id).order_by(Run.id.desc()))).first()
    return (await checkpoints.restore_files(run_id))["runs"][0]


async def _allow(*_args, **_own):
    return True


async def test_the_same_file_written_twice_goes_back_to_before_the_first(execution_db, folder):
    write = ("write_file", {"path": "notes.md", "content": "by the turn"})
    made = ("write_file", {"path": "made.md", "content": "new"})
    results = await _calls(write, write, made, made, confirm_workspace_write=_allow)
    assert [result["ok"] for result in results] == [True] * 4, results
    assert (folder / "notes.md").read_text() == "by the turn"
    undone = await _undo(execution_db)
    assert undone["restored"] == ["notes.md"] and undone["trashed"] == ["made.md"]
    assert (folder / "notes.md").read_text() == "before" and not (folder / "made.md").exists()


@pytest.mark.skipif(not command_sandbox.available(), reason="needs the macOS sandbox")
async def test_a_file_deleted_made_again_and_deleted_goes_back_to_before_the_first(execution_db, folder):
    delete = ("run_command", {"command": "rm notes.md"})
    with permissions.asking_with(Asker()):        # someone to ask, as in a chat: commands work in the user's folder
        results = await _calls(delete, ("write_file", {"path": "notes.md", "content": "again"}), delete,
                               confirm_workspace_write=_allow, confirm_command=_allow)
    assert [result["ok"] for result in results] == [True] * 3, results
    assert not (folder / "notes.md").exists()
    undone = await _undo(execution_db)
    assert undone["restored"] == ["notes.md"] and (folder / "notes.md").read_text() == "before"


# A repeat that did nothing keeps the earlier success: a later attempt must not do the action again.

def _hold():
    """The turn ends waiting for the user, so its task can be resumed."""
    task_service.current().pause_reason = "task_input_required"


async def _resumed(db, *calls, **turn):
    """The user resumes the task `_calls` ran; the calls go through the real tool path again, in its next attempt."""
    from server.db.models import CompanionTask
    results = []
    async with db() as session:
        task = (await session.scalars(select(CompanionTask))).one()

    async def tools():
        return [{"key": key, "description": key} for key, _ in calls]

    async def body(emit):
        for key, arguments in calls:
            results.append(await tool_loop._run_tool(key, dict(arguments), "{}", ToolTurn(
                resolve_tools=tools, emit=emit, tool_timeout_s=20, tool_trace=[], convo=[], conversation_id="live",
                **turn)))
        _hold()
        return "Done"
    async with repository() as repo:
        value = await repo.start(task.id, task.version, explicit_resume=True)
    await task_service._run(value, lambda event: None, lambda emit: host_run.execute("live", "go on", lambda event: None, body))
    return results


async def _actions(db):
    async with db() as session:
        return [(row.status, row.error_code) for row in (await session.scalars(select(TaskAction))).all()]


@pytest.mark.parametrize("repeat", ["declined", "not ready", "nobody to ask", "plan mode"])
async def test_a_send_whose_repeat_never_ran_is_not_sent_again_after_a_resume(mcp, monkeypatch, repeat):  # noqa: F811
    from sqlalchemy import update

    from server.db.models import MCPServer
    from server.mcp import session as mcp_session
    maker, sent = mcp
    send = ("mcp_2__write_file", {"path": "/a"})
    real = mcp_session.manager.call_tool

    async def call_tool(server, name, args):
        out = await real(server, name, args)
        async with maker() as db:                          # right after the first send
            if repeat == "not ready":
                await db.execute(update(MCPServer).values(state="starting"))
            if repeat == "plan mode":
                db.add(Setting(key="default_permission_mode", value="plan"))
            await db.commit()
        if repeat == "nobody to ask":
            monkeypatch.setattr(permissions, "current_asker", lambda: None)
        return out
    monkeypatch.setattr(mcp_session.manager, "call_tool", call_tool)
    with permissions.asking_with(Asker(yes(), no())):
        first, second = await _calls(send, send, _hold)
    assert first["ok"] is True and second["ok"] is False and len(sent) == 1, second
    before_the_journal = repeat == "plan mode"              # its gate refuses first: the row isn't touched
    assert await _actions(maker) == [("succeeded", None if before_the_journal else "not_run")]
    async with maker() as db:
        ended = (await db.scalars(select(TaskEvent.payload).where(TaskEvent.kind == "action_finished"))).all()
        assert [event["status"] for event in ended] == ["succeeded", "failed"][:1 if before_the_journal else 2]
        await db.execute(update(MCPServer).values(state="ready"))
        await db.execute(Setting.__table__.delete())
        await db.commit()
    with permissions.asking_with(Asker(yes())):
        [again] = await _resumed(maker, send)
    assert again["ok"] is False and "earlier run of this task" in str(again) and len(sent) == 1


async def test_a_file_whose_second_write_is_refused_is_not_written_again_after_a_resume(execution_db, folder,
                                                                                         monkeypatch):
    write, ended = ("write_file", {"path": "made.md", "content": "new"}), [{"ok": True, "path": "made.md"},
                                                                            {"ok": False, "error": "cannot write"}]

    class Writes:
        async def execute(self, args):
            return ended.pop(0)
    monkeypatch.setitem(executors.EXECUTORS, "write_file", Writes())
    first, second = await _calls(write, write, _hold, confirm_workspace_write=_allow)
    assert first["ok"] is True and second["ok"] is False
    assert await _actions(execution_db) == [("succeeded", "known_local_failure")]
    [again] = await _resumed(execution_db, write, confirm_workspace_write=_allow)
    assert "earlier run of this task" in str(again)


async def test_a_command_that_ran_and_failed_may_run_again_after_a_resume(execution_db, folder, monkeypatch):
    """Its newest outcome counts (#1384). A repeat that never ran leaves what the newest real run did."""
    ended = [command_result(0), command_result(1), {"ok": False, "executed": False, "error": "declined"},
             command_result(0), {"ok": False, "executed": False, "error": "declined"}, command_result(0)]

    class Runs:
        async def execute(self, args):
            return ended.pop(0)
    monkeypatch.setitem(executors.EXECUTORS, "run_command", Runs())
    command = ("run_command", TESTS)
    with permissions.asking_with(Asker()):
        await _calls(command, command, command, _hold, confirm_command=_allow)
        assert await _actions(execution_db) == [("failed", "not_run")]
        rerun, declined = await _resumed(execution_db, command, command, confirm_command=_allow)
        assert rerun["ok"] is True and declined["ok"] is False
        assert await _actions(execution_db) == [("succeeded", "not_run")]
        [again] = await _resumed(execution_db, command, confirm_command=_allow)
    assert "earlier run of this task" in str(again) and len(ended) == 1


_ENDS = {"ok": ("succeeded", None), "never ran": ("failed", "not_run"), "known": ("failed", "known_local_failure"),
         "error": ("failed", "tool_failed"), "raised": ("failed", "tool_exception")}
DELETE = ("mcp_9__delete_mail", {"id": 1}, "destructive")


@pytest.mark.parametrize("action", [SEND, WRITE, DELETE, COMMAND], ids=["send", "write", "delete", "command"])
async def test_a_success_of_an_earlier_attempt_is_never_done_again_in_a_random_sequence(execution_db, action):
    """60 seeded sequences of runs, crashes, reviews and resumes of one action, each step checked against the rule
    itself: what an earlier attempt did is not done again, whatever the row says now. The one exception is a command
    whose newest real run exited with an error. An unknown outcome is never repeated."""
    import random

    from arslan.companion.contracts import ResourceRef
    tool, arguments, effect = action
    proof = ResourceRef(id="review:1", kind="document", revision=1, locator="/x")
    refused, ran, dice = 0, 0, random.Random(1412)
    for number in range(60):
        name = f"fuzz-{number}"
        spec = TaskSpec.model_validate({"id": name, "instruction": "Do it", "locale": "en",
                                        "scope": {"kind": "task", "owner_id": "local", "task_id": name},
                                        "acceptance": [check("text", contains=["Done"]).model_dump()]})
        async with repository() as repo:
            created = await repo.create(spec, name)
            await repo.start(name, created["version"])
        attempt, done_in, unknown, path = 1, None, False, []
        for _ in range(12):
            step = dice.choice([*_ENDS, "ok", "never ran", "crash", "resume", "resume"])
            path.append(step)
            async with repository() as repo:
                row = await repo.get(name)
            if step in ("crash", "resume"):
                started = None
                if step == "crash" and not unknown and done_in in (None, attempt):
                    async with repository() as repo:
                        started = await repo.prepare_action(name, row.attempt_id, tool_key=tool, arguments=arguments,
                                                            effect=effect)
                    if dice.random() < .5:
                        async with repository() as repo:
                            await repo.action_started(name, row.attempt_id, started["id"], arguments=arguments)
                    unknown = True
                async with repository() as repo:
                    await repo.recover_interrupted()
                if unknown:
                    async with execution_db() as db:
                        held = (await db.scalars(select(TaskAction).where(TaskAction.task_id == name))).one()
                    assert held.status == "uncertain", path
                    applied = dice.random() < .3
                    async with repository() as repo:
                        await repo.reconcile_action(name, held.id, expected_version=held.version, applied=applied,
                                                    evidence=(proof,))
                    unknown, done_in = False, attempt if applied else done_in
                async with repository() as repo:
                    await repo.start(name, (await repo.get(name)).version, explicit_resume=True)
                attempt += 1
                continue
            async def once(ended=step, attempt_id=row.attempt_id):
                async with repository() as repo:
                    prepared = await repo.prepare_action(name, attempt_id, tool_key=tool, arguments=arguments,
                                                         effect=effect)
                async with repository() as repo:
                    await repo.action_started(name, attempt_id, prepared["id"], arguments=arguments)
                async with repository() as repo:
                    await repo.action_finished(name, attempt_id, prepared["id"], status=_ENDS[ended][0],
                                               error_code=_ENDS[ended][1])
            if unknown or done_in not in (None, attempt):
                with pytest.raises(TaskError, match="reconciliation_required" if unknown else "already_completed"):
                    await once()
                    pytest.fail(f"ran again: {path}")
                refused += 1
                continue
            await once()
            ran += 1
            if step == "ok":
                done_in = attempt
            elif step == "raised" or (step == "error" and effect != "local_write"):
                unknown = True
            elif step == "known" and tool == "run_command":
                done_in = None
    assert refused > 50 and ran > 50             # both sides of the rule were reached
