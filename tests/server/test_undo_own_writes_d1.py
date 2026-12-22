# ruff: noqa: F811 — `ws` is the restore tests' fixture, taken by name
"""v0.1.66-beta.4, the user's decision D1 of 2026-12-12 (reverses 2026-12-02): "Undo this turn" puts back by default
only what the turn certainly wrote (checkpoints.CERTAIN: a file tool's write, a command's named output), as Claude Code
rewinds only its own file edits. Everything else that changed in the folder while the turn ran is listed, unticked and
not undone unless the user ticks it. Later runs undone first follow the same rule. A large folder that appeared during
the turn (a fresh clone) is one row with a count. Synthetic folders and names only; the "outside process" is the test.
"""
import pytest

from server.services import checkpoints
from tests.server.test_s3a_checkpoint_restore import _plenty_of_disk, _trash, ws  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("_plenty_of_disk")


async def _turn(run_id, ws, *, wrote=(), outside=()):
    """A turn whose file tool writes `wrote` while an outside process writes `outside` ({name: text} each)."""
    await checkpoints.ensure(run_id, [ws])
    for name, text in dict(wrote).items():
        await checkpoints.ensure(run_id, [ws], written=ws / name)          # as write_file does, before writing
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    for name, text in dict(outside).items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    await checkpoints.finish(run_id)


async def test_default_undo_puts_back_what_the_turn_wrote_and_leaves_the_outside_change(ws):
    (ws / "a.txt").write_text("a before")
    (ws / "b.txt").write_text("b before")
    await _turn(1, ws, wrote={"a.txt": "a by the turn"}, outside={"b.txt": "b by another program"})
    box = checkpoints.summary(1, 0)
    assert [r["path"] for r in box["listed"]["certain"]] == ["a.txt"]
    assert [r["path"] for r in box["listed"]["changed"]] == ["b.txt"]
    assert box["changed"] == 1 and box["created"] == 0          # what the default undo puts back
    run = (await checkpoints.restore_files(1))["runs"][0]
    assert (ws / "a.txt").read_text() == "a before"
    assert (ws / "b.txt").read_text() == "b by another program"
    assert run["restored"] == ["a.txt"] and run["left"] == ["b.txt"]


async def test_ticking_the_outside_change_puts_back_both_with_replaced_versions_in_the_trash(ws, tmp_path):
    (ws / "a.txt").write_text("a before")
    (ws / "b.txt").write_text("b before")
    await _turn(2, ws, wrote={"a.txt": "a by the turn"}, outside={"b.txt": "b by another program"})
    run = (await checkpoints.restore_files(2, add=[(str(ws), "b.txt")]))["runs"][0]
    assert (ws / "a.txt").read_text() == "a before" and (ws / "b.txt").read_text() == "b before"
    assert sorted(run["restored"]) == ["a.txt", "b.txt"] and run["left"] == []
    assert _trash(tmp_path) == ["Arslan undo a.txt", "Arslan undo b.txt"]


async def test_a_left_change_can_still_be_ticked_by_a_later_undo(ws):
    (ws / "a.txt").write_text("a before")
    (ws / "b.txt").write_text("b before")
    await _turn(3, ws, wrote={"a.txt": "by the turn"}, outside={"b.txt": "by another program"})
    await checkpoints.restore_files(3)
    box = checkpoints.summary(3, 0)
    assert box["partly"] is True and [r["path"] for r in box["listed"]["changed"]] == ["b.txt"]
    await checkpoints.restore_files(3, add=[(str(ws), "b.txt")])
    assert (ws / "b.txt").read_text() == "b before" and checkpoints.manifest(3)["restored_at"]


async def test_unticking_the_turns_own_write_leaves_it(ws):
    (ws / "a.txt").write_text("a before")
    await _turn(4, ws, wrote={"a.txt": "by the turn", "c.txt": "new by the turn"})
    run = (await checkpoints.restore_files(4, [(str(ws), "a.txt")]))["runs"][0]
    assert (ws / "a.txt").read_text() == "by the turn" and not (ws / "c.txt").exists()
    assert run["trashed"] == ["c.txt"] and run["left"] == ["a.txt"]


