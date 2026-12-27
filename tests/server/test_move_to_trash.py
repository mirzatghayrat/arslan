"""Spec 8.9: the delete tool. What it moves lands in the Trash (a scratch home's, here), each item has its own answer and
its own row, undo and the progress page read those rows, and erasing a run's details takes them. What may move at all is
`judge()`'s: test_move_to_trash_judge.py."""
import asyncio
import os
import shutil
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select

from server import config
from server.api import runs as runs_api
from server.db import session as db_session
from server.db.models import Run, RunStep, TrashedItem
from server.orchestrator import answer_rules, command_gate
from server.registry import tool_defs
from server.registry.executors import EXECUTORS
from server.services import (
    checkpoints,
    command_sandbox,
    delete_to_trash,
    execution_context,
    move_to_trash,
    permissions,
    progress_page,
    run_redact,
    settings_service,
    sub_sessions,
)
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_movers_once_1161 import images  # noqa: F401 — scratch disk images

SECRET = "MODE=made-up\n"
TOOL = next(tool for tool in tool_defs.TOOLS if tool.name == "move_to_trash")


@pytest.fixture
def home(tmp_path):
    return tmp_path.resolve() / "home"


@pytest.fixture(autouse=True)
def top(ws, home, tmp_path, monkeypatch):  # noqa: F811
    """The work folder, below a scratch home's Trash; a move anywhere else fails the test before it happens."""
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: home)
    (home / ".Trash").mkdir()
    data = tmp_path.resolve() / "data"
    data.mkdir()
    monkeypatch.setattr(config, "data_dir", lambda: data)
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", ())
    real = delete_to_trash.trash_folder

    def scratch_only(path):
        trash = real(path)
        assert trash.is_relative_to(tmp_path.resolve()), trash
        return trash
    monkeypatch.setattr(delete_to_trash, "trash_folder", scratch_only)
    checkpoints._reset_for_tests()
    yield ws
    checkpoints._reset_for_tests()


async def _run(**kw) -> int:
    async with db_session.AsyncSessionLocal() as db:
        run = Run(conversation_id=kw.pop("conversation_id", "c1"), user_message="x", status="recording", **kw)
        db.add(run)
        await db.commit()
        return run.id


async def _call(run_id, *paths, why="They are old.") -> dict:
    with execution_context.bind_run(run_id):
        return await EXECUTORS["move_to_trash"].execute({"paths": [str(p) for p in paths], "why": why})


async def _ended(run_id) -> None:
    await checkpoints.finish(run_id)
    async with db_session.AsyncSessionLocal() as db:
        (await db.get(Run, run_id)).status = "done"
        await db.commit()


async def _rows(run_id=None) -> list[TrashedItem]:
    async with db_session.AsyncSessionLocal() as db:
        found = select(TrashedItem).order_by(TrashedItem.id)
        return list((await db.execute(found if run_id is None else found.where(TrashedItem.run_id == run_id))).scalars())


async def _checkpoint(run_id) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        return await runs_api.run_checkpoint(run_id, False, db)


async def _state(run_id) -> tuple[str, dict]:
    async with db_session.AsyncSessionLocal() as db:
        run = await db.get(Run, run_id)
    return checkpoints.state(run_id, checkpoints.not_before(run))


async def _task(run_id) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        return await progress_page.detail(db, run_id)


async def _undo(run_id) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        out = await runs_api.restore_run_checkpoint(run_id, runs_api.CheckpointRestoreIn(what="files"), db)
    return out["runs"][0]


# ── the move ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_file_and_a_folder_go_to_the_trash_and_the_answer_names_both_places(top, home):
    out = await _call(await _run(), "notes.md", top / "sub")
    assert out["ok"] and out["moved"] == 2
    work = top.resolve()
    assert [(i["path"], i["result"], i["trash"]) for i in out["items"]] == [
        (str(work / "notes.md"), "moved", "~/.Trash/notes.md"), (str(work / "sub"), "moved", "~/.Trash/sub")]
    assert not (top / "notes.md").exists() and not (top / "sub").exists()
    assert (home / ".Trash" / "notes.md").read_text() == "hello world\nsecond line\n"
    assert (home / ".Trash" / "sub" / "code.py").exists()
    assert "Emptying the Trash" in out["note"] and "their step" in out["note"]


async def test_a_name_taken_in_the_trash_is_never_replaced(top, home):
    (home / ".Trash" / "notes.md").write_text("an older one")
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["trash"] == "~/.Trash/notes 2.md"
    assert (home / ".Trash" / "notes.md").read_text() == "an older one"


