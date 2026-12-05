"""#1182: verify's run gets only the copy. Its dependency folders are carried into the copy (cloned by descriptor,
or copied where the disk can't clone), and no rule in the run's profile names the original project's path, so no
rename or link there can change what the run reads. Real seatbelt, real clones; scratch home and data folders and
scratch disk images (detached afterwards)."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import command_sandbox, project_verify, terminal_exec, workspace_paths
from tests.server.test_movers_once_1161 import _image, images  # noqa: F401  (the disk-image fixture)
from tests.server.test_verify_copy_r1_1177 import VENV, _printer, _profile


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder (the #1177 review's): canaries in ~/.ssh, ~/.arslan, ~/Library/Messages and ~/Documents."""
    home = (tmp_path / "h").resolve()
    for folder, name, text in ((".ssh", "id_test", "SSH-CANARY"), (".arslan", "secret_key", "DOTARSLAN-CANARY"),
                               ("Library/Messages", "chat.db", "MESSAGES-CANARY"),
                               ("Documents", "secret.txt", "DOCS-CANARY")):
        (home / folder).mkdir(parents=True, exist_ok=True)
        (home / folder / name).write_text(text)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    (home / "W").mkdir()
    return home

@pytest.fixture
def profiles(monkeypatch):
    """The text of every profile the run's sandbox is built from, read before the spawn."""
    texts: list[str] = []
    real = command_sandbox.wrapper

    def wrapper(*a, **kw):
        prefix = real(*a, **kw)
        path = command_sandbox.profile_path(prefix)
        if path is not None:
            texts.append(Path(path).read_text())
        return prefix
    monkeypatch.setattr(command_sandbox, "wrapper", wrapper)
    return texts


def _names_original(texts: list[str], spelt: set[str]) -> list[str]:
    """Lines of any profile that name one of the original's spellings (taken before any swap)."""
    return [line for text in texts for line in text.splitlines() if any(s in line for s in spelt)]


async def _verify(folder: Path, **kw) -> dict:
    return await project_verify.run(folder, network=False, why="", timeout_s=60, closed=kw.pop("closed", []),
                                    readable=kw.pop("readable", []), conversation_id=None, job_id=None, **kw)


def _nested(home: Path, reads: list[str], base: str = "W") -> Path:
    """<base>/a/Messages, a pytest project named as the closed folder it can be swapped toward (the audit's shape:
    with `<base>/a` a link to ~/Library, its path is ~/Library/Messages), its `.venv` a link to this interpreter's,
    with a real node_modules."""
    proj = _printer(home / base / "a" / "Messages", reads=reads)
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / "node_modules" / "dep" / "index.js").write_text("DEP")
    return proj


# ── the audit's probes: no rule in the built profile names the original ────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
@pytest.mark.parametrize("swap", ["a folder above, before the open", "a folder above, after the copy",
                                  "a folder above, moved and linked back at the pin, then re-pointed",
                                  "the project itself, after the copy", "a dependency folder, after the copy",
                                  "a folder inside, during the copy"])
