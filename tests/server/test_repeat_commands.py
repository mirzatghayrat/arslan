"""Hands-off design 6.4 #8: a command that succeeded may run again in the same run of its task (a test or a build after
an edit). Everything else the action journal refuses to repeat is still refused: other tools, an unknown outcome, and
a command an earlier attempt of a resumed task already finished."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from arslan.companion.contracts import TaskSpec
from server.db.models import TaskAction
from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, host_run, permissions
from server.services.task_repository import TaskError, repository
from tests.server.test_job_checks_0159 import check, command_result, disk, home, outcome  # noqa: F401 — fixtures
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
async def test_any_other_tool_that_succeeded_is_still_refused(execution_db, disk, tool, arguments):  # noqa: F811
    _, refused = await outcome(*[(tool, arguments, {"ok": True})] * 2)
    assert refused == [None, "task_action_already_completed"]


async def test_a_repeat_whose_outcome_is_unknown_is_not_repeated_again(execution_db, disk):  # noqa: F811
    killed = command_result(-15, error="exit code -15")
    task, refused = await outcome(("run_command", TESTS, command_result(0)), ("run_command", TESTS, killed),
                                  ("run_command", TESTS, command_result(0)))
    assert refused == [None, None, "task_reconciliation_required"]
    assert (task.phase, task.pause_reason) == ("waiting_user", "task_reconciliation_required")


async def _task():
    """A running task with one finished run of TESTS in it; returns what starts that command again."""
    spec = TaskSpec.model_validate({"id": "again", "instruction": "Build it", "locale": "en",
                                    "scope": {"kind": "task", "owner_id": "local", "task_id": "again"},
                                    "acceptance": [check("text", contains=["Done"]).model_dump()]})
    async with repository() as repo:
        created = await repo.create(spec, "again")
        await repo.start(spec.id, created["version"])

    async def prepare():
        async with repository() as repo:
            attempt = (await repo.get("again")).attempt_id
            action = await repo.prepare_action("again", attempt, tool_key="run_command", arguments=TESTS,
                                               effect="external_write")
            await repo.action_started("again", attempt, action["id"], arguments=TESTS)
            return attempt, action["id"]
    attempt, action_id = await prepare()
    async with repository() as repo:
        await repo.action_finished("again", attempt, action_id, status="succeeded")
    return prepare


async def test_a_resumed_task_does_not_run_an_earlier_attempts_finished_command_again(execution_db):
    prepare = await _task()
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
