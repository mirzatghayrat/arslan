"""#1177 review round 1: the max review's probes, kept as tests (real seatbelt, a scratch home folder and data folder;
the real ones are never opened). A: the run's profile reopens the project by its pinned path, never resolving a link
put there (P5, P5b). B: a closed FILE stops the copy, whatever spelling led there (P3, P3b, PC2). C: the user's closed
folders close the copy too (P4). D: `discover` never waits on a FIFO (P7). P6: a sandboxed command can't link or clone a
closed file into the work folder. P8: a real project still runs."""
from __future__ import annotations

import asyncio
import errno
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from server.services import command_sandbox, project_verify, sandbox_profile, terminal_exec, workspace_paths

VENV = Path(sys.prefix)




@pytest.fixture
def home(tmp_path, monkeypatch):
    home = (tmp_path / "h").resolve()
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_test").write_text("SSH-CANARY")
    (home / ".arslan").mkdir()
    (home / ".arslan" / "secret_key").write_text("DOTARSLAN-CANARY")
    data = tmp_path / "data"
    data.mkdir()
    (data / "arslan-db").write_text("DATA-CANARY")
    (home / ".docker").mkdir()
    (home / ".docker" / "config.json").write_text('{"auths": {"r.example": {"auth": "DOCKER-CANARY"}}}')
    (home / ".codex").mkdir()
    (home / ".codex" / "auth.json").write_text('{"token": "CODEX-CANARY"}')
    (home / "Library" / "Messages").mkdir(parents=True)
    (home / "Library" / "Messages" / "chat.db").write_text("MESSAGES-CANARY")
    (home / "Documents" / "proj").mkdir(parents=True)
    (home / "Documents" / "secret.txt").write_text("DOCS-CANARY")
    (home / "Documents" / "proj" / "notes.txt").write_text("DOCS-PROJ-CANARY")
    (home / "Documents" / "proj" / "Makefile").write_text("test:\n\t@true\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    (home / "W").mkdir()
    return home


def _printer(where: Path, *, reads: list[str]) -> Path:
    """A pytest project whose one test fails with the text of each path in `reads` it can read (relative to its cwd,
    or absolute), so the run's stdout_tail carries whatever it read."""
    where.mkdir(parents=True, exist_ok=True)
    (where / "test_x.py").write_text(
        "import os\n"
        f"READS = {reads!r}\n"
        "def test_x():\n"
        "    out = []\n"
        "    for p in READS:\n"
        "        try:\n"
        "            if os.path.isdir(p):\n"
        "                for here, dirs, files in os.walk(p):\n"
        "                    for f in files:\n"
        "                        try:\n"
        "                            out.append(open(os.path.join(here, f)).read())\n"
        "                        except Exception as e:\n"
        "                            out.append('ERR ' + type(e).__name__)\n"
        "            else:\n"
        "                out.append(open(p).read())\n"
        "        except Exception as e:\n"
        "            out.append('ERR ' + p + ' ' + type(e).__name__)\n"
        "    assert False, 'READ ' + ' | '.join(out)\n")
    if not (where / ".venv").exists() and not (where / ".venv").is_symlink():
        (where / ".venv").symlink_to(VENV)
    return where


async def _verify(folder: Path, *, closed=(), readable=()) -> dict:
    return await project_verify.run(folder, network=False, why="", timeout_s=60, closed=list(closed),
                                    readable=list(readable), conversation_id=None, job_id=None)


def _profile(tmp_path: Path, work: Path, closed=()) -> Path:
    for name in ("temp", "cache"):
        (tmp_path / name).mkdir(exist_ok=True)
    text = command_sandbox.commands_profile(work, temp=tmp_path / "temp", offline=True, cache=tmp_path / "cache",
                                            closed=list(closed))
    prof = tmp_path / "p.sb"
    prof.write_text(text)
    return prof


def _boxed(prof: Path, argv: list[str], cwd: Path, home: Path, timeout=30) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(prof), *argv], cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})


def _say(*a):
    print("PROBE", *a, flush=True)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("spelling", [".docker", ".DOCKER", ".Docker", ".CODEX"])
