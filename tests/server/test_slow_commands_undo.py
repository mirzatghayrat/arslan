"""v0.1.69, docs/specs/2026-12-23-slow-commands.md, rule 7: undo keeps up with a command that outlives its turn.

First whole turns with real commands, undone through the route the sheet uses; then the record alone, with the end of
a command played by the test, for what somebody else changes meanwhile."""
from __future__ import annotations

import asyncio
import shlex
import time

import pytest
from fastapi import HTTPException

from server import config
from server.api import runs as api
from server.db import session as db_session
from server.orchestrator import memory
from server.services import background_tasks, checkpoints
from server.ws import arslan as ws_arslan
from tests.server.conftest import begun
from tests.server.test_background_tasks_1266 import CONV, _ended, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick  # noqa: F401 — a fixture
from tests.server.test_slow_commands_reply import frames, reply  # noqa: F401 — a fixture
from tests.server.undo_tools import tool_write

POST = background_tasks._post                    # `wired` replaces it


@pytest.fixture(autouse=True)
def _plenty_of_disk(monkeypatch):
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


@pytest.fixture
def notes(frames, quick, monkeypatch):  # noqa: F811
    monkeypatch.setattr(background_tasks, "_post", POST)
    file = quick["ws"] / "notes.txt"
    file.write_text("before\n")
    return file


async def ask(command: str, **args) -> int:
    await memory.add_message(CONV, "user", "question")
    await reply(Model([("run_command", {"command": command, **args})]))
    return next(iter(background_tasks._tasks.values())).run_id


async def sheet(run_id: int) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        return await api.run_checkpoint(run_id, False, db)


async def undo(run_id: int, what: str = "files", **body) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        return await api.restore_run_checkpoint(run_id, api.CheckpointRestoreIn(what=what, **body), db)


async def refused(run_id: int, what: str = "files", **body) -> dict:
    with pytest.raises(HTTPException) as caught:
        await undo(run_id, what, **body)
    return caught.value.detail


@pytest.mark.parametrize("background", [False, True])
async def test_a_file_a_command_changed_after_the_reply_is_taken_back(notes, background):
    run_id = await ask("sleep 3; echo after > notes.txt", **({"run_in_background": True} if background else {}))
    assert notes.read_text() == "before\n"
    await _ended("b1")
    assert notes.read_text() == "after\n"
    box = await sheet(run_id)
    assert [row["path"] for row in box["listed"]["certain"]] == ["notes.txt"] and "commands" not in box
    await undo(run_id)
    assert notes.read_text() == "before\n"


@pytest.mark.parametrize("background", [False, True])
async def test_a_file_written_between_the_hand_back_and_the_reply_is_taken_back(notes, monkeypatch, background):
    monkeypatch.setattr(checkpoints, "WINDOW_SLACK_S", 0.0)
    write_gate, release = notes.parent.parent / "write", notes.parent.parent / "release"

    async def later(_request):
        await asyncio.sleep(0.05)                    # past hand-back's recorded window (WINDOW_SLACK_S == 0)
        write_gate.touch()
        await begun(lambda: notes.read_text() == "after\n", "the write")
        return "answer"
    await memory.add_message(CONV, "user", "question")
    command = (f"until [ -e {shlex.quote(str(write_gate))} ]; do sleep 0.05; done; "
               f"echo after > notes.txt; "
               f"until [ -e {shlex.quote(str(release))} ]; do sleep 0.05; done")
    await reply(Model([("run_command", {"command": command,
                                        "run_in_background": background})], later))
    run_id = background_tasks.get("b1").run_id
    assert notes.read_text() == "after\n" and background_tasks.get("b1").state == "running"
    release.touch()
    await _ended("b1")
    assert [row["path"] for row in (await sheet(run_id))["listed"]["certain"]] == ["notes.txt"]
    await undo(run_id)
    assert notes.read_text() == "before\n"


async def test_another_conversation_is_told_that_its_command_was_stopped(notes):
    """Its files go back with the undone turn's, its own turn stays."""
    from server.services import host_run
    from tests.server.test_slow_commands import turn
    run_id = await ask("echo one > notes.txt; sleep 1.5")
    await _ended("b1")

    async def body(emit):
        out = await turn(Model([("run_command", {"command": "echo two > notes.txt; sleep 60"})]), emit=emit,
                         conversation_id="other")
        emit({"type": "stream_end", "message_id": await memory.add_message("other", "arslan", out["final"])})
        return out["final"]
    await memory.add_message("other", "user", "question")
    await host_run.execute("other", "question", lambda _e: None, body)
    assert background_tasks.get("b2").conversation_id == "other"
    last = (await sheet(run_id))["last_message_id"]
    await undo(run_id, "both", last_message_id=last, stop_commands=["b2"])
    assert notes.read_text() == "before\n" and await ws_arslan._history(CONV) == []
    assert "the user stopped it" in (await ws_arslan._history("other"))[-1]["content"]


