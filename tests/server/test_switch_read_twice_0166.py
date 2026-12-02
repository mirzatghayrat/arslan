"""v0.1.66, the switch read twice (the #1079 audit's property): the floor and every hold come from the facts the gate
saw, carried to execute. The gate decides a command's cards, its outside floor and its holds (launchctl, the run-later
files) from the sandbox switch as it reads it; if the switch reads differently as the command starts, it doesn't run.
Before this, a command cleared with no card in the sandbox, then the switch turned off, ran outside with no hold."""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (card_purpose, checkpoints, command_sandbox, net_policy, permission_store, permissions,
                             settings_service, terminal_exec)

CONV = "c-switch"


@pytest.fixture
def switch(execution_db, monkeypatch, tmp_path):
    """A Mac where the sandbox starts and a work folder that isn't home; the switch as the gate reads it and as the
    command reads it as it starts are set apart. `terminal_exec.run` records each start, and nothing runs."""
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    work = tmp_path / "work"
    work.mkdir()

    async def folder(db):
        return work
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)

    async def no(*_a, **_kw):
        return False

    async def english():
        return "en"
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", no)
    monkeypatch.setattr(net_policy, "judging", no)
    monkeypatch.setattr(card_purpose, "language", english)
    state = {"gate": True, "start": True, "ran": []}

    async def at_gate():
        return state["gate"]

    async def at_start(db):
        return state["start"]
    monkeypatch.setattr(command_gate, "_sandbox_enabled", at_gate)
    monkeypatch.setattr(settings_service, "terminal_sandbox_enabled", at_start)

    async def run(command, **kw):
        state["ran"].append({"command": command, **kw})
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(work), "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)

    async def ensure(*a, **kw):
        return None
    monkeypatch.setattr(checkpoints, "ensure", ensure)
    return state


async def _call(args: dict) -> dict:
    async def resolve():
        return [{"key": "run_command", "description": "run_command"}]

    async def card(*a, **kw):
        return True
    return await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
        resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=30, tool_trace=[], convo=[],
        confirm_command=card, confirm_workspace_write=card, conversation_id=CONV))


@pytest.mark.parametrize("gate, start", [(True, False), (False, True)],
                         ids=["switched off after the gate", "switched on after the gate"])
async def test_a_switch_read_differently_at_start_runs_nothing(switch, gate, start):
    switch.update(gate=gate, start=start)
    result = await _call({"command": "ls"})
    assert switch["ran"] == [] and result["executed"] is False and result["code"] == "switch_changed", result


@pytest.mark.parametrize("on", [True, False], ids=["on at both", "off at both"])
async def test_the_same_reading_runs_as_before(switch, on):
    """The control: read the same at both, the command starts, in the sandbox or not as the gate saw it."""
    switch.update(gate=on, start=on)
    await _call({"command": "ls"})
    [ran] = switch["ran"]
    assert ran["sandbox"] is on
    assert ran["hold_launchctl"] is (not on)     # with the switch off, the floor holds launchctl (no click)


async def test_no_gate_reading_compares_nothing(switch):
    """A caller outside the tool loop sets no gate reading; the executor reads the switch as before."""
    from server.registry import executors
    switch.update(gate=True, start=False)
    assert terminal_exec.GATE_SANDBOX_ON.get() is None
    await executors.EXECUTORS["run_command"].execute({"command": "ls"})
    assert len(switch["ran"]) == 1


async def test_a_command_let_out_by_a_grant_and_refused_writes_no_row(switch, monkeypatch):
    """#1095 review: refused before it started, it used no grant: no ledger row, not marked as run outside."""
    from server.orchestrator import command_gate as gate

    async def grant(*_a, **_kw):
        return object()
    rows = []

    async def note_standing(*a, **kw):
        rows.append(a)
    monkeypatch.setattr(gate, "_outside_grant", grant)
    monkeypatch.setattr(permissions, "note_standing", note_standing)
    switch.update(gate=True, start=False)
    result = await _call({"command": "ls"})
    assert result["code"] == "switch_changed" and switch["ran"] == []
    assert rows == [] and "ran_outside_sandbox" not in result and "grant_note" not in result
    assert "not_started" not in result                     # an internal mark, never shown to the model


async def test_the_gates_reading_is_reset_after_the_call(switch):
    switch.update(gate=True, start=True)
    await _call({"command": "ls"})
    assert terminal_exec.GATE_SANDBOX_ON.get() is None
