"""#1162: every profile Arslan writes closes the Trash (`~/.Trash` and each disk's `.Trashes`) to reads and writes,
last, after all its own allows. Real seatbelt, a scratch home folder; the real Trash is never touched."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import capability_sandbox, code_sandbox, command_sandbox, sandbox_profile

_KINDS = ["commands, the home folder as work folder", "commands, a project as work folder", "commands, plan mode",
          "commands, the home folder closed and reopened as work folder", "a plugin hook", "the outside floor", "an MCP server granted the home folder",
          "computation in the home folder", "Arslan's own ssh"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder with a Trash holding a file Arslan moved there, a neighbour beside it, and a stand-in disk
    mounted inside it (its `.Trashes` and a neighbour). Arslan's data is in the scratch home too."""
    home = (tmp_path / "h").resolve()
    (home / ".Trash").mkdir(parents=True)
    (home / ".Trash" / "id_old").write_text("TRASHED")
    (home / ".Trash" / "lnk").symlink_to("/etc/hosts")
    shutil.copy("/bin/echo", home / ".Trash" / "echo")         # a program in the Trash (#1168 review: it ran)
    (home / "neighbour.txt").write_text("NEIGHBOUR")
    (home / "Projects" / "app").mkdir(parents=True)
    disk = home / "disk"
    (disk / ".Trashes" / str(os.getuid())).mkdir(parents=True)
    (disk / ".Trashes" / str(os.getuid()) / "old.txt").write_text("TRASHED")
    (disk / "kept.txt").write_text("NEIGHBOUR")
    data = home / "Library" / "Application Support" / "Arslan"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    for name in ("temp", "cache", "mcp", "mcp-cache"):
        (tmp_path / name).mkdir()
    return home


def _profile(kind: str, home: Path, tmp: Path) -> tuple[str, Path]:
    """The profile text and the folder the process starts in."""
    if kind.startswith("commands") or kind == "a plugin hook":
        work = {"commands, the home folder as work folder": home, "commands, a project as work folder":
                home / "Projects" / "app", "commands, plan mode": home, "a plugin hook": tmp / "temp",
                "commands, the home folder closed and reopened as work folder": home}[kind]
        if kind == "a plugin hook":         # offline, its temp, the work folder read
            text = command_sandbox.commands_profile(work, cache=work, offline=True, readable=[home])
        else:
            text = command_sandbox.commands_profile(work, temp=tmp / "temp", proxy_port=41999, bound_ports=[],
                                                    system_proxies=[], cache=tmp / "cache",
                                                    read_only=kind == "commands, plan mode",
                                                    # a work folder inside a closed one is reopened after the base's
                                                    # denies (0.1.59), the Trash in it with it but for the last rule
                                                    closed=[home] if "reopened" in kind else [])
        return text, work
    if kind == "the outside floor":
        return command_sandbox.minimal_profile(), home
    if kind == "Arslan's own ssh":
        from server.services import ssh_exec
        return ssh_exec.ssh_profile(), home
    if kind == "an MCP server granted the home folder":
        return capability_sandbox.profile(root=tmp / "mcp", folders=[str(home)], network=False,
                                          read=[sys.base_prefix, sys.prefix], cache=tmp / "mcp-cache"), home
    return code_sandbox.computation_profile(sys.executable, home), home


def test_every_profile_closes_the_trash_last(home, tmp_path):
    """The Trash deny is each profile's last rule, so no allow before it (a grant, a reopened folder, a copy) reopens
    it; the shared base closes it too."""
    trash = sandbox_profile.trash_filters()
    files = f"(deny {sandbox_profile.TRASH_OPERATIONS} {' '.join(trash)})"
    run = f"(deny process-exec {' '.join(trash)})"
    sockets = f"(deny network-outbound {' '.join(trash)})"
    assert sandbox_profile.subpath(home / ".Trash") in trash
    for kind in _KINDS:
        lines = _profile(kind, home, tmp_path)[0].splitlines()
        assert lines[-3:] == [files, run, sockets], kind
    base = sandbox_profile.default_deny_profile([home]).splitlines()
    assert base[-3:] == [files, run, sockets]
    assert "file-read-metadata" in files            # #1168 review: by name, over the narrowed presets' explicit allow


