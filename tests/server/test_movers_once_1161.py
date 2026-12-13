"""#1161: Arslan's movers (checkpoint undo's, and the git-hook quarantine; SMART-8's Trash move is gone in v0.1.66) rename exactly one thing:
the entry they checked, from the folder they hold, into the folder they hold, once. A mismatch afterwards is reported
(`delete_to_trash.Unconfirmed`), never moved back. Scratch home folders and data folders only; the real Trash is never
touched."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, delete_to_trash, workspace_paths



def _undo_move(path: Path, root: Path | None = None) -> dict:
    """The mover that stays (undo's, `checkpoints._trash_inside`; v0.1.66 removed SMART-8's): one item into its
    volume's Trash, through its folder held. Where it went, or why not."""
    from server.services import checkpoints, delete_to_trash
    try:
        root = root or path.parent
        return {"ok": True, "to": str(checkpoints._trash_inside(root, str(path.relative_to(root))))}
    except OSError as exc:
        return {"ok": False, "error": str(exc), "unconfirmed": isinstance(exc, delete_to_trash.Unconfirmed)}

def test_an_undo_never_moves_a_folder_that_holds_arslans_data(tmp_path, monkeypatch):
    """#1156 (the audit's F, the "holds" case): checkpoints' undo moves to the Trash what a run made; a folder above
    Arslan's data (where the browsers' sockets live) is refused, whatever the run recorded."""
    from server.services import checkpoints
    data = tmp_path / "work" / "made" / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    with pytest.raises(OSError):
        checkpoints._trash_inside(tmp_path / "work", "made")
    assert data.is_dir()


