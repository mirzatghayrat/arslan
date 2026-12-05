"""#1181 redo: the parts the user's four rules and the audit added. Rule 2's held delete (`delete_held`) and its five
properties, under real seatbelt; the identities the card judged, required again after the click at every moment a
swap could come; exFAT and FAT kept recoverable (into the Trash under a random name); the check entry that leaves no
trace; BSD rm's own reading of options. Scratch home folders and disk images (detached afterwards); the real Trash is
never touched."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, delete_held, delete_to_trash as dt
from tests.server.test_movers_once_1161 import _image, images  # noqa: F401  (the disk-image fixture)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = Path(os.path.realpath(tmp_path)) / "home"
    (home / ".Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "arslan-data"))
    return home


def _no_trash(monkeypatch, marker: str = "nodisk"):
    """A folder on the home disk judged as a disk with no Trash (structural), so a "permanent" card is made there
    without an image; the disk-image tests below do it for real."""
    real = dt._trash_for

    def judged(path, entry, device):
        return ("no_trash", dt.STRUCTURAL["no_trash"]) if marker in str(path) else real(path, entry, device)
    monkeypatch.setattr(dt, "_trash_for", judged)


# ── BSD rm's reading of options, and what isn't read with certainty ────────────────────────────────────────────────

@pytest.mark.parametrize("command, targets, recursive", [
    ("rm x -rf", ("x", "-rf"), False),              # the first operand ends the options (BSD getopt)
    ("rm -rf x -v", ("x", "-v"), True),
    ("rm -- -rf", ("-rf",), False),
    ("rm -r -f x", ("x",), True),
])
def test_options_end_at_the_first_operand_as_bsd_rm_reads_them(command, targets, recursive):
    found = dt.plan(command)
    assert found is not None and found.targets == targets and found.recursive is recursive


@pytest.mark.parametrize("command", ["rm a=~/x", "rm p:~/x", "rm ~/b*", "rm -i x", "rm '~/x'"])
def test_what_bash_would_expand_or_ask_is_not_read_with_certainty(command):
    """`a=~/x`: bash expands the `~` after `=` (and `:`) in a word that reads as an assignment."""
    assert dt.plan(command) is None and dt.decide(command, Path("/tmp")).mode == "permanent"
    assert dt.decide(command, Path("/tmp")).targets == ()       # nothing held: it runs as written (#1183)


# ── rule 2: the identities the card judged, at every moment a swap could come ──────────────────────────────────────

def _swap_for_link(folder: Path, to: Path):
    os.rename(folder, folder.with_name(folder.name + ".old"))
    folder.symlink_to(to)


@pytest.mark.parametrize("moment", ["before the click", "between the click and the second decision",
                                    "between the second decision and the delete"])
@pytest.mark.parametrize("card_kind", ["trash", "permanent"])
def test_a_folder_swapped_for_a_link_at_any_moment_deletes_nothing_the_card_never_named(home, tmp_path, monkeypatch,
                                                                                       moment, card_kind):
    """x06 and the audit's three moments: the card named `d/x`; `d` is swapped for a link to a folder holding another
    `x`. Allow then moves or deletes only the entry the card judged (wherever it is now), or nothing; never the other
    `x`."""
    base = tmp_path / ("nodisk" if card_kind == "permanent" else "disk")
    if card_kind == "permanent":
        _no_trash(monkeypatch)
    (base / "d").mkdir(parents=True)
    (base / "d" / "x").write_text("NAMED")
    docs = tmp_path / "Docs"
    docs.mkdir()
    (docs / "x").write_text("NEVER-NAMED")
    command = f"rm {base / 'd' / 'x'}"
    card = dt.decide(command, tmp_path)
    assert card.mode == card_kind
    real_decide, calls = dt.decide, []
    if moment == "before the click":
        _swap_for_link(base / "d", docs)
    elif moment == "between the click and the second decision":
        def decide(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                _swap_for_link(base / "d", docs)
            return real_decide(*a, **kw)
        monkeypatch.setattr(dt, "decide", decide)
    else:
        if card_kind == "permanent":
            real_helper = delete_held._helper

            def helper(*a, **kw):
                _swap_for_link(base / "d", docs)
                return real_helper(*a, **kw)
            monkeypatch.setattr(delete_held, "_helper", helper)
        else:
            real_move = dt._move

            def move(path, target=None):
                _swap_for_link(base / "d", docs)
                return real_move(path, target)
            monkeypatch.setattr(dt, "_move", move)
    out = delete_held.run(card, command, tmp_path) if card_kind == "permanent" else dt.move(command, tmp_path, card)
    assert (docs / "x").read_text() == "NEVER-NAMED", (moment, out)
    assert not list((home / ".Trash").glob("x*")) or (base / "d.old" / "x").exists() is False


# ── exFAT and FAT stay recoverable (as in beta.1): into the Trash under a random name ──────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
@pytest.mark.parametrize("fs", ["ExFAT", "MS-DOS FAT32"])
def test_a_disk_with_no_exclusive_rename_takes_it_into_its_trash_under_a_random_name(images, home, fs):  # noqa: F811
    """The card says "renamed" (and its sentence says so), and the item lands in that disk's `.Trashes/<uid>` as its
    name plus 32 random hex digits; an item already in that Trash under its own name is untouched."""
    disk = images(fs, "RN" + fs[:2].upper())
    uid = str(os.getuid())
    (disk / ".Trashes" / uid).mkdir(parents=True)
    (disk / ".Trashes" / uid / "x.txt").write_text("EARLIER")
    (disk / "x.txt").write_text("NOW")
    card = dt.decide(f"rm {disk / 'x.txt'}", disk)
    assert card.mode == "renamed" and "changed name" in dt.card_note("renamed")
    out = dt.move(f"rm {disk / 'x.txt'}", disk, card)
    landed = sorted(n for n in os.listdir(disk / ".Trashes" / uid) if not n.startswith("._"))
    assert out["ok"] and not (disk / "x.txt").exists(), out
    assert landed[0] == "x.txt" and re.fullmatch(r"x\.txt [0-9a-f]{32}", landed[1]), landed
    assert (disk / ".Trashes" / uid / "x.txt").read_text() == "EARLIER"
    assert (disk / ".Trashes" / uid / landed[1]).read_text() == "NOW"


def test_the_random_ending_survives_a_name_cut_to_255_bytes():
    name = "é" * 200                                     # 400 bytes
    cut = dt._suffixed(name)
    assert len(cut.encode()) <= 255 and re.search(r" [0-9a-f]{32}$", cut) and cut != dt._suffixed(name)


def test_a_planted_name_at_the_random_name_fails_closed(home, tmp_path, monkeypatch):
    """The swap probe, part 1: on a disk with no exclusive rename, something put at the very name between the look and
    the rename can only be there by guessing 128 bits; if it is there at the look, nothing is moved."""
    (tmp_path / "x.txt").write_text("NOW")
    monkeypatch.setattr(dt, "_exclusive_rename", lambda fd: False)
    monkeypatch.setattr(dt, "_suffixed", lambda name: f"{name} PLANTED")

    def no_excl(*a):                                   # as exFAT answers RENAME_EXCL: the look is all that guards
        raise OSError(45, "Operation not supported")
    monkeypatch.setattr(dt, "_rename_excl", no_excl)
    (home / ".Trash" / "x.txt PLANTED").write_text("PLANTED")
    card = dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path)
    assert card.mode == "renamed"
    out = dt.move(f"rm {tmp_path / 'x.txt'}", tmp_path, card)
    assert not out["ok"] and (tmp_path / "x.txt").read_text() == "NOW"
    assert (home / ".Trash" / "x.txt PLANTED").read_text() == "PLANTED"


def test_an_entry_swapped_during_that_rename_is_unconfirmed_and_never_moved_back(home, tmp_path, monkeypatch):
    """The swap probe, part 2: the item is swapped for another between the look and the rename; what landed is looked
    at again, isn't the item checked, and is reported (`Unconfirmed`), never moved back."""
    (tmp_path / "x.txt").write_text("NOW")
    monkeypatch.setattr(dt, "_exclusive_rename", lambda fd: False)
    card = dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path)

    def no_excl(*a):                                   # as exFAT answers RENAME_EXCL
        raise OSError(45, "Operation not supported")
    monkeypatch.setattr(dt, "_rename_excl", no_excl)
    real_rename = os.rename

    def rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        if src == "x.txt" and src_dir_fd is not None:
            os.unlink("x.txt", dir_fd=src_dir_fd)
            with open(os.open("x.txt", os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=src_dir_fd), "w") as f:
                f.write("SWAPPED")
        return real_rename(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
    monkeypatch.setattr(os, "rename", rename)
    out = dt.move(f"rm {tmp_path / 'x.txt'}", tmp_path, card)
    assert not out["ok"] and out["unconfirmed"] and "nothing was put back" in out["note"], out
    assert not (tmp_path / "x.txt").exists()


# ── the check entry: nothing seen, nothing that outlives it ───────────────────────────────────────────────────────

def test_the_check_leaves_the_trash_as_it_was(home, tmp_path):
    (tmp_path / "x.txt").write_text("x")
    (tmp_path / "d").mkdir()
    (home / ".Trash" / "earlier").write_text("e")
    before = sorted(os.listdir(home / ".Trash"))
    for word in ("x.txt", "d"):
        assert dt.decide(f"rm -r {tmp_path / word}", tmp_path).mode == "trash"
    assert sorted(os.listdir(home / ".Trash")) == before


def test_the_check_entry_is_removed_only_if_it_is_the_one_just_made(home, tmp_path, monkeypatch):
    """Made exclusively, and removed by identity: something put at its name after it was made stays."""
    real_open = os.open

    def opened(path, flags, mode=0o777, *, dir_fd=None):
        fd = real_open(path, flags, mode, dir_fd=dir_fd)
        if str(path).startswith(dt.CHECK_PREFIX):
            os.unlink(path, dir_fd=dir_fd)
            with open(real_open(path, os.O_CREAT | os.O_WRONLY, 0o600, dir_fd=dir_fd), "w") as f:
                f.write("SOMEONE ELSE'S")
        return fd
    monkeypatch.setattr(os, "open", opened)
    (tmp_path / "x.txt").write_text("x")
    dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path)
    left = [n for n in os.listdir(home / ".Trash") if n.startswith(dt.CHECK_PREFIX)]
    assert len(left) == 1 and (home / ".Trash" / left[0]).read_text() == "SOMEONE ELSE'S"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="ACLs and uappnd are macOS's")