async def test_a_later_run_undone_first_puts_back_only_its_own_writes(ws):
    """The later run is undone first, and by the same rule: its file tool's write goes back, a file another program
    changed while it ran stays, unless the user ticked that path for this undo."""
    (ws / "a.txt").write_text("a before")
    (ws / "d.txt").write_text("d before")
    await _turn(5, ws, wrote={"a.txt": "a by turn 5"})
    await _turn(6, ws, wrote={"a.txt": "a by turn 6"}, outside={"d.txt": "d by another program"})
    out = await checkpoints.restore_files(5)
    assert out["later"] == [6]
    later = out["runs"][0]
    assert later["run_id"] == 6 and later["restored"] == ["a.txt"] and later["left"] == ["d.txt"]
    assert (ws / "a.txt").read_text() == "a before" and (ws / "d.txt").read_text() == "d by another program"


async def test_a_path_ticked_for_this_undo_goes_back_in_the_later_run_too(ws):
    (ws / "d.txt").write_text("d before")
    await _turn(7, ws, wrote={"x.txt": "x"}, outside={"d.txt": "d during 7"})
    await _turn(8, ws, wrote={"y.txt": "y"}, outside={"d.txt": "d during 8"})
    await checkpoints.restore_files(7, add=[(str(ws), "d.txt")])
    assert (ws / "d.txt").read_text() == "d before"


async def test_a_large_new_folder_is_one_row_with_a_count(ws, monkeypatch, tmp_path):
    """A clone that appeared during the turn: one row (`dir/`, count) that can't be ticked, since nothing shows the turn
    made it. One a file tool wrote is the turn's: every file in it goes to the Trash and its folders go when empty."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    cloned = {f"clone/src/f{i}.py": "x" for i in range(6)} | {"clone/README": "r"}
    await _turn(9, ws, wrote={"notes.md": "by the turn"}, outside=cloned)
    box = checkpoints.summary(9, 0)
    [row] = box["listed"]["new"]
    assert (row["path"], row["kind"], row["count"]) == ("clone/", "made", 7) and box["counts"]["new"] == 1
    run = (await checkpoints.restore_files(9))["runs"][0]
    assert (ws / "clone" / "README").exists() and run["restored"] == ["notes.md"] and run["trashed"] == []
    assert len(run["left"]) == 7
    await _turn(10, ws, wrote={"other.md": "by the turn", **{f"clone2/f{i}": "x" for i in range(6)}})
    assert [row["path"] for row in checkpoints.summary(10, 0)["listed"]["certain"]] == ["clone2/", "other.md"]
    run = (await checkpoints.restore_files(10))["runs"][0]
    assert not (ws / "clone2").exists() and len(run["trashed"]) == 7


async def test_a_small_new_folder_is_listed_file_by_file(ws, monkeypatch):
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    await _turn(11, ws, outside={"small/a": "1", "small/b": "2"})
    assert [r["path"] for r in checkpoints.summary(11, 0)["listed"]["new"]] == ["small/a", "small/b"]


async def test_every_puts_back_everything_that_changed(ws):
    (ws / "b.txt").write_text("b before")
    await _turn(12, ws, wrote={"a.txt": "a"}, outside={"b.txt": "b by another program"})
    run = (await checkpoints.restore_files(12, every=True))["runs"][0]
    assert (ws / "b.txt").read_text() == "b before" and not (ws / "a.txt").exists() and run["left"] == []


# ── #1298 high review ────────────────────────────────────────────────────────────────────────────────────────────────

async def _clone_turn(run_id, ws, folder, *, also=None):
    """A turn whose file tool writes `notes.md` while another program fills `folder` with six new files."""
    await _turn(run_id, ws, wrote={"notes.md": f"by turn {run_id}"},
                outside={**{f"{folder}/f{i}": "x" for i in range(6)}, **(also or {})})


async def test_a_folder_row_never_reaches_a_move_into_that_folder(ws, monkeypatch):
    """(a) A move from outside into the new folder is its own (unticked) move row; undoing the folder leaves it."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    (ws / "old.cfg").write_text("a config moved by another program")
    for i in range(6):
        await checkpoints.ensure(20, [ws], written=ws / "clone" / "src" / f"f{i}")
        (ws / "clone" / "src").mkdir(parents=True, exist_ok=True)
        (ws / "clone" / "src" / f"f{i}").write_text("x")
    (ws / "old.cfg").rename(ws / "clone" / "moved.cfg")
    await checkpoints.finish(20)
    assert {"kind": "move", "paths": ["clone/moved.cfg", "old.cfg"]} in checkpoints.manifest(20)["roots"][0]["units"]
    run = (await checkpoints.restore_files(20))["runs"][0]
    assert (ws / "clone" / "moved.cfg").exists() and not (ws / "old.cfg").exists()
    assert sorted(run["left"]) == ["clone/moved.cfg", "old.cfg"] and len(run["trashed"]) == 6


