"""0.1.62 F1: a call never lasts past what the turn has left, and a stop by any time limit still hands the model the
output read so far. v0.1.69: `timeout_s` is the command's own limit, and only where the model gave one."""
import asyncio
import os
import time
from pathlib import Path

import pytest

from arslan import execution_budget
from arslan.execution_budget import Budget, Limits
from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.registry.executors import EXECUTORS
from server.services import background_tasks, permissions, terminal_exec, tool_outputs
from server.orchestrator import command_gate

run = EXECUTORS["run_command"].execute


@pytest.fixture
def own_folder(execution_db):
    folder = Path(os.environ["ARSLAN_DEFAULT_WORKSPACE"])
    folder.mkdir(parents=True, exist_ok=True)       # terminal_exec.run is called directly below
    return folder


@pytest.fixture
def no_cards(monkeypatch):
    async def no():
        return False
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", no)

    async def off(db):
        return False
    # v0.1.66 (the switch read twice): the command reads the switch again as it starts; the same as the gate saw
    from server.services import settings_service
    monkeypatch.setattr(settings_service, "terminal_sandbox_enabled", off)


async def _yes(command, argv, **kw):
    return True


async def _resolve():
    return [{"key": "run_command", "description": "run"}]


def _budget_with(remaining_s: float) -> Budget:
    """A turn budget with about `remaining_s` of wall time left."""
    return Budget(Limits(wall_seconds=remaining_s))


@pytest.fixture
def captured(monkeypatch):
    """terminal_exec.run replaced: records the time limit it was given, never runs anything."""
    calls: list[dict] = []

    async def fake_run(command, **kw):
        # `timeout_s` is the process's own limit: what the model gave, None where it gave none and someone answers in
        # the chat, the wait plus 30 min where nobody does. `call_limit` (`HELD_LIMIT_S`) bounds what a returned call
        # left holding its output, and is within what the run has left.
        calls.append({**kw, "call_limit": terminal_exec.HELD_LIMIT_S.get()})
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(kw.get("cwd"))}
    monkeypatch.setattr(terminal_exec, "run", fake_run)
    return calls


# ── the limit follows the command's own argument ──────────────────────────────────────

async def test_a_long_command_outlives_the_tool_loops_default(own_folder, no_cards):
    # The loop's per-tool default (here 1 s, 20 s in the app) no longer cuts run_command.
    r = await tool_loop._run_tool(
        "run_command", {"command": "sleep 2; echo done"}, "{}", ToolTurn(resolve_tools=_resolve,
        emit=lambda e: None, tool_timeout_s=1, tool_trace=[], convo=[], confirm_command=_yes,
        conversation_id="c1"))
    assert r["ok"] is True, r
    assert "done" in r["stdout"]


async def test_the_model_may_ask_for_up_to_an_hour(own_folder, captured):
    with execution_budget.scope(_budget_with(7200)), permissions.asking_with(_yes):
        r = await run({"command": "true", "timeout_s": 3000})
        assert captured[-1]["call_limit"] == captured[-1]["timeout_s"] == 3000
        assert "timeout_note" not in r                               # nothing was shortened
        r = await run({"command": "true", "timeout_s": 5000})
        assert captured[-1]["timeout_s"] == 3600
        assert "5000" in r["timeout_note"] and "3600 s" in r["timeout_note"] and "\n" not in r["timeout_note"]
        r = await run({"command": "true"})
        assert captured[-1]["timeout_s"] is None                     # none given, nobody's to stop: no limit
        assert captured[-1]["call_limit"] == 120 and "timeout_note" not in r


async def test_with_no_budget_the_hour_is_the_only_limit(own_folder, captured):
    assert execution_budget.current() is None
    r = await run({"command": "true", "timeout_s": 3600})
    assert captured[-1]["call_limit"] == 3600 and "timeout_note" not in r


