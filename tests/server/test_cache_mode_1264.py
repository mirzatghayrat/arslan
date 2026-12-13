"""#1264 (the cloud audit on #1235): a cache folder of ours that a sandboxed command chmodded to no read is put right.

#1235 opened the folder before the fchmod that would repair it and called any open error "not ours", so a command that
ran `chmod 000` on its own cache area stopped every later command in that work folder (measured on a Mac under real
seatbelt on main 6aedc1e74: 000 and 300 refused, 500 ran). Rows: a folder of ours at 000 or 300 is made 0700 and
used, as before #1235; a link at its name is still refused and its target keeps its mode, also when the link lands
between the look and the chmod; where chmod can't skip links the refusal names the real cause.
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

from server.services import command_sandbox, execution_context, run_temp, terminal_exec

LCHMOD = os.chmod in os.supports_follow_symlinks and os.chmod in os.supports_dir_fd
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0           # root opens a mode-000 folder anyway: no row to see


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def loose(tmp_path):
    made = []
    yield made
    for path in made:                                          # so tmp_path can be removed whatever a row left
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


@pytest.mark.skipif(not LCHMOD or ROOT, reason="needs chmod that skips links, as on macOS, and a user that isn't root")
@pytest.mark.parametrize("mode", [0o000, 0o300])
def test_a_folder_of_ours_left_unreadable_is_made_0700_and_used(tmp_path, loose, mode):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    area = root / "area"
    area.mkdir()
    os.chmod(area, mode)
    loose.append(area)
    env = command_sandbox.cache_environment(area)
    assert _mode(area) == 0o700 and env["XDG_CACHE_HOME"] == str(area / "xdg_cache_home")


@pytest.mark.skipif(not LCHMOD or ROOT, reason="needs chmod that skips links, as on macOS, and a user that isn't root")
def test_a_link_to_an_unreadable_folder_is_still_refused_and_its_target_keeps_its_mode(tmp_path, loose):
    root, target = tmp_path / "root", tmp_path / "elsewhere"
    root.mkdir(mode=0o700)
    target.mkdir()
    os.chmod(target, 0o000)
    loose.append(target)
    (root / "area").symlink_to(target)
    with pytest.raises(OSError, match="isn't a folder of ours"):
        command_sandbox.cache_environment(root / "area")
    assert _mode(target) == 0o000


@pytest.mark.skipif(not LCHMOD or ROOT, reason="needs chmod that skips links, as on macOS, and a user that isn't root")
def test_a_link_swapped_in_between_the_look_and_the_chmod_gets_nothing_chmodded(monkeypatch, tmp_path, loose):
    root, target = tmp_path / "root", tmp_path / "elsewhere"
    root.mkdir(mode=0o700)
    target.mkdir()
    os.chmod(target, 0o000)
    area = root / "area"
    area.mkdir()
    os.chmod(area, 0o000)
    loose.extend([target, area, root / "moved"])           # area too: a run where the swap never happens leaves it 000
    real_stat, swapped = os.stat, []

    def stat_then_swap(name, *a, **k):
        info = real_stat(name, *a, **k)
        if k.get("follow_symlinks") is False and not swapped:
            area.rename(root / "moved")                         # what a process left running does, right then
            area.symlink_to(target)
            swapped.append(True)
        return info
    monkeypatch.setattr(command_sandbox.os, "stat", stat_then_swap)
    with pytest.raises(OSError):
        command_sandbox.cache_environment(area)
    assert swapped, "the look never ran"
    assert _mode(target) == 0o000


@pytest.mark.skipif(ROOT, reason="root opens a mode-000 folder anyway")
@pytest.mark.parametrize("raised", [NotImplementedError, ValueError])
def test_where_chmod_can_t_skip_links_the_refusal_names_the_real_cause(monkeypatch, tmp_path, loose, raised):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    area = root / "area"
    area.mkdir()
    os.chmod(area, 0o000)
    loose.append(area)
    real_chmod = os.chmod

    def no_lchmod(path, mode, *a, follow_symlinks=True, **k):
        if not follow_symlinks:
            raise raised("chmod: can't skip links here")
        return real_chmod(path, mode, *a, follow_symlinks=follow_symlinks, **k)
    monkeypatch.setattr(command_sandbox.os, "chmod", no_lchmod)
    with pytest.raises(OSError, match="of ours that can't be read or put right"):
        command_sandbox.cache_environment(area)


@pytest.mark.skipif(ROOT, reason="root writes a read-only folder anyway")
@pytest.mark.parametrize("mode", [0o500, 0o600, 0o400])
def test_a_folder_of_ours_left_without_write_or_search_is_made_0700_too(tmp_path, loose, mode):
    """The max review on #1265: the check was `& 0o077`, so 0500/0600/0400 stayed as they were and the command started
    but its tools couldn't write their caches."""
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    area = root / "area"
    area.mkdir()
    os.chmod(area, mode)
    loose.append(area)
    command_sandbox.cache_environment(area)
    assert _mode(area) == 0o700
    (area / "written").write_text("ok")