@pytest.fixture
def scratch_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def test_the_trash_move_refuses_what_is_inside_arslans_data(tmp_path, monkeypatch, scratch_home):
    from server.services import delete_to_trash
    data = Path(os.path.realpath(tmp_path)) / "Arslan"
    (data / "browser_launch").mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    folder = os.open(data, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            delete_to_trash.into_trash(folder, "browser_launch")
    finally:
        os.close(folder)
    assert (data / "browser_launch").is_dir() and not list((scratch_home / ".Trash").glob("*"))


def _swap(a: Path, b: Path) -> None:
    """Exchange two names at once (renamex_np RENAME_SWAP), as the racing process does."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.renamex_np(os.fsencode(a), os.fsencode(b), 2) == 0, os.strerror(ctypes.get_errno())


@pytest.fixture
def swappable(tmp_path, monkeypatch, scratch_home):
    """Arslan's data in S; the run's own folder `work/p/<its name>`; `work/q` a link to S."""
    S = Path(os.path.realpath(tmp_path))
    data = S / "Arslan"
    (data / "agent_browser").mkdir(parents=True)
    (data / "agent_browser" / "Cookies").write_text("session")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    work = S / "work"
    (work / "p" / data.name).mkdir(parents=True)
    os.symlink(S, work / "q")
    return data, work


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
@pytest.mark.parametrize("mover", ["checkpoint undo"])           # v0.1.66: SMART-8's move is removed
def test_a_folder_swapped_between_the_check_and_the_move_never_moves_arslans_data(swappable, monkeypatch, mover):
    """#1158 audit (deterministic): the swap is made at a fixed seam between the check and the move, not raced. The
    old movers moved Arslan's data every time; now what moves is decided through the folder held from the check."""
    from server.services import checkpoints, delete_to_trash
    data, work = swappable
    flip = lambda: _swap(work / "p", work / "q")                    # noqa: E731
    if mover == "checkpoint undo":                                  # after every check, before the move
        name = checkpoints._trash_name
        monkeypatch.setattr(checkpoints, "_trash_name", lambda n: (flip(), name(n))[1])
    else:
        real, calls = delete_to_trash.touches_protected, []
        swap_at = 1 if mover == "SMART-8" else 2                    # 2: inside the move, once its folder is held

        def checked(path):
            verdict = real(path)
            calls.append(path)
            if len(calls) == swap_at:
                flip()
            return verdict
        monkeypatch.setattr(delete_to_trash, "touches_protected", checked)
    try:
        if mover == "checkpoint undo":
            checkpoints._trash_inside(work, f"p/{data.name}")
        else:
            _undo_move(work / "p" / data.name)
    except OSError:
        pass
    assert data.is_dir() and (data / "agent_browser" / "Cookies").read_text() == "session"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_folder_swapped_for_a_link_elsewhere_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit: a link at any component is refused, not followed, wherever it leads: swapped for a link to an
    unrelated folder holding an item of the same name, nothing there moves (and nothing here)."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    (S / "work" / "p" / "x").mkdir(parents=True)
    (S / "unrelated" / "x").mkdir(parents=True)
    os.symlink(S / "unrelated", S / "work" / "q")
    _swap(S / "work" / "p", S / "work" / "q")           # `p` is now the link, as a swap after the check leaves it
    out = _undo_move(S / "work" / "p" / "x", root=S / "work")
    assert not out["ok"] and (S / "unrelated" / "x").is_dir() and (S / "work" / "q" / "x").is_dir()


def test_the_identity_check_refuses_by_itself(tmp_path, monkeypatch, scratch_home):
    """#1158 audit P3-4: the entry's identity refuses Arslan's data even with the path check out of the way (it guards
    a spelling the path check can't see)."""
    from server.services import delete_to_trash
    S = Path(os.path.realpath(tmp_path))
    data = S / "Arslan"
    data.mkdir()
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(delete_to_trash, "touches_protected", lambda path: False)
    for name, folder in (("Arslan", S), (S.name, S.parent)):     # the data itself, and a folder that holds it
        held = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(OSError):
                delete_to_trash.into_trash(held, name)
        finally:
            os.close(held)
    assert data.is_dir()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_disk_trash_swapped_for_a_link_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit P3-1: a disk's Trash (`.Trashes/<uid>`) is opened as it was checked, never resolved again: a
    `.Trashes` swapped for a link after the check is refused, and nothing lands where it leads."""
    from server.services import delete_to_trash
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    uid = str(os.getuid())
    (S / "vol" / ".Trashes" / uid).mkdir(parents=True)
    (S / "outside" / uid).mkdir(parents=True)
    os.symlink(S / "outside", S / "vol" / "elsewhere")
    (S / "vol" / "work").mkdir()
    (S / "vol" / "work" / "x.txt").write_text("x")

    def checked_then_swapped(path):
        _swap(S / "vol" / ".Trashes", S / "vol" / "elsewhere")
        return S / "vol" / ".Trashes" / uid
    monkeypatch.setattr(delete_to_trash, "trash_folder", checked_then_swapped)
    folder = os.open(S / "vol" / "work", os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            delete_to_trash.into_trash(folder, "x.txt")
    finally:
        os.close(folder)
    assert (S / "vol" / "work" / "x.txt").exists() and not list((S / "outside" / uid).iterdir())


_SWAPPER = r"""
import ctypes, os, sys, time
libc = ctypes.CDLL(None, use_errno=True)
swap = libc.renamex_np
swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
until, n = time.time() + float(sys.argv[1]), 0
while time.time() < until:
    n += swap(b"p", b"q", 2) == 0                           # RENAME_SWAP: `p` a real folder, then a link
print(n, flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and renamex_np are macOS-only")
@pytest.mark.parametrize("mover", ["checkpoint undo"])           # v0.1.66: SMART-8's move is removed
def test_a_swapped_folder_never_makes_a_trash_move_take_arslans_data(tmp_path, monkeypatch, mover):
    """#1158 review P2: a process under the real commands profile swaps the run's folder `p` with a link to the folder
    that holds Arslan's data, while Arslan moves `p/<data's name>` (the run's own folder) to the Trash, again and again.
    Both movers checked the path, then moved by path: the data went to the Trash on the 3rd to 14th try. Now each move
    is decided and made through the folder it opened: the run's own folder moves, Arslan's data never does."""
    from server.services import checkpoints
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    S = Path(os.path.realpath(tmp_path))
    monkeypatch.setenv("HOME", str(S / "home"))              # its Trash is the test's
    (S / "home").mkdir()
    data = S / "Arslan"
    (data / "agent_browser").mkdir(parents=True)
    (data / "agent_browser" / "Cookies").write_text("session")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    work = S / "work"
    (work / "p" / data.name).mkdir(parents=True)
    os.symlink(S, work / "q")                               # the folder that holds Arslan's data
    real = os.open(work / "p", os.O_RDONLY | os.O_DIRECTORY)
    for name in ("temp", "cache"):
        (S / name).mkdir()
    profile = S / "swapper.sb"
    profile.write_text(command_sandbox.commands_profile(work, temp=S / "temp", offline=True, cache=S / "cache"))
    seconds = 8.0
    swapper = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _SWAPPER,
                                str(seconds)], cwd=work, stdout=subprocess.PIPE, text=True)
    import time
    moved = tries = 0
    until = time.time() + seconds - 1
    try:
        time.sleep(0.3)
        while time.time() < until and data.exists():
            tries += 1
            try:
                if mover == "checkpoint undo":
                    checkpoints._trash_inside(work, f"p/{data.name}")
                    moved += 1
                else:
                    moved += bool(_undo_move(work / "p" / data.name)["ok"])
            except OSError:
                pass
            try:
                os.mkdir(data.name, dir_fd=real)            # the run's own folder, made again
            except FileExistsError:
                pass
    finally:
        swaps = int(swapper.communicate(timeout=60)[0].strip() or 0)
        os.close(real)
    assert data.exists() and (data / "agent_browser" / "Cookies").read_text() == "session", (tries, moved)
    assert swaps > 1000 and moved > 0, (swaps, tries, moved)  # the race ran, and moves happened


