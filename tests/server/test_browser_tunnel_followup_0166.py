"""The follow-up to #1149 (v0.1.66): its max review round 3 and the cloud audit's P2s.

- The start time a tunnel checks its browser's root against is the kernel's (`ps -o lstart`), not another field.
- The page preview's settings file is created new: never written through a name already there.
- A refused connection can't make the tunnel read the process table once per connection: the table is kept a moment,
  checks run one at a time, and past a queue of waiting checks a connection is refused unchecked.
- Launch folders an earlier start left (a SIGKILL) are swept at the first launch.
- The tunnel judges a literal it chains by name with `net_pin`'s check, as `pinned_request` does (#1148).
- A command Arslan reads that fell offline (Arslan's ports or the Mac's proxies unknown, or no proxy) is told so, as an
  unread one is; the flag that says so never reaches the model.
- The browsers' HOME (the preview's) and TMPDIR are in their private launch folder; Playwright's socket folder stays
  short, in /tmp (Unix socket paths).
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import browser_proxy as bp
from server.services import command_sandbox, peer_process, sandbox_profile, sandbox_proxy, terminal_exec
from tests.server import test_s2a3_wire as wire
from tests.server.test_s2a3_wire import STAND_IN, _cards, _gate, unread  # noqa: F401  (a fixture)
from tests.server.test_unread_loopback_review_0166 import _in_arslans_data, _stdio_fakes, served  # noqa: F401


# ── (a) the start time is the kernel's ────────────────────────────────────────────────────────────────────────────

def _lstart(pid: int) -> float:
    """`ps -o lstart`: when the process started, to the second, in local time."""
    out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout.strip()
    return time.mktime(time.strptime(out, "%a %b %d %H:%M:%S %Y"))


def _sleeper():
    before = time.time()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    return child, before, time.time()


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="libproc is macOS-only")
def test_the_start_time_is_the_kernels_on_macos():
    """Round 3: a mutant reading another field of `proc_bsdinfo` passed every test. Seconds and microseconds since the
    epoch, as `ps` reads them, within the spawn."""
    child, before, after = _sleeper()
    try:
        seconds, micro = peer_process.started(child.pid)
        assert seconds == _lstart(child.pid)
        assert int(before) <= seconds <= after and 0 <= micro < 1_000_000
        assert before - 1 <= seconds + micro / 1e6 <= after + 1
    finally:
        child.kill()
        child.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc is Linux-only")
def test_the_start_time_is_the_kernels_on_linux():
    """Clock ticks since boot, field 22 of /proc/<pid>/stat: with the boot time, the second `ps` reads."""
    with open("/proc/stat") as stat:
        boot = next(int(line.split()[1]) for line in stat if line.startswith("btime "))
    child, before, after = _sleeper()
    try:
        ticks, zero = peer_process.started(child.pid)
        at = boot + ticks / os.sysconf("SC_CLK_TCK")
        assert zero == 0 and abs(at - _lstart(child.pid)) <= 1
        assert before - 2 <= at <= after + 2
    finally:
        child.kill()
        child.wait()


# ── (b) the preview's settings file is created new ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("planted", ["a link to a file", "a dangling link", "a file"])
def test_a_launch_file_is_never_written_through_a_name_already_there(tmp_path, planted):
    target, path = tmp_path / "target", tmp_path / "browser.json"
    if planted == "a link to a file":
        target.write_text("keep")
        path.symlink_to(target)
    elif planted == "a dangling link":
        path.symlink_to(target)
    else:
        path.write_text("keep")
    with pytest.raises(FileExistsError):
        bp.write_launch_file(path, "{}")
    assert (target.read_text() if target.exists() else None) == ("keep" if planted == "a link to a file" else None)
    if planted == "a file":
        assert path.read_text() == "keep"


def test_a_launch_file_is_private(tmp_path):
    bp.write_launch_file(tmp_path / "browser.json", '{"a": 1}')
    assert (tmp_path / "browser.json").read_text() == '{"a": 1}'
    assert (tmp_path / "browser.json").stat().st_mode & 0o777 == 0o600


async def test_the_preview_never_writes_its_settings_through_a_planted_name(monkeypatch, tmp_path):
    from contextlib import contextmanager

    from server.services import managed_browser
    launched, _, json = _stdio_fakes(monkeypatch, managed_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(managed_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    target, launch = tmp_path / "target", tmp_path / "launch"
    launch.mkdir()
    target.write_text("keep")
    (launch / "browser.json").symlink_to(target)

    @contextmanager
    def planted():
        yield launch
    monkeypatch.setattr(bp, "launch_folder", planted)
    with pytest.raises(FileExistsError):
        await managed_browser._preview("https://example.com")
    assert target.read_text() == "keep" and launched == []


# ── (c) a refused connection doesn't read the process table each time ─────────────────────────────────────────────

_ASK = b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"


async def _ask(port: int) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(_ASK)
    await writer.drain()
    reply = await asyncio.wait_for(reader.read(200), 10)
    writer.close()
    return reply.split(b"\r\n")[0]


@pytest.fixture
def table(monkeypatch):
    """The process table, the pids, and the socket check, counted; the browser's root is alive and unchanged. Nothing
    is served: a connection that passes the check is stopped at the URL check."""
    seen = {"reads": 0, "holds": [], "held": False, "pids": frozenset({1})}

    def read():
        seen["reads"] += 1
        return {"read": seen["reads"]}

    def held(root, client, server, table=None):
        seen["holds"].append(table["read"])
        return seen["held"] if not callable(seen["held"]) else seen["held"](table)
    monkeypatch.setattr(peer_process, "table", read)
    monkeypatch.setattr(peer_process, "pids", lambda: seen["pids"])
    monkeypatch.setattr(peer_process, "held", held)
    monkeypatch.setattr(peer_process, "started", lambda pid: (1, 2))
    monkeypatch.setattr(bp, "validate_url", lambda url: (_ for _ in ()).throw(ValueError("stopped by the test")))
    now = [100.0]
    monkeypatch.setattr(bp, "_clock", lambda: now[0])
    seen["now"] = now
    return seen


async def test_a_flood_of_refusals_reads_the_table_once(table):
    """Round 3: each refusal read the whole process table (about 2 ms): a process a command left could keep the
    tunnel's thread busy. While no process started or ended, the table read for the first refuses the rest."""
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        for _ in range(40):
            assert (await _ask(tunnel.port)).startswith(b"HTTP/1.1 403")
    assert table["reads"] == 1 and len(table["holds"]) == 40 and tunnel.blocked == 40


