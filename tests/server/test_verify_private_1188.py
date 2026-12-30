"""#1188: verify's copy, its temp and its cache are closed to every other sandboxed command, during the run and after
it; the run can't make its cleanup fail by an ACL or a file flag (#1190: the cleanup clears them); its process group is ended when it ends; a leftover
is reported, stays closed and goes at the next start; `run` never raises from its cleanup.

Real seatbelt, a scratch home, data folder and temp folder (`tempfile.tempdir`): nothing is made in the real ones. The
reader is an ordinary sandboxed command in another working folder (`terminal_exec.run`), with Documents closed to it,
as with default read off. Each attack has a CONTROL that shows the same step works where it is allowed, so a pass can't
come from the step never running."""
from __future__ import annotations

import asyncio
import errno
import os
import signal
import sys
import tempfile
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, project_verify, run_temp, terminal_exec
from tests.server.conftest import begun

VENV = Path(sys.prefix)
CANARY = "PROJ-CANARY-1188"

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")


@pytest.fixture
def box(tmp_path, monkeypatch):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home = (tmp_path / "h").resolve()
    data = tmp_path / "data"
    temp = (tmp_path / "T").resolve()
    for folder in (home, data, temp):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(project_verify, "_AT_START", [])
    monkeypatch.setattr(project_verify, "_OLD_IDLE_S", project_verify._OLD_IDLE_S)
    (home / "W2").mkdir()
    (home / "W2" / "own.txt").write_text("W2-OWN")
    proj = home / "Documents" / "proj"
    proj.mkdir(parents=True)
    return {"home": home, "temp": temp, "proj": proj, "w2": home / "W2", "closed": [home / "Documents"],
            "top": tmp_path.resolve()}


def _project(proj: Path, body: str) -> None:
    """A pytest project: `secret.txt` holds the canary, and its one test runs `body` in the copy (its cwd)."""
    (proj / "secret.txt").write_text(CANARY)
    lines = "\n".join("    " + line for line in body.strip("\n").splitlines())
    (proj / "test_probe.py").write_text(
        "import os, subprocess, sys, time\n"
        "C = os.getcwd()\n"
        "def test_probe():\n"
        f"{lines}\n"
        "    assert False, 'DONE'   # fails on purpose, so pytest shows what it printed\n")
    if not (proj / ".venv").is_symlink():
        (proj / ".venv").symlink_to(VENV)


async def _verify(box) -> dict:
    return await project_verify.run(box["proj"], network=False, why="", timeout_s=90, closed=box["closed"],
                                    readable=[], conversation_id=None, job_id=None, workspace=box["proj"])


async def _read_from_w2(box, path: Path | str) -> dict:
    """An ordinary sandboxed command in another working folder, with Documents closed to it, reads `path`."""
    return await terminal_exec.run(f"/bin/cat '{path}'", cwd=box["w2"], sandbox=True, offline=True, timeout_s=30,
                                   closed=box["closed"])


def _copies(box) -> list[Path]:
    """Every copy of the project left anywhere in the scratch temp folder (the host looks, unsandboxed)."""
    found = []
    for here, folders, files in os.walk(box["temp"]):
        if "secret.txt" in files and "test_probe.py" in files:
            found.append(Path(here))
    return found


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stdout(out: dict) -> str:
    return out.get("stdout_tail") or out.get("stdout") or ""


@pytest.mark.macos
@MAC
async def test_copy_temp_and_cache_closed_to_another_work_folder_during_the_run(box):
    """The test writes a marker naming its copy, its TMPDIR and its cache, then waits. Meanwhile a command in W2 reads
    each: refused. On main (5808d9c48) it read the copy and the temp file."""
    _project(box["proj"], """
tmp = os.environ['TMPDIR']; cache = os.path.dirname(os.environ['XDG_CACHE_HOME'])
open(os.path.join(tmp, 't-1188'), 'w').write('TEMP-CANARY')
os.makedirs(cache, exist_ok=True); open(os.path.join(cache, 'c-1188'), 'w').write('CACHE-CANARY')
open('marker', 'w').write(C + '\\n' + tmp + '\\n' + cache)
for _ in range(600):
    if os.path.exists('release'):
        break
    time.sleep(0.05)
""")
    task = asyncio.ensure_future(_verify(box))
    marker = None
    for _ in range(600):
        copies = _copies(box)
        if copies and (copies[0] / "marker").exists():
            marker = copies[0] / "marker"
            break
        await asyncio.sleep(0.05)
    assert marker is not None, await task
    copy, tmp, cache = map(Path, marker.read_text().splitlines())
    try:
        # CONTROLS: the copy is there (the host reads it); the reader reads its own folder; it can't read the
        # original, which is in closed Documents, so reading the copy would be the leak.
        assert (copy / "secret.txt").read_text() == CANARY
        assert "W2-OWN" in (await _read_from_w2(box, box["w2"] / "own.txt"))["stdout"]
        direct = await _read_from_w2(box, box["proj"] / "secret.txt")
        assert CANARY not in direct["stdout"] and "not permitted" in direct["stderr"]
        for path, canary in ((copy / "secret.txt", CANARY), (tmp / "t-1188", "TEMP-CANARY"),
                             (cache / "c-1188", "CACHE-CANARY")):
            out = await _read_from_w2(box, path)
            print("PROBE during the run:", path.name, out.get("exit_code"), out.get("stderr", "").strip()[-90:])
            assert canary not in out["stdout"], f"read {path} from another working folder"
            assert "not permitted" in out["stderr"]
    finally:
        (copy / "release").write_text("go")
        out = await task
    assert "DONE" in _stdout(out), out
    assert not _copies(box), "the copy outlived the run"


