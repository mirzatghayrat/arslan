"""#1162: every profile Arslan writes closes the Trash (`~/.Trash` and each disk's `.Trashes`) to reads and writes,
last, after all its own allows. Real seatbelt, a scratch home folder; the real Trash is never touched."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import capability_sandbox, code_sandbox, command_sandbox, sandbox_profile

_KINDS = ["commands, the home folder as work folder", "commands, a project as work folder", "commands, plan mode",
          "commands, the home folder closed and reopened as work folder", "a plugin hook", "the outside floor", "an MCP server granted the home folder", "computation in the home folder"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home folder with a Trash holding a file Arslan moved there, a neighbour beside it, and a stand-in disk
    mounted inside it (its `.Trashes` and a neighbour). Arslan's data is in the scratch home too."""
    home = (tmp_path / "h").resolve()
    (home / ".Trash").mkdir(parents=True)
    (home / ".Trash" / "id_old").write_text("TRASHED")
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
        if kind == "a plugin hook":         # as plugin_hook_runner builds it: offline, its temp, the work folder read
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
    if kind == "an MCP server granted the home folder":
        return capability_sandbox.profile(root=tmp / "mcp", folders=[str(home)], network=False,
                                          read=[sys.base_prefix, sys.prefix], cache=tmp / "mcp-cache"), home
    return code_sandbox.computation_profile(sys.executable, home), home


def test_every_profile_closes_the_trash_last(home, tmp_path):
    """The Trash deny is each profile's last rule, so no allow before it (a grant, a reopened folder, a copy) reopens
    it; the shared base closes it too."""
    trash = sandbox_profile.trash_filters()
    files = f"(deny {sandbox_profile.TRASH_OPERATIONS} {' '.join(trash)})"
    sockets = f"(deny network-outbound {' '.join(trash)})"
    assert sandbox_profile.subpath(home / ".Trash") in trash
    for kind in _KINDS:
        lines = _profile(kind, home, tmp_path)[0].splitlines()
        assert lines[-2:] == [files, sockets], kind
    base = sandbox_profile.default_deny_profile([home]).splitlines()
    assert base[-2:] == [files, sockets]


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
    ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _ATTACK, str(home),
                          f"/.vol/{st.st_dev}/{st.st_ino}"], capture_output=True, text=True, cwd=cwd, timeout=60,
                         env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    seen = dict(line.split(" ", 1) for line in ran.stdout.splitlines())
    assert ran.returncode == 0 and seen, ran.stderr
    controls = {k: v for k, v in seen.items() if k.startswith("control")}
    attacks = {k: v for k, v in seen.items() if not k.startswith("control")}
    assert controls and all(v == "OK" for v in controls.values()), (kind, controls)
    assert len(attacks) == 13 and all(v in _REFUSED for v in attacks.values()), (kind, attacks)
    assert sorted(p.name for p in (home / ".Trash").iterdir()) == ["id_old"]
    assert (home / ".Trash" / "id_old").read_text() == "TRASHED"
