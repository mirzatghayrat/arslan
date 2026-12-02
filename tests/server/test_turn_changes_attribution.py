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


async def test_made_here_is_a_new_file_in_the_commands_folder_during_its_own_run(ws, tmp_path):
    """The audit's rule: only the process's own time, nothing cleverer. A file saved in the folder before the command
    started (a card's wait) or after it ended stays unknown. One saved by someone else during the run is taken for the
    command's: the residual, recoverable, since Undo moves made files to the Trash, never deletes them."""
    (ws / "before.pdf").write_bytes(b"saved while the card waited")
    _pause()

    def build():
        (ws / "export").mkdir()
        (ws / "export" / "report.html").write_text("r")
        (ws / "paper.pdf").write_bytes(b"the user's, saved during the run")
    await checkpoints.ensure(6, [ws])
    await _command(6, ws, "python3 build.py", during=build)
    _pause()
    (ws / "later.tmp").write_text("someone else's")
    await _finish(6)
    assert _by(6) == {"export/report.html": "made_here", "paper.pdf": "made_here", "later.tmp": "unknown"}
    await checkpoints.restore_files(6)
    assert "Arslan undo paper.pdf" in _trash(tmp_path) and (ws / "later.tmp").exists()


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
    ("git status", False), ("sed -n p history.log", False), ("jq . data.json", False), 
    ("sort a.txt", False), ("diff a b", False), ("shasum a.txt", False), ("open report.pdf", False),
    ("tar -tf a.tar", False), ("find . -name x -delete", True), ("find . -exec rm {} ;", True), ("cat a > b", True),
    ("sed -i '' s/a/b/ notes.md", True), ("sort -o out.txt a.txt", True), ("tar -cf a.tar src", True),
    ("cp a.txt b.txt", True), ("curl -o v.mp4 https://example.invalid", True), ("python3 tool.py", True),
    ("echo 'unclosed", True),
    ("awk '{print NR}' a.txt", True),        # the policy doesn't read awk programs (system(), print >): may write
])
def test_what_reads_as_only_reading(command, may_write):
    assert checkpoints._read_command(command)["may_write"] is may_write


@pytest.mark.parametrize("command, names", [
    ("sort -o out.txt in.txt", ["out.txt"]), ("tar -cf a.tar src", ["a.tar"]), ("cp src.txt dst.txt", ["dst.txt"]),
    ("rsync -a src/ dst/", ["dst/"]), ("sed -n p history.log > out.txt", ["out.txt"]), ("xxd -r dump.hex out.bin", ["out.bin"]),
])
def test_readers_name_only_what_they_write(command, names):
    assert checkpoints._read_command(command)["names"] == names


# ── #1094 max review ─────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_reported_case_end_to_end(ws, tmp_path):
    """The turn only downloaded a video; three existing files no step touched changed during that long step (another
    program on the Mac). They are listed as not tied to the turn and "Undo this turn" leaves them as that program left
    them; the video goes to the Trash."""
    for name in ("history.db", "snapshot.json", "sync.log"):
        (ws / "sub" / name).write_text("v1")

    def download_while_something_else_writes():
        (ws / "video.mp4").write_bytes(b"movie")
        for name in ("history.db", "snapshot.json", "sync.log"):
            (ws / "sub" / name).write_text("v2 from another program")
    await checkpoints.ensure(30, [ws])
    await _command(30, ws, "curl -L -o video.mp4 https://example.invalid/v", during=download_while_something_else_writes)
    await _finish(30)
    assert _by(30) == {"video.mp4": "named", "sub/history.db": "unknown", "sub/snapshot.json": "unknown",
                       "sub/sync.log": "unknown"}
    out = await checkpoints.restore_files(30)
    assert out["runs"][0]["trashed"] == ["video.mp4"] and not (ws / "video.mp4").exists()
    assert all((ws / "sub" / n).read_text() == "v2 from another program" for n in ("history.db", "snapshot.json", "sync.log"))
    assert _trash(tmp_path) == ["Arslan undo video.mp4"]