# Each row: what the project's own test does to its copy, and a CONTROL run in an ordinary working folder (W2), where
# the same step works.
ROWS = {
    "acl_deny_delete_file": ("open('f.txt','w').write('x')\n"
                             "r = subprocess.run(['/bin/chmod','+a','everyone deny delete','f.txt'])\n"
                             "print('RC', r.returncode)"),
    "acl_deny_delete_child_root": ("open('f.txt','w').write('x')\n"
                                   "r = subprocess.run(['/bin/chmod','+a','everyone deny delete,delete_child',C])\n"
                                   "print('RC', r.returncode)"),
    "uchg_file": ("open('f.txt','w').write('x')\n"
                  "r = subprocess.run(['/usr/bin/chflags','uchg','f.txt'])\n"
                  "print('RC', r.returncode)"),
    # #1190: a file with two names, both in the area: uchg on one, a deny-delete ACL on the other
    "two_names": ("open('a.txt','w').write('x'); os.link('a.txt', 'b.txt')\n"
                  "rs = [subprocess.run(['/bin/chmod','+a','everyone deny delete','b.txt']).returncode,\n"
                  "      subprocess.run(['/usr/bin/chflags','uchg','a.txt']).returncode]\n"
                  "print('RC', max(rs))"),
    # #1190 (d): deep, on folders and files, and on a link the run made to a file outside its area
    "deep_and_link": ("os.makedirs('a/b/c'); open('a/b/c/f.txt','w').write('x'); open('a/g.txt','w').write('x')\n"
                      "os.symlink(os.environ['OUTSIDE'], 'a/b/out')\n"
                      "rs = [subprocess.run(['/usr/bin/chflags','uchg','a/b/c/f.txt']).returncode,\n"
                      "      subprocess.run(['/usr/bin/chflags','uchg','a/b/c']).returncode,\n"
                      "      subprocess.run(['/usr/bin/chflags','-h','uchg','a/b/out']).returncode,\n"
                      "      subprocess.run(['/bin/chmod','+a','everyone deny delete,delete_child','a/b']).returncode,\n"
                      "      subprocess.run(['/bin/chmod','+a','everyone deny delete','a/g.txt']).returncode]\n"
                      "print('RC', max(rs))"),
}


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("row", sorted(ROWS))
async def test_an_acl_or_a_flag_the_run_sets_never_blocks_its_cleanup(box, row):
    """#1190: the run may set them (refusing them broke `shutil.copy2`), and its cleanup, outside the sandbox, clears
    them first and removes everything, never following a link out, with nothing left to report."""
    outside = box["w2"] / "own.txt"
    body = ROWS[row].replace("os.environ['OUTSIDE']", repr(str(outside)))
    _project(box["proj"], body)
    out = await _verify(box)
    tail = _stdout(out)
    print("PROBE", row, out.get("exit_code"), out.get("cleanup"), [ln for ln in tail.splitlines() if "RC" in ln])
    assert "DONE" in tail, out
    assert "RC 0" in tail, "the step didn't run: the test would prove nothing"           # CONTROL
    assert not _copies(box), "the copy outlived the run"
    assert "cleanup" not in out
    assert outside.read_text() == "W2-OWN"                                                # the link's target untouched


@pytest.mark.macos
@MAC
async def test_a_project_whose_tests_copy_with_copy2_and_copytree_passes(box):
    """#1190 (the audit's row b): `shutil.copy2` and `copytree` call chflags; a deny of file-write-flags on the run's own
    area failed them with EPERM, so such a project's tests were reported failing. Into its copy and its temp, both."""
    _project(box["proj"], "pass")                     # its secret and its .venv; the test below replaces the probe
    (box["proj"] / "test_probe.py").write_text(
        "import os, shutil, tempfile\n"
        "def test_copies():\n"
        "    open('src.txt','w').write('C'); os.makedirs('fixtures/sub', exist_ok=True)\n"
        "    open('fixtures/sub/f','w').write('C')\n"
        "    shutil.copy2('src.txt', 'copied.txt')\n"
        "    shutil.copytree('fixtures', 'fixtures-copy')\n"
        "    t = tempfile.mkdtemp()\n"
        "    shutil.copy2('src.txt', os.path.join(t, 'a.txt'))\n"
        "    shutil.copytree('fixtures', os.path.join(t, 'tree'))\n"
        "    assert open(os.path.join(t, 'tree/sub/f')).read() == 'C'\n")
    out = await _verify(box)
    print("PROBE copies", out.get("exit_code"), _stdout(out)[-300:])
    assert out.get("exit_code") == 0 and "1 passed" in _stdout(out), out
    assert not _copies(box)


@pytest.mark.macos
@MAC
async def test_a_background_writer_in_the_group_is_ended_and_the_copy_removed(box):
    """The test leaves a writer running in its process group, creating files in the copy for 6 s. When the run ends
    the group is ended, so the copy goes. On main the writer outlived the run and the copy stayed, readable."""
    _project(box["proj"], """
code = 'import os,time\\nt=time.time()+6\\ni=0\\nwhile time.time()<t:\\n  try:\\n    open("w%d"%i,"w").write("x"); i+=1\\n  except OSError: time.sleep(0.001)\\n'
p = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(0.3)
print('BGPID', p.pid, 'WROTE', sum(1 for n in os.listdir('.') if n.startswith('w')))
""")
    out = await _verify(box)
    tail = _stdout(out)
    line = next(ln for ln in tail.splitlines() if ln.startswith("BGPID"))
    pid, wrote = int(line.split()[1]), int(line.split()[3])
    print("PROBE writer", pid, "wrote", wrote, "alive after the run:", _alive(pid), "cleanup:", out.get("cleanup"))
    assert wrote > 0                                # CONTROL: the writer ran
    assert not _alive(pid), "the test's background writer outlived the run"
    assert not _copies(box), "the copy outlived the run"
    assert "cleanup" not in out