@pytest.mark.parametrize("name", ["é" * 125 + ".txt", "." + "a" * 254, "a." + "b" * 253])
async def test_a_name_at_the_disks_limit_still_finds_a_free_one(top, home, name):
    """255 bytes and already taken in the Trash: the number needs room."""
    for folder in (top, home / ".Trash"):
        (folder / name).write_text(str(folder))
    out = await _call(await _run(), name)
    assert out["ok"], out
    assert (home / ".Trash" / name).read_text() == str(home / ".Trash")
    assert len(list((home / ".Trash").iterdir())) == 2


async def test_a_link_goes_and_what_it_points_at_stays(top, home):
    (home / "kept.txt").write_text("kept")
    (top / "link").symlink_to(home / "kept.txt")
    assert (await _call(await _run(), "link"))["ok"]
    assert (home / ".Trash" / "link").is_symlink() and (home / "kept.txt").read_text() == "kept"


async def test_one_answer_per_item_and_the_rest_isnt_to_be_deleted_another_way(top, home):
    (home / "Downloads").mkdir()
    (home / "Downloads" / "old.zip").write_text("x")
    out = await _call(await _run(), "notes.md", home / "Downloads" / "old.zip", "gone.txt", "sub/code.py", "sub")
    assert [i["result"] for i in out["items"]] == ["moved", "not moved", "not moved",
                                                   f"went with {top.resolve() / 'sub'}", "moved"]
    assert out["ok"] is False and out["moved"] == 2 and out["error"].startswith("2 of 5")
    assert "outside the working folder" in out["items"][1]["why"] and out["items"][1]["path"] == "~/Downloads/old.zip"
    assert "isn't there" in out["items"][2]["why"]
    assert (home / "Downloads" / "old.zip").exists()
    assert "rm, mv or a script" in out["note"]


async def test_nothing_moves_outside_the_work_folder_and_no_folder_is_saved_for_it(top, home):
    (home / "a.txt").write_text("x")
    run_id = await _run()
    assert (await _call(run_id, home / "a.txt"))["moved"] == 0
    assert (home / "a.txt").exists() and checkpoints.manifest(run_id) is None and await _rows() == []


async def test_an_item_swapped_after_it_was_judged_is_left(top, home, monkeypatch):
    real = delete_to_trash._open_held
    calls = []

    def swap(folder):
        calls.append(folder)
        if len(calls) == 2:                      # judged once; now the move opens its folder
            (top / "notes.md").rename(top / "mine.md")
            (top / "notes.md").write_text("another file")
        return real(folder)
    monkeypatch.setattr(delete_to_trash, "_open_held", swap)
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["result"] == "not moved" and "isn't the item that was checked" in out["items"][0]["why"]
    assert (top / "notes.md").read_text() == "another file" and not list((home / ".Trash").iterdir())


async def test_one_that_fails_doesnt_stop_the_others(top, monkeypatch):
    real = delete_to_trash.into_trash

    def busy(folder, name, *args, **kw):
        if name == "notes.md":
            raise OSError(16, "Resource busy", name)
        return real(folder, name, *args, **kw)
    monkeypatch.setattr(delete_to_trash, "into_trash", busy)
    out = await _call(await _run(), "notes.md", "sub")
    assert [(i["result"], i.get("why")) for i in out["items"]] == [("not moved", "Resource busy"), ("moved", None)]
    assert [Path(row.path).name for row in await _rows()] == ["sub"]             # the other one's is taken away again


async def test_a_move_that_cant_be_confirmed_says_so_and_so_does_its_row(top, home, monkeypatch):
    def swapped(folder, name, *args, **kw):
        (top / "notes.md").rename(top / "mine.md")
        (home / ".Trash" / name).write_text("another file")
        raise delete_to_trash.Unconfirmed(name, home / ".Trash" / name)
    monkeypatch.setattr(delete_to_trash, "into_trash", swapped)
    run_id = await _run()
    out = await _call(run_id, "notes.md")
    assert out["ok"] is False and out["moved"] == 0
    assert out["error"] == "for 1 of 1 items it isn't certain yet" and "rm, mv or a script" in out["note"]
    assert out["items"][0]["result"] == "unconfirmed" and out["items"][0]["trash"] == "~/.Trash/notes.md"
    (row,) = await _rows(run_id)
    assert row.confirmed is False
    assert (await _checkpoint(run_id))["to_trash"][0]["in_trash"] == "unknown"


async def test_over_two_hundred_nothing_moves(top, home):
    names = [f"{n}.txt" for n in range(201)]
    for name in names:
        (top / name).write_text("x")
    out = await _call(await _run(), *names)
    assert out["ok"] is False and "at most 200" in out["error"] and "folder" in out["error"]
    assert not list((home / ".Trash").iterdir())
    assert (await _call(await _run(), *names[1:]))["moved"] == 200


