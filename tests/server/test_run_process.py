"""0.1.58 §1: what a reply did, folded — narration kept with the step it introduced, the
footer row on history rows, the opened list in plain data, raw only when asked for."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from server.db.models import ArslanMessage, Run, RunStep
from server.services import run_process
from server.services.run_recorder import RunRecorder

ROOT = Path(__file__).resolve().parents[2]


def _recorder(events):
    rec = RunRecorder(run_id=1, started_at=datetime(2026, 10, 9, 12), spawn_name="Arslan", kind="host")
    t = datetime(2026, 10, 9, 12)
    rec._events = [(t + timedelta(seconds=i), ev) for i, ev in enumerate(events)]
    return rec


def _step_row(step):
    """A derived step as the stored row the opened list reads."""
    return RunStep(run_id=1, **{key: step[key] for key in ("seq", "kind", "ref", "detail", "started_at", "ended_at",
                                                           "duration_ms")})


def test_narration_rides_on_the_tool_call_it_introduced():
    steps = _recorder([
        {"type": "note", "text": "Let me look at the downloads first."},
        {"type": "tool_call", "tool": "list_dir", "args_summary": "{}"},
        {"type": "tool_result", "tool": "list_dir", "ok": True, "summary": "ok"},
        {"type": "tool_call", "tool": "read_file", "args_summary": "{}"},
        {"type": "tool_result", "tool": "read_file", "ok": True, "summary": "ok"},
        {"type": "note", "text": "Now the table."},
        {"type": "tool_call", "tool": "run_python", "args_summary": "{}"},
    ])._derive_steps("answer")
    calls = [s for s in steps if s["kind"] == "tool_call"]
    assert [s["detail"].get("narration") for s in calls] == ["Let me look at the downloads first.", None, "Now the table."]
    assert {s["kind"] for s in steps} <= {"tool_call", "dispatch", "route", "escalation"}     # no new step kind


def _step(seq, tool, ok, detail, ms=100, run_id=1):
    return RunStep(run_id=run_id, seq=seq, kind="tool_call", ref={"tool": tool, "ok": ok}, detail=detail, duration_ms=ms)


def test_entries_are_plain_data_in_order_and_raw_only_when_asked():
    steps = [
        _step(0, "web_search", True, {"narration": "Searching.", "args_summary": '{"query": "tide tables"}',
              "args_full": '{"query": "tide tables"}', "summary": "2 results · provider=x",
              "result_raw": json.dumps({"ok": True, "provider": "x", "results": [
                  {"title": "A", "url": "https://a.example"}, {"title": "B", "url": "https://b.example"}]})}),
        _step(1, "start_background_work", True, {"args_summary": "{}", "summary": "ok"}),
        _step(2, "run_command", False, {"args_full": '{"command": "ls -la"}', "summary": "exit 2",
              "result_raw": json.dumps({"ok": False, "error": "exit 2", "exit_code": 2,
                                        "stdout": "\n".join(f"line {i}" for i in range(9))})}),
        _step(3, "mcp_7_read_data", True, {"args_full": '{"file": "a.xlsx", "sheet": "S"}',
              "result_raw": json.dumps({"ok": True, "content": [{"type": "text", "text": "rows: 13"}]})}),
    ]
    out = run_process.entries(steps, raw=False)
    assert [e["kind"] for e in out] == ["note", "tool", "tool", "tool"]       # the job tool is the job card's
    search, command, mcp = out[1]["detail"], out[2]["detail"], out[3]["detail"]
    assert search["view"] == "search" and search["query"] == "tide tables"
    assert [link["url"] for link in search["links"]] == ["https://a.example", "https://b.example"]
    assert command["view"] == "command" and command["command"] == "ls -la" and command["exit_code"] == 2
    assert command["head"] == {"lines": [f"line {i}" for i in range(5)], "more": 4}
    assert command["error"] == "exit 2"
    assert mcp["view"] == "mcp" and mcp["args"] == [["file", "a.xlsx"], ["sheet", "S"]] and mcp["head"]["lines"] == ["rows: 13"]
    assert all("raw" not in e for e in out)
    assert "raw" in run_process.entries(steps, raw=True)[1]


def test_a_truncated_raw_result_falls_back_instead_of_failing():
    step = _step(0, "web_search", True, {"args_summary": '{"query": "x"}', "args_full": '{"query": "x"',
                                          "result_raw": '{"ok": true, "results": [{"title": "A", "url'})
    detail = run_process.entries([step], raw=False)[0]["detail"]
    assert detail["view"] == "search" and detail["query"] == "x" and detail["links"] == []


def test_counts_leave_out_successful_job_tools_but_not_failed_ones():
    assert run_process.counts([("read_file", True), ("background_status", True), ("stop_background_work", False),
                               ("run_command", False)]) == (3, 2)


async def test_history_rows_carry_the_footer_row(client, monkeypatch):
    async with client.db_maker() as db:
        run = Run(conversation_id="c", spawn_name="Arslan", user_message="x", status="recorded", kind="host",
                  task_tokens=40_000, total_ms=48_000, model="deepseek-v4-flash", provider="deepseek",
                  tokens_in=38_000, tokens_out=2_000)
        db.add(run)
        await db.flush()
        db.add_all([_step(0, "read_file", True, {}, run_id=run.id), _step(1, "run_command", False, {}, run_id=run.id),
                    RunStep(run_id=run.id, seq=2, kind="dispatch", ref={}, detail={})])
        db.add_all([ArslanMessage(conversation_id="c", role="user", content="x"),
                    ArslanMessage(conversation_id="c", role="arslan", content="done", run_id=run.id)])
        await db.commit()
        run_id = run.id
    from server.db import session as db_session
    monkeypatch.setattr(db_session, "AsyncSessionLocal", client.db_maker)
    from server.ws.arslan import _history
    rows = await _history("c")
    assert "process" not in rows[0]
    proc = rows[1]["process"]
    assert (proc["steps"], proc["failed"], proc["ms"]) == (2, 1, 48_000)
    assert proc["usage"]["models"] == [{"model": "deepseek-v4-flash", "provider": "deepseek"}]
    assert proc["usage"]["usd"] is not None
    body = (await client.get(f"/api/v1/runs/{run_id}/process")).json()
    assert body["steps"] == 2 and [e["tool"] for e in body["entries"]] == ["read_file", "run_command"]
    assert all("raw" not in e for e in body["entries"])


async def test_raw_appears_only_with_the_setting(client):
    from server.services import settings_service
    async with client.db_maker() as db:
        run = Run(conversation_id="c", spawn_name="Arslan", user_message="x", status="recorded", kind="host", task_tokens=0)
        db.add(run)
        await db.flush()
        db.add(RunStep(run_id=run.id, seq=0, kind="tool_call", ref={"tool": "read_file", "ok": True},
                       detail={"args_full": '{"path": "a"}', "result_raw": '{"ok": true}'}))
        await settings_service._set_raw(db, "show_technical_details", "true")
        await db.commit()
        run_id = run.id
    entry = (await client.get(f"/api/v1/runs/{run_id}/process")).json()["entries"][0]
    assert entry["raw"] == {"args": '{"path": "a"}', "result": '{"ok": true}'}
    assert (await client.get("/api/v1/runs/999999/process")).status_code == 404


def test_the_job_tool_list_matches_the_client():
    store = (ROOT / "web/src/stores/arslanStore.ts").read_text()
    names = set(re.search(r"const JOB_TOOLS = new Set\(\[([^\]]*)\]\)", store).group(1).replace('"', "").replace(" ", "").split(","))
    assert names == set(run_process.JOB_TOOLS)


# ── v0.1.66 step list (the user approved the mock on 2026-12-02) ────────────────────────────────────────────────────

def test_a_command_step_carries_the_models_reason_and_the_codes_reading():
    view = run_process.plain("run_command", {"command": "cd /w/tally && python3 -m pytest tests -q",
                                             "why": "Run the tests‮ to confirm the bug."},
                             {"exit_code": 1, "stdout": "F\n    indented line"}, ok=False)
    assert view["why"] == "Run the tests to confirm the bug."            # cleaned as a name is: no bidi character
    assert view["purpose"] == {"key": "run", "params": {"program": "python3"}}     # past the leading cd
    assert view["head"]["lines"] == ["F", "    indented line"]          # output keeps its indentation (code as code)


def test_a_command_with_no_reason_has_no_why_and_still_a_reading():
    view = run_process.plain("run_command", {"command": "ls -la"}, {"exit_code": 0, "stdout": "a"}, ok=True)
    assert "why" not in view and view["purpose"] == {"key": "run", "params": {"program": "ls"}}


def test_an_edit_is_a_diff_numbered_from_the_files_line():
    old = "    try:\n        return sum(rows[0:])\n    except ValueError:\n        return cached()"
    new = "    return sum(rows[1:])"
    view = run_process.plain("edit_file", {"path": "report.py", "old_string": old, "new_string": new},
                             {"ok": True, "path": "report.py", "line": 13}, ok=True)
    d = view["diff"]
    assert d["numbered"] and d["added"] == 1 and d["removed"] == 4 and d["more"] == 0
    assert d["lines"][0] == ["-", 13, None, "    try:"]                    # indentation kept
    assert d["lines"][-1] == ["+", None, 13, "    return sum(rows[1:])"]
    old_style = run_process.plain("edit_file", {"path": "a", "old_string": "x\ny", "new_string": "x\nz"}, {"ok": True}, ok=True)
    assert not old_style["diff"]["numbered"] and [ln[0] for ln in old_style["diff"]["lines"]] == [" ", "-", "+"]


def test_a_long_diff_shows_its_first_lines_and_counts_the_rest():
    old = "\n".join(f"a{i}" for i in range(60))
    d = run_process.diff(old, "", 1)
    assert len(d["lines"]) == run_process.DIFF_LINES and d["more"] == 60 - run_process.DIFF_LINES and d["removed"] == 60


def test_what_arslan_said_is_kept_whole_with_the_step():
    long = "The total counted the header row. " * 40                    # about 1,360 characters, past the old 400 and 800
    steps = _recorder([{"type": "note", "text": long}, {"type": "tool_call", "tool": "read_file", "args_summary": "{}"},
                       {"type": "tool_result", "tool": "read_file", "ok": True, "summary": "ok"}])._derive_steps("answer")
    assert [s for s in steps if s["kind"] == "tool_call"][0]["detail"]["narration"] == long.strip()
    from server.orchestrator import tool_batch
    assert tool_batch.NOTE_CAP >= 4000


# ── v0.1.66 (#1091 review): a note lands on the recorded step it introduced ──────────────────────────────────────────

def test_a_refused_first_call_keeps_its_own_narration():
    rec = _recorder([
        {"type": "note", "text": "I'll try the command first."},
        {"type": "tool_result", "tool": "run_command", "ok": False, "summary": "refused"},    # no tool_call: refused
        {"type": "note", "text": "Now the file."},
        {"type": "tool_call", "tool": "read_file", "args_summary": "{}"},
        {"type": "tool_result", "tool": "read_file", "ok": True, "summary": "ok"},
    ])
    rec._event_calls = {1: 1, 3: 2, 4: 2}
    calls = [s for s in rec._derive_steps("answer") if s["kind"] == "tool_call"]
    assert [s["detail"].get("narration") for s in calls] == ["I'll try the command first.", "Now the file."]


def test_narration_before_an_escalation_rides_on_it_and_reads_on_reload():
    steps = _recorder([
        {"type": "note", "text": "I need a key for this."},
        {"type": "escalation", "kind": "data", "need": "API key"},
        {"type": "escalation_resolved", "how": "given"},
    ])._derive_steps("answer")
    esc = [s for s in steps if s["kind"] == "escalation"][0]
    assert esc["detail"]["narration"] == "I need a key for this."
    rows = [RunStep(run_id=1, seq=i, kind=s["kind"], ref=s["ref"], detail=s["detail"]) for i, s in enumerate(steps)]
    assert run_process.entries(rows, raw=False) == [{"kind": "note", "text": "I need a key for this."}]


def test_narration_before_a_choice_card_is_kept_as_a_note_step():
    steps = _recorder([
        {"type": "tool_call", "tool": "read_file", "args_summary": "{}"},
        {"type": "tool_result", "tool": "read_file", "ok": True, "summary": "ok"},
        {"type": "note", "text": "Two drafts fit; which one?"},
        {"type": "clarify_options", "question": "Which?", "options": [{"label": "A"}, {"label": "B"}]},
    ])._derive_steps("answer")
    assert [s["kind"] for s in steps if s["kind"] in ("tool_call", "note")] == ["tool_call", "note"]
    rows = [RunStep(run_id=1, seq=i, kind=s["kind"], ref=s["ref"], detail=s["detail"]) for i, s in enumerate(steps)]
    shown = run_process.entries(rows, raw=False)
    assert shown[-1] == {"kind": "note", "text": "Two drafts fit; which one?"} and shown[0]["tool"] == "read_file"


def test_a_legacy_argv_call_is_titled_and_shown_from_what_ran():
    view = run_process.plain("run_command", {"command": "git", "argv": ["status", "--short"]}, {"exit_code": 1}, ok=False)
    assert view["command"] == "git status --short"
    assert view["purpose"] == {"key": "git", "params": {"sub": "status"}}


# ── v0.1.66 plan card (the cloud audit's points) ─────────────────────────────────────────────────────────────────

def test_a_command_step_splits_the_wait_for_a_click_from_its_run():
    # The wait is the card's own (permissions._ask, via run_trace onto the step), never the span minus the run (#1096
    # audit); the run is #1094's window, kept whole on the step though result_raw is cut at 2000.
    detail = {"args_full": '{"command": "rm -rf build"}', "result_raw": '{"exit_code": 0, "stdout": "' + "x" * 1990,
              "ran": {"started": 100.0, "ended": 101.25}, "card_wait_ms": 7400}
    rows = [RunStep(run_id=1, seq=0, kind="tool_call", ref={"tool": "run_command", "ok": True}, detail=detail, duration_ms=9000)]
    entry = run_process.entries(rows, raw=False)[0]
    assert entry["run_ms"] == 1250 and entry["wait_ms"] == 7400
    rows[0].detail = {**detail, "card_wait_ms": None}                  # no card shown: 9 s span, never a "wait"
    entry = run_process.entries(rows, raw=False)[0]
    assert "wait_ms" not in entry and entry["run_ms"] == 1250


def test_a_shown_cards_wait_lands_on_its_own_call():
    from server.orchestrator import run_trace
    with run_trace.collecting() as trace:
        with run_trace.handling_call():
            run_trace.note_card_wait(3000)
            run_trace.note_card_wait(1500)                              # two cards on one call add up
            run_trace.record(tool="run_command", args={"command": "x"}, result={"ok": True}, ok=True, error=None, ms=1)
        with run_trace.handling_call():
            run_trace.record(tool="run_command", args={"command": "y"}, result={"ok": True}, ok=True, error=None, ms=1)
    assert [e.get("card_wait_ms") for e in trace] == [4500, None]


def test_a_command_that_left_the_sandbox_is_marked_so():
    view = run_process.plain("run_command", {"command": "brew install jq", "why": "Install jq."},
                             {"exit_code": 0, "sandbox": "outside"}, ok=True)
    assert view["outside"] is True and view["why"] == "Install jq."


def test_a_long_plan_survives_reload_as_the_live_frame_showed_it():
    """#1096 review: 12 items of 160 characters is past args_full's 2000-character cap, so the plan's JSON no longer
    parses there. The recorder keeps the frame's list on the step, and the reloaded card reads that."""
    from server.orchestrator.turn_plan import items_of
    args = {"items": [{"text": f"{i:02d} " + "x" * 157, "status": "done" if i < 3 else "pending"} for i in range(12)]}
    frame_plan = items_of(args)                                       # what tool_loop puts on the live frame
    full = json.dumps(args)
    assert len(full) > 2000 and len(frame_plan) == 12
    steps = _recorder([
        {"type": "tool_call", "tool": "update_plan", "args_summary": full[:200]},
        {"type": "tool_result", "tool": "update_plan", "ok": True, "summary": "3/12 done", "plan": frame_plan},
    ])._derive_steps("answer")
    step = [s for s in steps if s["kind"] == "tool_call"][0]
    step["detail"]["args_full"] = full[:2000]                          # as run_trace._cap leaves it
    rows = [RunStep(run_id=1, seq=0, kind="tool_call", ref=step["ref"], detail=step["detail"])]
    assert run_process.entries(rows, raw=False)[0]["detail"]["items"] == frame_plan