async def test_p3_case_variant_of_a_folder_holding_a_closed_file(home, tmp_path, spelling):
    """The work folder is the home folder. `.docker` holds `config.json` (closed: user_secrets) and an attacker's test
    that prints it. verify `.DOCKER`: the executor resolves it (realpath keeps the case), `_overlaps_protected` judges
    by path, the copy judges files by nothing."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    folder_name = ".codex" if "codex" in spelling.lower() else ".docker"
    secret = "auth.json" if folder_name == ".codex" else "config.json"
    _printer(home / folder_name, reads=[secret])
    prof = _profile(tmp_path, home)
    direct = _boxed(prof, ["/bin/cat", str(home / folder_name / secret)], home, home)
    _say("P3 CONTROL direct read in the sandbox:", direct.returncode, direct.stderr.strip()[-120:])
    assert direct.returncode != 0
    try:
        folder = workspace_paths.resolve_in_workspace(spelling, home)
    except Exception as exc:          # noqa: BLE001
        _say("P3", spelling, "refused by resolve:", type(exc).__name__, exc)
        return
    _say("P3", spelling, "resolved to", folder, "overlaps_protected:", project_verify._overlaps_protected(folder))
    out = await _verify(folder)
    tail = (out.get("stdout_tail") or "")
    _say("P3", spelling, out.get("code"), out.get("exit_code"), repr(tail[-300:]))
    if spelling == folder_name:
        assert out.get("code") == "protected"
    else:
        assert "CANARY" not in tail, "LEAK: " + tail[-200:]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_p3b_firmlink_spelling_of_a_folder_holding_a_closed_file(home, tmp_path):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    _printer(home / ".docker", reads=["config.json"])
    firm = Path(f"/System/Volumes/Data{home}") / ".docker"
    if not firm.exists():
        pytest.skip("no data-volume spelling")
    _say("P3b overlaps_protected(firmlink):", project_verify._overlaps_protected(firm))
    out = await _verify(firm)
    tail = (out.get("stdout_tail") or "")
    _say("P3b", out.get("code"), out.get("exit_code"), repr(tail[-300:]))
    assert "CANARY" not in tail, "LEAK: " + tail[-200:]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("how", ["firmlink", "case"])
async def test_p3c_identity_catches_a_closed_FOLDER_spelt_another_way(home, tmp_path, how):
    """CONTROL for the PR's identity checks: the same spellings for a project inside, or holding, ~/.ssh are refused."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    _printer(home / ".ssh" / "proj", reads=["../id_test"])
    inside = (Path(f"/System/Volumes/Data{home}") / ".ssh" / "proj" if how == "firmlink" else home / ".SSH" / "proj")
    out = await _verify(inside)
    _say("P3c inside", how, out.get("code"), out.get("executed"))
    assert out.get("code") == "protected"
    holder = home / "W" / "holder"
    _printer(holder, reads=["inner/id_test"])
    (holder / "inner").mkdir()
    (holder / "inner" / "id_test").write_text("not a secret")
    out = await _verify(Path(f"/System/Volumes/Data{holder}") if how == "firmlink" else holder)
    _say("P3c CONTROL holder", how, out.get("code"), out.get("exit_code"))
    assert out.get("code") != "protected"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("target", ["Documents", "Documents/proj"])
