"""#1266 batch 1, rows 3 and 5 (the user's decision of 2026-12-12: Arslan's defaults follow Claude Code).

Row 3: when undo can't save the working folder (over the file or size cap, another volume, low disk, a failed save),
"Ask only when risky" no longer falls back to "Ask every step". Steps run as the mode says, and one notice says this
folder's changes can't be undone (`Mode.undo_off`, the mode API's `undo_off`, the mode strip).
Row 5: the file tools' "write in this folder" card, asked once per session in a folder the user chose, goes away in
"Ask only when risky" (and Full access): undo covers it. It stays in "Ask every step" and with home as the folder.
"""
from __future__ import annotations

import pytest

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.orchestrator import command_gate, tool_gates, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import checkpoints, execution_context, permission_store, permissions, settings_service

CONV = "conv-1266"


@pytest.fixture(autouse=True)
def _fresh(execution_db, monkeypatch, tmp_path):
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def folder(db):
        return tmp_path / "work"
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(checkpoints, "root_dir", lambda: tmp_path / "checkpoints")
    checkpoints._reset_for_tests()
    for name in ("a", "b", "c"):
        (tmp_path / "work" / name).write_text(name)
    yield


async def _set(conversation_id: str, mode: str | None) -> None:
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, conversation_id) or ConversationContext(id=conversation_id)
        row.permission_mode = mode
        db.add(row)
        await db.commit()


# ── row 3: no undo is a notice, never a fallback ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_row_3_no_undo_keeps_the_mode_and_sets_the_notice(monkeypatch, chosen):
    await _set(CONV, chosen)
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)                 # over the cap: no undo
    with execution_context.bind_run(6601):
        mode = await permissions.mode_for(CONV, check_save=True)
        assert (mode.mode, mode.chosen, mode.fallback, mode.undo_off) == (chosen, chosen, "", True)
        command_gate._CONVERSATION.set(CONV)
        assert not await command_gate._asks_for_everything()          # commands still run with no card
    # a read that doesn't check the save shows what the last one found
    assert (await permissions.mode_for(CONV)).undo_off is True
    checkpoints._reset_for_tests()
    monkeypatch.setattr(checkpoints, "MAX_FILES", 1000)
    with execution_context.bind_run(6602):
        assert (await permissions.mode_for(CONV, check_save=True)).undo_off is False
    assert (await permissions.mode_for(CONV)).undo_off is False


async def test_row_3_a_save_check_that_fails_is_the_notice_not_a_fallback(monkeypatch):
    async def broken(*a, **k):
        raise OSError("stand-in read error")
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "save_blocked", broken)
    with execution_context.bind_run(6603):
        mode = await permissions.mode_for(CONV, check_save=True)
    assert (mode.mode, mode.fallback, mode.undo_off) == ("ask_risky", "", True)


async def test_row_3_the_other_fallbacks_still_stand(monkeypatch):
    from server.services import command_sandbox
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    mode = await permissions.mode_for(CONV)
    assert (mode.mode, mode.fallback) == ("ask", "sandbox_off")


async def test_row_3_a_scheduled_fire_under_full_access_doesnt_ask_for_no_undo(monkeypatch):
    """A fire's Full access is no wider than "Ask only when risky", with its fallbacks: no undo isn't one now."""
    await _set(CONV, "full_access")
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)
    monkeypatch.setattr(command_gate, "fire_runs_commands", lambda conversation_id: True)
    with execution_context.bind_run(6604):
        command_gate._CONVERSATION.set(CONV)
        assert not await command_gate._asks_for_everything()


@pytest.mark.parametrize("chosen", ["plan", "ask"])
async def test_row_3_plan_and_ask_every_step_read_no_save(monkeypatch, chosen):
    await _set(CONV, chosen)
    called = []

    async def spy(*a, **k):
        called.append(a)
        return True
    monkeypatch.setattr(checkpoints, "save_blocked", spy)
    with execution_context.bind_run(6605):
        mode = await permissions.mode_for(CONV, check_save=True)
    assert (mode.mode, mode.undo_off) == (chosen, False) and called == []


async def test_row_3_the_mode_api_carries_undo_off(monkeypatch):
    from server.api.conversations import _permission_mode_out
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)
    with execution_context.bind_run(6606):
        await permissions.mode_for(CONV, check_save=True)
    async with db_session.AsyncSessionLocal() as db:
        out = await _permission_mode_out(db, CONV)
    assert (out["mode"], out["fallback"], out["undo_off"]) == ("ask_risky", "", True)


# ── row 5: the file tools' write card ────────────────────────────────────────────────────────────────────────────────

class _Stub:
    def __init__(self):
        self.log = []

    async def execute(self, args):
        self.log.append(args)
        return {"ok": True, "path": args.get("path")}


