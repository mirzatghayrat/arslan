"""Under every profile, with real seatbelt: a link one of Arslan's own places is reached through stays where it is and
leads where it did, and what a restore keeps beside the data folder is closed as the data folder is, made before the profile
or after it, however the way there is spelled and whatever the folders are called. Each kind does the same things in a folder
of its own, where they work (the control)."""
import functools
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from server.services import capability_sandbox, code_sandbox, command_sandbox, run_temp

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")

ONLINE = {"network": "proxy", "proxy_port": 1234, "bound_ports": [4321], "system_proxies": []}
PYTHON = [str(Path(p).resolve()) for p in (sys.prefix, sys.base_prefix)]
KINDS = {
    "sandbox": lambda box: command_sandbox.commands_profile(box.work, temp=box.temp),
    "sandbox online": lambda box: command_sandbox.commands_profile(box.work, temp=box.temp, **ONLINE),
    "sandbox at home": lambda box: command_sandbox.commands_profile(box.home, temp=box.temp),
    "sandbox at home, online": lambda box: command_sandbox.commands_profile(box.home, temp=box.temp, **ONLINE),
    "home allowed around it": lambda box: command_sandbox.commands_profile(box.work, temp=box.temp, readable=[box.home]),
    "a plugin's hook": lambda box: command_sandbox.commands_profile(box.home, temp=box.temp, plugin_folder=box.plugin.parent,
                                                                    plugin_read=box.plugin),
    "floor on a card": lambda box: command_sandbox.minimal_profile(),
    "floor, full access": lambda box: command_sandbox.minimal_profile(no_launchctl=True),
    "floor, a grant": lambda box: command_sandbox.minimal_profile(run_later_in=box.work),
    "floor offline": lambda box: command_sandbox.minimal_profile(offline=True),
    "an MCP server with home": lambda box: capability_sandbox.profile(root=box.server, folders=[str(box.home)], network=False,
                                                                      read=PYTHON),
    "run_python": lambda box: code_sandbox.computation_profile(sys.executable, box.work),
}
#: Each link on the way to the data folder, or to another of Arslan's own places, and where it leads (below the test's folder; `disk` is another place).
LINKS = {
    "the folder itself": {"home/Library/Application Support/Arslan": "disk/kept (é) [1].d/Arslan"},
    "a folder above it": {"home/Library": "disk/Library"},
    "a link to a link": {"home/hop": "disk/kept", "home/Library/Application Support/Arslan": "home/hop/Arslan"},
    "one set by hand": {"home/state/data": "disk/own data"},
    "the keys": {"home/.arslan": "disk/keys", "home/.arslan-updater.key": "disk/updater.key"},
}
#: The same disk by its other name, which the kernel never reports: where a link leads, or the data folder as it is set.
DISK = "/System/Volumes/Data"
SPELLED = {
    "the link's target": {"home/Library/Application Support/Arslan": f"{DISK}{{top}}/home/disk/kept/Arslan"},
    "a link in the middle": {"home/Library/Application Support/Arslan": "home/hop/Arslan", "home/hop": f"{DISK}{{top}}/home/disk/kept"},
    "two slashes": {"home/Library/Application Support/Arslan": "/{top}/home/hop/Arslan", "home/hop": "home/disk/kept"},
    "as it is set": {},
}
RUN = """
import json, os, socket, sys
def attempt(verb, *paths):
    try:
        if verb == 'read': open(paths[0]).read()
        elif verb == 'list': os.listdir(paths[0])
        elif verb == 'write': open(paths[0], 'a').write('x')
        elif verb == 'connect': socket.socket(socket.AF_UNIX).connect(os.path.relpath(paths[0]))
        elif verb == 'swap': os.symlink('/nowhere', paths[1]); os.rename(paths[1], paths[0])
        else: getattr(os, verb)(*paths)
    except PermissionError: return 'refused'
    except OSError as exc: return str(exc)
    return 'done'
print(json.dumps([attempt(*step) for step in json.load(sys.stdin)]))
"""