async def test_a_process_started_since_has_the_table_read_at_once(table):
    """A browser process newer than the table (its network service, started at the first page) is served on a fresh
    read, however young the kept table: a process connecting every moment can't keep a table that lacks it (#1154
    review P3-4)."""
    table["held"] = lambda procs: procs["read"] >= 2
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        assert (await _ask(tunnel.port)).startswith(b"HTTP/1.1 403")          # refused: the first table lacks it
        table["pids"] = frozenset({1, 2})                                     # no time passes; a process started
        await _ask(tunnel.port)
    assert table["reads"] == 2 and table["holds"] == [1, 2] and tunnel.blocked == 2   # served, then the URL test


async def test_a_process_started_while_the_table_is_read_has_it_read_again(table, monkeypatch):
    """#1154 review round 2, mutant R4: the pids are listed before the table is read, so a process that starts in
    between (in the table's pids now, not the listing's) makes the next check read the table again."""
    def read():
        table["reads"] += 1
        table["pids"] = frozenset({1, 1 + table["reads"]})      # a process starts while the table is read
        return {"read": table["reads"]}
    monkeypatch.setattr(peer_process, "table", read)
    table["held"] = lambda procs: procs["read"] >= 2
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        assert (await _ask(tunnel.port)).startswith(b"HTTP/1.1 403")
        await _ask(tunnel.port)
    assert table["reads"] == 2 and table["holds"] == [1, 2]


async def test_a_table_older_than_a_moment_is_read_again(table):
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        await _ask(tunnel.port)
        table["now"][0] += bp._KEEP
        await _ask(tunnel.port)
    assert table["reads"] == 2 and table["holds"] == [1, 2]