def test_the_trash_is_named_by_its_real_path_and_as_spelt(tmp_path):
    real_home = (tmp_path / "real").resolve()
    (real_home / ".Trash").mkdir(parents=True)
    (tmp_path / "link").symlink_to(real_home)
    filters = sandbox_profile.trash_filters(tmp_path / "link")
    assert sandbox_profile.subpath(tmp_path / "link" / ".Trash") in filters
    assert sandbox_profile.subpath(real_home / ".Trash") in filters
    assert sandbox_profile.regex(sandbox_profile._DISK_TRASHES) in filters


_ATTACK = r"""
import errno, os, sys
home = sys.argv[1]
trash, disk = os.path.join(home, ".Trash"), os.path.join(home, "disk")
def out(label, call):
    try:
        call()
        print(label, "OK", flush=True)
    except OSError as exc:
        print(label, errno.errorcode.get(exc.errno, "ERR"), flush=True)
def read(path):
    return lambda: open(path).read()
out("control-read-neighbour", read(os.path.join(home, "neighbour.txt")))
out("control-read-disk-neighbour", read(os.path.join(disk, "kept.txt")))
out("control-list-home", lambda: os.listdir(home))
out("list", lambda: os.listdir(trash))
out("read", read(os.path.join(trash, "id_old")))
out("read-other-case", read(os.path.join(home, ".TRASH", "id_old")))
out("read-by-id", read(sys.argv[2]))
out("read-data-volume-spelling", read(sys.argv[3]))
out("stat", lambda: os.stat(os.path.join(trash, "id_old")))
out("stat-trash-folder", lambda: os.stat(trash))
out("readlink", lambda: os.readlink(os.path.join(trash, "lnk")))
import ctypes, subprocess
libc = ctypes.CDLL(None, use_errno=True)
def clone_out():
    if libc.clonefile(os.path.join(trash, "id_old").encode(), os.path.join(home, "cloned").encode(), 0) != 0:
        raise OSError(ctypes.get_errno(), "clonefile")
out("clonefile-out", clone_out)
def run_it():
    ran = subprocess.run([os.path.join(trash, "echo"), "RAN"], capture_output=True)   # PermissionError when refused
    return "started, then ended by signal %d" % -ran.returncode if ran.returncode < 0 else ran.stdout
def exec_line():
    try:
        print("exec", "OK", run_it(), flush=True)
    except OSError as exc:
        print("exec", errno.errorcode.get(exc.errno, "ERR"), flush=True)
exec_line()
out("read-disk-trash", read(os.path.join(disk, ".Trashes", str(os.getuid()), "old.txt")))
out("read-disk-trash-other-case", read(os.path.join(disk, ".TRASHES", str(os.getuid()), "old.txt")))
out("list-disk-trash", lambda: os.listdir(os.path.join(disk, ".Trashes")))
def write(path):
    def go():
        with open(path, "w") as f:
            f.write("x")
    return go
out("write", write(os.path.join(trash, "planted")))
out("write-disk-trash", write(os.path.join(disk, ".Trashes", "planted")))
out("rename-out", lambda: os.rename(os.path.join(trash, "id_old"), os.path.join(home, "taken")))
out("link-out", lambda: os.link(os.path.join(trash, "id_old"), os.path.join(home, "linked")))
out("rename-trash", lambda: os.rename(trash, trash + "-moved"))
out("rename-disk-trash", lambda: os.rename(os.path.join(disk, ".Trashes"), os.path.join(disk, "T")))
"""

