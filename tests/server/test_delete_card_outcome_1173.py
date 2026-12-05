"""#1173 and the #1181 redo: the delete card says before the click what happens after it. The card's decision
(`delete_to_trash.decide`) is what the execute stage acts on, and it is made again after the click: a delete the user
allows either goes to its disk's Trash, or the card said beforehand that it is permanent, for a reason Arslan observed
(`STRUCTURAL`); any other "no" is refused before the card, never "permanent", never "allow" then "not moved". A target
in the Trash is refused before any card. Scratch home folders and disk images (detached afterwards); the real Trash is
never touched."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from server.services import delete_to_trash as dt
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
    """The card's mode and what allow then does, for one delete, as the execute stage does it: the move when the card
    said the Trash, Arslan's held delete when it said "permanent" (both with the card's decision), nothing when it was
    refused. Asserts they agree."""
    card = dt.decide(command, cwd)
    if card.mode in ("trash", "protected", "renamed"):
        out = dt.move(command, cwd, card)
        said = [e for e in out.get("stderr", "").splitlines() if e]
        allowed = ("No such file",) + (("Arslan's own data",) if card.mode == "protected" else ())
        assert all(any(a in e for a in allowed) for e in said), (card.mode, out)  # moved, rm's own error, or as said
    elif card.mode == "permanent":
        from server.services import delete_held
        out = delete_held.run(card, command, cwd)
    else:
        assert card.mode in dt.REFUSED, card
        out = dt.move(command, cwd, card)          # what a move would do anyway: never moves what the card refused
        assert not out["ok"] and os.path.lexists(target), (card.mode, out)
    return card.mode, out


# ── every reason knowable before the click, each with the card it gets and what allow does ─────────────────────────

def test_the_structural_reasons_are_a_closed_list():
    """#1181 redo, rule 1 by positive evidence: "permanent" only for these, each observed by Arslan. A new one is a
    decision, not a refactor: this pin fails first."""
    assert set(dt.STRUCTURAL) == {"no_trash", "trash_elsewhere", "trash_link", "target_link"}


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


def test_a_missing_target_is_rm_s_own_error_and_takes_no_part(home, tmp_path):
    """Rule 4: no such file (or no such folder) is rm's error, not "can't go to the Trash": `rm -rf build .cache/tool`
    with no `.cache` moves `build` (n01), and without -f says rm's own words."""
    (tmp_path / "build").mkdir()
    mode, out = _agree(f"rm -rf {tmp_path / 'build'} {tmp_path / '.cache' / 'tool'}", tmp_path, tmp_path / "build")
    assert mode == "trash" and out["ok"] and (home / ".Trash" / "build").is_dir()
    mode, out = _agree(f"rm {tmp_path / 'missing.txt'}", tmp_path, tmp_path / "missing.txt")
    assert mode == "trash" and "No such file" in out["note"]


def test_a_folder_that_cant_be_opened_is_refused_before_the_card(home, tmp_path):
    """Rule 1: a permission "no" is never "permanent"."""
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "x.txt").write_text("x")
    locked.chmod(0o000)
    try:
        mode, out = _agree(f"rm {locked / 'x.txt'}", tmp_path, locked)
    finally:
        locked.chmod(0o755)
    assert mode == "unreachable" and (locked / "x.txt").exists()


def test_a_home_trash_that_is_a_link_gets_the_permanent_card(home, tmp_path):
    """Structural: the Trash is a link (observed by lstat). Allow deletes the item itself, and nothing lands where the
    link points."""
    os.rmdir(home / ".Trash")
    (tmp_path / "elsewhere").mkdir()
    (home / ".Trash").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "x.txt").write_text("x")
    mode, out = _agree(f"rm {tmp_path / 'x.txt'}", tmp_path, tmp_path / "x.txt")
    assert mode == "permanent" and out["ok"] and not (tmp_path / "x.txt").exists(), out
    assert os.listdir(tmp_path / "elsewhere") == []


