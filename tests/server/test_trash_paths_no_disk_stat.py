"""`trash_paths` names each mounted disk's `.Trashes` without looking at the disk. An external disk that stalled (a
slow USB disk being written to) froze the whole server for minutes: `sorted(Path("/Volumes").glob("*/.Trashes"))`
stat'ed each disk's `.Trashes` on the event loop, on run_command's way to its sandbox. A scratch home folder and a
scratch stand-in for `/Volumes`; the real ones are never read."""
from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from server.services import command_sandbox, sandbox_profile


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = (tmp_path / "h").resolve()
    (home / ".Trash").mkdir(parents=True)
    data = home / "Library" / "Application Support" / "Arslan"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    return home


@pytest.fixture
def volumes(tmp_path):
    """Three disks: one with a Trash, one with none yet, and a link to the boot disk (as `Macintosh HD` is to `/`),
    here a stand-in root that has a `.Trashes`."""
    base = tmp_path.resolve()
    volumes = base / "Volumes"
    (volumes / "One" / ".Trashes").mkdir(parents=True)
    (volumes / "Two").mkdir()
    (base / "root" / ".Trashes").mkdir(parents=True)
    (volumes / "Boot").symlink_to(base / "root")
    return volumes


def _before(home: Path, volumes: Path) -> list[Path]:
    """`trash_paths` as it was before this fix, kept here to compare its list with today's."""
    spelt = home / ".Trash"
    disks = [Path("/.Trashes"), *sorted(volumes.glob("*/.Trashes"))]
    real = sandbox_profile.real
    return list(dict.fromkeys([spelt, real(spelt), *disks, *map(real, disks)]))


@pytest.fixture
def disk_looks(monkeypatch, volumes):
    """Every stat or lstat of a disk in `volumes`, or of anything on one, recorded (what a stalled disk would hang on),
    a listed entry's own `stat`, `is_dir` and `is_file` included: each can look at the disk. Reading the folder
    `volumes` itself, on the boot disk, is not a look at a disk."""
    seen: list[tuple[str, str]] = []

    def on_a_disk(path) -> bool:
        try:
            text = os.fsdecode(path)
        except TypeError:
            return False                    # a descriptor: not a path under the stand-in
        return os.path.abspath(text).startswith(str(volumes) + os.sep)

    for name in ("stat", "lstat"):
        original = getattr(os, name)

        def recorded(path, *args, _original=original, _name=name, **kwargs):
            if on_a_disk(path):
                seen.append((_name, os.fsdecode(path)))
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(os, name, recorded)

    class Entry:
        def __init__(self, entry):
            self._entry, self.name, self.path = entry, entry.name, entry.path

        def is_symlink(self):
            return self._entry.is_symlink()

        def __getattr__(self, name):
            if name in ("stat", "is_dir", "is_file"):
                seen.append((name, self.path))
            return getattr(self._entry, name)

    class Listing:
        def __init__(self, found):
            self._found = found

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._found.close()

        def __iter__(self):
            return map(Entry, self._found)

    scandir = os.scandir

    def listed(path=".", *args):
        if on_a_disk(path):
            seen.append(("scandir", os.fsdecode(path)))
        return Listing(scandir(path, *args)) if path == volumes else scandir(path, *args)

    monkeypatch.setattr(os, "scandir", listed)
    return seen


def test_trash_paths_never_looks_at_a_mounted_disk(home, volumes, disk_looks):
    """The fix: the disks are named from `volumes`' own entries; nothing on a disk is stat'ed or resolved."""
    sandbox_profile.trash_paths(volumes=volumes)
    assert disk_looks == []


def test_closed_to_reads_never_looks_at_a_mounted_disk(home, volumes, disk_looks, monkeypatch):
    """run_command's closed list (`command_sandbox.closed_to_reads`, which the executor passes to `move_report`) names
    each disk's Trash, still without looking at a disk."""
    monkeypatch.setattr(sandbox_profile, "VOLUMES", volumes)
    closed = command_sandbox.closed_to_reads([])
    assert disk_looks == []
    assert {volumes / "One" / ".Trashes", volumes / "Two" / ".Trashes", volumes / "Boot" / ".Trashes"} <= set(closed)


def test_every_disk_is_listed_whether_or_not_its_trash_is_there(home, volumes):
    """Before and after, on the same stand-in: every path the old scan listed is still listed (the link's real place
    too, spelt from the link), and the only path added is the Trash of the disk that has none yet. A caller that refuses
    a folder for holding a listed path looks whether it is there (`test_verify_runs_at_the_root_of_a_disk_with_no_trash`)."""
    before = _before(home, volumes)
    after = sandbox_profile.trash_paths(volumes=volumes)
    boot = sandbox_profile.real(Path("/.Trashes"))
    assert before == list(dict.fromkeys([home / ".Trash", Path("/.Trashes"), volumes / "Boot" / ".Trashes",
                                         volumes / "One" / ".Trashes", boot, volumes.parent / "root" / ".Trashes"]))
    assert after == list(dict.fromkeys([home / ".Trash", Path("/.Trashes"), boot, volumes / "Boot" / ".Trashes",
                                        volumes.parent / "root" / ".Trashes", volumes / "One" / ".Trashes",
                                        volumes / "Two" / ".Trashes"]))
    assert set(before) <= set(after)
    assert set(after) - set(before) == {volumes / "Two" / ".Trashes"}


def test_no_volumes_folder_lists_the_home_and_boot_trash_only(home, tmp_path):
    """`volumes` missing is not an error: the home folder's and the boot disk's Trash are still listed."""
    listed = sandbox_profile.trash_paths(volumes=tmp_path / "missing")
    assert listed[0] == home / ".Trash" and Path("/.Trashes") in listed
    assert not any(p.is_relative_to(tmp_path / "missing") for p in listed)


def test_a_volumes_folder_this_process_may_not_list_is_not_an_error(home, volumes, monkeypatch):
    """As `glob` had it: not allowed to list `volumes` leaves the home folder's and the boot disk's Trash."""
    monkeypatch.setattr(os, "scandir", _failing(volumes, errno.EACCES, at="open"))
    assert sandbox_profile.trash_paths(volumes=volumes)[0] == home / ".Trash"


@pytest.mark.parametrize("at", ["open", "part way"])
def test_a_listing_that_fails_is_raised_never_a_shorter_list(home, volumes, monkeypatch, at):
    """Max review P2-1: any error ("too many open files") gave no disk at all, so every disk's Trash dropped off the
    closed list without a word. Raised, the call is refused, as before this fix."""
    monkeypatch.setattr(os, "scandir", _failing(volumes, errno.EMFILE, at=at))
    with pytest.raises(OSError) as failed:
        sandbox_profile.trash_paths(volumes=volumes)
    assert failed.value.errno == errno.EMFILE


def _failing(volumes: Path, code: int, *, at: str):
    """os.scandir that fails for `volumes`, when it is opened or after its first entry."""
    real = os.scandir

    class Breaks:
        def __init__(self):
            self._found = real(volumes)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._found.close()

        def __iter__(self):
            yield next(self._found)
            raise OSError(code, os.strerror(code))

    def scandir(path=".", *args):
        if path != volumes:
            return real(path, *args)
        if at == "open":
            raise OSError(code, os.strerror(code))
        return Breaks()
    return scandir
