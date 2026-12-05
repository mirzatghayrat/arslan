"""#1173: the delete card says before the click what happens after it. The card's mode and the move come from one
check (`delete_to_trash.decide`, `trash_refusal`), so a delete the user allows either goes to its disk's Trash, or the
card said beforehand that it is permanent (and then the command itself runs); never "allow", then "not moved". A
target in the Trash is refused before any card. Scratch home folders and disk images (detached afterwards); the real
Trash is never touched."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from server.services import checkpoints, delete_to_trash as dt
from tests.server.test_movers_once_1161 import _image, images  # noqa: F401  (the disk-image fixture)
from tests.server.test_smart8_delete_to_trash import _Exec, _run


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = Path(os.path.realpath(tmp_path)) / "home"
    (home / ".Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "arslan-data"))
    return home


def _agree(command: str, cwd: Path, target: Path) -> tuple[str, dict]:
    """The card's mode and what allow then does, for one delete: the move when the card said Trash, nothing (the
    command itself would run) when it said permanent. Asserts they agree."""
    mode = dt.decide(command, cwd)
    if mode in ("trash", "protected"):
        out = dt.move(command, cwd)
        said = [e for e in out.get("stderr", "").splitlines() if e]
        allowed = ("No such file",) + (("Arslan's own data",) if mode == "protected" else ())
        assert all(any(a in e for a in allowed) for e in said), (mode, out)    # moved, rm's own error, or as said
    else:
        out = dt.move(command, cwd)                 # what a move would do anyway: never moves what the card refused
        assert not out["ok"] and os.path.lexists(target), (mode, out)
        why = dt.trash_refusal(target if not target.is_dir() else target / "x.txt")
        assert why and why in out["note"], (why, out)              # and for the card's own reason
    return mode, out


# ── every reason knowable before the click, each with the card it gets and what allow does ─────────────────────────

def test_a_plain_target_on_this_disk_goes_to_the_trash(home, tmp_path):
    (tmp_path / "x.txt").write_text("x")
    mode, _ = _agree(f"rm {tmp_path / 'x.txt'}", tmp_path, tmp_path / "x.txt")
    assert mode == "trash" and (home / ".Trash" / "x.txt").exists()


def test_arslans_data_stays_and_the_rest_moves(home, tmp_path):
    data = home / "arslan-data"
    data.mkdir()
    (tmp_path / "x.txt").write_text("x")
    mode, out = _agree(f"rm -r {tmp_path / 'x.txt'} {data}", tmp_path, data)
    assert mode == "protected" and data.is_dir() and (home / ".Trash" / "x.txt").exists()


def test_rm_s_own_errors_are_rm_s_whichever_way(home, tmp_path):
    """Not a Trash question: rm itself would fail the same way (no such file), so the card stays "trash" and the
    result gives rm's own words."""
    mode, out = _agree(f"rm {tmp_path / 'missing.txt'}", tmp_path, tmp_path / "missing.txt")
    assert mode == "trash" and "No such file" in out["note"]


def test_a_folder_that_cant_be_opened_at_all_gets_the_permanent_card(home, tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "x.txt").write_text("x")
    locked.chmod(0o000)
    try:
        mode, out = _agree(f"rm {locked / 'x.txt'}", tmp_path, locked)
    finally:
        locked.chmod(0o755)
    assert mode == "permanent" and (locked / "x.txt").exists()


def test_a_home_trash_that_is_a_link_gets_the_permanent_card(home, tmp_path):
    os.rmdir(home / ".Trash")
    (tmp_path / "elsewhere").mkdir()
    (home / ".Trash").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "x.txt").write_text("x")
    mode, _ = _agree(f"rm {tmp_path / 'x.txt'}", tmp_path, tmp_path / "x.txt")
    assert mode == "permanent" and os.listdir(tmp_path / "elsewhere") == []


def test_a_target_in_the_trash_is_refused_before_any_card(home):
    (home / ".Trash" / "old.txt").write_text("x")
    assert dt.decide(f"rm {home / '.Trash' / 'old.txt'}", home) == "in_trash"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_a_write_only_folder_goes_to_the_trash_as_on_main(home, tmp_path):
    """The #1178 review's P3-1 with #1173's property: a folder that can be written but not read (0o300) is held for
    search, so its card says "trash" and allow moves it, as main did."""
    box = tmp_path / "box"
    box.mkdir()
    (box / "x.txt").write_text("x")
    box.chmod(0o300)
    try:
        mode, out = _agree(f"rm {box / 'x.txt'}", tmp_path, box / "x.txt")
    finally:
        box.chmod(0o755)
    assert mode == "trash" and out["ok"] and (home / ".Trash" / "x.txt").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