# ── #1161: one rename, never a move back ──────────────────────────────────────────────────────────────────────────

def _listing(folder: Path) -> list[str]:
    return sorted(os.listdir(folder))


@pytest.fixture
def renames(monkeypatch):
    """Every rename the movers make, by source and destination folder; and a seam to act right after the one rename."""
    real, seen, after = delete_to_trash._rename_excl, [], []

    def recorded(src, name, dst, target):
        seen.append((str(workspace_paths.fd_path(src)), name, str(workspace_paths.fd_path(dst)), target))
        real(src, name, dst, target)
        for act in after:
            act(workspace_paths.fd_path(dst), target)
    monkeypatch.setattr(delete_to_trash, "_rename_excl", recorded)
    return seen, after


def _swap_in_a_foreign_item(where: Path, target: str) -> None:
    """What a leftover process that may write the destination does right after the move: the moved item aside, a
    file of its own in its place."""
    os.rename(where / target, where / f"{target}-aside")
    (where / target).write_text("FOREIGN")
    os.chmod(where / target, 0o755)


def test_a_swap_in_the_trash_after_the_move_never_reaches_the_folder_it_came_from(tmp_path, monkeypatch, scratch_home,
                                                                                  renames):
    """The audit's seam: the item in the Trash is swapped for a foreign file right after the rename. Before #1161 the
    mover looked, saw a mismatch and renamed the foreign file back into the source folder (round 2's P1: from a folder
    a leftover may write into one it may not). Now the source folder gains no entry, and the result says what is in the
    Trash under that name, never that nothing was moved."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    work = Path(os.path.realpath(tmp_path)) / "work"
    work.mkdir()
    (work / "x.txt").write_text("checked")
    (work / "keep.txt").write_text("kept")
    seen, after = renames
    after.append(_swap_in_a_foreign_item)
    out = _undo_move(work / "x.txt")
    assert _listing(work) == ["keep.txt"]                      # nothing came back, the foreign file least of all
    trash = Path(os.path.realpath(scratch_home)) / ".Trash"
    landed = trash / "Arslan undo x.txt"                      # undo's mover names what it moves
    assert landed.read_text() == "FOREIGN" and (trash / "Arslan undo x.txt-aside").read_text() == "checked"
    assert not out["ok"] and out["unconfirmed"]                # #1161: said as unconfirmed, never moved back
    assert [(src, dst) for src, _, dst, _ in seen] == [(str(work), str(trash))]     # one rename, out of the source


def test_an_entry_changed_before_the_rename_is_reported_and_never_moved_back(tmp_path, monkeypatch, scratch_home):
    """The source side: the entry checked was swapped before the rename, so the one rename moves the swapped-in item.
    It stays in the Trash and is reported; the folder it came from gains no entry (`checked-aside` is the swap's)."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    work = Path(os.path.realpath(tmp_path)) / "work"
    work.mkdir()
    (work / "x").write_text("checked")
    (work / "other").write_text("swapped in")
    real = delete_to_trash._rename_excl

    def swap_first(src, name, dst, target):
        os.rename(work / name, work / "checked-aside")
        os.rename(work / "other", work / name)
        return real(src, name, dst, target)
    monkeypatch.setattr(delete_to_trash, "_rename_excl", swap_first)
    folder = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(delete_to_trash.Unconfirmed) as caught:
            delete_to_trash.into_trash(folder, "x")
    finally:
        os.close(folder)
    trash = Path(os.path.realpath(scratch_home)) / ".Trash"
    assert caught.value.where == trash / "x" and (trash / "x").read_text() == "swapped in"
    assert _listing(work) == ["checked-aside"]
    assert "nothing was put back" in str(caught.value) and "nothing was moved" not in str(caught.value)


_PLANTER = r"""
import os, sys, time
home, seconds = sys.argv[1], float(sys.argv[2])
trash, agents = os.path.join(home, ".Trash"), os.path.join(home, "Library", "LaunchAgents")
def out(label, call):
    try:
        call()
        print(label, "OK", flush=True)
    except OSError as exc:
        print(label, "EPERM" if exc.errno in (1, 13) else exc.errno, flush=True)
def plant(folder):
    def go():
        with open(os.path.join(folder, ".probe"), "w") as f:
            f.write("x")
        os.unlink(os.path.join(folder, ".probe"))
    return go
out("control-launchagents", plant(agents))     # the folder the item comes from: never writable here
out("control-trash", plant(trash))             # the Trash: writable on main before #1162 closes it
until, n = time.time() + seconds, 0
while time.time() < until:
    try:
        for name in os.listdir(trash):
            if name.startswith("a") and name.endswith(".plist"):
                with open(os.path.join(trash, ".plant"), "w") as f:
                    f.write("PLANTED")
                os.rename(os.path.join(trash, ".plant"), os.path.join(trash, name))
                n += 1
    except OSError:
        pass
print("plants", n, flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_a_leftover_planting_in_the_trash_never_gets_a_file_into_launchagents(tmp_path, monkeypatch):
    """Round 2's P1, raced under the real commands profile: a leftover process whose work folder is the home folder
    keeps replacing what Arslan moves into the Trash with its own file, while Arslan moves `~/Library/LaunchAgents/a
    .plist` there again and again. CONTROL: the leftover can't write LaunchAgents itself. The put-back moved its file
    there; now nothing is ever moved out of the Trash."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    home = Path(os.path.realpath(tmp_path)) / "home"
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (home / ".Trash").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "Library" / "Application Support" / "Arslan"))
    for name in ("temp", "cache"):
        (tmp_path / name).mkdir()
    profile = tmp_path / "leftover.sb"
    profile.write_text(command_sandbox.commands_profile(home, temp=tmp_path / "temp", offline=True,
                                                        cache=tmp_path / "cache"))
    seconds = 4.0
    leftover = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _PLANTER,
                                 str(home), str(seconds)], cwd=home, stdout=subprocess.PIPE, text=True,
                                env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    import time
    moves = 0
    until = time.time() + seconds - 0.5
    try:
        time.sleep(0.3)
        while time.time() < until:
            (agents / "a.plist").write_text("ARSLAN'S")
            _undo_move(agents / "a.plist")
            moves += 1
            assert all((agents / name).read_text() != "PLANTED" for name in os.listdir(agents)), moves
    finally:
        seen = dict(line.split(" ", 1) for line in leftover.communicate(timeout=60)[0].splitlines())
    assert seen["control-launchagents"] == "EPERM", seen
    assert moves > 50, moves
    if seen["control-trash"] == "OK":               # main without #1162: the race ran
        assert int(seen["plants"]) > 0, seen
    assert not any((agents / name).read_text() == "PLANTED" for name in os.listdir(agents))


