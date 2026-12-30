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
from tests.server.test_s5a_permission_modes import Asker

_RUN = 6650
from server.services import command_sandbox as _command_sandbox  # noqa: E402
_SANDBOX_AVAILABLE = _command_sandbox.available     # read before `_fresh` stands it in: a command really runs below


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


async def _write(monkeypatch, tool: str, args: dict, log: _Log | None = None, *, own: bool = False):
    """The write through the real gate, the real card path (`command_confirm.Confirmations.workspace_write`, then
    `permissions.decide`) and the real file tool (review round 1, B1/B2: a stubbed card and executor hid both). The
    card surface records each card and answers no."""
    async def chose():
        return own                      # False: a folder the user chose, not Arslan's own
    monkeypatch.setattr(tool_gates, "_writing_in_own_folder", chose)
    from server.services import command_confirm
    ladder = command_confirm.Confirmations(CONV)

    async def card(action, path):
        if log is not None:
            log.events.append(("card", path))
        return await ladder.workspace_write(action, path)

    async def resolve():
        return [{"key": tool, "description": "write"}]
    asker = Asker()
    with permissions.asking_with(asker):
        result = await tool_loop._run_tool(tool, args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_workspace_write=card, conversation_id=CONV))
    return [f.get("path") or f.get("detail") for f in asker.frames], asker.frames, result


def _over_the_cap(monkeypatch):
    monkeypatch.setattr(checkpoints, "MAX_FILES", 2)                  # the folder holds 3 files: its save is skipped


# ── (b) a write over a file that exists asks where undo is off ─────────────────────────────────────────────────────

def _existing(tmp_path):
    work = tmp_path / "work"
    (work / "lnk").symlink_to(work / "c")                               # a link: the file it names is replaced
    return [("write_file", {"path": "a", "content": "x"}),
            ("write_file", {"path": str(work / "b"), "content": "x"}),
            ("write_file", {"path": "./sub/../c", "content": "x"}),
            ("write_file", {"path": "lnk", "content": "x"}),
            ("edit_file", {"path": "a", "old_string": "a", "new_string": "z"}),
            # review round 1, B2: spelled as the tool reads it, not as `Path.expanduser` does
            ("write_file", {"path": " a", "content": "x"}), ("write_file", {"path": "a ", "content": "x"}),
            ("write_file", {"path": "a\n", "content": "x"}), ("write_file", {"path": "\ta", "content": "x"}),
            ("edit_file", {"path": " a", "old_string": "a", "new_string": "z"}),
            ("edit_file", {"path": "missing/../a", "old_string": "a", "new_string": "z"})]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_no_undo_a_write_over_an_existing_file_asks_a_card_the_mode_cant_answer(
        monkeypatch, tmp_path, chosen):
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    (tmp_path / "work" / "sub").mkdir()
    for tool, args in _existing(tmp_path):
        checkpoints._reset_for_tests()
        with execution_context.bind_run(_RUN):
            asked, frames, result = await _write(monkeypatch, tool, args)
        assert len(frames) == 1 and result.get("ok") is not True, (tool, args, result)
        assert frames[0]["options"] == ["once"], (tool, args)                         # nothing remembered
        assert frames[0].get("no_undo") is True, (tool, args)       # the window and the island say undo can't
        assert [(tmp_path / "work" / n).read_text() for n in "abc"] == ["a", "b", "c"], (tool, args)   # unchanged
        assert permissions.NO_UNDO_WRITE.get() is False


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_a_grant_for_the_folder_doesnt_answer_it(monkeypatch, tmp_path, chosen):
    """A conversation grant to write in the folder (from an earlier card) doesn't stand for a write undo can't undo."""
    from server.services import permission_store
    from server.db import session as db_session
    await _set(CONV, chosen)
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_grant(db, CONV, None, "workspace_write", str(tmp_path / "work"))
        await db.commit()
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert len(frames) == 1 and (tmp_path / "work" / "a").read_text() == "a"


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_no_undo_a_new_file_is_written_with_no_card(monkeypatch, tmp_path, chosen):
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "new.txt", "content": "x"})
    assert frames == [] and (tmp_path / "work" / "new.txt").read_text() == "x"