def test_a_target_in_the_trash_is_refused_before_any_card(home):
    (home / ".Trash" / "old.txt").write_text("x")
    assert dt.decide(f"rm {home / '.Trash' / 'old.txt'}", home).mode == "in_trash"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_a_write_only_folder_goes_to_the_trash_as_in_beta_1(home, tmp_path):
    """A folder that can be written but not read (0o300) is held for search, so its card says "trash" and allow moves
    it, as beta.1 did."""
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
    ("ExFAT", True, "renamed"), ("MS-DOS FAT32", True, "renamed"),   # no exclusive rename: in under a random name
    ("APFS", False, "permanent"),          # no `.Trashes` folder: structural
])
def test_each_kind_of_disk_gets_the_card_its_trash_allows(images, home, tmp_path, fs, trashes, mode):  # noqa: F811
    """#1173 on real disks (scratch images): the card is decided by the disk's Trash, and allow does what it said."""
    disk = images(fs, fs.split()[-1][:3].replace("+", "") + ("T" if trashes else "N"))
    if trashes:
        (disk / ".Trashes").mkdir()
    (disk / "x.txt").write_text("x")
    got, out = _agree(f"rm {disk / 'x.txt'}", disk, disk / "x.txt")
    assert got == mode and out["ok"] and not (disk / "x.txt").exists(), out
    if mode != "permanent":
        landed = [n for n in os.listdir(disk / ".Trashes" / str(os.getuid())) if not n.startswith("._")]
        assert landed == ["x.txt"] if mode == "trash" else (len(landed) == 1 and landed[0].startswith("x.txt ")), landed


# ── the gate: the card's decision is what the execute stage acts on ────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
async def test_a_permanent_card_is_carried_to_the_execute_stage(images, home, monkeypatch):  # noqa: F811
    """The whole path: on a disk with no Trash the card says "permanent", and the execute stage gets that decision
    (Arslan's held delete), never a move that then says "not moved"."""
    disk = images("APFS", "GAT")
    (disk / "old").mkdir()
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {disk / 'old'}"}, sandbox_on=False, exec_=_Exec())
    assert asked == [{"delete": "permanent", "let_out": True}] and ex.ran == [True]


async def test_a_trash_card_moves(home, tmp_path, monkeypatch):
    """CONTROL: where the Trash can be used the card says "trash" and allow moves."""
    (tmp_path / "old").mkdir()
    ex, asked = await _run(monkeypatch, {"command": f"rm -r {tmp_path / 'old'}"}, sandbox_on=False)
    assert asked == [{"delete": "trash", "let_out": True}] and ex.ran == [True]


