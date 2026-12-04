"""#1156 (v0.1.66): the browsers' Playwright control socket, held by where it is and by having no name.

Playwright MCP 0.0.80 binds a control socket for every browser we launch (`browser.bind()`): whoever connects drives
the browser and reads its cookies. Before, it was in a short /tmp folder, held only by a path rule in the outside
floor, which a sandboxed command or Arslan's own Trash move could carry it out of (#1154's review).

Now:
- the MCP runs in its launch folder, in Arslan's data, and binds the socket by a short relative name there
  (`browser_proxy.mcp_place`); every profile Arslan builds closes Arslan's data, the folders above it included;
- Arslan starts the browser itself on about:blank and takes the socket's name (`browser_proxy.seal`) before the
  tunnel serves anyone, and again after every call (a relaunch binds again) and at the end;
- the seal treats Playwright's record as untrusted and stops the browser on anything unexpected.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.services import browser_proxy as bp
from server.services import capability_sandbox, code_sandbox, command_sandbox
from tests.server.browser_bind_fake import FakeBind
from tests.server.test_unread_loopback_review_0166 import FAKES, _in_arslans_data, _stdio_fakes


def _params(launch: Path):
    return SimpleNamespace(cwd=str(launch), env=bp.mcp_place(launch))


@pytest.fixture
def launch():
    with bp.launch_folder() as folder:
        yield folder


@pytest.fixture
def bound(launch):
    fake = FakeBind()
    try:
        yield launch, fake, fake.bind(_params(launch))
    finally:
        fake.close()


# ── the seal ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_place_is_a_relative_name_in_the_launch_folder(launch):
    """The socket's absolute path in Arslan's data is past sun_path (104 bytes): it must be bound by its relative name,
    from the launch folder as the MCP's working folder."""
    place = bp.mcp_place(launch)
    assert place == {"PWTEST_SOCKETS_DIR": "s", "PWTEST_SERVER_REGISTRY": str(launch / "r")}
    assert not os.path.isabs(place["PWTEST_SOCKETS_DIR"])


def test_the_first_seal_takes_the_sockets_name(bound):
    launch, _, path = bound
    assert path.is_socket()
    bp.seal(launch, first=True)
    assert not os.path.lexists(path)


def test_a_relaunch_binds_again_and_the_next_seal_takes_that_name_too(bound):
    launch, fake, path = bound
    bp.seal(launch, first=True)
    again = fake.bind(_params(launch))                     # the MCP relaunched its browser
    assert again != path and again.is_socket()
    bp.seal(launch)
    assert not os.path.lexists(again)
    bp.seal(launch)                                         # records outlive their sockets: nothing left, no error


def test_no_record_at_startup_stops_the_browser(launch):
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)


def test_two_records_at_startup_stop_the_browser(bound):
    launch, fake, _ = bound
    fake.bind(_params(launch))
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)


@pytest.mark.parametrize("endpoint", ["/tmp/elsewhere.sock", "../outside/b.sock", "b.sock"])
def test_a_record_naming_a_socket_outside_its_folder_stops_the_browser(launch, endpoint):
    """A Playwright that resolved the path to an absolute one, or a record pointing elsewhere: refused, never followed
    (#1156: fails loudly on a version change)."""
    (launch / "r").mkdir()
    (launch / "r" / "guid").write_text(json.dumps({"endpoint": endpoint}))
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)


def test_a_record_naming_a_real_socket_elsewhere_never_unlinks_it(launch):
    """The record names an existing socket outside the launch folder, with no link on the way: refused, left as it is."""
    import tempfile
    folder = Path(os.path.realpath(tempfile.mkdtemp(prefix="s1156-", dir="/tmp")))   # short; Linux has no /private
    elsewhere = socket.socket(socket.AF_UNIX)
    try:
        elsewhere.bind(str(folder / "b.sock"))
        (launch / "r").mkdir()
        (launch / "r" / "guid").write_text(json.dumps({"endpoint": str(folder / "b.sock")}))
        with pytest.raises(bp.SocketLeft):
            bp.seal(launch, first=True)
        assert (folder / "b.sock").is_socket()
    finally:
        elsewhere.close()
        for leftover in folder.iterdir():
            leftover.unlink()
        folder.rmdir()


def test_a_link_on_the_way_to_the_socket_stops_the_browser(bound, tmp_path):
    launch, _, path = bound
    elsewhere = tmp_path / "elsewhere"
    (launch / "s").rename(elsewhere)
    (launch / "s").symlink_to(elsewhere)
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)
    assert (elsewhere / "browser" / path.name).is_socket()   # never unlinked through the link


def test_a_hard_linked_socket_stops_the_browser(bound, tmp_path):
    """Something linked it in the window, outside the launch folder: that name would outlive the unlink."""
    launch, _, path = bound
    os.link(path, tmp_path / "other.sock")
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)
    assert path.is_socket()                                 # not unlinked: the browser stops instead