async def test_a_refused_item_says_it_went_with_its_folder_only_when_that_moved(top, home, monkeypatch):
    refuses = move_to_trash._Places.refusal
    monkeypatch.setattr(move_to_trash._Places, "refusal", lambda self, path, *args: (
        "made up" if path.name == "code.py" else refuses(self, path, *args)))
    real = delete_to_trash.into_trash

    def busy(*args, **kw):
        raise OSError(16, "Resource busy")
    monkeypatch.setattr(delete_to_trash, "into_trash", busy)
    out = await _call(await _run(), "sub", "sub/code.py")
    assert [(i["result"], i.get("why")) for i in out["items"]] == [("not moved", "Resource busy"), ("not moved", "made up")]
    monkeypatch.setattr(delete_to_trash, "into_trash", real)
    out = await _call(await _run(), "sub", "sub/code.py")
    assert [i["result"] for i in out["items"]] == ["moved", f"went with {top.resolve() / 'sub'}"] and out["ok"]
    assert (home / ".Trash" / "sub" / "code.py").exists()


async def test_what_other_programs_run_later_stays_without_the_card_and_the_rest_goes(top, home):
    (top / ".git" / "hooks").mkdir(parents=True)
    out = await _call(await _run(), ".git", "notes.md")
    assert [i["result"] for i in out["items"]] == ["not moved", "moved"] and (top / ".git" / "hooks").is_dir()
    assert "other programs run" in out["items"][0]["why"] and "card" in out["items"][0]["why"]


async def test_an_item_that_comes_to_need_the_card_after_it_was_judged_doesnt_say_nobody_was_there(top, home, monkeypatch):
    real = checkpoints.ensure

    async def meanwhile(*args, **kw):
        (top / "sub" / ".git").mkdir()
        return await real(*args, **kw)
    monkeypatch.setattr(checkpoints, "ensure", meanwhile)
    out = await _call(await _run(), "sub")
    assert out["items"][0]["result"] == "not moved" and "had none for it" in out["items"][0]["why"]
    assert "nobody" not in out["items"][0]["why"]


async def test_a_folder_that_doesnt_answer_gets_a_plain_answer_in_time(top, monkeypatch):
    monkeypatch.setattr(move_to_trash, "JUDGE_S", 0.05)
    answers = threading.Event()
    monkeypatch.setattr(move_to_trash, "_Places", lambda work: answers.wait(60))
    started = time.monotonic()
    try:
        out = await _call(await _run(), "notes.md")
        assert time.monotonic() - started < 15               # the shipped JUDGE_S: 20 s
    finally:
        answers.set()
    assert out["ok"] is False and "didn't answer" in out["error"] and (top / "notes.md").exists()


async def test_when_the_time_runs_out_in_a_move_the_answer_still_says_what_moved(top, home, monkeypatch):
    real, again, answers = delete_to_trash.into_trash, move_to_trash._again, threading.Event()

    def slow(folder, name, *args, **kw):
        if name == "sub":
            answers.wait(60)
        return real(folder, name, *args, **kw)

    def out_of_time(item, shown, work, started, count):
        if item.path.name == "sub":                        # its move is the one the time runs out in, however long the first took
            monkeypatch.setattr(move_to_trash, "STOP_AFTER_S", 0)
            monkeypatch.setattr(move_to_trash, "ANSWER_AFTER_S", time.monotonic() - started + 0.4)
        return again(item, shown, work, started, count)
    monkeypatch.setattr(delete_to_trash, "into_trash", slow)
    monkeypatch.setattr(move_to_trash, "_again", out_of_time)
    run_id = await _run()
    await checkpoints.ensure(run_id, [top])
    (top / "last.txt").write_text("x")
    out = await _call(run_id, "notes.md", "sub", "last.txt")
    assert [i["result"] for i in out["items"]] == ["moved", "unconfirmed", "not tried"] and out["moved"] == 1
    assert "may still go to the Trash" in out["items"][1]["why"]
    assert out["ok"] is False and out["error"] == ("1 of 3 items did not go to the Trash as asked; for 1 of 3 items it "
                                                   "isn't certain yet")
    assert "rm, mv or a script" in out["note"]
    answers.set()                                                        # it ends on its own, and its row with it
    until = time.monotonic() + 30
    while not all(row.confirmed for row in await _rows()) and time.monotonic() < until:
        await asyncio.sleep(0.02)
    assert [(Path(row.path).name, row.confirmed) for row in await _rows()] == [("notes.md", True), ("sub", True)]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
