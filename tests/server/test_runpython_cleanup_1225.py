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
    """run_python with the child faked (it only records its scratch folder)."""
    seen: dict = {}

    async def spawn(*argv, **kwargs):
        seen["scratch"] = Path(kwargs["cwd"])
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
