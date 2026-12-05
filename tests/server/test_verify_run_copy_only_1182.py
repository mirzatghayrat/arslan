"""#1182: verify's run gets only the copy. Its dependency folders are links in the copy to where they are,
or copied where the disk can't clone), and no rule in the run's profile names the original project's path, so no
rename or link there can change what the run reads. Real seatbelt, real clones; scratch home and data folders and
scratch disk images (detached afterwards)."""
from __future__ import annotations

import asyncio
import os
import re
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


# ── #1182 round 1 (P2): nothing of a dependency folder is in the copy, so no other command reads it there ──────────

_POLLER = r"""
import glob, os, sys
seen = []
for copy in sorted(glob.glob(sys.argv[1])):         # the copy is found; the file in it is opened by its exact path
    try:
        seen.append(open(os.path.join(copy, sys.argv[2])).read().strip())
    except OSError as exc:
        seen.append(f"ERR {exc.errno}")
print("SEEN", "|".join(seen), flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_another_command_never_reads_a_dependency_folder_through_the_copy(home, tmp_path, monkeypatch):
    """The review's P2: with the dependency folders cloned, a sandboxed command working elsewhere (~/W) read the copy's
    `.git/config` and `node_modules` while the run went on. Now they are links into closed Documents. #1188: and the copy
    is in verify's closed root, so that command finds nothing of it (its glob sees nothing there), its own files included.
    CONTROL: under the run's own profile (its area open) the copy's file is read. The run itself reads the dependency
    folders through the links, by #1182's literal grant of the project: that is what the grant is for."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    proj = home / "Documents" / "proj"
    _printer(proj, reads=[])
    (proj / "plain.txt").write_text("COPY-FILE")
    (proj / "node_modules" / "dep").mkdir(parents=True)
    (proj / "node_modules" / "dep" / "index.js").write_text("DEP-CANARY")
    (proj / ".git").mkdir()
    (proj / ".git" / "config").write_text("GIT-CANARY")
    closed = workspace_paths.green_roots()
    prof = _profile(tmp_path, home / "W", closed)
    seen, own = {}, {}
    real_run = terminal_exec.run

    def poll(profile: Path, copy: Path, rel: str, cwd: Path) -> str:
        return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _POLLER,
                               str(copy), rel], cwd=cwd, capture_output=True, text=True,
                              env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, timeout=60).stdout.strip()

    async def run(command, *, cwd, **kw):
        area = kw["private"]
        (area / "cache").mkdir(mode=0o700, exist_ok=True)
        mine = tmp_path / "run.sb"          # the run's own profile, as terminal_exec builds it (its area open)
        mine.write_text(command_sandbox.commands_profile(cwd, temp=area / "tmp", cache=area / "cache", offline=True,
                                                         closed=closed, readable=kw.get("readable") or [],
                                                         private=area))
        for label, rel in (("dep", "node_modules/dep/index.js"), ("git", ".git/config"), ("own", "plain.txt")):
            seen[label] = poll(prof, cwd, rel, home / "W")
            own[label] = poll(mine, cwd, rel, cwd)
        return await real_run(command, cwd=cwd, **kw)
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(proj, closed=closed, workspace=proj)
    assert "CANARY" not in "".join(seen.values()) and "COPY-FILE" not in "".join(seen.values()), seen
    assert all(seen[label] in ("SEEN", "SEEN ERR 1") for label in seen), seen     # another command: nothing of the copy
    assert "COPY-FILE" in own["own"], own                               # CONTROL: the run reads its copy


# ── the caller's readable folders (Settings), held and pinned as the literal is ────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_settings_project_folder_inside_closed_documents_stays_readable(home, tmp_path, profiles):
    """The cloud audit's P2: main granted the run the project folders set in Settings; head round 0 dropped them. A
    sibling project in closed Documents, set in Settings, read by the project's test by its path: read, as on main.
    It is granted by the folder held for it (F_GETPATH), pinned, never a path resolved again."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    sibling = home / "Documents" / "Sibling"
    sibling.mkdir(parents=True)
    (sibling / "shared.txt").write_text("SIBLING")
    proj = home / "Documents" / "proj"
    _printer(proj, reads=[str(sibling / "shared.txt")])
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj, readable=[sibling])
    assert "SIBLING" in (out.get("stdout_tail") or ""), out
    grants = [line for text in profiles for line in text.splitlines() if line.startswith("(allow file-read*")]
    assert any(f'(subpath "{os.path.realpath(sibling)}")' in line for line in grants), grants


async def test_a_settings_folder_that_holds_a_closed_folder_is_not_granted(home, monkeypatch):
    """Its grant would come after the closed folders' denies and reopen the one it holds: left out. CONTROL: a
    Settings folder that holds none is granted, by its real path."""
    outer = home / "Projects"
    (outer / "Desktop").mkdir(parents=True)
    plain = home / "Plain"
    plain.mkdir()
    proj = _printer(home / "W" / "p", reads=[])
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    given = []

    async def run(command, *, cwd, readable=(), **kw):
        given.append([str(p) for p in readable])
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(proj, closed=[outer / "Desktop"], readable=[outer, plain])
    assert given == [[os.path.realpath(plain)]]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_project_holding_a_closed_folder_by_another_spelling_keeps_it_closed(home, profiles):
    """P3-1's other half: whether the project holds a closed folder is decided by identity: the closed list spells it
    by device and inode (`/.vol`), which shares no path text with the project. #1185 follow-up (F1): the project gets
    its literal, and that folder is closed again after it by where it is (the path seatbelt matches, never the `/.vol`
    spelling), so nothing in it is read."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    proj = home / "Documents" / "proj"
    (proj / "Inner").mkdir(parents=True)
    (proj / "Inner" / "x.txt").write_text("INNER-CANARY")
    _printer(proj, reads=[str(proj / "Inner" / "x.txt")])
    inner = os.stat(proj / "Inner")
    by_identity = Path(f"/.vol/{inner.st_dev}/{inner.st_ino}")      # no path text in common with the project's
    out = await _verify(proj, closed=[home / "Documents", by_identity], workspace=proj)
    assert profiles and out.get("left_out"), out          # it ran, with the closed folder left out of the copy
    assert [line for text in profiles for line in text.splitlines()
            if f'(subpath "{os.path.realpath(proj)}")' in line and line.startswith("(allow file-read*")]
    assert [line for text in profiles for line in text.splitlines()
            if line.startswith("(deny file-read* file-write*") and str(os.path.realpath(proj / "Inner")) in line]
    assert "INNER-CANARY" not in (out.get("stdout_tail") or "") + (out.get("stderr_tail") or ""), out


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_project_inside_a_reopened_documents_still_runs(home, tmp_path, profiles):
    """Default read off: Documents is closed, and the working folder is a project in it (0.1.59 reopens it for its
    commands). verify's run still finds its dependency folder (a link, read through the project's literal grant), and
    every rule of its profile that reopens anything in a closed folder grants the project itself, by its real path."""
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
    reopened = {path for text in profiles for line in text.splitlines()
                if line.startswith("(allow") and any(str(c) in line for c in closed)
                for path in re.findall(r'\(subpath "([^"]+)"\)', line)}
    assert reopened == {os.path.realpath(proj)}, reopened
