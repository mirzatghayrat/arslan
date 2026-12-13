"""v0.1.66 reply area (spec "0.1.66-final UI", section C and DATA): a command the sandbox stopped says so on its step
("被沙盒拦下"), live and after a reload, and every step carries Arslan's call serial as the key of its row, so a card
can be drawn at its step. Before this, `sandbox_denied` stayed on the tool result (terminal_exec.explain) and reached
neither the step's detail, the footer, nor the window's frame."""
from __future__ import annotations

import json

import pytest
from datetime import datetime, timedelta

from server.db.models import ArslanMessage, Run, RunStep
from server.services import run_process
from server.services.run_recorder import RUN_RAW_CAP, RunRecorder

STOPPED = {"ok": False, "exit_code": 1, "sandbox": "workspace", "sandbox_denied": True,
           "stderr": "cp: /Users/x/Shared/a.pdf: Operation not permitted",
           "error": "the sandbox stopped this command (exit code 1)"}


def _recorder(events):
    rec = RunRecorder(run_id=1, started_at=datetime(2026, 12, 13, 12), route_ms=None, spawn_name="Arslan", kind="host")
    t = datetime(2026, 12, 13, 12)
    rec._events = [(t + timedelta(seconds=i), ev) for i, ev in enumerate(events)]
    return rec


def _recorded_steps(result: dict, tool: str = "run_command") -> list[dict]:
    """One call through run_trace and the recorder's merge, as a turn records it."""
    from server.orchestrator import run_trace
    with run_trace.collecting():
        with run_trace.handling_call():
            call = run_trace.current_call()
            rec = _recorder([
                {"type": "tool_call", "tool": tool, "args_summary": "{}"},
                {"type": "tool_result", "tool": tool, "ok": bool(result.get("ok")), "summary": "x"},
            ])
            rec._event_calls = {0: call, 1: call}
            run_trace.record(tool=tool, args={"command": "cp a.pdf ~/Shared/"}, result=result,
                             ok=bool(result.get("ok")), error=result.get("error"), ms=5)
        steps = rec._derive_steps("answer")
        rec._merge_tool_trace(steps)
    return [s for s in steps if s["kind"] == "tool_call"], call


def test_a_sandbox_stop_reaches_the_steps_detail_and_ref_even_when_the_raw_result_is_cut():
    # stdout long enough that result_raw is cut before `sandbox_denied` (it comes last): the flag must not depend on it
    result = {"ok": False, "exit_code": 1, "stdout": "y" * (RUN_RAW_CAP + 100), "sandbox_denied": True}
    steps, call = _recorded_steps(result)
    assert steps[0]["detail"]["sandbox_denied"] is True and steps[0]["ref"]["sandbox_denied"] is True
    assert steps[0]["detail"]["call"] == call
    row = RunStep(run_id=1, seq=0, kind="tool_call", ref=steps[0]["ref"], detail=steps[0]["detail"], duration_ms=5)
    entry = run_process.entries([row], raw=False)[0]
    assert entry["detail"]["sandbox_denied"] is True and entry["call"] == call


def test_a_plain_failure_is_not_called_a_sandbox_stop():
    steps, _ = _recorded_steps({"ok": False, "exit_code": 2, "stderr": "ls: nope: No such file or directory",
                                "error": "exit code 2"})
    assert "sandbox_denied" not in steps[0]["detail"] and "sandbox_denied" not in steps[0]["ref"]
    view = run_process.plain("run_command", {"command": "ls nope"}, {"exit_code": 2, "stderr": "ls: nope: No such "
                             "file or directory\n", "error": "exit code 2"}, ok=False)
    assert "sandbox_denied" not in view and view["said"] == "ls: nope: No such file or directory"


def test_a_failed_command_view_carries_its_own_words_and_a_time_limit():
    view = run_process.plain("run_command", {"command": "cp a.pdf ~/Shared/"}, STOPPED, ok=False)
    assert view["sandbox_denied"] is True and view["said"] == "cp: /Users/x/Shared/a.pdf: Operation not permitted"
    slow = run_process.plain("run_command", {"command": "sleep 900"},
                             {"exit_code": -9, "code": "time_limit", "error": "stopped after 600 s"}, ok=False)
    assert slow["time_limit"] is True and "said" not in slow
    ok = run_process.plain("run_command", {"command": "ls"}, {"exit_code": 0, "stderr": "warning: x"}, ok=True)
    assert "said" not in ok and "time_limit" not in ok           # a step that worked has no reason line