def test_an_add_only_trash_keeps_one_empty_check_entry_and_still_takes_the_item(home, tmp_path):
    """The one named exception: a Trash that lets an entry be added but not removed (here an ACL allowing adds and
    denying deletes) keeps the empty check entry; the card is still "trash", and allow moves the item."""
    me = subprocess.run(["/usr/bin/id", "-un"], capture_output=True, text=True).stdout.strip()
    trash = home / ".Trash"
    subprocess.run(["/bin/chmod", "+a", f"user:{me} deny delete_child", str(trash)], check=True)
    try:
        (tmp_path / "x.txt").write_text("x")
        card = dt.decide(f"rm {tmp_path / 'x.txt'}", tmp_path)
        left = [n for n in os.listdir(trash) if n.startswith(dt.CHECK_PREFIX)]
        out = dt.move(f"rm {tmp_path / 'x.txt'}", tmp_path, card)
    finally:
        subprocess.run(["/bin/chmod", "-N", str(trash)], check=True)
    assert card.mode == "trash" and len(left) == 1 and os.path.getsize(trash / left[0]) == 0
    assert out["ok"] and (trash / "x.txt").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_the_check_never_makes_this_users_folder_on_a_disk(images, home, monkeypatch):  # noqa: F811
    """With no `.Trashes/<uid>` yet, the check is made in `.Trashes` itself (a folder: the right the first move needs
    to make `<uid>`), and `<uid>` is still missing after the card; the move makes it."""
    disk = images("APFS", "NOU")
    (disk / ".Trashes").mkdir()
    (disk / "x.txt").write_text("x")
    asked = []
    real = dt._check_entry

    def check(held, *, folder):
        asked.append(folder)
        return real(held, folder=folder)
    monkeypatch.setattr(dt, "_check_entry", check)
    card = dt.decide(f"rm {disk / 'x.txt'}", disk)
    assert card.mode == "trash" and os.listdir(disk / ".Trashes") == []
    assert asked == [True]                      # a folder, for the file: the right the first move needs there
    assert dt.move(f"rm {disk / 'x.txt'}", disk, card)["ok"]
    assert (disk / ".Trashes" / str(os.getuid()) / "x.txt").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="ACLs are macOS's")