@pytest.mark.macos
@MAC
async def test_a_writer_that_left_the_group_leaves_only_a_closed_reported_leftover_swept_at_start(box):
    """A writer in a session of its own (`setsid`) escapes the group's end and keeps writing while the area is removed.
    What it leaves is closed to the other working folder, the result says the cleanup was incomplete, and the next
    start's sweep removes it."""
    _project(box["proj"], """
os.mkdir('d')
code = 'import os,time\\nt=time.time()+4\\ni=0\\nwhile time.time()<t:\\n  try:\\n    open("d/w%d"%i,"w").write("LEFT-CANARY"); i+=1\\n  except OSError: time.sleep(0.001)\\n'
p = subprocess.Popen([sys.executable, '-c', code], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(0.3)
print('BGPID', p.pid)
""")
    out = await _verify(box)
    pid = int(next(ln for ln in _stdout(out).splitlines() if ln.startswith("BGPID")).split()[1])
    escaped = _alive(pid)
    left = [Path(here) / name for here, _f, names in os.walk(run_temp.verify_root()) for name in names]
    print("PROBE escaped writer alive:", escaped, "left:", len(left), "cleanup:", out.get("cleanup"))
    assert "DONE" in _stdout(out)
    assert escaped                                  # CONTROL: the writer did leave the group, so the case is real
    assert left and out.get("cleanup"), "the writer left nothing, or the result doesn't say so"
    assert left[0].read_text() == "LEFT-CANARY"     # CONTROL: the host reads it
    read = await _read_from_w2(box, left[0])
    assert "LEFT-CANARY" not in read["stdout"] and "not permitted" in read["stderr"]
    deadline = time.time() + 10
    while _alive(pid) and time.time() < deadline:
        await asyncio.sleep(0.1)
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)
    project_verify.sweep()
    assert not any(run_temp.verify_root().iterdir()), "the next start's sweep left an area"


@pytest.mark.macos
@MAC
async def test_a_tree_past_path_max_with_a_closed_folder_is_removed_and_run_never_raises(box):
    """The probe's ENAMETOOLONG row: past PATH_MAX, then `chmod 000` on the deepest folder. On main `run` raised."""
    _project(box["proj"], """
fd = os.open('.', os.O_RDONLY)
for i in range(12):
    os.mkdir('n' * 200, dir_fd=fd); nfd = os.open('n' * 200, os.O_RDONLY, dir_fd=fd); os.close(fd); fd = nfd
os.mkdir('last', dir_fd=fd); os.close(os.open('last/deep.txt', os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd))
os.chmod('last', 0, dir_fd=fd)
print('DEEP ok')
""")
    out = await _verify(box)
    print("PROBE deep:", out.get("exit_code"), out.get("cleanup"))
    assert "DEEP ok" in _stdout(out)                # CONTROL: the tree was made
    assert not _copies(box) and not any(run_temp.verify_root().iterdir())
    assert "cleanup" not in out


@pytest.mark.macos
@MAC
async def test_a_cleanup_failure_is_reported_never_raised(box, monkeypatch):
    _project(box["proj"], "pass")

    def fails(path):
        raise OSError(errno.ENAMETOOLONG, "File name too long", str(path))
    monkeypatch.setattr(project_verify, "_remove_tree", fails)
    out = await _verify(box)
    assert "DONE" in _stdout(out)
    assert "File name too long" in out["cleanup"] and str(run_temp.verify_root()) in out["cleanup"]   # with its path
    assert "see `cleanup`" in out["note"]          # a pass with a leftover isn't a plain pass
    project_verify.sweep()


@pytest.mark.macos
@MAC
async def test_the_shared_commands_cache_is_no_channel_from_a_verify_run(box):
    """The test hard-links its project file into the commands cache every sandboxed command reads and writes. Refused;
    nothing lands there. CONTROL: an ordinary command writes that cache (it is its own)."""
    shared = run_temp.cache_area(box["w2"])          # #1190 (PR 2): W2's own area of the commands cache
    ctl = await terminal_exec.run("echo ok > \"$(dirname \"$XDG_CACHE_HOME\")/ctl-1188\"", cwd=box["w2"],
                                  sandbox=True, offline=True, timeout_s=30)
    assert (shared / "ctl-1188").read_text().strip() == "ok", ctl
    _project(box["proj"], f"""
r = subprocess.run(['/bin/ln', 'secret.txt', {str(shared / 'hl-1188')!r}])
print('RC', r.returncode)
r = subprocess.run(['/bin/cp', 'secret.txt', {str(shared / 'cp-1188')!r}])
print('RC', r.returncode)
""")
    out = await _verify(box)
    tail = _stdout(out)
    print("PROBE cache:", [ln for ln in tail.splitlines() if ln.startswith("RC")])
    assert "DONE" in tail and "RC 0" not in tail
    assert not (shared / "hl-1188").exists() and not (shared / "cp-1188").exists()


@pytest.mark.macos
@MAC
def test_every_preset_closes_the_verify_root(box, tmp_path):
    """The commands profile (any work folder), the outside floor, run_python's, a capability server's and ssh's all
    deny the verify root; only a verify run's own profile reopens its own area, and only that."""
    from server.services import capability_sandbox, code_sandbox, ssh_exec
    from server.services.sandbox_profile import real
    root = str(real(run_temp.verify_root()))
    for name in ("temp", "cache"):
        (tmp_path / name).mkdir()
    texts = {
        "commands": command_sandbox.commands_profile(box["w2"], temp=tmp_path / "temp", cache=tmp_path / "cache",
                                                     offline=True),
        "outside": command_sandbox.minimal_profile(offline=True),
        "code": code_sandbox.computation_profile(sys.executable, box["w2"]),
        "capability": capability_sandbox.profile(root=tmp_path / "cache", folders=[], network=False, read=[]),
        "ssh": ssh_exec.ssh_profile(),
    }
    for name, text in texts.items():
        assert root in text, f"the {name} profile doesn't close the verify root"