@pytest.mark.parametrize("reason", ["other_volume", "low_disk"])
async def test_b_another_volume_or_low_disk_asks_too(monkeypatch, tmp_path, reason):
    await _set(CONV, "ask_risky")
    if reason == "other_volume":
        monkeypatch.setattr(checkpoints, "_same_volume", lambda a, b: False)
    else:
        monkeypatch.setattr(checkpoints, "_free_bytes", lambda p: 0)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert len(frames) == 1 and (tmp_path / "work" / "a").read_text() == "a"


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_undo_a_write_over_an_existing_file_asks_nothing(monkeypatch, tmp_path, chosen):
    """Row 5 unchanged where the folder is saved."""
    await _set(CONV, chosen)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert frames == [] and (tmp_path / "work" / "a").read_text() == "x"


async def test_b_a_save_check_that_fails_asks(monkeypatch, tmp_path):
    async def broken(*a, **k):
        raise OSError("stand-in read error")
    await _set(CONV, "ask_risky")
    monkeypatch.setattr(checkpoints, "save_blocked", broken)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert len(frames) == 1 and (tmp_path / "work" / "a").read_text() == "a"


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_a_broken_link_is_a_new_file(monkeypatch, tmp_path, chosen):
    """The tool writes where the link points; nothing is there, so undo would only remove what it makes."""
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    (tmp_path / "work" / "lnk").symlink_to(tmp_path / "work" / "gone")
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "lnk", "content": "x"})
    assert frames == [] and (tmp_path / "work" / "gone").read_text() == "x"


# ── (a) the notice is on screen before the first change ────────────────────────────────────────────────────────────

async def test_a_the_window_hears_before_the_first_write(monkeypatch, windows):
    await _set(CONV, "ask_risky")
    _over_the_cap(monkeypatch)
    real = tool_loop.EXECUTORS["write_file"]

    class _Logged:
        async def execute(self, a):
            windows.events.append(("change", a.get("path")))
            return await real.execute(a)
    monkeypatch.setitem(tool_loop.EXECUTORS, "write_file", _Logged())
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


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_a_a_write_in_arslans_own_folder_hears_first(monkeypatch, tmp_path, windows, chosen):
    """Review round 1, A2: Arslan's own folder asks no card, but the windows still hear before the change."""
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        await _write(monkeypatch, "write_file", {"path": "new.txt", "content": "x"}, windows, own=True)
    assert windows.events[:1] == [("frame", True)]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_a_a_command_let_out_of_the_sandbox_hears_before_its_card(monkeypatch, tmp_path, windows, chosen):
    """Review round 1, A1: the card that leaves the sandbox (Full access answers it unseen) reads the save first."""
    from server.services import command_confirm
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)

    async def run_folder():
        return tmp_path / "work"
    monkeypatch.setattr(command_gate, "run_folder", run_folder)
    asker = Asker()
    with execution_context.bind_run(_RUN), permissions.asking_with(asker):
        await command_confirm.Confirmations(CONV).command("echo x > a", [], sandbox="outside")
    assert windows.events == [("frame", True)]


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_write_file_through_a_missing_folder_and_back(monkeypatch, tmp_path, chosen):
    """write_file makes missing folders: `missing/../a` is `a`, which exists."""
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": "missing/../a", "content": "x"})
    assert (tmp_path / "work" / "a").read_text() == "a" and len(frames) == 1, (result, frames)


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("name", [".envrc", ".vscode/settings.json"])
@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_a_a_write_into_a_file_that_runs_later_hears_before_its_card(monkeypatch, tmp_path, windows, chosen,
                                                                           name, own):
    """Review round 2, (a): the run-later card returns before the folder's card; the windows hear first there too."""
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    target = tmp_path / "work" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("ORIGINAL")
    with execution_context.bind_run(_RUN):
        await _write(monkeypatch, "write_file", {"path": name, "content": "NEW"}, windows, own=own)
    assert windows.events[:1] == [("frame", True)], windows.events


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_b_with_no_save_a_path_that_cant_be_checked_asks_the_card(monkeypatch, tmp_path, chosen):
    """Review round 2, P3-1: the existence check raising, with the save skipped, is a card no mode answers."""
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)

    async def broken(tool_key, args):
        raise RuntimeError("cannot check")
    monkeypatch.setattr(tool_gates, "_writes_over_something", broken)
    with execution_context.bind_run(_RUN):
        paths, frames, result = await _write(monkeypatch, "write_file", {"path": "a", "content": "x"})
    assert len(frames) == 1 and frames[0].get("once_only", True) and (tmp_path / "work" / "a").read_text() != "x"


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_a_a_command_moved_to_the_background_hears_before_its_first_change(monkeypatch, tmp_path, windows,
                                                                                 chosen):
    """After #1271 (L6): a command still running after the wait is handed back and makes its first
    change only after that. The windows heard that undo is off at the gate, before it started, and a later
    save-checking read while it runs sends nothing new."""
    import asyncio
    import time
    from server.registry.executors import RunCommandExecutor
    from server.services import background_tasks, command_sandbox, terminal_exec, tool_outputs
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(terminal_exec, "WAIT_S", 5)
    (tmp_path / "data").mkdir()
    background_tasks._reset_for_tests()

    def sandbox(present):              # "Ask only when risky" needs the sandbox, which CI's Linux runner lacks; the
        monkeypatch.setattr(command_sandbox, "available", lambda: True if present else _SANDBOX_AVAILABLE())
    #                                    command itself runs as this machine runs it
    monkeypatch.setattr(tool_outputs, "_given", {})

    async def quiet(task, note):
        return None
    monkeypatch.setattr(background_tasks, "_post", quiet)
    monkeypatch.setattr(background_tasks, "_wake", quiet)
    monkeypatch.setattr(background_tasks, "_idle", lambda _cid: True)
    await _set(CONV, chosen)
    _over_the_cap(monkeypatch)
    late = tmp_path / "work" / "late.txt"
    command = ("python3 -c \"import time\nprint('started', flush=True)\ntime.sleep(6.5)\n"
               "open('late.txt', 'w').write('x')\"")
    token = tool_outputs.conversation.set(CONV)
    try:
        with execution_context.bind_run(_RUN), permissions.asking_with(Asker()):
            command_gate._CONVERSATION.set(CONV)
            sandbox(True)
            assert not await command_gate._asks_for_everything()            # the gate's save-checking read
            windows.events.append(("start", None))
            sandbox(False)
            out = await RunCommandExecutor().execute({"command": command})
            assert out.get("handed_back") is True and not late.exists(), out     # handed back before its first change
            sandbox(True)
            assert (await permissions.mode_for(CONV, check_save=True)).undo_off is True
        end = time.monotonic() + 20
        while not (late.exists() and late.read_text()) and time.monotonic() < end:     # it exists before its text is in it
            await asyncio.sleep(0.1)
        assert late.read_text() == "x"
        assert windows.events == [("frame", True), ("start", None)]
    finally:
        await background_tasks.stop_all()
        tool_outputs.conversation.reset(token)
        background_tasks._reset_for_tests()