@pytest.mark.parametrize("deny, kind, mode", [
    ("add_subdirectory", "file", "trash"), ("add_subdirectory", "folder", "trash_unwritable"),
    ("add_file", "file", "trash_unwritable"), ("add_file", "folder", "trash"),
])
def test_the_check_asks_for_the_right_the_move_needs(home, tmp_path, deny, kind, mode):
    """n05 and n06: an ACL on the Trash denying one kind of entry refuses only that kind; `access()` answered "no" to
    both and made the delete permanent."""
    me = subprocess.run(["/usr/bin/id", "-un"], capture_output=True, text=True).stdout.strip()
    target = tmp_path / "item"
    target.mkdir() if kind == "folder" else target.write_text("x")
    subprocess.run(["/bin/chmod", "+a", f"user:{me} deny {deny}", str(home / ".Trash")], check=True)
    try:
        card = dt.decide(f"rm -r {target}", tmp_path)
        out = dt.move(f"rm -r {target}", tmp_path, card) if card.mode == "trash" else None
    finally:
        subprocess.run(["/bin/chmod", "-N", str(home / ".Trash")], check=True)
    assert card.mode == mode
    if out is not None:
        assert out["ok"] and (home / ".Trash" / "item").exists()


_UNDER_SEATBELT = (
    "import json, sys\nfrom pathlib import Path\nfrom server.services import delete_to_trash as dt\n"
    "cmd, cwd = sys.argv[1], Path(sys.argv[2])\ncard = dt.decide(cmd, cwd)\n"
    "out = dt.move(cmd, cwd, card) if card.mode in ('trash', 'protected', 'renamed') else {}\n"
    "print(json.dumps({'mode': card.mode, 'ok': out.get('ok')}))\n")


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("rule, mode", [("file-write-data (literal", "trash"),
                                        ("file-write-create (subpath", "trash_unwritable")])
