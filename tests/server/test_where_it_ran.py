"""v0.1.68: a step that ran a program for the model says where it really ran (`run_trace.note_ran`), so the progress page
can count what ran outside the sandbox. With the sandbox off no ledger row is written, and a ledger row says "allowed",
not "ran": the mark comes from the runner, once the program has started. The programs here are real; the wrapper is a
stand-in (`env`), so the tests say the same on a machine without seatbelt."""
import asyncio
from pathlib import Path

import pytest

from server.orchestrator import command_gate, run_trace, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.registry import executors
from server.services import code_sandbox, command_sandbox, settings_service, terminal_exec
from server.services.run_recorder import RunRecorder
from tests.server.test_step_sandbox_stop_and_key import _recorder


@pytest.fixture
def mac(execution_db, monkeypatch, tmp_path):
    """The sandbox switch (`mac["on"]`), and a card that says what `mac["yes"]` says."""
    mac = {"on": True, "yes": True, "cards": 0}

    async def switch(*_):
        return mac["on"]

    async def folder(_db):
        return tmp_path

    async def card(*_a, **_kw):
        mac["cards"] += 1
        return mac["yes"]
    monkeypatch.setattr(settings_service, "terminal_sandbox_enabled", switch)
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", switch)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_sandbox, "wrapper", lambda *a, **k: ["/usr/bin/env"])
    monkeypatch.setattr(command_sandbox, "outside_wrapper", lambda *a, **k: ["/usr/bin/env"])
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", executors.RunCommandExecutor())
    mac["card"] = card
    return mac


async def _run(mac, *calls) -> list[dict]:
    """These commands in one turn: what the trace kept of each."""
    async def tools():
        return [{"key": "run_command", "description": "run"}]
    with run_trace.collecting():
        for args in calls:
            if callable(args):
                args()
                continue
            await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
                resolve_tools=tools, emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=[],
                confirm_command=mac["card"], conversation_id="c1"))
        return run_trace.snapshot()


def _where(entries) -> list:
    return [entry.get("ran_in") or ("not started" if entry.get("not_started") else None) for entry in entries]


OUT = {"command": "echo hi", "outside_sandbox": True, "why": "it needs the keychain"}


async def test_in_the_sandbox_and_let_out_by_its_card(mac):
    assert _where(await _run(mac, {"command": "echo hi"}, OUT)) == ["sandbox", "allowed"]
    assert mac["cards"] == 1


async def test_with_the_sandbox_off_it_says_so_and_a_failing_command_too(mac):
    mac["on"] = False
    assert _where(await _run(mac, {"command": "echo hi"}, {"command": "false"})) == ["sandbox_off", "sandbox_off"]


async def test_a_click_that_lets_a_command_out_changes_nothing_when_the_sandbox_is_off(mac):
    """A plain osascript runs bare after its own card, with the switch off too: the sandbox was off all the same."""
    token = terminal_exec.OUTSIDE_SANDBOX.set(True)
    try:
        for on, where in ((True, "allowed"), (False, "sandbox_off")):
            mac["on"] = on
            with run_trace.collecting():
                result = await executors.RunCommandExecutor().execute({"command": "echo hi"})
                run_trace.record(tool="run_command", args={}, result=result, ok=result["ok"], error=None, ms=1)
                assert _where(run_trace.snapshot()) == [where]
    finally:
        terminal_exec.OUTSIDE_SANDBOX.reset(token)


async def test_the_switch_turned_in_the_middle_of_a_run(mac):
    assert _where(await _run(mac, {"command": "echo 1"}, lambda: mac.update(on=False), {"command": "echo 2"},
                             lambda: mac.update(on=True), {"command": "echo 3"})) == ["sandbox", "sandbox_off", "sandbox"]


async def test_a_sandbox_that_cannot_start_is_not_a_sandbox(mac, monkeypatch):
    monkeypatch.setattr(command_sandbox, "wrapper", lambda *a, **k: [])
    assert _where(await _run(mac, {"command": "echo hi"})) == ["sandbox_off"]


async def test_a_refused_card_and_an_allowed_command_that_never_started_ran_nowhere(mac, monkeypatch):
    mac["yes"] = False
    assert _where(await _run(mac, OUT)) == ["not started"]
    mac["yes"] = True

    class Moved:                                   # a setting changed between the card's yes and the start
        async def changed(self, **_):
            return "sandbox"
    monkeypatch.setattr(command_gate, "GateReadings", lambda **_: Moved())
    entries = await _run(mac, OUT)
    assert mac["cards"] == 2 and entries[0]["code"] == "setting_changed" and _where(entries) == ["not started"]