async def test_a_glob_names_what_it_matched(ws):
    """`mkdir Images && mv *.jpg Images/`: the moved photos come back and their copies in Images go to the Trash."""
    for name in ("a.jpg", "b.jpg"):
        (ws / name).write_bytes(b"photo " + name.encode())

    def move():
        (ws / "Images").mkdir()
        for name in ("a.jpg", "b.jpg"):
            (ws / name).rename(ws / "Images" / name)
    await checkpoints.ensure(31, [ws])
    await _command(31, ws, "mkdir Images && mv *.jpg Images/", during=move)
    await _finish(31)
    assert _by(31) == {"a.jpg": "named", "b.jpg": "named", "Images/a.jpg": "named", "Images/b.jpg": "named"}
    await checkpoints.restore_files(31)
    assert (ws / "a.jpg").read_bytes() == b"photo a.jpg" and not (ws / "Images").exists()


async def test_a_deletion_is_timed_by_the_command_that_names_it(ws):
    """`rm old.txt` then a later write in the same folder (its ctime moves on); `rm -rf data`; `rm *.log`."""
    (ws / "old.txt").write_text("o")
    (ws / "data").mkdir()
    (ws / "data" / "x.txt").write_text("x")
    (ws / "a.log").write_text("l")
    await checkpoints.ensure(32, [ws])
    await _command(32, ws, "rm old.txt", during=lambda: (ws / "old.txt").unlink())
    await _command(32, ws, "rm -rf data", during=lambda: __import__("shutil").rmtree(ws / "data"))
    await _command(32, ws, "rm *.log", during=lambda: (ws / "a.log").unlink())
    _pause()
    (ws / "later.txt").write_text("another program, later, in the same folder")
    await _finish(32)
    by = _by(32)
    assert (by["old.txt"], by["data/x.txt"], by["a.log"], by["later.txt"]) == ("named", "named", "named", "unknown")


async def test_a_git_command_that_changes_the_tree_goes_back_with_git(ws):
    """`git stash` moves uncommitted work into `.git` and puts the tree back at HEAD. The tree's change and `.git` are
    one unit: undoing restores both, so the work is back where it was (#1094 review, P9b)."""
    import subprocess

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0",
                        "-c", "maintenance.auto=false", *args], cwd=ws, check=True, capture_output=True)
    git("init", "-q")
    git("add", "notes.md")
    git("commit", "-qm", "base")
    (ws / "notes.md").write_text("uncommitted work")
    await checkpoints.ensure(33, [ws])
    await _command(33, ws, "git stash", during=lambda: git("stash", "-q"))
    await _finish(33)
    by = _by(33)
    assert by["notes.md"] == "named" and all(label == "named" for rel, label in by.items() if rel.startswith(".git"))
    assert "notes.md" in checkpoints.manifest(33)["roots"][0]["units"][0]
    out = await checkpoints.restore_files(33)
    assert (ws / "notes.md").read_text() == "uncommitted work" and out["runs"][0]["git"] == "restored"


@pytest.mark.parametrize("command, reads", [
    ("sed -n p history.log", "history.log"), ("jq . history.log", "history.log"),
    ("cp history.log copy.log", "history.log"), ("tar -cf logs.tar history.log", "history.log"),
])
async def test_a_file_a_command_only_reads_stays_unknown_even_changed_inside_its_window(ws, command, reads):
    (ws / reads).write_text("v1")

    def run():
        (ws / reads).write_text("v2 from another program, during the command")
        for out in ("copy.log", "logs.tar"):
            if out in command:
                (ws / out).write_text("the command's output")
    await checkpoints.ensure(34, [ws])
    await _command(34, ws, command, during=run)
    await _finish(34)
    by = _by(34)
    assert by[reads] == "unknown"
    assert all(label == "named" for rel, label in by.items() if rel != reads)


