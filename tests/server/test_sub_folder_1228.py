"""#1228 (#1201 row 8): a sub-session's folder is made through descriptors, never by path.

`workspace_paths.sub_folder` makes `<work folder>/sub/<name>/` outside the sandbox, on every sub-session tool call or
command. It made each component with `os.mkdir` by full path and checked it after (lstat). A sandboxed command can
write the work folder, and what it left running can swap `sub` for a link between that check and the next mkdir:
the next folder was then made outside the work folder before the later checks refused. Rows beside main: a parent
swapped for a link right after its check makes nothing outside; the folder is still made, plain, when nothing
interferes.
"""
from __future__ import annotations

import os
import sys


from server.services import workspace_paths


def test_a_parent_swapped_for_a_link_after_its_check_makes_nothing_outside(monkeypatch, tmp_path):
    ws, out = (tmp_path / "ws").resolve(), tmp_path / "out"
    ws.mkdir()
    out.mkdir()
    real = {"lstat": os.lstat, "open": os.open}
    swapped = []

    def after(name):
        def call(target, *a, **k):
            result = real[name](target, *a, **k)
            mine = sys._getframe(1).f_globals.get("__name__") == workspace_paths.__name__
            if mine and not swapped and os.path.basename(os.fspath(target)) == workspace_paths.SUB_DIR:
                (ws / "sub").rename(ws / "sub-moved")       # what a process left running does, right then
                (ws / "sub").symlink_to(out)
                swapped.append(name)
            return result
        return call
    monkeypatch.setattr(workspace_paths.os, "lstat", after("lstat"))
    monkeypatch.setattr(workspace_paths.os, "open", after("open"))
    try:
        workspace_paths.sub_folder(ws, ("ab",))
    except (workspace_paths.PathEscape, OSError):
        pass                                                # refusing is as good
    assert swapped, "the check never ran"
    assert os.listdir(out) == []                            # nothing made outside the work folder


def test_the_folder_is_still_made_plain(tmp_path):
    ws = tmp_path.resolve()
    made = workspace_paths.sub_folder(ws, ("ab",))
    assert made == ws / "sub" / "ab" and made.is_dir() and not made.is_symlink()
    assert workspace_paths.sub_folder(ws, ("ab",)) == made             # asked again: the same folder