def test_a_failed_steps_own_words_are_its_last_line_cut_at_200():
    long = "E" * 500
    view = run_process.plain("run_command", {"command": "x"}, {"exit_code": 1, "stderr": f"first\n{long}\n\n"}, ok=False)
    assert view["said"] == "E" * 200 + "…"


def test_tools_used_are_each_once_in_order_with_what_went_wrong():
    used = run_process.tools_used(
        [("list_dir", True), ("read_file", True), ("run_command", False), ("read_file", True),
         ("background_status", True), ("run_command", False), ("web_search", True)],
        [False, False, True, False, False, False, False])
    assert [(u["tool"], u["failed"], u["sandbox"], u["_n"]) for u in used] == [
        ("list_dir", False, False, 0), ("read_file", False, False, 0), ("run_command", True, True, 1),
        ("web_search", False, False, 0)]


async def test_history_rows_carry_the_pills_icons_and_the_sandbox_count(client, monkeypatch):
    async with client.db_maker() as db:
        run = Run(conversation_id="c", spawn_name="Arslan", user_message="x", status="recorded", kind="host",
                  task_tokens=0, total_ms=41_000, model="m", provider="p", tokens_in=1, tokens_out=1)
        db.add(run)
        await db.flush()
        db.add_all([
            RunStep(run_id=run.id, seq=0, kind="tool_call", ref={"tool": "list_dir", "ok": True}, detail={}),
            RunStep(run_id=run.id, seq=1, kind="tool_call", ref={"tool": "run_command", "ok": False,
                                                                 "sandbox_denied": True}, detail={}),
            RunStep(run_id=run.id, seq=2, kind="tool_call", ref={"tool": "read_file", "ok": False}, detail={}),
        ])
        db.add_all([ArslanMessage(conversation_id="c", role="user", content="x"),
                    ArslanMessage(conversation_id="c", role="arslan", content="done", run_id=run.id)])
        await db.commit()
    from server.db import session as db_session
    monkeypatch.setattr(db_session, "AsyncSessionLocal", client.db_maker)
    from server.ws.arslan import _history
    proc = (await _history("c"))[1]["process"]
    assert (proc["steps"], proc["failed"], proc["sandboxed"]) == (3, 2, 1)
    assert proc["tools"] == [{"tool": "list_dir", "failed": False, "sandbox": False},
                             {"tool": "run_command", "failed": False, "sandbox": True},
                             {"tool": "read_file", "failed": True, "sandbox": False}]


def test_the_live_result_frame_says_the_sandbox_stopped_it():
    from server.orchestrator import tool_loop
    from server.ws.arslan import _to_frame
    seen: list[dict] = []
    tool_loop._record_tool_result("run_command", {"command": "cp a.pdf ~/Shared/"}, dict(STOPPED), seen.append, [],
                                  "{}", [])
    frame = _to_frame(next(e for e in seen if e["type"] == "tool_result"))
    assert frame["sandbox_denied"] is True and frame["ok"] is False
    seen.clear()
    tool_loop._record_tool_result("run_command", {"command": "ls"}, {"ok": False, "exit_code": 2}, seen.append, [],
                                  "{}", [])
    assert "sandbox_denied" not in _to_frame(next(e for e in seen if e["type"] == "tool_result"))


def test_the_live_result_frame_carries_a_commands_exit_code_only_when_it_ran():
    """v0.1.66 reply area (review of #1350): the window hides a step's "didn't work" only with proof it never ran. A
    command that ran has its exit code on the frame (exit 1 after a declined site card still ran); one a card's No kept
    from running has none; another tool never carries one."""
    from server.orchestrator import tool_loop
    from server.ws.arslan import _to_frame

    def frame_for(tool, result):
        seen: list[dict] = []
        tool_loop._record_tool_result(tool, {"command": "ls"}, result, seen.append, [], "{}", [])
        return _to_frame(next(e for e in seen if e["type"] == "tool_result"))
    assert frame_for("run_command", {"ok": False, "exit_code": 1})["exit_code"] == 1
    assert frame_for("ssh_run", {"ok": True, "exit_code": 0})["exit_code"] == 0
    assert "exit_code" not in frame_for("run_command", {"ok": False, "error": "user declined this command"})
    assert "exit_code" not in frame_for("run_python", {"ok": False, "exit_code": 1})
    assert "exit_code" not in frame_for("run_command", {"ok": False, "exit_code": True})


