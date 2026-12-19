"""0.1.62 F1: a command runs for its own time limit, never past what the turn has left,
and a stop by any time limit still hands the model the output read so far."""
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
from server.services import terminal_exec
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
        # L6 (#1266): the call waits for the command up to its limit (`HELD_LIMIT_S`), then moves it to the background;
        # `timeout_s` is now the process's own life there (None while someone answers in the chat, the limit plus
        # 30 min when nobody does), or the limit itself for a command that is stopped, not moved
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
    with execution_budget.scope(_budget_with(7200)):
        await run({"command": "true", "timeout_s": 3000})
        r = await run({"command": "sleep 1", "timeout_s": 3000})     # stopped at its limit, never moved
        assert captured[-2]["call_limit"] == 3000
        assert captured[-1]["call_limit"] == captured[-1]["timeout_s"] == 3000
        assert "timeout_note" not in r                               # nothing was shortened
        r = await run({"command": "true", "timeout_s": 5000})
        assert captured[-1]["call_limit"] == 3600
        assert "5000" in r["timeout_note"] and "3600 s" in r["timeout_note"]
        r = await run({"command": "true"})
        assert captured[-1]["call_limit"] == 120 and "timeout_note" not in r


async def test_with_no_budget_the_hour_is_the_only_limit(own_folder, captured):
    assert execution_budget.current() is None
    r = await run({"command": "true", "timeout_s": 3600})
    assert captured[-1]["call_limit"] == 3600 and "timeout_note" not in r


async def test_a_long_command_stops_where_the_run_wraps_up(own_folder, captured):
    """Over ten minutes only up to the soft limit: the time from there to the hard one is for delivering."""
    job = execution_budget.run_budget("standard")                    # wraps up at 1800 s, stopped at 2700 s
    with execution_budget.scope(job):
        job.started -= 300
        r = await run({"command": "true", "timeout_s": 3600})
        assert 1498 <= captured[-1]["call_limit"] <= 1500
        assert f"{captured[-1]['call_limit']} s" in r["timeout_note"] and "3600" in r["timeout_note"]
        assert "run_in_background" in r["timeout_note"] and "\n" not in r["timeout_note"]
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


async def test_the_note_names_the_background_only_where_there_is_one(own_folder, captured, monkeypatch):
    from server.services import background_tasks
    monkeypatch.setattr(background_tasks, "kept_from_background", lambda: "nothing may outlive this run")
    with execution_budget.scope(_budget_with(100)):
        r = await run({"command": "true", "timeout_s": 600})
    assert "shortened" in r["timeout_note"] and "run_in_background" not in r["timeout_note"]


async def test_a_background_start_keeps_its_ten_minutes_for_held_output(own_folder, captured):
    """`timeout_s` doesn't limit a background command; it only bounds what its shell left holding the output."""
    with execution_budget.scope(_budget_with(7200)):
        r = await run({"command": "true", "timeout_s": 3600, "run_in_background": True})
    assert captured[-1]["call_limit"] == 600 and "timeout_note" not in r


async def test_the_model_reads_that_its_request_was_shortened(own_folder, no_cards, captured):
    convo: list = []
    with execution_budget.scope(_budget_with(700)):
        r = await tool_loop._run_tool(
            "run_command", {"command": "true", "timeout_s": 3600}, "{}", ToolTurn(resolve_tools=_resolve,
            emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=convo, confirm_command=_yes,
            conversation_id="c1"))
    assert "shortened to 6" in r["timeout_note"]
    assert "shortened to 6" in str(convo)


async def test_the_loops_backstop_comes_after_the_commands_own_limit(own_folder, no_cards, monkeypatch):
    """With and without a budget: never before the command's limit, never past the run's hard stop."""
    from server.orchestrator import tool_execute
    seen: list = []

    async def fake_run(command, **kw):
        seen.append(("command", terminal_exec.HELD_LIMIT_S.get()))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(kw.get("cwd"))}
    monkeypatch.setattr(terminal_exec, "run", fake_run)
    real = tool_execute.within

    async def within(work, *, timeout):
        seen.append(("backstop", timeout))
        return await real(work, timeout=timeout)
    monkeypatch.setattr(tool_execute, "within", within)

    async def limits():
        seen.clear()
        await tool_loop._run_tool(
            "run_command", {"command": "true", "timeout_s": 3600}, "{}", ToolTurn(resolve_tools=_resolve,
            emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=[], confirm_command=_yes,
            conversation_id="c1"))
        found = dict(seen)
        return found["command"], found["backstop"]
    command, backstop = await limits()
    assert (command, backstop) == (3600, 3615)
    with execution_budget.scope(_budget_with(900)):
        command, backstop = await limits()
    assert 868 <= command <= 870 < backstop <= 890


async def test_the_limit_never_outruns_the_turn(own_folder, captured):
    # 100 s left in the turn, 600 asked: 30 s stay for the model call that wraps up.
    with execution_budget.scope(_budget_with(100)):
        await run({"command": "true", "timeout_s": 600})
        await run({"command": "sleep 1", "timeout_s": 600})
    assert 69 <= captured[-2]["call_limit"] <= 70       # the call returns (or moves it) before the turn ends
    assert 69 <= captured[-1]["call_limit"] <= 70 and 69 <= captured[-1]["timeout_s"] <= 70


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
    assert 69 <= captured[-1]["call_limit"] <= 70
    assert captured[-1]["timeout_s"] == captured[-1]["call_limit"] + 1800    # nobody watches a job: 30 min more


# ── a stop by a time limit keeps the output ───────────────────────────────────────────

async def test_a_timeout_hands_over_the_output_read_so_far(own_folder, monkeypatch):
    # L6 (#1266): a command still running at its limit moves to the background (test_background_tasks_1266); one that
    # isn't moved (`sleep`, the git-config or unread exceptions) is stopped as before, its output kept
    from server.services import background_tasks
    monkeypatch.setattr(background_tasks, "movable", lambda command: False)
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