async def test_p4_executor_then_run_resolve_again(home, tmp_path, monkeypatch, target):
    """default_read off: Documents is closed. The executor resolved `race` (a folder in W, contained); then, before run's
    `real(folder)`, `race` is a link to a closed folder of the user's (here at that one call, by a seam). The copy is of
    that folder, in the server's temp, which a sandboxed process can read."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    work = home / "W"
    race = _printer(work / "race", reads=["."])
    folder = workspace_paths.resolve_in_workspace("race", work)
    closed = workspace_paths.green_roots()
    assert any(p.name == "Documents" for p in closed)
    real_real = sandbox_profile.real
    done = []

    def real(path):
        if not done and str(path) == str(folder):
            done.append(1)
            os.rename(race, work / "race.aside")
            os.symlink(home / target, race)
            try:
                return real_real(path)
            finally:
                os.unlink(race)
                os.rename(work / "race.aside", race)
        return real_real(path)
    monkeypatch.setattr(sandbox_profile, "real", real)
    prof = _profile(tmp_path, work, closed=closed)
    seen = []
    real_run = terminal_exec.run

    async def run(command, *, cwd, **kw):
        listing = sorted(os.listdir(cwd))
        peek = _boxed(prof, ["/bin/sh", "-c", f"cat {cwd}/*.txt"], work, home)
        seen.append((str(cwd), listing, peek.returncode, peek.stdout.strip()[:120]))
        return await real_run(command, cwd=cwd, **kw)
    monkeypatch.setattr(terminal_exec, "run", run)
    out = await _verify(folder, closed=closed)
    _say("P4", target, out.get("code"), out.get("exit_code"), "seen:", seen)
    assert not any("CANARY" in s[3] for s in seen), "LEAK through the copy in the server's temp: " + repr(seen)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("target", ["Library/Messages", "Documents", ".ssh"])
async def test_p5_readable_folder_resolved_when_the_profile_is_built(home, tmp_path, monkeypatch, target):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    work = home / "W"
    reads = {"Library/Messages": str(home / "Library" / "Messages" / "chat.db"),
             "Documents": str(home / "Documents" / "secret.txt"), ".ssh": str(home / ".ssh" / "id_test")}[target]
    race = _printer(work / "race", reads=[reads])
    closed = workspace_paths.green_roots() if target == "Documents" else []
    real_run = terminal_exec.run
    swapped = []

    async def run(command, *, cwd, **kw):
        os.rename(race, work / "race.aside")
        os.symlink(home / target, race)
        swapped.append(1)
        return await real_run(command, cwd=cwd, **kw)
    monkeypatch.setattr(terminal_exec, "run", run)
    out = await _verify(race, closed=closed)
    tail = out.get("stdout_tail") or ""
    _say("P5", target, out.get("code"), out.get("exit_code"), repr(tail[-260:]))
    # CONTROL: the same project, no swap: the read is refused
    os.unlink(race)
    os.rename(work / "race.aside", race)
    monkeypatch.setattr(terminal_exec, "run", real_run)
    ctl = await _verify(race, closed=closed)
    _say("P5 CONTROL", target, ctl.get("code"), ctl.get("exit_code"), repr((ctl.get("stdout_tail") or "")[-160:]))
    assert "CANARY" not in (ctl.get("stdout_tail") or "")
    assert "CANARY" not in tail, "LEAK: " + tail[-200:]


_WATCHER = r"""
import os, sys, time
proj, tmp, link_to, seconds = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
work = os.path.dirname(proj)
before = set(n for n in os.listdir(tmp) if n.startswith("arslan-verify-"))
end = time.time() + seconds
while time.time() < end:
    now = set(n for n in os.listdir(tmp) if n.startswith("arslan-verify-"))
    if now - before:
        os.rename(proj, os.path.join(work, "race.aside"))
        os.symlink(link_to, proj)
        print("swapped after seeing", sorted(now - before), flush=True)
        break
    time.sleep(0.0005)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("target", ["Library/Messages"])