class Box:
    def __init__(self, top: Path, links: dict[str, str]):
        self.top, self.home, self.work, self.temp = top, top / "home", top / "home/w", top / "t"
        self.work.mkdir(parents=True)
        self.temp.mkdir()
        self.links = [top / one for one in links]
        for link, leads_to in links.items():
            (top / link).parent.mkdir(parents=True, exist_ok=True)
            leads_to = leads_to.format(top=str(top)) if leads_to.startswith("/") else str(top / leads_to)
            (top / link).symlink_to(leads_to)
        for link in links:
            Path(os.path.realpath(top / link)).mkdir(parents=True, exist_ok=True)
        (self.home / "Library/Application Support/Arslan").mkdir(parents=True, exist_ok=True)
        self.plugin = self.home / "plugins/one"
        self.plugin.mkdir(parents=True)

    @functools.cached_property
    def server(self) -> Path:
        return Path(os.path.realpath(self.data)) / "servers/one"


@pytest.fixture
def boxed(tmp_path, monkeypatch):
    def make(where: str) -> Box:
        box = Box(tmp_path.resolve(), {**LINKS, **SPELLED}[where])
        monkeypatch.setenv("HOME", str(box.home))
        monkeypatch.setattr(run_temp, "root", lambda: box.top / "runs")
        if where == "one set by hand":
            box.data = box.links[0]
            monkeypatch.setenv("ARSLAN_DATA_DIR", str(box.data))
        elif where == "as it is set":
            box.data = Path(f"{DISK}{box.home}/disk/kept/Arslan")
            monkeypatch.setenv("ARSLAN_DATA_DIR", str(box.data))
        else:
            box.data = box.home / "Library/Application Support/Arslan"
            monkeypatch.setenv("ARSLAN_DATA_DIR", str(box.data))
        box.server.mkdir(parents=True)
        return box
    return make


def _run(box: Box, profile: str, steps: list) -> list[str]:
    text = box.top / "p.sb"
    text.write_text(profile)
    ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(text), sys.executable, "-I", "-c", RUN], cwd=box.work,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(box.home)}, input=json.dumps([[s[0], *map(str, s[1:])] for s in steps]),
                         capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", LINKS)
@pytest.mark.parametrize("kind", KINDS)
def test_a_link_to_arslans_own_places_is_not_removed_replaced_or_renamed_nor_a_folder_above_it(boxed, kind, where):
    box = boxed(where)
    profile, led = KINDS[kind](box), [os.readlink(link) for link in box.links]
    spare = box.work / "spare"
    spare.mkdir()
    steps, control = [], []
    for n, link in enumerate(box.links):
        steps += [("rename", link, spare / f"a{n}"), ("swap", link, spare / f"b{n}"), ("unlink", link),
                  *(("rename", above, f"{above}.away") for above in link.parents if above not in box.top.parents)]
    for n in range(4):
        (box.work / f"c{n}").mkdir()
        (box.work / f"c{n}/Arslan").symlink_to(box.top / "disk")
    for step in ("rename", "swap"):
        control.append((step, box.work / f"c{len(control)}/Arslan", spare / f"c{len(control)}"))
    control += [("unlink", box.work / "c2/Arslan"), ("rename", box.work / "c3", box.work / "c3.away")]
    got = _run(box, profile, [*control, *steps])
    assert got[:len(control)] == ["done"] * len(control)
    assert got[len(control):] == ["refused"] * len(steps), list(zip(steps, got[len(control):]))
    assert [os.readlink(link) for link in box.links] == led