def test_a_seatbelt_rule_on_the_trash_is_answered_as_the_move_would_be(home, tmp_path, rule, mode):
    """x05 and x05b, the mechanism macOS's privacy protection uses: a rule denying writes to the Trash folder itself
    leaves a rename into it working, so the card says "trash" and allow moves it (`access()` said no); a rule denying
    making entries in it refuses before the card (`access()` said yes, and the move then failed)."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    (tmp_path / "x.txt").write_text("x")
    profile = tmp_path / "p.sb"
    profile.write_text(f'(version 1)\n(allow default)\n(deny {rule} "{os.path.realpath(home / ".Trash")}"))\n')
    done = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-c", _UNDER_SEATBELT,
                           f"rm {tmp_path / 'x.txt'}", str(tmp_path)], capture_output=True, text=True, timeout=120,
                          cwd=os.getcwd(), env={**os.environ, "PYTHONPATH": os.getcwd()})
    said = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else done.stderr[-300:]
    assert f'"mode": "{mode}"' in said, said
    assert (home / ".Trash" / "x.txt").exists() is (mode == "trash")


# ── the held delete's five properties ───────────────────────────────────────────────────────────────────────────────

def test_1_it_deletes_only_the_entry_the_card_judged_or_nothing(home, tmp_path, monkeypatch):
    """An entry replaced by another under the same name after the card: nothing is deleted, the other stays."""
    _no_trash(monkeypatch)
    folder = tmp_path / "nodisk"
    folder.mkdir()
    (folder / "x").write_text("JUDGED")
    card = dt.decide(f"rm {folder / 'x'}", tmp_path)
    os.unlink(folder / "x")
    (folder / "x").write_text("ANOTHER")
    out = delete_held.run(card, f"rm {folder / 'x'}", tmp_path)
    assert not out["ok"] and (folder / "x").read_text() == "ANOTHER", out


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and hdiutil are macOS-only")
def test_2_below_a_folder_it_never_follows_a_link_nor_enters_another_disk(images, home, tmp_path, monkeypatch):  # noqa: F811
    """A folder target holding a link to a folder outside, and a disk mounted inside it: the link is removed itself
    (what it points at stays), and the mounted disk is never entered (its files stay); it says so."""
    _no_trash(monkeypatch)
    target = tmp_path / "nodisk" / "t"
    (target / "sub").mkdir(parents=True)
    (target / "sub" / "f").write_text("f")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("KEEP")
    (target / "link").symlink_to(outside)
    mount = target / "m"
    mount.mkdir()
    disk = images("APFS", "INS")
    subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(disk)], capture_output=True)
    image = next(tmp_path.glob("INS.dmg"))
    subprocess.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)],
                   check=True, capture_output=True)
    try:
        (mount / "on-the-disk").write_text("DISK")
        card = dt.decide(f"rm -r {target}", tmp_path)
        assert card.mode == "permanent"
        out = delete_held.run(card, f"rm -r {target}", tmp_path)
        assert (mount / "on-the-disk").read_text() == "DISK" and "another disk is mounted here" in out["note"], out
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(mount)], capture_output=True)
    assert (outside / "keep").read_text() == "KEEP" and not (target / "link").is_symlink()
    assert not (target / "sub").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_3_the_floor_s_closed_places_stay_closed_for_every_unlink(home, tmp_path, monkeypatch):
    """Under the real outside floor, with Arslan's data folder (which the floor closes) inside the target, and the
    helper given it directly (no card in the way): the descriptor-relative unlinks inside it are refused by seatbelt,
    which judges the real path, and the rest goes. CONTROL: the same job with the data folder elsewhere deletes it
    all."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")

    def tree() -> Path:
        target = tmp_path / "t"
        shutil.rmtree(target, ignore_errors=True)
        (target / "closed").mkdir(parents=True)
        (target / "closed" / "secret").write_text("SECRET")
        (target / "open.txt").write_text("o")
        return target

    for closed, kept in ((True, True), (False, False)):
        target = tree()
        monkeypatch.setenv("ARSLAN_DATA_DIR", str(target / "closed") if closed else str(home / "arslan-data"))
        fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            entry = os.lstat(target)
            job = {"verb": "rm", "force": False, "recursive": True, "empty_dirs": False,
                   "items": [{"fd": fd, "name": "t", "entry": [entry.st_dev, entry.st_ino], "shown": str(target)}]}
            report = delete_held._helper(job, [fd], closed=[], timeout_s=60)
        finally:
            os.close(fd)
        assert (target / "closed" / "secret").exists() is kept, report
        assert not (target / "open.txt").exists()
        if kept:
            # refused by seatbelt where it reached the closed place (opening it, or unlinking in it), and said so
            assert any("closed" in e and "Operation not permitted" in e for e in report["errors"]), report


