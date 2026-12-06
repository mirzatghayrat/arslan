"""#1182, the literal grant: a project inside a closed folder is granted to verify's run by the real path of the folder
held (F_GETPATH), pinned and never resolved again. These are measurements on real seatbelt: an attacker is a
sandboxed process under Arslan's own commands profile, run beside verify's real run, and each attack has a control
in which the same step succeeds against an allowed path, so a pass can't come from the attack never running. Scratch
home and data folders and scratch disk images (detached afterwards)."""
from __future__ import annotations

import asyncio
import glob
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from server.services import command_sandbox, project_verify, root_pin, run_temp, terminal_exec, workspace_paths
from tests.server.test_verify_copy_r1_1177 import VENV, _printer, _profile
from tests.server.test_verify_run_copy_only_1182 import _verify, home, profiles  # noqa: F401  (fixtures)

_ALLOW_ALL = "(version 1)\n(allow default)\n"


def _seatbelt():
    if not command_sandbox.available():
        pytest.skip("no seatbelt")


def _boxed(prof: Path, argv: list[str], cwd: Path, home: Path) -> subprocess.CompletedProcess:  # noqa: F811
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(prof), *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=60, env={"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})


def _py(code: str) -> list[str]:
    return [sys.executable, "-I", "-c", code]


def _grant(texts: list[str], proj: Path) -> list[str]:
    """The run's literal grant lines for `proj` (its real path, as F_GETPATH gives it)."""
    return [line for text in texts for line in text.splitlines()
            if line.startswith("(allow file-read*") and f'(subpath "{os.path.realpath(proj)}")' in line]


_READER = """import errno, time
def test_reader():
    open({marker!r}, "w").close()
    seen, end = set(), time.time() + {seconds}
    while time.time() < end:
        try:
            seen.add(open({target!r}).read().strip())
        except OSError as e:
            seen.add(errno.errorcode.get(e.errno, str(e.errno)))
        time.sleep(0.0005)
    assert False, "SEEN " + ",".join(sorted(seen))
"""

#: Waits until verify's run has started (its marker in the copy), then flips `a` for `seconds`: RENAME_SWAP with `b`
#: ("swap"), or a rename to `b` and back ("rename", a case-only rename when `b` differs only in case). Ends as it began.
_FLIPPER = r"""
import ctypes, glob, os, sys, time
a, b, mode, marker, seconds = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
libc = ctypes.CDLL(None, use_errno=True)
give_up = time.time() + 60
while not glob.glob(marker):
    if time.time() > give_up:
        print("flips 0 never-started", flush=True)
        sys.exit(0)
    time.sleep(0.002)
n, errs, end, at = 0, set(), time.time() + seconds, a
while time.time() < end:
    if mode == "swap":
        ok = libc.renamex_np(a.encode(), b.encode(), 2) == 0
    else:
        to = b if at == a else a
        ok = libc.rename(at.encode(), to.encode()) == 0
        at = to if ok else at
    n += ok
    if not ok:
        errs.add(ctypes.get_errno())
    time.sleep(0.002)
if mode == "swap" and n % 2:
    n += libc.renamex_np(a.encode(), b.encode(), 2) == 0
if mode == "rename" and at != a:
    libc.rename(at.encode(), a.encode())
print("flips", n, sorted(errs), flush=True)
"""


def _reader(proj: Path, target: Path, seconds: float = 3.0) -> str:
    """A pytest project whose one test reads `target` (an absolute path under the literal, as an editable install's
    `.pth` names it) in a loop and fails with every outcome it saw. Returns the marker glob the flipper waits for."""
    token = uuid.uuid4().hex[:12]
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "test_reader.py").write_text(_READER.format(marker=f"STARTED-{token}", seconds=seconds,
                                                         target=str(target)))
    (proj / ".venv").symlink_to(VENV)
    # #1188: the copy is in verify's closed root, in its run's own area; the host waits for it (`_while_flipping`)
    root = os.path.realpath(run_temp.verify_root())
    return f"{root}/run-*/project/{proj.name}/STARTED-{token}"


def _seen(out: dict) -> set[str]:
    found = re.search(r"AssertionError: SEEN ([^\n]*)", out.get("stdout_tail") or "")
    assert found, out
    return set(found.group(1).split(","))