@pytest.mark.parametrize("fs, trashes", [("ExFAT", True), ("HFS+", False)])
async def test_on_a_disk_with_no_trash_to_use_nothing_moves_and_nothing_says_it_did(images, fs, trashes):  # noqa: F811
    """A disk whose rename could replace an item, and one with no Trash: the item stays and no answer names a place in one."""
    disk = images(fs, "NOTRASH")
    (disk / "work").mkdir()
    (disk / "work" / "a.txt").write_text("x")
    if trashes:
        (disk / ".Trashes").mkdir()
    with execution_context.bind_run(await _run()):
        out = await move_to_trash.run(["a.txt"], disk / "work")
    (item,) = out["items"]
    assert item["result"] == "not moved" and "trash" not in item and out["moved"] == 0 and "undo" not in item
    assert (disk / "work" / "a.txt").exists() and await _rows() == []


async def test_past_its_time_the_rest_isnt_tried(top, home, monkeypatch):
    monkeypatch.setattr(move_to_trash, "STOP_AFTER_S", -1)
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["result"] == "not tried" and out["ok"] is False and (top / "notes.md").exists()


async def test_a_call_stopped_in_the_middle_still_writes_down_what_moved(top, home, monkeypatch):
    real, moving = delete_to_trash.into_trash, asyncio.Event()
    loop = asyncio.get_running_loop()

    def slow(*args, **kw):
        loop.call_soon_threadsafe(moving.set)
        time.sleep(0.2)
        return real(*args, **kw)
    monkeypatch.setattr(delete_to_trash, "into_trash", slow)
    run_id = await _run()
    call = asyncio.ensure_future(_call(run_id, "notes.md", "sub"))
    await moving.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    for _ in range(100):
        if any(row.confirmed for row in await _rows(run_id)):
            break
        await asyncio.sleep(0.02)
    assert [(Path(row.path).name, row.confirmed) for row in await _rows(run_id)] == [("notes.md", True)] and (top / "sub").exists()


class _Crash(BaseException):
    """Arslan ends here: nothing after it runs."""


async def test_a_crash_right_after_the_move_leaves_a_row_that_says_where_it_is(top, home, monkeypatch):
    """The row is there before the item goes, with the very place it takes, so none lies in the Trash unknown."""
    (home / ".Trash" / "notes.md").write_text("an older one")
    real = delete_to_trash.into_trash

    def crash(*args, **kw):
        real(*args, **kw)
        raise _Crash
    monkeypatch.setattr(delete_to_trash, "into_trash", crash)
    run_id = await _run()
    with pytest.raises(_Crash):
        await _call(run_id, "notes.md")
    assert not (top / "notes.md").exists()
    (row,) = await _rows(run_id)
    assert (row.confirmed, row.trash_path) == (False, str(home / ".Trash" / "notes 2.md"))
    (shown,) = (await _checkpoint(run_id))["to_trash"]
    assert (shown["trash"], shown["in_trash"]) == (row.trash_path, "there")


async def test_a_crash_right_before_the_move_shows_nothing_as_moved(top, home, monkeypatch):
    def crash(*_args, **_kw):
        raise _Crash
    monkeypatch.setattr(delete_to_trash, "into_trash", crash)
    run_id = await _run()
    with pytest.raises(_Crash):
        await _call(run_id, "notes.md")
    assert (top / "notes.md").exists() and len(await _rows(run_id)) == 1
    assert (await _checkpoint(run_id))["to_trash"] == []


async def test_a_place_taken_just_before_the_move_is_planned_again(top, home, monkeypatch):
    real, taken = delete_to_trash.into_trash, []

    def late(folder, name, *args, **kw):
        if not taken:
            taken.append((home / ".Trash" / name).write_text("someone else's"))
        return real(folder, name, *args, **kw)
    monkeypatch.setattr(delete_to_trash, "into_trash", late)
    run_id = await _run()
    out = await _call(run_id, "notes.md")
    assert out["items"][0]["trash"] == "~/.Trash/notes 2.md"
    assert [(row.trash_path, row.confirmed) for row in await _rows(run_id)] == [(str(home / ".Trash" / "notes 2.md"), True)]
    assert (home / ".Trash" / "notes.md").read_text() == "someone else's"


async def test_what_cant_be_written_down_isnt_moved(top, home, monkeypatch):
    async def full(*_args):
        raise sqlite3.OperationalError("disk is full")
    monkeypatch.setattr(move_to_trash, "_planned", full)
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["result"] == "not moved" and "write down" in out["items"][0]["why"]
    assert (top / "notes.md").exists() and not list((home / ".Trash").iterdir())


async def test_what_moved_is_answered_even_when_nothing_after_it_can_be_written(top, home, monkeypatch):
    async def full(*_args):
        raise sqlite3.OperationalError("disk is full")
    monkeypatch.setattr(checkpoints, "note_trashed", full)
    run_id = await _run()
    assert (await _call(run_id, "notes.md"))["items"][0]["trash"] == "~/.Trash/notes.md"
    assert (await _checkpoint(run_id))["to_trash"][0]["in_trash"] == "there"