async def test_its_own_conversation_is_told_when_only_the_files_go_back(notes):
    run_id = await ask("echo one > notes.txt; sleep 60")
    await undo(run_id, "files", stop_commands=["b1"])
    assert notes.read_text() == "before\n"
    assert "the user stopped it" in (await ws_arslan._history(CONV))[-1]["content"]


async def test_a_conversation_is_never_taken_back_beside_its_command_whoever_asks(notes):
    """The last check, under the turn lock: a command that started since the caller looked."""
    from server.services import turn_undo
    run_id = await ask("sleep 60")
    with pytest.raises(turn_undo.Refused) as caught:
        await turn_undo.undo(run_id)
    assert caught.value.code == "commands" and len(await ws_arslan._history(CONV)) == 2


async def test_a_turn_whose_command_still_runs_is_undone_only_with_the_command_stopped_first(notes):
    run_id = await ask("echo after > notes.txt; sleep 2; echo later > notes.txt; sleep 60")
    await asyncio.sleep(2)
    box = await sheet(run_id)
    [command] = box["commands"]
    assert command["id"] == "b1" and command["command"].startswith("echo after")
    for what in ("files", "conversation", "both"):
        last = {} if what == "files" else {"last_message_id": box["last_message_id"]}
        assert await refused(run_id, what, **last) == {"code": "commands", "commands": [command]}
    assert background_tasks.get("b1").state == "running" and notes.read_text() == "later\n"
    await undo(run_id, "both", last_message_id=box["last_message_id"], stop_commands=["b1"])
    assert background_tasks.get("b1").state == "stopped"
    assert notes.read_text() == "before\n"          # what it wrote after the turn too
    assert await ws_arslan._history(CONV) == []     # and no message about a command of a turn that is gone


async def test_with_the_files_alone_the_conversation_is_told_that_the_user_stopped_it(notes):
    run_id = await ask("sleep 60")
    await undo(run_id, "files", stop_commands=["b1"])
    assert "the user stopped it" in (await ws_arslan._history(CONV))[-1]["content"]


async def test_an_undo_that_is_refused_stops_nothing(notes):
    run_id = await ask("sleep 60")
    assert (await refused(run_id, "both", last_message_id=1, stop_commands=["b1"]))["code"] == "changed"
    assert background_tasks.get("b1").state == "running"


async def test_undoing_an_earlier_turn_names_the_command_of_a_later_one_that_goes_back_with_it(notes):
    first = await ask("sleep 2; echo one > notes.txt")
    await _ended("b1")
    await memory.add_message(CONV, "user", "question")
    await reply(Model([("run_command", {"command": "sleep 60"})]))
    named = {"id": "b2", "command": "sleep 60"}
    assert (await sheet(first))["commands"] == [named]
    assert await refused(first) == {"code": "commands", "commands": [named]}


# ── The record alone ────────────────────────────────────────────────────────────────────────────────────────────────

RUN, LATER = 7, 8


class _Command:
    """One command of RUN, from its start to its end, as `background_tasks` tells it."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.started, self.running = folder, time.time(), True
        monkeypatch.setattr(background_tasks, "unnoted", lambda run_id: run_id == RUN and self.running)

    async def ends(self, command: str) -> None:
        await checkpoints.note_command(RUN, self.folder, self.started, time.time(), command)
        self.running = False
        await checkpoints.commands_ended(RUN)


@pytest.fixture
async def outlived(tmp_path, monkeypatch):
    """RUN wrote `mine.txt` with a file tool and ended; its command runs on."""
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(checkpoints, "WINDOW_SLACK_S", 0.0)
    work = (tmp_path / "work").resolve()
    (work / ".git").mkdir(parents=True)
    (work / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    for name in ("mine", "out", "users", "late"):
        (work / f"{name}.txt").write_text("before")
    command = _Command(work, monkeypatch)
    await tool_write(RUN, work, work / "mine.txt", "Arslan's")
    await checkpoints.finish(RUN)
    return command


def groups(run_id: int = RUN) -> dict[str, str]:
    data = checkpoints.manifest(run_id)
    return checkpoints._groups(data["roots"][0])


async def test_only_what_the_command_names_is_undone_by_default_and_what_came_later_is_left_out(outlived):
    work = outlived.folder
    (work / "out.txt").write_text("the command's")
    (work / "users.txt").write_text("the user's, while it ran")
    await asyncio.sleep(0.05)
    await outlived.ends("make > out.txt")
    await asyncio.sleep(0.05)
    (work / "late.txt").write_text("the user's, after it")
    assert groups() == {"mine.txt": "certain", "out.txt": "certain", "users.txt": "changed"}
    await checkpoints.restore_files(RUN)
    assert {p.name: p.read_text() for p in work.glob("*.txt")} == {
        "mine.txt": "before", "out.txt": "before", "users.txt": "the user's, while it ran",
        "late.txt": "the user's, after it"}


async def test_what_changed_between_two_commands_is_nobodys(outlived):
    work = outlived.folder
    (work / "out.txt").write_text("the command's")
    await asyncio.sleep(0.05)
    await checkpoints.note_command(RUN, work, outlived.started, time.time(), "make > out.txt")
    await asyncio.sleep(0.05)
    (work / "late.txt").write_text("the user's, while only a reader ran")
    await outlived.ends("cat out.txt")
    assert groups() == {"mine.txt": "certain", "out.txt": "certain"}


async def test_the_users_edit_of_a_file_the_turn_wrote_is_never_undone_unasked(outlived):
    """The turn's own claim is about the version it left, and a server can run for days."""
    mine = outlived.folder / "mine.txt"
    mine.write_text("the user's own words")
    await asyncio.sleep(0.05)
    await outlived.ends("npm run dev")
    assert groups() == {"mine.txt": "changed"}
    out = await checkpoints.restore_files(RUN)
    assert mine.read_text() == "the user's own words" and out["runs"][0]["left"] == ["mine.txt"]
    await checkpoints.restore_files(RUN, add=[(str(outlived.folder), "mine.txt")])
    assert mine.read_text() == "before"


