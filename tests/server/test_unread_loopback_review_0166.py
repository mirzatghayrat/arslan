"""#1149's max review (v0.1.66, the user's decision on #1104): what loopback for every command opened beyond the
profile, and what closes it.

- A browser tunnel (`browser_proxy.PublicTunnel`) is a CONNECT proxy to any public :443 on a fresh loopback port,
  opened after a command started, so not in that command's denied ports. A process a command left running could
  find it and reach any site with no card. It now serves only its own browser's processes (`peer_process.held`).
- A command Arslan can't read leaves nothing running: its process group is ended when it returns.
- The Mac's proxy settings that can't be read are closed, not open, as Arslan's own ports are; an IPv6 proxy address
  in them is read with its brackets.
- When such a command ran offline after all (no proxy, or ports unknown), the model isn't told it ran online.
"""
from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import browser_proxy as bp
from server.services import command_sandbox, sandbox_proxy, terminal_exec
from tests.server import test_s2a3_wire as wire
from tests.server.test_s2a3_wire import STAND_IN, _cards, _gate, unread  # noqa: F401  (a fixture)


# ── the browser tunnel serves only its own browser ────────────────────────────────────────────────────────────────

_CLIENT = r"""
import socket, sys
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=10)
s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
print(s.recv(200).split(b"\r\n")[0].decode(), flush=True)
"""

#: A browser's tree: the root (what Arslan started) starts a child, which connects (Chromium's network service is a
#: descendant of the browser Playwright starts).
_ROOT = r"""
import subprocess, sys
subprocess.run([sys.executable, "-c", sys.argv[1], sys.argv[2]])
"""


@pytest.fixture
def served(monkeypatch):
    """The host each connection the tunnel served asked for; refused there, so nothing leaves this Mac."""
    hosts = []

    def validate(url):
        hosts.append(url)
        raise ValueError("stopped here by the test")
    monkeypatch.setattr(bp, "validate_url", validate)
    return hosts


async def _from(argv) -> str:
    proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, start_new_session=True)
    out, _ = await asyncio.wait_for(proc.communicate(), 30)
    return out.decode().strip()


async def test_the_tunnel_serves_a_process_of_its_browser(served):
    async with bp.PublicTunnel() as tunnel:
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", _ROOT, _CLIENT, str(tunnel.port),
                                                    stdout=asyncio.subprocess.PIPE, start_new_session=True)
        tunnel.serve(proc.pid)
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    assert served == ["https://example.com:443/"], out


async def test_the_tunnel_refuses_a_process_outside_its_browser(served):
    """The review's case: a process a command left running finds the tunnel's port and asks for any site."""
    browser = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        async with bp.PublicTunnel() as tunnel:
            tunnel.serve(browser.pid)
            reply = await _from([sys.executable, "-c", _CLIENT, str(tunnel.port)])
    finally:
        browser.kill()
        browser.wait()
    assert reply.startswith("HTTP/1.1 403") and served == [] and tunnel.blocked == 1


async def test_a_tunnel_whose_browser_isnt_named_yet_serves_nothing(served):
    async with bp.PublicTunnel() as tunnel:
        reply = await _from([sys.executable, "-c", _CLIENT, str(tunnel.port)])
    assert reply.startswith("HTTP/1.1 403") and served == []