async def test_a_background_command_and_a_code_run_are_marked_too(mac, monkeypatch):
    assert _where(await _run(mac, {"command": "echo hi", "run_in_background": True})) == ["sandbox"]

    class Bare:
        available = staticmethod(lambda: False)

    async def python():
        return "/usr/bin/python3", None
    monkeypatch.setattr(code_sandbox, "_select_backend", Bare)
    monkeypatch.setattr(code_sandbox, "_sandbox_python", python)
    for valve, where in ((False, "not started"), (True, "sandbox_off")):
        monkeypatch.setattr(code_sandbox, "_unsandboxed_valve_open", lambda valve=valve: valve)
        with run_trace.collecting():
            result = await code_sandbox.run_python("print(1)")
            run_trace.record(tool="run_python", args={}, result=result, ok=bool(result["ok"]), error=None, ms=1)
            assert _where(run_trace.snapshot()) == [where]


async def test_a_script_for_the_mac_runs_outside_with_its_permission():
    from server.registry import hands_tools
    with run_trace.collecting():
        result = await hands_tools._run(["/bin/echo", "hi"])
        run_trace.record(tool="mac_applescript", args={}, result=result, ok=True, error=None, ms=1)
        assert _where(run_trace.snapshot()) == ["allowed"]


def _recorded(entry: dict | None, tool: str = "run_command", note: str | None = None) -> dict:
    """One call as the recorder stores it; no `entry`: it was stopped before it had a result."""
    call = {"type": "tool_call", "tool": tool, "args_summary": "{}"}
    done = {"type": "tool_result", "tool": tool, "ok": True, "summary": "x"}
    rec: RunRecorder = _recorder([call] if entry is None else [call, done])
    with run_trace.collecting():
        if note:
            run_trace.note_ran(note)
        if entry is not None:
            run_trace.record(tool=tool, args={}, result=entry, ok=True, error=None, ms=1)
        steps = rec._derive_steps("answer")
        rec._merge_tool_trace(steps)
    return next(step for step in steps if step["kind"] == "tool_call")


def test_the_mark_reaches_the_step_and_not_what_the_model_reads():
    step = _recorded({"ok": True}, note="allowed")
    assert step["ref"]["ran_in"] == "allowed" and "not_started" not in step["detail"]
    assert "ran_in" not in step["detail"]["result_raw"]
    step = _recorded({"ok": True})
    assert step["detail"]["not_started"] is True and "ran_in" not in step["ref"]
    step = _recorded({"ok": True}, tool="web_search")                       # no program: neither
    assert "not_started" not in step["detail"] and "ran_in" not in step["ref"]


def test_a_command_stopped_while_it_ran_keeps_its_mark():
    assert _recorded(None, note="sandbox_off")["ref"]["ran_in"] == "sandbox_off"
    step = _recorded(None)
    assert step["detail"]["not_started"] is True and "ran_in" not in step["ref"]


def test_of_several_programs_of_one_call_one_outside_counts():
    with run_trace.collecting():
        for where in ("sandbox", "sandbox_off", "sandbox"):
            run_trace.note_ran(where)
        run_trace.record(tool="verify", args={}, result={"ok": True}, ok=True, error=None, ms=1)
        assert _where(run_trace.snapshot()) == ["sandbox_off"]


def test_nothing_that_decides_reads_the_mark():
    """It is a record. Read by the recorder that stores it (for a command that was handed back, with what holds it), the
    page that shows it and the erase that keeps it, by nothing else."""
    root = Path(run_trace.__file__).parents[1]
    readers = {str(path.relative_to(root)) for path in root.rglob("*.py") if "ran_in" in path.read_text(encoding="utf-8")}
    assert readers <= {"orchestrator/run_trace.py", "services/run_recorder.py", "services/run_redact.py",
                       "services/background_tasks.py", "services/progress_page.py"}


@pytest.mark.skipif(not command_sandbox.available(), reason="needs macOS seatbelt")
async def test_the_real_wrappers_say_the_same(execution_db, tmp_path):
    for kw, where in (({"sandbox": True, "offline": True}, "sandbox"), ({}, "sandbox_off")):
        with run_trace.collecting():
            result = await asyncio.wait_for(terminal_exec.run("echo hi", cwd=tmp_path, timeout_s=20, **kw), 40)
            run_trace.record(tool="run_command", args={}, result=result, ok=result["ok"], error=None, ms=1)
            assert result["ok"] and _where(run_trace.snapshot()) == [where]