async def test_a_delete_reaching_the_trash_through_a_link_is_refused_before_any_card(home, tmp_path, monkeypatch):
    """A path that reaches the Trash through a link (`~/t/old.txt`, `t` -> `~/.Trash`), which the command's words don't
    show (so terminal_policy's own Trash rule doesn't see it): the gate's check (`decide`) refuses it before any
    card."""
    (home / ".Trash" / "old.txt").write_text("x")
    (home / "t").symlink_to(home / ".Trash")
    ex, asked = await _run(monkeypatch, {"command": f"rm {home / 't' / 'old.txt'}"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (home / ".Trash" / "old.txt").exists()


async def test_in_the_sandbox_a_mixed_delete_keeps_the_sandbox_card(home, tmp_path, monkeypatch):
    """Rule 3: a delete that runs in the sandbox keeps the sandbox's own card (g1, g2); the Trash question is decided
    only for a delete that runs outside it. CONTROL: the same delete outside the sandbox, with a decoy that can't be
    reached, is refused before any card."""
    (tmp_path / "a").write_text("a")
    ex, asked = await _run(monkeypatch, {"command": f"rm -rf {tmp_path / 'a'} /private/var/root/decoy"},
                           sandbox_on=True)
    assert asked == [{"delete": "sandboxed"}] and ex.ran == [False]
    ex, asked = await _run(monkeypatch, {"command": f"rm -rf {tmp_path / 'a'} /private/var/root/decoy"},
                           sandbox_on=False)
    assert asked == [] and ex.ran == []


# ── #1181 review round 1: per target; a decoy never makes another target's delete less recoverable ─────────────────

def _decoy(kind: str, tmp_path: Path, monkeypatch) -> str:
    """A target that can't go to a Trash: a folder this user can't search (as /private/var/root is) and a folder made
    000 (refused before the card: a permission "no"), and an existing file on a disk with no Trash (structural)."""
    if kind == "unsearchable":
        return "/private/var/root/decoy"
    if kind == "no Trash":
        real = dt._trash_for

        def no_trash(path, entry, device):
            return ("no_trash", dt.STRUCTURAL["no_trash"]) if "nodisk" in str(path) else real(path, entry, device)
        monkeypatch.setattr(dt, "_trash_for", no_trash)
        (tmp_path / "nodisk").mkdir(exist_ok=True)
        (tmp_path / "nodisk" / "there").write_text("NODISK")
        return str(tmp_path / "nodisk" / "there")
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
    deleted for good. Now, through the gate: a decoy that can't be reached is refused before any card, whatever is
    beside it; a structural one beside a target that goes to the Trash, Arslan's data or an item in the Trash is
    refused too; only beside a missing target (rm's own error, rule 4) does it get its own "permanent" card. Nothing
    else ever runs, and every other target is where it was."""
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
    if decoy == "no Trash" and other == "a missing file":
        assert asked == [{"delete": "permanent", "let_out": True}], (command, asked)
    else:
        assert asked == [] and ex.ran == [], (command, asked)           # refused before any card; nothing ran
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
    assert dt.decide("rm -rf /tmp/x relative", None).mode == "no_folder"


def test_a_trash_spelt_in_another_case_is_a_trash(home):
    """P3-3: `.TRASH` is the Trash (the disk ignores case), and so is the home folder's by identity."""
    (home / ".Trash" / "old.txt").write_text("x")
    assert dt.decide(f"rm {home / '.TRASH' / 'old.txt'}", home).mode == "in_trash"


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
    (bytes(8) + (0x00080000).to_bytes(4, "little") + bytes(16), None),            # there, not marked valid: unknown
    (bytes(24) + (0x00080000).to_bytes(4, "little"), False),                      # valid, not there: renamed
])
def test_the_rename_excl_capability_is_read_from_its_place(raw, expected):
    """P3-5 (M15, M16): the interfaces word at bytes 8-12 and its valid word at 24-28; unknown is None (refused before
    the card), never a yes or a no."""
    assert dt._rename_excl_bit(raw.ljust(64, b"\0")) is expected


def test_an_unknown_capability_is_refused_before_the_card(home, tmp_path, monkeypatch):
    """M17: fgetattrlist failing, or the bit not marked valid: "unknown", never "trash", never "permanent"."""
    (tmp_path / "x.txt").write_text("x")
    monkeypatch.setattr(dt, "_exclusive_rename", lambda fd: None)
    assert dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path).mode == "unknown"


@pytest.mark.parametrize("mode", [0o500, 0o000])
def test_a_home_trash_that_cant_be_written_is_refused_before_the_card(home, tmp_path, mode):
    """Rule 1 (c05): the home Trash is there but refuses an entry: a permission "no", refused before the card, never
    "permanent" (and never "trash", then "not moved"). The `.Trashes` and `<uid>` shapes are on images, below."""
    (tmp_path / "x.txt").write_text("x")
    (home / ".Trash").chmod(mode)
    try:
        assert dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path).mode == "trash_unwritable", oct(mode)
    finally:
        (home / ".Trash").chmod(0o755)
    assert (tmp_path / "x.txt").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