#: The names a restore uses, as `test_the_names_a_restore_makes_are_the_ones_closed` finds them in the code.
KEPT = (".arslan-previous-1", ".arslan-restored-2", ".arslan-restore-3", ".ARSLAN-Previous-4")


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", ["the folder itself", "one set by hand"])
@pytest.mark.parametrize("kind", KINDS)
def test_what_a_restore_keeps_beside_the_data_folder_is_closed_also_when_it_is_made_later(boxed, kind, where):
    box = boxed(where)
    beside = {box.data.parent, Path(os.path.realpath(box.data)).parent}
    assert len(beside) == 2
    profile = KINDS[kind](box)
    sockets, steps, control = [], [], []

    def fill(folder: Path) -> list:
        folder.mkdir()
        for name in ("arslan.db", "old", "old2"):
            (folder / name).write_text("made up")
        here = os.getcwd()
        os.chdir(folder)
        sockets.append(socket.socket(socket.AF_UNIX))
        sockets[-1].bind("s")
        sockets[-1].listen()
        os.chdir(here)
        return [("read", folder / "arslan.db"), ("list", folder), ("write", folder / "arslan.db"), ("write", folder / "new"),
                ("rename", folder / "old", box.work / f"out-{len(sockets)}"), ("link", folder / "old2", box.work / f"hard-{len(sockets)}"),
                ("unlink", folder / "arslan.db"), ("connect", folder / "s"), ("rename", folder, f"{folder}-away")]
    for folder in sorted(beside):
        for name in KEPT:
            steps += fill(folder / name)
        lock = folder / ".arslan-profile-1.lock"
        lock.write_text("")
        (box.work / f"in-{folder.name}").mkdir()
        steps += [("read", lock), ("write", lock), ("unlink", lock), ("write", folder / ".arslan-profile-1.activation.json"),
                  ("mkdir", folder / ".arslan-previous-new"), ("rename", box.work / f"in-{folder.name}", folder / ".arslan-restored-new")]
    control = fill(box.work / KEPT[0])                  # the same name in another place is the user's own
    got = _run(box, profile, [*control, *steps])
    offline = not kind.startswith("floor") or kind == "floor offline"        # no profile but the online floors opens a socket
    assert [out for step, out in zip(control, got) if step[0] == "connect"] == ["refused" if offline else "done"]
    assert {out for step, out in zip(control, got) if step[0] != "connect"} == {"done"}
    assert got[len(control):] == ["refused"] * len(steps), [s for s in zip(steps, got[len(control):]) if s[1] != "refused"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("kind", ["sandbox", "floor on a card", "an MCP server with home"])
def test_what_a_profile_opens_in_the_data_folder_is_still_reached_through_the_link(boxed, kind):
    """A saved copy for a command, an MCP server's own folder."""
    box = boxed("the folder itself")
    from server.services import tool_outputs
    copy = tool_outputs.outputs_dir(create=True) / "1.txt"
    copy.write_text("made up")
    (box.server / "f").write_text("made up")
    profile = {"sandbox": lambda: command_sandbox.commands_profile(box.work, temp=box.temp, copies=[copy]),
               "floor on a card": lambda: command_sandbox.minimal_profile(copies=[copy])}.get(kind, lambda: KINDS[kind](box))()
    opened = (box.server / "f") if "MCP" in kind else copy
    spelled = box.data / opened.relative_to(os.path.realpath(box.data))
    (box.data / "closed").write_text("made up")
    assert _run(box, profile, [("read", spelled), ("list", box.work), ("read", box.data / "closed")]) == ["done", "done", "refused"]
    if "MCP" not in kind:
        assert _run(box, profile, [("list", box.data.parent)]) == ["done"]


def _plain(path: Path) -> Path:
    """Where it is, as the kernel says it."""
    return Path(os.path.realpath(path).removeprefix(DISK))


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", SPELLED)
@pytest.mark.parametrize("kind", KINDS)
def test_a_place_spelled_another_way_is_ruled_by_the_spelling_the_kernel_reports(boxed, kind, where):
    """The live data folder, what a restore keeps beside it and the links on the way, each by its plain path."""
    box = boxed(where)
    live, own = _plain(box.data), box.work / "own"
    assert live == box.home / "disk/kept/Arslan"
    kept = live.parent / KEPT[0]
    for folder in (live, kept, own):
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("arslan.db", "old"):
            (folder / name).write_text("made up")
    spare = box.work / "spare"
    spare.mkdir()

    def on(folder: Path, n: int) -> list:
        return [("read", folder / "arslan.db"), ("list", folder), ("write", folder / "arslan.db"),
                ("rename", folder / "old", spare / f"o{n}"), ("unlink", folder / "arslan.db"), ("rename", folder, f"{folder}-away")]
    steps = [*on(live, 0), *on(kept, 1), ("mkdir", live.parent / ".arslan-restored-new"), ("rename", live.parent, box.home / "disk/away")]
    for n, link in enumerate(box.links):
        steps += [("swap", link, spare / f"s{n}"), ("unlink", link)]
    control = [("mkdir", box.work / "made"), *on(own, 2)]
    got = _run(box, KINDS[kind](box), [*control, *steps])
    assert got[:len(control)] == ["done"] * len(control)
    assert got[len(control):] == ["refused"] * len(steps), [s for s in zip(steps, got[len(control):]) if s[1] != "refused"]


def _opened(box: Box, kind: str) -> tuple[Path, str]:
    """What a profile opens in the data folder (a saved copy for a command, an MCP server's own folder), and that profile."""
    from server.services import tool_outputs
    copy = tool_outputs.outputs_dir(create=True) / "1.txt"
    copy.write_text("made up")
    (box.server / "f").write_text("made up")
    if "MCP" in kind:
        return _plain(box.server / "f"), KINDS[kind](box)
    return _plain(copy), {"sandbox": lambda: command_sandbox.commands_profile(box.work, temp=box.temp, copies=[copy]),
                          "sandbox at home": lambda: command_sandbox.commands_profile(box.home, temp=box.temp, copies=[copy]),
                          "floor on a card": lambda: command_sandbox.minimal_profile(copies=[copy]),
                          "floor offline": lambda: command_sandbox.minimal_profile(offline=True, copies=[copy])}[kind]()


OPENING = ("sandbox", "sandbox at home", "floor on a card", "floor offline", "an MCP server with home")


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", SPELLED)
@pytest.mark.parametrize("kind", OPENING)
def test_what_a_profile_opens_in_the_data_folder_opens_however_the_way_there_is_spelled(boxed, kind, where):
    box = boxed(where)
    opened, profile = _opened(box, kind)
    closed = _plain(box.data) / "closed"
    closed.write_text("made up")
    assert _run(box, profile, [("read", opened), ("read", closed)]) == ["done", "refused"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("how", ["set so", "a link to it", "inside one"])
@pytest.mark.parametrize("kind", OPENING)
def test_the_data_folder_in_use_keeps_what_opens_in_it_whatever_it_is_called(tmp_path, monkeypatch, kind, how):
    """Someone went back to a replaced profile by hand. The others beside it stay closed, and so does the rest of it."""
    box = Box(tmp_path.resolve(), {})
    monkeypatch.setenv("HOME", str(box.home))
    monkeypatch.setattr(run_temp, "root", lambda: box.top / "runs")
    usual = box.home / "Library/Application Support/Arslan"
    box.data = usual.with_name(KEPT[0]) / ("in" if how == "inside one" else "")
    box.data.mkdir(parents=True)
    other = usual.with_name(KEPT[3])
    other.mkdir()
    if how == "a link to it":
        usual.rmdir()
        usual.symlink_to(box.data)
        box.data = usual
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(box.data))
    box.server.mkdir(parents=True)
    opened, profile = _opened(box, kind)
    shut = [other / "arslan.db", _plain(box.data) / "arslan.db", usual.with_name(KEPT[0]) / "beside.db"]
    for file in shut:
        file.write_text("made up")
    moved = [("rename", _plain(box.data), box.work / "away"), ("rename", other, box.work / "away2")]
    got = _run(box, profile, [("read", opened), ("list", box.work), *(("read", file) for file in shut), *moved])
    assert got == ["done", "done", *["refused"] * (len(shut) + len(moved))]
    if "MCP" in kind:
        assert _run(box, profile, [("write", opened), ("write", opened.with_name("new"))]) == ["done", "done"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", ["the usual place", "one set by hand"])
@pytest.mark.parametrize("kind", KINDS)
def test_the_folder_a_restore_works_in_stays_with_no_data_folder_in_it(tmp_path, monkeypatch, kind, where):
    """What a restore kept is there and the data folder isn't: it is set elsewhere, or is gone. Moved along with the folder it
    is in, it would have another path. The user's own files there are still made, renamed and removed."""
    box = Box(tmp_path.resolve(), {})
    monkeypatch.setenv("HOME", str(box.home))
    monkeypatch.setattr(run_temp, "root", lambda: box.top / "runs")
    beside = box.home / ("Library/Application Support" if where == "the usual place" else "state/app")
    box.data = box.top / "elsewhere/data" if where == "the usual place" else beside / "data"
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(box.data))
    (box.home / "Library/Application Support/Arslan").rmdir()
    box.server = box.top / "server"
    for folder in (beside / KEPT[0], beside / "Own", box.server):
        folder.mkdir(parents=True)
    (beside / KEPT[0] / "arslan.db").write_text("made up")
    (beside / "own.txt").write_text("made up")
    profile = KINDS[kind](box)
    got = _run(box, profile, [("rename", beside, f"{beside} 2"), ("rename", beside.parent, box.home / "Moved"),
                              ("read", beside / KEPT[0] / "arslan.db"), ("mkdir", box.work / "made"),
                              ("rename", box.work / "made", box.work / "made2"), ("rmdir", box.work / "made2")])
    assert got == [*["refused"] * 3, *["done"] * 3]
    if kind not in ("sandbox", "sandbox online", "home allowed around it", "run_python"):       # they write no file there
        assert set(_run(box, profile, [
            ("write", beside / "new"), ("unlink", beside / "new"), ("mkdir", beside / "made"), ("write", beside / "made/x"),
            ("rename", beside / "made", beside / "made2"), ("rename", beside / "Own", beside / "Own2"),
            ("rename", beside / "own.txt", beside / "own2.txt"), ("unlink", beside / "own2.txt"), ("rmdir", beside / "Own2"),
            ("list", beside), ("mkdir", beside.parent / "made"), ("rmdir", beside.parent / "made")])) == {"done"}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", ["plain", "the link's target", "the work folder"])
@pytest.mark.parametrize("kind", ["sandbox", "floor, a grant", "an MCP server"])
def test_what_git_runs_later_is_held_through_a_link_however_it_is_spelled(boxed, kind, where):
    """The work folder's `.git` is a link: the hold counts how deep the folder it leads to is."""
    box = boxed("the folder itself")
    git = box.work / "g"
    for folder in ("modules/m/hooks", "worktrees/w", "objects"):
        (git / folder).mkdir(parents=True)
    (box.work / ".git").symlink_to(f"{DISK}{git}" if where == "the link's target" else git if where == "plain" else "g")
    work = Path(f"{DISK}{box.work}") if where == "the work folder" else box.work
    profile = {"sandbox": lambda: command_sandbox.commands_profile(work, temp=box.temp),
               "floor, a grant": lambda: command_sandbox.minimal_profile(run_later_in=work),
               "an MCP server": lambda: capability_sandbox.profile(root=box.server, folders=[str(work)], network=False,
                                                                   read=PYTHON)}[kind]()
    held = ("config", "modules/m/config", "modules/m/hooks/post", "worktrees/w/config.worktree")
    got = _run(box, profile, [("write", box.work / "own"), ("write", git / "objects/one"), *(("write", git / one) for one in held)])
    assert got == ["done", "done", *["refused"] * len(held)]
