"""v0.1.69: the sites a command reached, by the record of Arslan's proxy, are all counted on its step (`net_reached`), however
long its output, and also where the command outlives its call or its turn or is stopped. A record for counting only: the
model isn't given it, the retention sweep takes it with the step's full texts, and an erase takes it for good."""
from __future__ import annotations

import asyncio
import contextvars
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from server.db import session as db_session
from server.db.models import Run, RunStep
from server.orchestrator import run_trace
from server.services import background_tasks, net_policy, run_redact, run_registry, terminal_exec
from server.services.run_recorder import RUN_RAW_CAP
from tests.server.conftest import begun
from tests.server.test_background_tasks_1266 import CONV, _ended, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick, through_the_proxy, turn  # noqa: F401 — fixtures
from tests.server.test_slow_commands_reply import frames, reply  # noqa: F401 — a fixture

SITES = [f"site{n:03}.example" for n in range(200)]
#: What a step keeps of them.
KEPT = [*({"site": site} for site in SITES[:net_policy._OPENED_KEPT]), {"more": len(SITES) - net_policy._OPENED_KEPT}]


async def steps() -> list[RunStep]:
    async with db_session.AsyncSessionLocal() as db:
        return list((await db.execute(select(RunStep).where(RunStep.kind == "tool_call").order_by(RunStep.id))).scalars())


async def reached() -> list:
    """The sites each step of the conversation names; None: it says nothing of it."""
    kept = [step.detail.get("net_reached") for step in await steps()]
    return [None if sites is None else [entry["site"] for entry in sites] for sites in kept]


@pytest.fixture
def reaching(through_the_proxy, monkeypatch):  # noqa: F811
    """Each command online reaches all of `SITES`."""
    real = net_policy.start_run

    async def start_run(*args, **kw):
        run = await real(*args, **kw)
        for site in SITES:
            net_policy.note_reached(run, site)
        return run
    monkeypatch.setattr(net_policy, "start_run", start_run)


async def test_every_site_is_on_the_step_though_its_output_is_cut(frames, reaching, monkeypatch):  # noqa: F811
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    model = Model([("run_command", {"command": "yes | head -c 9000"})])
    await reply(model)
    [step] = await steps()
    assert step.detail["net_reached"] == KEPT
    assert len(step.detail["result_raw"]) == RUN_RAW_CAP and SITES[-1] not in step.detail["result_raw"]
    assert "net_reached" not in step.ref and SITES[0] not in str(model.requests)       # the model is told nothing of it


async def test_no_site_is_an_answer_and_a_command_with_no_network_has_none(frames, through_the_proxy, monkeypatch):  # noqa: F811
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)

    await reply(Model([("run_command", {"command": "echo hello"})]))
    terminal_exec.OFFLINE.set(True)                     # this test's own context
    await reply(Model([("run_command", {"command": "true"}), ("read_file", {"path": "none.txt"})]))
    assert await reached() == [[], None, None]


async def test_what_it_reached_after_the_hand_back_and_after_the_turn_is_there_too(frames, through_the_proxy):  # noqa: F811
    async def then_more(_request):
        net_policy.note_reached(through_the_proxy[0], "during.example", 443, net_policy.FREE)
        return "It runs."
    await reply(Model([("run_command", {"command": "sleep 5"})], then_more))
    assert await reached() == [["during.example"]]
    net_policy.note_reached(through_the_proxy[0], "after.example", 8443, net_policy.HIS)
    await _ended("b1")
    assert [step.detail["net_reached"] for step in await steps()] == [[
        {"site": "after.example", "by": "his", "web": False}, {"site": "during.example", "by": "free", "web": True}]]
    assert "unfinished" not in (await steps())[0].ref


async def test_one_that_ended_while_its_turn_went_on_has_its_last_sites(frames, through_the_proxy):  # noqa: F811
    async def then_it_ends(_request):
        net_policy.note_reached(through_the_proxy[0], "late.example")
        await _ended("b1")
        return "Done."
    await reply(Model([("run_command", {"command": "sleep 2"})], then_it_ends))
    assert await reached() == [["late.example"]]


async def test_a_command_stopped_with_its_turn_keeps_what_it_reached(frames, through_the_proxy, monkeypatch):  # noqa: F811
    through_the_proxy.reaches = True

    stopping = []

    async def once_it_runs(run_id):
        try:                                            # its record is there and its process has started
            await begun(lambda: through_the_proxy and background_tasks._in_call, "the command")
        finally:
            run_registry.cancel(run_id)

    async def stop(_request):
        stopping.append(asyncio.create_task(once_it_runs(run_registry.active_for(CONV)[0])))
        return [("run_command", {"command": "sleep 60"})]
    monkeypatch.setattr(terminal_exec, "WAIT_S", 60)    # handed back later than the wait above gives up
    await reply(Model(stop))
    await stopping[0]
    assert await reached() == [["pkg.example"]]


