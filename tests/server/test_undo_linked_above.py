"""Undo works in the folder the turn was saved in: reached with no link in any part of its path. A folder above it that
was swapped for a link since leads nowhere: the undo is refused whole, and nothing changes on either side."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from server import config
from server.services import checkpoints, command_sandbox, root_pin
from tests.server.undo_tools import made_by_a_tool


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    data = tmp_path.resolve() / "data"
    monkeypatch.setattr(config, "data_dir", lambda: data)
    monkeypatch.setattr(checkpoints, "_free_bytes", lambda path: 2 * checkpoints.MIN_FREE)
    checkpoints._reset_for_tests()
    yield
    checkpoints._reset_for_tests()


@pytest.fixture
def top(tmp_path) -> Path:
    """The work folder, in a folder `up`, and one of the same name elsewhere."""
    root = tmp_path.resolve() / "up" / "proj"
    (root / "sub").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "sub/c.txt"):
        (root / name).write_text(f"the user's {name}")
    other = _elsewhere(root)
    (other / "sub").mkdir(parents=True)
    (other / "made").mkdir()
    (other / "mine.txt").write_text("not the turn's")
    return root


def _elsewhere(root: Path) -> Path:
    return root.parent.parent / "elsewhere" / root.name


def _swap(root: Path) -> None:
    root.parent.rename(root.parent.with_name("up-old"))
    root.parent.symlink_to(_elsewhere(root).parent)


def _swap_back(root: Path) -> None:
    root.parent.unlink()
    root.parent.with_name("up-old").rename(root.parent)


def _tree(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


async def _command(run_id: int, folder: Path, command: str) -> None:
    await checkpoints.ensure(run_id, [folder])
    started = time.time()
    time.sleep(0.02)
    subprocess.run(["/bin/sh", "-c", command], cwd=folder, check=True)
    await checkpoints.note_command(run_id, folder, started, time.time(), command)


async def _turn(run_id: int, folder: Path, command: str) -> None:
    await _command(run_id, folder, command)
    await checkpoints.finish(run_id)


CHANGE = "rm a.txt && echo model > b.txt && rm -r sub && mkdir made"


async def test_with_a_link_above_it_the_undo_is_refused_and_changes_nothing(top):
    await _turn(5, top, CHANGE)
    await _turn(6, top, "echo more > b.txt")
    _swap(top)
    before, here = _tree(_elsewhere(top)), _tree(top.parent.with_name("up-old"))
    for ask in (checkpoints.restore_files, checkpoints.check_restore):
        with pytest.raises(checkpoints.Refused) as refused:
            await ask(5)
        assert refused.value.code == "moved"
    assert (_tree(_elsewhere(top)), _tree(top.parent.with_name("up-old"))) == (before, here)
    _swap_back(top)                                                       # and nothing was used up by it
    await checkpoints.restore_files(5)
    assert [(top / n).read_text() for n in ("a.txt", "b.txt", "sub/c.txt")] == [
        f"the user's {n}" for n in ("a.txt", "b.txt", "sub/c.txt")]


async def test_a_turn_in_two_folders_is_not_half_undone(top, tmp_path):
    other = tmp_path.resolve() / "second"
    other.mkdir()
    (other / "x.txt").write_text("the user's x")
    await _command(5, other, "rm x.txt")
    await _command(5, top, CHANGE)
    await checkpoints.finish(5)
    _swap(top)
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(5)
    assert not (other / "x.txt").exists()


async def test_nor_when_only_a_later_turn_worked_in_the_folder(top, tmp_path):
    first = tmp_path.resolve() / "first"
    first.mkdir()
    (first / "x.txt").write_text("the user's x")
    await _turn(5, first, "rm x.txt")
    await _command(6, first, "echo y > y.txt")
    await _command(6, top, CHANGE)
    await checkpoints.finish(6)
    _swap(top)
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(5)
    assert not (first / "x.txt").exists()


async def test_a_folder_moved_as_it_is_opened_is_refused(top, monkeypatch):
    await _turn(5, top, CHANGE)
    real, moved = root_pin.open_folder, top.parent.with_name("up-old")

    def then_moved(path):
        fd = real(path)
        if path == str(top):
            top.parent.rename(moved)
        return fd
    monkeypatch.setattr(root_pin, "open_folder", then_moved)
    before = _tree(top.parent)
    with pytest.raises(checkpoints.Refused):
        await checkpoints.restore_files(5)
    assert _tree(moved) == before


async def test_swapped_while_it_is_undone_nothing_is_written_moved_or_removed_elsewhere(top, monkeypatch):
    """After the first look, at any later step: each opens the folder itself."""
    (top / ".git").mkdir()
    (top / ".git" / "HEAD").write_text("old")
    await checkpoints.ensure(5, [top])
    (top / "new.txt").write_text("the tool's")
    made_by_a_tool(5, top / "new.txt")
    await _turn(5, top, CHANGE + " && echo ref > .git/HEAD")
    subprocess.run(["/bin/cp", "-Rp", f"{top}/new.txt", f"{top}/b.txt", f"{top}/.git", str(_elsewhere(top))], check=True)
    before, chain = _tree(_elsewhere(top)), checkpoints._chain

    def then_swapped(*args):
        out = chain(*args)
        _swap(top)
        return out
    monkeypatch.setattr(checkpoints, "_chain", then_swapped)
    folder = str(top)
    [out] = (await checkpoints.restore_files(5, add=[(folder, ".git"), (folder, "b.txt")]))["runs"]
    assert _tree(_elsewhere(top)) == before
    assert set(out["failed"]) >= {"a.txt", "b.txt", "sub/c.txt", "new.txt"} and out["git"] == "failed"
    assert not out["restored"] and not out["trashed"] and not out["trash"]


async def test_a_turn_that_ends_with_a_link_above_its_folder_records_nothing_from_elsewhere(top, tmp_path):
    other = tmp_path.resolve() / "second"
    other.mkdir()
    await _command(5, top, CHANGE)
    await _command(5, other, "echo x > x.txt")
    _swap(top)
    await checkpoints.finish(5)
    one, two = checkpoints.manifest(5)["roots"]
    assert one["finished"] is None and list(two["finished"]) == ["x.txt"]
    _swap_back(top)
    with pytest.raises(checkpoints.Refused) as refused:                   # how it left the folder isn't known
        await checkpoints.restore_files(5)
    assert refused.value.code == "not_finished"


@pytest.mark.parametrize("there", ["at the start", "by the end"])
async def test_nor_when_the_link_comes_or_goes_while_its_folder_is_looked_at(top, monkeypatch, there):
    (_elsewhere(top) / "node_modules").mkdir()
    await _command(5, top, CHANGE)
    entry, real = checkpoints.manifest(5)["roots"][0], checkpoints._finish_root

    def look(*args):
        if there == "by the end":
            _swap(top)
        real(*args)
        if there == "at the start":
            _swap_back(top)
    monkeypatch.setattr(checkpoints, "_finish_root", look)
    if there == "at the start":
        _swap(top)
    await checkpoints.finish(5)
    assert checkpoints.manifest(5)["roots"] == [entry]


async def test_nor_when_a_command_that_outlived_the_turn_ends(top):
    await _turn(5, top, CHANGE)
    data = checkpoints.manifest(5)
    roots = data["roots"]
    data["commands"].append({"cwd": str(top), "start": time.time(), "end": time.time() + 60, "may_write": True})
    _swap(top)
    checkpoints._amend(5, data)
    assert data["own_bytes"] and checkpoints.manifest(5)["roots"] == roots


async def test_a_diff_reads_no_file_elsewhere(top, monkeypatch):
    (_elsewhere(top) / "b.txt").write_text("SECRET")
    await _turn(5, top, "echo model > b.txt")
    real = checkpoints._read_side

    def swapped_first(base, parts):
        if parts[-2:] == ("proj", "b.txt") or base == top:
            _swap(top)
        return real(base, parts)
    monkeypatch.setattr(checkpoints, "_read_side", swapped_first)
    with pytest.raises(checkpoints.NoDiff):
        checkpoints.diff(5, 0.0, str(top), "b.txt", [top])


# ── what has to keep working ────────────────────────────────────────────────────────────────────────────────────

async def test_a_work_folder_the_user_reaches_through_a_link_is_undone(top, tmp_path):
    link = tmp_path / "his-link"
    link.symlink_to(top.parent)
    await _turn(5, link / "proj", CHANGE)
    await checkpoints.restore_files(5)
    assert (top / "a.txt").read_text() == "the user's a.txt" and (top / "sub/c.txt").exists()


async def test_a_folder_in_tmp_is_undone(tmp_path):
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="arslan-undo-") as made:
        folder = Path(made)
        if os.stat(folder).st_dev != os.stat(tmp_path).st_dev:
            pytest.skip("another disk: nothing is saved there")
        (folder / "a.txt").write_text("old")
        await _turn(5, folder, "rm a.txt")
        await checkpoints.restore_files(5)
        assert (folder / "a.txt").read_text() == "old"


async def test_a_folder_spelled_in_another_case_is_undone(top):
    spelled = top.parent.with_name("UP") / "Proj"
    if not spelled.exists():
        pytest.skip("needs a disk that ignores case")
    await _turn(5, spelled, CHANGE)
    await checkpoints.restore_files(5)
    assert (top / "a.txt").read_text() == "the user's a.txt"


async def test_a_new_folder_at_the_same_path_is_the_folder(top):
    """A plain folder there, nothing linked: as before."""
    await _turn(5, top, "rm a.txt")
    top.rename(top.with_name("proj-old"))
    top.mkdir()
    await checkpoints.restore_files(5)
    assert _tree(top) == {"a.txt": b"the user's a.txt"}


async def test_a_folder_named_through_the_data_volume_is_undone(top):
    named = Path(f"/System/Volumes/Data{top}")
    if not named.exists():
        pytest.skip("needs a Mac's data volume")
    await _turn(5, named, CHANGE)
    await checkpoints.restore_files(5)
    assert (top / "a.txt").read_text() == "the user's a.txt"


async def test_a_folder_the_turn_changed_nothing_in_doesnt_hold_up_the_undo(top, tmp_path):
    first = tmp_path.resolve() / "first"
    first.mkdir()
    (first / "x.txt").write_text("the user's x")
    await _command(5, top, "true")
    await _command(5, first, "rm x.txt")
    await checkpoints.finish(5)
    _swap(top)
    await checkpoints.restore_files(5)
    assert (first / "x.txt").read_text() == "the user's x"


@pytest.mark.parametrize("change", ["mkdir made", "rmdir empty", "rm a.txt", "echo x > new.txt"])
async def test_any_change_in_it_does(top, change):
    (top / "empty").mkdir()
    await _turn(5, top, change)
    _swap(top)
    with pytest.raises(checkpoints.Refused) as refused:
        await checkpoints.restore_files(5)
    assert refused.value.code == "moved"


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
async def test_a_folder_that_cannot_be_opened_keeps_nothing_else_from_going_back(top, tmp_path):
    other = tmp_path.resolve() / "second"
    other.mkdir()
    (other / "x.txt").write_text("the user's x")
    await _command(5, top, CHANGE)
    await _command(5, other, "rm x.txt")
    await checkpoints.finish(5)
    top.parent.chmod(0o600)
    try:
        [out] = (await checkpoints.restore_files(5, every=True))["runs"]
    finally:
        top.parent.chmod(0o700)
    assert (other / "x.txt").exists() and set(out["failed"]) == {"a.txt", "b.txt", "sub/c.txt"}


async def test_a_diff_shows_its_lines_with_the_data_folder_behind_a_link(top, tmp_path, monkeypatch):
    link = tmp_path.resolve() / "linked-data"
    (tmp_path / "data").mkdir(exist_ok=True)
    link.symlink_to(tmp_path / "data")
    monkeypatch.setattr(config, "data_dir", lambda: link)
    await _turn(5, top, "echo model > b.txt")
    assert checkpoints.diff(5, 0.0, str(top), "b.txt", [top])["added"] == 1


async def test_a_folder_that_is_gone_keeps_nothing_else_from_going_back(top, tmp_path):
    other = tmp_path.resolve() / "second"
    other.mkdir()
    (other / "x.txt").write_text("the user's x")
    await _command(5, other, "rm x.txt")
    await _command(5, top, CHANGE)
    await checkpoints.finish(5)
    top.rename(top.with_name("proj-old"))
    [out] = (await checkpoints.restore_files(5))["runs"]
    assert (other / "x.txt").exists() and "a.txt" in out["failed"] and not top.exists()


# ── with the Mac's own sandbox ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt")
async def test_a_command_cannot_lead_an_undo_where_it_may_not_write(tmp_path, monkeypatch):
    from tests.server.test_project_folder_pin_1193 import _run, mac
    async for home in mac.__wrapped__(tmp_path, monkeypatch):
        inner, closed = home / "Work" / "up" / "proj", home / "Documents" / "proj"
        for folder in (inner, closed):
            folder.mkdir(parents=True)
        (inner / "a.txt").write_text("old")
        await _turn(5, inner, "rm a.txt")
        assert (await _run(f"mv up aside && ln -s '{home}/Documents' up"))["ok"]
        assert not (await _run(f"echo x > '{closed}/direct.txt'"))["ok"]
        with pytest.raises(checkpoints.Refused):
            await checkpoints.restore_files(5)
        assert _tree(closed) == {}