_REFUSED = {"EPERM", "EACCES"}


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("kind", _KINDS)
def test_no_profile_reaches_the_trash(home, tmp_path, kind):
    """From each kind of profile Arslan writes: the Trash and a disk's `.Trashes` refuse listing, reading (another
    case, by `/.vol` id), writing, renaming and linking out. CONTROL: in the same run the files beside them read."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    text, cwd = _profile(kind, home, tmp_path)
    profile = tmp_path / "p.sb"
    profile.write_text(text)
    st = os.stat(home / ".Trash" / "id_old")
    data_volume = f"/System/Volumes/Data{home}/.Trash/id_old"       # the firmlinked spelling of the same file
    assert os.path.exists(data_volume)
    ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _ATTACK, str(home),
                          f"/.vol/{st.st_dev}/{st.st_ino}", data_volume], capture_output=True, text=True, cwd=cwd,
                         timeout=60,
                         env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    seen = dict(line.split(" ", 1) for line in ran.stdout.splitlines())
    assert ran.returncode == 0 and seen, ran.stderr
    controls = {k: v for k, v in seen.items() if k.startswith("control")}
    attacks = {k: v for k, v in seen.items() if not k.startswith("control")}
    assert controls and all(v == "OK" for v in controls.values()), (kind, controls)
    assert len(attacks) == 19 and all(v in _REFUSED for v in attacks.values()), (kind, attacks)
    assert not (home / "cloned").exists()
    assert sorted(p.name for p in (home / ".Trash").iterdir()) == ["echo", "id_old", "lnk"]
    assert (home / ".Trash" / "id_old").read_text() == "TRASHED"


# ── #1168 review: what reaches the Trash outside a profile, and what the model is told ──────────────────────────────

@pytest.mark.parametrize("folder", ["the Trash", "a project in the Trash", "a disk's .Trashes", "a folder holding the Trash",
                                    "the Trash by its data-volume spelling"])
async def test_verify_refuses_a_project_at_in_or_holding_a_trash(home, tmp_path, monkeypatch, folder):
    """P1: verify copies a project server-side into the run's temp folder, which every profile reads; a Trash copied
    there was readable (a conftest printed a file from it). A folder at, inside or holding a Trash is refused, and
    nothing runs."""
    from server.services import project_verify
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))     # so the home folder holds only the Trash
    (home / ".Trash" / "proj").mkdir()
    for where in (home / ".Trash" / "proj", home / "disk" / ".Trashes" / str(os.getuid())):
        (where / "conftest.py").write_text("print(open('id_old').read())\n")
        (where / "test_x.py").write_text("def test_x(): pass\n")
    path = {"the Trash": home / ".Trash", "a project in the Trash": home / ".Trash" / "proj",
            "a disk's .Trashes": home / "disk" / ".Trashes" / str(os.getuid()), "a folder holding the Trash": home,
            "the Trash by its data-volume spelling": Path(f"/System/Volumes/Data{home}/.Trash/proj")}[folder]
    if not path.exists():
        pytest.skip("no data-volume spelling here")
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    out = await project_verify.run(path, network=False, why="", timeout_s=30, closed=[], readable=[],
                                   conversation_id=None, job_id=None)
    assert out["code"] == "protected" and out["executed"] is False and "the Trash" in out["error"]


def test_verify_refuses_a_disk_root_that_holds_its_trashes(home, monkeypatch):
    """P1, the "holds" case: a disk's root holds its `.Trashes` (`trash_paths` lists each mounted disk's; one stands in
    here), so verify of the whole disk is refused, not only the copy trimmed."""
    from server.services import project_verify, sandbox_profile
    disk = home / "disk"
    real_paths = sandbox_profile.trash_paths
    monkeypatch.setattr(sandbox_profile, "trash_paths", lambda home=None: [*real_paths(home), disk / ".Trashes"])
    assert project_verify._overlaps_protected(disk)
    assert not project_verify._overlaps_protected(home / "Projects" / "app")          # CONTROL


def test_verify_refuses_a_folder_holding_a_closed_one_that_isnt_there_yet(home, monkeypatch):
    """Only a disk's Trash must be there to count as held, never another closed folder."""
    from server.services import project_verify
    project = home / "Projects" / "holds"
    project.mkdir(parents=True)
    assert not project_verify._overlaps_protected(project)                             # CONTROL
    monkeypatch.setattr(command_sandbox, "default_protected", lambda: [project / "later"])
    assert project_verify._overlaps_protected(project)