async def test_a_move_erased_while_it_runs_writes_no_row_again(top, home, monkeypatch):
    """The user erases the run's details between the row and its confirmation."""
    real, loop = move_to_trash._move, asyncio.get_running_loop()
    run_id = await _run()

    async def erase():
        async with db_session.AsyncSessionLocal() as db:
            await move_to_trash.forget(db, [run_id])
            await db.commit()

    def erased(item, place):
        asyncio.run_coroutine_threadsafe(erase(), loop).result(10)
        return real(item, place)
    monkeypatch.setattr(move_to_trash, "_move", erased)
    assert (await _call(run_id, "notes.md"))["ok"] and await _rows() == []


# ── the record, undo and the progress page ───────────────────────────────────────────────────────────────────────────

async def test_the_row_and_whether_it_is_still_in_the_trash(top, home):
    run_id = await _run()
    await _call(run_id, "notes.md", "sub")
    first, second = await _rows(run_id)
    moved = home / ".Trash" / "notes.md"
    assert (first.path, first.trash_path, first.inode) == (
        str(top.resolve() / "notes.md"), str(moved), str(os.lstat(moved).st_ino))
    assert (first.is_folder, first.confirmed, first.copy, second.is_folder) == (False, True, "whole", True)
    assert abs(datetime.utcnow() - first.moved_at) < timedelta(minutes=1)
    assert [r["in_trash"] for r in (await _checkpoint(run_id))["to_trash"]] == ["there", "there"]      # while it runs too
    await _ended(run_id)
    (home / "another").write_text("another item under its name")                 # made first: an inode is used again
    os.replace(home / "another", moved)
    os.rename(home / ".Trash" / "sub", home / "sub")                             # dragged back out
    assert [r["in_trash"] for r in (await _checkpoint(run_id))["to_trash"]] == ["gone", "gone"]


async def test_a_trash_on_a_disk_that_isnt_connected_is_unknown(top, home):
    run_id = await _run()
    await _call(run_id, "notes.md")
    os.rename(home / ".Trash", home / "unplugged")
    assert (await _checkpoint(run_id))["to_trash"][0]["in_trash"] == "unknown"


async def test_undo_brings_a_file_and_a_folder_back_without_a_tick(top, home):
    (top / "sub" / "empty").mkdir()
    (top / "bare").mkdir()
    run_id = await _run()
    out = await _call(run_id, "notes.md", "sub", "bare")
    assert all("undo" not in item for item in out["items"])
    await asyncio.sleep(0.05)
    (top / "other.txt").write_text("the folder changed later")          # so no time window can tell who deleted it
    await _ended(run_id)
    box = await _checkpoint(run_id)
    assert {row["path"] for row in box["listed"]["certain"]} == {"notes.md", "sub/code.py"}
    assert [row["undo"] for row in box["to_trash"]] == ["whole", "whole", "whole"]
    done = await _undo(run_id)
    assert sorted(done["restored"]) == ["notes.md", "sub/code.py"] and [r["undo"] for r in done["to_trash"]] == ["whole"] * 3
    assert (top / "notes.md").read_text().startswith("hello") and (top / "sub" / "code.py").exists()
    assert (top / "sub" / "empty").is_dir() and (top / "bare").is_dir()
    assert (home / ".Trash" / "notes.md").exists()                      # Arslan takes nothing out of the Trash


async def test_a_run_that_only_deleted_and_has_no_copy_left_is_expired_not_empty(top):
    run_id = await _run()
    async with db_session.AsyncSessionLocal() as db:
        db.add(RunStep(run_id=run_id, seq=0, kind="tool_call", ref={"tool": "move_to_trash", "ok": True}, detail={},
                       started_at=datetime.utcnow()))
        await db.commit()
    await _call(run_id, "notes.md")
    await _ended(run_id)
    assert (await _state(run_id))[0] == "kept"
    shutil.rmtree(checkpoints.root_dir() / str(run_id))
    assert (await _task(run_id))["undo"][0]["state"] == "expired"


async def test_the_undo_box_shows_a_later_turns_items_too_since_that_one_is_undone_first(top, home):
    first = await _run()
    await _call(first, "notes.md")
    await _ended(first)
    (top / ".env").write_text(SECRET)
    second = await _run()
    await _call(second, ".env")
    await _ended(second)
    box = await _checkpoint(first)
    assert box["later"] == [second]
    assert [(Path(row["path"]).name, row["undo"]) for row in box["to_trash"]] == [("notes.md", "whole"), (".env", "none")]