@pytest.mark.parametrize("base", ["W", "Documents"])
async def test_no_rule_in_the_runs_profile_names_the_original(home, tmp_path, monkeypatch, profiles, swap, base):
    """The audit's set: a swap aimed at ~/Library/Messages at each phase. Whatever runs reads no canary, and no rule
    of its profile reopens Messages. In an ordinary place (W) its profile names nothing under the original project;
    inside closed ~/Documents the one rule naming it is the literal grant of the folder held (its path before any
    swap), checked again right before the spawn."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    messages = home / "Library" / "Messages"
    proj = _nested(home, reads=["node_modules/dep/index.js", "data/x.txt", str(messages / "chat.db"),
                                str(home / base / "a" / "Messages" / "chat.db")], base=base)
    (proj / "data").mkdir()
    (proj / "data" / "x.txt").write_text("DATA")
    work, a = home / base, home / base / "a"
    original = {str(proj), os.path.realpath(proj), str(a), os.path.realpath(a)}       # before any swap
    literal = f'(allow file-read* file-map-executable (subpath "{os.path.realpath(proj)}"))'

    def swap_above():
        os.rename(a, work / "b")
        os.symlink(home / "Library", a)          # W/a/Messages is now ~/Library/Messages
    if swap == "a folder above, before the open":
        judged = project_verify._overlaps_protected
        monkeypatch.setattr(project_verify, "_overlaps_protected",
                            lambda folder, also=(): (judged(folder, also), swap_above())[0])
    elif swap == "a folder inside, during the copy":
        real_names = project_verify._names
        done = []

        def names(fd):
            got = real_names(fd)
            if "data" in got and not done:
                done.append(1)
                os.rename(proj / "data", work / "data-aside")
                os.symlink(messages, proj / "data")
            return got
        monkeypatch.setattr(project_verify, "_names", names)
    else:
        real_run = terminal_exec.run
        if swap.startswith("a folder above, moved"):         # the audit's own: #1177 pinned W/b/..., granted W/a/...
            from server.services import root_pin
            real_pin = root_pin.pin

            def pin(name):
                if str(name) == str(proj) and not os.path.islink(a):     # #1177's pin of the project only
                    os.rename(a, work / "b")
                    os.symlink(work / "b", a)
                return real_pin(name)
            monkeypatch.setattr(root_pin, "pin", pin)

        async def run(command, *, cwd, **kw):
            if swap.startswith("a folder above, moved"):
                if not os.path.islink(a):                    # #1182 never pins: the move happens here
                    os.rename(a, work / "b")
                    os.symlink(work / "b", a)
                os.unlink(a)
                os.symlink(home / "Library", a)              # re-pointed: W/a/Messages is ~/Library/Messages
            elif swap == "a folder above, after the copy":
                swap_above()
            elif swap == "the project itself, after the copy":
                os.rename(proj, work / "proj-aside")
                os.symlink(messages, proj)
            else:
                os.rename(proj / "node_modules", work / "nm-aside")
                os.symlink(messages, proj / "node_modules")
            return await real_run(command, cwd=cwd, **kw)
        monkeypatch.setattr(terminal_exec, "run", run)
    inside = base == "Documents"
    out = await (_verify(proj, closed=workspace_paths.green_roots(), workspace=proj) if inside else _verify(proj))
    assert "CANARY" not in (out.get("stdout_tail") or ""), out
    assert [line for line in _names_original(profiles, original) if not (inside and line == literal)] == [], swap
    allows = [line for text in profiles for line in text.splitlines()
              if line.startswith("(allow") and str(messages) in line]
    assert allows == [], swap                                       # nothing reopens the closed folder


# ── the literal claim, under a real swapper: reads through the copy's own links never reach a closed folder ────────

_SWAPPER = r"""
import ctypes, os, sys, time
a, b, seconds = sys.argv[1].encode(), sys.argv[2].encode(), float(sys.argv[3])
libc = ctypes.CDLL(None, use_errno=True)
end, n = time.time() + seconds, 0
while time.time() < end:
    if libc.renamex_np(a, b, 2) == 0:            # RENAME_SWAP
        n += 1
    time.sleep(0.001)