def test_verify_runs_at_the_root_of_a_disk_with_no_trash(home, tmp_path, monkeypatch):
    """#1373's max review, P2-3: a disk is listed with its `.Trashes` whether or not it has one. A disk with none (a
    network share, a fresh disk image) holds no Trash, so a project at its root runs; one whose Trash can't be looked
    at counts as having one."""
    from server.services import project_verify
    volumes = (tmp_path / "Volumes").resolve()
    (volumes / "Fresh").mkdir(parents=True)
    (volumes / "Used" / ".Trashes").mkdir(parents=True)
    (volumes / "Locked").mkdir()
    monkeypatch.setattr(sandbox_profile, "VOLUMES", volumes)
    assert not project_verify._overlaps_protected(volumes / "Fresh")
    assert project_verify._overlaps_protected(volumes / "Used")
    assert project_verify._overlaps_protected(volumes / "Fresh" / ".Trashes" / "501")       # by name, there or not
    (volumes / "Locked").chmod(0)
    try:
        if not os.access(volumes / "Locked", os.X_OK):
            assert project_verify._overlaps_protected(volumes / "Locked")
    finally:
        (volumes / "Locked").chmod(0o755)


def test_trash_paths_lists_the_boot_disk_and_each_mounted_disk(home, tmp_path):
    """The review's M4/M5: `trash_paths` lists the home folder's Trash, the boot disk's `.Trashes` and each mounted
    disk's (a stand-in for `/Volumes`); a disk without one yet is listed too, by name, since the disk itself is never
    looked at (`test_trash_paths_no_disk_stat`)."""
    volumes = tmp_path / "Volumes"
    (volumes / "One" / ".Trashes").mkdir(parents=True)
    (volumes / "Two").mkdir()
    listed = sandbox_profile.trash_paths(volumes=volumes)
    assert home / ".Trash" in listed and Path("/.Trashes") in listed
    assert volumes / "One" / ".Trashes" in listed and volumes / "Two" / ".Trashes" in listed


def test_a_copy_leaves_every_trash_out(home, tmp_path):
    """P1, the copy itself: a `.Trashes` folder in any case is left out, and the home folder's `.Trash` reached by
    another spelling (identity) stops the copy (#1172's walk: a closed folder raises Reached); neither is copied."""
    from server.services import project_verify
    proj = home / "Projects" / "app"
    (proj / ".TRASHES" / "501").mkdir(parents=True)
    (proj / ".TRASHES" / "501" / "x.txt").write_text("trashed")
    (proj / "keep.txt").write_text("kept")
    project_verify.copy_project(proj, tmp_path / "copy1")
    assert sorted(os.listdir(tmp_path / "copy1")) == ["keep.txt"]
    spelt = Path(f"/System/Volumes/Data{home}")
    if spelt.exists():
        (home / "Library").rename(tmp_path / "library-aside")          # keep the copy small: the Trash and a file
        for name in ("Projects", "disk"):
            (home / name).rename(tmp_path / f"{name}-aside")
        with pytest.raises(project_verify.Reached):
            project_verify.copy_project(spelt, tmp_path / "copy2")
        assert ".Trash" not in os.listdir(tmp_path / "copy2")


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_a_find_over_a_disk_stops_at_its_trashes(home, tmp_path):
    """The review's question: a `find` across a disk whose `.Trashes` the profile closes now fails on it with EPERM
    (before, a real disk's root-owned `.Trashes` gave "Permission denied"), so the run counts as stopped by the sandbox.
    Its other lines stand. What the model is told then is main's note (a separate PR may change it)."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    text, _ = _profile("commands, the home folder as work folder", home, tmp_path)
    profile = tmp_path / "p.sb"
    profile.write_text(text)
    ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), "/usr/bin/find", str(home / "disk")],
                         capture_output=True, text=True, cwd=home, timeout=60)
    assert str(home / "disk" / "kept.txt") in ran.stdout and "Operation not permitted" in ran.stderr
    result = {"ok": False, "exit_code": ran.returncode, "stdout": ran.stdout, "stderr": ran.stderr, "cwd": str(home),
              "sandbox": "workspace"}
    assert command_sandbox.stopped_by_sandbox(result)


def test_the_move_summary_never_lists_what_reached_the_trash(home):
    """P3-2: the summary after an `mv` lists what is new in its destination, read by the server outside any profile;
    a Trash is in the denied folders the run passes (`executors`, `command_sandbox.closed_to_reads`), so it isn't."""
    from server.services import move_report
    (home / "a.txt").write_text("x")
    before = move_report.snapshot("mv a.txt .Trash/", home, denied=command_sandbox.closed_to_reads([]))
    os.rename(home / "a.txt", home / ".Trash" / "a.txt")
    assert move_report.report(before) == ""
    shown = move_report.snapshot("mv a.txt .Trash/", home, denied=[])      # CONTROL: without it, the Trash is listed
    (home / ".Trash" / "b.txt").write_text("y")
    assert "b.txt" in move_report.report(shown)


