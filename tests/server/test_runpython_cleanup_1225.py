"""#1225 (#1201 row 5): run_python's cleanup chmods nothing by path in its scratch.

The scratch is writable by the model's sandboxed code, and a grandchild that called `setsid` outlives the `killpg`. So
anything the server does there by path can be redirected by a link swapped in after its check. The cleanup used to
`Path.chmod` `references/` and its files (0755 / 0644) after an `is_symlink()` check; `Path.chmod` follows links, so a
link swapped in between got its target's mode changed, outside the scratch. `_remove_tree`, which runs right after,
clears modes through descriptors on its own. Rows beside main: the swap after the check changes nothing outside; the
scratch, read-only references and all, is still removed.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from server.services import code_sandbox


class _Backend(code_sandbox.SandboxBackend):
    name = "test"

    def available(self):
        return True

    def wrapper(self, profile=None):
        return ["/usr/bin/env"]


class _Done:
    returncode = 0
    pid = None

    async def communicate(self):
        return b"", b""

    async def wait(self):
        return 0


@pytest.fixture
def run(monkeypatch):
    """run_python with the child faked: it records its scratch folder, and does `seen["child"]` there if set."""
    seen: dict = {}

    async def spawn(*argv, **kwargs):
        seen["scratch"] = Path(kwargs["cwd"])
        if "child" in seen:
            seen["child"](seen["scratch"] / "references")
        return _Done()

    monkeypatch.setattr(code_sandbox, "_env_cache", (sys.executable, "test-env"))
    monkeypatch.setattr(code_sandbox, "_select_backend", _Backend)
    monkeypatch.setattr(code_sandbox.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(code_sandbox, "_bounded_communicate", lambda proc: proc.communicate())
    return seen


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


async def test_a_link_swapped_in_after_the_check_gets_nothing_outside_chmodded(run, monkeypatch, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    (outside / "data.txt").write_text("not the scratch's")
    os.chmod(outside / "data.txt", 0o600)
    os.chmod(outside, 0o700)
    real = Path.is_symlink
    swapped = []

    def is_symlink(self):
        """A process left running swaps `references/` for a link right after the server looked."""
        answer = real(self)
        asked_by = sys._getframe(1).f_code.co_name           # the cleanup's own check, in run_python's finally
        if self.name == "references" and not swapped and asked_by == "run_python":
            os.chmod(self, 0o755)
            self.rename(self.with_name("references-moved"))
            self.symlink_to(outside)
            swapped.append(True)
        return answer
    monkeypatch.setattr(Path, "is_symlink", is_symlink)

    await code_sandbox.run_python("print(1)", read_only_files={"data.txt": "reference"})
    assert _mode(outside) == 0o700 and _mode(outside / "data.txt") == 0o600
    assert (outside / "data.txt").read_text() == "not the scratch's"     # and nothing removed through the link


async def test_the_scratch_with_read_only_references_is_still_removed(run):
    result = await code_sandbox.run_python("print(1)", read_only_files={"data.txt": "reference"})
    assert result["ok"], result
    assert not run["scratch"].exists()


@pytest.fixture
def outside(tmp_path):
    """A folder and a file of the user's, outside the scratch: 0700 and 0600."""
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "data.txt").write_text("not the scratch's")
    os.chmod(folder / "data.txt", 0o600)
    os.chmod(folder, 0o700)
    return folder


def _unchanged(outside: Path) -> None:
    assert _mode(outside) == 0o700 and _mode(outside / "data.txt") == 0o600
    assert (outside / "data.txt").read_text() == "not the scratch's"


@pytest.mark.parametrize("which", ["the-folder", "a-file-in-it"])
async def test_links_the_code_left_in_references_get_nothing_outside_chmodded(run, outside, which):
    """Before the cleanup, with no race at all: the code (or what it left running) puts a link where `references/`, or
    one of its files, was. The Mac max review on #1229: a chmod by path with or without a check on the files only
    follows one of these."""
    def child(references: Path):
        os.chmod(references, 0o755)
        if which == "the-folder":
            references.rename(references.with_name("references-moved"))
            references.symlink_to(outside)
        else:
            (references / "data.txt").unlink()
            (references / "data.txt").symlink_to(outside / "data.txt")
            os.chmod(references, 0o555)
    run["child"] = child
    await code_sandbox.run_python("print(1)", read_only_files={"data.txt": "reference"})
    _unchanged(outside)
    assert not run["scratch"].exists()


async def test_a_hard_link_the_code_left_in_references_gets_nothing_outside_chmodded(run, outside):
    """A hard link is the file itself, so no link check sees it: main chmodded the user's file 0644 through it, with
    no race (the Mac max review on #1229). The cleanup through descriptors leaves a file with other links alone."""
    def child(references: Path):
        os.chmod(references, 0o755)
        (references / "data.txt").unlink()
        try:
            os.link(outside / "data.txt", references / "data.txt")
        except OSError as exc:                          # EXDEV: the scratch on another volume than pytest's temp
            pytest.skip(f"no hard link across volumes here: {exc}")
        os.chmod(references, 0o555)
    run["child"] = child
    await code_sandbox.run_python("print(1)", read_only_files={"data.txt": "reference"})
    _unchanged(outside)
    assert os.stat(outside / "data.txt").st_nlink == 1          # the scratch's name for it is gone with the scratch