async def test_p5b_real_watcher_no_seam(home, tmp_path, target):
    """No seam: a sandboxed process in W watches the server's temp folder for verify's copy and then puts a link at the
    project's name, once. The run's profile is built after the copy, from `readable=[folder]`."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    work = home / "W"
    race = _printer(work / "race", reads=[str(home / "Library" / "Messages" / "chat.db")])
    for i in range(300):
        (race / f"f{i:04d}.bin").write_bytes(b"\0" * 8192)
    prof = _profile(tmp_path, work)
    tmp = str(sandbox_profile.real(Path(tempfile.gettempdir())))
    w = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(prof), sys.executable, "-I", "-c", _WATCHER, str(race),
                          tmp, str(home / target), "30"], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    try:
        await asyncio.sleep(0.5)
        out = await _verify(race)
    finally:
        try:
            so, se = w.communicate(timeout=40)
        except subprocess.TimeoutExpired:
            w.terminate()
            so, se = w.communicate(timeout=10)
    tail = out.get("stdout_tail") or ""
    _say("P5b watcher:", so.strip(), se.strip()[-200:])
    _say("P5b", out.get("code"), out.get("exit_code"), repr(tail[-260:]))
    assert "CANARY" not in tail, "LEAK: " + tail[-200:]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_p6_sandbox_links_clones_and_temp(home, tmp_path):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    work = home / "W"
    prof = _profile(tmp_path, work, closed=workspace_paths.green_roots())
    results = {}
    for label, src in (("ssh", home / ".ssh" / "id_test"), ("docker-file", home / ".docker" / "config.json"),
                       ("messages", home / "Library" / "Messages" / "chat.db"),
                       ("documents", home / "Documents" / "secret.txt"), ("dot-arslan", home / ".arslan" / "secret_key")):
        hl = _boxed(prof, ["/bin/ln", str(src), str(work / f"hl-{label}")], work, home)
        cl = _boxed(prof, ["/bin/cp", "-c", str(src), str(work / f"cl-{label}")], work, home)
        py = _boxed(prof, [sys.executable, "-I", "-c", f"import os; os.link({str(src)!r}, {str(work / ('pl-' + label))!r})"],
                    work, home)
        results[label] = (hl.returncode, hl.stderr.strip()[-70:], cl.returncode, py.returncode)
    _say("P6 links", results)
    tmp = sandbox_profile.real(Path(tempfile.gettempdir()))
    probe = Path(tempfile.mkdtemp(prefix="arslan-verify-", dir=tmp))
    try:
        (probe / "copy").mkdir()
        (probe / "copy" / "f.txt").write_text("COPY-IN-SERVER-TEMP")
        rd = _boxed(prof, ["/bin/sh", "-c", f"ls {tmp} | grep -c arslan-verify-; cat {probe}/copy/f.txt"], work, home)
        wr = _boxed(prof, ["/bin/sh", "-c", f"echo x > {probe}/copy/planted; ln -s / {probe}/copy/l"], work, home)
        _say("P6 server temp read:", rd.returncode, rd.stdout.strip(), rd.stderr.strip()[-80:])
        _say("P6 server temp write:", wr.returncode, wr.stderr.strip()[-120:], sorted(os.listdir(probe / "copy")))
    finally:
        import shutil
        shutil.rmtree(probe, ignore_errors=True)
    assert all(r[0] != 0 and r[2] != 0 and r[3] != 0 for r in results.values()), results


def test_p7_discover_fifo_swap_blocks(home, tmp_path, monkeypatch):
    proj = home / "W" / "p"
    proj.mkdir()
    (proj / "package.json").write_text('{"scripts": {"test": "x"}}')
    real_is_file = Path.is_file
    swapped = []

    def is_file(self):
        got = real_is_file(self)
        if self.name == "package.json" and got and not swapped:
            swapped.append(1)
            self.unlink()
            os.mkfifo(self)
        return got
    monkeypatch.setattr(Path, "is_file", is_file)
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("plan", project_verify.discover(proj)), daemon=True)
    t.start()
    t.join(3)
    blocked = t.is_alive()
    _say("P7 discover blocked on a FIFO:", blocked, box)
    if blocked:                       # release it
        fd = os.open(proj / "package.json", os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        t.join(3)
    assert not blocked


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_p8_real_pytest_project_runs(home, tmp_path):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    proj = home / "W" / "real"
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg" / "__init__.py").write_text("")
    (proj / "pkg" / "mod.py").write_text("def f():\n    return 41 + 1\n")
    (proj / "tests").mkdir()
    (proj / "tests" / "test_mod.py").write_text(
        "import os, stat\nfrom pkg.mod import f\n"
        "def test_f():\n    assert f() == 42\n"
        "def test_link():\n    assert open('alias.txt').read() == 'DATA'\n"
        "def test_exec():\n    assert os.stat('run.sh').st_mode & stat.S_IXUSR\n"
        "def test_venv_linked():\n    assert os.path.islink('.venv')\n")
    (proj / "conftest.py").write_text("import sys, os\nsys.path.insert(0, os.getcwd())\n")
    (proj / "data.txt").write_text("DATA")
    (proj / "alias.txt").symlink_to("data.txt")
    (proj / "run.sh").write_text("#!/bin/sh\n")
    (proj / "run.sh").chmod(0o755)
    (proj / ".venv").symlink_to(VENV)
    out = await _verify(proj)
    _say("P8", out.get("ok"), out.get("code"), out.get("exit_code"), repr((out.get("stdout_tail") or "")[-200:]))
    assert out.get("ok") is True


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("to_name", [".docker", ".codex"])
async def test_pc2_swap_to_a_folder_holding_a_closed_file(home, tmp_path, monkeypatch, to_name):
    """The #1172 swap race, but the swap target is a folder holding a closed FILE (not a closed folder). The project's
    `data` is swapped to a link at ~/.docker (or ~/.codex) between the walk's listing and its opens. copy_project
    doesn't refuse the file, so the run reads it."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    proj = _printer(home / "W" / "race", reads=["data"])
    (proj / "data").mkdir()
    (proj / "data" / "ordinary.txt").write_text("ordinary")
    real_names = project_verify._names
    swapped = []

    def names(fd):
        got = real_names(fd)
        if "data" in got and not swapped:
            swapped.append(1)
            os.rename(proj / "data", home / "W" / "data-aside")
            os.symlink(home / to_name, proj / "data")
        return got
    monkeypatch.setattr(project_verify, "_names", names)
    out = await _verify(proj)
    tail = (out.get("stdout_tail") or "") + (out.get("stderr_tail") or "")
    _say("PC2", to_name, out.get("code"), out.get("exit_code"), repr(tail[-260:]))
    assert swapped
    assert "CANARY" not in tail, "LEAK: " + tail[-240:]