async def test_a_trash_move_that_fails_never_lets_the_replace_go_on(ws, monkeypatch):
    await checkpoints.ensure(35, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(35)

    def no_trash(root, rel):
        raise OSError("the Trash said no")
    monkeypatch.setattr(checkpoints, "_trash_inside", no_trash)
    out = await checkpoints.restore_files(35)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_folder_swapped_under_the_undo_stops_it(ws, monkeypatch):
    await checkpoints.ensure(36, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(36)
    monkeypatch.setattr(checkpoints, "_same_folder", lambda path, opened: False)
    out = await checkpoints.restore_files(36)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_long_name_still_goes_to_the_trash(ws, tmp_path):
    name = "n" * 240 + ".txt"                                      # 244 bytes: with the prefix, over 255
    await checkpoints.ensure(37, [ws], written=ws / name)
    (ws / name).write_text("made by the turn")
    await _finish(37)
    out = await checkpoints.restore_files(37)
    assert out["runs"][0]["trashed"] == [name] and out["runs"][0]["failed"] == []
    (kept,) = _trash(tmp_path)
    assert len(kept.encode()) <= 255 and kept.startswith("Arslan undo nnn")


# ── the audit's ordinary cases ───────────────────────────────────────────────────────────────────────────────────

def _git(ws, *args):
    import subprocess
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0",
                    "-c", "maintenance.auto=false", *args], cwd=ws, check=True, capture_output=True)


async def test_a_loop_of_moves_goes_back_as_moves(ws):
    """A loop the policy doesn't read: each move pairs by hash (the new path holds the gone path's saved content)."""
    for name in ("one.txt", "two.txt"):
        (ws / name).write_text(f"content of {name}")

    def loop():
        (ws / "done").mkdir()
        for name in ("one.txt", "two.txt"):
            (ws / name).rename(ws / "done" / name)
    await checkpoints.ensure(40, [ws])
    await _command(40, ws, 'for f in *.txt; do mv "$f" done/; done', during=loop)
    await _finish(40)
    assert set(_by(40).values()) == {"named"}
    assert sorted(map(sorted, checkpoints.manifest(40)["roots"][0]["units"])) == [
        ["done/one.txt", "one.txt"], ["done/two.txt", "two.txt"]]
    await checkpoints.restore_files(40)
    assert (ws / "one.txt").read_text() == "content of one.txt" and not (ws / "done").exists()


async def test_sed_in_place_is_the_turns(ws):
    await checkpoints.ensure(41, [ws])
    await _command(41, ws, "sed -i '' s/before/after/ notes.md", during=lambda: (ws / "notes.md").write_text("after"))
    await _finish(41)
    assert _by(41) == {"notes.md": "named"}
    await checkpoints.restore_files(41)
    assert (ws / "notes.md").read_text() == "before"


async def test_a_formatter_over_a_folder_names_what_it_rewrote_there(ws):
    (ws / "src").mkdir()
    for name in ("a.js", "b.js"):
        (ws / "src" / name).write_text("x=1")
    (ws / "elsewhere.log").write_text("v1")

    def fmt():
        for name in ("a.js", "b.js"):
            (ws / "src" / name).write_text("x = 1;\n")
        (ws / "elsewhere.log").write_text("v2 from another program")
    await checkpoints.ensure(42, [ws])
    await _command(42, ws, "npx prettier --write src/", during=fmt)
    await _finish(42)
    assert _by(42) == {"src/a.js": "named", "src/b.js": "named", "elsewhere.log": "unknown"}
    await checkpoints.restore_files(42)
    assert (ws / "src" / "a.js").read_text() == "x=1" and (ws / "elsewhere.log").read_text() == "v2 from another program"


async def test_git_reset_hard_goes_back_with_the_work_it_dropped(ws):
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    (ws / "notes.md").write_text("uncommitted work")
    (ws / "untracked.log").write_text("v1")
    await checkpoints.ensure(43, [ws])

    def reset():
        _git(ws, "reset", "-q", "--hard")
        (ws / "untracked.log").write_text("v2 from another program")     # not git's: git doesn't track it
    await _command(43, ws, "git reset --hard", during=reset)
    await _finish(43)
    by = _by(43)
    assert by["notes.md"] == "named" and by["untracked.log"] == "unknown"
    out = await checkpoints.restore_files(43)
    assert (ws / "notes.md").read_text() == "uncommitted work" and out["runs"][0]["git"] == "restored"
    assert (ws / "untracked.log").read_text() == "v2 from another program"