# ── #1161 review rounds 1 and 2 ──────────────────────────────────────────────────────────────────────────────────────────


def _image(tmp_path: Path, fs: str, name: str) -> Path:
    """A scratch disk image of `fs`, attached at a folder in `tmp_path` (detached by the fixture below)."""
    image, mount = tmp_path / f"{name}.dmg", tmp_path / "mnt" / name
    mount.mkdir(parents=True)
    subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-size", "32m", "-fs", fs, "-volname", name, str(image)],
                   check=True, capture_output=True)
    subprocess.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)],
                   check=True, capture_output=True)
    return Path(os.path.realpath(mount))


@pytest.fixture
def images(tmp_path):
    attached: list[Path] = []

    def make(fs, name):
        try:
            mount = _image(tmp_path, fs, name)
        except (OSError, subprocess.CalledProcessError) as exc:
            pytest.skip(f"can't attach a {fs} image here: {exc}")
        attached.append(mount)
        return mount
    yield make
    for mount in attached:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(mount)], capture_output=True)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_on_exfat_the_mover_refuses_and_on_apfs_makes_its_trash_through_the_disk(images, scratch_home, tmp_path,
                                                                                 monkeypatch):
    """P3-2 and P3-6, for the mover that stays (undo's): on exFAT a rename can't refuse to replace an item, so it
    refuses, never risking an earlier Trash item; on an APFS disk whose `.Trashes` has no folder for this user yet, it
    is made (0700) through the held `.Trashes`, and the item goes there."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    uid = str(os.getuid())
    exfat, apfs = images("ExFAT", "EXF"), images("APFS", "APF")
    for disk in (exfat, apfs):
        (disk / ".Trashes").mkdir()
        (disk / "x.txt").write_text("x")
    out = _undo_move(exfat / "x.txt")
    assert not out["ok"] and (exfat / "x.txt").exists()
    out = _undo_move(apfs / "x.txt")
    assert out["ok"] and (apfs / ".Trashes" / uid / "Arslan undo x.txt").read_text() == "x"
    assert os.stat(apfs / ".Trashes" / uid).st_mode & 0o777 == 0o700




@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
@pytest.mark.parametrize("fs", ["APFS", "HFS+"])
def test_a_finder_made_trashes_with_no_read_still_takes_the_first_delete(images, scratch_home, tmp_path, monkeypatch,
                                                                         fs):
    """Round 2's P2-b: Finder makes a disk's `.Trashes` d-wx-wx-wt (0o1333, no read). With no folder for this user in
    it yet, opening `.Trashes` to read was refused, so the first delete on that disk failed. It is now held for
    search; `<uid>` is made in it (0700) and the item goes there, and so does a second one."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    uid = str(os.getuid())
    disk = images(fs, fs[:3].replace("+", ""))
    (disk / ".Trashes").mkdir()
    os.chmod(disk / ".Trashes", 0o1333)
    try:
        for name in ("x.txt", "y.txt"):
            (disk / name).write_text(name)
            out = _undo_move(disk / name)
            assert out["ok"], out
    finally:
        os.chmod(disk / ".Trashes", 0o755)
    assert sorted(os.listdir(disk / ".Trashes" / uid)) == ["Arslan undo x.txt", "Arslan undo y.txt"]
    assert os.stat(disk / ".Trashes" / uid).st_mode & 0o777 == 0o700


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_the_search_open_never_follows_a_link_above_it(tmp_path, monkeypatch):
    """R14: the fallback, taken when opening to read is refused, still refuses a link in ANY component of its path,
    not only the last one (O_NOFOLLOW_ANY): the read open refused (as macOS's privacy protection would), and by then a
    folder above is a link. CONTROL: the same folder by its own path opens for search."""
    from server.services import root_pin
    base = Path(os.path.realpath(tmp_path))
    real_home = base / "home"
    (real_home / ".Trash").mkdir(parents=True)
    (base / "via").symlink_to(real_home)

    def refused(path):
        raise PermissionError(1, "Operation not permitted", path)
    monkeypatch.setattr(root_pin, "open_folder", refused)
    os.close(delete_to_trash._open_held(real_home / ".Trash"))
    with pytest.raises(OSError):
        os.close(delete_to_trash._open_held(base / "via" / ".Trash"))


