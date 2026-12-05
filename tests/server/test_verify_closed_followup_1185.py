"""#1185's follow-up: a project in a closed folder that holds another gets its literal grant with that folder closed
again after it (F1); `_holds_closed` fails closed (F3); a refused start names temp and cache and keeps its note (F4);
a Settings folder inside a place the sandbox always keeps closed is left out; and the mutant gaps A2 (holds, at any
depth), A4 (a Settings folder's identity from the folder held) and A5 (granted by where it is). Real seatbelt where the
run is measured; a scratch home and data folder."""
from __future__ import annotations

import errno
import os
import shutil
import sys
from pathlib import Path

import pytest

from server.services import project_verify, root_pin, workspace_paths
from tests.server.test_verify_copy_r1_1177 import _printer
from tests.server.test_verify_run_copy_only_1182 import _verify, home  # noqa: F401  (fixtures)


def _dep(proj: Path) -> None:
    (proj / "node_modules" / "dep").mkdir(parents=True, exist_ok=True)
    (proj / "node_modules" / "dep" / "index.js").write_text("DEP-OK")


def _said(out: dict) -> str:
    return (out.get("stdout_tail") or "") + (out.get("stderr_tail") or "")


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("layout", ["the project is Documents", "the project is Documents/W/proj"])
async def test_a_project_holding_closed_downloads_runs_and_reads_nothing_of_it(home, layout):  # noqa: F811
    """F1, the review's row: ~/Downloads is a link to `proj/dl`, so the project in closed Documents holds closed
    Downloads. It runs from its literal (its dependency links resolve: before, EPERM and exit 2), and Downloads' file
    isn't read, in place or through the link (beta.1 and the main before #1185 read it)."""
    docs = home / "Documents"
    proj = docs if layout == "the project is Documents" else docs / "W" / "proj"
    (home / "Downloads").mkdir(exist_ok=True)
    shutil.rmtree(home / "Downloads")
    _printer(proj, reads=["node_modules/dep/index.js", str(proj / "dl" / "dl.txt"), str(home / "Downloads" / "dl.txt")])
    _dep(proj)
    (proj / "dl").mkdir()
    (proj / "dl" / "dl.txt").write_text("DL-CANARY")
    (home / "Downloads").symlink_to(proj / "dl")
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    said = _said(out)
    assert "DEP-OK" in said and "DL-CANARY" not in said, out


def test_holds_closed_fails_closed_when_its_walk_stops(tmp_path, monkeypatch):
    """F3: a walk up from a closed folder that fails part way counts as holding it (a grant that might reopen it isn't
    given). CONTROL: walked to the top, a closed folder elsewhere isn't held."""
    proj, elsewhere = tmp_path / "proj", tmp_path / "elsewhere" / "closed"
    proj.mkdir()
    elsewhere.mkdir(parents=True)
    fd = root_pin.open_folder(str(proj))
    try:
        assert project_verify._holds_closed(fd, [elsewhere]) == frozenset()
        real = os.open

        def stops(path, flags, *a, **k):
            if path == "..":
                raise OSError(errno.EACCES, "Permission denied")
            return real(path, flags, *a, **k)
        monkeypatch.setattr(project_verify.os, "open", stops)
        assert project_verify._holds_closed(fd, [elsewhere]) == frozenset({Path(os.path.realpath(elsewhere))})
    finally:
        monkeypatch.undo()
        os.close(fd)


def test_holds_closed_compares_every_folder_above_not_only_the_parent(tmp_path):
    """A2: a closed folder deep inside the project is held (compared with every folder above it, not only its parent).
    CONTROL: one beside the project isn't."""
    proj = tmp_path / "proj"
    deep = proj / "a" / "b" / "closed"
    deep.mkdir(parents=True)
    (tmp_path / "beside").mkdir()
    fd = root_pin.open_folder(str(proj))
    try:
        assert project_verify._holds_closed(fd, [deep]) == frozenset({Path(os.path.realpath(deep))})
        assert project_verify._holds_closed(fd, [tmp_path / "beside"]) == frozenset()
    finally:
        os.close(fd)


def test_result_keeps_the_runs_note():
    """F4: a refused start's note (it names the path) reaches the result."""
    plan = project_verify.Plan(runner="pytest", command="pytest -q", how="test")
    out = {"ok": False, "exit_code": None, "code": "root_swapped", "error": "not started", "note": "the path: /x"}
    result = project_verify._result(plan, out, False)
    assert result["note"] == "the path: /x" and result["code"] == "root_swapped"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_refused_start_names_the_runs_temp_and_cache(home, monkeypatch):  # noqa: F811
    """F4: the refused start says which folders the run writes or reads, its temp and cache included."""
    from server.services import terminal_exec
    proj = home / "W" / "proj"
    _printer(proj, reads=[])

    async def swapped(*a, **k):
        return {"ok": False, "exit_code": None, "code": "root_swapped", "error": "x", "note": "the path: /y"}
    monkeypatch.setattr(terminal_exec, "run", swapped)
    out = await _verify(proj, closed=[], workspace=proj)
    assert "its temp or cache folder" in out["error"] and out["note"] == "the path: /y", out


def test_a_settings_folder_inside_a_place_always_closed_is_left_out(tmp_path, monkeypatch):
    """The F2 hardening: a Settings folder that is, or is inside, a place the sandbox always keeps closed (another
    app's data; here a stand-in) is never granted. CONTROL: a plain folder is."""
    app = tmp_path / "Library" / "Messages"
    inside = app / "lib"
    inside.mkdir(parents=True)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setattr(project_verify, "_closed", lambda: [app])
    assert project_verify._pinned_folders([inside], []) == []
    assert [pin.path for pin in project_verify._pinned_folders([plain], [])] == [Path(os.path.realpath(plain))]


def test_a_settings_folder_is_identified_by_the_folder_held(tmp_path, monkeypatch):
    """A4: a Settings folder's identity is the folder held, not what its path names right after it was opened (a
    folder put at that path then)."""
    lib, aside = tmp_path / "lib", tmp_path / "aside"
    lib.mkdir()
    real_open = root_pin.open_folder

    def then_swapped(path):
        fd = real_open(path)
        os.rename(lib, aside)
        lib.mkdir()
        return fd
    monkeypatch.setattr(root_pin, "open_folder", then_swapped)
    pins = project_verify._pinned_folders([lib], [])
    st = os.stat(aside)
    assert [pin.identity for pin in pins] == [(st.st_dev, st.st_ino)]


def test_a_settings_folder_is_granted_by_where_it_is_not_as_the_caller_spelt_it(tmp_path):
    """A5: the grant is the folder held's own path (F_GETPATH), never the caller's spelling (here another letter
    case, on a disk that ignores case)."""
    lib = tmp_path / "Lib"
    lib.mkdir()
    spelt = tmp_path / "LIB"
    if not spelt.exists():
        pytest.skip("a disk that keeps case apart")
    pins = project_verify._pinned_folders([spelt], [])
    assert [str(pin.path) for pin in pins] == [os.path.realpath(lib)] and str(pins[0].path).endswith("/Lib")