async def test_a_repository_changed_since_stays_whole(ws):
    """If the tree can't go back (the user changed a file git moved since), `.git` doesn't go back either."""
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    (ws / "notes.md").write_text("uncommitted work")
    await checkpoints.ensure(44, [ws])
    await _command(44, ws, "git stash", during=lambda: _git(ws, "stash", "-q"))
    await _finish(44)
    (ws / "notes.md").write_text("the user's later edit")
    out = await checkpoints.restore_files(44)
    run = out["runs"][0]
    assert run["git"] is None and run["kept_whole"] and "notes.md" in run["user_changed"]
    assert (ws / "notes.md").read_text() == "the user's later edit"


async def test_an_unzip_is_undone(ws, tmp_path):
    import zipfile
    with zipfile.ZipFile(ws / "pkg.zip", "w") as z:
        z.writestr("readme.txt", "r")
        z.writestr("lib/code.py", "c")

    def unzip():
        with zipfile.ZipFile(ws / "pkg.zip") as z:
            z.extractall(ws)
    await checkpoints.ensure(45, [ws])
    await _command(45, ws, "unzip pkg.zip", during=unzip)
    await _finish(45)
    assert _by(45) == {"readme.txt": "made_here", "lib/code.py": "made_here"}
    await checkpoints.restore_files(45)
    assert not (ws / "readme.txt").exists() and not (ws / "lib").exists() and (ws / "pkg.zip").exists()


async def test_a_move_not_tied_to_the_turn_is_one_tick_and_goes_back_whole(ws):
    """Another program renamed a file while the turn ran: listed once as a unit; ticking either path takes both."""
    (ws / "draft.txt").write_text("draft")
    await checkpoints.ensure(46, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "draft.txt").rename(ws / "final.txt")
    await _finish(46)
    other = checkpoints.summary(46, 0)["other"]
    assert {(o["path"], o["unit_kind"]) for o in other} == {("draft.txt", "move"), ("final.txt", "move")}
    assert len({o["unit"] for o in other}) == 1
    first = await checkpoints.restore_files(46)                       # the turn's own only: the move stays, whole
    assert (ws / "final.txt").exists() and not (ws / "draft.txt").exists() and "draft.txt" in first["runs"][0]["left"]
    await checkpoints.restore_files(46, "turn", [(str(ws), "final.txt")])
    assert (ws / "draft.txt").read_text() == "draft" and not (ws / "final.txt").exists()


async def test_reading_what_git_tracks_runs_nothing_the_repository_names(ws, tmp_path):
    """#1094 max review 2: a repository's `core.fsmonitor` (or hook) is a program the turn can plant; reading which files
    git tracks never runs it (git_changes._git: --git-dir pinned, core.fsmonitor=false, no hooks)."""
    import stat as _stat
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    ran = tmp_path / "fsmonitor-ran"
    monitor = ws / "monitor.sh"
    monitor.write_text(f"#!/bin/sh\ntouch '{ran}'\nexit 1\n")
    monitor.chmod(monitor.stat().st_mode | _stat.S_IXUSR)
    _git(ws, "config", "core.fsmonitor", str(monitor))
    assert checkpoints._tracked(ws) == {"notes.md"}
    assert not ran.exists()


async def test_when_git_cant_say_what_it_tracks_the_repository_unit_takes_every_change_in_its_window(ws, monkeypatch):
    """Fail closed: an error or timeout reading the index never shrinks the unit to `.git` alone."""
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    (ws / "notes.md").write_text("uncommitted work")
    await checkpoints.ensure(47, [ws])
    monkeypatch.setattr(checkpoints, "_tracked", lambda folder: None)

    def stash():
        _git(ws, "stash", "-q")
        (ws / "scratch.txt").write_text("written during the stash")
    await _command(47, ws, "git stash", during=stash)
    await _finish(47)
    unit = checkpoints.manifest(47)["roots"][0]["units"][-1]
    assert "notes.md" in unit and "scratch.txt" in unit and any(rel.startswith(".git") for rel in unit)
