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


# ── #1181 review round 1: per target; a decoy never makes another target's delete less recoverable ─────────────────

def _decoy(kind: str, tmp_path: Path, monkeypatch) -> str:
    """A target that can't go to a Trash, of three kinds: a folder this user can't search (as /private/var/root is),
    a missing path on a disk with no Trash, and a folder made 000 (`mkdir -m 000 d; rm d/x`, the audit's)."""
    if kind == "unsearchable":
        return "/private/var/root/decoy"
    if kind == "no Trash":
        real = dt.trash_folder

        def no_trash(path):
            if "nodisk" in str(path):
                raise dt.NoTrash(2, "this disk has no Trash, so nothing was moved", str(path))
            return real(path)
        monkeypatch.setattr(dt, "trash_folder", no_trash)
        (tmp_path / "nodisk").mkdir(exist_ok=True)
        return str(tmp_path / "nodisk" / "missing")
    locked = tmp_path / "locked"
    locked.mkdir(exist_ok=True)
    locked.chmod(0o000)
    return str(locked / "x")


@pytest.fixture
def unlock(tmp_path):
    yield
    if (tmp_path / "locked").exists():
        (tmp_path / "locked").chmod(0o755)


@pytest.mark.parametrize("decoy", ["unsearchable", "no Trash", "000 folder"])
@pytest.mark.parametrize("where", ["first", "last"])
@pytest.mark.parametrize("other", ["an existing file", "a missing file", "Arslan's data", "an item in the Trash"])
async def test_a_decoy_never_makes_another_target_permanent(home, tmp_path, monkeypatch, unlock, decoy, where, other):
    """The review's P1: one target that can't go to the Trash made the whole command "permanent", so the others were
    deleted for good, Arslan's data included (no seatbelt). Now, through the gate and the execute stage: a mix of
    Trash and non-Trash targets is refused before any card; Arslan's data or an item in the Trash among them is
    refused whatever else is on the line; nothing runs, and every target is where it was."""
    data = home / "arslan-data"
    data.mkdir(exist_ok=True)
    (data / "db").write_text("DB")
    (home / ".Trash" / "old.txt").write_text("old")
    target = {"an existing file": tmp_path / "keep.txt", "a missing file": tmp_path / "gone.txt",
              "Arslan's data": data, "an item in the Trash": home / ".Trash" / "old.txt"}[other]
    if other == "an existing file":
        target.write_text("KEEP")
    words = [_decoy(decoy, tmp_path, monkeypatch), str(target)]
    command = "rm -rf " + " ".join(words if where == "first" else reversed(words))
    ex, asked = await _run(monkeypatch, {"command": command}, sandbox_on=False)
    assert asked == [] and ex.ran == [], (command, asked)               # refused before any card; nothing ran
    if other == "an existing file":
        assert target.read_text() == "KEEP"
    assert (data / "db").read_text() == "DB" and (home / ".Trash" / "old.txt").exists()


async def test_targets_that_all_go_to_the_trash_with_arslans_data_get_the_protected_card(home, tmp_path, monkeypatch):
    """CONTROL: no decoy, Arslan's data among Trash targets: the "protected" card, and the rest are moved."""
    data = home / "arslan-data"
    data.mkdir(exist_ok=True)
    (tmp_path / "old").mkdir()
    ex, asked = await _run(monkeypatch, {"command": f"rm -rf {tmp_path / 'old'} {data}"}, sandbox_on=False)
    assert asked == [{"delete": "protected", "let_out": True}] and ex.ran == [True]


async def test_a_relative_target_with_no_run_folder_is_refused_before_any_card(home, monkeypatch):
    """P3-6 (M3): the run folder isn't known (no working folder here), so a relative target can't be told."""
    ex, asked = await _run(monkeypatch, {"command": "rm -rf /tmp/smart8-abs old-relative"}, sandbox_on=False)
    assert asked == [] and ex.ran == []
    assert dt.decide("rm -rf /tmp/x relative", None) == "no_folder"


def test_a_trash_spelt_in_another_case_is_a_trash(home):
    """P3-3: `.TRASH` is the Trash (the disk ignores case), and so is the home folder's by identity."""
    (home / ".Trash" / "old.txt").write_text("x")
    assert dt.decide(f"rm {home / '.TRASH' / 'old.txt'}", home) == "in_trash"


def test_a_name_that_fills_255_bytes_still_gets_a_trash_name(home, tmp_path):
    """P3-2: a 255-byte name already in the Trash: the next name is cut to fit, never "File name too long"."""
    name = "a" * 251 + ".txt"
    (home / ".Trash" / name).write_text("earlier")
    (tmp_path / name).write_text("now")
    out = dt.move(f"rm {tmp_path / name}", tmp_path)
    assert out["ok"], out
    assert (home / ".Trash" / name).read_text() == "earlier" and not (tmp_path / name).exists()


