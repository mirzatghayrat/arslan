"""The butler's records (docs/specs/2026-12-23-butler.md, 3.1) of what is handed back to the background (v0.1.69,
docs/specs/2026-12-23-slow-commands.md): its card and its action have one row each, of the run that asked, also when it
ends after its turn."""
import os
import signal

import pytest
from sqlalchemy import select

from server.api import conversations
from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.db.models import AppEvent
from server.orchestrator import memory
from server.services import (app_events, background_tasks, command_confirm, host_run, permissions, personal_context,
                             sandbox_proxy)
from tests.server.test_background_tasks_1266 import CONV, _ended, wired  # noqa: F401 — a fixture
from tests.server.test_capability_handed_back import PROPOSE, _asks, adding  # noqa: F401 — a fixture
from tests.server.test_card_row import _fresh, rows  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick, results, turn  # noqa: F401 — a fixture
from tests.server.test_slow_commands_reply import frames  # noqa: F401 — a fixture
from tests.server.test_verify_handed_back import check  # noqa: F401 — a fixture

OUTSIDE = {"outside_sandbox": True, "why": "It needs the login keychain."}


async def _reply(here, *calls) -> dict:
    """One turn with its own run, and its cards allowed."""
    out = {}

    async def yes(_frame):
        return {"approved": True, "scope": "conversation", "by": "mac", "call_id": "c"}

    async def body(emit):
        confirm = command_confirm.Confirmations(CONV).command

        async def command(*args, **kw):
            return await confirm(*args, **kw)
        command.ask_capability = _asks(here).ask_capability
        with permissions.asking_with(yes):
            out.update(await turn(Model(*calls), tools=("run_command", "process", "verify", "propose_capability"),
                                  confirm_command=command, emit=emit))
        await memory.add_message(CONV, "arslan", out["final"])
        return out["final"]
    with personal_context.bind(personal_context.TaskMemoryContext(task_id="t", run_id="t", conversation_id=CONV)):
        await host_run.execute(CONV, "question", lambda _event: None, body)
    return out


async def _rows() -> list[tuple]:
    return [(row.id, row.kind, row.decided_by, row.decision, row.run_id, row.conversation_id)
            for row in await rows(db_session.AsyncSessionLocal)]


@pytest.mark.parametrize("what", ["installation", "check", "command", "full access"])
async def test_what_is_handed_back_has_one_row_a_step_with_its_run(adding, check, monkeypatch, what):  # noqa: F811
    async def port():
        return 1
    monkeypatch.setattr(sandbox_proxy, "port", port)
    await app_events.start()
    calls, wrote = {
        "installation": ([PROPOSE], [("capability", "user")]),
        "check": ([("verify", check("sleep 60") | {"network": True, "why": "It loads a page."})], [("network", "user")]),
        "command": ([("run_command", {"command": "sleep 60"} | OUTSIDE)], [("outside", "user")]),
        "full access": ([("run_command", {"command": f"sleep {n}"} | OUTSIDE) for n in (60, 61)], [("outside", "mode")] * 2),
    }[what]
    if what == "full access":
        async with db_session.AsyncSessionLocal() as db:
            db.add(ConversationContext(id=CONV, permission_mode="full_access"))
            await db.commit()
    await _reply(adding, calls)
    assert all(background_tasks.get(f"b{n + 1}").state == "running" for n in range(len(calls))), "its turn is over"
    expected = [(n + 1, kind, by, "allow", "run:1", CONV) for n, (kind, by) in enumerate(wrote)]
    assert await _rows() == expected
    adding["go"].set()
    for n in range(len(calls)):
        task = background_tasks.get(f"b{n + 1}")
        if not task.adds:                       # it ends now, not after some seconds a slow turn can take too
            await task.spawned.wait()
            os.killpg(task.group, signal.SIGKILL)
        await _ended(task.id)
    assert await _rows() == expected


async def test_a_delete_takes_the_rows_of_what_still_runs(adding, check, monkeypatch):  # noqa: F811
    async def port():
        return 1
    monkeypatch.setattr(sandbox_proxy, "port", port)
    await app_events.start()
    await _reply(adding, [("run_command", {"command": "sleep 30"} | OUTSIDE), PROPOSE,
                          ("verify", check("sleep 30") | {"network": True, "why": "It loads a page."})])
    assert [row[1] for row in await _rows()] == ["outside", "capability", "network"]
    going = [background_tasks.get(f"b{n}") for n in (1, 2, 3)]
    assert {task.state for task in going} == {"running"}
    async with db_session.AsyncSessionLocal() as db:
        await conversations.delete_conversation(CONV, db=db)
    assert await _rows() == [] and not {task.state for task in going}.intersection(background_tasks.ACTIVE)
    for task in going:
        await _ended(task.id)
    background_tasks.boot_sweep()
    assert await _rows() == []
    async with db_session.AsyncSessionLocal() as db:
        assert set((await db.scalars(select(AppEvent.conversation_id))).all()) == {None}


async def test_the_site_card_of_a_handed_back_command_is_of_the_run_that_read_its_end(adding):  # noqa: F811
    """Asked once, by the turn that reads it (`net_policy.offer`), so its row names that turn's run. The command failed:
    after a success nobody is asked (v0.1.71)."""
    await app_events.start()
    await _reply(adding, [("run_command", {"command": "sleep 2; exit 1"})])
    (await _ended("b1")).outcome["net_refused"] = ["zz.example"]
    before = await _rows()                  # without a sandbox (CI's Linux backend) the command had a card of its own
    assert "network" not in [row[1] for row in before]
    read = [("process", {"action": "read", "id": "b1"})]
    first, second = results(await _reply(adding, read, read), "process")
    assert "zz.example" in first["network_note"] and "network_note" not in second
    assert await _rows() == [*before, (len(before) + 1, "network", "user", "allow", "run:2", CONV)]