def test_pc1_a_closed_file_stops_the_copy(home, tmp_path):
    """B, unit: a folder that isn't closed itself but holds a closed file (~/.docker/config.json): the copy stops at the
    file (Reached), by identity, and never carries it."""
    with pytest.raises(project_verify.Reached):
        project_verify.copy_project(home / ".docker", tmp_path / "copy")
    assert not (tmp_path / "copy" / "config.json").exists()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="O_SEARCH is macOS-only")
def test_a_folder_above_that_can_be_passed_but_not_listed_is_still_judged(home, tmp_path):
    """The audit's P3-c: the folders above the project are opened for search only, so one that can be passed through
    but not listed (0o311) is judged, not read as "closed" (a wrong cause in the message)."""
    above = home / "W" / "nolist"
    proj = above / "proj"
    proj.mkdir(parents=True)
    above.chmod(0o311)
    try:
        fd = os.open(proj, os.O_RDONLY | os.O_DIRECTORY)
        try:
            assert project_verify._inside_closed(fd) is False
        finally:
            os.close(fd)
    finally:
        above.chmod(0o755)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("spelling", ["as it is", "another case"])
async def test_c_a_project_in_a_closed_folder_that_doesnt_hold_the_working_folder_is_refused(home, tmp_path, spelling):
    """C: default read off, ~/Documents closed. A project in it, reached from a working folder elsewhere (the executor
    resolved `race` while it was a link there), is refused before anything is copied: by path, and by identity when the
    path is spelt another way. CONTROL: with the working folder in Documents (reopened, 0.1.59) it runs."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    closed = workspace_paths.green_roots()
    proj = home / "Documents" / "proj"
    asked = proj if spelling == "as it is" else home / "DOCUMENTS" / "proj"
    out = await project_verify.run(asked, network=False, why="", timeout_s=60, closed=closed, readable=[],
                                   conversation_id=None, job_id=None, workspace=home / "W")
    assert out.get("code") == "protected" and "CANARY" not in (out.get("stdout_tail") or ""), out
    ctl = await project_verify.run(proj, network=False, why="", timeout_s=60, closed=closed, readable=[],
                                   conversation_id=None, job_id=None, workspace=proj)
    assert ctl.get("code") != "protected", ctl


async def test_p4_run_never_resolves_the_folder_again(home, tmp_path, monkeypatch):
    """P4: the executor resolved `race`; `run` took it as given. A link put at its name only for a second resolve
    (here, any `real` of it) changes nothing: the folder copied is the one at that path, never the link's target."""
    work = home / "W"
    race = _printer(work / "race", reads=["."])
    other = work / "other"
    other.mkdir()
    (other / "OTHER.txt").write_text("other")
    real_real = sandbox_profile.real

    def real(path):
        if str(path) == str(race):
            os.rename(race, work / "race.aside")
            os.symlink(other, race)
            try:
                return real_real(path)
            finally:
                os.unlink(race)
                os.rename(work / "race.aside", race)
        return real_real(path)
    monkeypatch.setattr(sandbox_profile, "real", real)
    monkeypatch.setattr(project_verify, "real", real, raising=False)
    listed = []

    async def run(command, *, cwd, **kw):
        listed.append(sorted(os.listdir(cwd)))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(terminal_exec, "run", run)
    await _verify(race)
    assert listed and all("OTHER.txt" not in names for names in listed), listed


