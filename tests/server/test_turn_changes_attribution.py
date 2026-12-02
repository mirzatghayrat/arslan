# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""v0.1.66 (the user's decision of 2026-12-02): a turn's Changes and its Undo cover what the turn did, not everything
that changed in its folder while it ran (checkpoints.TURN_LABELS).

- `wrote`: write_file/edit_file claimed it. `named`: a command that may write named it and it changed while that
  command ran (ctime), or attach_file sent a file the run made. `made_here`: made where a may-write command ran,
  while it ran. Anything else is `unknown`: never undone unless the user picks it.
- The reported case: a file that existed at the save, changed during the turn by another writer, and that the turn
  only read, listed or attached, is never overwritten by "Undo this turn".
- Undo never destroys the version it replaces: it goes to the Trash first.
- A run recorded before v0.1.66 keeps its old list and undo.
Synthetic folders and names only; the other writer is the test itself writing between the turn's steps.
"""
import time

import pytest

from server.orchestrator import run_trace
from server.services import checkpoints
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, _trash, ws  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("_plenty_of_disk")


@pytest.fixture(autouse=True)
def _short_slack(monkeypatch):
    monkeypatch.setattr(checkpoints, "WINDOW_SLACK_S", 0.05)


def _pause():
    time.sleep(0.12)                    # well outside the test's slack, so a write lands before or after a window


async def _command(run_id, ws, command, during=lambda: None):
    """A command of the run: its window, with what `during` writes inside it."""
    start = time.time()
    _pause()
    during()
    _pause()
    await checkpoints.note_command(run_id, ws, start, time.time(), command)


async def _finish(run_id, attached=()):
    with run_trace.collecting():
        for path in attached:
            run_trace.record(tool="attach_file", args={"path": path}, result={"ok": True}, ok=True, error=None, ms=None)
        await checkpoints.finish(run_id)


def _by(run_id) -> dict:
    return checkpoints.manifest(run_id)["roots"][0]["by"]


async def test_a_file_the_turn_only_read_listed_or_attached_is_never_overwritten(ws):
    """The pinning case: an existing file another writer changes during the turn stays as that writer left it."""
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(1, [ws])
    await _command(1, ws, "ls -la")                              # a listing names nothing
    await _command(1, ws, "cat history.log")                     # only reads it
    _pause()
    (ws / "history.log").write_text("v2 from another program")   # the other writer, between the turn's steps
    _pause()
    await _command(1, ws, "find . -name '*.log'")
    await _finish(1, attached=[str(ws / "history.log")])         # sent, but it existed: not the turn's
    assert _by(1) == {"history.log": "unknown"}
    out = await checkpoints.restore_files(1)                     # "Undo this turn"
    assert (ws / "history.log").read_text() == "v2 from another program" and _trash(ws.parent) == []
    assert out["runs"][0]["left"] == ["history.log"] and out["runs"][0]["restored"] == []


async def test_a_read_only_listing_never_names_what_it_lists_even_inside_its_window(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(2, [ws])
    await _command(2, ws, "ls -la history.log", during=lambda: (ws / "history.log").write_text("v2"))
    await _finish(2)
    assert _by(2) == {"history.log": "unknown"}


async def test_a_may_write_command_that_only_reads_a_file_leaves_it_unknown(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(3, [ws])
    await _command(3, ws, "sed -n p history.log > out.txt",
                   during=lambda: (ws / "out.txt").write_text("copied"))
    _pause()
    (ws / "history.log").write_text("v2")                        # the other writer, after the command
    await _finish(3)
    assert _by(3) == {"history.log": "unknown", "out.txt": "named"}


async def test_a_download_the_command_named_is_the_turns_and_goes_to_the_trash(ws):
    await checkpoints.ensure(4, [ws])
    await _command(4, ws, "curl -o video.mp4 https://example.invalid/v",
                   during=lambda: (ws / "video.mp4").write_bytes(b"movie"))
    await _finish(4)
    assert _by(4) == {"video.mp4": "named"}
    out = await checkpoints.restore_files(4)
    assert not (ws / "video.mp4").exists() and out["runs"][0]["trashed"] == ["video.mp4"]


async def test_a_rename_inside_the_window_names_both_paths(ws):
    (ws / "a.txt").write_text("a")
    await checkpoints.ensure(5, [ws])
    await _command(5, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(5)
    assert _by(5) == {"a.txt": "named", "b.txt": "named"}


async def test_a_new_file_where_a_command_ran_is_made_here_but_not_one_made_outside_its_window(ws):
    await checkpoints.ensure(6, [ws])
    await _command(6, ws, "python3 build.py", during=lambda: (ws / "report.html").write_text("r"))
    _pause()
    (ws / "later.tmp").write_text("someone else's")
    await _finish(6)
    assert _by(6) == {"report.html": "made_here", "later.tmp": "unknown"}


async def test_an_attached_file_the_run_made_is_named(ws):
    await checkpoints.ensure(7, [ws])
    _pause()
    (ws / "summary.pdf").write_bytes(b"pdf")     # made with no command window (a tool), then sent
    await _finish(7, attached=["summary.pdf"])
    assert _by(7) == {"summary.pdf": "named"}


async def test_written_by_a_file_tool_is_certain_and_another_runs_write_is_not_this_turns(ws):
    await checkpoints.ensure(8, [ws], written=ws / "notes.md")
    await checkpoints.ensure(9, [ws], written=ws / "sub" / "a.txt")      # another run on the same folder
    (ws / "notes.md").write_text("mine")
    (ws / "sub" / "a.txt").write_text("theirs")
    await _finish(8)
    assert _by(8) == {"notes.md": "wrote", "sub/a.txt": "other_run"}
    await _finish(9)


async def test_undo_never_destroys_the_version_it_replaces(ws, tmp_path):
    """A file the turn wrote that another writer changed afterwards, before the run ended: Undo puts back the saved
    copy, and the other writer's version is in the Trash, not gone."""
    await checkpoints.ensure(10, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    (ws / "notes.md").write_text("another writer's, later")
    await _finish(10)
    out = await checkpoints.restore_files(10)
    assert (ws / "notes.md").read_text() == "before" and out["runs"][0]["replaced"] == ["notes.md"]
    assert _trash(tmp_path) == ["Arslan undo notes.md"]
    assert (tmp_path / "home" / ".Trash" / "Arslan undo notes.md").read_text() == "another writer's, later"


async def test_picked_paths_and_everything(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(11, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "history.log").write_text("v2")
    (ws / "other.txt").write_text("new")
    await _finish(11)
    summary = checkpoints.summary(11, 0)
    assert (summary["changed"], summary["created"], summary["other_count"]) == (1, 0, 2)
    assert {(one["path"], one["by"]) for one in summary["other"]} == {("history.log", "unknown"),
                                                                       ("other.txt", "unknown")}
    out = await checkpoints.restore_files(11, "turn", [(str(ws), "history.log"), (str(ws), "not-listed.txt")])
    assert (ws / "notes.md").read_text() == "before" and (ws / "history.log").read_text() == "v1"
    assert (ws / "other.txt").exists() and out["runs"][0]["left"] == ["other.txt"]


async def test_everything_is_the_old_undo(ws):
    await checkpoints.ensure(12, [ws])
    (ws / "notes.md").write_text("someone's")
    (ws / "new.txt").write_text("someone's")
    await _finish(12)
    assert _by(12) == {"new.txt": "unknown", "notes.md": "unknown"}
    await checkpoints.restore_files(12, "all")
    assert (ws / "notes.md").read_text() == "before" and not (ws / "new.txt").exists()


async def test_a_run_recorded_before_v0166_keeps_its_list_and_its_undo(ws):
    await checkpoints.ensure(13, [ws])
    (ws / "notes.md").write_text("after")
    await _finish(13)
    data = checkpoints.manifest(13)
    for entry in data["roots"]:
        entry.pop("by")                                      # as v0.1.65 wrote it
    checkpoints._save(13, data)
    found = checkpoints.changes(13, 0)
    assert found["legacy"] is True and found["paths"] == [{"folder": str(ws), "path": "notes.md", "kind": "edited"}]
    assert checkpoints.summary(13, 0)["changed"] == 1
    await checkpoints.restore_files(13)                      # "Undo this turn" on an old run: everything, as before
    assert (ws / "notes.md").read_text() == "before"


@pytest.mark.parametrize("command, may_write", [
    ("ls -la", False), ("cat a.txt", False), ("find . -name x", False), ("grep -r foo .", False),
    ("git status", False), ("find . -name x -delete", True), ("find . -exec rm {} ;", True),
    ("cat a > b", True), ("curl -o v.mp4 https://example.invalid", True), ("python3 tool.py", True),
    ("echo 'unclosed", True),
])
def test_what_reads_as_only_reading(command, may_write):
    assert checkpoints._command_names(command)[0] is may_write


async def test_an_undo_that_left_paths_can_take_them_later(ws):
    """Audit P2: a partial undo doesn't close the run. What it left (here a formatter's unnamed edit) can still be picked
    by a later undo, path by path, each still checked against how the run left it; the run is undone once nothing is left."""
    (ws / "style.css").write_text("a{}")
    await checkpoints.ensure(20, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "style.css").write_text("a { }")                       # a formatter run through a script, unnamed
    await _finish(20)
    first = await checkpoints.restore_files(20)
    assert first["runs"][0]["restored"] == ["notes.md"] and first["runs"][0]["left"] == ["style.css"]
    data = checkpoints.manifest(20)
    assert data.get("partly_restored_at") and not data.get("restored_at")
    summary = checkpoints.summary(20, 0)
    assert summary["partly"] is True and (summary["changed"], summary["other_count"]) == (0, 1)
    assert [(p["path"], p.get("undone")) for p in checkpoints.changes(20, 0)["paths"]] == [("notes.md", True),
                                                                                         ("style.css", None)]
    second = await checkpoints.restore_files(20, "turn", [(str(ws), "style.css")])
    assert second["runs"][0]["restored"] == ["style.css"] and (ws / "style.css").read_text() == "a{}"
    assert (ws / "notes.md").read_text() == "before"                       # not put back twice
    assert checkpoints.manifest(20).get("restored_at")
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(20)                                # now it is undone


async def test_a_replace_that_fails_puts_the_replaced_version_back(ws, tmp_path, monkeypatch):
    await checkpoints.ensure(21, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(21)

    real_replace = checkpoints.os.replace

    def fails(src, dst, *args, **kwargs):          # only the undo's own temp file; the manifest's save still works
        if str(src).endswith(".undo"):
            raise OSError("disk said no")
        return real_replace(src, dst, *args, **kwargs)
    monkeypatch.setattr(checkpoints.os, "replace", fails)
    out = await checkpoints.restore_files(21)
    assert out["runs"][0]["failed"] == ["notes.md"] and out["runs"][0]["in_trash"] == {}
    assert (ws / "notes.md").read_text() == "the turn's" and _trash(tmp_path) == []


async def test_a_replace_that_fails_with_no_way_back_says_where_the_version_is(ws, tmp_path, monkeypatch):
    await checkpoints.ensure(22, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(22)
    real_move = checkpoints.shutil.move

    real_replace = checkpoints.os.replace

    def fails(src, dst, *args, **kwargs):          # only the undo's own temp file; the manifest's save still works
        if str(src).endswith(".undo"):
            raise OSError("disk said no")
        return real_replace(src, dst, *args, **kwargs)

    def back_fails(src, dst, *a, **k):
        if "Trash" in str(src):
            raise OSError("no way back")
        return real_move(src, dst, *a, **k)
    monkeypatch.setattr(checkpoints.os, "replace", fails)
    monkeypatch.setattr(checkpoints.shutil, "move", back_fails)
    out = await checkpoints.restore_files(22)
    where = out["runs"][0]["in_trash"]["notes.md"]
    assert out["runs"][0]["failed"] == ["notes.md"] and where.endswith("Arslan undo notes.md")
    assert open(where).read() == "the turn's"
