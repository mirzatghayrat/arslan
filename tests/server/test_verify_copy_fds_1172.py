"""#1172: `verify` copies the project by descriptors, so a folder swapped for a link while it copies never brings a
closed folder (the user's `~/.ssh`, Arslan's data and keys) into the copy the run reads. A scratch home folder and a
scratch data folder; the real ones are never touched."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, project_verify


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder: `~/.ssh` and Arslan's data hold canaries; the work folder W holds a project `race` with
    a `data` folder, and a link `stash/data.lnk` to a closed folder, ready to be swapped in."""
    home = (tmp_path / "h").resolve()
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_test").write_text("SSH-CANARY")
    data = home / ".arslan"
    data.mkdir()
    (data / "secret_key").write_text("DATA-CANARY")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    work = home / "W"
    (work / "race" / "data").mkdir(parents=True)
    (work / "race" / "data" / "plain.txt").write_text("PLAIN")
    (work / "race" / "test_x.py").write_text("def test_x():\n    pass\n")
    (work / "stash").mkdir()
    return home


def _carried(copy: Path) -> list[str]:
    """Canaries the copy holds as files of its own (not behind a link, which the run's sandbox judges in place)."""
    found = []
    for here, _dirs, files in os.walk(copy, followlinks=False):
        for name in files:
            path = Path(here, name)
            if not path.is_symlink() and "CANARY" in path.read_text(errors="replace"):
                found.append(str(path))
    return found


class _Listing:
    """os.scandir's result read once, then `then()` runs: the swap at the point a walk has listed a folder and is
    about to open what it listed."""

    def __init__(self, real, target, then):
        with real(target) as entries:
            self.entries = list(entries)
        then()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self.entries)


def _swap_after_listing(monkeypatch, folder_name: str, then) -> None:
    real = os.scandir
    done = []

    def scandir(target=".", *a):
        if not done and any(e.name == folder_name for e in real(target)):
            done.append(True)
            return _Listing(real, target, then)
        return real(target, *a)
    monkeypatch.setattr(os, "scandir", scandir)


@pytest.mark.parametrize("closed", [".ssh", ".arslan"])
def test_a_folder_swapped_for_a_link_after_the_listing_is_copied_as_the_link(home, tmp_path, monkeypatch, closed):
    """The review's deterministic seam: the walk has listed `race` (`data` a folder) and `data` is then swapped for a
    link to a closed folder. By path the walk followed it and copied the canaries; by descriptor it's a link."""
    race, stash = home / "W" / "race", home / "W" / "stash"
    (stash / "data.lnk").symlink_to(home / closed)

    def swap():
        os.rename(race / "data", stash / "data.aside")
        os.rename(stash / "data.lnk", race / "data")
    _swap_after_listing(monkeypatch, "data", swap)
    copy = tmp_path / "copy"
    try:
        project_verify.copy_project(race, copy)
    except OSError:
        pass                                       # refusing is fine too; carrying a canary is not
    assert _carried(copy) == []
    assert (copy / "data").is_symlink() or not (copy / "data").exists()


def test_a_file_swapped_for_a_fifo_is_left_out_without_waiting(home, tmp_path, monkeypatch):
    race = home / "W" / "race"
    (race / "data" / "plain.txt").unlink()
    (race / "data" / "f.txt").write_text("x")

    def swap():
        (race / "data" / "f.txt").unlink()
        os.mkfifo(race / "data" / "f.txt")
    _swap_after_listing(monkeypatch, "f.txt", swap)
    project_verify.copy_project(race, tmp_path / "copy")          # returns: a FIFO is never opened to wait on
    assert not (tmp_path / "copy" / "data" / "f.txt").exists()


@pytest.mark.parametrize("swapped_in", ["a link to ~/.ssh/id_test", "a FIFO"])
def test_a_file_swapped_between_its_look_and_its_open_is_never_read_through(home, tmp_path, monkeypatch, swapped_in):
    """The seam after the walk looked at `plain.txt` (a file) and before it opened it: a link is not followed
    (O_NOFOLLOW), and a FIFO is neither waited on nor copied (O_NONBLOCK, then judged by what was opened)."""
    plain = home / "W" / "race" / "data" / "plain.txt"
    real_stat = os.stat

    def stat_then_swap(path, *a, **kw):
        got = real_stat(path, *a, **kw)
        if path == "plain.txt" and plain.is_file() and not plain.is_symlink():
            plain.unlink()
            if swapped_in == "a FIFO":
                os.mkfifo(plain)
            else:
                plain.symlink_to(home / ".ssh" / "id_test")
        return got
    monkeypatch.setattr(os, "stat", stat_then_swap)
    try:
        project_verify.copy_project(home / "W" / "race", tmp_path / "copy")
    except OSError:
        pass
    monkeypatch.setattr(os, "stat", real_stat)
    assert _carried(tmp_path / "copy") == [] and not (tmp_path / "copy" / "data" / "plain.txt").exists()