async def test_a_long_call_ends_where_the_run_wraps_up(own_folder, captured):
    """Over ten minutes only up to the soft limit: the time from there to the hard one is for delivering. The
    command's own `timeout_s` is as the model gave it: once handed back it no longer holds the turn."""
    job = execution_budget.run_budget("standard")                    # wraps up at 1800 s, stopped at 2700 s
    with execution_budget.scope(job):
        job.started -= 300
        r = await run({"command": "true", "timeout_s": 3600})
        assert 1498 <= captured[-1]["call_limit"] <= 1500
        assert "timeout_note" not in r
        job.started -= 1490                                          # 10 s before the wrap-up, 910 s before the stop
        await run({"command": "true", "timeout_s": 3600})
        assert captured[-1]["call_limit"] == 600                     # what a command could always have there
        await run({"command": "true"})
        assert captured[-1]["call_limit"] == 120


async def test_time_spent_on_a_card_is_not_taken_from_the_command(own_folder, captured):
    job = execution_budget.run_budget("standard")
    with execution_budget.scope(job):
        async with asyncio.timeout(job.remaining_seconds()) as clock:
            with execution_budget.running_clock(job, clock):
                with execution_budget.paused():
                    await asyncio.sleep(3)
                await run({"command": "true", "timeout_s": 3600})
    assert captured[-1]["call_limit"] >= 1798                        # 1796 if the card's 3 s had counted


async def test_a_background_start_keeps_its_ten_minutes_for_held_output(own_folder, captured):
    """`timeout_s` doesn't limit a background command; it only bounds what its shell left holding the output."""
    with execution_budget.scope(_budget_with(7200)):
        r = await run({"command": "true", "timeout_s": 3600, "run_in_background": True})
    assert captured[-1]["call_limit"] == 600 and "timeout_note" not in r


async def test_the_model_reads_that_its_request_was_shortened(own_folder, no_cards, captured):
    convo: list = []
    with execution_budget.scope(_budget_with(700)):
        r = await tool_loop._run_tool(
            "run_command", {"command": "true", "timeout_s": 7200}, "{}", ToolTurn(resolve_tools=_resolve,
            emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=convo, confirm_command=_yes,
            conversation_id="c1"))
    assert "shortened to 3600 s" in r["timeout_note"]
    assert "shortened to 3600 s" in str(convo)


async def test_the_loops_backstop_comes_after_the_calls_own_end(own_folder, no_cards, monkeypatch):
    """With and without a budget: a goal's own check, which ends in its call, is never cut before its command's limit;
    a call that hands its command back has under two minutes; neither goes past the run's hard stop."""
    from server.orchestrator import tool_execute
    seen: list = []

    async def fake_run(command, **kw):
        seen.append(("command", terminal_exec.HELD_LIMIT_S.get()))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(kw.get("cwd"))}
    monkeypatch.setattr(terminal_exec, "run", fake_run)
    real = tool_execute.own_work

    async def own_work(start, seconds):
        seen.append(("backstop", seconds))
        return await real(start, seconds)
    monkeypatch.setattr(tool_execute, "own_work", own_work)

    async def limits(host_check=True):
        seen.clear()
        await tool_loop._run_tool(
            "run_command", {"command": "true", "timeout_s": 3600}, "{}", ToolTurn(resolve_tools=_resolve,
            emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=[], confirm_command=_yes,
            conversation_id="c1", host_check=host_check))
        found = dict(seen)
        return found["command"], found["backstop"]
    command, backstop = await limits()
    assert (command, backstop) == (3600, 3615)
    assert (await limits(host_check=False))[1] == 115
    with execution_budget.scope(_budget_with(900)):
        command, backstop = await limits()
    assert 868 <= command <= 870 < backstop <= 890


async def test_the_limit_never_outruns_the_turn(own_folder, captured):
    # 100 s left in the turn, 600 asked: 30 s stay for the model call that wraps up.
    with execution_budget.scope(_budget_with(100)):
        await run({"command": "true", "timeout_s": 600})
    assert 69 <= captured[-1]["call_limit"] <= 70


