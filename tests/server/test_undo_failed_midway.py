"""An undo that meets a file or a folder it can't read goes on with the rest: what went back is recorded, what didn't is
named, and another undo brings it back once it can be read."""
import os
from pathlib import Path

import pytest

from server.services import checkpoints
from tests.server.test_undo_linked_above import _command, _store, _turn, top  # noqa: F401 -- fixtures

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
NAMES = ("a.txt", "b.txt", "sub/c.txt")


def _as_before(root: Path) -> list[str]:
    return [n for n in NAMES if (root / n).is_file() and os.access(root / n, os.R_OK)
            and (root / n).read_text() == f"the user's {n}"]


@pytest.mark.parametrize("closed, stays", [("b.txt", "b.txt"), ("sub", "sub/c.txt")])
async def test_the_rest_goes_back_and_another_undo_brings_back_what_couldnt(top, closed, stays):  # noqa: F811
    await _turn(5, top, "rm a.txt; echo model > b.txt; echo model > sub/c.txt")
    mode = (top / closed).stat().st_mode & 0o777
    (top / closed).chmod(0)
    try:
        [out] = (await checkpoints.restore_files(5, every=True))["runs"]
    finally:
        (top / closed).chmod(mode)
    back = [n for n in NAMES if n != stays]
    assert (out["failed"], sorted(out["restored"]), out["user_changed"]) == ([stays], back, [])
    data = checkpoints.manifest(5)
    assert data["restored_paths"] == back and data.get("restore_failed_at") and not data.get("restored_at")
    assert _as_before(top) == back
    [again] = (await checkpoints.restore_files(5, every=True))["runs"]
    assert (again["failed"], again["restored"], again["user_changed"]) == ([], [stays], [])
    assert _as_before(top) == list(NAMES) and checkpoints.manifest(5).get("restored_at")


async def test_a_move_with_a_side_that_cant_be_read_stays_whole(top):  # noqa: F811
    (top / "moved.txt").write_text("the user's other")
    await _turn(5, top, "mv a.txt moved.txt; rm b.txt")
    (top / "moved.txt").chmod(0)
    try:
        [out] = (await checkpoints.restore_files(5, every=True))["runs"]
    finally:
        (top / "moved.txt").chmod(0o644)
    assert (out["failed"], out["restored"]) == (["moved.txt"], ["b.txt"])
    assert [unit["paths"] for unit in out["kept_whole"]] == [["a.txt"]] and not (top / "a.txt").exists()
    [again] = (await checkpoints.restore_files(5, every=True))["runs"]
    assert not again["failed"] and _as_before(top) == list(NAMES) and (top / "moved.txt").read_text() == "the user's other"


async def test_nor_does_a_repository_that_cant_be_read_stop_the_rest(top, tmp_path, monkeypatch):  # noqa: F811
    """In one change with files: the folder's labels couldn't be made."""
    other = tmp_path.resolve() / "second"
    other.mkdir()
    (other / "x.txt").write_text("the user's x")
    (top / ".git").mkdir()
    (top / ".git" / "HEAD").write_text("old")

    def broken(*args):
        raise RuntimeError("no labels")
    monkeypatch.setattr(checkpoints, "_labels", broken)
    await _command(5, top, "rm a.txt; echo new > .git/HEAD")
    await _command(5, other, "rm x.txt")
    await checkpoints.finish(5)
    (top / ".git" / "HEAD").chmod(0)
    try:
        [out] = (await checkpoints.restore_files(5, every=True))["runs"]
    finally:
        (top / ".git" / "HEAD").chmod(0o644)
    assert out["git"] == "failed" and out["restored"] == ["x.txt"] and not (top / "a.txt").exists()
    assert [unit["paths"] for unit in out["kept_whole"]] == [["a.txt"]]
    [again] = (await checkpoints.restore_files(5, every=True))["runs"]
    assert again["git"] == "restored" and (top / "a.txt").exists() and (top / ".git" / "HEAD").read_text() == "old"


async def test_a_later_turns_failure_leaves_the_earlier_turns_record_right(top):  # noqa: F811
    """The later one goes back first; the file it couldn't read isn't put back under it either."""
    await _turn(5, top, "rm a.txt; echo model > b.txt")
    await _turn(6, top, "echo later > b.txt; echo later > sub/c.txt")
    (top / "b.txt").chmod(0)
    try:
        later, first = (await checkpoints.restore_files(5, every=True))["runs"]
    finally:
        (top / "b.txt").chmod(0o644)
    assert (later["failed"], later["restored"]) == (["b.txt"], ["sub/c.txt"])
    assert (first["failed"], first["restored"]) == (["b.txt"], ["a.txt"])
    await checkpoints.restore_files(5, every=True)
    assert _as_before(top) == list(NAMES)