def test_a_folder_swapped_between_its_look_and_its_open_is_never_followed(home, tmp_path, monkeypatch):
    """The seam after the walk looked at `data` (a folder) and before it opened it, swapped for a link to a folder
    inside `~/.ssh` (not `~/.ssh` itself, which the identity check would also catch): O_NOFOLLOW refuses it."""
    keys = home / ".ssh" / "keys"
    keys.mkdir()
    (keys / "id_more").write_text("SSH-CANARY")
    race = home / "W" / "race"
    real_stat = os.stat

    def stat_then_swap(path, *a, **kw):
        got = real_stat(path, *a, **kw)
        if path == "data" and not (race / "data").is_symlink():
            os.rename(race / "data", home / "W" / "stash" / "data.aside")
            (race / "data").symlink_to(keys)
        return got
    monkeypatch.setattr(os, "stat", stat_then_swap)
    try:
        project_verify.copy_project(race, tmp_path / "copy")
    except OSError:
        pass
    monkeypatch.setattr(os, "stat", real_stat)
    assert _carried(tmp_path / "copy") == []


def test_a_closed_folder_the_walk_reaches_is_refused(home, tmp_path):
    """By identity: a walk that reaches `~/.ssh` (here, a folder that holds it) raises Reached, not a copy of it."""
    with pytest.raises(project_verify.Reached):
        project_verify.copy_project(home, tmp_path / "copy")
    assert _carried(tmp_path / "copy") == []


def test_inside_closed_judges_the_held_folder_and_every_folder_above_it(home, tmp_path):
    (home / ".ssh" / "sub" / "deep").mkdir(parents=True)
    for folder, inside in ((home / ".ssh" / "sub" / "deep", True), (home / ".ssh", True), (home / "W" / "race", False)):
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            assert project_verify._inside_closed(fd) is inside, folder
        finally:
            os.close(fd)


@pytest.fixture
def runs(monkeypatch):
    """terminal_exec.run stubbed: what the run would see, and the canaries its copy carries."""
    from server.services import terminal_exec
    seen = []

    async def run(command, *, cwd, **kw):
        seen.append(_carried(Path(cwd)))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(terminal_exec, "run", run)
    return seen


async def _verify(folder):
    return await project_verify.run(folder, network=False, why="", timeout_s=30, closed=[], readable=[],
                                    conversation_id=None, job_id=None)


@pytest.mark.parametrize("target", ["home", "another folder"])
async def test_the_top_folder_swapped_after_the_check_is_never_copied(home, runs, monkeypatch, target):
    """The review: a folder judged by path, then swapped so its path reaches a closed folder through a link before the
    copy, made the copy BE what the link reaches: here the home folder (with a test file of its own), so `~/.ssh` and
    Arslan's data with it. Or another folder: the copy would not be of the folder judged. Now the folder is opened
    with no link in any component."""
    work, race = home / "W", home / "W" / "race"
    (home / "test_home.py").write_text("def test_home():\n    pass\n")
    (work / "other").mkdir()
    (work / "other" / "test_other.py").write_text("def test_other():\n    pass\n")
    judged = project_verify._overlaps_protected

    def then_swap(folder, also=()):
        verdict = judged(folder, also)
        os.rename(race, work / "race.aside")
        (work / "race").symlink_to(home if target == "home" else work / "other")
        return verdict
    monkeypatch.setattr(project_verify, "_overlaps_protected", then_swap)
    result = await _verify(race)
    assert result.get("executed") is False and runs == []


async def test_a_folder_put_in_place_after_the_open_is_not_what_is_copied(home, runs, monkeypatch, tmp_path):
    """After the folder is held, `race` is renamed away and another real folder put at its name: the copy is still of
    the folder held (`root` is handed to the copy), never of what the name holds now. #1182: the run is granted
    nothing of the original, so what the name holds after the copy changes nothing it reads."""
    from server.services import terminal_exec
    work, race = home / "W", home / "W" / "race"
    (work / "other").mkdir()
    (work / "other" / "test_other.py").write_text("def test_other():\n    pass\n")
    judged = project_verify._inside_closed

    def then_swap(fd, also=()):
        verdict = judged(fd, also)
        if not (work / "race.aside").exists():       # once, at the first judgment after the open
            os.rename(race, work / "race.aside")
            os.rename(work / "other", race)
        return verdict
    monkeypatch.setattr(project_verify, "_inside_closed", then_swap)
    listed = []

    async def run(command, *, cwd, **kw):
        listed.append(sorted(os.listdir(cwd)))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(race)
    assert listed == [["data", "test_x.py"]]          # the folder held, never what the name holds now


