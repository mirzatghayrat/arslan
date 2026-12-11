"""#1161 (the git-hook quarantine), carried from #1169 rounds 0 and 1: the quarantine moves through held folders,
once, never back; another disk is neutralised in place; a hooks link is renamed aside, never emptied. A scratch home
and data folder; scratch disk images are detached afterwards."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import delete_to_trash, root_pin, workspace_paths


def _listing(folder: Path) -> list[str]:
    return sorted(os.listdir(folder))


def _quarantine(path: Path, box: list[Path], outcome, saved=None) -> str:
    """The quarantine as `_one_hooks_folder` calls it: the hooks folder held first (no link in any component), then
    the entry moved through that held folder; a swap after the hold changes nothing (round 2, condition 3)."""
    from server.services import git_config_guard
    held = root_pin.open_folder(str(path.parent))
    try:
        return git_config_guard._quarantine(held, path.parent, path.name, box, outcome,
                                            saved or git_config_guard.Snapshot(path.parent, {}), lambda why: None)
    finally:
        os.close(held)


@pytest.fixture
def scratch_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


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
    box: list[Path] = []
    assert _quarantine(work / "hooks" / ".arslan", box, git_config_guard.Outcome()) == "moved"
    assert (keys / "secret_key").read_text() == "key" and _listing(box[0]) == ["0-.arslan"]     # the run's own


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_hooks_folder_swapped_for_a_link_elsewhere_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit (round 2, also on main): the quarantine resolved the hooks folder again at the move, so one swapped
    for a link after it was judged inside the work folder was followed: an outside folder's `notes` went into the
    quarantine. Now the folder judged is the folder held, and the move goes through it: the outside folder's `notes`
    is never touched, and what moves is the one judged."""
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
    box: list[Path] = []
    assert _quarantine(S / "work" / "hooks" / "notes", box, git_config_guard.Outcome()) == "moved"
    assert (S / "outside" / "notes").is_dir() and _listing(box[0]) == ["0-notes"]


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
        _quarantine(hooks / "pre-commit", box, outcome)
    assert outcome.unconfirmed == [str(box[0] / "0-pre-commit")]                 # #1169 review: named
    assert str(box[0] / "0-pre-commit") in outcome.message()
    assert _listing(hooks) == []
    moved = box[0] / "0-pre-commit"
    assert moved.read_text() == "FOREIGN" and not os.stat(moved).st_mode & 0o111
    assert [(src, dst) for src, _, dst, _ in seen] == [(str(hooks), os.path.realpath(box[0]))]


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
    # round 2 (exFAT P3): exFAT keeps no permission bits, and the message says so rather than claim they were taken
    said = outcome.neutralised if fs == "APFS" else outcome.neutralised_no_bits
    assert not hook.exists() and str(left) in said and not outcome.unfinished
    assert str(left) in outcome.message()
    if fs == "APFS":                # exFAT keeps no permission bits: there the new name is what keeps git from it
        assert not os.stat(left).st_mode & 0o111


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
    assert outcome.closed == [str(ssh)]              # #1174: named as closed, never touched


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
        real_open, real_rename = root_pin.open_folder, guard._rename_in

        def open_swapped(path, real_open=real_open, ws=ws):
            if when == "before the open" and path == str(ws / "r"):
                _swap(ws / "r", ws / "link")
            return real_open(path)

        def rename_swapped(folder, name, new, real_rename=real_rename, ws=ws):
            if when == "after the open" and name == ".git":
                _swap(ws / "r", ws / "link")
            return real_rename(folder, name, new)
        monkeypatch.setattr(root_pin, "open_folder", open_swapped)
        monkeypatch.setattr(guard, "_rename_in", rename_swapped)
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