async def test_the_launch_records_the_browsers_root(tmp_path):
    """The MCP SDK's stdio_client doesn't say its process's pid: the command it starts writes it first, and `exec`
    keeps it."""
    pidfile = tmp_path / "browser.pid"
    proc = await asyncio.create_subprocess_exec(*bp.recorded([sys.executable, "-c", "print('ran')"], pidfile),
                                                stdout=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    assert out == b"ran\n" and bp.read_root(pidfile) == proc.pid


@pytest.mark.parametrize("text", ["", "0", "1", "abc", "-5"])
def test_a_root_that_isnt_a_process_names_none(tmp_path, text):
    pidfile = tmp_path / "browser.pid"
    pidfile.write_text(text)
    assert bp.read_root(pidfile) is None
    assert bp.read_root(tmp_path / "missing.pid") is None


async def test_the_reader_names_its_browser_to_its_tunnel(monkeypatch, tmp_path):
    from tests.server import test_browser_reader as fakes
    calls, process = await fakes.fake_runtime(monkeypatch, tmp_path)
    session = await fakes.reader.create("conversation", None)
    try:
        assert session.proxy.root == process.pid
    finally:
        await session.close()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
async def test_a_command_in_the_sandbox_cant_use_a_tunnel_opened_after_it_started(tmp_path, served):
    """The review's measurement: base 200, now 403. The profile is built first (its denied ports read then), the tunnel
    opens after it, as a browser's does while a command or what it left runs; the browser is another process."""
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    work, temp = tmp_path / "work", tmp_path / "temp"
    work.mkdir()
    temp.mkdir()
    proxy = socket.socket()                                  # stands for Arslan's proxy: the run's own port
    proxy.bind(("127.0.0.1", 0))
    proxy.listen(1)
    prefix = command_sandbox.wrapper(work, temp=temp, proxy_port=proxy.getsockname()[1], unread=True)
    browser = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        if not prefix:
            pytest.skip("seatbelt can't start here")
        async with bp.PublicTunnel() as tunnel:
            tunnel.serve(browser.pid)
            reply = await _from([*prefix, "/usr/bin/python3", "-c", _CLIENT, str(tunnel.port)])
    finally:
        browser.kill()
        browser.wait()
        proxy.close()
        if prefix:
            command_sandbox.remove_profile(command_sandbox.profile_path(prefix))
            command_sandbox.release_pins(command_sandbox.profile_path(prefix))
    assert reply.startswith("HTTP/1.1 403") and served == [], reply


def _stdio_fakes(monkeypatch, module):
    """The MCP SDK's transport and session, faked: the launch writes a pid where `recorded` says, as /bin/sh would; the
    tunnels the module opens are kept."""
    import json
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    import mcp
    import mcp.client.stdio
    launched, tunnels = [], []

    @asynccontextmanager
    async def transport(params):
        launched.append(params)
        assert params.command == "/bin/sh" and params.args[0] == "-c"
        Path(params.args[2]).write_text("4242\n")
        yield None, None

    class Client:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def initialize(self): pass
        async def call_tool(self, name, args):
            if "filename" in args:
                Path(args["filename"]).write_text("page")
            return SimpleNamespace(isError=False, content=[])

    class Tunnel(bp.PublicTunnel):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            tunnels.append(self)

    monkeypatch.setattr(mcp.client.stdio, "stdio_client", transport)
    monkeypatch.setattr(mcp, "ClientSession", Client)
    monkeypatch.setattr(module, "PublicTunnel", Tunnel)
    return launched, tunnels, json


async def test_the_page_preview_names_its_browser_to_its_tunnel(monkeypatch, tmp_path):
    from server.services import managed_browser
    launched, tunnels, json = _stdio_fakes(monkeypatch, managed_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(managed_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    await managed_browser.preview("https://example.com")
    assert [t.root for t in tunnels] == [4242] and launched[0].args[3] == "/fake/node"
    # round 2: the pid file and the browser's settings in a private folder of Arslan's data, gone afterwards
    pidfile = Path(launched[0].args[2])
    settings = Path(launched[0].args[launched[0].args.index("--config") + 1])
    assert _in_arslans_data(pidfile) and settings.parent == pidfile.parent and not pidfile.parent.exists()


async def test_the_agent_browser_names_its_browser_to_its_tunnel(monkeypatch, tmp_path):
    from server.services import agent_browser, managed_browser
    launched, tunnels, json = _stdio_fakes(monkeypatch, agent_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    monkeypatch.setattr(agent_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        assert [t.root for t in tunnels] == [4242] and launched[0].args[3] == "/fake/node"
        assert _in_arslans_data(Path(launched[0].args[2]))
    finally:
        await worker.close()
    # round 2: its short folder for sockets and its launch folder go with it
    assert not Path(launched[0].env["TMPDIR"]).exists() and not Path(launched[0].args[2]).parent.exists()


def _in_arslans_data(path: Path) -> bool:
    from server import config
    return config.data_dir().resolve() in path.resolve().parents


# ── round 2: the pid file, a reused pid, the budget ───────────────────────────────────────────────────────────────

def test_the_launch_folder_is_private_in_arslans_data_and_goes():
    with bp.launch_folder() as folder:
        assert _in_arslans_data(folder) and (folder.stat().st_mode & 0o777) == 0o700
    assert not folder.exists()


@pytest.mark.parametrize("planted", ["a link to a file", "a dangling link", "a file"])
async def test_the_launch_never_writes_through_a_planted_pid_file(tmp_path, planted):
    """Max round 2: a command that could write the folder planted the pid file; /bin/sh, outside the sandbox, wrote a
    number through it. The launch refuses an existing name (noclobber) and doesn't start."""
    target, pidfile = tmp_path / "target", tmp_path / "browser.pid"
    if planted == "a link to a file":
        target.write_text("keep")
        pidfile.symlink_to(target)
    elif planted == "a dangling link":
        pidfile.symlink_to(target)
    else:
        pidfile.write_text("1234")
    proc = await asyncio.create_subprocess_exec(*bp.recorded([sys.executable, "-c", "print('ran')"], pidfile),
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    assert out == b"" and proc.returncode != 0
    assert (target.read_text() if target.exists() else None) == ("keep" if planted == "a link to a file" else None)
    if planted == "a file":
        assert pidfile.read_text() == "1234"


def test_a_root_is_never_read_through_a_link(tmp_path):
    (tmp_path / "elsewhere").write_text("4242")
    (tmp_path / "browser.pid").symlink_to(tmp_path / "elsewhere")
    assert bp.read_root(tmp_path / "browser.pid") is None


def test_a_process_start_is_read_and_a_gone_one_is_none():
    from server.services import peer_process
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        first = peer_process.started(child.pid)
        assert first is not None and first == peer_process.started(child.pid)
        assert peer_process.started(os.getpid()) not in (None, first)
    finally:
        child.kill()
        child.wait()
    assert peer_process.started(child.pid) is None


async def test_the_tunnel_refuses_once_its_browsers_pid_is_another_process(served, monkeypatch):
    """Max round 2: the browser's root exited and its pid went to another process; the tunnel is still open."""
    from server.services import peer_process
    async with bp.PublicTunnel() as tunnel:
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", _ROOT, _CLIENT, str(tunnel.port),
                                                    stdout=asyncio.subprocess.PIPE, start_new_session=True)
        tunnel.serve(proc.pid)
        real = peer_process.started
        monkeypatch.setattr(peer_process, "started", lambda pid: None if real(pid) is None else (1, 2))
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    assert served == [] and tunnel.blocked == 1, out


async def test_a_browser_whose_start_cant_be_read_is_never_served(served, monkeypatch):
    """A root that exited before it was named has no start time: nothing it named is served, whoever holds the pid."""
    from server.services import peer_process
    monkeypatch.setattr(peer_process, "started", lambda pid: None)
    monkeypatch.setattr(peer_process, "held", lambda root, client, server: True)
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(os.getpid())
        reply = await _from([sys.executable, "-c", _CLIENT, str(tunnel.port)])
    assert reply.startswith("HTTP/1.1 403") and served == []


async def test_refused_connections_dont_spend_the_browsers_budget(served):
    """Max round 2: 33 refusals locked the real browser out of a 32-connection tunnel."""
    browser = subprocess.Popen([sys.executable, "-c", _ROOT, _CLIENT, "0"], start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    browser.kill()
    browser.wait()
    async with bp.PublicTunnel(connection_limit=2) as tunnel:
        for _ in range(3):
            assert (await _from([sys.executable, "-c", _CLIENT, str(tunnel.port)])).startswith("HTTP/1.1 403")
        proc = await asyncio.create_subprocess_exec(sys.executable, "-c", _ROOT, _CLIENT, str(tunnel.port),
                                                    stdout=asyncio.subprocess.PIPE, start_new_session=True)
        tunnel.serve(proc.pid)
        await asyncio.wait_for(proc.communicate(), 30)
    assert served == ["https://example.com:443/"] and tunnel.connections == 1


# ── an unread command leaves nothing running ──────────────────────────────────────────────────────────────────────

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("unread_flag", [True, False], ids=["unread", "read"])
async def test_an_unread_run_ends_what_it_left_running(tmp_path, monkeypatch, unread_flag):
    """A stand-in sandbox prefix that adds nothing and no proxy, so only the end of the run is read."""
    async def in_thread(build, *args, **kwargs):
        return ["/usr/bin/env"]

    async def no_port():
        return None
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "port", no_port)
    token = terminal_exec.UNREAD.set(unread_flag)
    try:
        result = await terminal_exec.run("sleep 30 >/dev/null 2>&1 & echo $!", cwd=tmp_path, sandbox=True,
                                         timeout_s=20)
    finally:
        terminal_exec.UNREAD.reset(token)
    left = int(result["stdout"].strip())
    try:
        assert _alive(left) is not unread_flag
        # round 2: the model is told what was ended, and only then
        assert (terminal_exec.UNREAD_LEFT_NOTE in result.get("note", "")) is unread_flag
    finally:
        if _alive(left):
            os.kill(left, signal.SIGKILL)


async def test_an_unread_run_that_left_nothing_isnt_told_so(tmp_path, monkeypatch):
    async def in_thread(build, *args, **kwargs):
        return ["/usr/bin/env"]

    async def no_port():
        return None
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "port", no_port)
    token = terminal_exec.UNREAD.set(True)
    try:
        result = await terminal_exec.run("true", cwd=tmp_path, sandbox=True)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert terminal_exec.UNREAD_LEFT_NOTE not in result.get("note", "")


# ── the Mac's proxy settings ──────────────────────────────────────────────────────────────────────────────────────

def _scutil_says(monkeypatch, *, stdout="", returncode=0, raises=None):
    def run(argv, **kwargs):
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr="")
    monkeypatch.setattr(sandbox_proxy.subprocess, "run", run)
    for name in sandbox_proxy._PROXY_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("failure", ["timeout", "missing", "exit 1"])
def test_settings_that_cant_be_read_are_none(monkeypatch, failure):
    _scutil_says(monkeypatch, returncode=1 if failure == "exit 1" else 0,
                 raises={"timeout": subprocess.TimeoutExpired("scutil", 2), "missing": OSError("no scutil")}.get(
                     failure))
    assert sandbox_proxy.system_proxies() is None


def test_a_mac_with_no_proxy_set_has_none(monkeypatch):
    _scutil_says(monkeypatch, stdout="<dictionary> {\n  HTTPEnable : 0\n}\n")
    assert sandbox_proxy.system_proxies() == []


@pytest.mark.parametrize("unread_flag", [True, False], ids=["unread", "read"])
def test_with_the_macs_proxies_unknown_a_run_is_offline(tmp_path, monkeypatch, unread_flag):
    """Closed, not open: a proxy set on this Mac that can't be read can't be denied."""
    _scutil_says(monkeypatch, raises=subprocess.TimeoutExpired("scutil", 2))
    (tmp_path / "ws").mkdir()
    text = command_sandbox.commands_profile(tmp_path / "ws", proxy_port=41000, bound_ports=[8741], unread=unread_flag)
    assert "(deny network*)" in text and "localhost:*" not in text


def test_an_mcp_servers_profile_is_offline_too(tmp_path, monkeypatch):
    from server.services import capability_sandbox
    _scutil_says(monkeypatch, raises=subprocess.TimeoutExpired("scutil", 2))
    (tmp_path / "root").mkdir()
    text = capability_sandbox.profile(root=tmp_path / "root", folders=[], network=True, read=[], proxy_port=41000,
                                      bound_ports=[8741], cache=tmp_path / "cache")
    assert "localhost:*" not in text


@pytest.mark.parametrize("host", ["::1", "[::1]"])
def test_an_ipv6_proxy_on_this_mac_is_denied(monkeypatch, host):
    _scutil_says(monkeypatch, stdout=f"<dictionary> {{\n  HTTPEnable : 1\n  HTTPProxy : {host}\n"
                                     "  HTTPPort : 7890\n}\n")
    proxies = sandbox_proxy.system_proxies()
    assert proxies == ["http://[::1]:7890"]
    assert 7890 in sandbox_proxy.excluded_ports([], proxies, proxy_port=41000)


# ── what the model is told ────────────────────────────────────────────────────────────────────────────────────────

class _FellOffline(wire._Exec):
    async def execute(self, args):
        return {**await super().execute(args), "unread_offline": True}


async def test_an_unread_run_that_fell_offline_isnt_told_it_ran_online(unread, monkeypatch):  # noqa: F811
    monkeypatch.setattr(wire, "_Exec", _FellOffline)
    _, result, _ = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=object())
    note = result["network_note"]
    assert "offline" in note and "only sites the user approved" not in note and "localhost" not in note
    assert "unread_offline" not in result


@pytest.mark.parametrize("why", ["no proxy", "the profile offline"])
async def test_the_runner_says_when_an_unread_run_fell_offline(tmp_path, monkeypatch, why):
    """A stand-in sandbox prefix; the profile's decision (`decided`) as `commands_profile` makes it."""
    async def in_thread(build, *args, **kwargs):
        kwargs["decided"]["online"] = why != "the profile offline"
        return ["/usr/bin/env"]

    async def port():
        return None if why == "no proxy" else 41000
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    for flag in (True, False):
        token = terminal_exec.UNREAD.set(flag)
        try:
            result = await terminal_exec.run("true", cwd=tmp_path, sandbox=True)
        finally:
            terminal_exec.UNREAD.reset(token)
        assert result.get("unread_offline", False) is flag, (why, flag)


async def test_the_runner_says_nothing_when_an_unread_run_went_online(tmp_path, monkeypatch):
    async def in_thread(build, *args, **kwargs):
        kwargs["decided"]["online"] = True
        return ["/usr/bin/env"]

    async def port():
        return 41000
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    token = terminal_exec.UNREAD.set(True)
    try:
        result = await terminal_exec.run("true", cwd=tmp_path, sandbox=True)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert "unread_offline" not in result


@pytest.mark.parametrize("why", ["ports unknown", "settings unknown", "online"])
def test_the_profile_says_whether_it_went_online(tmp_path, monkeypatch, why):
    monkeypatch.setattr(sandbox_proxy, "listening_ports", lambda: None if why == "ports unknown" else [8741])
    monkeypatch.setattr(sandbox_proxy, "system_proxies", lambda: None if why == "settings unknown" else [])
    (tmp_path / "ws").mkdir()
    decided: dict = {}
    command_sandbox.commands_profile(tmp_path / "ws", proxy_port=41000, unread=True, decided=decided)
    assert decided == {"online": why == "online"}


def test_the_fell_offline_note_is_plain():
    assert "offline" in command_gate.UNREAD_FELL_OFFLINE_NOTE