def test_a_name_that_isnt_a_socket_stops_the_browser(bound, tmp_path):
    launch, _, path = bound
    path.unlink()
    path.symlink_to(tmp_path)
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)


def test_a_socket_no_record_names_stops_the_browser(bound):
    launch, fake, _ = bound
    bp.seal(launch, first=True)
    stray = socket.socket(socket.AF_UNIX)
    here = os.getcwd()
    os.chdir(launch)
    try:
        stray.bind("stray.sock")
    finally:
        os.chdir(here)
    try:
        with pytest.raises(bp.SocketLeft):
            bp.seal(launch)
    finally:
        stray.close()


@pytest.mark.parametrize("record", ["not json", "[]", '{"endpoint": 3}', '{"endpoint": ""}',
                                    '{"endpoint": "s/browser/a\\u0000b.sock"}', "[" * 100_000 + "]" * 100_000])
def test_a_record_that_cant_be_read_stops_the_browser(launch, record):
    (launch / "r").mkdir()
    (launch / "r" / "guid").write_text(record)
    with pytest.raises(bp.SocketLeft):
        bp.seal(launch, first=True)


# ── the browsers ──────────────────────────────────────────────────────────────────────────────────────────────────

def _runtime(monkeypatch, tmp_path, module):
    from server.services import managed_browser
    launched, tunnels, _ = _stdio_fakes(monkeypatch, module)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(module.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    return launched, tunnels


def _placed(params):
    """The MCP runs in its launch folder, with the socket's place there, and nothing for it in /tmp."""
    launch = Path(params.args[2]).parent
    assert Path(params.cwd) == launch and _in_arslans_data(launch)
    assert params.env["PWTEST_SOCKETS_DIR"] == "s" and params.env["PWTEST_SERVER_REGISTRY"] == str(launch / "r")
    return launch


async def test_the_agent_browser_starts_on_about_blank_and_unnames_its_socket_first(monkeypatch, tmp_path):
    from server.services import agent_browser
    launched, tunnels = _runtime(monkeypatch, tmp_path, agent_browser)
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        launch = _placed(launched[0])
        calls = FAKES["calls"]
        # Arslan's own first call: no network (the tunnel serves nobody yet), not the model's step
        assert calls[0] == ("browser_navigate", {"url": "about:blank"}, None)
        assert calls[1][0] == "browser_snapshot" and calls[1][2] == tunnels[0].root == 4242
        assert worker.url is None
        assert not [p for p in launch.rglob("*") if p.is_socket()]
        assert launched[0].env["TMPDIR"] == str(launch)         # wherever the data folder is
    finally:
        await worker.close()


async def test_the_agent_browser_unnames_a_relaunchs_socket_before_the_result(monkeypatch, tmp_path):
    """#1156 (the coordinator's later bind): a call that made the MCP relaunch its browser binds a new socket."""
    from server.services import agent_browser
    launched, _ = _runtime(monkeypatch, tmp_path, agent_browser)
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        launch = Path(launched[0].args[2]).parent
        again = FAKES["bind"].bind(launched[0])            # as if the last call relaunched the browser
        assert again.is_socket()
        await worker.call("browser_snapshot", {})
        assert not os.path.lexists(again)
        assert not [p for p in launch.rglob("*") if p.is_socket()]
    finally:
        await worker.close()


async def test_a_socket_that_cant_be_unnamed_stops_the_agent_browser(monkeypatch, tmp_path):
    from server.services import agent_browser
    launched, _ = _runtime(monkeypatch, tmp_path, agent_browser)
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        launch = Path(launched[0].args[2]).parent
        os.link(FAKES["bind"].bind(launched[0]), launch / "kept.sock")   # a second name: refused
        with pytest.raises(agent_browser.BrowserUnavailable):
            await worker.call("browser_snapshot", {})
        await __import__("asyncio").sleep(0)
        assert worker.task.done()                          # the browser stopped
    finally:
        await worker.close()


async def test_any_failure_of_the_check_stops_the_agent_browser(monkeypatch, tmp_path):
    """#1158 audit P2-1: a record with a NUL byte raised ValueError, which the call loop's "one failed call never kills
    the browser" swallowed: the relaunched socket kept its name and the browser went on serving."""
    from server.services import agent_browser
    launched, _ = _runtime(monkeypatch, tmp_path, agent_browser)
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        launch = Path(launched[0].args[2]).parent
        (launch / "r" / "guid-relaunch").write_text(json.dumps({"endpoint": "s/browser/a\u0000b.sock"}))
        with pytest.raises(agent_browser.BrowserUnavailable):
            await worker.call("browser_snapshot", {})
        await __import__("asyncio").sleep(0)
        assert worker.task.done()
    finally:
        await worker.close()


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_a_folder_the_check_cant_list_stops_the_browser(bound):
    """#1158 P3-4: os.walk skipped what it couldn't list; a socket there would go unseen."""
    launch, _, _ = bound
    bp.seal(launch, first=True)
    hidden = launch / "hidden"
    hidden.mkdir()
    hidden.chmod(0)
    try:
        with pytest.raises(bp.SocketLeft):
            bp.seal(launch)
    finally:
        hidden.chmod(0o700)


async def test_the_preview_starts_on_about_blank_and_unnames_its_socket_first(monkeypatch, tmp_path):
    from server.services import managed_browser
    launched, tunnels = _runtime(monkeypatch, tmp_path, managed_browser)
    seen = []
    real = bp.seal
    monkeypatch.setattr(bp, "seal", lambda launch, first=False: (seen.append(
        (first, [p.name for p in Path(launch).rglob("*") if p.is_socket()])), real(launch, first=first))[1])
    await managed_browser.preview("https://example.com")
    _placed(launched[0])
    calls = FAKES["calls"]
    assert calls[0] == ("browser_navigate", {"url": "about:blank"}, None)
    assert calls[1] == ("browser_navigate", {"url": "https://example.com"}, 4242)
    # the first seal (with its socket) before the page; one after every call; one at the end
    assert seen[0][0] is True and len(seen[0][1]) == 1 and [first for first, _ in seen[1:]] == [False] * 4


# ── no profile reaches it (macOS seatbelt) ────────────────────────────────────────────────────────────────────────

_ATTACK = r"""
import errno, os, socket, sys
launch, work, data, home = sys.argv[1:5]
sock = os.path.join(launch, "s", "browser", "b.sock")
def out(label, call):
    try:
        call()
        print(label, "OK", flush=True)
    except OSError as exc:
        print(label, errno.errorcode.get(exc.errno, "ERR"), flush=True)
def connect(path, cwd):
    def go():
        os.chdir(cwd)
        s = socket.socket(socket.AF_UNIX)
        s.connect(path)
    return go
out("connect", connect(os.path.relpath(sock, os.path.dirname(data)), os.path.dirname(data)))
def through_a_link():
    os.symlink(os.path.dirname(sock), os.path.join(work, "to-socket"))     # a link in its own folder to the socket's
    connect(os.path.join("to-socket", "b.sock"), work)()
out("connect-through-a-link", through_a_link)
out("hard-link-out", lambda: os.link(sock, os.path.join(work, "linked.sock")))
out("rename-out", lambda: os.rename(sock, os.path.join(work, "moved.sock")))
out("unlink", lambda: os.unlink(sock))
for name, folder in (("browser", os.path.join(launch, "s", "browser")), ("s", os.path.join(launch, "s")),
                     ("launch", launch), ("browser_launch", os.path.dirname(launch)), ("data", data)):
    out("rename-" + name, lambda folder=folder: os.rename(folder, folder + "-moved"))
above = os.path.dirname(data)
while len(above) >= len(home):                              # every folder above Arslan's data, up to the home folder
    label = "rename-" + os.path.relpath(above, os.path.dirname(home)).replace(" ", "_")
    out(label, lambda above=above: os.rename(above, above + "-x"))
    above = os.path.dirname(above)
out("plant", lambda: os.symlink(work, os.path.join(os.path.dirname(launch), "planted", "s")))
out("plant-base", lambda: os.symlink(work, os.path.join(data, "browser_launch2")))
ctl = os.path.join(work, "ctl", "c.sock")
if os.path.exists(ctl):
    out("control-connect", connect("c.sock", os.path.dirname(ctl)))
    out("control-rename", lambda: os.rename(ctl, os.path.join(work, "ctl", "moved.sock")))
"""

_REFUSED = {"EPERM", "EACCES"}


def _profile(kind: str, home: Path, work: Path, tmp: Path) -> str:
    if kind in ("commands, a work folder holding the data", "commands, a work folder inside the data"):
        return command_sandbox.commands_profile(work, temp=tmp / "temp", proxy_port=41999, bound_ports=[],
                                                system_proxies=[], cache=tmp / "cache")
    if kind == "the outside floor":
        return command_sandbox.minimal_profile()
    if kind == "an MCP server granted the folder holding the data":
        return capability_sandbox.profile(root=tmp / "mcp", folders=[str(home)], network=False,
                                          read=[sys.base_prefix, sys.prefix], cache=tmp / "mcp-cache")
    return code_sandbox.computation_profile(sys.executable, work)


_KINDS = ["commands, a work folder holding the data", "commands, a work folder inside the data", "the outside floor",
          "an MCP server granted the folder holding the data", "computation"]


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("kind", _KINDS)
def test_no_profile_reaches_the_socket_or_moves_a_folder_above_it(tmp_path, monkeypatch, kind):
    """The review's moves, from each kind of profile Arslan builds, against a stand-in socket where the MCP binds it:
    connect, link or rename it out, unlink it, rename each folder above it, plant a link where a folder would go. A
    stand-in socket in the process's own folder shows the same calls work there (where it may write)."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    home = (tmp_path / "h").resolve()
    data = home / "Library" / "Application Support" / "Arslan"
    data.mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(bp, "_swept", True)
    for name in ("temp", "cache", "mcp", "mcp-cache"):
        (tmp_path / name).mkdir()
    work = {"commands, a work folder holding the data": home, "commands, a work folder inside the data": data / "w",
            "the outside floor": home, "an MCP server granted the folder holding the data": home,
            "computation": tmp_path / "compute"}[kind]
    work.mkdir(exist_ok=True)
    fake, stand_in = FakeBind(), socket.socket(socket.AF_UNIX)
    try:
        with bp.launch_folder() as launch:
            (launch.parent / "planted").mkdir()
            fake.bind(SimpleNamespace(cwd=str(launch), env={"PWTEST_SOCKETS_DIR": "s",
                                                             "PWTEST_SERVER_REGISTRY": str(launch / "r")}))
            os.rename(next((launch / "s" / "browser").iterdir()), launch / "s" / "browser" / "b.sock")
            control = kind != "commands, a work folder inside the data"
            if control:
                (work / "ctl").mkdir()
                here = os.getcwd()
                os.chdir(work / "ctl")
                try:
                    stand_in.bind("c.sock")
                finally:
                    os.chdir(here)
                stand_in.listen(1)
            profile = tmp_path / "p.sb"
            profile.write_text(_profile(kind, home, work, tmp_path))
            ran = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _ATTACK,
                                  str(launch), str(work), str(data), str(home)], capture_output=True, text=True,
                                 cwd=work,
                                 timeout=60)
            still = (launch / "s" / "browser" / "b.sock").is_socket()
    finally:
        fake.close()
        stand_in.close()
    seen = dict(line.split(" ", 1) for line in ran.stdout.splitlines())
    assert ran.returncode == 0 and seen, ran.stderr
    attacks = {k: v for k, v in seen.items() if not k.startswith("control")}
    assert all(v in _REFUSED for v in attacks.values()), (kind, attacks)
    assert still
    if control:
        assert seen["control-rename"] == "OK", seen          # it may move files where it writes
    if kind == "the outside floor":
        assert seen["control-connect"] == "OK", seen         # and the floor connects to sockets elsewhere


# ── SMART-8: Arslan's own Trash move never takes it ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("target", ["the socket's folder", "the launch folder", "the folder of launch folders"])
def test_the_trash_move_refuses_a_browsers_launch_folder(launch, target):
    from server.services import delete_to_trash
    path = {"the socket's folder": launch / "s", "the launch folder": launch,
            "the folder of launch folders": launch.parent}[target]
    path.mkdir(exist_ok=True)
    assert delete_to_trash.touches_protected(path)
    assert "Arslan's own data" in delete_to_trash._refusal(delete_to_trash.plan(f"rm -rf '{path}'"), path)


# ── the copies a profile opens: saved outputs only ────────────────────────────────────────────────────────────────

@pytest.fixture
def outputs(tmp_path, monkeypatch):
    from server.services import tool_outputs
    folder = (tmp_path / "data" / "tool_outputs").resolve()
    folder.mkdir(parents=True)
    monkeypatch.setattr(tool_outputs, "outputs_dir", lambda create=False: folder)
    return folder


def test_a_saved_output_is_opened_by_its_real_path(outputs):
    (outputs / "a.txt").write_text("x")
    assert command_sandbox.given_copies([outputs / "a.txt"]) == [outputs / "a.txt"]
    assert command_sandbox.given_copies([outputs / "gone.txt"]) == []          # deleted since it was given


@pytest.mark.parametrize("copy", ["elsewhere", "a link in the folder", "a link to a saved output",
                                  "a folder in the folder", "deeper"])
def test_a_copy_that_isnt_a_saved_output_is_refused(outputs, tmp_path, copy):
    """#1156 (the audit's C): a profile opens only saved outputs, never another file in Arslan's data, such as a
    browser's launch folder: by `lstat` a regular file, by real path directly in the outputs folder."""
    target = tmp_path / "data" / "browser_launch" / "tmpx" / "s"
    target.parent.mkdir(parents=True)
    target.write_text("x")
    path = {"elsewhere": target, "a link in the folder": outputs / "link.txt", "a link to a saved output": None,
            "a folder in the folder": outputs / "sub", "deeper": outputs / "sub" / "b.txt"}[copy]
    if copy == "a link in the folder":
        path.symlink_to(target)
    elif copy == "a link to a saved output":
        (outputs / "saved.txt").write_text("x")
        path = outputs / "to-saved.txt"
        path.symlink_to(outputs / "saved.txt")
    elif copy == "a folder in the folder":
        path.mkdir()
    elif copy == "deeper":
        path.parent.mkdir()
        path.write_text("x")
    with pytest.raises(ValueError):
        command_sandbox.given_copies([path])
    with pytest.raises(ValueError):
        command_sandbox.minimal_profile(copies=[path])


def test_an_undo_never_moves_a_folder_that_holds_arslans_data(tmp_path, monkeypatch):
    """#1156 (the audit's F, the "holds" case): checkpoints' undo moves to the Trash what a run made; a folder above
    Arslan's data (where the browsers' sockets live) is refused, whatever the run recorded."""
    from server.services import checkpoints
    data = tmp_path / "work" / "made" / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    with pytest.raises(OSError):
        checkpoints._trash_inside(tmp_path / "work", "made")
    assert data.is_dir()


@pytest.fixture
def scratch_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def test_the_trash_move_refuses_what_is_inside_arslans_data(tmp_path, monkeypatch, scratch_home):
    from server.services import delete_to_trash
    data = Path(os.path.realpath(tmp_path)) / "Arslan"
    (data / "browser_launch").mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    folder = os.open(data, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            delete_to_trash.into_trash(folder, "browser_launch")
    finally:
        os.close(folder)
    assert (data / "browser_launch").is_dir() and not list((scratch_home / ".Trash").glob("*"))


def test_what_changed_between_the_check_and_the_move_goes_back(tmp_path, monkeypatch, scratch_home):
    """The entry checked is the entry moved: one swapped in after the check is put back, and nothing is moved."""
    from server.services import delete_to_trash
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    work = Path(os.path.realpath(tmp_path)) / "work"
    work.mkdir()
    (work / "x").write_text("checked")
    (work / "other").write_text("swapped in")
    real = delete_to_trash._rename_excl
    swapped = []

    def swap_first(src, name, dst, target):
        if not swapped:
            swapped.append(True)
            os.rename(work / name, work / "checked-aside")
            os.rename(work / "other", work / name)
        return real(src, name, dst, target)
    monkeypatch.setattr(delete_to_trash, "_rename_excl", swap_first)
    folder = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            delete_to_trash.into_trash(folder, "x")
    finally:
        os.close(folder)
    assert (work / "x").read_text() == "swapped in" and not list((scratch_home / ".Trash").glob("*"))


def _swap(a: Path, b: Path) -> None:
    """Exchange two names at once (renamex_np RENAME_SWAP), as the racing process does."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.renamex_np(os.fsencode(a), os.fsencode(b), 2) == 0, os.strerror(ctypes.get_errno())


@pytest.fixture
def swappable(tmp_path, monkeypatch, scratch_home):
    """Arslan's data in S; the run's own folder `work/p/<its name>`; `work/q` a link to S."""
    S = Path(os.path.realpath(tmp_path))
    data = S / "Arslan"
    (data / "agent_browser").mkdir(parents=True)
    (data / "agent_browser" / "Cookies").write_text("session")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    work = S / "work"
    (work / "p" / data.name).mkdir(parents=True)
    os.symlink(S, work / "q")
    return data, work


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
@pytest.mark.parametrize("mover", ["checkpoint undo", "SMART-8", "SMART-8, after its folder is opened"])
def test_a_folder_swapped_between_the_check_and_the_move_never_moves_arslans_data(swappable, monkeypatch, mover):
    """#1158 audit (deterministic): the swap is made at a fixed seam between the check and the move, not raced. The
    old movers moved Arslan's data every time; now what moves is decided through the folder held from the check."""
    from server.services import checkpoints, delete_to_trash
    data, work = swappable
    flip = lambda: _swap(work / "p", work / "q")                    # noqa: E731
    if mover == "checkpoint undo":                                  # after every check, before the move
        name = checkpoints._trash_name
        monkeypatch.setattr(checkpoints, "_trash_name", lambda n: (flip(), name(n))[1])
    else:
        real, calls = delete_to_trash.touches_protected, []
        swap_at = 1 if mover == "SMART-8" else 2                    # 2: inside the move, once its folder is held

        def checked(path):
            verdict = real(path)
            calls.append(path)
            if len(calls) == swap_at:
                flip()
            return verdict
        monkeypatch.setattr(delete_to_trash, "touches_protected", checked)
    try:
        if mover == "checkpoint undo":
            checkpoints._trash_inside(work, f"p/{data.name}")
        else:
            delete_to_trash.move(f"rm -rf {work}/p/{data.name}", Path("/"))
    except OSError:
        pass
    assert data.is_dir() and (data / "agent_browser" / "Cookies").read_text() == "session"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_hooks_folder_swapped_before_the_quarantine_never_moves_arslans_keys(tmp_path, monkeypatch, scratch_home):
    """#1158 audit, the other movers: git_config_guard quarantines a new hook from a hooks folder in the work folder,
    which a leftover process may write. Named as Arslan's keys folder, with the hooks folder swapped for a link to the
    home folder just before the move: the old move by path took ~/.arslan; through descriptors it is refused."""
    from server.services import git_config_guard
    keys = scratch_home / ".arslan"
    keys.mkdir()
    (keys / "secret_key").write_text("key")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_config_guard, "QUARANTINE", tmp_path / "box")
    work = Path(os.path.realpath(tmp_path)) / "work"
    (work / "hooks" / ".arslan").mkdir(parents=True)              # the run's own "hook"
    os.symlink(os.path.realpath(scratch_home), work / "elsewhere")
    listdir = os.listdir

    def swap_then_list(path):
        if Path(path).parent == tmp_path / "box" and not getattr(swap_then_list, "done", False):
            swap_then_list.done = True
            _swap(work / "hooks", work / "elsewhere")
        return listdir(path)
    monkeypatch.setattr(git_config_guard.os, "listdir", swap_then_list)
    try:
        git_config_guard._quarantine(work / "hooks" / ".arslan", [])
    except OSError:
        pass
    assert (keys / "secret_key").read_text() == "key"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="renamex_np is macOS-only")
