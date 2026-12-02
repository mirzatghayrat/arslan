"""RL1 follow-up (review of #1073): what reads a run's steps tells a call refused before it ran (`ref.refused`) from
one that ran and failed.

- my_status's recent failures say "refused before it ran (<code>)", not "failed";
- a capability's "last used" doesn't count a refused call (nothing was used);
- the Activity process list carries `refused`, which the window words as refused (lib/process.stepWords);
- the phone's live step list counts a refused call as the recorded run does, so its total doesn't grow at the end.
Synthetic tools and text.
"""
from datetime import datetime

from server.db.models import Run, RunStep
from server.orchestrator import run_trace, tool_loop
from server.services import capability_list, phone_reads, run_process, self_status
from server.services.run_recorder import RunRecorder
from tests.server.test_rl1_call_pairing import _call, _Script, _Tool

T0 = datetime(2026, 12, 2, 10, 0, 0)


async def _steps(execution_db, *refs):
    async with execution_db() as session:
        run = Run(conversation_id="c-rl1", user_message="q", status="recorded", kind="live", started_at=T0)
        session.add(run)
        await session.flush()
        for seq, ref in enumerate(refs):
            session.add(RunStep(run_id=run.id, seq=seq, kind="tool_call", ref=ref, detail={"summary": "s"},
                                started_at=T0.replace(minute=seq)))
        await session.commit()
        return run.id


async def test_my_status_says_refused_not_failed(execution_db):
    await _steps(execution_db, {"tool": "list_dir", "ok": False, "refused": "invalid_arguments_json"},
                 {"tool": "run_command", "ok": False})
    async with execution_db() as session:
        found = [f["what"] for f in await self_status._failures(session)]
    assert "tool list_dir refused before it ran (invalid_arguments_json)" in found
    assert "tool run_command failed" in found
    assert "tool list_dir failed" not in found


async def test_a_refused_call_is_not_a_use(execution_db):
    await _steps(execution_db, {"tool": "fixture_write", "ok": False, "refused": "invalid_arguments"},
                 {"tool": "read_file", "ok": False})
    tools, _ = await capability_list._last_used()
    assert "fixture_write" not in tools                     # refused: nothing was used
    assert "read_file" in tools                             # ran and failed: used


async def test_the_process_list_carries_refused(execution_db):
    run_id = await _steps(execution_db, {"tool": "list_dir", "ok": False, "refused": "invalid_arguments_json"},
                          {"tool": "read_file", "ok": True})
    async with execution_db() as session:
        from sqlalchemy import select
        rows = (await session.execute(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq))).scalars()
        entries = run_process.entries(list(rows), raw=False)
    assert [(e["tool"], e.get("refused")) for e in entries] == [("list_dir", "invalid_arguments_json"), ("read_file", None)]


async def test_the_phones_live_total_is_the_recorded_total(monkeypatch, execution_db):
    """Before: the live list dropped a refused call, and the total grew by one when the run was recorded."""
    for key in ("read_file", "list_dir"):
        monkeypatch.setitem(tool_loop.EXECUTORS, key, _Tool())
    frames: list[dict] = []
    recorder = RunRecorder(run_id=1, started_at=T0, route_ms=None)
    with run_trace.collecting():
        async def resolve():
            return [{"key": key, "description": key} for key in ("read_file", "list_dir")]
        await tool_loop.run_native(system="S", user_content="q", history=[], resolve_tools=resolve,
                                   emit=recorder.tee(frames.append), on_chunk=lambda _: None,
                                   adapter_override=_Script([_call("c0", "read_file", {"path": "A"}),
                                                             _call("c1", "list_dir", "{oops"),
                                                             _call("c2", "list_dir", {"path": "B"})]))
        recorded = [s for s in recorder._derive_steps("Done.") if s["kind"] == "tool_call"]
    live = phone_reads.live_steps(list(recorder._events), dict(recorder._event_calls))
    assert len(live) == len(recorded) == 3
    assert [(s["tool"], s["ok"]) for s in live] == [("read_file", True), ("list_dir", False), ("list_dir", True)]
    assert len(phone_reads.live_steps(list(recorder._events))) == 2          # without the serials: as before RL1