@pytest.mark.parametrize("name", [".env", "credentials", "server.key"])
async def test_a_file_that_was_never_copied_is_in_the_trash_and_undo_says_where(top, home, name):
    """The owner's case: `rm` on a file no copy is kept of loses it; the tool doesn't, and what can't come back by undo
    is said by the answer, the undo box and the undo itself, with its place."""
    (top / name).write_text(SECRET)
    run_id = await _run()
    out = await _call(run_id, name)
    assert out["ok"] and out["items"][0]["undo"] == "can't bring it back; it is in the Trash"
    assert (home / ".Trash" / name).read_text() == SECRET
    (row,) = await _rows(run_id)
    assert (row.copy, row.confirmed, row.trash_path) == ("none", True, str(home / ".Trash" / name))
    await _ended(run_id)
    said = {"path": str(top.resolve() / name), "trash": str(home / ".Trash" / name), "undo": "none", "in_trash": "there"}
    box = await _checkpoint(run_id)
    assert said.items() <= box["to_trash"][0].items()
    assert [one["path"] for one in box["unsaved"]["secret"]] == [name] and box["listed"]["certain"] == []
    done = await _undo(run_id)
    assert name in done["not_saved"] and said.items() <= done["to_trash"][0].items()
    assert not (top / name).exists() and (home / ".Trash" / name).read_text() == SECRET


async def test_a_folder_undo_brings_back_only_in_part(top, home):
    (top / "app" / "node_modules").mkdir(parents=True)
    (top / "app" / "main.js").write_text("x")
    (top / "app" / "node_modules" / "dep.js").write_text("x")
    (top / "conf").mkdir()
    (top / "conf" / ".env").write_text(SECRET)
    (top / "links").mkdir()
    (top / "links" / "l").symlink_to(top / "app")
    run_id = await _run()
    out = await _call(run_id, "app", "conf", "links")
    assert ["only part" in item["undo"] for item in out["items"]] == [True] * 3
    await _ended(run_id)
    done = await _undo(run_id)
    assert [row["undo"] for row in done["to_trash"]] == ["part"] * 3
    assert (top / "app" / "main.js").exists() and not (top / "app" / "node_modules").exists()


async def test_a_file_changed_since_it_was_saved_comes_back_as_an_earlier_version(top, home):
    """Undo has the version from the turn's start; the newest is in the Trash, and nothing calls the old one whole."""
    run_id = await _run()
    await checkpoints.ensure(run_id, [top])
    (top / "notes.md").write_text("the newest")
    (top / "sub" / "code.py").write_text("the newest")
    out = await _call(run_id, "notes.md", "sub")
    assert ["earlier version" in item["undo"] and "newest is in the Trash" in item["undo"] for item in out["items"]] == [True] * 2
    await _ended(run_id)
    done = await _undo(run_id)
    assert [row["undo"] for row in done["to_trash"]] == ["older", "older"]
    assert (top / "notes.md").read_text().startswith("hello world")
    assert (home / ".Trash" / "notes.md").read_text() == "the newest"


async def test_a_file_of_the_same_size_and_another_date_is_an_earlier_version_too(top, home):
    run_id = await _run()
    await checkpoints.ensure(run_id, [top])
    was = os.stat(top / "notes.md")
    (top / "notes.md").write_text("x" * was.st_size)
    os.utime(top / "notes.md", ns=(was.st_atime_ns, was.st_mtime_ns + 10 ** 9))
    out = await _call(run_id, "notes.md")
    assert "earlier version" in out["items"][0]["undo"]


async def test_a_repository_comes_back_only_on_the_users_tick(top, home, monkeypatch):
    """As for every other way a `.git` goes: it goes back whole, so it is always the user's own tick."""
    monkeypatch.setattr(command_sandbox.KeptFromCommands, "has", lambda *args: False)      # its card isn't there yet
    (top / ".git" / "refs" / "heads" / "build").mkdir(parents=True)
    (top / ".git" / "HEAD").write_text("ref: refs/heads/main")
    (top / ".git" / "refs" / "heads" / "build" / "x").write_text("a branch in a folder named build")
    run_id = await _run()
    assert "undo" not in (await _call(run_id, ".git"))["items"][0]
    await _ended(run_id)
    box = await _checkpoint(run_id)
    assert box["listed"]["certain"] == [] and [row["path"] for row in box["listed"]["changed"]] == [".git"]
    await checkpoints.restore_files(run_id, add=[(str(top), ".git")])
    assert (top / ".git" / "refs" / "heads" / "build" / "x").exists()