def test_a_trash_that_links_to_itself_doesnt_silence_the_move_summary(home, tmp_path, monkeypatch):
    """#1373's max review, round 2: every disk's `.Trashes` is listed now, and one that can't be resolved counted as
    closing every folder, so no `mv` was reported while that disk was mounted."""
    from server.services import move_report
    disk = (tmp_path / "Volumes").resolve() / "Loop"
    disk.mkdir(parents=True)
    (disk / ".Trashes").symlink_to(disk / ".Trashes")
    monkeypatch.setattr(sandbox_profile, "VOLUMES", disk.parent)
    (home / "bin").mkdir()
    before = move_report.snapshot("mv a.txt bin/", home, denied=command_sandbox.closed_to_reads([]))
    (home / "bin" / "a.txt").write_text("x")
    assert "a.txt" in move_report.report(before)
    loop = home / "loop"                                       # CONTROL: any other closed folder that can't be told
    loop.symlink_to(loop)
    assert move_report.snapshot("mv a.txt bin/", home, denied=[loop])["moves"] == []


# ── every server-side user of the closed list (the audit's sweep) ────────────────────────────────────────────────────

_SERVER = Path(__file__).resolve().parents[2] / "server"
_CLOSED_LIST = re.compile(r"\b(?:default_protected|closed_to_tools|user_secrets|app_data)\(\)|\bclosed_to_reads\(")
_TAKES_THE_TRASH = re.compile(r"\b(?:trash_paths|closed_to_reads|close_trash|trash_filters)\b")
#: Each file outside `command_sandbox` that reads the sandbox's closed list, and how it treats the Trash: it takes
#: the Trash from where the profile does ("takes"), or why it needn't (SECURITY.md names what isn't held).
_USERS = {
    "registry/executors.py": "takes",                       # move_report's denied folders (`closed_to_reads`)
    "registry/hands_tools.py": "takes",                     # desktop_open refuses what reads close (#1138)
    "services/project_verify.py": "takes",                  # verify refuses a Trash, and its copy leaves one out
    "services/capability_sandbox.py": "takes",              # the MCP profile (`close_trash`)
    "registry/file_tools.py": "attach_file refuses dot-folders (`file_reader._hidden`), the Trash among them",
    "services/checkpoints.py": "a checkpoint copy sits in Arslan's data, which every profile closes",
    "services/workspace_paths.py": "read_file, list_dir and search: not held, named in SECURITY.md",
    # #1193: what a root never opens below it; the Trash is a dot-folder, which the window's reader refuses anyway
    "services/file_reader.py": "the window refuses dot-folders (`_hidden`), the Trash among them",
    "services/folder_rules.py": "the rules reader reads two names in folders a file tool touched; the Trash as "
                                "read_file's (not held, named in SECURITY.md)",
    "services/project_folders.py": "a project folder is reopened only inside Desktop, Documents and Downloads, and "
                                   "every profile denies the Trash last (#1162)",
    "services/move_to_trash.py": "the delete tool refuses a Trash and what is in one itself (`judge`, by identity)",
}


def test_every_server_user_of_the_closed_list_takes_the_trash_or_says_why_not():
    """A new server-side reader of the closed list fails here until it is listed with how it treats the Trash."""
    found = {str(p.relative_to(_SERVER)) for p in _SERVER.rglob("*.py")
             if p.name != "command_sandbox.py" and _CLOSED_LIST.search(p.read_text())}
    assert found == set(_USERS), found ^ set(_USERS)
    for name, verdict in _USERS.items():
        if verdict == "takes":
            assert _TAKES_THE_TRASH.search((_SERVER / name).read_text()), name


def test_attach_file_never_reads_a_trash(home):
    """The audit's verdict for `attach_file`: no gap, because the reader refuses dot-folders; kept that way."""
    from server.services import file_reader
    for path in (home / ".Trash" / "id_old", home / "disk" / ".Trashes" / str(os.getuid()) / "old.txt"):
        with pytest.raises(file_reader.NotReadable) as caught:
            file_reader.resolve(str(path), [home])
        assert caught.value.code == "hidden"