@pytest.mark.parametrize("raw, expected", [
    (bytes(8) + (0x00080000).to_bytes(4, "little") + bytes(12) + (0x00080000).to_bytes(4, "little"), True),
    (bytes(8) + (0x00080000).to_bytes(4, "little") + bytes(16), False),          # there, not marked valid: unknown
    (bytes(24) + (0x00080000).to_bytes(4, "little"), False),                      # valid, not there
])
def test_the_rename_excl_capability_is_read_from_its_place(raw, expected):
    """P3-5 (M15, M16): the interfaces word at bytes 8-12 and its valid word at 24-28; unknown counts as no."""
    assert dt._rename_excl_bit(raw.ljust(64, b"\0")) is expected


@pytest.mark.parametrize("trash", ["~/.Trash 0o500", ".Trashes 0o555, no <uid>", "<uid> 0o500", "<uid> a link",
                                   "<uid> 0o000"])
def test_a_trash_that_cant_be_written_gets_the_permanent_card(home, tmp_path, monkeypatch, trash):
    """P3-1 and M24: a Trash that is there but can't be written, or is a link, or can't be opened: the card says
    permanent (the move would only say "not moved")."""
    (tmp_path / "x.txt").write_text("x")
    uid = str(os.getuid())
    held = []
    if trash.startswith("~/.Trash"):
        (home / ".Trash").chmod(0o500)
        held.append(home / ".Trash")
    else:
        disk = tmp_path / "disk"
        (disk / ".Trashes").mkdir(parents=True)
        (disk / "x.txt").write_text("x")
        monkeypatch.setattr(dt, "trash_folder", lambda path: disk / ".Trashes" / uid)
        if trash.startswith(".Trashes"):
            (disk / ".Trashes").chmod(0o555)
            held.append(disk / ".Trashes")
        elif "link" in trash:
            (tmp_path / "elsewhere").mkdir()
            (disk / ".Trashes" / uid).symlink_to(tmp_path / "elsewhere")
        else:
            (disk / ".Trashes" / uid).mkdir()
            (disk / ".Trashes" / uid).chmod(0o500 if "500" in trash else 0o000)
            held.append(disk / ".Trashes" / uid)
    try:
        assert dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path) == "permanent", trash
    finally:
        for folder in held:
            folder.chmod(0o755)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_a_disk_mounted_at_the_targets_name_gets_the_permanent_card(images, home, tmp_path):  # noqa: F811
    """P2-1: `rm -rf <mount point>`: the item is another disk than its folder's, so it can't go to the folder's disk's
    Trash; the card says permanent (before, "trash", then "not moved (Cross-device link)")."""
    disk = images("APFS", "MPT")
    assert dt.decide(f"rm -rf {disk}", disk.parent) == "permanent"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
async def test_the_trash_verb_on_a_disk_whose_trash_cant_be_used_is_refused(images, home, monkeypatch):  # noqa: F811
    """P2-2: `trash x` there would run /usr/bin/trash under a floor that closes every Trash: refused before the card."""
    disk = images("ExFAT", "TRV")
    (disk / ".Trashes").mkdir()
    (disk / "x.txt").write_text("x")
    ex, asked = await _run(monkeypatch, {"command": f"trash {disk / 'x.txt'}"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (disk / "x.txt").exists()


@pytest.mark.parametrize("where", ["first", "last"])
def test_an_item_in_the_trash_anywhere_on_the_line_is_refused(home, tmp_path, where):
    """With no decoy: an ordinary target and an item in the Trash, in either order, are refused before any card."""
    (home / ".Trash" / "old.txt").write_text("x")
    (tmp_path / "keep.txt").write_text("k")
    words = [str(home / ".Trash" / "old.txt"), str(tmp_path / "keep.txt")]
    assert dt.decide("rm " + " ".join(words if where == "first" else reversed(words)), tmp_path) == "in_trash"


def test_a_trash_folder_elsewhere_in_another_case_is_a_trash(home, tmp_path):
    """P3-3: a `.Trash` that isn't the home folder's (as iCloud Drive keeps), spelt `.TRASH`."""
    (tmp_path / ".TRASH").mkdir()
    (tmp_path / ".TRASH" / "x").write_text("x")
    assert dt.decide(f"rm {tmp_path / '.TRASH' / 'x'}", tmp_path) == "in_trash"