async def test_what_has_no_copy_at_all(top, home):
    """A folder a save leaves out, and a file the turn itself made after the save."""
    (top / "node_modules").mkdir()
    (top / "node_modules" / "dep.js").write_text("x")
    run_id = await _run()
    await checkpoints.ensure(run_id, [top])
    (top / "made.txt").write_text("by this turn")
    out = await _call(run_id, "node_modules", "made.txt")
    assert ["can't bring it back" in item["undo"] for item in out["items"]] == [True, True]
    await _ended(run_id)
    assert (await _state(run_id))[0] == "none"                          # nothing undo could take back
    assert [row["undo"] for row in (await _checkpoint(run_id))["to_trash"]] == ["none", "none"]
    assert (home / ".Trash" / "node_modules" / "dep.js").exists()


async def test_where_the_folder_couldnt_be_saved_the_rows_say_undo_has_nothing(top, home, monkeypatch):
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 0)
    run_id = await _run()
    out = await _call(run_id, "notes.md")
    assert out["ok"] and "can't bring it back" in out["items"][0]["undo"]
    await _ended(run_id)
    assert (await _state(run_id))[0] == "not_saved" and (await _checkpoint(run_id))["to_trash"][0]["undo"] == "none"


async def test_once_the_saved_copy_is_gone_the_rows_say_undo_has_nothing(top, home):
    run_id = await _run()
    await _call(run_id, "notes.md")
    await _ended(run_id)
    assert (await _checkpoint(run_id))["to_trash"][0]["undo"] == "whole"
    checkpoints.shutil.rmtree(checkpoints._run_dir(run_id))
    (row,) = (await _checkpoint(run_id))["to_trash"]
    assert (row["undo"], row["in_trash"]) == ("none", "there")


async def test_a_deleted_file_made_again_isnt_called_the_tools(top, home):
    run_id = await _run()
    await _call(run_id, "notes.md")
    (top / "notes.md").write_text("written by someone else")
    await _ended(run_id)
    assert [row["by"] for row in (await _state(run_id))[1]["paths"]] == ["changed"]


# ── erased with the run's details ────────────────────────────────────────────────────────────────────────────────────

async def _three_runs() -> tuple[int, int, int]:
    old = await _run(created_at=datetime.utcnow() - timedelta(days=40))
    other = await _run(conversation_id="c2")
    mine = await _run()
    async with db_session.AsyncSessionLocal() as db:
        (await db.get(Run, old)).status = "done"
        db.add_all([TrashedItem(run_id=run_id, path=f"/made-up/{run_id}", trash_path="/made-up/.Trash/x", inode="1",
                                is_folder=False, confirmed=True, copy="none") for run_id in (old, other, mine)])
        await db.commit()
    return old, other, mine


async def _runs_with_rows() -> set[int]:
    return {row.run_id for row in await _rows()}


async def test_erasing_one_runs_details_takes_its_rows_and_only_them(top):
    old, other, mine = await _three_runs()
    await run_redact.redact_run(mine)
    assert await _runs_with_rows() == {old, other}
    assert (await _checkpoint(mine))["to_trash"] == []


async def test_erasing_every_runs_details_takes_every_row(top):
    await _three_runs()
    await run_redact.redact_all()
    assert await _rows() == []


async def test_the_retention_sweep_takes_the_old_runs_rows(top):
    old, other, mine = await _three_runs()
    await run_redact.sweep(30)
    assert await _runs_with_rows() == {other, mine}


async def test_a_run_erased_while_it_goes_on_still_moves_items_and_their_rows_go_when_it_ends(top, home):
    run_id = await _run()
    await _call(run_id, "notes.md")
    await run_redact.redact_run(run_id)
    assert await _rows() == []
    assert (await _call(run_id, "sub"))["ok"] and (home / ".Trash" / "sub").exists() and len(await _rows()) == 1
    await _ended(run_id)
    await run_redact.ended(run_id)
    assert await _rows() == []


async def test_a_run_that_is_over_and_erased_moves_nothing_more(top):
    """A stopped call still settles the item it was at. Nothing goes to the Trash without a row, and none may be written."""
    run_id = await _run()
    await _ended(run_id)
    await run_redact.redact_run(run_id)
    out = await _call(run_id, "notes.md")
    assert out["items"][0]["result"] == "not moved" and (top / "notes.md").exists() and await _rows() == []


async def test_an_item_whose_row_is_erased_while_it_looks_for_a_free_name_stays(top, home, monkeypatch):
    real = delete_to_trash.into_trash
    (home / ".Trash" / "notes.md").write_text("an older one")

    def erased_meanwhile(*args, **kw):
        with sqlite3.connect(top.parent / "ft.db") as db:
            db.execute("DELETE FROM trashed_items")
        db.close()
        return real(*args, **kw)
    monkeypatch.setattr(delete_to_trash, "into_trash", erased_meanwhile)
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["result"] == "not moved" and (top / "notes.md").exists() and await _rows() == []


