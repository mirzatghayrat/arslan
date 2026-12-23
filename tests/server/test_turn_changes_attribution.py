# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""v0.1.66-beta.4, the user's decision D1 of 2026-12-12 (reversing 2026-12-02): "Undo this turn" puts back by default
only what the turn certainly wrote (checkpoints.CERTAIN: "certainly written by this turn"), as Claude Code rewinds only
its own file edits. Everything else that changed in the work folder while the turn ran is listed ("changed while this
turn ran (not undone)"), unticked; the user can tick any of it, or untick a certain one. A move or `.git` is one tick,
so a tick never splits a change. Every version an undo replaces goes to the Trash first.
Synthetic folders and names only; the "other program" is the test itself writing inside or between the turn's steps.
"""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from server.orchestrator import run_trace
from server.services import checkpoints
from tests.server.test_s3a_checkpoint_restore import _git, _plenty_of_disk, _run, _trash, repo, ws  # noqa: F401 — fixtures
from tests.server.undo_tools import made_by_a_tool, tool_write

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


def _units(run_id) -> list[dict]:
    return checkpoints.manifest(run_id)["roots"][0]["units"]


def _listed(run_id, group) -> list[str]:
    return [row["path"] for row in checkpoints.summary(run_id, 0)["listed"][group]]


def _git(ws, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "gc.auto=0",
                    "-c", "maintenance.auto=false", *args], cwd=ws, check=True, capture_output=True)


# ── the user's layout and the reported turn, with the outcomes written down ─────────────────────────────────────

async def test_the_users_layout_only_the_report_goes_back_unless_the_programs_files_are_ticked(ws, tmp_path):
    """`Reports/` holds files a periodic program rewrites; the turn writes `-o Reports/weekly.md` over last week's while
    the program rewrites them. Outcome: the report is "certainly written by this turn"; the program's two files are
    "changed while this turn ran", named in the box and unticked. "Undo this turn" puts last week's report back and
    leaves the program's files as they are (D1). Ticked, they go back too, the program's versions to the Trash."""
    (ws / "Reports").mkdir()
    for name in ("history.csv", "daily.log"):
        (ws / "Reports" / name).write_text("v1")
    (ws / "Reports" / "weekly.md").write_text("last week's")

    def report_while_the_program_writes():
        (ws / "Reports" / "weekly.md").write_text("the report")
        for name in ("history.csv", "daily.log"):
            (ws / "Reports" / name).write_text("v2 from the program")
    await checkpoints.ensure(1, [ws])
    await _command(1, ws, "python3 report.py -o Reports/weekly.md", during=report_while_the_program_writes)
    await _finish(1)
    assert _by(1) == {"Reports/weekly.md": "named", "Reports/history.csv": "changed", "Reports/daily.log": "changed"}
    assert _listed(1, "certain") == ["Reports/weekly.md"]
    assert _listed(1, "changed") == ["Reports/daily.log", "Reports/history.csv"]
    out = (await checkpoints.restore_files(1))["runs"][0]
    assert out["restored"] == ["Reports/weekly.md"] and (ws / "Reports" / "weekly.md").read_text() == "last week's"
    assert sorted(out["left"]) == ["Reports/daily.log", "Reports/history.csv"]
    assert all((ws / "Reports" / n).read_text() == "v2 from the program" for n in ("history.csv", "daily.log"))
    assert _trash(tmp_path) == ["Arslan undo weekly.md"]
    # Ticked afterwards, the program's files go back too, its versions to the Trash.
    out = (await checkpoints.restore_files(1, add=[(str(ws), "Reports/daily.log"), (str(ws), "Reports/history.csv")]))
    out = out["runs"][0]
    assert sorted(out["restored"]) == ["Reports/daily.log", "Reports/history.csv"]
    assert all((ws / "Reports" / n).read_text() == "v1" for n in ("history.csv", "daily.log"))
    assert _trash(tmp_path) == ["Arslan undo daily.log", "Arslan undo history.csv", "Arslan undo weekly.md"]
    assert (tmp_path / "home" / ".Trash" / "Arslan undo history.csv").read_text() == "v2 from the program"
    # The result says where every version it replaced went (the box's toast counts them).
    assert out["trash"] == {"Reports/daily.log": "Arslan undo daily.log",
                            "Reports/history.csv": "Arslan undo history.csv"}


async def test_the_reported_turn_the_subfolder_files_are_named_and_stay_unless_ticked(ws, tmp_path):
    """The reported turn: a download named through a variable (`-o "$OUT"`) while another program rewrote three
    existing files in `sub/`. Outcome: all four are "changed while this turn ran" (the variable names no file the
    reads table can see), named in the box and unticked, the new one with no box to tick: "Undo this turn" leaves all
    four (D1). Ticked, the three go
    back as they were before the turn, with the program's versions in the Trash, and the video stays."""
    names = ("history.db", "snapshot.json", "sync.log")

    def download_while_something_else_writes():
        (ws / "video.mp4").write_bytes(b"movie")
        for name in names:
            (ws / "sub" / name).write_text("v2 from another program")
    for run_id in (2, 3):
        for name in names:
            (ws / "sub" / name).write_text("v1")
        (ws / "video.mp4").unlink(missing_ok=True)
        await checkpoints.ensure(run_id, [ws])
        await _command(run_id, ws, 'OUT=video.mp4; curl -L -o "$OUT" https://example.invalid/v',
                       during=download_while_something_else_writes)
        await _finish(run_id)
        assert _listed(run_id, "changed") == [f"sub/{n}" for n in names] and _listed(run_id, "new") == ["video.mp4"]
        if run_id == 2:
            out = (await checkpoints.restore_files(2))["runs"][0]
            assert out["trashed"] == [] and sorted(out["left"]) == sorted(["video.mp4", *(f"sub/{n}" for n in names)])
            assert all((ws / "sub" / n).read_text() == "v2 from another program" for n in names)
        else:
            out = (await checkpoints.restore_files(3, add=[(str(ws), f"sub/{n}") for n in names]))["runs"][0]
            assert out["left"] == ["video.mp4"] and (ws / "video.mp4").exists()
            assert all((ws / "sub" / n).read_text() == "v1" for n in names)
            assert {f"Arslan undo {n}" for n in names} <= set(_trash(tmp_path))


async def test_a_caller_with_no_selection_gets_the_turns_own_writes_as_its_box_counts(ws):
    """An older client, the iPhone or a script shows `changed`/`created` and sends no selection: the certain paths go
    back (D1), as those counts say; the rest stays."""
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(4, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "history.log").write_text("v2")
    (ws / "new.txt").write_text("someone's")
    await _finish(4)
    box = checkpoints.summary(4, 0)
    out = (await checkpoints.restore_files(4))["runs"][0]
    assert box["changed"] == len(out["restored"]) == 1 and box["created"] == len(out["trashed"]) == 0
    assert out["restored"] == ["notes.md"] and sorted(out["left"]) == ["history.log", "new.txt"]
    assert box["counts"] == {"certain": 1, "changed": 1, "new": 1}


# ── ticks ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_an_unticked_path_stays_and_a_later_undo_can_still_take_it(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(5, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "history.log").write_text("v2")
    await _finish(5)
    first = (await checkpoints.restore_files(5, [(str(ws), "notes.md"), (str(ws), "not-listed.txt")],
                                             add=[(str(ws), "history.log")]))["runs"][0]
    assert first["left"] == ["notes.md"] and (ws / "notes.md").read_text() == "mine"
    assert (ws / "history.log").read_text() == "v1"
    box = checkpoints.summary(5, 0)
    assert box["partly"] is True and box["counts"] == {"certain": 1, "changed": 0, "new": 0}
    await checkpoints.restore_files(5)
    assert (ws / "notes.md").read_text() == "before" and checkpoints.manifest(5)["restored_at"]


async def test_a_move_is_one_tick(ws):
    """A move onto a saved file by a command that names neither half is "changed": left by default, both halves
    together. Ticking either half takes both back."""
    (ws / "draft.txt").write_text("a draft")
    (ws / "final.txt").write_text("the last one")
    await checkpoints.ensure(6, [ws])
    await _command(6, ws, "python3 tidy.py", during=lambda: (ws / "draft.txt").rename(ws / "final.txt"))
    await _finish(6)
    assert _units(6) == [{"kind": "move", "paths": ["draft.txt", "final.txt"]}]
    rows = checkpoints.summary(6, 0)["listed"]["changed"]
    assert len({row["unit"] for row in rows}) == 1 and {row["unit_kind"] for row in rows} == {"move"}
    out = (await checkpoints.restore_files(6))["runs"][0]
    assert sorted(out["left"]) == ["draft.txt", "final.txt"] and (ws / "final.txt").exists()
    await checkpoints.restore_files(6, add=[(str(ws), "final.txt")])
    assert (ws / "draft.txt").read_text() == "a draft" and (ws / "final.txt").read_text() == "the last one"


async def test_a_move_with_a_certain_half_is_certain_whole(ws):
    """`mv a.txt b.txt` onto a saved file names both halves: certain, one tick, undone by default; unticking either
    keeps both."""
    (ws / "a.txt").write_text("a")
    (ws / "b.txt").write_text("b")
    await checkpoints.ensure(17, [ws])
    await _command(17, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(17)
    assert [row["path"] for row in checkpoints.summary(17, 0)["listed"]["certain"]] == ["a.txt", "b.txt"]
    kept = (await checkpoints.restore_files(17, [(str(ws), "a.txt")]))["runs"][0]
    assert sorted(kept["left"]) == ["a.txt", "b.txt"] and (ws / "b.txt").exists()
    await checkpoints.restore_files(17)
    assert (ws / "a.txt").read_text() == "a" and (ws / "b.txt").read_text() == "b"


async def test_a_new_name_stays_when_the_old_one_comes_back(ws):
    """A file a command gave a new name is a new file: it stays, and nobody can have it taken away."""
    (ws / "a.txt").write_text("a")
    await checkpoints.ensure(18, [ws])
    await _command(18, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(18)
    assert _units(18) == [] and _listed(18, "certain") == ["a.txt"] and _listed(18, "new") == ["b.txt"]
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(18, add=[(str(ws), "b.txt")])
    out = (await checkpoints.restore_files(18, every=True))["runs"][0]
    assert out["trashed"] == [] and (ws / "a.txt").read_text() == (ws / "b.txt").read_text() == "a"


async def test_git_is_one_tick(ws):
    """`.git` is listed once and is never certain (`_groups` keeps the repository out of the promotion, even when a
    file tool wrote inside it): left by default while a ticked file goes back; only an explicit tick takes the
    repository back, whole."""
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    await checkpoints.ensure(7, [ws])

    def commit():
        (ws / "notes.md").write_text("the turn's commit")
        _git(ws, "commit", "-qam", "turn")
    await _command(7, ws, "git commit -am turn", during=commit)
    await _finish(7)
    rows = checkpoints.summary(7, 0)["listed"]["changed"]
    assert [row["path"] for row in rows if row.get("unit_kind") == "repository"] == [".git"]
    out = (await checkpoints.restore_files(7, add=[(str(ws), "notes.md")]))["runs"][0]
    assert out["git"] is None and ".git" in out["left"] and (ws / "notes.md").read_text() == "before"
    head = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=ws, capture_output=True, text=True).stdout.strip()
    assert head == "turn"
    second = (await checkpoints.restore_files(7, add=[(str(ws), ".git")]))["runs"][0]
    assert second["git"] == "restored" and second["trash"] == {".git": "Arslan undo .git"}


async def test_tiny_files_still_pair_and_empty_ones_never_do(ws):
    """A small config moved onto another by a script is a move (one tick). Empty files never pair: an emptied log
    and an empty `__init__.py` share a hash and are no move."""
    (ws / "app.cfg").write_text("x=1\n")
    (ws / "conf").mkdir()
    (ws / "conf" / "app.cfg").write_text("x=0\n")
    (ws / "pkg").mkdir()
    (ws / "pkg" / "__init__.py").write_text("")
    (ws / "app.log").write_text("old lines\n")

    def run():
        (ws / "app.cfg").rename(ws / "conf" / "app.cfg")
        shutil.rmtree(ws / "pkg")
        (ws / "app.log").write_text("")
    await checkpoints.ensure(8, [ws])
    await _command(8, ws, "./setup.sh", during=run)
    await _finish(8)
    assert _units(8) == [{"kind": "move", "paths": ["app.cfg", "conf/app.cfg"]}]


async def test_a_saved_copy_not_as_hashed_keeps_the_move_whole(ws):
    """Both sides are checked before any member is touched: a saved copy that no longer has its hash stops the move."""
    (ws / "a.txt").write_text("a")
    (ws / "b.txt").write_text("b")
    await checkpoints.ensure(9, [ws])
    await _command(9, ws, "mv a.txt b.txt", during=lambda: (ws / "a.txt").rename(ws / "b.txt"))
    await _finish(9)
    clone = checkpoints._run_dir(9) / checkpoints.manifest(9)["roots"][0]["clone"]
    (clone / "a.txt").write_text("not what was saved")
    run = (await checkpoints.restore_files(9, every=True))["runs"][0]
    assert run["kept_whole"] == [{"paths": ["a.txt", "b.txt"], "changed_since": [], "copy_changed": ["a.txt"]}]
    assert (ws / "b.txt").read_text() == "a" and not (ws / "a.txt").exists()


async def test_a_folder_that_cant_be_labelled_is_one_tick(ws, monkeypatch):
    """Fail closed: if labelling raises, the folder's changes are one "changed" tick: the default undo leaves it all;
    ticking any of it takes all of it, but for a new file, which nobody can tick."""
    (ws / "log.txt").write_text("before")
    await checkpoints.ensure(10, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("mine")
    (ws / "log.txt").write_text("after")
    (ws / "new.txt").write_text("new")

    def boom(*args):
        raise OSError("a stat failed")
    monkeypatch.setattr(checkpoints, "_labels", boom)
    await _finish(10)
    assert _units(10) == [{"kind": "unsorted", "paths": ["log.txt", "notes.md"]}]
    kept = (await checkpoints.restore_files(10))["runs"][0]
    assert sorted(kept["left"]) == ["log.txt", "new.txt", "notes.md"] and (ws / "notes.md").read_text() == "mine"
    await checkpoints.restore_files(10, add=[(str(ws), "log.txt")])
    assert (ws / "notes.md").read_text() == (ws / "log.txt").read_text() == "before" and (ws / "new.txt").exists()


async def test_labelling_runs_no_git_process(ws, monkeypatch):
    """#1094 max review 2: nothing a repository names may run. Labelling reads hashes and times only."""
    _git(ws, "init", "-q")
    await tool_write(11, ws, ws / "plan.md", "the turn's")
    await _command(11, ws, "git add notes.md", during=lambda: _git(ws, "add", "notes.md"))
    ran = []                     # recorded, not raised: labelling fails closed on any exception, which would hide it

    def no_process(*args, **kwargs):
        ran.append(args)
        raise OSError("no process may run while labelling")
    monkeypatch.setattr(subprocess, "run", no_process)
    monkeypatch.setattr(subprocess, "Popen", no_process)
    monkeypatch.setattr(os, "posix_spawn", no_process, raising=False)
    await _finish(11)
    entry = checkpoints.manifest(11)["roots"][0]
    assert ran == []
    assert entry["by"]["plan.md"] == "wrote" and not any(u["kind"] == "unsorted" for u in entry["units"])


async def test_the_box_can_name_every_file(ws, monkeypatch):
    """Never a silent cap: past SHOWN rows the box says "and N more", and `full` names them all."""
    monkeypatch.setattr(checkpoints, "SHOWN", 2)
    await checkpoints.ensure(14, [ws])
    for i in range(5):
        (ws / f"f{i}.txt").write_text("someone's")
    await _finish(14)
    box = checkpoints.summary(14, 0)
    assert len(box["listed"]["new"]) == 2 and box["counts"]["new"] == 5
    assert [row["path"] for row in checkpoints.summary(14, 0, full=True)["listed"]["new"]] == [
        f"f{i}.txt" for i in range(5)]


async def test_a_later_run_goes_back_by_its_own_default_whatever_was_unticked(ws):
    """D1: the later run undone first puts back its own write; a file another program made while it ran stays."""
    await checkpoints.ensure(12, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("first")
    await _finish(12)
    await checkpoints.ensure(13, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("second")
    (ws / "later.txt").write_text("made later")
    await _finish(13)
    await checkpoints.restore_files(12, [(str(ws), "notes.md")])            # unticks this run's own write
    assert (ws / "notes.md").read_text() == "first" and (ws / "later.txt").exists()


# ── the reviewer's three counter-cases ───────────────────────────────────────────────────────────────────────────

async def test_an_editors_git_status_during_the_turn_is_named_and_one_tick(ws):
    """An editor's `git status` refreshes `.git/index` while the turn runs: `.git` is "changed while this turn ran",
    one row, unticked: the default undo leaves the repository as it is (D1)."""
    _git(ws, "init", "-q")
    _git(ws, "add", "notes.md")
    _git(ws, "commit", "-qm", "base")
    (ws / "notes.md").write_text("an edit the index doesn't know yet")
    await tool_write(15, ws, ws / "plan.md", "the turn's")
    _git(ws, "status", "--porcelain")                             # an editor's `git status` refreshes the index
    _git(ws, "add", "notes.md")
    await _finish(15)
    rows = checkpoints.summary(15, 0)["listed"]["changed"]
    assert [(row["path"], row.get("unit_kind")) for row in rows if row["path"] == ".git"] == [(".git", "repository")]
    kept = (await checkpoints.restore_files(15))["runs"][0]
    assert kept["git"] is None and ".git" in kept["left"] and kept["trashed"] == ["plan.md"]


async def test_a_rotated_log_is_named_and_goes_back_when_ticked(ws, tmp_path):
    """A program rotates `sub/app.log` to `app.log.1` and starts a new one during the turn: both are "changed while
    this turn ran", unticked, left by the default undo. Ticked, undo puts the old log back and moves the new one's
    version to the Trash; the rotated one is a new file, so it stays."""
    (ws / "sub" / "app.log").write_text("the log so far, before the turn\n")
    await tool_write(16, ws, ws / "plan.md", "the turn's")
    (ws / "sub" / "app.log").rename(ws / "sub" / "app.log.1")
    (ws / "sub" / "app.log").write_text("a new log\n")
    await _finish(16)
    assert _listed(16, "changed") == ["sub/app.log"] and _listed(16, "new") == ["sub/app.log.1"]
    left = (await checkpoints.restore_files(16))["runs"][0]
    assert sorted(left["left"]) == ["sub/app.log", "sub/app.log.1"] and (ws / "sub" / "app.log.1").exists()
    out = (await checkpoints.restore_files(16, add=[(str(ws), "sub/app.log")]))["runs"][0]
    assert (ws / "sub" / "app.log").read_text() == "the log so far, before the turn\n"
    assert (ws / "sub" / "app.log.1").exists() and "sub/app.log" in out["trash"]


# ── certain ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_read_only_steps_have_no_window(ws):
    (ws / "history.log").write_text("v1")
    await checkpoints.ensure(20, [ws])
    await _command(20, ws, "cat history.log", during=lambda: (ws / "history.log").write_text("v2"))
    await _finish(20, attached=[str(ws / "history.log")])        # sent, but it existed: not certain
    assert _by(20) == {"history.log": "changed"}


async def test_an_output_is_certain_and_the_same_file_changed_after_the_command_is_not(ws):
    for name in ("out.txt", "later.bin"):
        (ws / name).write_text("before")
    await checkpoints.ensure(21, [ws])
    await _command(21, ws, "sed -n p notes.md > out.txt", during=lambda: (ws / "out.txt").write_text("copied"))
    _pause()
    (ws / "notes.md").write_text("the user's own edit, after the command")
    await _command(21, ws, "curl -o later.bin https://example.invalid/x")
    _pause()
    (ws / "later.bin").write_bytes(b"made after that command's run")
    await _finish(21)
    assert _by(21) == {"out.txt": "named", "notes.md": "changed", "later.bin": "changed"}


async def test_certain_is_only_a_file_tools_write_or_a_named_output_in_its_own_window(ws):
    """The first heading carries the weight: a file tool's write, and of the saved files a command's named output (a
    glob, a move's source, an `rm -r`'s files) inside that command's own run. Nothing else: not a new file a command
    made, not an attachment, not a deletion named by a command when its folder changed again later."""
    (ws / "photos").mkdir()
    for name in ("a.jpg", "b.jpg"):
        (ws / "photos" / name).write_bytes(b"photo " + name.encode())
    (ws / "dist2" / "data").mkdir(parents=True)
    (ws / "dist2" / "data" / "x.txt").write_text("x")
    (ws / "logs").mkdir()
    (ws / "logs" / "old.log").write_text("old")

    def move():
        (ws / "photos" / "Images").mkdir()
        for name in ("a.jpg", "b.jpg"):
            (ws / "photos" / name).rename(ws / "photos" / "Images" / name)
    await tool_write(22, ws, ws / "plan.md", "written by write_file")
    await _command(22, ws / "photos", "mkdir Images && mv *.jpg Images/", during=move)
    await _command(22, ws, "rm -rf dist2/data", during=lambda: shutil.rmtree(ws / "dist2" / "data"))
    await _command(22, ws, "rm logs/old.log", during=lambda: (ws / "logs" / "old.log").unlink())
    _pause()
    (ws / "logs" / "new.log").write_text("another program, later, in the same folder")
    (ws / "summary.pdf").write_bytes(b"made with no command, then attached")
    await _finish(22, attached=["summary.pdf"])
    assert _by(22) == {"plan.md": "wrote", "photos/a.jpg": "named", "photos/b.jpg": "named",
                       "photos/Images/a.jpg": "changed", "photos/Images/b.jpg": "changed", "dist2/data/x.txt": "named",
                       "logs/old.log": "changed", "logs/new.log": "changed", "summary.pdf": "changed"}
    assert checkpoints.changes(22, 0)["paths"][0]["group"] == "certain"
    assert checkpoints.group("sent") == "changed"


async def test_certain_never_takes_another_file_of_the_same_name_or_folder(ws):
    """#1094 high review 2: during `cp weekly.md Reports/` another program rewrites `Reports/history.csv`; during
    `curl -o data.json` it writes `cache/data.json`. Only the copied name and the exact output are certain."""
    (ws / "Reports").mkdir()
    (ws / "Reports" / "history.csv").write_text("v1")
    (ws / "cache").mkdir()
    (ws / "weekly.md").write_text("the report")
    for name in ("Reports/weekly.md", "data.json", "cache/data.json"):
        (ws / name).write_text("before")

    def copy_while_the_program_writes():
        shutil.copy(ws / "weekly.md", ws / "Reports" / "weekly.md")
        (ws / "Reports" / "history.csv").write_text("v2 from the program")

    def download_while_the_program_writes():
        (ws / "data.json").write_text("{}")
        (ws / "cache" / "data.json").write_text("the program's cache")
    await checkpoints.ensure(24, [ws])
    await _command(24, ws, "cp weekly.md Reports/", during=copy_while_the_program_writes)
    await _command(24, ws, "curl -o data.json https://example.invalid/d", during=download_while_the_program_writes)
    await _finish(24)
    by = _by(24)
    assert (by["Reports/weekly.md"], by["data.json"]) == ("named", "named")
    assert (by["Reports/history.csv"], by["cache/data.json"]) == ("changed", "changed")


async def test_the_list_puts_the_certain_ones_first(ws):
    (ws / "z.log").write_text("v1")
    await checkpoints.ensure(23, [ws], written=ws / "notes.md")
    (ws / "z.log").write_text("v2")
    (ws / "notes.md").write_text("mine")
    await _finish(23)
    assert [(p["path"], p["group"]) for p in checkpoints.changes(23, 0)["paths"]] == [
        ("notes.md", "certain"), ("z.log", "changed")]


# ── the old ways and the Trash ───────────────────────────────────────────────────────────────────────────────────

async def test_a_run_recorded_before_v0166_keeps_its_list_and_its_undo(ws):
    await checkpoints.ensure(30, [ws])
    (ws / "notes.md").write_text("after")
    (ws / "new.txt").write_text("new")
    await _finish(30)
    data = checkpoints.manifest(30)
    for entry in data["roots"]:
        entry.pop("by")                                      # as v0.1.65 wrote it
        entry.pop("units")
    checkpoints._save(30, data)
    found = checkpoints.changes(30, 0)
    assert found["legacy"] is True and found["paths"][0] == {"folder": str(ws), "path": "new.txt", "kind": "made"}
    box = checkpoints.summary(30, 0)
    assert box["changed"] == 1 and box["created"] == 1 and not any(box["listed"].values())
    await checkpoints.restore_files(30, [(str(ws), "notes.md")])   # a keep never applies to an old run: all of it
    assert (ws / "notes.md").read_text() == "before" and not (ws / "new.txt").exists()


async def test_undo_never_destroys_the_version_it_replaces(ws, tmp_path):
    await checkpoints.ensure(31, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    (ws / "notes.md").write_text("another writer's, later")
    await _finish(31)
    out = await checkpoints.restore_files(31)
    assert (ws / "notes.md").read_text() == "before" and out["runs"][0]["replaced"] == ["notes.md"]
    assert (tmp_path / "home" / ".Trash" / "Arslan undo notes.md").read_text() == "another writer's, later"


async def test_a_trash_move_that_fails_never_lets_the_replace_go_on(ws, monkeypatch):
    await checkpoints.ensure(32, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(32)

    def no_trash(root, rel, held=None):
        raise OSError("the Trash said no")
    monkeypatch.setattr(checkpoints, "_trash_inside", no_trash)
    out = await checkpoints.restore_files(32)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_folder_swapped_under_the_undo_stops_it(ws, monkeypatch):
    await checkpoints.ensure(33, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(33)
    monkeypatch.setattr(checkpoints, "_same_folder", lambda path, opened: False)
    out = await checkpoints.restore_files(33)
    assert out["runs"][0]["failed"] == ["notes.md"] and (ws / "notes.md").read_text() == "the turn's"


async def test_a_folder_swapped_after_the_trash_move_leaves_the_version_in_the_trash(ws, monkeypatch, tmp_path):
    """#1094 high review 1: the version is in the Trash when the second check finds the folder swapped. #1161: it is
    never moved back out of the Trash (a rename by name moves whatever is there now); the result names where it is,
    and neither folder gets anything."""
    await checkpoints.ensure(35, [ws], written=ws / "sub" / "a.txt")
    (ws / "sub" / "a.txt").write_text("the turn's")
    await _finish(35)
    real, calls = checkpoints._same_folder, []

    def swap_on_the_second_check(path, opened):
        calls.append(path)
        if len(calls) == 2:
            (ws / "sub").rename(ws / "sub-moved")
            (ws / "sub").mkdir()
        return real(path, opened)
    monkeypatch.setattr(checkpoints, "_same_folder", swap_on_the_second_check)
    out = (await checkpoints.restore_files(35))["runs"][0]
    trashed = tmp_path / "home" / ".Trash" / "Arslan undo a.txt"
    assert out["failed"] == ["sub/a.txt"] and out["in_trash"] == {"sub/a.txt": str(trashed)}
    assert trashed.read_text() == "the turn's"
    assert not (ws / "sub-moved" / "a.txt").exists() and not (ws / "sub" / "a.txt").exists()


async def test_a_version_that_cant_come_back_is_named_where_it_is_in_the_trash(ws, monkeypatch, tmp_path):
    """#1094 high review 1: when the move back can't happen (something is at the path now: never overwritten), the
    result names the version's place in the Trash."""
    await checkpoints.ensure(36, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(36)
    real, calls = checkpoints._same_folder, []

    def something_appears_then_a_swap(path, opened):
        calls.append(path)
        if len(calls) == 2:
            (ws / "notes.md").write_text("another writer, in the moment between")
            return False
        return real(path, opened)
    monkeypatch.setattr(checkpoints, "_same_folder", something_appears_then_a_swap)
    out = (await checkpoints.restore_files(36))["runs"][0]
    assert out["failed"] == ["notes.md"]
    assert out["in_trash"] == {"notes.md": str(tmp_path / "home" / ".Trash" / "Arslan undo notes.md")}
    assert (tmp_path / "home" / ".Trash" / "Arslan undo notes.md").read_text() == "the turn's"
    assert (ws / "notes.md").read_text() == "another writer, in the moment between"


async def test_a_replace_that_fails_leaves_the_version_in_the_trash_and_moves_nothing_back(ws, monkeypatch, tmp_path):
    """#1161 (the old `_move_back`): the put-back's replace fails after the version at the path went to the Trash. It
    stays there, named in the result, and nothing is moved out of the Trash into the work folder."""
    await checkpoints.ensure(37, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(37)
    real = os.replace

    def the_put_back_fails(src, dst, *args, **kwargs):
        if str(dst) == "notes.md":
            raise OSError(5, "the disk said no")
        return real(src, dst, *args, **kwargs)
    monkeypatch.setattr(checkpoints.os, "replace", the_put_back_fails)
    out = (await checkpoints.restore_files(37))["runs"][0]
    trashed = tmp_path / "home" / ".Trash" / "Arslan undo notes.md"
    assert out["failed"] == ["notes.md"] and out["in_trash"] == {"notes.md": str(trashed)}
    assert trashed.read_text() == "the turn's" and not (ws / "notes.md").exists()


async def test_an_unconfirmed_trash_move_stops_that_paths_undo(ws, monkeypatch, tmp_path):
    """#1161, the audit's seam on undo: right after the rename, the item in the Trash is swapped for a foreign file.
    The put-back fails closed (no replace), the result says the name is unconfirmed, and the work folder gets
    nothing from the Trash."""
    from server.services import delete_to_trash
    await checkpoints.ensure(38, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(38)
    real = delete_to_trash._rename_excl

    def rename_then_swap(src, name, dst, target):
        real(src, name, dst, target)
        trash = tmp_path / "home" / ".Trash"
        os.rename(trash / target, trash / f"{target}-aside")
        (trash / target).write_text("FOREIGN")
    monkeypatch.setattr(delete_to_trash, "_rename_excl", rename_then_swap)
    before = sorted(os.listdir(ws))
    out = (await checkpoints.restore_files(38))["runs"][0]
    trashed = os.path.realpath(tmp_path / "home") + "/.Trash/Arslan undo notes.md"
    assert out["failed"] == ["notes.md"] and out["unconfirmed"] == {"notes.md": trashed} and out["in_trash"] == {}
    assert "notes.md" not in out["restored"] and "notes.md" not in out["replaced"]
    assert sorted(os.listdir(ws)) == [name for name in before if name != "notes.md"]    # no replace, nothing back


async def test_a_long_name_still_goes_to_the_trash(ws, tmp_path):
    name = "n" * 240 + ".txt"                                      # 244 bytes: with the prefix, over 255
    await checkpoints.ensure(34, [ws], written=ws / name)
    (ws / name).write_text("made by the turn")
    made_by_a_tool(34, ws / name)
    await _finish(34)
    out = await checkpoints.restore_files(34)
    assert out["runs"][0]["trashed"] == [name] and out["runs"][0]["failed"] == []
    (kept,) = _trash(tmp_path)
    assert len(kept.encode()) <= 255 and kept.startswith("Arslan undo nnn")


# ── the reads table ──────────────────────────────────────────────────────────────────────────────────────────────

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


@pytest.mark.parametrize("command, outputs", [
    ("sort -o out.txt in.txt", ["out.txt"]), ("tar -cf a.tar src", ["a.tar"]),
    ("cp src.txt dst.txt", ["dst.txt", "dst.txt/src.txt"]), ("cp weekly.md Reports/", ["Reports/", "Reports/weekly.md"]),
    ("rsync -a src/ dst/", ["dst/"]), ("sed -n p history.log > out.txt", ["out.txt"]),
    ("xxd -r dump.hex out.bin", ["out.bin"]), ("python3 report.py -o Reports/weekly.md", ["Reports/weekly.md"]),
    ("npx prettier --write src/", []), ("unzip pkg.zip", []),
])
def test_readers_name_only_what_they_write(command, outputs):
    assert checkpoints._read_command(command)["outputs"] == outputs



# ── #1161 review round 1 ──────────────────────────────────────────────────────────────────────────────────────────

def _swap(a, b):
    """Exchange two names (three renames: the seams below are fixed points, not a race)."""
    os.rename(a, f"{a}.swap")
    os.rename(b, a)
    os.rename(f"{a}.swap", b)


async def test_a_folder_swapped_away_and_back_moves_and_replaces_in_the_same_folder(ws, monkeypatch, tmp_path):
    """P3-1 (A-B-A): the folder is swapped away right after the first check and back before the second. The Trash
    move used to open it again by path, so it moved the decoy's file while the replace destroyed the turn's version,
    and the report said that version was in the Trash. Now both go through `_put_back`'s own descriptor."""
    await checkpoints.ensure(39, [ws], written=ws / "sub" / "a.txt")
    (ws / "sub" / "a.txt").write_text("the turn's")
    await _finish(39)
    (ws / "decoy").mkdir()
    (ws / "decoy" / "a.txt").write_text("DECOY")
    real, calls = checkpoints._same_folder, []

    def aba(path, opened):
        calls.append(1)
        if len(calls) == 1:
            verdict = real(path, opened)
            _swap(ws / "sub", ws / "decoy")
            return verdict
        _swap(ws / "sub", ws / "decoy")
        return real(path, opened)
    monkeypatch.setattr(checkpoints, "_same_folder", aba)
    out = (await checkpoints.restore_files(39))["runs"][0]
    trash = tmp_path / "home" / ".Trash"
    assert (ws / "decoy" / "a.txt").read_text() == "DECOY"
    assert (trash / out["trash"]["sub/a.txt"]).read_text() == "the turn's"


def test_undo_never_follows_a_folder_swapped_for_a_link_elsewhere(tmp_path, monkeypatch):
    """M7: undo's own Trash move with a folder of the path swapped for a link to an unrelated folder holding an item of
    the same name: refused, nothing there moves, nothing here either."""
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    (S / "work" / "p").mkdir(parents=True)
    (S / "work" / "p" / "x").write_text("the run's")
    (S / "unrelated").mkdir()
    (S / "unrelated" / "x").write_text("someone else's")
    os.symlink(S / "unrelated", S / "work" / "q")
    _swap(S / "work" / "p", S / "work" / "q")
    with pytest.raises(OSError):
        checkpoints._trash_inside(S / "work", "p/x")
    assert (S / "unrelated" / "x").read_text() == "someone else's" and (S / "work" / "q" / "x").exists()
    assert not (tmp_path / "home" / ".Trash").exists() or not os.listdir(tmp_path / "home" / ".Trash")


async def test_an_unconfirmed_git_move_is_recorded_and_its_saved_git_not_moved_in(repo, monkeypatch, tmp_path):
    """M12: undo's `.git` move to the Trash, swapped there right after the rename: `.git` is named unconfirmed, and
    the saved repository isn't moved in (no `.git` here now: the user restores it)."""
    from server.services import delete_to_trash

    def change():
        (repo / "notes.md").write_text("after")
        _git(repo, "commit", "-q", "-am", "by the run")
    await _run(12, repo, change)
    real = delete_to_trash._rename_excl

    def rename_then_swap(src, name, dst, target):
        real(src, name, dst, target)
        if name == ".git":
            trash = tmp_path / "home" / ".Trash"
            os.rename(trash / target, trash / f"{target}-aside")
            (trash / target).write_text("FOREIGN")
    monkeypatch.setattr(delete_to_trash, "_rename_excl", rename_then_swap)
    out = (await checkpoints.restore_files(12, every=True))["runs"][0]
    assert out["git"] == "failed" and os.path.basename(out["unconfirmed"][".git"]) == "Arslan undo .git"
    assert not os.path.lexists(repo / ".git")


async def test_a_disk_with_no_trash_fails_that_path_and_says_why(ws, monkeypatch):
    """The user's "A": undo on a disk with no Trash Arslan can use fails for that path, says so (`no_trash`), and
    copies nothing anywhere."""
    from server.services import delete_to_trash
    await checkpoints.ensure(40, [ws], written=ws / "notes.md")
    (ws / "notes.md").write_text("the turn's")
    await _finish(40)

    def no_trash(path):
        raise delete_to_trash.NoTrash(2, "this disk has no Trash, so nothing was moved", str(path))
    monkeypatch.setattr(delete_to_trash, "trash_folder", no_trash)
    out = (await checkpoints.restore_files(40))["runs"][0]
    assert out["failed"] == ["notes.md"] and out["no_trash"] == ["notes.md"]
    assert (ws / "notes.md").read_text() == "the turn's"


def test_a_trash_that_cant_be_opened_to_read_is_opened_for_search(tmp_path, monkeypatch):
    """The real-Mac question (not measured): macOS's privacy protection may refuse an app without Full Disk Access a
    read open of ~/.Trash. The move then opens it for search only (O_SEARCH), all a rename into it needs."""
    from server.services import delete_to_trash, root_pin
    (tmp_path / "home" / ".Trash").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    real = root_pin.open_folder
    trash = os.path.realpath(tmp_path / "home" / ".Trash")

    def tcc(path):
        if path == trash:
            raise PermissionError(1, "Operation not permitted")
        return real(path)
    monkeypatch.setattr(root_pin, "open_folder", tcc)
    (tmp_path / "x.txt").write_text("x")
    if not getattr(os, "O_SEARCH", 0):
        pytest.skip("no O_SEARCH here")
    folder = delete_to_trash._open_held(tmp_path)           # the mover that stays (undo's; v0.1.66 removed SMART-8)
    try:
        delete_to_trash.into_trash(folder, "x.txt")
    finally:
        os.close(folder)
    assert (Path(trash) / "x.txt").read_text() == "x"