print("swaps", n, flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
async def test_a_swapper_flipping_a_folder_above_never_gets_a_read_through(home, tmp_path):
    """A sandboxed process flips `W/x` with a link to ~/Library while the run reads, in a loop, through a link the
    project's dependency folder holds (`node_modules/up -> W/x/shared/x.txt`, cloned as a link). Each read either
    finds the ordinary file or is refused (EPERM: the kernel judges where the link leads, and Messages is closed);
    none returns the Messages canary. CONTROL: the swapper swapped, and reads were refused at least once."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    work, a = home / "W", home / "W" / "x"
    (a / "shared").mkdir(parents=True)
    (a / "shared" / "x.txt").write_text("ORDINARY")
    (home / "Library" / "Messages" / "x.txt").write_text("MESSAGES-CANARY")
    (home / "Library" / "shared").symlink_to(home / "Library" / "Messages")      # where W/a/shared leads, swapped
    proj = work / "proj"
    proj.mkdir()
    (proj / "node_modules").mkdir()
    (proj / "node_modules" / "up").symlink_to(a / "shared" / "x.txt")
    (proj / "test_loop.py").write_text(
        "import errno\n"
        "def test_loop():\n"
        "    seen = set()\n"
        "    for _ in range(4000):\n"
        "        try:\n"
        "            seen.add(open('node_modules/up').read().strip())\n"
        "        except OSError as e:\n"
        "            seen.add(errno.errorcode.get(e.errno, str(e.errno)))\n"
        "    assert False, 'SEEN ' + ','.join(sorted(seen))\n")
    (proj / ".venv").symlink_to(VENV)
    (work / "stash").mkdir()
    (work / "stash" / "a.lnk").symlink_to(home / "Library")
    prof = _profile(tmp_path, work)
    swapper = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(prof), sys.executable, "-I", "-c", _SWAPPER,
                                str(a), str(work / "stash" / "a.lnk"), "25"], cwd=work, stdout=subprocess.PIPE,
                               text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    try:
        await asyncio.sleep(0.2)
        out = await _verify(proj)
    finally:
        so, _ = swapper.communicate(timeout=60)
    tail = out.get("stdout_tail") or ""
    assert "MESSAGES-CANARY" not in tail, tail[-300:]
    assert "EPERM" in tail and int(so.split()[-1]) > 100, (out, so)


# ── the clone: checked first, by identity; links stay links; no mount crossed ──────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
def test_a_hard_link_to_a_closed_file_in_a_dependency_folder_stops_the_copy(home, tmp_path):
    """A clone gives a hard link a new identity (measured), so the folder is checked before it is cloned: a hard link
    to a closed file (`~/.netrc`, in the closed list) stops the copy, and nothing is cloned."""
    (home / ".netrc").write_text("machine x password NETRC-CANARY")
    proj = home / "W" / "p"
    (proj / "node_modules").mkdir(parents=True)
    os.link(home / ".netrc", proj / "node_modules" / "rc")
    with pytest.raises(project_verify.Reached):
        project_verify.copy_project(proj, tmp_path / "copy")
    assert not (tmp_path / "copy" / "node_modules").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
def test_a_clone_keeps_links_as_links_and_crosses_no_mount(images, home, tmp_path):  # noqa: F811
    proj = home / "W" / "p"
    (proj / "node_modules" / ".bin").mkdir(parents=True)
    (proj / "node_modules" / "pkg").mkdir()
    (proj / "node_modules" / ".bin" / "tool").symlink_to("../pkg/tool.js")
    (proj / "node_modules" / "pkg" / "tool.js").write_text("TOOL")
    mount = proj / "node_modules" / "m"
    mount.mkdir()
    disk = images("APFS", "MNT")
    subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(disk)], capture_output=True)
    image = next(tmp_path.glob("MNT.dmg"))
    subprocess.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)],
                   check=True, capture_output=True)
    try:
        (mount / "on-the-mount.txt").write_text("MOUNTED")
        project_verify.copy_project(proj, tmp_path / "copy")
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(mount)], capture_output=True)
    copy = tmp_path / "copy" / "node_modules"
    assert os.readlink(copy / ".bin" / "tool") == "../pkg/tool.js" and (copy / "pkg" / "tool.js").read_text() == "TOOL"
    assert os.listdir(copy / "m") == []                    # the mount's files aren't carried


# ── where the disk can't clone: copied within the caps, else refused, never a grant of the original ──────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
async def test_on_a_disk_that_cant_clone_a_dependency_folder_is_copied_or_refused(images, home, monkeypatch):  # noqa: F811
    """Option C carries dependency folders only for a project inside a closed folder (here a closed folder on the
    image that holds the working folder). Where the disk can't clone into the copy (HFS+), they are copied within the
    caps; past them nothing runs, and the message says why and what to do."""
    disk = images("HFS+", "HFS")
    proj = _printer(disk / "p", reads=["node_modules/dep/index.js"])
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / "node_modules" / "dep" / "index.js").write_text("DEP-ON-HFS")
    for n in range(3):
        (proj / "node_modules" / "dep" / f"more{n}.js").write_text("x")
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    seen = []

    async def run(command, *, cwd, readable=(), **kw):
        nm = Path(cwd, "node_modules")
        seen.append((nm.is_symlink(), (nm / "dep" / "index.js").read_text()))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(proj, closed=[disk], workspace=proj)
    assert seen == [(False, "DEP-ON-HFS")]                   # carried (copied), not a link
    monkeypatch.setattr(project_verify, "MAX_FILES", 2)       # the project's own file fits; its dependency doesn't
    out = await _verify(proj, closed=[disk], workspace=proj)
    assert out["code"] == "too_big" and "APFS disk" in out["error"] and "node_modules" in out["error"], out
    seen.clear()
    await _verify(proj)                                       # CONTROL: in an ordinary place it stays a link
    assert seen == [(True, "DEP-ON-HFS")]


# ── the caller's readable folders, and a project inside a reopened folder ─────────────────────────────────────────

async def test_the_run_gets_none_of_the_callers_readable_folders(home, monkeypatch):
    """The caller's readable folders are the user's project folders (Settings, given with default read off). Each would
    be a path the run's profile resolves again, and one inside a closed folder would reopen it, so verify's run gets
    none of them: only its copy."""
    proj = _printer(home / "W" / "p", reads=[])
    other = home / "other"
    other.mkdir()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    given = []

    async def run(command, *, cwd, readable=(), **kw):
        given.append([str(p) for p in readable])
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(proj, readable=[home / "W", proj, other])
    assert given == [[]]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and clones are macOS-only")
async def test_a_project_inside_a_reopened_documents_still_runs(home, tmp_path, profiles):
    """Default read off: Documents is closed, and the working folder is a project in it (0.1.59 reopens it for its
    commands). verify's run still finds its dependency folder (in the copy), and the only rule of its profile that
    reopens anything in a closed folder is the project's own literal grant (its real path, F_GETPATH)."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    closed = workspace_paths.green_roots()
    proj = home / "Documents" / "proj"
    for name in ("notes.txt", "Makefile"):
        (proj / name).unlink(missing_ok=True)
    _printer(proj, reads=["node_modules/dep/index.js"])
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / "node_modules" / "dep" / "index.js").write_text("DEP-IN-DOCUMENTS")
    out = await _verify(proj, closed=closed, workspace=proj, readable=[home / "Documents" / "proj"])
    assert "DEP-IN-DOCUMENTS" in (out.get("stdout_tail") or ""), out
    reopened = [line for text in profiles for line in text.splitlines()
                if line.startswith("(allow") and any(str(c) in line for c in closed)]
    assert reopened == [f'(allow file-read* file-map-executable (subpath "{os.path.realpath(proj)}"))']
