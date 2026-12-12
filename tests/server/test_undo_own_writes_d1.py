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


async def test_a_large_new_folder_is_one_row_with_a_count_and_one_tick(ws, monkeypatch, tmp_path):
    """A clone that appeared during the turn: one row (`dir/`, count), not undone by default; ticked, every file in it
    goes to the Trash and its folders go when empty."""
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    cloned = {f"clone/src/f{i}.py": "x" for i in range(6)} | {"clone/README": "r"}
    await _turn(9, ws, wrote={"notes.md": "by the turn"}, outside=cloned)
    box = checkpoints.summary(9, 0)
    [row] = box["listed"]["changed"]
    assert (row["path"], row["kind"], row["count"]) == ("clone/", "made", 7) and box["counts"]["changed"] == 1
    run = (await checkpoints.restore_files(9))["runs"][0]
    assert (ws / "clone" / "README").exists() and run["restored"] == ["notes.md"] and run["trashed"] == []
    assert len(run["left"]) == 7
    # A fresh undo of an identical turn, ticking the folder's row.
    await _turn(10, ws, wrote={"other.md": "by the turn"}, outside={f"clone2/f{i}": "x" for i in range(6)})
    run = (await checkpoints.restore_files(10, add=[(str(ws), "clone2/")]))["runs"][0]
    assert not (ws / "clone2").exists() and len(run["trashed"]) == 7


async def test_a_small_new_folder_is_listed_file_by_file(ws, monkeypatch):
    monkeypatch.setattr(checkpoints, "TREE_MIN", 5)
    await _turn(11, ws, outside={"small/a": "1", "small/b": "2"})
    assert [r["path"] for r in checkpoints.summary(11, 0)["listed"]["changed"]] == ["small/a", "small/b"]


async def test_every_puts_back_everything_that_changed(ws):
    (ws / "b.txt").write_text("b before")
    await _turn(12, ws, wrote={"a.txt": "a"}, outside={"b.txt": "b by another program"})
    run = (await checkpoints.restore_files(12, every=True))["runs"][0]
    assert (ws / "b.txt").read_text() == "b before" and not (ws / "a.txt").exists() and run["left"] == []