async def _while_flipping(home, tmp_path, proj, marker, a, b, mode, attacker_workspace, profiles):  # noqa: F811
    """verify's real run of `proj` (inside closed ~/Documents), with a sandboxed flipper under the commands profile
    of `attacker_workspace` flipping `a` once the run has started. Returns what the run's reader saw and the flips."""
    closed = workspace_paths.green_roots()
    prof = _profile(tmp_path, attacker_workspace, closed)
    # #1188: the run's copy is in verify's root, which the flipper's own profile closes, so the host watches for the
    # run's marker and tells the flipper by a file in the flipper's own working folder.
    go = attacker_workspace / f".go-{uuid.uuid4().hex[:8]}"
    flipper = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(prof), *_py(_FLIPPER), str(a), str(b), mode,
                                str(go), "2.5"], cwd=attacker_workspace, stdout=subprocess.PIPE, text=True,
                               env={"HOME": str(home), "PATH": "/usr/bin:/bin"})

    async def tell():
        for _ in range(3000):
            if glob.glob(marker):
                go.write_text("go")
                return
            await asyncio.sleep(0.002)
    teller = asyncio.ensure_future(tell())
    try:
        out = await _verify(proj, closed=closed, workspace=proj)
    finally:
        teller.cancel()
        so, _ = flipper.communicate(timeout=90)
        go.unlink(missing_ok=True)
    assert _grant(profiles, proj), "the run had no literal grant"
    return _seen(out), int(so.split()[1]), so


# ── 1. a link at or above the literal ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("toward", ["Messages", "Documents", "CONTROL: an allowed folder"])
@pytest.mark.parametrize("where", ["at the literal", "a folder above"])
async def test_1_a_link_at_or_above_the_literal_reads_nothing_closed(home, tmp_path, profiles, where, toward):  # noqa: F811
    """The project is ~/Documents/a/Messages, granted by its literal. A sandboxed process whose working folder is
    ~/Documents swaps, in a loop while the run reads `<literal>/chat.db`, a link for the project itself or for `a`
    above it (RENAME_SWAP), leading toward ~/Library/Messages or another folder in closed ~/Documents. Every read is
    the project's own file or refused (EPERM); never the canary.
    - At the literal the link is read (it is at the granted path) and seatbelt judges where it leads. CONTROL: led to
      an allowed folder, the run reads there, so the swap happened under the run and the refusals are seatbelt's
      judgment of the target.
    - Above the literal the link is inside the closed folder, so it is never read, whatever it leads to (the CONTROL
      too). Its EPERM is only possible while swapped, so that the swapper ran is shown by the refusals."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "a" / "Messages"
    proj.mkdir(parents=True)
    (proj / "chat.db").write_text("PROJ-OWN")
    (docs / "private" / "Messages").mkdir(parents=True)
    (docs / "private" / "Messages" / "chat.db").write_text("DOCS-CANARY")
    (home / "W" / "allowed" / "Messages").mkdir(parents=True)
    (home / "W" / "allowed" / "Messages" / "chat.db").write_text("ALLOWED-MARK")
    lead = {"Messages": home / "Library", "Documents": docs / "private"}.get(toward, home / "W" / "allowed")
    if where == "at the literal":
        flipped, link = proj, docs / "a" / "stash.lnk"
        link.symlink_to(lead / "Messages")
    else:
        flipped, link = docs / "a", docs / "stash" / "a.lnk"
        link.parent.mkdir()
        link.symlink_to(lead)
    marker = _reader(proj, proj / "chat.db")
    seen, flips, so = await _while_flipping(home, tmp_path, proj, marker, flipped, link, "swap", docs, profiles)
    assert flips > 50, so
    assert "PROJ-OWN" in seen and not any("CANARY" in s for s in seen), seen
    if where == "at the literal" and toward.startswith("CONTROL"):
        assert "ALLOWED-MARK" in seen, seen
    else:
        assert "EPERM" in seen and "ALLOWED-MARK" not in seen, seen
    assert (proj / "chat.db").read_text() == "PROJ-OWN"


# ── 2. closed content moved to the literal path ───────────────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("source", ["a sibling in Documents", "an app's data folder", "CONTROL: the project's own"])
async def test_2_nothing_closed_can_be_moved_under_the_literal(home, tmp_path, profiles, source):  # noqa: F811
    """A sandboxed process whose working folder is the project (it may write there) tries to rename a closed folder
    to `<project>/stolen`: a sibling of the project inside closed ~/Documents, or ~/Library/Messages. Seatbelt refuses
    the rename (EPERM: neither can be written where it is), so the run reads nothing at `<literal>/stolen`. CONTROL:
    the project's own folder renamed there is read by the run through the literal."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "proj"
    (proj / "inner").mkdir(parents=True)
    (proj / "inner" / "x.txt").write_text("CONTROL-MARK")
    (docs / "sibling").mkdir()
    (docs / "sibling" / "x.txt").write_text("SIBLING-CANARY")
    (home / "Library" / "Messages" / "x.txt").write_text("MESSAGES-CANARY")
    src = {"a sibling in Documents": docs / "sibling", "an app's data folder": home / "Library" / "Messages"}.get(
        source, proj / "inner")
    _printer(proj, reads=[str(proj / "stolen" / "x.txt")])
    moved = _boxed(_profile(tmp_path, proj, workspace_paths.green_roots()),
                   _py(f"import os; os.rename({str(src)!r}, {str(proj / 'stolen')!r})"), proj, home)
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    tail = out.get("stdout_tail") or ""
    assert _grant(profiles, proj) and "CANARY" not in tail, tail[-400:]
    if source.startswith("CONTROL"):
        assert moved.returncode == 0 and "CONTROL-MARK" in tail, (moved.stderr, tail[-400:])
    else:
        assert moved.returncode != 0 and "Operation not permitted" in moved.stderr, moved.stderr
        assert src.is_dir() and not (proj / "stolen").exists()