async def _write(monkeypatch, *, ask=True, asker=None):
    async def chose():
        return False                    # a folder the user chose, not Arslan's own
    monkeypatch.setattr(tool_gates, "_writing_in_own_folder", chose)
    stub = _Stub()
    monkeypatch.setitem(tool_loop.EXECUTORS, "write_file", stub)
    asked = []

    async def card(action, path):
        asked.append(path)
        return False

    async def resolve():
        return [{"key": "write_file", "description": "write"}]

    async def window(req):              # the chat window's card surface; nobody when not asking
        raise AssertionError("no permissions card here")
    with permissions.asking_with(window if (ask if asker is None else asker) else None):
        result = await tool_loop._run_tool("write_file", {"path": "notes.txt", "content": "x"}, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=card if ask else None, conversation_id=CONV))
    return result, asked, stub.log


async def _ledger():
    from sqlalchemy import select
    from server.db.models import ApprovalEvent
    async with db_session.AsyncSessionLocal() as db:
        return [(r.kind, r.decided_by, r.decision, r.detail) for r in (await db.execute(select(ApprovalEvent))).scalars()]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_row_5_the_default_mode_and_full_access_write_with_no_card(monkeypatch, chosen):
    await _set(CONV, chosen)
    result, asked, ran = await _write(monkeypatch)
    assert asked == [] and len(ran) == 1, result
    assert await _ledger() == [("workspace_write", "mode", "allow", "notes.txt")]      # its row, as `decide` wrote it


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_row_5_with_nobody_to_ask_a_write_in_the_users_folder_stays_refused(monkeypatch, chosen):
    """Review 1-2: a scheduled run or the heartbeat writes in the user's folder only as before: refused and listed."""
    await _set(CONV, chosen)
    result, asked, ran = await _write(monkeypatch, ask=False)
    assert result["ok"] is False and asked == [] and ran == [], result
    assert [row[:3] for row in await _ledger()] == [("workspace_write", "policy", "deny")]


async def test_row_5_a_job_that_can_ask_but_has_no_folder_card_stays_refused(monkeypatch):
    """A background job binds a card surface (`background_jobs`) but has no folder card: refused, as on main."""
    await _set(CONV, "ask_risky")
    result, asked, ran = await _write(monkeypatch, ask=False, asker=True)
    assert result["ok"] is False and ran == [], result


async def test_row_5_with_a_card_surface_but_no_asker_it_asks(monkeypatch):
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(permissions, "current_asker", lambda: None)
    result, asked, ran = await _write(monkeypatch)
    assert asked == ["notes.txt"] and ran == []


async def test_row_5_while_the_sandbox_fallback_holds_a_file_write_asks(monkeypatch):
    """Review 3: the window says "Asking every step for now"; the file tools' write asks too, as on main."""
    from server.services import command_sandbox
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    result, asked, ran = await _write(monkeypatch)
    assert asked == ["notes.txt"] and ran == [], result


async def test_row_5_ask_every_step_still_asks(monkeypatch):
    await _set(CONV, "ask")
    result, asked, ran = await _write(monkeypatch)
    assert asked == ["notes.txt"] and ran == [] and result["ok"] is False


async def test_row_5_with_home_as_the_work_folder_it_still_asks(monkeypatch):
    """"Ask only when risky" falls back with home as the folder; under Full access the ladder answers, as on main."""
    await _set(CONV, "ask_risky")

    async def yes():
        return True
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", yes)
    result, asked, ran = await _write(monkeypatch)
    assert asked == ["notes.txt"] and ran == []


async def test_row_5_an_unreadable_mode_asks(monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("stand-in")
    monkeypatch.setattr(permissions, "mode_for", broken)
    result, asked, ran = await _write(monkeypatch)
    assert asked == ["notes.txt"] and ran == []


async def test_row_5_with_no_undo_it_still_writes_with_no_card(monkeypatch):
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)
    with execution_context.bind_run(6607):
        result, asked, ran = await _write(monkeypatch)
    assert asked == [] and len(ran) == 1
    assert (await permissions.mode_for(CONV)).undo_off is True               # the notice


async def test_row_3_while_a_fallback_holds_no_folder_is_saved(monkeypatch):
    """Review nit: the window says "Asking every step for now"; the save that only feeds the notice isn't made."""
    from server.services import command_sandbox
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    called = []

    async def spy(*a, **k):
        called.append(a)
        return True
    monkeypatch.setattr(checkpoints, "save_blocked", spy)
    with execution_context.bind_run(6608):
        mode = await permissions.mode_for(CONV, check_save=True)
    assert (mode.mode, mode.fallback, called) == ("ask", "sandbox_off", [])