async def test_a_later_turn_is_undone_while_the_command_runs_and_keeps_its_own_writes_as_its_own(outlived):
    work = outlived.folder
    await tool_write(LATER, work, work / "out.txt", "the later turn's")
    await checkpoints.finish(LATER)
    assert "out.txt" in groups(LATER)
    await outlived.ends("make > out.txt")
    assert "out.txt" not in groups()                # the later run says it wrote it
    outlived.running = True
    checkpoints._open.add(RUN)
    await checkpoints.restore_files(LATER)          # a server that never ends holds up nobody else's undo
    assert (work / "out.txt").read_text() == "before"
    with pytest.raises(checkpoints.Refused) as caught:
        await checkpoints.restore_files(RUN)
    assert (caught.value.code, caught.value.runs) == ("commands", [RUN])


@pytest.mark.parametrize(("command", "takes"), [("npm run dev", False), ("npm test && git commit -m x", True)])
async def test_the_repository_is_brought_up_to_date_only_for_a_command_that_runs_git(outlived, command, takes):
    (outlived.folder / ".git" / "HEAD").write_text("somebody's commit\n")
    await outlived.ends(command)
    assert (".git/HEAD" in groups()) is takes


async def test_the_record_of_the_turns_end_is_there_before_the_command_ends(outlived):
    """All there is after a crash."""
    (outlived.folder / "out.txt").write_text("the command's")
    checkpoints._reset_for_tests()
    assert groups() == {"mine.txt": "certain"} and checkpoints.state(RUN, 0)[0] == "kept"
    await checkpoints.restore_files(RUN)
    assert (outlived.folder / "mine.txt").read_text() == "before"
    assert (outlived.folder / "out.txt").read_text() == "the command's"


async def test_the_saved_copy_of_a_run_whose_command_runs_is_never_tidied_away(outlived, monkeypatch):
    monkeypatch.setattr(checkpoints, "KEEP_S", -60)                 # everything is past its days, and over the room
    monkeypatch.setattr(checkpoints, "QUOTA_BYTES", -1)
    checkpoints._last_tidy["at"] = 0
    checkpoints._tidy(LATER)
    assert checkpoints.manifest(RUN) is not None
    (outlived.folder / "out.txt").write_text("the command's")
    await outlived.ends("make > out.txt")
    await checkpoints.restore_files(RUN)
    assert (outlived.folder / "out.txt").read_text() == "before"
    checkpoints._last_tidy["at"] = 0
    checkpoints._tidy(LATER)
    assert checkpoints.manifest(RUN) is None


async def test_the_record_is_never_changed_while_an_undo_moves_files(outlived):
    (outlived.folder / "out.txt").write_text("the command's")
    with checkpoints._restoring:
        ending = asyncio.ensure_future(outlived.ends("make > out.txt"))
        await asyncio.sleep(0.5)
        assert groups() == {"mine.txt": "certain"} and not ending.done()
    await ending
    assert groups()["out.txt"] == "certain"


async def test_the_record_closes_when_the_last_command_ended(outlived):
    (outlived.folder / "out.txt").write_text("the command's")
    await checkpoints.note_command(RUN, outlived.folder, outlived.started, time.time(), "make > out.txt")
    await checkpoints.commands_ended(RUN)
    assert RUN in checkpoints._open and "out.txt" not in groups()
    await outlived.ends("true")
    assert RUN not in checkpoints._open and groups()["out.txt"] == "certain"
    assert RUN not in checkpoints._versions and RUN not in checkpoints._locks