@pytest.mark.parametrize("shape", [".Trashes 0o555, no <uid>", "<uid> 0o500", "<uid> a link", ".Trashes a link"])
def test_a_disks_trash_that_cant_be_used_gets_its_card(images, home, tmp_path, shape):  # noqa: F811
    """On a disk (scratch image): a `.Trashes` or `<uid>` that refuses an entry is refused before the card (c06,
    c06b); one that is a link is structural, "permanent" (observed by lstat)."""
    disk = images("APFS", "UID" if "uid" in shape else "TRS")
    uid = str(os.getuid())
    (disk / "x.txt").write_text("x")
    (disk / "elsewhere").mkdir()
    held = None
    if shape == ".Trashes a link":
        (disk / ".Trashes").symlink_to(disk / "elsewhere")
    else:
        (disk / ".Trashes").mkdir()
        if shape.startswith(".Trashes"):
            held = disk / ".Trashes"
            held.chmod(0o555)
        elif "link" in shape:
            (disk / ".Trashes" / uid).symlink_to(disk / "elsewhere")
        else:
            held = disk / ".Trashes" / uid
            held.mkdir()
            held.chmod(0o500)
    try:
        mode = dt.decide(f"rm {disk / 'x.txt'}", disk).mode
    finally:
        if held is not None:
            held.chmod(0o755)
    assert mode == ("permanent" if "link" in shape else "trash_unwritable"), (shape, mode)
    assert os.listdir(disk / "elsewhere") == []                  # the check entry is never made through a link
    if shape == ".Trashes 0o555, no <uid>":
        assert not os.path.lexists(disk / ".Trashes" / uid)       # never made before the click


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_a_disk_mounted_at_the_targets_name_is_refused_and_named_as_a_whole_disk(images, home, tmp_path):  # noqa: F811
    """Decision A: `rm -rf <mount point>` would erase a whole disk in one click, which beta.1 and main never did:
    refused before the card, and the note says it is a whole disk. CONTROL: a plain file on that same disk gets an
    ordinary card."""
    disk = images("APFS", "MPT")
    (disk / ".Trashes").mkdir()
    (disk / "plain.txt").write_text("p")
    card = dt.decide(f"rm -rf {disk}", disk.parent)
    assert card.mode == "mount_point" and "whole disk" in card.note() and "Disk Utility" in card.note()
    assert "whole disk" in dt.REFUSED["mount_point"]
    plain = dt.decide(f"rm {disk / 'plain.txt'}", disk)
    assert plain.mode == "trash" and "whole disk" not in dt.card_note(plain.mode)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
async def test_the_trash_verb_on_a_disk_with_no_trash_is_refused(images, home, monkeypatch):  # noqa: F811
    """P2-2: `trash x` where the disk has no Trash would run /usr/bin/trash under a floor that closes every Trash:
    refused before the card. (On exFAT it now goes in under a changed name.)"""
    disk = images("APFS", "TRV")
    (disk / "x.txt").write_text("x")
    ex, asked = await _run(monkeypatch, {"command": f"trash {disk / 'x.txt'}"}, sandbox_on=False)
    assert asked == [] and ex.ran == [] and (disk / "x.txt").exists()


@pytest.mark.parametrize("where", ["first", "last"])
def test_an_item_in_the_trash_anywhere_on_the_line_is_refused(home, tmp_path, where):
    """With no decoy: an ordinary target and an item in the Trash, in either order, are refused before any card."""
    (home / ".Trash" / "old.txt").write_text("x")
    (tmp_path / "keep.txt").write_text("k")
    words = [str(home / ".Trash" / "old.txt"), str(tmp_path / "keep.txt")]
    assert dt.decide("rm " + " ".join(words if where == "first" else reversed(words)), tmp_path).mode == "in_trash"


def test_a_trash_folder_elsewhere_in_another_case_is_a_trash(home, tmp_path):
    """P3-3: a `.Trash` that isn't the home folder's (as iCloud Drive keeps), spelt `.TRASH`."""
    (tmp_path / ".TRASH").mkdir()
    (tmp_path / ".TRASH" / "x").write_text("x")
    assert dt.decide(f"rm {tmp_path / '.TRASH' / 'x'}", tmp_path).mode == "in_trash"


def test_a_refusal_says_which_target_goes_where(home, tmp_path):
    """P3: the note names each target and what it was judged."""
    (tmp_path / "keep.txt").write_text("k")
    card = dt.decide(f"rm -rf {tmp_path / 'keep.txt'} /private/var/root/decoy", tmp_path)
    note = card.note()
    assert card.mode == "unreachable" and "keep.txt: can go to the Trash" in note and "/private/var/root/decoy:" in note


def test_a_folder_that_cant_be_written_itself_is_refused_before_a_trash_card(home, tmp_path, monkeypatch):
    """n07: moving a folder to another rewrites it, so an empty 0o555 folder can't go to the Trash (measured: EACCES),
    though `rm -r` would delete it: refused before the card, never "trash" then "not moved". CONTROL: on a disk with
    no Trash (structural, "permanent") the same folder is deleted as `rm -r` would."""
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        assert dt.decide(f"rm -r {ro}", tmp_path).mode == "read_only_folder"
        real = dt._trash_for
        monkeypatch.setattr(dt, "_trash_for", lambda path, entry, device: ("no_trash", dt.STRUCTURAL["no_trash"]))
        assert dt.decide(f"rm -r {ro}", tmp_path).mode == "permanent"
        monkeypatch.setattr(dt, "_trash_for", real)
    finally:
        ro.chmod(0o755)