def test_4_a_failure_partway_says_what_was_deleted_and_what_stayed(home, tmp_path, monkeypatch):
    _no_trash(monkeypatch)
    folder = tmp_path / "nodisk"
    (folder / "locked").mkdir(parents=True)
    (folder / "locked" / "x").write_text("x")
    (folder / "a").write_text("a")
    (folder / "locked").chmod(0o500)
    try:
        card = dt.decide(f"rm -r {folder / 'a'} {folder / 'locked'}", tmp_path)
        out = delete_held.run(card, f"rm -r {folder / 'a'} {folder / 'locked'}", tmp_path)
    finally:
        (folder / "locked").chmod(0o755)
    assert not out["ok"] and out["deleted"] == [str(folder / "a")], out
    assert f"Deleted: {folder / 'a'}" in out["note"] and "Not deleted, and still there" in out["note"]
    assert (folder / "locked" / "x").exists()


@pytest.mark.parametrize("command, tree", [
    ("rm -r d", {"d/f": "f"}),
    ("rm -rf d missing", {"d/f": "f"}),
    ("rm d", {"d/f": "f"}),                            # a folder without -r
    ("rm -d d", {"d/": ""}),                           # an empty folder with -d
    ("rm -d d", {"d/f": "f"}),                         # a non-empty one with -d
    ("rm missing", {}),
    ("rm -f missing", {}),
    ("rm f", {"f": "f"}),
    ("rmdir d", {"d/": ""}),
    ("rmdir d", {"d/f": "f"}),
    ("unlink f", {"f": "f"}),
    ("unlink d", {"d/": ""}),
])
def test_5_it_does_what_bash_rm_does_for_what_plan_reads(home, tmp_path, monkeypatch, command, tree):
    """Main beside head: main runs bash `rm` for a permanent delete, the head its held delete. Same exit status (zero
    or not) and the same entries left."""
    _no_trash(monkeypatch)

    def build(at: Path) -> Path:
        at.mkdir(parents=True)
        for rel, text in tree.items():
            (at / rel.rstrip("/")).parent.mkdir(parents=True, exist_ok=True)
            (at / rel.rstrip("/")).mkdir() if rel.endswith("/") else (at / rel).write_text(text)
        return at

    def left(at: Path) -> list[str]:
        return sorted(str(p.relative_to(at)) for p in at.rglob("*"))
    bash = build(tmp_path / "bash")
    done = subprocess.run(["/bin/bash", "-c", command], cwd=bash, capture_output=True, text=True)
    held = build(tmp_path / "nodisk" / "held")
    card = dt.decide(command, held)
    assert card.mode in ("permanent", "trash"), card               # "trash" only when every target is missing
    out = delete_held.run(card, command, held) if card.mode == "permanent" else dt.move(command, held, card)
    assert (done.returncode == 0) == out["ok"], (command, done.stderr, out)
    assert left(bash) == left(held), command