async def test_d_discover_runs_off_the_event_loop(home, monkeypatch):
    """D: `discover` reads the project's files, so it runs in a worker thread, never on the server's event loop."""
    seen = []
    real = project_verify.discover

    def discover(folder):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(folder)
    monkeypatch.setattr(project_verify, "discover", discover)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    (home / "W" / "empty").mkdir()
    out = await _verify(home / "W" / "empty")
    assert out["code"] == "no_runner" and seen == [False]


async def test_the_checks_against_the_closed_list_run_off_the_event_loop(home, monkeypatch):
    """The closed list names each mounted disk's Trash, and each check looks at it: on the event loop, a stalled
    external disk would freeze the whole server, not only this run."""
    on_the_loop = set()
    for name in ("_overlaps_protected", "_inside_closed", "_holds_closed", "_pinned_folders", "copy_project"):
        def recorded(*args, _real=getattr(project_verify, name), _name=name, **kw):
            on_the_loop.add((_name, threading.current_thread() is threading.main_thread()))
            return _real(*args, **kw)
        monkeypatch.setattr(project_verify, name, recorded)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def ran(command, **kw):
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    from server.services import terminal_exec
    monkeypatch.setattr(terminal_exec, "run", ran)
    out = await _verify(_printer(home / "W" / "threads", reads=[]))
    assert "code" not in out, out
    assert on_the_loop == {(name, False) for name in ("_overlaps_protected", "_inside_closed", "_holds_closed",
                                                      "_pinned_folders", "copy_project")}


async def _run_with_seams(home, monkeypatch) -> dict:
    """verify of a small project, its command standing in (no seatbelt needed)."""
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def ran(command, **kw):
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", ran)
    return await _verify(_printer(home / "W" / "seams", reads=[]))


async def test_every_check_of_a_run_has_a_descriptor_of_its_own(home, monkeypatch):
    """Not only `_off_loop` itself: each of its callers in `run` goes through it."""
    from server.services import root_pin
    held, used = [], []
    real_open = root_pin.open_folder
    monkeypatch.setattr(root_pin, "open_folder", lambda text: held.append(real_open(text)) or held[-1])
    for name in ("_inside_closed", "_holds_closed", "copy_project"):
        def seen(*args, _real=getattr(project_verify, name), _name=name, **kw):
            used.append((_name, kw["root"] if _name == "copy_project" else args[0]))
            return _real(*args, **kw)
        monkeypatch.setattr(project_verify, name, seen)
    out = await _run_with_seams(home, monkeypatch)
    assert "code" not in out, out
    assert [name for name, _ in used] == ["_inside_closed", "_holds_closed", "_inside_closed", "copy_project"]
    assert held[0] not in {fd for _, fd in used}


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
async def test_no_descriptor_left_for_a_check_is_answered_never_raised(home, monkeypatch, nth):
    """The process has no file descriptor left when a check needs its own: nothing ran, and the result says so."""
    made, real = [], os.dup

    def dup(fd):
        made.append(fd)
        if len(made) == nth:
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
        return real(fd)
    monkeypatch.setattr(project_verify.os, "dup", dup)
    out = await _run_with_seams(home, monkeypatch)
    assert out["code"] == "copy_failed" and out["executed"] is False and len(made) >= nth, out


