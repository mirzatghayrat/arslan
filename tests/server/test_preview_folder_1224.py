"""#1224 (#1201 row 4, #1152): the page preview's folder is in the server's closed temp area, and its snapshot is
opened by descriptor.

The preview kept its work and output folder in `/tmp/arslan-b-*`, checked `snapshot.md` for a link, then opened it by
name. A sandboxed command can write `/tmp` whenever its work folder holds it, so what it left running could swap the
name between the check and the open, and a file the sandbox closes came back as the page's text. Rows beside main
(main's folder made as main made it): a sandboxed command whose work folder holds the folder writes into main's and is
refused in the new one; a link at `snapshot.md` is refused, never read through; a plain snapshot is still read.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

from server.services import command_sandbox, managed_browser, run_temp, server_temp, terminal_exec

_MAC_ONLY = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS's")


@pytest.fixture
def area(tmp_path, monkeypatch):
    """The server's temp installed in a scratch per-user temp folder, undone after."""
    home, data, temp = (tmp_path / "h").resolve(), tmp_path / "data", (tmp_path / "T").resolve()
    for folder in (home, data, temp):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    run_temp._reset_for_tests()
    server_temp._reset_for_tests()
    yield server_temp.install()
    server_temp._reset_for_tests()
    run_temp._reset_for_tests()


def test_the_preview_folder_is_in_the_servers_area(area):
    with managed_browser._preview_folder() as folder:
        assert Path(folder).parent == area


@pytest.mark.macos
@_MAC_ONLY
@pytest.mark.parametrize("whose", ["main", "this"])
async def test_a_command_whose_work_folder_holds_the_preview_folder_cant_write_it(area, whose):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    made = (tempfile.TemporaryDirectory(prefix="arslan-b-", dir="/tmp") if whose == "main"
            else managed_browser._preview_folder())
    with made as folder:
        folder = Path(folder).resolve()
        line = f"echo planted > '{folder}/snapshot.md' && echo WROTE"
        out = await terminal_exec.run(line, cwd=folder.parent, sandbox=True, offline=True, timeout_s=30)
        wrote = "WROTE" in out["stdout"]
        assert wrote is (whose == "main"), out          # main's: written (the #1152 precondition); this: refused
        if whose == "this":
            assert "not permitted" in out["stderr"], out    # by the sandbox, the command itself ran


def test_a_link_at_the_snapshot_is_refused_never_read_through(tmp_path):
    secret = tmp_path / "closed.txt"
    secret.write_text("not the page")
    output = tmp_path / "output"
    output.mkdir()
    (output / "snapshot.md").symlink_to(secret)
    with pytest.raises(RuntimeError, match="no page snapshot"):
        managed_browser._read_snapshot(output)


def test_a_link_swapped_in_after_the_check_is_never_read_through(monkeypatch, tmp_path):
    """The race #1152 named: the name swapped for a link right after the check (main checked `is_symlink`/`is_file`,
    then opened by name). Opened O_NOFOLLOW and judged as opened, there is no check by name to race."""
    secret = tmp_path / "closed.txt"
    secret.write_text("not the page")
    output = tmp_path / "output"
    output.mkdir()
    snapshot = output / "snapshot.md"
    snapshot.write_text("the page")
    swapped = []

    def swap():
        if not swapped:
            snapshot.unlink()
            snapshot.symlink_to(secret)
            swapped.append(True)

    real_is_file, real_open = Path.is_file, os.open

    def is_file(self):
        answer = real_is_file(self)
        if self == snapshot:
            swap()
        return answer

    def open_(target, *a, **k):
        fd = real_open(target, *a, **k)
        if sys._getframe(1).f_globals.get("__name__") == managed_browser.__name__ and Path(target) == snapshot:
            swap()
        return fd
    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(managed_browser.os, "open", open_)
    try:
        text = managed_browser._read_snapshot(output)
    except RuntimeError:
        text = ""
    assert swapped and "not the page" not in text


def test_a_folder_at_the_snapshot_is_refused(tmp_path):
    (tmp_path / "snapshot.md").mkdir()
    with pytest.raises(RuntimeError, match="no page snapshot"):
        managed_browser._read_snapshot(tmp_path)


def test_a_plain_snapshot_is_read_and_bounded(tmp_path):
    (tmp_path / "snapshot.md").write_text("- heading: Hello\n" + "x" * 40000)
    text = managed_browser._read_snapshot(tmp_path)
    assert text.startswith("- heading: Hello") and len(text) == 32000