@pytest.mark.parametrize("fs, trashes, mode", [
    ("APFS", True, "trash"), ("HFS+", True, "trash"),
    ("ExFAT", True, "permanent"), ("MS-DOS FAT32", True, "permanent"),     # no exclusive rename (measured)
    ("APFS", False, "permanent"),          # no `.Trashes` folder
])
def test_each_kind_of_disk_gets_the_card_its_trash_allows(images, home, tmp_path, fs, trashes, mode):  # noqa: F811
    """#1173 on real disks (scratch images): the card is decided by the disk's Trash, and allow does what it said."""
    disk = images(fs, fs.split()[-1][:3].replace("+", "") + ("T" if trashes else "N"))
    if trashes:
        (disk / ".Trashes").mkdir()
    (disk / "x.txt").write_text("x")
    got, out = _agree(f"rm {disk / 'x.txt'}", disk, disk / "x.txt")
    assert got == mode, out
    if mode == "trash":
        assert (disk / ".Trashes" / str(os.getuid()) / "x.txt").read_text() == "x"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_a_trash_on_another_disk_gets_the_permanent_card(images, home, tmp_path, monkeypatch):  # noqa: F811
    disk = images("APFS", "OTH")
    (disk / "x.txt").write_text("x")
    monkeypatch.setattr(dt, "trash_folder", lambda path: home / ".Trash")      # a Trash on the home folder's disk
    got, _ = _agree(f"rm {disk / 'x.txt'}", disk, disk / "x.txt")
    assert got == "permanent"


# ── the gate: the card's mode is what the execute stage acts on ────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
async def test_a_permanent_card_runs_the_command_itself_never_a_move(images, home, monkeypatch):  # noqa: F811
    """The whole path: on a disk whose Trash can't be used the card says "permanent", and allow runs the command as
    the card said (TRASH off), never a move that then says "not moved"."""
    disk = images("ExFAT", "GAT")
    (disk / ".Trashes").mkdir()
    (disk / "old").mkdir()
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {disk / 'old'}"}, sandbox_on=False, exec_=_Exec())
    assert asked == [{"delete": "permanent", "let_out": True}] and ex.ran == [False]


async def test_a_trash_card_moves(home, tmp_path, monkeypatch):
    """CONTROL: where the Trash can be used the card says "trash" and allow moves."""
    (tmp_path / "old").mkdir()
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {tmp_path / 'old'}"}, sandbox_on=False)
    assert asked == [{"delete": "trash", "let_out": True}] and ex.ran == [True]


async def test_a_delete_reaching_the_trash_through_a_link_is_refused_before_any_card(home, tmp_path, monkeypatch):
    """A path that reaches the Trash through a link (`~/t/old.txt`, `t` -> `~/.Trash`), which the command's words don't
    show: the gate's own check (`decide`, by the resolved path) refuses it before any card."""
    (home / ".Trash" / "old.txt").write_text("x")
    (home / "t").symlink_to(home / ".Trash")
    ex, asked = await _run(monkeypatch, {"command": f"rm {home / 't' / 'old.txt'}"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (home / ".Trash" / "old.txt").exists()


async def test_a_delete_from_the_trash_is_refused_before_any_card(home, monkeypatch):
    (home / ".Trash" / "old.txt").write_text("x")
    ex, asked = await _run(monkeypatch, {"command": f"rm {home / '.Trash' / 'old.txt'}"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (home / ".Trash" / "old.txt").exists()


# ── undo: no card before it; its sheet says why a path can't be taken back ──────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_undo_moves_a_made_file_out_of_a_write_only_folder(home, tmp_path):
    """#1178 review P3-1 for undo: a file the run made in a 0o300 folder goes to the Trash, as on main."""
    box = tmp_path / "box"
    box.mkdir()
    (box / "made.txt").write_text("made")
    box.chmod(0o300)
    try:
        moved = checkpoints._trash_inside(tmp_path, "box/made.txt")
    finally:
        box.chmod(0o755)
    assert moved.read_text() == "made" and not (box / "made.txt").exists()
