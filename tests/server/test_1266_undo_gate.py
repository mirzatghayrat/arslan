"""#1266, the beta.3 tag gate from the audit of #1270 (P2), where undo can't save the working folder (over the file or
size cap, another volume, low disk, a failed save):

(a) The "can't be undone" notice is on screen at or before the first change that can't be undone, in the first turn
    too: the save-checking read that runs before the change (a write's card, the command gate) tells the windows open
    on the conversation (`permission_mode_changed`), where it used to be learnt only when the turn ended.
(b) A file tool's write over a file that exists asks its card there, as main did (it fell back to "Ask every step"); a
    new file is written with no card, as undo would only have removed it.
"""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate, tool_gates, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import checkpoints, execution_context, permissions, run_registry
from tests.server.test_1266_undo_and_writes import CONV, _fresh, _set  # noqa: F401 — the shared fixture

_RUN = 6650


class _Log:
    def __init__(self):
        self.events: list = []

    def sink(self, ev: dict) -> None:
        if ev.get("type") == "permission_mode_changed":
            self.events.append(("frame", ev["undo_off"]))


@pytest.fixture()
def windows():
    log = _Log()
    run_registry.attach_sink(CONV, log.sink)
    yield log
    run_registry.detach_sink(CONV, log.sink)


async def _write(monkeypatch, tool: str, args: dict, log: _Log | None = None):
    async def chose():
        return False                    # a folder the user chose, not Arslan's own
    monkeypatch.setattr(tool_gates, "_writing_in_own_folder", chose)
    ran = []

    class _Stub:
        async def execute(self, a):
            ran.append(a)
            if log is not None:
                log.events.append(("change", a.get("path")))
            return {"ok": True, "path": a.get("path")}
    monkeypatch.setitem(tool_loop.EXECUTORS, tool, _Stub())
    asked = []

    async def card(action, path):
        asked.append(path)
        return False

    async def resolve():
        return [{"key": tool, "description": "write"}]

    async def window(req):
        raise AssertionError("no permissions card here")
    with permissions.asking_with(window):
        await tool_loop._run_tool(tool, args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=card, conversation_id=CONV))
    return asked, ran


def _over_the_cap(monkeypatch):
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)                  # the folder holds 3 files: its save is skipped


# ── (b) a write over a file that exists asks where undo is off ─────────────────────────────────────────────────────

def _existing(tmp_path):
    work = tmp_path / "work"
    (work / "lnk").symlink_to(work / "gone")                            # a broken link counts as existing
    return [("write_file", {"path": "a", "content": "x"}),
            ("write_file", {"path": str(work / "b"), "content": "x"}),
            ("write_file", {"path": "./sub/../c", "content": "x"}),
            ("write_file", {"path": "lnk", "content": "x"}),
            ("edit_file", {"path": "a", "old_string": "a", "new_string": "z"})]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_no_undo_a_write_over_an_existing_file_asks(monkeypatch, tmp_path, chosen):
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    (tmp_path / "work" / "sub").mkdir()
    for tool, args in _existing(tmp_path):
        checkpoints._reset_for_tests()
        with execution_context.bind_run(_RUN):
            asked, ran = await _write(monkeypatch, tool, args)
        assert asked == [args["path"]] and ran == [], (tool, args)


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_no_undo_a_new_file_is_written_with_no_card(monkeypatch, chosen):
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        asked, ran = await _write(monkeypatch, "write_file", {"path": "new.txt", "content": "x"})
    assert asked == [] and len(ran) == 1


@pytest.mark.parametrize("reason", ["other_volume", "low_disk"])
async def test_b_another_volume_or_low_disk_asks_too(monkeypatch, reason):
    await _set(CONV, "ask_risky")
    if reason == "other_volume":
        monkeypatch.setattr(checkpoints, "_same_volume", lambda a, b: False)
    else:
        monkeypatch.setattr(checkpoints, "_free_bytes", lambda p: 0)
    with execution_context.bind_run(_RUN):
        asked, ran = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert asked == ["a"] and ran == []


async def test_b_with_undo_a_write_over_an_existing_file_asks_nothing(monkeypatch):
    """Row 5 unchanged where the folder is saved."""
    await _set(CONV, "ask_risky")
    with execution_context.bind_run(_RUN):
        asked, ran = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert asked == [] and len(ran) == 1


async def test_b_a_save_check_that_fails_asks(monkeypatch):
    async def broken(*a, **k):
        raise OSError("stand-in read error")
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "save_blocked", broken)
    with execution_context.bind_run(_RUN):
        asked, ran = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert asked == ["a"] and ran == []


def test_b_a_path_that_cant_be_read_counts_as_existing(tmp_path):
    assert tool_gates._names_a_file(tmp_path, "a\0b") is True
    assert tool_gates._names_a_file(tmp_path, "nothing-here") is False


# ── (a) the notice is on screen before the first change ────────────────────────────────────────────────────────────

async def test_a_the_window_hears_before_the_first_write(monkeypatch, windows):
    await _set(CONV, "ask_risky")
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        await _write(monkeypatch, "write_file", {"path": "new.txt", "content": "x"}, windows)
    assert windows.events == [("frame", True), ("change", "new.txt")]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_a_the_window_hears_at_the_command_gate(monkeypatch, windows, chosen):
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        command_gate._CONVERSATION.set(CONV)
        assert not await command_gate._asks_for_everything()
    assert windows.events == [("frame", True)]


async def test_a_once_per_change_of_state_and_again_when_undo_is_back(monkeypatch, windows):
    await _set(CONV, "ask_risky")
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        await permissions.mode_for(CONV, check_save=True)
        await permissions.mode_for(CONV, check_save=True)
    await permissions.mode_for(CONV)                                    # a read that saves nothing sends nothing
    checkpoints._reset_for_tests()
    monkeypatch.setattr(checkpoints, "MAX_FILES", 1000)
    with execution_context.bind_run(_RUN + 1):
        await permissions.mode_for(CONV, check_save=True)
    assert windows.events == [("frame", True), ("frame", False)]


async def test_a_with_undo_nothing_is_sent(monkeypatch, windows):
    await _set(CONV, "ask_risky")
    with execution_context.bind_run(_RUN):
        await permissions.mode_for(CONV, check_save=True)
    assert windows.events == []


async def test_a_a_window_that_breaks_never_stops_the_change(monkeypatch):
    def broken(conversation_id, **k):
        raise RuntimeError("stand-in")
    await _set(CONV, "ask_risky")
    _over_the_cap(monkeypatch)
    monkeypatch.setattr(run_registry, "make_emit", broken)
    with execution_context.bind_run(_RUN):
        assert (await permissions.mode_for(CONV, check_save=True)).undo_off is True