def test_b_only_a_write_undo_cant_put_back_is_marked_on_the_window_frame():
    """The audit's P2 on #1285: the window and the island read `no_undo` (the phone, the title); any other write card
    carries no such key."""
    from server.ws import protocol
    assert "no_undo" not in protocol.propose_workspace_write("c", "/w", "write_file", "a")
    assert protocol.propose_workspace_write("c", "/w", "write_file", "a", no_undo=True)["no_undo"] is True


# ── #1113 (max review of #1322, P3): a file a checkpoint never copies isn't covered by undo ──────────────────────────

@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
@pytest.mark.parametrize("tool, args", [
    ("write_file", {"path": ".env", "content": "DEBUG=false\n"}),
    ("edit_file", {"path": ".env", "old_string": "DEBUG=true", "new_string": "DEBUG=false"}),
    ("write_file", {"path": ".env.local", "content": "DEBUG=false\n"}),
    ("write_file", {"path": "credentials", "content": "DEBUG=false\n"}),
])
async def test_with_undo_a_write_over_a_file_undo_skips_asks_a_card_the_mode_cant_answer(monkeypatch, tmp_path,
                                                                                        chosen, tool, args):
    """Checkpoints never copy `.env` or `credentials` (`NEVER_COPIED_FOR_UNDO`), so undo can't put it back: the card no mode answers."""
    await _set(CONV, chosen)
    for name in (".env", ".env.local", "credentials"):
        (tmp_path / "work" / name).write_text("DEBUG=true\n")
    checkpoints._reset_for_tests()
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, tool, args)
    assert len(frames) == 1 and frames[0].get("no_undo") is True and frames[0]["options"] == ["once"], frames
    assert (tmp_path / "work" / args["path"]).read_text() == "DEBUG=true\n"


@pytest.mark.parametrize("chosen", ["ask_risky", "full_access"])
async def test_with_undo_a_new_env_file_is_written_with_no_card(monkeypatch, tmp_path, chosen):
    await _set(CONV, chosen)
    checkpoints._reset_for_tests()
    with execution_context.bind_run(_RUN):
        asked, frames, result = await _write(monkeypatch, "write_file", {"path": ".env", "content": "DEBUG=true\n"})
    assert frames == [] and result.get("ok") is True and (tmp_path / "work/.env").read_text() == "DEBUG=true\n"
