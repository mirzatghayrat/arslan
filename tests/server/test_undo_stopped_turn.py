"""A stopped turn keeps its record, and the sheet says what the click does. Every file here is made up."""
import asyncio
import threading
import time

import pytest

from server.services import checkpoints
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture
from tests.server.test_undo_by_identity import _edit
from tests.server.test_undo_new_and_renamed import _checkpoints, _paths, _run, _turn, top  # noqa: F401


def _boxes(info: dict) -> list[str]:
    return _paths(info["listed"]["certain"] + info["listed"]["changed"])


async def _undo(run_id: int, **asked) -> list[dict]:
    return (await checkpoints.restore_files(run_id, **asked))["runs"]


# ── A turn that is stopped ────────────────────────────────────────────────────────────────────────

def _slow(monkeypatch, name: str, run_id: int) -> tuple[threading.Event, threading.Event]:
    """`name` of checkpoints, held up for this run in its thread until the second event is set."""
    begun, go, real = threading.Event(), threading.Event(), getattr(checkpoints, name)

    def slow(*args):
        if args[0] == run_id:
            begun.set()
            go.wait(60)
        return real(*args)
    monkeypatch.setattr(checkpoints, name, slow)
    return begun, go


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("stops", [1, 2])
@pytest.mark.parametrize("held", ["_save", "_ensure_sync"])
async def test_stop_loses_no_record(top, monkeypatch, held, stops):  # noqa: F811
    """Stop just after a big command (its note goes on), or while the folder is saved; and Stop again meanwhile."""
    await _edit(1, top, "notes.md", "the model's")
    await checkpoints.finish(1)
    if held == "_save":
        await _edit(2, top, "notes.md", "the model's second")
    begun, go = _slow(monkeypatch, held, 2)
    now = time.time()
    going = asyncio.create_task(
        checkpoints.note_command(2, top, now, now, "mv a.txt b.txt") if held == "_save"
        else checkpoints.ensure(2, [top]))
    await asyncio.to_thread(begun.wait, 60)
    await _stop(going)
    end = asyncio.create_task(checkpoints.finish(2))
    await asyncio.sleep(0.05)
    assert not end.done() and checkpoints.holding(2)                         # it waits, and says so meanwhile
    if stops == 2:
        await _stop(end)
    go.set()
    async with asyncio.timeout(60):
        while checkpoints._going:                                            # a stopped wait leaves nothing to await
            await asyncio.sleep(0.02)
    assert not checkpoints.holding(2) and checkpoints._going == set()
    assert checkpoints.manifest(2)["roots"][0]["finished"] is not None and not checkpoints.summary(2, 0.0)["running"]
    await _undo(1)
    assert (top / "notes.md").read_text() == "the user's notes"


async def test_a_note_that_comes_after_the_end_changes_nothing(top, monkeypatch):  # noqa: F811
    await _edit(1, top, "notes.md", "the model's")
    begun, go = _slow(monkeypatch, "_tidy", 1)
    end = asyncio.create_task(checkpoints.finish(1))
    await asyncio.to_thread(begun.wait, 60)
    record = checkpoints.manifest(1)
    late = asyncio.create_task(checkpoints.note_command(1, top, 1.0, 2.0, "mv a.txt b.txt"))
    await asyncio.sleep(0.05)
    with pytest.raises(checkpoints.Refused) as refused:                       # not "it ended without recording"
        checkpoints._chain(1)
    during = checkpoints.summary(1, 0.0)["running"]
    go.set()
    await asyncio.gather(end, late)
    assert during and refused.value.code == "running"
    assert checkpoints.manifest(1) == record and not checkpoints.holding(1)


async def test_a_turn_that_begins_during_another_ones_note_is_in_both_records(top, monkeypatch):  # noqa: F811
    await _edit(1, top, "notes.md", "the model's")
    begun, go = _slow(monkeypatch, "_save", 1)
    now = time.time()
    note = asyncio.create_task(checkpoints.note_command(1, top, now, now, "mv a.txt b.txt"))
    await asyncio.to_thread(begun.wait, 60)
    await checkpoints.ensure(2, [top])
    go.set()
    await note
    await checkpoints.finish(1)
    await checkpoints.finish(2)
    assert checkpoints.manifest(1)["overlap"] == [2] and checkpoints.manifest(2)["overlap"] == [1]
    assert len(checkpoints.manifest(1)["commands"]) == 1