async def test_a_command_takes_only_its_own_sites(frames, through_the_proxy, monkeypatch):  # noqa: F811
    through_the_proxy.reaches = True                    # the first of them only
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    await reply(Model([("run_command", {"command": "true"}), ("run_command", {"command": "true"})]))
    assert await reached() == [["pkg.example"], []]


def test_the_next_call_of_the_turn_has_none_of_them():
    with run_trace.collecting() as entries:
        for tool in ("verify", "read_file"):
            with run_trace.handling_call():
                if tool == "verify":
                    run_trace.note_net({("a.example", "free", True)})
                run_trace.record(tool=tool, args={}, result={"ok": True}, ok=True, error=None, ms=1)
    assert ["net_reached" in entry for entry in entries] == [True, False]


async def test_a_checks_own_run_counts_as_a_command():
    """`verify` runs its command by the same runner, so what the runner notes is on its step too."""
    from tests.server.test_step_sandbox_stop_and_key import _recorder
    with run_trace.collecting():
        with run_trace.handling_call():
            call = run_trace.current_call()
            run_trace.note_net({("b.example", "free", True)})
            run_trace.note_net({("a.example", "his", False)})
            run_trace.record(tool="verify", args={}, result={"ok": True}, ok=True, error=None, ms=1)
        rec = _recorder([{"type": "tool_call", "tool": "verify", "args_summary": "{}"},
                         {"type": "tool_result", "tool": "verify", "ok": True, "summary": "x"}])
        rec._event_calls = {0: call, 1: call}
        made = rec._derive_steps("answer")
        rec._merge_tool_trace(made)
    [step] = [step for step in made if step["kind"] == "tool_call"]
    assert step["detail"]["net_reached"] == [{"site": "a.example", "by": "his", "web": False},
                                             {"site": "b.example", "by": "free", "web": True}]


def test_a_run_that_starts_after_the_hand_back_is_in_the_calls_record_too():
    """The two share one list: what the command's own task notes later is there when the turn is saved."""
    with run_trace.collecting() as entries, run_trace.handling_call():
        own = contextvars.copy_context()
        marks = own.run(run_trace.marks_apart)
        own.run(run_trace.note_net, {("first.example", "free", True)})
        run_trace.join_marks(marks)
        run_trace.record(tool="run_command", args={}, result={"ok": True}, ok=True, error=None, ms=1)
        own.run(run_trace.note_net, {("second.example", "free", True)})
    assert [entry["site"] for entry in net_policy.record_of(entries[0]["net_reached"])] == ["first.example", "second.example"]


def test_a_step_of_another_tool_takes_none():
    """Where the two are paired by their order and not by the call."""
    from tests.server.test_step_sandbox_stop_and_key import _recorder
    with run_trace.collecting():
        run_trace._denial.set({"net_reached": [{("a.example", "free", True)}]})
        run_trace.record(tool="run_command", args={}, result={"ok": True}, ok=True, error=None, ms=1)
        rec = _recorder([{"type": "tool_call", "tool": "read_file", "args_summary": "{}"},
                         {"type": "tool_result", "tool": "read_file", "ok": True, "summary": "x"}])
        made = rec._derive_steps("answer")
        rec._merge_tool_trace(made)
    [step] = [step for step in made if step["kind"] == "tool_call"]
    assert "result_raw" in step["detail"] and "net_reached" not in step["detail"]       # paired, and not taken


# ── an error in the counting ─────────────────────────────────────────────────

def _left_out(caplog) -> list[str]:
    said = [record.getMessage() for record in caplog.records if "weren't kept" in record.getMessage()]
    assert "pkg.example" not in caplog.text
    return said


async def test_a_record_that_fails_is_left_out_and_the_turn_is_saved(frames, through_the_proxy, monkeypatch, caplog):  # noqa: F811
    through_the_proxy.reaches = True

    def broken(_records):
        raise ValueError("pkg.example")
    monkeypatch.setattr(net_policy, "record_of", broken)
    await reply(Model([("run_command", {"command": "sleep 2"})]))
    [step] = await steps()
    assert step.ref["unfinished"]["state"] == "running" and "net_reached" not in step.detail
    async with db_session.AsyncSessionLocal() as db:
        assert (await db.get(Run, step.run_id)).status == "completed"
    await _ended("b1")
    [step] = await steps()
    assert "unfinished" not in step.ref and "net_reached" not in step.detail                # its end is written too
    assert len(said := _left_out(caplog)) == 2 and all("ValueError" in each for each in said)