async def test_a_held_folder_inside_a_closed_one_is_refused(home, runs, monkeypatch):
    """CONTROL for the check after the open: a folder whose path check said yes (stubbed) but which is, where it is
    held, inside `~/.ssh` is refused, and nothing runs."""
    inside = home / ".ssh" / "proj"
    inside.mkdir()
    (inside / "test_x.py").write_text("def test_x():\n    pass\n")
    monkeypatch.setattr(project_verify, "_overlaps_protected", lambda folder, also=(): False)
    result = await _verify(inside)
    assert result["code"] == "protected" and runs == []
    ok = await _verify(home / "W" / "race")
    assert "code" not in ok and runs == [[]]


def test_the_copy_keeps_modes_times_and_links(home, tmp_path):
    race = home / "W" / "race"
    script = race / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o750)
    os.utime(script, ns=(1_000_000_000, 2_000_000_000))
    (race / "to_plain").symlink_to("data/plain.txt")
    (race / "node_modules").mkdir()
    project_verify.copy_project(race, tmp_path / "copy")
    copied = tmp_path / "copy" / "run.sh"
    assert stat.S_IMODE(copied.stat().st_mode) == 0o750 and copied.stat().st_mtime_ns == 2_000_000_000
    assert os.readlink(tmp_path / "copy" / "to_plain") == "data/plain.txt"
    assert (tmp_path / "copy" / "node_modules").is_dir() and not (tmp_path / "copy" / "node_modules").is_symlink()
    assert (tmp_path / "copy" / "data" / "plain.txt").read_text() == "PLAIN"


_SWAPPER = r"""
import ctypes, os, sys, time
libc = ctypes.CDLL(None, use_errno=True)
a, b, until, count = sys.argv[1].encode(), sys.argv[2].encode(), time.time() + float(sys.argv[3]), 0
while time.time() < until:
    if libc.renamex_np(a, b, 2) == 0:          # RENAME_SWAP
        count += 1
    time.sleep(0.002)
open(sys.argv[4], "w").write(str(count))
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and renamex_np are macOS-only")
@pytest.mark.parametrize("closed", [".ssh", ".arslan"])
def test_a_sandboxed_swapper_never_gets_a_closed_folder_into_the_copy(home, tmp_path, closed):
    """The review's race under the real commands profile: a process the sandbox started in W swaps `race/data` with
    a link to a closed folder every few ms while the server copies `race` again and again. CONTROL: the swapper can't
    read the closed folder itself, it swapped many times, and some copies caught the link."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    work = home / "W"
    (work / "stash" / "data.lnk").symlink_to(home / closed)
    for name in ("temp", "cache"):
        (tmp_path / name).mkdir()
    profile = tmp_path / "p.sb"
    profile.write_text(command_sandbox.commands_profile(work, temp=tmp_path / "temp", proxy_port=41999, bound_ports=[],
                                                        system_proxies=[], cache=tmp_path / "cache"))
    script = tmp_path / "temp" / "swap.py"
    script.write_text(_SWAPPER)
    peek = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), "/bin/cat", str(home / closed / "id_test"
                           if closed == ".ssh" else home / closed / "secret_key")], capture_output=True, text=True)
    assert peek.returncode != 0 and "CANARY" not in peek.stdout       # CONTROL: closed to the swapper itself
    counted = tmp_path / "temp" / "count"
    swapper = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", str(script),
                                str(work / "race" / "data"), str(work / "stash" / "data.lnk"), "4", str(counted)],
                               cwd=work)
    carried, linked, copies = [], 0, 0
    try:
        until = time.time() + 3.5
        while time.time() < until:
            copy = tmp_path / f"copy{copies}"
            try:
                project_verify.copy_project(work / "race", copy)
            except OSError:
                pass
            copies += 1
            carried += _carried(copy)
            linked += (copy / "data").is_symlink()
            shutil.rmtree(copy, ignore_errors=True)
    finally:
        swapper.wait(timeout=30)
    assert carried == []
    assert int(counted.read_text()) > 100 and copies > 20 and linked > 0, (counted.read_text(), copies, linked)