def test_the_window_frames_carry_the_call_serial_and_the_record_stays_as_it_was():
    from server.orchestrator import run_trace
    from server.ws.arslan import _to_frame
    sent: list[dict] = []
    rec = _recorder([])
    emit = rec.tee(sent.append)
    with run_trace.handling_call():
        call = run_trace.current_call()
        emit({"type": "tool_call", "tool": "read_file", "args_summary": "{}"})
        emit({"type": "tool_result", "tool": "read_file", "ok": True, "summary": "ok"})
    emit({"type": "tool_call", "tool": "read_file", "args_summary": "{}"})          # no call being handled: no key
    assert [_to_frame(f).get("call") for f in sent] == [call, call, None]
    assert all("call" not in ev for _, ev in rec._events)                           # the recorded events unchanged
    assert json.loads(json.dumps(_to_frame(sent[0]))) == {"type": "tool_call", "tool": "read_file",
                                                          "args_summary": "{}", "call": call}


class _Stop(Exception):
    pass


async def _first_frame(tool: str, args: dict) -> dict:
    """What `_admit` emits first for a call (the tool_call frame), then stop before any gate runs."""
    from server.orchestrator import tool_loop
    from server.orchestrator.turn_state import ToolTurn
    seen: list[dict] = []

    def emit(ev):
        seen.append(ev)
        raise _Stop

    async def tools():
        return []
    turn = ToolTurn(resolve_tools=tools, emit=emit, tool_timeout_s=5, tool_trace=[], convo=[])
    try:
        await tool_loop._admit(tool, args, "{}", None, turn)
    except _Stop:
        pass
    return seen[0]


async def test_a_command_frame_carries_its_reason_cleaned_and_whole_for_the_running_line():
    """Owner, 2026-12-13: the running block's top line is Arslan's `why` live. args_summary is cut at 200, so a long
    command would lose it there; the frame carries it whole, cleaned as the recorded title is."""
    from server.services import card_purpose
    from server.ws.arslan import _to_frame
    why = "把报告转成 PDF​"
    frame = await _first_frame("run_command", {"command": "pandoc " + "x" * 300, "why": why})
    assert '"why"' not in frame["args_summary"]                      # cut off at 200 there
    assert frame["why"] == card_purpose.shown_name(why, 200) and "​" not in frame["why"]
    assert _to_frame(frame)["why"] == frame["why"]
    assert "why" not in await _first_frame("run_command", {"command": "ls"})
    assert "why" not in await _first_frame("read_file", {"path": "a", "why": "read it"})


@pytest.mark.parametrize("tool", ["run_command", "ssh_run", "verify", "run_python", "mcp_x_y", "some_other_tool"])
def test_the_pills_count_and_the_rows_tag_agree_for_every_tool_after_a_reload(tool):
    """Audit of #1338: a `verify` step the sandbox stopped read "被沙盒拦下" live but "没成" reloaded, because only the
    command view kept the flag while the history row counted it. Whatever the tool, the reloaded row says so too."""
    result = {"ok": False, "sandbox_denied": True, "error": "the sandbox stopped it"}
    steps, _ = _recorded_steps(result, tool=tool)
    assert steps[0]["ref"]["sandbox_denied"] is True                       # what summaries() counts (the pill)
    row = RunStep(run_id=1, seq=0, kind="tool_call", ref=steps[0]["ref"], detail=steps[0]["detail"], duration_ms=5)
    entry = run_process.entries([row], raw=False)[0]
    assert entry["detail"].get("sandbox_denied") is True                  # what the row's tag reads
    used = run_process.tools_used([(tool, False)], [True])
    assert used[0]["sandbox"] is True