def test_the_helper_gets_no_path_from_the_command_and_no_environment(home, tmp_path, monkeypatch):
    """Its inputs: the held descriptors, the names from Arslan's own parse, and the flags; nothing of the command's
    environment, and it starts in `/`."""
    _no_trash(monkeypatch)
    folder = tmp_path / "nodisk"
    folder.mkdir()
    (folder / "x").write_text("x")
    seen = {}

    def run(argv, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(argv, 0, '{"removed": [], "errors": []}', "")
    monkeypatch.setattr(delete_held.subprocess, "run", run)
    monkeypatch.setenv("SECRET_TOKEN", "S")
    card = dt.decide(f"rm {folder / 'x'}", tmp_path)
    delete_held.run(card, f"rm {folder / 'x'}", tmp_path)
    assert seen["cwd"] == "/" and "SECRET_TOKEN" not in seen["env"] and set(seen["env"]) == {"PATH", "LANG"}
    assert '"name": "x"' in seen["input"] and str(folder) not in seen["input"].split('"shown"')[0]


# ── the last moment: after the second decision, without a link (which `_open_held` already refuses) ─────────────────

def _after_the_second_decision(monkeypatch, swap):
    real = dt.same_as_card

    def same(card, now):
        answer = real(card, now)
        swap()
        return answer
    monkeypatch.setattr(dt, "same_as_card", same)


@pytest.mark.parametrize("card_kind", ["trash", "permanent"])
def test_an_entry_replaced_in_place_after_the_second_decision_is_never_touched(home, tmp_path, monkeypatch,
                                                                              card_kind):
    """The entry the card judged is replaced by another file under the same name, in the same folder, right after the
    second decision: the move (by the entry's identity) and the held delete (the helper's own identity check) refuse it,
    and the other file stays."""
    base = tmp_path / ("nodisk" if card_kind == "permanent" else "disk") / "d"
    if card_kind == "permanent":
        _no_trash(monkeypatch)
    base.mkdir(parents=True)
    (base / "x").write_text("NAMED")
    command = f"rm {base / 'x'}"
    card = dt.decide(command, tmp_path)

    def replace():
        os.unlink(base / "x")
        (base / "x").write_text("REPLACED")
    _after_the_second_decision(monkeypatch, replace)
    out = delete_held.run(card, command, tmp_path) if card_kind == "permanent" else dt.move(command, tmp_path, card)
    assert not out["ok"] and (base / "x").read_text() == "REPLACED", out
    assert not (home / ".Trash" / "x").exists()


@pytest.mark.parametrize("card_kind", ["trash", "permanent"])
def test_a_folder_replaced_by_another_holding_the_same_entry_is_refused(home, tmp_path, monkeypatch, card_kind):
    """The folder is replaced, right after the second decision, by another real folder holding a hard link to the very
    entry the card judged (so the entry's identity alone can't tell): the folder's identity refuses it, and nothing in
    the other folder is touched."""
    root = tmp_path / ("nodisk" if card_kind == "permanent" else "disk")
    if card_kind == "permanent":
        _no_trash(monkeypatch)
    (root / "d").mkdir(parents=True)
    (root / "other").mkdir()
    (root / "d" / "x").write_text("NAMED")
    os.link(root / "d" / "x", root / "other" / "x")
    (root / "other" / "y").write_text("OTHER")
    command = f"rm {root / 'd' / 'x'}"
    card = dt.decide(command, tmp_path)

    def replace():
        os.rename(root / "d", root / "d.old")
        os.rename(root / "other", root / "d")
    _after_the_second_decision(monkeypatch, replace)
    out = delete_held.run(card, command, tmp_path) if card_kind == "permanent" else dt.move(command, tmp_path, card)
    assert not out["ok"] and sorted(os.listdir(root / "d")) == ["x", "y"], out
    assert (root / "d.old" / "x").exists()


def test_an_entry_replaced_after_the_folders_are_held_is_refused_by_the_helper(home, tmp_path, monkeypatch):
    """Property 1 at the helper itself: the entry is replaced after its folder is held and before the helper looks;
    the helper deletes only the entry the card judged, so nothing."""
    _no_trash(monkeypatch)
    folder = tmp_path / "nodisk"
    folder.mkdir()
    (folder / "x").write_text("NAMED")
    card = dt.decide(f"rm {folder / 'x'}", tmp_path)
    real = delete_held._helper

    def helper(job, fds, **kw):
        os.unlink(folder / "x")
        (folder / "x").write_text("REPLACED")
        return real(job, fds, **kw)
    monkeypatch.setattr(delete_held, "_helper", helper)
    out = delete_held.run(card, f"rm {folder / 'x'}", tmp_path)
    assert not out["ok"] and (folder / "x").read_text() == "REPLACED" and "isn't the one the card named" in out["note"]