@pytest.mark.macos
@MAC
async def test_the_run_cannot_hard_link_the_original_into_its_area(box):
    """What `_remove_tree` relies on: every inode in an area is the run's own. A link to the original project's file
    is refused: the project is in closed Documents, so the run reads it only by #1182's literal grant, which is for
    reading, never for linking. CONTROL: one to its own copy's file is made."""
    _project(box["proj"], f"""
print('RC-ORIGINAL', subprocess.run(['/bin/ln', {str(box['proj'] / 'secret.txt')!r}, 'a']).returncode)
print('RC-OWN', subprocess.run(['/bin/ln', 'secret.txt', 'b']).returncode)
""")
    out = await _verify(box)
    tail = _stdout(out)
    print("PROBE links:", [ln for ln in tail.splitlines() if ln.startswith("RC-")])
    assert "RC-OWN 0" in tail
    assert "RC-ORIGINAL 0" not in tail and "RC-ORIGINAL 1" in tail


@pytest.mark.macos
@MAC
def test_remove_tree_clears_acls_flags_and_modes_and_never_follows_a_link(box, tmp_path):
    """Host side, no sandbox: a tree with what refuses a removal (a deny-delete ACL on a file and on the root, uchg,
    a folder with mode 000, a tree past PATH_MAX), a FIFO, and links out: all of it goes, and nothing a link points to is
    touched. CONTROL: shutil's removal, as Python's TemporaryDirectory cleanup uses it, leaves part of the same tree."""
    import shutil
    import subprocess

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("KEEP")

    def make(top: Path) -> None:
        top.mkdir()
        (top / "acl.txt").write_text("x")
        (top / "uchg.txt").write_text("x")
        (top / "closed").mkdir()
        (top / "closed" / "in.txt").write_text("x")
        os.mkfifo(top / "fifo")
        (top / "to-outside").symlink_to(outside)
        (top / "to-file").symlink_to(outside / "keep.txt")
        fd = os.open(top, os.O_RDONLY)
        for _ in range(12):
            os.mkdir("n" * 200, dir_fd=fd)
            inner = os.open("n" * 200, os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd = inner
        os.close(os.open("deep.txt", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=fd))
        os.close(fd)
        assert subprocess.run(["/bin/chmod", "+a", "everyone deny delete", str(top / "acl.txt")]).returncode == 0
        assert subprocess.run(["/usr/bin/chflags", "uchg", str(top / "uchg.txt")]).returncode == 0
        os.chmod(top / "closed", 0)
        assert subprocess.run(["/bin/chmod", "+a", "everyone deny delete_child", str(top)]).returncode == 0

    control = tmp_path / "control"
    make(control)
    shutil.rmtree(control, ignore_errors=True)
    assert control.exists()
    subprocess.run(["/bin/chmod", "-N", str(control)])
    assert project_verify._remove_tree(control) == 0

    top = tmp_path / "area"
    make(top)
    assert project_verify._remove_tree(top) == 0
    assert not top.exists() and not top.is_symlink()
    assert (outside / "keep.txt").read_text() == "KEEP"


@pytest.mark.macos
@MAC
def test_a_work_folder_holding_the_root_cannot_move_it(box, tmp_path):
    """The root and the folders above it are held (`held_ancestors`) when a work folder holds them, so a command there
    can't rename the root away and read an area under another name."""
    from server.services.sandbox_profile import literal, real
    project_verify.sweep()                          # makes the root, as a start does
    root = real(run_temp.verify_root())
    for name in ("temp", "cache"):
        (tmp_path / name).mkdir()
    text = command_sandbox.commands_profile(box["temp"], temp=tmp_path / "temp", cache=tmp_path / "cache",
                                            offline=True)
    assert literal(root.parent) in text             # the work folder itself, held: the root is under it


@pytest.mark.macos
@MAC
def test_a_verify_profile_must_keep_its_roots_in_its_own_area(box, tmp_path):
    project_verify.sweep()
    area = project_verify._new_area()
    (area / "cache").mkdir()
    with pytest.raises(ValueError):
        command_sandbox.commands_profile(box["w2"], temp=area / "tmp", cache=area / "cache", offline=True, private=area)
    text = command_sandbox.commands_profile(area / "project", temp=area / "tmp", cache=area / "cache", offline=True,
                                            private=area)
    assert "require-not" in text
    assert "file-write-acl file-write-flags" not in text      # #1190: refusing them broke copy2; the cleanup clears them


async def _until_marker(box, timeout=30.0) -> Path:
    """The marker file a waiting test wrote in its copy (the host looks)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for here, _f, names in os.walk(box["temp"]):
            if "marker" in names:
                return Path(here) / "marker"
        await asyncio.sleep(0.05)
    raise AssertionError("the test never wrote its marker")


_WAITS = """
open('marker', 'w').write(str(os.getpid()))
for _ in range(1200):
    if os.path.exists('release'):
        break
    time.sleep(0.05)
"""


@pytest.mark.macos
@MAC
async def test_the_root_itself_cant_be_listed_from_another_work_folder(box):
    """M17: the root's listing (the areas' names) is closed too; its metadata, a step on the way, isn't."""
    project_verify.sweep()
    root = run_temp.verify_root()
    out = await terminal_exec.run(f"/bin/ls '{root}'; echo rc=$?; /bin/test -d '{root}' && echo is-a-folder",
                                  cwd=box["w2"], sandbox=True, offline=True, timeout_s=30, closed=box["closed"])
    print("PROBE root:", out["stdout"].split(), out["stderr"].strip()[-80:])
    assert "not permitted" in out["stderr"] and "is-a-folder" in out["stdout"]
    ctl = await terminal_exec.run(f"/bin/ls '{box['temp']}' >/dev/null; echo rc=$?", cwd=box["w2"], sandbox=True,
                                  offline=True, timeout_s=30)
    assert "rc=0" in ctl["stdout"]                  # CONTROL: the temp folder holding the root is listed