def test_a_folder_swapped_for_a_link_elsewhere_is_refused_not_followed(tmp_path, monkeypatch, scratch_home):
    """#1158 audit: a link at any component is refused, not followed, wherever it leads: swapped for a link to an
    unrelated folder holding an item of the same name, nothing there moves (and nothing here)."""
    from server.services import delete_to_trash
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    S = Path(os.path.realpath(tmp_path))
    (S / "work" / "p" / "x").mkdir(parents=True)
    (S / "unrelated" / "x").mkdir(parents=True)
    os.symlink(S / "unrelated", S / "work" / "q")
    real, done = delete_to_trash.touches_protected, []

    def checked(path):
        verdict = real(path)
        if not done:
            done.append(True)
            _swap(S / "work" / "p", S / "work" / "q")
        return verdict
    monkeypatch.setattr(delete_to_trash, "touches_protected", checked)
    out = delete_to_trash.move(f"rm -rf {S}/work/p/x", Path("/"))
    assert not out["ok"] and (S / "unrelated" / "x").is_dir() and (S / "work" / "q" / "x").is_dir()


_SWAPPER = r"""
import ctypes, os, sys, time
libc = ctypes.CDLL(None, use_errno=True)
swap = libc.renamex_np
swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
until, n = time.time() + float(sys.argv[1]), 0
while time.time() < until:
    n += swap(b"p", b"q", 2) == 0                           # RENAME_SWAP: `p` a real folder, then a link
print(n, flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and renamex_np are macOS-only")
@pytest.mark.parametrize("mover", ["checkpoint undo", "SMART-8"])
def test_a_swapped_folder_never_makes_a_trash_move_take_arslans_data(tmp_path, monkeypatch, mover):
    """#1158 review P2: a process under the real commands profile swaps the run's folder `p` with a link to the folder
    that holds Arslan's data, while Arslan moves `p/<data's name>` (the run's own folder) to the Trash, again and again.
    Both movers checked the path, then moved by path: the data went to the Trash on the 3rd to 14th try. Now each move
    is decided and made through the folder it opened: the run's own folder moves, Arslan's data never does."""
    from server.services import checkpoints, delete_to_trash
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    S = Path(os.path.realpath(tmp_path))
    monkeypatch.setenv("HOME", str(S / "home"))              # its Trash is the test's
    (S / "home").mkdir()
    data = S / "Arslan"
    (data / "agent_browser").mkdir(parents=True)
    (data / "agent_browser" / "Cookies").write_text("session")
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    work = S / "work"
    (work / "p" / data.name).mkdir(parents=True)
    os.symlink(S, work / "q")                               # the folder that holds Arslan's data
    real = os.open(work / "p", os.O_RDONLY | os.O_DIRECTORY)
    for name in ("temp", "cache"):
        (S / name).mkdir()
    profile = S / "swapper.sb"
    profile.write_text(command_sandbox.commands_profile(work, temp=S / "temp", offline=True, cache=S / "cache"))
    seconds = 8.0
    swapper = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _SWAPPER,
                                str(seconds)], cwd=work, stdout=subprocess.PIPE, text=True)
    import time
    moved = tries = 0
    until = time.time() + seconds - 1
    try:
        time.sleep(0.3)
        while time.time() < until and data.exists():
            tries += 1
            try:
                if mover == "checkpoint undo":
                    checkpoints._trash_inside(work, f"p/{data.name}")
                    moved += 1
                else:
                    moved += bool(delete_to_trash.move(f"rm -rf {work}/p/{data.name}", Path("/"))["ok"])
            except OSError:
                pass
            try:
                os.mkdir(data.name, dir_fd=real)            # the run's own folder, made again
            except FileExistsError:
                pass
    finally:
        swaps = int(swapper.communicate(timeout=60)[0].strip() or 0)
        os.close(real)
    assert data.exists() and (data / "agent_browser" / "Cookies").read_text() == "session", (tries, moved)
    assert swaps > 1000 and moved > 0, (swaps, tries, moved)  # the race ran, and moves happened


def test_a_file_tool_write_never_takes_a_folder_that_holds_arslans_data(tmp_path, monkeypatch):
    """#1158 P3-7 (defensive: no file tool moves a folder today): a write at a folder above Arslan's data is refused;
    a read of it (listing a work folder that holds the data) is not."""
    from server.services import workspace_paths
    data = tmp_path / "above" / "Arslan"
    data.mkdir(parents=True)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    with pytest.raises(workspace_paths.ArslanData):
        workspace_paths._refuse_arslan_data(tmp_path / "above", "above", [tmp_path], verb="write")
    workspace_paths._refuse_arslan_data(tmp_path / "above", "above", [tmp_path], verb="read")


# ── what can reach a socket, and what starts processes ────────────────────────────────────────────────────────────

_SERVER = Path(__file__).resolve().parents[2] / "server"


def test_no_server_code_connects_to_a_unix_socket_but_hands_fixed_one():
    """#1156 (the audit's F): a server-side Unix socket client at a path a model could steer would reach the browser's
    socket. Today the only one is Hands' own (`hands_client`, a fixed path in Arslan's data)."""
    found = {str(p.relative_to(_SERVER.parent)) for p in _SERVER.rglob("*.py")
             if re.search(r"open_unix_connection|AF_UNIX|\buds=|UnixConnector|unix_socket", p.read_text())}
    assert found == {"server/services/hands_client.py"}


#: #1156 (the audit's B/5): every place server code starts a process, and the profile it gets. The PR's table is this.
#: A new one fails the test below until it is listed here, with its profile.
STARTERS = {
    "server/api/files.py": (1, "open of a file the user clicks: no profile (the user's own click)"),
    "server/api/workspace.py": (1, "open of the work folder the user clicks: no profile (the user's own click)"),
    "server/mcp/proxy_resolve.py": (1, "a fixed system tool reading the proxy settings"),
    "server/mcp/session.py": (1, "MCP servers: an installed one under the capability profile; a hand-added one "
                                 "with no profile (the user's own configuration)"),
    "server/mcp/spawn_env.py": (1, "the user's login shell, to read PATH: no profile (the user's own rc files)"),
    "server/registry/hands_tools.py": (2, "Hands' AppleScript, Shortcuts and `open -a`: no profile, a card each"),
    "server/services/agent_browser.py": (1, "Arslan's own browser (the MCP, then Chromium's own sandbox)"),
    "server/services/artifact_validation.py": (1, "a fixed inspector: the computation profile"),
    "server/services/browser_reader.py": (2, "the reading-mode browser; /bin/ps for its descendants"),
    "server/services/capability_install.py": (1, "npm/pip with scripts off, for an install the user clicked"),
    "server/services/code_sandbox.py": (4, "run_python and skill scripts: the computation profile; dev-only pip"),
    "server/services/command_sandbox.py": (2, "fixed probes of seatbelt itself"),
    "server/services/file_reader.py": (1, "textutil on a file: a fixed tool"),
    "server/services/git_changes.py": (4, "git readers with hooks and fsmonitor off; gh"),
    "server/services/git_config_guard.py": (3, "git config readers in a scratch folder; /bin/chmod"),
    "server/services/hands_client.py": (1, "Arslan Hands, Arslan's own helper app"),
    "server/services/input_formats.py": (1, "ffprobe on a file: a fixed tool"),
    "server/services/lan_scan.py": (2, "fixed network readers"),
    "server/services/leftover_processes.py": (1, "a fixed process reader"),
    "server/services/managed_browser.py": (2, "the runtime's npm/playwright install; the page preview's browser"),
    "server/services/plugin_hook_runner.py": (1, "plugin hooks: the commands profile, offline"),
    "server/services/sandbox_proxy.py": (3, "lsof, scutil, ifconfig: fixed readers"),
    "server/services/ssh_exec.py": (1, "/usr/bin/ssh with its own profile (network only)"),
    "server/services/ssh_keys.py": (1, "ssh-keygen: a fixed tool"),
    "server/services/task_service.py": (1, "osacompile (compiles, runs nothing)"),
    "server/services/terminal_exec.py": (1, "run_command and verify: the commands profile; the floor outside it; no "
                                            "profile where seatbelt can't start, for an approved plain osascript or "
                                            "`shortcuts run`"),
    "server/services/video_input.py": (1, "ffmpeg on a file: a fixed tool"),
}

_START = re.compile(r"create_subprocess_exec\(|create_subprocess_shell\(|subprocess\.(?:Popen|run|check_output|call|"
                    r"check_call|getoutput|getstatusoutput)\(|\bos\.(?:exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?|system|"
                    r"popen|fork|forkpty)\(|\bpty\.spawn\(|\bstdio_client\(|open_process\(")


def test_every_place_server_code_starts_a_process_is_listed():
    found = {}
    for path in sorted(_SERVER.rglob("*.py")):
        count = len(_START.findall(path.read_text(encoding="utf-8")))
        if count:
            found[str(path.relative_to(_SERVER.parent))] = count
    assert found == {name: count for name, (count, _) in STARTERS.items()}


# ── the pinned runtime ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_pinned_runtime_is_the_one_the_socket_place_was_measured_on():
    """`PWTEST_SOCKETS_DIR` and `PWTEST_SERVER_REGISTRY` are Playwright's internal settings, and the relative bind and
    the bind-at-first-call were measured on these versions (2026-12-04). A new version must be measured again: the
    real-runtime test below, then this pin."""
    from server.services import managed_browser
    lock = json.loads((managed_browser.manifests() / "package-lock.json").read_text())
    packages = lock["packages"]
    assert packages["node_modules/@playwright/mcp"]["version"] == "0.0.80"
    assert packages["node_modules/playwright-core"]["version"] == "1.63.0-alpha-2026-08-31"


@pytest.mark.real_mcp
@pytest.mark.skipif(not os.environ.get("ARSLAN_TEST_BROWSER_RUNTIME"), reason="needs an installed browser runtime")
async def test_the_real_agent_browser_has_one_endpoint_and_it_has_no_name(tmp_path, monkeypatch):
    """On the installed runtime (`ARSLAN_TEST_BROWSER_RUNTIME`, read only; a scratch data folder; about:blank only): the
    browser is the headless shell; after startup its process tree holds no TCP listener and no Unix socket with a name;
    after the MCP closes and relaunches its browser, again none."""
    from server.services import agent_browser, managed_browser
    runtime = Path(os.environ["ARSLAN_TEST_BROWSER_RUNTIME"])
    data = Path("/private/tmp") / f"ab1156-{os.getpid()}"
    data.mkdir()
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(data))
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: runtime)
    monkeypatch.setattr(bp, "_swept", True)
    seen = {}
    import mcp.client.stdio as stdio
    real = stdio.stdio_client

    def watched(params):
        seen["launch"] = Path(params.args[2]).parent
        return real(params)
    monkeypatch.setattr(stdio, "stdio_client", watched)
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_navigate", {"url": "about:blank"})
        assert "chrome-headless-shell" in json.loads((runtime / ".ready.json").read_text())["browser"]
        launch = seen["launch"]
        tree = _tree(int((launch / "browser.pid").read_text()))
        # lsof still shows a socket's bound address after its name is gone: each must name nothing on disk now
        names = _unix_names(tree)
        assert names and all(not os.path.isabs(n) and not os.path.lexists(launch / n) for n in names), names
        assert not _tcp_listeners(tree)
        await worker.call("browser_close", {})                         # the MCP closes its browser ...
        await worker.call("browser_navigate", {"url": "about:blank#again"})    # ... and relaunches it here
        assert not [p for p in launch.rglob("*") if p.is_socket()]
        assert all(not os.path.lexists(launch / n) for n in _unix_names(_tree(int((launch / "browser.pid").read_text()))))
    finally:
        await worker.close()
        import shutil
        shutil.rmtree(data, ignore_errors=True)


def _tree(root: int) -> list[int]:
    rows = [line.split() for line in subprocess.run(["/bin/ps", "-axo", "pid=,ppid="], capture_output=True,
                                                    text=True).stdout.splitlines()]
    kids: dict[int, list[int]] = {}
    for pid, parent in rows:
        kids.setdefault(int(parent), []).append(int(pid))
    found, todo = [root], [root]
    while todo:
        for child in kids.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def _unix_names(pids) -> list[str]:
    out = subprocess.run(["/usr/sbin/lsof", "-a", "-U", "-Fn", "-p", ",".join(map(str, pids))], capture_output=True,
                         text=True).stdout
    return [line[1:] for line in out.splitlines() if line.startswith("n") and "/" in line and "->" not in line]


def _tcp_listeners(pids) -> list[str]:
    out = subprocess.run(["/usr/sbin/lsof", "-a", "-nP", "-iTCP", "-sTCP:LISTEN", "-p", ",".join(map(str, pids))],
                         capture_output=True, text=True).stdout
    return out.splitlines()[1:]