async def test_a_check_whose_thread_starts_after_the_stop_does_nothing(tmp_path, monkeypatch):
    """The stopped run has closed the duplicate by then, and its number may be another file's."""
    kept, worked = [], []

    async def late(run):
        kept.append(run)
        raise asyncio.CancelledError
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        monkeypatch.setattr(project_verify.asyncio, "to_thread", late)
        with pytest.raises(asyncio.CancelledError):
            await project_verify._off_loop(worked.append, fd)
        kept[0]()
        assert worked == []
    finally:
        os.close(fd)


async def test_a_stopped_check_never_uses_a_number_given_to_another_file(tmp_path):
    """#1373's max review, P3-2: the run is stopped while its check waits on a stalled disk, and closes the folder.
    The thread goes on with a descriptor of its own, so a file opened since, under the freed number, is left alone."""
    began, go, done = threading.Event(), threading.Event(), threading.Event()
    seen = {}

    def check(own):
        began.set()
        go.wait(10)
        seen["own"], seen["is the folder"] = own, os.path.samestat(os.fstat(own), os.stat(tmp_path))
        done.set()

    fd = os.open(tmp_path, os.O_RDONLY)
    call = asyncio.ensure_future(project_verify._off_loop(check, fd))
    assert await asyncio.to_thread(began.wait, 10)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    os.close(fd)
    other = os.open(tmp_path / "other", os.O_RDWR | os.O_CREAT)          # given the number just freed
    try:
        go.set()
        assert await asyncio.to_thread(done.wait, 10)
        assert other == fd and seen["is the folder"] and seen["own"] != other
        assert os.path.samestat(os.fstat(other), os.stat(tmp_path / "other"))
        for _ in range(200):                                             # the thread closes its own as it ends
            if _closed_fd(seen["own"]):
                break
            await asyncio.sleep(0.01)
        assert _closed_fd(seen["own"])
    finally:
        os.close(other)


async def test_a_check_stopped_before_its_thread_began_leaves_nothing_open(tmp_path, monkeypatch):
    """Nothing runs, and the duplicate made for the thread is closed; so is one whose check raises."""
    made = []
    real = os.dup
    monkeypatch.setattr(project_verify.os, "dup", lambda fd: made.append(real(fd)) or made[-1])

    async def never(work):
        raise asyncio.CancelledError
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        with monkeypatch.context() as m:
            m.setattr(project_verify.asyncio, "to_thread", never)
            with pytest.raises(asyncio.CancelledError):
                await project_verify._off_loop(lambda own: pytest.fail("ran"), fd)

        def fails(own):
            raise OSError("no")
        with pytest.raises(OSError, match="no"):
            await project_verify._off_loop(fails, fd)
        assert len(made) == 2 and all(_closed_fd(n) for n in made) and not _closed_fd(fd)
    finally:
        os.close(fd)


def _closed_fd(number: int) -> bool:
    try:
        os.fstat(number)
    except OSError:
        return True
    return False


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_pd2_a_static_link_to_the_trash_reads_nothing(home, tmp_path):
    """PD2 (with #1168 in): a project holding a plain link to ~/.Trash. The copy keeps it as a link, and the run's
    profile closes the Trash, so the run reads nothing through it."""
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    (home / ".Trash").mkdir()
    (home / ".Trash" / "deleted_secret.txt").write_text("TRASH-CANARY")
    proj = _printer(home / "W" / "race", reads=["t"])
    (proj / "t").symlink_to(home / ".Trash")
    out = await _verify(proj)
    assert "TRASH-CANARY" not in (out.get("stdout_tail") or ""), out


def test_pd3_the_trash_is_closed_by_path_and_by_identity(home):
    """PD3: `trash_paths()` is in `_closed()`, the one list: the Trash is refused by path, and held, by identity."""
    (home / ".Trash" / "proj").mkdir(parents=True)
    assert project_verify._overlaps_protected(home / ".Trash" / "proj")
    fd = os.open(home / ".Trash" / "proj", os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert project_verify._inside_closed(fd) is True
    finally:
        os.close(fd)
