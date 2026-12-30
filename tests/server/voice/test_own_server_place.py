"""Where a speech server of the owner's own listens: one socket in a folder of Arslan's data. Whoever could put a socket of
their own there would be the program Arslan speaks through. No command in the sandbox and no file tool can. Outside the sandbox
these tests prove the direct ways only: what the command's own processes try under the floor. What such a command has macOS start
or do for it outside the profile is not held, and not looked at here."""
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from server.services import command_sandbox, move_to_trash
from tests.server.test_file_tools_arslan_data_1131 import MODES, _execute, _gate, _mode
from tests.server.test_file_tools_arslan_data_1131 import home as whole_home  # noqa: F401 — a fixture

PLACE = "speech/s"


def _bind(where, before="", kind="STREAM"):
    return (f'"{sys.executable}" -c \'import os,socket; e=os.environ; s=socket.socket(socket.AF_UNIX,socket.SOCK_{kind}); '
            f"{before}s.bind({where})'")


#: $F is the socket's place, $D its folder, $W a folder the command may write. `BIND`: the ways that need bind() to work.
_X = _bind('e["W"]+"/x"')
_N = 'mkdir "$W/n"; ' + _bind('e["W"]+"/n/s"')
BIND = {
    "bind there": _bind('e["F"]'), "a datagram socket": _bind('e["F"]', kind="DGRAM"),
    "from inside the folder": _bind('"s"', 'os.chdir(e["D"]); '),
    "in other letters": _bind('"SPEECH/S"', 'os.chdir(e["D"]+"/.."); '),
    "through a link to the folder": 'ln -s "$D" "$W/d"; ' + _bind('e["W"]+"/d/s"'),
    "remove, then bind": 'rm -f "$F"; ' + _bind('e["F"]'),
    "bind elsewhere, rename over": _X + '; mv -f "$W/x" "$F"',
    "bind elsewhere, hard link": _X + '; rm -f "$F"; ln "$W/x" "$F"',
    "another program": '(/usr/bin/nc -lU "$F" & p=$!; sleep .4; kill $p) 2>/dev/null',
}
PLACED = {
    "a link in its place": _X + '; ln -sf "$W/x" "$F"',
    "another folder in its place": _N + '; mv "$D" "$D-old"; mv "$W/n" "$D"',
    "a link in the folder's place": _N + '; mv "$D" "$D-old"; ln -s "$W/n" "$D"',
    "the two folders swapped": _N + f'; "{sys.executable}" -c \'import ctypes,os; e=os.environb; '
                                    'ctypes.CDLL(None).renamex_np(e[b"W"]+b"/n", e[b"D"], 2)\'',
    "the folder removed": 'rm -rf "$D"', "the folder away": 'mv "$D" "$W/gone"', "a file there": 'rm -f "$F"; echo x > "$F"',
    "the folder opened to all": 'chmod 777 "$D"',
}
#: These say "address in use" when a server is there, in any folder.
TAKEN = {"bind there", "a datagram socket", "from inside the folder", "in other letters", "through a link to the folder", "another program"}


def _no_system_folder_above(monkeypatch, base):
    """The tests' own folders lie below one of the Mac's, which no allowed folder may."""
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", (base / "made-up-system",))


@pytest.fixture
def base(monkeypatch):
    """A socket's path has room for 104 bytes, so this is short, and nothing of the test's own folder."""
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="v")))
    monkeypatch.setenv("HOME", str(base / "h"))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(base / "h" / "A"))
    _no_system_folder_above(monkeypatch, base)
    yield base / "h"
    shutil.rmtree(base)


def _profile(how, work, temp, beside):
    sandboxed, outside = command_sandbox.commands_profile, command_sandbox.minimal_profile
    return {"in the sandbox": lambda: sandboxed(work, temp=temp, offline=True),
            "in the sandbox, online": lambda: sandboxed(work, temp=temp, offline=False),
            "in the sandbox, his home as the work folder": lambda: sandboxed(work.parent, temp=temp, offline=True),
            "in the sandbox, with a folder he allowed": lambda: sandboxed(work, temp=temp, offline=True, allowed=[beside], shared_tmp=True),
            "in the sandbox, with a place he opened": lambda: sandboxed(work, temp=temp, offline=True, opens=[work.parent / ".zshrc"]),
            "outside, on a card": lambda: outside(),
            "outside, Full access": lambda: outside(no_launchctl=True),
            "outside, a stored grant": lambda: outside(run_later_in=work)}[how]()