async def test_a_folder_row_reaches_only_its_own_files_in_a_later_run(ws, monkeypatch):
    """(b) Turn 21's folder row stands for turn 21's files only: unticked, they stay, and what turn 22 wrote in that
    folder, which turn 21's box never showed, goes back as turn 22's own; what another program made there stays."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    await _turn(21, ws, wrote={f"clone/f{i}": "x" for i in range(6)})
    await _turn(22, ws, wrote={"clone/more.md": "by turn 22"}, outside={"clone/late.txt": "another program's"})
    await checkpoints.restore_files(21, keep=[(str(ws), "clone/")])
    assert (ws / "clone" / "late.txt").read_text() == "another program's"
    assert (ws / "clone" / "f0").exists() and not (ws / "clone" / "more.md").exists()


@pytest.mark.parametrize("row", ["src/", "clone/", "/"])
async def test_a_folder_row_that_isnt_one_of_this_runs_rows_is_refused(ws, monkeypatch, row):
    """(c) A `dir/` that isn't a folder row of this run in that group (any prefix an API client sends; `clone/` here is
    a changed row, so `keep` can't name it) is refused, and nothing changes."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    (ws / "src").mkdir()
    (ws / "src" / "main.py").write_text("before")
    await _clone_turn(23, ws, "clone", also={"src/main.py": "another program's"})
    with pytest.raises(checkpoints.Refused) as caught:
        await checkpoints.restore_files(23, keep=[(str(ws), row)])
    assert caught.value.code == "not_listed"
    assert (ws / "src" / "main.py").read_text() == "another program's" and (ws / "notes.md").read_text() == "by turn 23"
    assert checkpoints.manifest(23).get("restore") is None
    if row != "clone/":
        with pytest.raises(checkpoints.Refused):
            await checkpoints.restore_files(23, add=[(str(ws), row)])


async def test_a_move_with_one_certain_half_goes_back_whole_losing_only_a_name_never_content(ws):
    """write_file makes `b.txt` with the old content of `a.txt`, which another program deleted: one move, certain
    because one half is (the promotion in `_groups`); the default undo trashes `b.txt` and brings `a.txt` back."""
    (ws / "a.txt").write_text("the old content")
    await checkpoints.ensure(24, [ws], written=ws / "b.txt")
    (ws / "b.txt").write_text("the old content")
    (ws / "a.txt").unlink()
    await checkpoints.finish(24)
    entry = checkpoints.manifest(24)["roots"][0]
    assert entry["by"] == {"a.txt": "changed", "b.txt": "wrote"}
    assert entry["units"] == [{"kind": "move", "paths": ["a.txt", "b.txt"]}]
    assert [r["path"] for r in checkpoints.summary(24, 0)["listed"]["certain"]] == ["a.txt", "b.txt"]
    run = (await checkpoints.restore_files(24))["runs"][0]
    assert (ws / "a.txt").read_text() == "the old content" and not (ws / "b.txt").exists()
    assert run["left"] == []


async def test_git_is_never_certain_even_when_a_file_tool_wrote_inside_it(ws):
    """`.git` goes back only when ticked: a file tool's write inside it doesn't make the repository certain."""
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True, capture_output=True)
    await checkpoints.ensure(25, [ws], written=ws / ".git" / "description")
    (ws / ".git" / "description").write_text("the turn's")
    await checkpoints.finish(25)
    assert checkpoints.manifest(25)["roots"][0]["by"][".git/description"] == "wrote"
    box = checkpoints.summary(25, 0)
    assert box["listed"]["certain"] == [] and [r["path"] for r in box["listed"]["changed"]] == [".git"]
    run = (await checkpoints.restore_files(25))["runs"][0]
    assert run["git"] is None and ".git" in run["left"]
    assert (ws / ".git" / "description").read_text() == "the turn's"


async def test_add_of_a_folder_that_existed_before_selects_nothing(ws):
    """(d) `d/` names only this run's collapsed new-folder rows: on a folder that was there before, `add` is refused
    and nothing goes back, not even the turn's own write."""
    (ws / "d").mkdir()
    (ws / "d" / "x.txt").write_text("before")
    await _turn(26, ws, wrote={"notes.md": "by turn 26"}, outside={"d/x.txt": "another program's", "d/y.txt": "new"})
    with pytest.raises(checkpoints.Refused) as caught:
        await checkpoints.restore_files(26, add=[(str(ws), "d/")])
    assert caught.value.code == "not_listed"
    assert (ws / "d" / "x.txt").read_text() == "another program's" and (ws / "d" / "y.txt").exists()
    assert (ws / "notes.md").read_text() == "by turn 26"