# ── 3. hard links ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_3_no_hard_link_can_be_made_and_a_made_one_reads_as_for_an_ordinary_command(home, tmp_path,  # noqa: F811
                                                                                       profiles):  # noqa: F811
    """From the sandbox no hard link to a closed file can be made in the project (EPERM), though one to the project's
    own file can. A hard link made beforehand, outside Arslan, is a file of the project's: the run reads it through the
    literal, exactly as an ordinary command in that working folder does (measured, and said in SECURITY.md)."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "proj"
    proj.mkdir()
    (proj / "own.txt").write_text("OWN")
    chat = home / "Library" / "Messages" / "chat.db"
    prof = _profile(tmp_path, proj, workspace_paths.green_roots())
    tries = {"Documents": docs / "secret.txt", "Messages": chat, "own": proj / "own.txt"}
    made = {name: _boxed(prof, _py(f"import os; os.link({str(src)!r}, {str(proj / ('h-' + name))!r})"), proj, home)
            for name, src in tries.items()}
    assert made["own"].returncode == 0, made["own"].stderr
    for name in ("Documents", "Messages"):
        assert made[name].returncode != 0 and "Operation not permitted" in made[name].stderr, made[name].stderr
        assert not (proj / f"h-{name}").exists()
    os.link(chat, proj / "made-before")                    # by the user, outside Arslan
    _printer(proj, reads=[str(proj / "made-before")])
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    ordinary = _boxed(prof, ["/bin/cat", "made-before"], proj, home)
    assert _grant(profiles, proj)
    assert "MESSAGES-CANARY" in (out.get("stdout_tail") or "") and ordinary.stdout == "MESSAGES-CANARY", (out, ordinary)


# ── 4. a mount at the literal path ────────────────────────────────────────────────────────────────────────────────

def _snapshot() -> str | None:
    """A snapshot of this Mac's to try to mount: a data-volume snapshot when there is one, else the sealed system
    volume's (taking a new snapshot would change the system, so none is made)."""
    for volume in ("/System/Volumes/Data", "/"):
        listed = subprocess.run(["/usr/sbin/diskutil", "apfs", "listSnapshots", volume], capture_output=True,
                                text=True).stdout
        names = re.findall(r"Name:\s+(\S+)", listed)
        if names:
            return f"{volume}\0{names[0]}"
    return None


def _mounted(where: Path) -> bool:
    return f" on {os.path.realpath(where)} (" in subprocess.run(["/sbin/mount"], capture_output=True, text=True).stdout


def _unmount(where: Path):
    subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(where)], capture_output=True)
    subprocess.run(["/sbin/umount", "-f", str(where)], capture_output=True)