async def test_a_command_starts_though_its_sites_cant_be_noted(frames, through_the_proxy, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    real = net_policy.start_run

    async def start_run(*args, **kw):
        run = await real(*args, **kw)
        run_trace._denial.get()["net_reached"] = "pkg.example"                  # nothing can be added to it
        return run
    monkeypatch.setattr(net_policy, "start_run", start_run)
    await reply(Model([("run_command", {"command": "echo hello"})]))
    [step] = await steps()
    assert step.detail["exit_code"] == 0 and "hello" in step.detail["result_raw"] and "net_reached" not in step.detail
    assert [each.split("(")[1] for each in _left_out(caplog)][0] == "AttributeError)"


# ── what clears it ───────────────────────────────────────────────────────────

async def test_the_sweep_and_an_erase_take_it(frames, reaching, monkeypatch):  # noqa: F811
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    for _ in range(2):
        await reply(Model([("run_command", {"command": "true"})]))
    old, new = await steps()
    async with db_session.AsyncSessionLocal() as db:
        await db.execute(update(Run).where(Run.id == old.run_id).values(created_at=datetime.utcnow() - timedelta(days=40)))
        await db.commit()
    await run_redact.sweep(30)
    swept, kept = await steps()
    assert "net_reached" not in swept.detail and swept.detail["exit_code"] == 0 and kept.detail["net_reached"] == KEPT
    await run_redact.redact_run(new.run_id)
    assert SITES[0] not in json.dumps([[step.ref, step.detail] for step in await steps()])


async def test_the_end_of_a_command_puts_nothing_back_after_an_erase(frames, through_the_proxy, monkeypatch):  # noqa: F811
    """Also where the end had read the step before the erase was written: the write goes by the row as it is."""
    from sqlalchemy.ext.asyncio import AsyncSession
    through_the_proxy.reaches = True
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    run_id = frames[0]["run_id"]
    assert await reached() == [["pkg.example"]]
    background_tasks.get("b1").state = "exited"         # as its end finds it
    real, erased = AsyncSession.execute, []

    async def execute(self, statement, *args, **kw):
        if str(statement).startswith("UPDATE run_steps") and not erased:
            erased.append(True)
            async with db_session.AsyncSessionLocal() as other:
                await real(other, update(RunStep).where(RunStep.run_id == run_id).values(ref={"tool": "run_command"},
                                                                                         detail={}))
                await other.commit()
        return await real(self, statement, *args, **kw)
    monkeypatch.setattr(AsyncSession, "execute", execute)
    await background_tasks.settle(run_id)
    assert erased and await reached() == [None]


@pytest.mark.parametrize("erased", [False, True], ids=["kept", "erased as its end is written"])
async def test_one_that_started_after_the_hand_back_ends_with_where_it_ran_and_what_it_reached(
        frames, through_the_proxy, monkeypatch, erased):  # noqa: F811
    """Both facts are missing from the step the turn wrote: its end adds them in one write, or neither."""
    from sqlalchemy.ext.asyncio import AsyncSession
    launch, go = background_tasks.launch, asyncio.Event()

    def later(task, start):
        async def waits():
            await go.wait()
            return await start()
        return launch(task, waits)
    monkeypatch.setattr(background_tasks, "launch", later)
    await reply(Model([("run_command", {"command": "sleep 1"})]))
    [step] = await steps()
    assert step.detail["not_started"] is True and "ran_in" not in step.ref and "net_reached" not in step.detail
    through_the_proxy.reaches = True
    real, left = AsyncSession.execute, [True] if erased else []

    async def execute(self, statement, *args, **kw):
        if str(statement).startswith("UPDATE run_steps") and left:
            left.pop()
            async with db_session.AsyncSessionLocal() as other:
                await real(other, update(RunStep).where(RunStep.id == step.id).values(ref={"tool": "run_command"}, detail={}))
                await other.commit()
        return await real(self, statement, *args, **kw)
    monkeypatch.setattr(AsyncSession, "execute", execute)
    go.set()
    await _ended("b1")
    [step] = await steps()
    assert not left
    if erased:
        assert (step.ref, step.detail) == ({"tool": "run_command"}, {})
    else:
        assert step.ref["ran_in"] in ("sandbox", "allowed", "sandbox_off") and "unfinished" not in step.ref
        assert "not_started" not in step.detail and step.detail["net_reached"] == [{"site": "pkg.example"}]