def test_a_disks_uid_folder_is_made_in_the_trashes_held_not_by_path(tmp_path, monkeypatch):
    """R16: `.Trashes/<uid>` is made through the `.Trashes` held open, so a `.Trashes` swapped for another folder
    after it was opened gets nothing; the held one gets the folder (0700)."""
    disk = Path(os.path.realpath(tmp_path)) / "disk"
    (disk / ".Trashes").mkdir(parents=True)
    uid = str(os.getuid())
    real = delete_to_trash._open_held

    def then_swap(folder):
        fd = real(folder)
        if folder.name == ".Trashes":
            os.rename(disk / ".Trashes", disk / "held")
            (disk / ".Trashes").mkdir()
        return fd
    monkeypatch.setattr(delete_to_trash, "_open_held", then_swap)
    os.close(delete_to_trash._open_trash(disk / ".Trashes" / uid))
    assert os.listdir(disk / ".Trashes") == [] and os.listdir(disk / "held") == [uid]
    assert os.stat(disk / "held" / uid).st_mode & 0o777 == 0o700


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_a_write_only_folder_still_gives_up_its_item(tmp_path, monkeypatch, scratch_home):
    """A folder that can be written but not read (0o300): `rm box/x.txt` (SMART-8) and undo's move of a file the run
    made there worked in beta.1 and were refused after #1178 (the folder was opened to read). The folder is now held for
    search only (O_SEARCH, still no link in any component), which is all the move needs, and both work again."""
    from server.services import checkpoints
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    box = S / "box"
    box.mkdir()
    (box / "x.txt").write_text("x")
    (box / "made.txt").write_text("made")
    box.chmod(0o300)
    try:
        out = _undo_move(box / "x.txt")
        moved = checkpoints._trash_inside(S, "box/made.txt")
    finally:
        box.chmod(0o755)
    trash = Path(os.path.realpath(scratch_home)) / ".Trash"
    assert out["ok"], out
    assert (trash / "Arslan undo x.txt").read_text() == "x" and moved.read_text() == "made"
    assert sorted(os.listdir(box)) == []


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
@pytest.mark.parametrize("read_open", ["refused by the mode", "refused as privacy protection would (a seam)"])
def test_a_write_only_folder_under_a_link_is_refused_by_both_movers(tmp_path, monkeypatch, scratch_home, read_open):
    """The search-only open still refuses a link in any component (O_NOFOLLOW_ANY), through both movers: a 0o300
    folder whose folder above is now a link gives nothing to `rm` (SMART-8) or to undo, and nothing moves. With the
    read open refused for every folder (a seam, as macOS's privacy protection would refuse it), the search-only
    fallback is what's taken, and it refuses too. CONTROL: the same folder by its own path gives up its item."""
    from server.services import checkpoints, root_pin
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    box = S / "real" / "box"
    box.mkdir(parents=True)
    for name in ("x.txt", "made.txt", "ctl.txt", "ctl-undo.txt"):
        (box / name).write_text(name)
    (S / "via").symlink_to(S / "real")
    if read_open.startswith("refused as"):
        def refused(path):
            raise PermissionError(1, "Operation not permitted", path)
        monkeypatch.setattr(root_pin, "open_folder", refused)
    box.chmod(0o300)
    try:
        with pytest.raises(OSError):
            delete_to_trash.into_trash(delete_to_trash._open_held(S / "via" / "box"), "x.txt")
        with pytest.raises(OSError):
            checkpoints._trash_inside(S, "via/box/made.txt")
        controlled = Path(_undo_move(box / "ctl.txt")["to"])
        undone = checkpoints._trash_inside(S / "real", "box/ctl-undo.txt")      # CONTROL for undo, under the seam too
    finally:
        box.chmod(0o755)
    assert sorted(os.listdir(box)) == ["made.txt", "x.txt"]
    assert controlled.read_text() == "ctl.txt" and undone.read_text() == "ctl-undo.txt"