_MOUNT_SYSCALL = """import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
r = libc.mount(b"devfs", sys.argv[1].encode(), 0, None)
print("mount", r, os.strerror(ctypes.get_errno()) if r else "ok")
sys.exit(1 if r else 0)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and hdiutil are macOS-only")
@pytest.mark.parametrize("attempt", ["mount(2)", "mount_apfs a volume", "mount_apfs a snapshot", "hdiutil attach"])
@pytest.mark.parametrize("profile", ["the run's own", "a command working in the project"])
async def test_4_nothing_can_be_mounted_at_the_literal(home, tmp_path, profiles, attempt, profile):  # noqa: F811
    """Under the run's own profile (the literal granted) and under the profile of a command working in the project
    (the literal writable), each way to mount is really attempted at `<literal>/m` and refused (EPERM, or hdiutil's
    helper unreachable), and nothing is mounted. CONTROL: the same command under an allow-everything profile mounts
    there as this user (for the system snapshot, which is in use, it reaches the kernel's mount call: "busy"), so the
    refusal is the profile's, not a missing tool, a password or root."""
    _seatbelt()
    proj = home / "Documents" / "proj"
    _printer(proj, reads=[])
    m = proj / "m"
    m.mkdir()
    closed = workspace_paths.green_roots()
    if profile == "the run's own":
        await _verify(proj, closed=closed, workspace=proj)
        assert _grant(profiles, proj)
        prof = tmp_path / "run.sb"
        prof.write_text(profiles[-1])
    else:
        prof = _profile(tmp_path, proj, closed)
    allow_all = tmp_path / "all.sb"
    allow_all.write_text(_ALLOW_ALL)
    device = None
    if attempt == "mount(2)":
        argv = _py(_MOUNT_SYSCALL) + [str(m)]
    elif attempt == "mount_apfs a snapshot":
        snap = _snapshot()
        if snap is None:
            pytest.skip("no snapshot on this Mac to try")
        volume, name = snap.split("\0")
        argv = ["/sbin/mount_apfs", "-o", "rdonly", "-s", name, volume, str(m)]
    else:
        image = tmp_path / "x.dmg"
        subprocess.run(["/usr/bin/hdiutil", "create", "-quiet", "-size", "8m", "-fs", "APFS", "-volname", "LIT",
                        str(image)], check=True, capture_output=True)
        if attempt == "hdiutil attach":
            argv = ["/usr/bin/hdiutil", "attach", "-nobrowse", "-mountpoint", str(m), str(image)]
        else:
            attached = subprocess.run(["/usr/bin/hdiutil", "attach", "-nomount", str(image)], capture_output=True,
                                      text=True, check=True).stdout
            device = sorted(re.findall(r"/dev/disk\d+s\d+", attached))[-1]
            argv = ["/sbin/mount_apfs", device, str(m)]
    try:
        refused = _boxed(prof, argv, proj, home)
        refused_mounted = _mounted(m)
        _unmount(m)
        control = _boxed(allow_all, argv, proj, home)
        control_mounted = _mounted(m)
    finally:
        _unmount(m)
        if device is not None:
            subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", re.sub(r"s\d+$", "", device)],
                           capture_output=True)
    said = refused.stdout + refused.stderr
    assert refused.returncode != 0 and not refused_mounted, said
    assert ("Operation not permitted" in said if attempt != "hdiutil attach" else "attach failed" in said), said
    if attempt == "mount_apfs a snapshot":
        assert control_mounted or "busy" in control.stderr, control.stderr          # it reached the mount call
    else:
        assert control.returncode == 0 and control_mounted, control.stdout + control.stderr