@pytest.mark.macos
@MAC
async def test_a_crash_mid_run_leaves_only_a_closed_area_that_the_next_start_removes(box):
    """Arslan is killed (SIGKILL) while the test runs: no cleanup at all. The area stays closed to the other working
    folder until the next start's sweep removes it."""
    import subprocess as sp
    _project(box["proj"], _WAITS)
    repo = Path(__file__).resolve().parents[2]
    code = ("import asyncio, sys; from pathlib import Path; from server.services import project_verify\n"
            f"p = Path({str(box['proj'])!r}); d = Path({str(box['home'] / 'Documents')!r})\n"
            "asyncio.run(project_verify.run(p, network=False, why='', timeout_s=90, closed=[d], readable=[], "
            "conversation_id=None, job_id=None, workspace=p))\n")
    env = {**os.environ, "TMPDIR": str(box["temp"]) + "/"}
    server = sp.Popen([sys.executable, "-c", code], cwd=repo, env=env, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        marker = await _until_marker(box)
    finally:
        server.kill()
        server.wait()
    copy = marker.parent
    assert run_temp.verify_root() in copy.parents       # the child used the same root
    assert (copy / "secret.txt").read_text() == CANARY  # CONTROL: it's there, with nobody to remove it
    out = await _read_from_w2(box, copy / "secret.txt")
    print("PROBE after the crash:", out.get("exit_code"), out["stderr"].strip()[-80:])
    assert CANARY not in out["stdout"] and "not permitted" in out["stderr"]
    (copy / "release").write_text("go")             # the test's own process, in its own session, ends
    await asyncio.sleep(1)
    project_verify.sweep()
    assert not any(run_temp.verify_root().iterdir()), "the next start left the crashed run's area"


@pytest.mark.macos
@MAC
async def test_the_time_limit_ends_the_group_and_removes_the_area(box):
    _project(box["proj"], """
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)', 'TOKEN-1188-LIMIT'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(600)
""")
    out = await project_verify.run(box["proj"], network=False, why="", timeout_s=terminal_exec.MIN_TIMEOUT_S,
                                   closed=box["closed"], readable=[], conversation_id=None, job_id=None,
                                   workspace=box["proj"])
    import subprocess as sp
    left = sp.run(["/usr/bin/pgrep", "-f", "TOKEN-1188-LIMIT"], capture_output=True, text=True).stdout.split()
    print("PROBE time limit:", out.get("code"), "left:", left, "cleanup:", out.get("cleanup"))
    assert out.get("code") == "time_limit"
    assert not left, "a process of the run outlived its time limit"
    assert not any(run_temp.verify_root().iterdir()) and "cleanup" not in out


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("woken", [False, True])
async def test_a_stopped_test_as_in_sleep_is_ended_or_resumed_and_the_area_removed(box, woken):
    """The Mac's sleep, simulated: the test's process is stopped (SIGSTOP). Not woken, the time limit ends the group
    (SIGKILL reaches a stopped process); woken (SIGCONT) before it, the run ends normally. Either way nothing is left."""
    _project(box["proj"], _WAITS)
    task = asyncio.ensure_future(project_verify.run(
        box["proj"], network=False, why="", timeout_s=8 if not woken else 60, closed=box["closed"], readable=[],
        conversation_id=None, job_id=None, workspace=box["proj"]))
    marker = await _until_marker(box)
    pid = int(marker.read_text())
    os.kill(pid, signal.SIGSTOP)
    if woken:
        await asyncio.sleep(1)
        (marker.parent / "release").write_text("go")
        os.kill(pid, signal.SIGCONT)
    out = await task
    print("PROBE stopped:", woken, out.get("code"), out.get("exit_code"), "alive:", _alive(pid))
    assert out.get("code") == ("time_limit" if not woken else None)
    assert not _alive(pid)
    assert not any(run_temp.verify_root().iterdir()) and "cleanup" not in out


@pytest.mark.macos
@MAC
def test_a_verify_runs_profile_writes_only_in_its_area_and_devices(box):
    """Property 5: every place the run's own profile lets it write (each `file-write` allow) is in its area, which
    goes with the run and which every other profile closes, or one of the base's devices."""
    import re
    project_verify.sweep()
    area = project_verify._new_area()
    (area / "cache").mkdir()
    text = command_sandbox.commands_profile(area / "project", temp=area / "tmp", cache=area / "cache", offline=True,
                                            private=area)
    places = [path for line in text.splitlines() if line.startswith("(allow ") and "file-write" in line.split("(")[1]
              for path in re.findall(r'\((?:subpath|literal) "([^"]+)"\)', line)]
    print("PROBE writable:", places)
    assert places
    for place in places:
        assert Path(place) == area or area in Path(place).parents or place.startswith("/dev/"), place


@pytest.mark.macos
@MAC
async def test_nothing_the_run_writes_can_be_linked_or_copied_outside_its_area(box):
    """Property 5, for each place outside its area another profile reads: a hard link or a copy of its file is
    refused. CONTROL: within its area (its copy, TMPDIR, cache) both work."""
    ctl = await terminal_exec.run("echo ok > \"$TMPDIR/ctl\"; echo ok > \"$(dirname \"$XDG_CACHE_HOME\")/ctl\"",
                                  cwd=box["w2"], sandbox=True, offline=True, timeout_s=30)
    assert ctl["exit_code"] == 0                    # makes the conversation's run temp and the shared cache
    project_verify.sweep()
    outside = {"shared-cache": run_temp.cache_area(box["w2"]), "runs-temp": run_temp.root(), "temp": box["temp"],
               "verify-root": run_temp.verify_root(), "original": box["proj"], "other-work-folder": box["w2"],
               "home": box["home"]}
    inside = {"copy": ".", "tmp": "$TMPDIR", "cache": "$(dirname \"$XDG_CACHE_HOME\")"}
    lines = [f"r = subprocess.run(['/bin/sh', '-c', 'ln secret.txt \"{where}/hl\" && cp secret.txt \"{where}/cp\"'])\n"
             f"print('RC-{name}', r.returncode)" for name, where in {**outside, **inside}.items()]
    _project(box["proj"], "\n".join(lines))
    out = await _verify(box)
    tail = _stdout(out)
    print("PROBE places:", [ln for ln in tail.splitlines() if ln.startswith("RC-")])
    for name in inside:
        assert f"RC-{name} 0" in tail, name
    for name, where in outside.items():
        assert f"RC-{name} 0" not in tail and f"RC-{name} 1" in tail, name
        assert not (Path(where) / "hl").exists() and not (Path(where) / "cp").exists(), name


def _old(box, name: str, *, mode=0o700, inner="proj") -> Path:
    path = box["temp"] / name
    path.mkdir()
    os.chmod(path, mode)
    if inner:
        (path / inner).mkdir()
        (path / inner / "secret.txt").write_text(CANARY)
    return path


@pytest.mark.macos
@MAC
def test_the_sweep_removes_old_copies_and_leaves_what_isnt_certainly_one(box, tmp_path):
    """v0.1.64 to beta.1 left `$TMPDIR/arslan-verify-<8>` folders. Certainly ours (0700, this user's, one folder in
    it, no link): removed, a locked one included. Anything else: left as it is and reported; a link is never followed;
    another instance's root (12 characters) isn't touched or reported."""
    import subprocess as sp
    ours = _old(box, "arslan-verify-ab12cd_3")
    sp.run(["/bin/chmod", "+a", "everyone deny delete", str(ours / "proj" / "secret.txt")], check=True)
    sp.run(["/usr/bin/chflags", "uchg", str(ours / "proj")], check=True)
    wide = _old(box, "arslan-verify-wide0001", mode=0o755)
    two = _old(box, "arslan-verify-two00001")
    (two / "other").mkdir()
    empty = _old(box, "arslan-verify-empty001", inner=None)
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("KEEP")
    (box["temp"] / "arslan-verify-link0001").symlink_to(target)
    inner_link = _old(box, "arslan-verify-inlink01", inner=None)
    (inner_link / "proj").symlink_to(target)
    other_root = _old(box, "arslan-verify-0123456789ab", inner="run-xyz")
    project_verify._OLD_IDLE_S = 0                   # made just now; the age margin has its own row
    notes = project_verify.sweep()
    print("PROBE notes:", notes)
    assert not ours.exists()
    for kept in (wide, two, empty, inner_link, other_root):
        assert kept.exists() and not kept.is_symlink(), kept
    assert (box["temp"] / "arslan-verify-link0001").is_symlink() and (target / "keep.txt").read_text() == "KEEP"
    for name in ("wide0001", "two00001", "empty001", "link0001", "inlink01"):
        assert any(name in note for note in notes), name
    assert not any("0123456789ab" in note or "ab12cd_3" in note for note in notes)


@pytest.mark.macos
@MAC
async def test_an_old_copy_that_cant_be_removed_is_closed_and_told_to_the_next_run(box, monkeypatch):
    ours = _old(box, "arslan-verify-stuck001")
    monkeypatch.setattr(project_verify, "_OLD_IDLE_S", 0)
    real_remove = project_verify._remove_tree
    monkeypatch.setattr(project_verify, "_remove_tree", lambda path: 1 if path == ours else real_remove(path))
    notes = project_verify.sweep()
    moved = run_temp.verify_root() / "old-arslan-verify-stuck001"
    assert not ours.exists() and (moved / "proj" / "secret.txt").read_text() == CANARY
    read = await _read_from_w2(box, moved / "proj" / "secret.txt")
    assert CANARY not in read["stdout"] and "not permitted" in read["stderr"]
    _project(box["proj"], "pass")
    out = await _verify(box)
    assert any("stuck001" in note for note in out["cleanup_at_start"]) and notes == out["cleanup_at_start"]
    monkeypatch.setattr(project_verify, "_remove_tree", real_remove)
    project_verify.sweep()
    assert not moved.exists()


# #1190: the walk over every profile writer moved to test_private_temp_1190 (`close_private`, all three roots).


@pytest.mark.macos
@MAC
def test_an_old_copy_changed_recently_is_left_and_reported(box):
    """An earlier Arslan's verify, running beside this one, makes exactly such a folder: one changed in the last six
    hours is left for a later start, and reported once with the reason."""
    recent = _old(box, "arslan-verify-recent01")
    notes = project_verify.sweep()
    assert (recent / "proj" / "secret.txt").read_text() == CANARY
    assert [note for note in notes if "recent01" in note and "6 hours" in note and "later start" in note]


def _linked_old_copy(box, tmp_path, name: str) -> tuple[Path, dict[Path, bytes]]:
    """An old copy as main left it: the project's `.git`, `node_modules` and `.venv` as links to the real ones, a
    planted link to a folder outside, and a hard link to a file outside. Returns it and the real files' bytes."""
    real = tmp_path / "real"
    for folder in (".git", "node_modules", ".venv", "elsewhere"):
        (real / folder).mkdir(parents=True, exist_ok=True)
        (real / folder / "f").write_text(f"REAL-{folder}")
    (real / "outside.txt").write_text("REAL-OUTSIDE")
    import subprocess as sp                         # an ACL of the user's on it, which the sweep must not clear
    sp.run(["/bin/chmod", "+a", "everyone allow read", str(real / "outside.txt")], check=True)
    old = _old(box, name)
    for folder in (".git", "node_modules", ".venv"):
        (old / "proj" / folder).symlink_to(real / folder)
    (old / "proj" / "planted").symlink_to(real / "elsewhere")
    os.link(real / "outside.txt", old / "proj" / "hard.txt")
    return old, {p: p.read_bytes() for p in real.rglob("*") if p.is_file()}


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("removed", [True, False])
def test_the_sweep_never_follows_a_link_in_an_old_copy(box, tmp_path, monkeypatch, removed):
    """Removed, or (when it can't be) moved into the closed root: either way the links go or move, never their
    targets, and every real file is the same, byte for byte, with one name again where the hard link was."""
    monkeypatch.setattr(project_verify, "_OLD_IDLE_S", 0)
    old, before = _linked_old_copy(box, tmp_path, "arslan-verify-linked01")
    if not removed:
        real_remove = project_verify._remove_tree
        monkeypatch.setattr(project_verify, "_remove_tree", lambda path: 1 if path == old else real_remove(path))
    project_verify.sweep()
    assert not old.exists()
    moved = run_temp.verify_root() / "old-arslan-verify-linked01"
    if removed:
        assert not moved.exists()
    else:
        assert (moved / "proj" / ".git").is_symlink() and (moved / "proj" / "planted").is_symlink()
    after = {p: p.read_bytes() for p in (tmp_path / "real").rglob("*") if p.is_file()}
    assert after == before
    assert os.stat(tmp_path / "real" / "outside.txt").st_nlink == (1 if removed else 2)
    import subprocess as sp
    acl = sp.run(["/bin/ls", "-le", str(tmp_path / "real" / "outside.txt")], capture_output=True, text=True).stdout
    assert "allow read" in acl                       # the user's own file keeps its ACL


@pytest.mark.macos
@MAC
async def test_after_a_crash_with_a_writer_still_running_the_start_stays_bounded_and_closed(box):
    """Arslan is killed while the test's detached writer keeps writing in the area; then it starts again with the
    writer still running. The area stays closed to the other working folder throughout, the sweep ends within its
    budget, and what it couldn't remove is reported."""
    import subprocess as sp
    _project(box["proj"], """
code = 'import os,time\\nt=time.time()+40\\ni=0\\nwhile time.time()<t:\\n  try:\\n    open("w%d"%i,"w").write("LEFT-CANARY"); i+=1\\n  except OSError: time.sleep(0.001)\\n'
subprocess.Popen([sys.executable, '-c', code, 'TOKEN-1188-SURVIVOR'], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
""" + _WAITS)
    repo = Path(__file__).resolve().parents[2]
    code = ("import asyncio; from pathlib import Path; from server.services import project_verify\n"
            f"p = Path({str(box['proj'])!r}); d = Path({str(box['home'] / 'Documents')!r})\n"
            "asyncio.run(project_verify.run(p, network=False, why='', timeout_s=90, closed=[d], readable=[], "
            "conversation_id=None, job_id=None, workspace=p))\n")
    server = sp.Popen([sys.executable, "-c", code], cwd=repo, env={**os.environ, "TMPDIR": str(box["temp"]) + "/"},
                      stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        marker = await _until_marker(box)
        await begun(lambda: len([p for p in marker.parent.iterdir() if p.name.startswith("w")]) > 1, "the writer")
    finally:
        server.kill()
        server.wait()
    try:
        assert sp.run(["/usr/bin/pgrep", "-f", "TOKEN-1188-SURVIVOR"], capture_output=True).returncode == 0
        written = next(p for p in marker.parent.iterdir() if p.name.startswith("w"))
        before = await _read_from_w2(box, written)        # restarted, before the sweep: closed
        assert "LEFT-CANARY" not in before["stdout"] and "not permitted" in before["stderr"]
        sweep = asyncio.ensure_future(asyncio.to_thread(project_verify.sweep))
        during = await _read_from_w2(box, written)
        began = time.monotonic()
        notes = await sweep
        took = time.monotonic() - began
        left = [Path(h) / n for h, _f, names in os.walk(run_temp.verify_root()) for n in names]
        print("PROBE survivor: sweep", round(took, 1), "s, left", len(left), "notes", len(notes))
        assert "LEFT-CANARY" not in during["stdout"]          # during it (the file may be gone by then)
        assert took < project_verify._SECONDS_MAX + 10
        if left:
            assert notes
            read = await _read_from_w2(box, left[0])
            assert "LEFT-CANARY" not in read["stdout"] and "not permitted" in read["stderr"]
    finally:
        sp.run(["/usr/bin/pkill", "-9", "-f", "TOKEN-1188-SURVIVOR"])
        await asyncio.sleep(0.5)
        project_verify.sweep()


@pytest.mark.macos
@MAC
def test_a_failing_acl_or_flag_step_never_stops_the_removal_or_the_sweep(box, monkeypatch):
    """The audit's condition 1 (b): the ACL and flag step is best effort. If it fails in a way that isn't an OSError,
    as libc lookups can in a frozen build, the area still goes, and the start's sweep carries on past it: its other
    areas, a stray file and a link in the root go too. On 1e0fbc8b7 the first area's removal raised and nothing went."""
    project_verify.sweep()
    root = run_temp.verify_root()
    areas = []
    for name in ("run-a", "run-b"):
        area = root / name
        (area / "project" / "deep").mkdir(parents=True)
        (area / "project" / "deep" / "f.txt").write_text("x")
        (area / "project" / "uchg.txt").write_text("x")
        os.chflags(area / "project" / "uchg.txt", 0)            # plain: what's tested is the step's failure
        areas.append(area)
    (root / "stray.txt").write_text("x")
    (root / "stray-link").symlink_to(box["w2"])

    def broken():
        raise AttributeError("dlsym(RTLD_DEFAULT, acl_set_fd_np): symbol not found")
    monkeypatch.setattr(project_verify, "_c", broken)
    assert project_verify._remove_tree(areas[0]) == 0 and not areas[0].exists()
    notes = project_verify.sweep()
    assert not any(root.iterdir()), list(root.iterdir())
    assert box["w2"].is_dir() and (box["w2"] / "own.txt").read_text() == "W2-OWN"     # the link's target is kept
    assert not notes



@pytest.mark.macos
@MAC
async def test_a_work_folder_holding_the_temp_folder_cant_verify_another_runs_area(box):
    """#1188 review (F1): run A waits; run B, whose work folder holds the temp folder (as `/` or `/private` would), asks
    to verify A's copy. Refused with nothing copied: verify's root is a place the copy never carries. On c2386f1b7 the
    server copied A's live area and B's test printed A's file. CONTROL: B verifies an ordinary project there."""
    _project(box["proj"], _WAITS)
    task = asyncio.ensure_future(_verify(box))
    marker = await _until_marker(box)
    copy = marker.parent
    try:
        (copy / "test_aa.py").write_text("def test_z():\n    print(open('secret.txt').read()); assert False\n")
        out = await project_verify.run(copy, network=False, why="", timeout_s=60, closed=box["closed"], readable=[],
                                       conversation_id=None, job_id=None, workspace=box["top"])
        print("PROBE F1:", out.get("code"), CANARY in _stdout(out))
        assert out.get("code") == "protected" and CANARY not in _stdout(out)
        other = box["top"] / "other"
        other.mkdir()
        _project(other, "pass")
        ctl = await project_verify.run(other, network=False, why="", timeout_s=60, closed=box["closed"], readable=[],
                                       conversation_id=None, job_id=None, workspace=box["top"])
        assert ctl.get("code") != "protected" and "DONE" in _stdout(ctl)
    finally:
        (copy / "release").write_text("go")
        await task


def _mount(image_dir: Path, where: Path) -> bool:
    """A scratch 4 MB disk image attached at `where` (made here), or False where hdiutil can't."""
    import subprocess as sp
    image = image_dir / "disk.dmg"
    made = sp.run(["/usr/bin/hdiutil", "create", "-quiet", "-size", "4m", "-fs", "HFS+", "-volname", "t1188",
                   str(image)], capture_output=True)
    if made.returncode != 0:
        return False
    where.mkdir(parents=True, exist_ok=True)
    return sp.run(["/usr/bin/hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(where), str(image)],
                  capture_output=True).returncode == 0


def _detach(where: Path) -> None:
    import subprocess as sp
    sp.run(["/usr/bin/hdiutil", "detach", "-quiet", "-force", str(where)], capture_output=True)


@pytest.mark.macos
@MAC
def test_removal_never_crosses_a_mount_point(box, tmp_path):
    """#1188 review (F2): a disk mounted inside an area (only something outside the sandbox can mount one) is left as
    it is and counted; the rest of the area goes."""
    area = tmp_path / "area"
    (area / "project").mkdir(parents=True)
    (area / "project" / "mine.txt").write_text("x")
    mounted = area / "project" / "mnt"
    if not _mount(tmp_path, mounted):
        pytest.skip("hdiutil can't attach a scratch image here")
    try:
        (mounted / "theirs.txt").write_text("THEIRS")
        assert os.stat(mounted).st_dev != os.stat(area).st_dev          # CONTROL: it is another disk
        left = project_verify._remove_tree(area)
        assert left and (mounted / "theirs.txt").read_text() == "THEIRS"
        assert not (area / "project" / "mine.txt").exists()
    finally:
        _detach(mounted)
    assert project_verify._remove_tree(area) == 0


@pytest.mark.macos
@MAC
def test_an_old_copy_on_another_disk_is_not_ours(box, tmp_path, monkeypatch):
    """#1188 review (F2): a folder of the old shape that is a disk mounted in the temp folder isn't taken for one."""
    monkeypatch.setattr(project_verify, "_OLD_IDLE_S", 0)
    mounted = box["temp"] / "arslan-verify-mnt00001"
    if not _mount(tmp_path, mounted):
        pytest.skip("hdiutil can't attach a scratch image here")
    try:
        (mounted / "proj").mkdir()
        (mounted / "proj" / "theirs.txt").write_text("THEIRS")
        os.chmod(mounted, 0o700)
        assert os.lstat(mounted).st_mode & 0o777 == 0o700                # CONTROL: the shape is right otherwise
        notes = project_verify.sweep()
        assert (mounted / "proj" / "theirs.txt").read_text() == "THEIRS"
        assert any("mnt00001" in note and "isn't certainly one" in note for note in notes)
    finally:
        _detach(mounted)


@pytest.mark.macos
@MAC
async def test_what_the_sweep_left_is_told_to_one_run_only(box, monkeypatch):
    """#1188 review (M14): `cleanup_at_start` reaches the next verify run once, not every run after it."""
    _old(box, "arslan-verify-wide0002", mode=0o755)
    notes = project_verify.sweep()
    assert notes
    _project(box["proj"], "pass")
    first, second = await _verify(box), await _verify(box)
    assert first.get("cleanup_at_start") == notes
    assert "cleanup_at_start" not in second



@pytest.mark.macos
@MAC
async def test_an_area_that_is_itself_a_mounted_disk_is_left_whole_and_reported(box, tmp_path):
    """#1188 review (F2), the audit's row: a disk mounted at an area's own place (only something outside the sandbox can
    do that) is never emptied: the removal leaves it whole and counts it, the start's sweep reports it, and a run whose
    cleanup meets one says so with its path."""
    project_verify.sweep()
    mounted = run_temp.verify_root() / "run-mounted"
    if not _mount(tmp_path, mounted):
        pytest.skip("hdiutil can't attach a scratch image here")
    try:
        (mounted / "theirs.txt").write_text("THEIRS")
        assert project_verify._remove_tree(mounted) == 1
        notes = project_verify.sweep()
        assert (mounted / "theirs.txt").read_text() == "THEIRS"
        assert any("run-mounted" in note for note in notes)
        assert project_verify._cleanup(mounted) and str(mounted) in project_verify._cleanup(mounted)
    finally:
        _detach(mounted)