# ── The sheet says what the click does ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["cp -R dist/. public/ && rm -r dist", "rm -rf public && mv dist public"])
async def test_a_saved_file_under_a_copied_or_moved_folder_waits_for_a_tick(top, line):  # noqa: F811
    (top / "public").mkdir()
    (top / "public" / "app.js").write_text("the older one")
    for name in ("app.js", "new.js"):
        (top / "dist" / name).write_text("the user's app")
    info = await _turn(1, top, line)
    assert _paths(info["listed"]["changed"]) == ["public/app.js"] and info["kept"]["over"][0]["waits"] is True
    assert "public/new.js" in _paths(info["listed"]["new"])
    [out] = await _undo(1, add=[(str(top), "public/app.js")])
    assert (top / "public" / "app.js").read_text() == "the older one" and out["trashed"] == []
    assert (top / "public" / "new.js").read_text() == "the user's app"


@pytest.mark.parametrize("files", [1, checkpoints.TREE_MIN + 5])
async def test_a_file_of_a_turn_at_the_same_time_is_not_said_to_stay(top, files):  # noqa: F811
    await checkpoints.ensure(1, [top])
    await checkpoints.ensure(2, [top])
    (top / "made").mkdir()
    for n in range(files):
        await _edit(2, top, f"made/{n}.txt", "the other turn's")
    await _edit(2, top, "notes.md", "the other turn's")
    await _run(1, top, "echo made > \"$PWD/made/hidden.txt\"")
    await checkpoints.finish(2)
    await checkpoints.finish(1)
    info = checkpoints.summary(1, 0.0)
    said = _paths(info["listed"]["new"] + info["listed"]["changed"])
    assert info["later"] == [2] and said == ["made/hidden.txt"]
    await _undo(1)
    assert [path.name for path in (top / "made").iterdir()] == ["hidden.txt"]
    assert (top / "notes.md").read_text() == "the user's notes"


async def test_what_a_later_turn_only_changed_is_still_listed(top):  # noqa: F811
    """Undoing the later turn brings back what this one left there, so it is said here."""
    (top / "do.sh").write_text("echo made > made.txt; echo changed > notes.md")
    await _turn(1, top, "sh do.sh")
    for name in ("made.txt", "notes.md"):
        await _edit(2, top, name, "the later turn's")
    await checkpoints.finish(2)
    info = checkpoints.summary(1, 0.0)
    assert _paths(info["listed"]["changed"]) == ["notes.md"] and _paths(info["listed"]["new"]) == ["made.txt"]
    await _undo(1)
    assert (top / "made.txt").read_text() == "made\n" and (top / "notes.md").read_text() == "changed\n"


async def test_a_turn_with_only_files_no_undo_takes_away_is_undone(top):  # noqa: F811
    await _turn(1, top, "echo one > one.txt")
    (top / "do.sh").write_text("echo made > made.txt")
    await _edit(2, top, "notes.md", "the model's")
    await _turn(2, top, "sh do.sh")
    [out] = await _undo(2)
    info = checkpoints.summary(2, 0.0)
    assert out["left"] == ["made.txt"] and info["restored_at"] and not info["partly"]
    assert checkpoints.changes(2, 0.0)["undone"] and checkpoints.summary(1, 0.0)["later"] == []


async def test_one_with_an_unticked_change_left_can_still_be_undone(top):  # noqa: F811
    (top / "do.sh").write_text("echo made > made.txt; echo changed > notes.md")
    await _turn(1, top, "sh do.sh")
    await _undo(1)
    info = checkpoints.summary(1, 0.0)
    assert not info["restored_at"] and info["partly"]
    await _undo(1, add=[(str(top), "notes.md")])
    assert (top / "notes.md").read_text() == "the user's notes" and checkpoints.summary(1, 0.0)["restored_at"]