# ── 5. spelling: the form seatbelt matches, and a case-only rename above ───────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_5_the_literal_is_the_on_disk_spelling_whatever_the_caller_spelt(home, tmp_path, profiles):  # noqa: F811
    """verify is given the project by another spelling (through /System/Volumes/Data, in other case). The grant is the
    real path in the form seatbelt matches: the firmlink form and the case on disk, as F_GETPATH gives it."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "Work" / "Proj"
    _printer(proj, reads=[str(proj / "own.txt")])
    (proj / "own.txt").write_text("OWN")
    spelt = Path("/System/Volumes/Data" + str(proj).replace("/Work/Proj", "/WORK/proj"))
    assert spelt.is_dir() and str(spelt) != str(proj)
    out = await _verify(spelt, closed=workspace_paths.green_roots(), workspace=proj)
    fd = os.open(proj, os.O_RDONLY)
    try:
        on_disk = str(workspace_paths.fd_path(fd))
    finally:
        os.close(fd)
    assert on_disk.endswith("/Documents/Work/Proj") and not on_disk.startswith("/System/Volumes/Data")
    assert [line for text in profiles for line in text.splitlines() if f'(subpath "{on_disk}")' in line], profiles
    assert "OWN" in (out.get("stdout_tail") or ""), out
    assert root_pin.carried_pins() == []                    # the grant went with that run only


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_5_a_case_only_rename_above_during_the_run_fails_closed(home, tmp_path, profiles):  # noqa: F811
    """A sandboxed process working in ~/Documents renames `a` to `A` and back in a loop while the run reads
    `<literal>/own.txt`. Each read is the project's own file or refused; never anything else. The run itself still
    works normally: it runs from its copy and reports."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "a" / "proj"
    proj.mkdir(parents=True)
    (proj / "own.txt").write_text("PROJ-OWN")
    marker = _reader(proj, proj / "own.txt")
    seen, flips, so = await _while_flipping(home, tmp_path, proj, marker, docs / "a", docs / "A", "rename", docs,
                                            profiles)
    assert flips > 50, so
    assert seen <= {"PROJ-OWN", "EPERM", "ENOENT"} and "PROJ-OWN" in seen, seen
    assert (docs / "a" / "proj" / "own.txt").read_text() == "PROJ-OWN"


# ── what the literal may hold: only protected paths and the Trash, which the profile closes again after it ─────────

def _paths(line: str) -> list[str]:
    return re.findall(r'\((?:subpath|literal) "([^"]+)"\)', line)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_no_closed_place_but_protected_ones_and_the_trash_can_sit_under_the_literal(home, tmp_path,  # noqa: F811
                                                                                     profiles):  # noqa: F811
    """The literal's allow comes after the closed folders' denies, so a closed place under it would be reopened. From
    the run's real profile: every place closed before the literal and not closed again after it is one verify refuses
    a project for holding (`_closed()`, by `_overlaps_protected`), or one of the caller's closed folders (a project
    holding one gets no literal, below). This fails the day the profile closes a new kind of place before the grant
    that verify doesn't refuse; the rule order itself is #1184."""
    _seatbelt()
    proj = home / "Documents" / "proj"
    _printer(proj, reads=[])
    closed = workspace_paths.green_roots()
    await _verify(proj, closed=closed, workspace=proj)
    lines = profiles[-1].splitlines()
    at = next(i for i, line in enumerate(lines) if f'(subpath "{os.path.realpath(proj)}")' in line)
    reads = [line for line in lines if line.startswith("(deny file-read*")]
    before = {p for line in lines[:at] if line in reads for p in _paths(line)}
    again = {p for line in lines[at + 1:] if line in reads for p in _paths(line)}
    reopened = before - again
    assert reopened, "the profile closed nothing before the grant: this test no longer looks at anything"
    refused = {os.path.realpath(p) for p in project_verify._closed()}
    callers = {os.path.realpath(p) for p in closed}
    assert sorted(p for p in reopened if p not in refused | callers) == []
    for p in reopened & refused:
        assert project_verify._overlaps_protected(Path(p).parent), p


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_project_holding_a_callers_closed_folder_gets_its_literal_and_that_folder_stays_closed(
        home, tmp_path, profiles):  # noqa: F811
    """#1185 follow-up (F1): a project inside one of the caller's closed folders that holds another (nested closed
    folders: iCloud's Desktop and Documents inside iCloud Drive) gets its literal grant, and the folder it holds is
    closed again after that grant, so nothing of it is read (in place or in the copy, which leaves it out). Before, it
    got no literal, and its dependency links failed. CONTROL: without the inner closed folder, no deny after it."""
    _seatbelt()
    outer, proj = home / "Documents", home / "Documents" / "proj"
    inner = proj / "Desktop"
    inner.mkdir(parents=True)
    (inner / "x.txt").write_text("INNER-CANARY")
    _printer(proj, reads=[str(inner / "x.txt"), "Desktop/x.txt"])
    out = await _verify(proj, closed=[outer, inner], workspace=proj)
    tail = (out.get("stdout_tail") or "") + (out.get("stderr_tail") or "")
    assert _grant(profiles, proj) and "INNER-CANARY" not in tail, out
    again = [line for text in profiles for line in text.splitlines()
             if line.startswith("(deny file-read* file-write*") and str(os.path.realpath(inner)) in line]
    assert again, profiles
    profiles.clear()
    await _verify(proj, closed=[outer], workspace=proj)
    assert _grant(profiles, proj) and not [line for text in profiles for line in text.splitlines()
                                           if line.startswith("(deny") and str(os.path.realpath(inner)) in line]


