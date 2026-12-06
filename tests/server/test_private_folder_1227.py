"""#1227 (#1201 row 7): the commands cache's folder is checked and chmodded through one descriptor.

`command_sandbox._private_folder` runs outside the sandbox before every sandboxed command, plugin hook and MCP start,
on folders a sandboxed command can write (the commands cache and its parent, the run temp's `cache`). It checked the
folder with `lstat`, then chmodded it by path: a link swapped in between got its target chmodded. Rows beside main:
the swap right after the check leaves the link's target as it was; a link, a file, or a folder of someone else's is
still refused; a folder of ours is made 0700.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def test_a_link_swapped_in_after_the_check_gets_nothing_chmodded(monkeypatch, tmp_path):
    folder, outside = tmp_path / "cache", tmp_path / "outside"
    folder.mkdir()
    outside.mkdir()
    os.chmod(folder, 0o755)
    os.chmod(outside, 0o755)
    real = {"lstat": os.lstat, "fstat": os.fstat}
    swapped = []

    def after(name):
        def check(target, *a, **k):
            info = real[name](target, *a, **k)
            mine = sys._getframe(1).f_globals.get("__name__") == command_sandbox.__name__    # its own check only
            if not swapped and mine:
                folder.rename(tmp_path / "cache-moved")          # what a process left running does, right then
                folder.symlink_to(outside)
                swapped.append(name)
            return info
        return check
    monkeypatch.setattr(command_sandbox.os, "lstat", after("lstat"))
    monkeypatch.setattr(command_sandbox.os, "fstat", after("fstat"))
    try:
        command_sandbox._private_folder(folder)
    except OSError:
        pass                                                    # refusing is as good
    assert swapped, "the check never ran"
    assert _mode(outside) == 0o755


def test_a_parent_swapped_for_a_link_after_its_check_gets_nothing_made_outside(monkeypatch, tmp_path):
    """The Mac max review on #1235: `cache_environment` checks the parent, then makes `parent/cache`. A link swapped in
    for the parent between the two must not send the cache folder (made, then chmodded 0700) outside."""
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    os.chmod(outside, 0o755)
    real = os.fstat
    swapped = []

    def check(target, *a, **k):
        info = real(target, *a, **k)
        mine = sys._getframe(1).f_globals.get("__name__") == command_sandbox.__name__
        if mine and not swapped:                            # the parent's check, the first one
            root.rename(tmp_path / "root-moved")
            root.symlink_to(outside)
            swapped.append(True)
        return info
    monkeypatch.setattr(command_sandbox.os, "fstat", check)
    try:
        command_sandbox.cache_environment(root / "cache")
    except OSError:
        pass                                                # refusing is as good
    assert swapped, "the check never ran"
    assert os.listdir(outside) == [] and _mode(outside) == 0o755


@pytest.mark.parametrize("kind", ["link", "file"])
def test_what_isnt_a_folder_is_still_refused(tmp_path, kind):
    path = tmp_path / "cache"
    if kind == "link":
        (tmp_path / "elsewhere").mkdir()
        path.symlink_to(tmp_path / "elsewhere")
    else:
        path.write_text("")
    with pytest.raises(OSError, match="isn't a folder of ours"):
        command_sandbox._private_folder(path)


def test_a_folder_someone_else_owns_is_refused(monkeypatch, tmp_path):
    path = tmp_path / "cache"
    path.mkdir()
    other = os.getuid() + 1
    monkeypatch.setattr(command_sandbox.os, "getuid", lambda: other)
    with pytest.raises(OSError, match="isn't a folder of ours"):
        command_sandbox._private_folder(path)


def test_a_folder_of_ours_is_made_0700(tmp_path):
    made, there = tmp_path / "new", tmp_path / "there"
    there.mkdir()
    os.chmod(there, 0o755)
    command_sandbox._private_folder(made)
    command_sandbox._private_folder(there)
    assert _mode(made) == 0o700 and _mode(there) == 0o700