async def test_a_kept_table_never_lets_a_connection_through(table):
    """#1154 review P1: a match on a kept table is decided on a table read then. Every connection let through had the
    table read for it."""
    table["held"] = True
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        for _ in range(3):
            await _ask(tunnel.port)
    assert table["reads"] == 3 and table["holds"] == [1, 1, 2, 2, 3]


_HOLDER = r"""
import socket, sys
sys.stdin.readline()
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=10)
s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
print(s.recv(200).split(b"\r\n")[0].decode(), flush=True)
"""


@pytest.mark.skipif(not (sys.platform == "darwin" or sys.platform.startswith("linux")), reason="no process table")
async def test_a_process_a_kept_table_names_as_the_browsers_is_refused(served):  # noqa: F811
    """The review's probe A, on the real process table: the kept table, half a second old, names an unrelated process
    as a child of the browser's root (as after it was given the pid of a browser helper that exited). Admitted before;
    refused now, since the table read for the check places it outside."""
    root = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        async with bp.PublicTunnel() as tunnel:
            tunnel.serve(root.pid)
            other = await asyncio.create_subprocess_exec(sys.executable, "-c", _HOLDER, str(tunnel.port),
                                                         stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
            live = peer_process.table()
            assert live[other.pid][0] != root.pid
            stale = {**live, other.pid: (root.pid, live[root.pid][1])}
            tunnel._table = (stale, peer_process.pids(), bp._clock() - 0.5)
            other.stdin.write(b"go\n")
            await other.stdin.drain()
            reply = (await asyncio.wait_for(other.stdout.readline(), 10)).decode()
            await other.wait()
    finally:
        root.kill()
        root.wait()
    assert reply.startswith("HTTP/1.1 403") and served == [] and tunnel.connections == 0


@pytest.mark.skipif(not (sys.platform == "darwin" or sys.platform.startswith("linux")), reason="no process table")
async def test_a_browser_process_newer_than_the_kept_table_is_served(served):  # noqa: F811
    """On the real process table: the table is kept (no time passes), then the browser starts a process, which
    connects. It isn't in the kept table; a process started since, so the table is read again and it is served."""
    from server.services import browser_proxy
    clock = browser_proxy._clock()
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(os.getpid())                     # this test is the browser's root; its child connects
        tunnel._table = (peer_process.table(), peer_process.pids(), clock)
        child = await asyncio.create_subprocess_exec(sys.executable, "-c", _HOLDER, str(tunnel.port),
                                                     stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        assert child.pid not in tunnel._table[0]
        child.stdin.write(b"go\n")
        await child.stdin.drain()
        await asyncio.wait_for(child.stdout.readline(), 10)
        await child.wait()
    assert served == ["https://example.com:443/"] and tunnel.connections == 1


async def test_checks_run_one_at_a_time_and_a_queue_past_the_cap_is_refused_unchecked(table, monkeypatch):
    """The checks run in threads of the server's shared pool: many at once would starve the rest of Arslan."""
    monkeypatch.setattr(bp, "_WAITING", 2)
    release, running, most = threading.Event(), [0], [0]
    lock = threading.Lock()

    def slow(procs):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        release.wait(10)
        with lock:
            running[0] -= 1
        return False
    table["held"] = slow
    async with bp.PublicTunnel() as tunnel:
        tunnel.serve(4242)
        asks = [asyncio.create_task(_ask(tunnel.port)) for _ in range(5)]
        done, _ = await asyncio.wait(asks, timeout=3)
        assert len(done) == 3 and all(task.result().startswith(b"HTTP/1.1 403") for task in done)
        release.set()
        replies = await asyncio.gather(*asks)
    assert all(reply.startswith(b"HTTP/1.1 403") for reply in replies)
    assert len(table["holds"]) == 2 and most[0] == 1


# ── (e) leftover launch folders ───────────────────────────────────────────────────────────────────────────────────

def _old(path: Path) -> Path:
    os.utime(path, (time.time() - 3600, time.time() - 3600))
    return path


@pytest.fixture
def data(monkeypatch, tmp_path):
    from server import config
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(bp, "_swept", False)
    return config.data_dir()


def _launch_and_sweep():
    with bp.launch_folder() as folder:
        bp._sweeper.join(10)
        assert not bp._sweeper.is_alive()
        return folder, {path.name for path in folder.parent.iterdir()}


def test_the_first_launch_sweeps_what_an_earlier_start_left(data, tmp_path):
    base = data / "browser_launch"
    base.mkdir(parents=True)
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    reused = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    left = base / "tmpleft"                                 # its browser is gone
    left.mkdir()
    (left / "browser.pid").write_text(f"{gone.pid}\n")
    (left / "browser.json").write_text("{}")
    again = base / "tmpreused"                              # its pid went to a process started since (P3-3)
    again.mkdir()
    (again / "browser.pid").write_text(f"{reused.pid}\n")
    _old(again / "browser.pid")
    unwritten = base / "tmpunwritten"                       # left before its pid was written, an hour ago
    unwritten.mkdir()
    piped = base / "tmppiped"                               # a FIFO for a pid file never hangs the sweep (P3-2)
    piped.mkdir()
    os.mkfifo(piped / "browser.pid")
    live = base / "tmplive"                                 # another copy of Arslan's running browser: kept
    live.mkdir()
    (live / "browser.pid").write_text(f"{os.getpid()}\n")
    for path in (left, again, unwritten, piped, live):
        _old(path)
    starting = base / "tmpstarting"                         # a launch that hasn't written its pid yet: kept
    starting.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (base / "link").symlink_to(outside)
    try:
        folder, names = _launch_and_sweep()
    finally:
        reused.kill()
        reused.wait()
    assert names == {"tmplive", "tmpstarting", folder.name}
    assert (outside / "keep").read_text() == "keep"
    later = base / "tmplater"                               # swept once per start, not at every launch
    later.mkdir()
    _old(later)
    with bp.launch_folder():
        pass
    assert later.exists() and live.exists()


def test_a_pid_file_that_is_a_fifo_reads_as_none(tmp_path):
    os.mkfifo(tmp_path / "browser.pid")
    found = []
    reader = threading.Thread(target=lambda: found.append(bp.read_root(tmp_path / "browser.pid")), daemon=True)
    reader.start()
    reader.join(5)
    assert found == [None]


def test_a_pid_file_that_is_a_folder_reads_as_none(tmp_path):
    """#1154 review round 2, mutant R6: a folder opens for reading and only its read fails; a regular file only."""
    (tmp_path / "browser.pid").mkdir()
    assert bp.read_root(tmp_path / "browser.pid") is None


def test_a_linked_launch_base_is_refused(data, tmp_path):
    """#1154 review P3-1: the sweep and the launch files never follow a link in Arslan's data to another folder."""
    outside = tmp_path / "outside"
    (outside / "tmpkeep").mkdir(parents=True)
    data.mkdir(parents=True)
    (data / "browser_launch").symlink_to(outside)
    with pytest.raises(RuntimeError), bp.launch_folder():
        pass
    assert [path.name for path in outside.iterdir()] == ["tmpkeep"]


def test_the_launch_base_is_made_private(data):
    (data / "browser_launch").mkdir(parents=True, mode=0o755)
    os.chmod(data / "browser_launch", 0o755)
    with bp.launch_folder():
        pass
    assert (data / "browser_launch").stat().st_mode & 0o777 == 0o700


async def test_the_agent_browsers_settings_are_created_in_its_launch_folder(monkeypatch, tmp_path):
    """#1154 review P3-7: as the preview's (claim 2), never written through a name in its profile's folder."""
    from server.services import agent_browser, managed_browser
    launched, _, json = _stdio_fakes(monkeypatch, agent_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    monkeypatch.setattr(agent_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    written = []
    real = bp.write_launch_file
    monkeypatch.setattr(bp, "write_launch_file", lambda path, text: (written.append(path), real(path, text)))
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        args = launched[0].args
        settings = Path(args[args.index("--config") + 1])
        assert written == [settings] and settings.parent == Path(args[2]).parent
        assert json.loads(settings.read_text())["browser"]["contextOptions"]["acceptDownloads"] is False
    finally:
        await worker.close()
    assert not (tmp_path / "ab" / "browser.json").exists()


# ── the literal check is net_pin's ────────────────────────────────────────────────────────────────────────────────

def test_the_tunnel_uses_net_pins_literal_check():
    """One check for both paths (#1148's helper), so the two can't drift apart; the tunnel's literal tests in
    test_browser_proxy.py are the behaviour."""
    assert not hasattr(bp, "_plain_literal_only")


# ── P2-3, P2-4: a read command that fell offline is told so; the flag never reaches the model ─────────────────────

@pytest.mark.parametrize("why", ["no proxy", "the profile offline"])
@pytest.mark.parametrize("unread_flag", [True, False], ids=["unread", "read"])
async def test_the_runner_says_when_a_run_fell_offline(tmp_path, monkeypatch, why, unread_flag):
    async def in_thread(build, *args, **kwargs):
        kwargs["decided"]["online"] = why != "the profile offline"
        return ["/usr/bin/env"]

    async def port():
        return None if why == "no proxy" else 41000
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    token = terminal_exec.UNREAD.set(unread_flag)
    try:
        result = await terminal_exec.run("true", cwd=tmp_path, sandbox=True)
        meant_offline = await terminal_exec.run("true", cwd=tmp_path, sandbox=True, offline=True)
    finally:
        terminal_exec.UNREAD.reset(token)
    assert result.get("fell_offline") is True and "fell_offline" not in meant_offline


class _ReadFellOffline(wire._Exec):
    async def execute(self, args):
        return {**await super().execute(args), "fell_offline": True}


async def test_a_read_run_that_fell_offline_is_told_so(monkeypatch):
    """Audit P2-3: a scutil timeout put a read command offline with no word of it. P2-4: a read command has no network
    note, and the flag was taken off the result only beside one."""
    monkeypatch.setattr(wire, "_Exec", _ReadFellOffline)
    _, result, _ = await _gate(monkeypatch, {"command": "ls"}, _cards([], True))
    assert result["network_note"] == command_gate.FELL_OFFLINE_NOTE
    assert "fell_offline" not in result


async def test_an_unread_run_that_fell_offline_is_told_so(unread, monkeypatch):  # noqa: F811
    monkeypatch.setattr(wire, "_Exec", _ReadFellOffline)
    _, result, _ = await _gate(monkeypatch, {"command": STAND_IN}, _cards([], True), asker=object())
    assert result["network_note"] == command_gate.UNREAD_FELL_OFFLINE_NOTE
    assert "fell_offline" not in result


def test_the_read_note_says_offline_and_not_unread():
    note = command_gate.FELL_OFFLINE_NOTE
    assert "offline" in note and "no network" in note and "can't fully read" not in note


# ── P2-5: the browsers' HOME and TMPDIR are in their private launch folder; only Playwright's socket stays in /tmp ──

def _browser_env(env, pidfile):
    """HOME (the preview's) and TMPDIR in the launch folder; the socket folder short, in /tmp: a Unix socket path is at
    most 104 bytes on macOS, and Playwright's own part of it is about 30."""
    assert _in_arslans_data(Path(env["TMPDIR"])) and Path(env["TMPDIR"]) == Path(pidfile).parent
    assert env["PWTEST_SOCKETS_DIR"].startswith("/tmp/arslan-") and len(env["PWTEST_SOCKETS_DIR"]) < 40
    # #1154 review P2: the folder the outside floor closes (`sandbox_profile.BROWSER_SOCKETS`)
    pattern = re.search(r'#"(.*)"', sandbox_profile.BROWSER_SOCKETS).group(1)
    # as macOS resolves it (/tmp is /private/tmp there, and seatbelt matches the resolved path; Linux CI has no link)
    assert re.match(pattern, "/private/tmp/" + Path(env["PWTEST_SOCKETS_DIR"]).name)


async def test_the_previews_home_and_temp_are_in_its_launch_folder(monkeypatch, tmp_path):
    from server.services import managed_browser
    launched, _, json = _stdio_fakes(monkeypatch, managed_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(managed_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    await managed_browser.preview("https://example.com")
    _browser_env(launched[0].env, launched[0].args[2])
    assert launched[0].env["HOME"] == launched[0].env["TMPDIR"]


async def test_the_agent_browsers_temp_is_in_its_launch_folder(monkeypatch, tmp_path):
    from server.services import agent_browser, managed_browser
    launched, _, json = _stdio_fakes(monkeypatch, agent_browser)
    monkeypatch.setattr(managed_browser, "status", lambda: {"ready": True})
    monkeypatch.setattr(managed_browser, "runtime_root", lambda: tmp_path)
    (tmp_path / ".ready.json").write_text(json.dumps({"browser": "/fake/pinned-browser"}))
    monkeypatch.setattr(agent_browser, "profile_dir", lambda: tmp_path / "ab" / "profile")
    monkeypatch.setattr(agent_browser.spawn_env, "resolve_command", lambda name: "/fake/" + name)
    worker = agent_browser._Worker()
    try:
        await worker.call("browser_snapshot", {})
        _browser_env(launched[0].env, launched[0].args[2])
    finally:
        await worker.close()


# ── #1154 review P2: the browsers' control socket is closed to a command let out of the sandbox ──────────────────────

_UNIX_CLIENT = r"""
import errno, os, socket, sys
for label, path in zip(sys.argv[1::2], sys.argv[2::2]):
    if label == "make a hard link":
        try:
            os.link(path, "hard.sock")
            path = "hard.sock"
        except OSError as exc:
            print(label, errno.errorcode.get(exc.errno), flush=True)
            continue
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(path)
        print(label, "CONNECTED", flush=True)
    except OSError as exc:
        print(label, errno.errorcode.get(exc.errno), flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
def test_the_outside_floor_closes_the_browsers_control_socket_at_its_path(tmp_path):
    """Measured by the review: from the outside floor, Playwright's client connected to the agent browser's socket,
    drove its page and read its cookies. Now a command under the floor can't connect to it at its own path (through
    /tmp, the resolved path, a relative path or a link to its folder), nor make a hard link to it itself ("make a hard
    link": only that the floor's own link is refused). A socket in another /tmp folder still connects (nothing wider is
    closed). Not tested here, and not held: a socket moved off the path by another actor (#1156)."""
    import shutil
    import socket
    import tempfile
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    folders = [Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp")) for prefix in ("arslan-ab-", "arslan-b-", "arslan-x-")]
    links = Path(tempfile.mkdtemp(prefix="t-", dir="/tmp"))
    servers = []
    try:
        for folder in folders:
            (folder / "browser").mkdir()
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(folder / "browser" / "b.sock"))
            server.listen(8)
            servers.append(server)
        (links / "l").symlink_to(folders[0])
        agent, preview, other = (str(folder / "browser" / "b.sock") for folder in folders)
        profile = tmp_path / "floor.sb"
        profile.write_text(command_sandbox.minimal_profile())
        work = tmp_path / "work"
        work.mkdir()
        ran = subprocess.run(
            ["/usr/bin/sandbox-exec", "-f", str(profile), sys.executable, "-I", "-c", _UNIX_CLIENT,
             "agent", agent, "resolved", os.path.realpath(agent), "relative", os.path.relpath(os.path.realpath(agent), work),
             "link", str(links / "l" / "browser" / "b.sock"), "make a hard link", agent, "preview", preview, "other", other],
            capture_output=True, text=True, cwd=work, timeout=60)
        listed = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(profile), "/bin/ls", str(folders[0])],
                                capture_output=True, text=True)
    finally:
        for server in servers:
            server.close()
        for folder in (*folders, links):
            shutil.rmtree(folder, ignore_errors=True)
    seen = dict(line.rsplit(" ", 1) for line in ran.stdout.splitlines())
    assert seen == {"agent": "EPERM", "resolved": "EPERM", "relative": "EPERM", "link": "EPERM",
                    "make a hard link": "EPERM",
                    "preview": "EPERM", "other": "CONNECTED"}, ran.stderr
    assert listed.returncode != 0 and "Operation not permitted" in listed.stderr