async def test_near_the_end_of_the_turn_the_wait_is_what_is_left(own_folder, no_cards, monkeypatch):
    """The wait is one number, but never past the turn: 37 s left, 30 kept for the reply, so about 7 s."""
    monkeypatch.setattr(terminal_exec, "WAIT_S", 20)
    began = time.monotonic()
    try:
        with execution_budget.scope(_budget_with(37)), permissions.asking_with(_yes):
            token = tool_outputs.conversation.set("c1")
            try:
                r = await run({"command": "sleep 60"})
            finally:
                tool_outputs.conversation.reset(token)
        assert r["handed_back"] is True and time.monotonic() - began < 12, r
    finally:
        await background_tasks.stop_all()
        background_tasks._reset_for_tests()


async def test_without_time_left_the_command_never_starts(own_folder, captured):
    with execution_budget.scope(_budget_with(20)):
        r = await run({"command": "touch should-not-exist", "timeout_s": 600})
    assert captured == []
    assert r["ok"] is False and r["code"] == "time_limit" and r["executed"] is False


async def test_a_background_job_gets_the_same_rule(own_folder, captured):
    job = execution_budget.run_budget("standard")
    with execution_budget.scope(job):
        await run({"command": "true", "timeout_s": 600})
        assert captured[-1]["call_limit"] == 600          # plenty left: the full 600
        job.started -= job.limits.wall_seconds - 100      # now 100 s left
        await run({"command": "true", "timeout_s": 600})
        assert 69 <= captured[-1]["call_limit"] <= 70 and captured[-1]["timeout_s"] == 600      # given: its own limit
        await run({"command": "true"})
    assert captured[-1]["timeout_s"] == terminal_exec.WAIT_S + 1800              # nobody watches a job: 30 min more


# ── a stop by a time limit keeps the output ───────────────────────────────────────────

async def test_a_timeout_hands_over_the_output_read_so_far(own_folder):
    started = time.monotonic()
    r = await run({"command": "echo started; sleep 30", "timeout_s": 5})
    assert r["ok"] is False and r["code"] == "time_limit"
    assert r["error"] == "stopped after 5 s"            # M2 counts this exact text
    assert "started" in r["stdout"]
    assert time.monotonic() - started < 15


async def test_the_output_kept_in_memory_is_capped(own_folder):
    total = 20_000_000
    r = await terminal_exec.run(
        f"echo START; head -c {total} /dev/zero | tr '\\0' x; echo; echo END",
        cwd=own_folder, timeout_s=60)
    assert r["ok"] is True
    assert r["dropped_bytes"] >= total - terminal_exec.MAX_BUFFER_BYTES
    assert r["stdout"].startswith("START") and r["stdout"].rstrip().endswith("END")
    saved = Path(r["full_output_path"])
    assert saved.stat().st_size <= terminal_exec.MAX_BUFFER_BYTES + 4096


async def test_the_loops_backstop_says_it_was_the_time_limit(own_folder, no_cards, monkeypatch):
    class Stuck:
        key = "run_command"
        timeout_s = terminal_exec.MAX_TIMEOUT_S + 15

        async def execute(self, args):
            await asyncio.sleep(30)
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", Stuck())
    # 10.5 s left: the backstop is what is left minus 10 s, so it fires after ~0.5 s.
    with execution_budget.scope(_budget_with(10.5)):
        r = await tool_loop._run_tool(
            "run_command", {"command": "ls"}, "{}", ToolTurn(resolve_tools=_resolve, emit=lambda e: None,
            tool_timeout_s=20, tool_trace=[], convo=[], confirm_command=_yes, conversation_id="c1"))
    assert r["ok"] is False and r["code"] == "time_limit"
    assert r["error"] == "stopped by the time limit; no output was captured"