# ── under real seatbelt ──────────────────────────────────────────────────────


@pytest.fixture
def box(tmp_path, monkeypatch):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home, data, temp = (tmp_path / "h").resolve(), tmp_path / "data", (tmp_path / "T").resolve()
    for folder in (home, data, temp, home / "A"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    run_temp._reset_for_tests()
    yield {"a": home / "A"}
    run_temp._reset_for_tests()
    for top, folders, _ in os.walk(tmp_path):
        for name in folders:
            try:
                os.chmod(os.path.join(top, name), 0o700)
            except OSError:
                pass


async def _command(cwd: Path, run: int, line: str) -> dict:
    with execution_context.bind_run(run):
        out = await terminal_exec.run(line, cwd=cwd, sandbox=True, offline=True, timeout_s=60)
    run_temp.finish(run)
    return out


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_command_that_chmods_its_own_cache_area_to_000_doesn_t_stop_the_next_one(box):
    first = await _command(box["a"], 9801, 'chmod 000 "$(dirname "$XDG_CACHE_HOME")" && echo LOCKED')
    assert "LOCKED" in first["stdout"], first                                   # CONTROL: seatbelt lets it
    assert _mode(run_temp.cache_area(box["a"])) == 0o000
    later = await _command(box["a"], 9802, 'echo X > "$(dirname "$XDG_CACHE_HOME")/f" && echo LATER-RAN')
    assert "LATER-RAN" in later["stdout"], later                                 # main 6aedc1e74: cache_unusable
    assert _mode(run_temp.cache_area(box["a"])) == 0o700


# ── #1264 residual: a lock the owner's chmod can't undo is named, with what unlocks it ─────────────────────────────

CHFLAGS = sys.platform == "darwin" and hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE")


@pytest.fixture
def unlock(tmp_path):
    """Clears the flags and ACLs a row set, so tmp_path can be removed whatever the row left."""
    locked: list[Path] = []
    yield locked
    for path in locked:
        try:
            os.chflags(path, 0, follow_symlinks=False)
        except OSError:
            pass
        os.system(f"/bin/chmod -N '{path}' 2>/dev/null")
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


@pytest.mark.macos
@pytest.mark.skipif(not CHFLAGS or ROOT, reason="file flags are macOS's; root changes a flagged folder's mode anyway")
@pytest.mark.parametrize("mode", [0o000, 0o400, 0o500, 0o600])
@pytest.mark.parametrize("flag, name", [(getattr(stat, "UF_IMMUTABLE", 0), "uchg"),
                                        (getattr(stat, "UF_APPEND", 0), "uappnd")])
def test_a_cache_folder_locked_with_a_flag_is_refused_by_name(tmp_path, unlock, mode, flag, name):
    """origin/main db0933c5a: the fchmod raised a bare `[Errno 1] Operation not permitted` naming neither the folder
    nor the cause. Now the refusal names both, and the command that unlocks it."""
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    area = root / "area"
    area.mkdir()
    os.chmod(area, mode)
    os.chflags(area, flag)
    unlock.append(area)
    with pytest.raises(OSError) as caught:
        command_sandbox.cache_environment(area)
    text = str(caught.value)
    assert str(area) in text and f"the {name} flag" in text and f"chflags no{name}" in text, text
    os.chflags(area, 0)                                       # what the message says to do, then the next run works
    command_sandbox.cache_environment(area)
    assert _mode(area) == 0o700


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or ROOT, reason="extended ACLs as chmod +a writes them are macOS's")
def test_a_cache_folder_whose_acl_denies_listing_is_refused_naming_the_acl(tmp_path, unlock):
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    area = root / "area"
    area.mkdir()
    assert os.system(f"/bin/chmod +a 'everyone deny list' '{area}'") == 0
    unlock.append(area)
    with pytest.raises(OSError) as caught:
        command_sandbox.cache_environment(area)
    text = str(caught.value)
    assert str(area) in text and "ACL" in text and "chmod -N" in text, text
    assert os.system(f"/bin/chmod -N '{area}'") == 0
    command_sandbox.cache_environment(area)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_command_that_locks_its_cache_area_with_uchg_gets_a_named_refusal_next_time(box):
    first = await _command(box["a"], 9811, 'A="$(dirname "$XDG_CACHE_HOME")"; chmod 500 "$A" && chflags uchg "$A" '
                                           '&& echo LOCKED')
    area = run_temp.cache_area(box["a"])
    try:
        assert "LOCKED" in first["stdout"], first                               # CONTROL: seatbelt lets it
        later = await _command(box["a"], 9812, "echo LATER-RAN")
        assert later.get("code") == "cache_unusable", later
        assert str(area) in later["error"] and "chflags nouchg" in later["error"], later
        assert "[Errno 1]" not in later["error"], later
    finally:
        os.chflags(area, 0)