async def test_whether_a_row_may_be_written_is_asked_with_the_database_held(top, tmp_path, monkeypatch):
    """An erase or a delete that comes between the question and the commit would miss the row."""
    asked = []

    def deleted(*_args):
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            sqlite3.connect(tmp_path / "ft.db", timeout=0).execute("BEGIN IMMEDIATE")
        asked.append(1)
        return False
    monkeypatch.setattr(sub_sessions, "is_deleted", deleted)
    assert (await _call(await _run(), "notes.md"))["ok"] and asked


async def test_deleting_a_conversation_takes_its_runs_rows_and_leaves_the_runs(top):
    from server.api.conversations import delete_conversation
    old, other, mine = await _three_runs()
    async with db_session.AsyncSessionLocal() as db:
        await delete_conversation("c1", db=db)
    assert await _runs_with_rows() == {other}
    async with db_session.AsyncSessionLocal() as db:
        assert await db.get(Run, mine) is not None


async def test_once_its_conversation_is_deleted_a_run_moves_nothing_more(top, monkeypatch):
    """No row may be written for it any more, and nothing goes to the Trash without one."""
    monkeypatch.setattr(sub_sessions, "_deleted", {"c1"})
    out = await _call(await _run(), "notes.md")
    assert out["items"][0]["result"] == "not moved" and (top / "notes.md").exists() and await _rows() == []


# ── who is offered it, and where it works ────────────────────────────────────────────────────────────────────────────

def _offer(**kw):
    from server.registry.tool import Offer
    return Offer(**{**dict(in_task=True, in_job=False, can_ask=True, browser=False, mac=True, hands=False,
                           scheduled=False, skills="", in_project=False, default_read=True, workspace=True,
                           own_folder=True, lan=False, ssh=False, enrolled=False, folders_open=True,
                           nobody_to_ask=False, fire=False, shell=True, bottom_layer=False), **kw})


def test_offered_where_rm_runs_and_never_to_the_heartbeat_or_a_sub_session():
    assert TOOL.offered(_offer()) and TOOL.offered(_offer(nobody_to_ask=True, fire=True))
    assert not TOOL.offered(_offer(nobody_to_ask=True)) and not TOOL.offered(_offer(workspace=False))
    assert "move_to_trash" not in sub_sessions.TOOLS


async def test_a_schedules_own_fire_deletes_in_arslans_folder_as_its_rm_does(top, home, monkeypatch):
    own = home / "Arslan"
    own.mkdir()
    (own / "report.txt").write_text("x")
    monkeypatch.setattr(settings_service, "default_workspace", lambda: own)
    monkeypatch.setattr(permissions, "current_asker", lambda: None)
    token = command_gate._FIRE.set("scheduled-1")
    try:
        out = await _call(await _run(), "report.txt", top / "notes.md")
    finally:
        command_gate._FIRE.reset(token)
    assert [i["result"] for i in out["items"]] == ["moved", "not moved"]
    assert not (own / "report.txt").exists() and (top / "notes.md").exists()


# ── what the model is told ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("prompt", ["the long one", "the short one"])
def test_each_prompt_says_to_delete_with_the_tool_and_not_rm(prompt):
    from server.orchestrator import arslan
    model = "claude-fable-5-2" if prompt == "the short one" else "claude-opus-5-5"
    system, short = answer_rules.for_model(arslan._build_answer_system(), model)
    assert short is (prompt == "the short one")
    (said,) = [line for line in system.replace(". ", ".\n").splitlines() if "move_to_trash" in line]
    assert said.startswith("To delete, use move_to_trash") and "not rm" in said


def test_the_tools_own_words_say_it_too():
    run_command = next(tool for tool in tool_defs.TOOLS if tool.name == "run_command")
    assert "To delete, use move_to_trash" in run_command.description(_offer())
    assert "not rm" in TOOL.description and "exact paths" in TOOL.description


# ── the table ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_0111_makes_the_table_the_model_describes_once(tmp_path):
    from server.db.migrations import runner
    from server.db.migrations.versions._0111_trashed_items import upgrade_sync
    old, new = (create_engine(f"sqlite:///{tmp_path / name}.db") for name in ("old", "new"))
    TrashedItem.metadata.create_all(new)
    with old.begin() as conn:
        upgrade_sync(conn)                                               # no runs: left alone
        assert inspect(conn).get_table_names() == []
        conn.exec_driver_sql("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        upgrade_sync(conn)
        upgrade_sync(conn)

    def shape(engine):
        look = inspect(engine)
        return ([(c["name"], str(c["type"]), c["nullable"]) for c in look.get_columns("trashed_items")],
                look.get_indexes("trashed_items"),
                [(k["referred_table"], k["options"]) for k in look.get_foreign_keys("trashed_items")])
    assert shape(old) == shape(new)
    assert dict(runner.MIGRATIONS)["0111"] is upgrade_sync
    old.dispose(), new.dispose()