def _look(folder):
    try:
        about = os.lstat(folder)
    except OSError:
        return "gone"
    there = os.lstat(folder / "s") if os.path.lexists(folder / "s") else None
    return about.st_ino, about.st_mode, there and (there.st_ino, stat.S_IFMT(there.st_mode))


def _changed(way, home, folder_in, there, how):
    """Whether this command, from a fresh start, changed anything of the socket or its folder."""
    live, command = there == "a server there", {**BIND, **PLACED}[way]
    shutil.rmtree(home, ignore_errors=True)
    folder, work, temp, beside = home / folder_in / "speech", home / "w", home / "t", home / "beside"
    for made in (home / "A", work, temp, beside, folder.parent):
        made.mkdir(parents=True, exist_ok=True)
    if there == "no folder yet":
        command = 'mkdir -m 700 "$D"; ' + command
    else:
        folder.mkdir(mode=0o700)
    with socket.socket(socket.AF_UNIX) as server:
        if live:
            server.bind(str(folder / "s"))
            server.listen()
        before = _look(folder)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "D": str(folder), "F": str(folder / "s"), "W": str(work)}
        subprocess.run(["/usr/bin/sandbox-exec", "-p", _profile(how, work, temp, beside), "/bin/bash", "-c", command],
                       cwd=work, env=env, capture_output=True, timeout=30)
        return _look(folder) != before


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt")
@pytest.mark.parametrize("there", ["a server there", "none there", "no folder yet"])
@pytest.mark.parametrize("how", ["in the sandbox", "in the sandbox, online", "in the sandbox, his home as the work folder",
                                 "in the sandbox, with a folder he allowed", "in the sandbox, with a place he opened",
                                 "outside, on a card", "outside, Full access", "outside, a stored grant"])
def test_no_command_can_put_a_socket_of_its_own_there(base, how, there):
    ways, live = [*BIND, *PLACED], there == "a server there"
    assert [way for way in ways if _changed(way, base, "A", there, how)] == []
    # The control: in a folder it may write, each way works that can. In the sandbox bind() is refused everywhere, so there
    # those ways say nothing about this folder; what is moved, linked or removed does.
    can = {way for way in ways if not (live and way in TAKEN)}
    if there == "no folder yet":                                     # making it is the change, and these two undo that
        can -= {"the folder removed", "the folder away"}
    elif how.startswith("in the sandbox"):
        can -= {way for way in BIND if not (live and way in ("remove, then bind", "bind elsewhere, hard link"))}
    assert {way for way in ways if _changed(way, base, "w/c", there, how)} == can


@pytest.mark.parametrize("name", ["Library/Application Support", "Library/Application Support/Arslan", "Library/Application Support/Arslan/speech"])
def test_no_allowed_folder_holds_it_or_lies_in_it(whole_home, monkeypatch, name):  # noqa: F811
    _no_system_folder_above(monkeypatch, whole_home)
    (whole_home / "Library/Application Support/Arslan/speech").mkdir()
    (whole_home / "beside").mkdir()
    command_sandbox.commands_profile(whole_home / "work", offline=True, allowed=[whole_home / "beside"])     # the control
    with pytest.raises(ValueError, match="a protected or closed folder"):
        command_sandbox.commands_profile(whole_home / "work", offline=True, allowed=[whole_home / name])


@pytest.mark.parametrize("mode", MODES)
async def test_no_file_tool_writes_changes_or_removes_it(whole_home, monkeypatch, mode):  # noqa: F811
    folder = whole_home / "Library/Application Support/Arslan/speech"
    folder.mkdir(mode=0o700)
    monkeypatch.chdir(folder)                                        # the whole path may be too long to bind
    with socket.socket(socket.AF_UNIX) as server:
        server.bind("s")
        before = _look(folder)
        await _mode(mode)
        for tool in ("write_file", "edit_file"):
            for path in (folder / "s", folder / "new"):
                refused, cards = await _gate(tool, str(path), whole_home)
                assert refused["ok"] is False and not cards and "Arslan's own data" in refused["error"], (tool, path, refused)
                assert (await _execute(tool, str(path)))["ok"] is False
        for path in (folder / "s", folder, folder.parent):
            (item,) = move_to_trash.judge([str(path)], whole_home)
            assert item.verdict == move_to_trash.REFUSED, path
        assert _look(folder) == before and os.listdir(folder) == ["s"]
