"""#1161: Arslan's movers (SMART-8's Trash move, checkpoint undo's, the git-hook quarantine) rename exactly one thing:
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
@pytest.mark.parametrize("mover", ["checkpoint undo", "SMART-8", "SMART-8, after its folder is opened"])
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
            delete_to_trash.move(f"rm -rf {work}/p/{data.name}", Path("/"))
    except OSError:
        pass
    assert data.is_dir() and (data / "agent_browser" / "Cookies").read_text() == "session"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_hooks_folder_swapped_before_the_quarantine_never_moves_arslans_keys(tmp_path, monkeypatch, scratch_home):
    """#1158 audit, the other movers: git_config_guard quarantines a new hook from a hooks folder in the work folder,
    which a leftover process may write. Named as Arslan's keys folder, with the hooks folder swapped for a link to the
    home folder just before the move: the old move by path took ~/.arslan; through descriptors it is refused."""
    from server.services import git_config_guard
    keys = scratch_home / ".arslan"
    keys.mkdir()
    (keys / "secret_key").write_text("key")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "box")
    work = Path(os.path.realpath(tmp_path)) / "work"
    (work / "hooks" / ".arslan").mkdir(parents=True)              # the run's own "hook"
    os.symlink(os.path.realpath(scratch_home), work / "elsewhere")
    listdir = os.listdir

    def swap_then_list(path):
        if Path(path).parent == tmp_path / "box" and not getattr(swap_then_list, "done", False):
            swap_then_list.done = True
            _swap(work / "hooks", work / "elsewhere")
        return listdir(path)
    monkeypatch.setattr(git_config_guard.os, "listdir", swap_then_list)
    try:
        git_config_guard._quarantine(work / "hooks" / ".arslan", [], git_config_guard.Outcome())
    except OSError:
        pass
    assert (keys / "secret_key").read_text() == "key"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_folder_swapped_for_a_link_elsewhere_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit: a link at any component is refused, not followed, wherever it leads: swapped for a link to an
    unrelated folder holding an item of the same name, nothing there moves (and nothing here)."""
    from server.services import delete_to_trash
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    (S / "work" / "p" / "x").mkdir(parents=True)
    (S / "unrelated" / "x").mkdir(parents=True)
    os.symlink(S / "unrelated", S / "work" / "q")
    real, done = delete_to_trash.touches_protected, []

    def checked(path):
        verdict = real(path)
        if not done:
            done.append(True)
            _swap(S / "work" / "p", S / "work" / "q")
        return verdict
    monkeypatch.setattr(delete_to_trash, "touches_protected", checked)
    out = delete_to_trash.move(f"rm -rf {S}/work/p/x", Path("/"))
    assert not out["ok"] and (S / "unrelated" / "x").is_dir() and (S / "work" / "q" / "x").is_dir()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_hooks_folder_swapped_for_a_link_elsewhere_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit (round 2, also on main): the quarantine resolved the hooks folder again at the move, so one swapped
    for a link after it was judged inside the work folder was followed: an outside folder's `notes` went into the
    quarantine. Now the folder judged is the folder opened, as it is: the link is refused, and nothing moves."""
    from server.services import git_config_guard
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "box")
    S = Path(os.path.realpath(tmp_path))
    (S / "work" / "hooks" / "notes").mkdir(parents=True)          # the hook judged inside the work folder
    (S / "outside" / "notes").mkdir(parents=True)                 # someone else's, outside it
    os.symlink(S / "outside", S / "work" / "elsewhere")
    listdir = os.listdir

    def swap_then_list(path):
        if Path(path).parent == tmp_path / "box" and not getattr(swap_then_list, "done", False):
            swap_then_list.done = True
            _swap(S / "work" / "hooks", S / "work" / "elsewhere")
        return listdir(path)
    monkeypatch.setattr(git_config_guard.os, "listdir", swap_then_list)
    with pytest.raises(OSError):
        git_config_guard._quarantine(S / "work" / "hooks" / "notes", [], git_config_guard.Outcome())
    assert (S / "outside" / "notes").is_dir() and (S / "work" / "elsewhere" / "notes").is_dir()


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
@pytest.mark.parametrize("mover", ["checkpoint undo", "SMART-8"])
def test_a_swapped_folder_never_makes_a_trash_move_take_arslans_data(tmp_path, monkeypatch, mover):
    """#1158 review P2: a process under the real commands profile swaps the run's folder `p` with a link to the folder
    that holds Arslan's data, while Arslan moves `p/<data's name>` (the run's own folder) to the Trash, again and again.
    Both movers checked the path, then moved by path: the data went to the Trash on the 3rd to 14th try. Now each move
    is decided and made through the folder it opened: the run's own folder moves, Arslan's data never does."""
    from server.services import checkpoints, delete_to_trash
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
                    moved += bool(delete_to_trash.move(f"rm -rf {work}/p/{data.name}", Path("/"))["ok"])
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
    out = delete_to_trash.move("rm x.txt", work)
    assert _listing(work) == ["keep.txt"]                      # nothing came back, the foreign file least of all
    trash = Path(os.path.realpath(scratch_home)) / ".Trash"
    assert (trash / "x.txt").read_text() == "FOREIGN" and (trash / "x.txt-aside").read_text() == "checked"
    assert not out["ok"] and out["trashed"] == []
    assert delete_to_trash.summary(out) == "moved 0 item(s) to the Trash; 1 moved but not confirmed"   # #1169 review
    assert f"moved to the Trash as {trash / 'x.txt'}" in out["note"] and "nothing was put back" in out["note"]
    assert "nothing was deleted" not in out["note"] and "Not moved" not in out["note"]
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


def test_a_swap_in_the_quarantine_box_after_the_move_is_made_inert_and_never_moved_back(tmp_path, monkeypatch,
                                                                                         scratch_home, renames):
    """The git-hook quarantine goes through the same mover: a mismatch in the box is left there with its executable
    bits off, the hooks folder gains no entry, and the error goes on (the guard marks its check unfinished)."""
    from server.services import git_config_guard
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "box")
    hooks = Path(os.path.realpath(tmp_path)) / "work" / ".git" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\n")
    seen, after = renames
    after.append(_swap_in_a_foreign_item)
    box: list[Path] = []
    outcome = git_config_guard.Outcome()
    with pytest.raises(delete_to_trash.Unconfirmed):
        git_config_guard._quarantine(hooks / "pre-commit", box, outcome)
    assert outcome.unconfirmed == [str(box[0] / "0-pre-commit")]                 # #1169 review: named
    assert str(box[0] / "0-pre-commit") in outcome.message()
    assert _listing(hooks) == []
    moved = box[0] / "0-pre-commit"
    assert moved.read_text() == "FOREIGN" and not os.stat(moved).st_mode & 0o111
    assert [(src, dst) for src, _, dst, _ in seen] == [(str(hooks), os.path.realpath(box[0]))]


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
            delete_to_trash.move(f"rm {agents / 'a.plist'}", home)
            moves += 1
            assert all((agents / name).read_text() != "PLANTED" for name in os.listdir(agents)), moves
    finally:
        seen = dict(line.split(" ", 1) for line in leftover.communicate(timeout=60)[0].splitlines())
    assert seen["control-launchagents"] == "EPERM", seen
    assert moves > 50, moves
    if seen["control-trash"] == "OK":               # main without #1162: the race ran
        assert int(seen["plants"]) > 0, seen
    assert not any((agents / name).read_text() == "PLANTED" for name in os.listdir(agents))


# ── #1169 review round 1 ──────────────────────────────────────────────────────────────────────────────────────────

def _git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(path), "GIT_CONFIG_NOSYSTEM": "1"})


@pytest.fixture
def guard(tmp_path, monkeypatch, scratch_home):
    from server.services import git_config_guard
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "data" / "quarantine")
    monkeypatch.setattr(git_config_guard, "UNRESOLVED", {})
    return git_config_guard


def _new_hook(ws: Path, guard):
    """A bare repository in `ws`, snapshotted; then a command's new executable hook in it. (saved, hook path)."""
    bare = ws / "x.git"
    bare.mkdir()
    _git(bare, "init", "-q", "--bare", "--template=")
    saved = guard.snapshot(ws, grant=False, view=True)
    (bare / "hooks").mkdir(exist_ok=True)
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho planted\n")
    hook.chmod(0o755)
    return saved, hook


def _neutralised_where(hook: Path) -> list[Path]:
    return [p for p in hook.parent.iterdir()          # exFAT's AppleDouble `._pre-receive` is made unable to run too
            if p.name.startswith(".arslan-quarantined-") and p.name.endswith(f"-{hook.name}")]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hook_on_another_disk_is_made_unable_to_run_where_it_is(tmp_path, monkeypatch, guard):
    """P1 (deterministic): the rename into the box fails across disks (EXDEV; exFAT's ENOTSUP the same). The hook is
    renamed in its own folder to a name git never reads, its executable bits off, and named; never reported as
    quarantined, and the check finishes."""
    real = delete_to_trash.move_held

    def another_disk(*args, **kwargs):
        raise OSError(18, "Cross-device link")
    monkeypatch.setattr(delete_to_trash, "move_held", another_disk)
    ws = Path(os.path.realpath(tmp_path)) / "ws"
    ws.mkdir()
    saved, hook = _new_hook(ws, guard)
    outcome = guard.restore(saved)
    monkeypatch.setattr(delete_to_trash, "move_held", real)
    [left] = _neutralised_where(hook)
    assert not hook.exists() and not os.stat(left).st_mode & 0o111 and left.read_text().startswith("#!/bin/sh")
    assert outcome.neutralised == [str(left)] and outcome.quarantined == [] and not outcome.unfinished
    assert str(left) in outcome.message() and "moved git hooks" not in outcome.message()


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
@pytest.mark.parametrize("fs", ["APFS", "ExFAT"])
def test_a_hook_on_a_real_other_volume_is_left_unable_to_run(images, guard, fs):
    """P1, on real volumes (a scratch APFS and an exFAT image, as an external disk would be): the hook is left
    unable to run where it is, named; before, the move failed (EXDEV, ENOTSUP) and the hook stayed live."""
    ws = images(fs, fs[:3]) / "ws"
    ws.mkdir()
    saved, hook = _new_hook(ws, guard)
    outcome = guard.restore(saved)
    [left] = _neutralised_where(hook)
    assert not hook.exists() and str(left) in outcome.neutralised and not outcome.unfinished
    assert str(left) in outcome.message()
    if fs == "APFS":                # exFAT keeps no permission bits: there the new name is what keeps git from it
        assert not os.stat(left).st_mode & 0o111


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS-only")
def test_smart8_on_exfat_refuses_and_on_apfs_makes_its_trash_through_the_disk(images, scratch_home, tmp_path,
                                                                               monkeypatch):
    """P3-2 and P3-6: on exFAT a rename can't refuse to replace an item, so SMART-8 refuses ("not moved"), never
    risking an earlier Trash item; on an APFS disk whose `.Trashes` has no folder for this user yet, it is made
    (0700) through the held `.Trashes`, and the item goes there."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    uid = str(os.getuid())
    exfat, apfs = images("ExFAT", "EXF"), images("APFS", "APF")
    for disk in (exfat, apfs):
        (disk / ".Trashes").mkdir()
        (disk / "x.txt").write_text("x")
    out = delete_to_trash.move(f"rm {exfat / 'x.txt'}", exfat)
    assert not out["ok"] and (exfat / "x.txt").exists() and "nothing was moved" in out["note"]
    out = delete_to_trash.move(f"rm {apfs / 'x.txt'}", apfs)
    assert out["ok"] and (apfs / ".Trashes" / uid / "x.txt").read_text() == "x"
    assert os.stat(apfs / ".Trashes" / uid).st_mode & 0o777 == 0o700


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_folder_that_is_a_link_is_never_emptied(guard, scratch_home):
    """P2-2: with the home folder as the work folder, a new bare repository's `hooks` linked to ~/.ssh was judged by
    its real path (inside home) and emptied into the box. Now nothing in it moves: the link itself is renamed aside in
    the repository, so git finds no hooks folder there, and the message names it."""
    home = Path(os.path.realpath(scratch_home))
    ssh = home / ".ssh"
    ssh.mkdir()
    (ssh / "id_test").write_text("PRIVATE KEY (scratch)")
    bare = home / "x.git"
    bare.mkdir()
    _git(bare, "init", "-q", "--bare", "--template=")
    saved = guard.snapshot(home, grant=False, view=True)
    os.symlink(ssh, bare / "hooks")
    outcome = guard.restore(saved)
    assert sorted(os.listdir(ssh)) == ["id_test"] and outcome.quarantined == []
    assert not (guard.QUARANTINE.exists() and any(guard.QUARANTINE.rglob("id_test")))
    [aside] = outcome.hooks_aside                    # the link itself renamed where it is: git runs no hook from it
    assert Path(aside).is_symlink() and Path(aside).parent == bare and not os.path.lexists(bare / "hooks")
    assert aside in outcome.message()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_git_file_is_renamed_aside_in_the_folder_judged(tmp_path, guard, monkeypatch):
    """P2-1: the `.git` aside went by path, so a folder swapped for a link to the user's own repository outside the
    work folder got that repository's `.git` renamed. Now the rename goes through the folder held as judged: swapped
    before the open, nothing is renamed (and git there waits); swapped after it, the run's own `.git` is renamed."""
    S = Path(os.path.realpath(tmp_path))
    for when in ("before the open", "after the open"):
        ws = S / when.replace(" ", "-") / "ws"
        (ws / "r").mkdir(parents=True)
        other = ws.parent / "users-own-repo"
        other.mkdir()
        _git(other, "init", "-q", "--template=")
        gitdir = ws.parent / "elsewhere-gitdir"
        gitdir.mkdir()
        _git(gitdir, "init", "-q", "--bare", "--template=")
        saved = guard.snapshot(ws, grant=False, view=True)
        (ws / "r" / ".git").write_text(f"gitdir: {gitdir}\n")
        os.symlink(other, ws / "link")
        from server.services import root_pin
        real_open, real_rename = root_pin.open_folder, delete_to_trash.rename_in

        def open_swapped(path, real_open=real_open, ws=ws):
            if when == "before the open" and path == str(ws / "r"):
                _swap(ws / "r", ws / "link")
            return real_open(path)

        def rename_swapped(folder, name, new, real_rename=real_rename, ws=ws):
            if when == "after the open" and name == ".git":
                _swap(ws / "r", ws / "link")
            return real_rename(folder, name, new)
        monkeypatch.setattr(root_pin, "open_folder", open_swapped)
        monkeypatch.setattr(delete_to_trash, "rename_in", rename_swapped)
        outcome = guard.restore(saved)
        monkeypatch.undo()
        monkeypatch.setattr(guard, "UNRESOLVED", {})
        monkeypatch.setattr(guard, "QUARANTINE", tmp_path / "data" / "quarantine")
        assert (other / ".git").is_dir(), when                       # the user's repository: never renamed
        if when == "before the open":
            assert outcome.aside == [] and outcome.unresolved, when
        else:
            assert outcome.aside and any(n.startswith(".git.arslan-aside-") for n in os.listdir(ws / "link")), when


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="the guard asks git under seatbelt (macOS)")
def test_a_hooks_folder_reached_through_another_link_is_named_and_git_waits(guard, scratch_home):
    """P2-2, the other shape: `core.hooksPath` set to a link in the work folder that leads to ~/.ssh. Not the
    repository's own `hooks`, so nothing is renamed or moved; the folder is named and git there waits."""
    home = Path(os.path.realpath(scratch_home))
    ssh = home / ".ssh"
    ssh.mkdir()
    repo = home / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    saved = guard.snapshot(home, grant=False, view=True)
    os.symlink(ssh, repo / "via")
    (ssh / "id_test").write_text("PRIVATE KEY (scratch)")
    _git(repo, "config", "core.hooksPath", "via")
    outcome = guard.restore(saved)
    assert sorted(os.listdir(ssh)) == ["id_test"] and outcome.quarantined == [] and outcome.hooks_aside == []