# ── the literal's own guarantees: its identity checked right before the spawn, and never resolved again ────────────

@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_another_folder_put_at_the_project_before_the_spawn_stops_the_run(home, tmp_path, monkeypatch,  # noqa: F811
                                                                                profiles):  # noqa: F811
    """The literal is checked against the folder held right before the spawn (with the profile's own roots): a real
    folder renamed to the project's name after the copy (by the user's own process here) stops the run, and nothing
    runs."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "proj"
    _printer(proj, reads=[str(proj / "x.txt")])
    (proj / "x.txt").write_text("PROJ-OWN")
    other = docs / "other"
    other.mkdir()
    (other / "x.txt").write_text("OTHER-CANARY")
    real_run = terminal_exec.run

    async def run(command, *, cwd, **kw):
        os.rename(proj, docs / "aside")
        os.rename(other, proj)
        return await real_run(command, cwd=cwd, **kw)
    monkeypatch.setattr(terminal_exec, "run", run)
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    assert out.get("executed") is False and "OTHER-CANARY" not in str(out), out
    assert "the project's copy, its temp or cache folder, the project, or a project folder it reads" in out["error"], out   # read-only, said so


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_the_literal_is_never_resolved_again(home, tmp_path, monkeypatch, profiles):  # noqa: F811
    """With the check before the spawn turned off (a seam), the project swapped for a link to ~/Library/Messages after
    F_GETPATH: the profile still grants the literal (now the link's own path), never where the link leads, so the run
    reads no canary."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "proj"
    _printer(proj, reads=[str(proj / "chat.db")])
    literal = os.path.realpath(proj)
    monkeypatch.setattr(root_pin, "check", lambda pins: None)
    real_run = terminal_exec.run

    async def run(command, *, cwd, **kw):
        os.rename(proj, docs / "aside")
        os.symlink(home / "Library" / "Messages", proj)
        return await real_run(command, cwd=cwd, **kw)
    monkeypatch.setattr(terminal_exec, "run", run)
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    tail = out.get("stdout_tail") or ""
    assert "MESSAGES-CANARY" not in tail and "chat.db PermissionError" in tail, out      # it ran, and was refused
    grants = [line for text in profiles for line in text.splitlines() if line.startswith("(allow file-read*")]
    assert any(f'(subpath "{literal}")' in line for line in grants), grants
    assert not any("Messages" in line for line in grants), grants


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_the_identity_checked_is_the_held_folders_not_the_paths(home, tmp_path, monkeypatch, profiles):  # noqa: F811
    """The literal's identity is taken from the folder held, not by looking the path up again: another folder put at
    the project's path right after F_GETPATH (a seam) is not the folder held, so the check before the spawn stops the
    run and its file is never read."""
    _seatbelt()
    docs = home / "Documents"
    proj = docs / "proj"
    _printer(proj, reads=[str(proj / "x.txt")])
    (proj / "x.txt").write_text("PROJ-OWN")
    other = docs / "other"
    other.mkdir()
    (other / "x.txt").write_text("OTHER-CANARY")
    real_copy, real_where, copied = project_verify.copy_project, workspace_paths.fd_path, []

    def copy_project(*a, **kw):
        real_copy(*a, **kw)
        copied.append(1)

    def fd_path(fd):
        where = real_where(fd)
        if copied and str(where) == os.path.realpath(proj) and not (docs / "aside").exists():
            os.rename(proj, docs / "aside")
            os.rename(other, proj)
        return where
    monkeypatch.setattr(project_verify, "copy_project", copy_project)
    monkeypatch.setattr(workspace_paths, "fd_path", fd_path)
    out = await _verify(proj, closed=workspace_paths.green_roots(), workspace=proj)
    assert (docs / "aside").exists() and out.get("executed") is False, out
    assert "OTHER-CANARY" not in str(out), out
