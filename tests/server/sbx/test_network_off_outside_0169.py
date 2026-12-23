"""v0.1.69: with the network off, a command outside the sandbox has no way to the network, its own or another's.

Refusing the command's own sockets left it the network of whatever would work for it. The offline outside floor is now
an allow list (`command_sandbox._network_off`). The online floor is unchanged.

Everything here talks to listeners of the test's own on 127.0.0.1. Nothing opens a window or an app: where trying
would, the kernel is asked what it would answer (`sandbox_check`). Each refusal has a control beside it that gets
through."""
from __future__ import annotations

import http.server
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path
from xml.parsers.expat import ExpatError

import pytest

from server.services import background_tasks, command_sandbox, sandbox_profile, terminal_exec
from server.services.sandbox_profile import NetworkMode

HOW = ["clicked", "full access, no click", "a stored grant, no click"]
MACH = ["com.apple.FSEvents", "com.apple.bsd.dirhelper", "com.apple.system.opendirectoryd.membership"]
ALLOWED = {"file-read*", "file-write*", "file-map-executable", "file-link", "file-revoke", "file-ioctl", "process*",
           "signal", "sysctl-read", "ipc-posix*", "ipc-sysv*", "pseudo-tty", "user-preference-read", "mach-lookup"}


def _floor(how: str, folder: Path, *, offline: bool = True) -> str:
    extra = {"clicked": {}, "full access, no click": {"no_launchctl": True},
             "a stored grant, no click": {"run_later_in": folder}}[how]
    return command_sandbox.minimal_profile(offline=offline, **extra)


# ── the text (every CI job) ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", HOW)
def test_with_the_network_off_the_floor_is_an_allow_list(tmp_path, how):
    lines = _floor(how, tmp_path).splitlines()
    assert lines[:2] == ["(version 1)", "(deny default)"]
    granted = {word for line in lines if line.startswith("(allow ") and "(" not in line[7:-1]
               for word in line[7:-1].split()}
    assert granted | {"mach-lookup"} == ALLOWED
    mach = [line for line in lines if line.startswith("(allow") and "mach" in line]
    assert mach == ["(allow mach-lookup " + " ".join(f'(global-name "{name}")' for name in MACH) + ")"]
    assert "(deny network*)" in lines and "(deny appleevent-send)" in lines


def test_its_services_and_devices_are_the_sandboxes_own_lists(tmp_path, monkeypatch):
    """One list each: a service or a device taken from the sandbox's is gone from this floor too."""
    monkeypatch.setitem(sandbox_profile.SYSTEM_MACH_SERVICES, "com.zz.added", (NetworkMode.NONE,))
    monkeypatch.setitem(sandbox_profile.SYSTEM_MACH_SERVICES, "com.zz.online", (NetworkMode.PROXY,))
    monkeypatch.setattr(sandbox_profile, "written_devices", lambda **kw: ['(literal "/dev/zz")'])
    monkeypatch.setattr(command_sandbox, "written_devices", sandbox_profile.written_devices)
    inside = sandbox_profile.default_deny_profile(network=NetworkMode.NONE)
    inside = inside if isinstance(inside, str) else inside.text()
    for text in (inside, _floor("clicked", tmp_path)):
        assert "com.zz.added" in text and "com.zz.online" not in text and "/dev/zz" in text


@pytest.mark.parametrize("how", HOW)
def test_the_online_floor_has_none_of_it(tmp_path, how):
    """Its whole text is pinned in test_sbx1_profile_texts.py::test_outside_floor; here, for every way out."""
    online, offline = (_floor(how, tmp_path, offline=o).splitlines() for o in (False, True))
    assert online[:3] == ["(version 1)", "(allow default)", "(deny appleevent-send)"]
    launchctl = next(line for line in offline if "launchctl" in line)
    rest = offline[offline.index("(deny appleevent-send)"):]
    rest.remove("(deny network*)")
    if how == "clicked":
        rest.remove(launchctl)
    assert online[2:] == rest


# ── the kernel (macOS with seatbelt only) ───────────────────────────────────────────────────────────────────────

macos = pytest.mark.skipif(sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists(),
                           reason="macOS with seatbelt only")
SWIFTC = shutil.which("swiftc")

TRANSFER = r'''
import Foundation
final class D: NSObject, URLSessionDownloadDelegate {
  func urlSession(_ s: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo l: URL) {}
  func urlSession(_ s: URLSession, task: URLSessionTask, didCompleteWithError e: Error?) {
    s.invalidateAndCancel(); print(e == nil ? "fetched" : "refused"); exit(e == nil ? 0 : 3) }
}
let system = CommandLine.arguments[1] == "system"
let c = system ? URLSessionConfiguration.background(withIdentifier: "arslan-test." + UUID().uuidString) : .ephemeral
let s = URLSession(configuration: c, delegate: D(), delegateQueue: nil)
s.downloadTask(with: URL(string: CommandLine.arguments[2])!).resume()
DispatchQueue.main.asyncAfter(deadline: .now() + 20) { print("nothing"); s.invalidateAndCancel()
  DispatchQueue.main.asyncAfter(deadline: .now() + 1) { exit(4) } }
dispatchMain()
'''


@pytest.fixture(scope="module")
def transfer(tmp_path_factory):
    """A program that fetches a page, itself ("own") or by asking the system to ("system")."""
    if SWIFTC is None:
        pytest.skip("no swiftc on this machine")
    folder = tmp_path_factory.mktemp("transfer")
    (folder / "t.swift").write_text(TRANSFER)
    subprocess.run([SWIFTC, "-o", "t", "t.swift"], cwd=folder, check=True, capture_output=True, timeout=300)
    return folder / "t"


@pytest.fixture
def site():
    """A web server of the test's own: (its address, the paths asked for)."""
    asked = []

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", asked
    server.shutdown()
    server.server_close()


@pytest.fixture
def listener():
    """A TCP listener of the test's own: (its port, how many connected). It hangs up on each."""
    server = socket.create_server(("127.0.0.1", 0))
    came = []

    def accept():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            came.append(1)
            conn.close()
    threading.Thread(target=accept, daemon=True).start()
    yield server.getsockname()[1], came
    server.close()


def _run(profile: str, argv: list, folder: Path, *, timeout: int = 60) -> subprocess.CompletedProcess:
    sb = folder / "floor.sb"
    sb.write_text(profile)
    for name in ("home", "tmp"):
        (folder / name).mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(folder / "home"), "TMPDIR": str(folder / "tmp"),
           "LANG": "en_US.UTF-8", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(sb), *map(str, argv)], cwd=folder, env=env, text=True,
                          capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, start_new_session=True)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("how", HOW)
def test_a_transfer_the_system_would_do_for_it_fetches_nothing(tmp_path, transfer, site, how):
    url, asked = site
    run = _run(_floor(how, tmp_path), [transfer, "system", url + "/offline"], tmp_path)
    assert run.returncode in (3, 4) and "fetched" not in run.stdout and asked == [], run.stdout + run.stderr


@pytest.mark.macos
@macos
def test_online_both_transfers_still_fetch(tmp_path, transfer, site):
    url, asked = site
    for who in ("own", "system"):
        run = _run(_floor("clicked", tmp_path, offline=False), [transfer, who, f"{url}/{who}"], tmp_path)
        assert run.returncode == 0, who + run.stdout + run.stderr
    assert asked == ["/own", "/system"]


@pytest.mark.macos
@macos
def test_its_own_transfer_fetches_nothing(tmp_path, transfer, site):
    url, asked = site
    run = _run(_floor("clicked", tmp_path), [transfer, "own", url + "/offline"], tmp_path)
    assert run.returncode in (3, 4) and asked == [], run.stdout + run.stderr


def _share(kind: str, port: int, at: Path) -> list:
    if kind == "nfs":
        options = f"vers=3,port={port},mountport={port},tcp,soft,retrycnt=0,timeo=10,retrans=1,deadtimeout=2"
        return ["/sbin/mount_nfs", "-o", options, "127.0.0.1:/zz", at]
    return ["/sbin/mount_smbfs", "-N", f"//guest:x@127.0.0.1:{port}/zz", at]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("kind", ["nfs", "smb"])
def test_a_network_share_is_never_reached(tmp_path, listener, kind):
    """The listener is no file server, so nothing is ever mounted: online the Mac connects to it, offline never."""
    port, came = listener
    at = tmp_path / "mnt"
    at.mkdir()
    for how in HOW:
        run = _run(_floor(how, tmp_path), _share(kind, port, at), tmp_path)
        assert run.returncode != 0 and came == [], how + run.stderr
    assert _run(_floor("clicked", tmp_path, offline=False), _share(kind, port, at), tmp_path).returncode != 0
    assert came, "the control never reached the listener"


@pytest.mark.macos
@macos
def test_launchctl_never_starts_even_after_a_click(tmp_path):
    """`launchctl version` only prints a line: whether it starts is the test."""
    for how in HOW:
        run = _run(_floor(how, tmp_path), ["/bin/launchctl", "version"], tmp_path)
        assert run.returncode == 71 and "Operation not permitted" in run.stderr, how + run.stderr
    assert _run(_floor("clicked", tmp_path, offline=False), ["/bin/launchctl", "version"], tmp_path).returncode == 0


#: What the kernel would answer this process for each question, without doing it (as corpus/service_probe.py asks).
ASK = """
import ctypes as C, json, os, sys
lib = C.CDLL("/usr/lib/libsandbox.dylib")
lib.sandbox_check.argtypes, lib.sandbox_check.restype = [C.c_int, C.c_char_p, C.c_int], C.c_int
quiet = C.c_int.in_dll(lib, "SANDBOX_CHECK_NO_REPORT").value
def ask(operation, kind, name):
    if not kind:
        return lib.sandbox_check(os.getpid(), operation.encode(), quiet)
    return lib.sandbox_check(os.getpid(), operation.encode(), kind | quiet, C.c_char_p(name.encode()))
print(json.dumps([ask(*q) for q in json.load(open(sys.argv[1]))]))
"""
PATH, NAME = 1, 2


def _answers(profile: str, questions: list, folder: Path) -> list[bool]:
    """Whether each question is refused."""
    (folder / "questions.json").write_text(json.dumps(questions))
    run = _run(profile, [sys.executable, "-I", "-c", ASK, folder / "questions.json"], folder)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert set(got) <= {0, 1}, got
    return [answer == 1 for answer in got]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("how", HOW)
def test_it_can_open_no_app_start_no_job_and_reach_no_hardware(tmp_path, how):
    operations = ["lsopen", "mach-register", "iokit-open-user-client", "file-mount", "system-socket",
                  "network-outbound", "network-bind", "network-inbound", "distributed-notification-post"]
    questions = [[operation, 0, None] for operation in operations]
    assert _answers(_floor(how, tmp_path), questions, tmp_path) == [True] * len(operations)
    assert _answers(_floor("clicked", tmp_path, offline=False), questions, tmp_path) == [False] * len(operations)
    both = [["job-creation", 0, None], ["appleevent-send", 0, None]]         # refused online too, as before
    assert _answers(_floor(how, tmp_path), both, tmp_path) == [True, True]


def _declared() -> set[str]:
    """Every service name this Mac's launchd jobs declare."""
    names = set()
    for folder in ("LaunchDaemons", "LaunchAgents"):
        for file in Path("/System/Library", folder).glob("*.plist"):
            try:
                names |= set(plistlib.loads(file.read_bytes()).get("MachServices") or {})
            except (OSError, ValueError, plistlib.InvalidFileException, ExpatError):
                continue
    return names


@pytest.mark.macos
@macos
@pytest.mark.parametrize("how", HOW)
def test_of_every_service_this_mac_has_only_the_listed_ones_answer(tmp_path, how):
    names = sorted(_declared() | set(MACH) | {"zz.arslan.not-a-service"})
    assert len(names) > 200
    refused = _answers(_floor(how, tmp_path), [["mach-lookup", NAME, name] for name in names], tmp_path)
    assert [name for name, no in zip(names, refused) if not no] == sorted(MACH)
    assert not any(_answers(_floor("clicked", tmp_path, offline=False),
                            [["mach-lookup", NAME, name] for name in names], tmp_path))


@pytest.mark.macos
@macos
def test_of_every_device_only_the_listed_ones_can_be_written(tmp_path):
    devices = sorted(f"/dev/{name}" for name in os.listdir("/dev") if not os.path.isdir(f"/dev/{name}"))
    questions = [["file-write-data", PATH, name] for name in devices]
    listed = re.compile(r"/dev/(null|zero|tty|ptmx|ttys[0-9]+)")
    refused = dict(zip(devices, _answers(_floor("clicked", tmp_path), questions, tmp_path)))
    links = {name for name in devices if os.path.islink(name)}           # /dev/stdout and stderr: judged as /dev/fd/…
    open_ones = {name for name, no in refused.items() if not no} - links
    assert open_ones == {name for name in devices if listed.fullmatch(name)} - links
    online = dict(zip(devices, _answers(_floor("clicked", tmp_path, offline=False), questions, tmp_path)))
    assert {name for name, no in online.items() if not no} - links > open_ones        # macOS itself holds the disks


#: Ordinary work that needs neither the network nor another program, as measured before and after.
WORKS = {
    "git": "git init -q r && cd r && echo a > a && git add a && git -c user.name=t -c user.email=t@example.com "
           "commit -qm m && git log --oneline | grep -q m && test -z \"$(git status --porcelain)\"",
    "files": "mkdir d && echo a > d/a && ln d/a d/b && mv d/b d/c && rm d/c && tar cf d.tar d && ditto d e && "
             "xattr -w zz 1 d/a && chmod 600 d/a && find . -name a | grep -q a",
    "shell": "cat <<'X' | sort | grep -q b && (sleep 5 & kill $!) && echo x > /dev/null && true\nb\na\nX",
    "osascript": "test \"$(osascript -e 'return 1')\" = 1",
    "plutil": "printf '{\"a\": 1}' > a.json && plutil -convert xml1 a.json",
    "textutil": "echo hi > a.txt && textutil -convert html a.txt && test -s a.html",
    "sqlite3": "sqlite3 a.db 'create table t(a); insert into t values(1); select a from t' | grep -q 1",
    "codesign": "cp /usr/bin/true ./t && codesign -f -s - ./t && codesign -v ./t",
    "a terminal of its own": "script -q /dev/null /bin/echo hi | grep -q hi",
}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("what", WORKS)
def test_ordinary_work_still_works(tmp_path, what):
    run = _run(_floor("clicked", tmp_path), ["/bin/bash", "-c", WORKS[what]], tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.macos
@macos
def test_python_still_works(tmp_path):
    code = ("import multiprocessing as m, subprocess\n"
            "if __name__ == '__main__':\n"
            "    with m.get_context('spawn').Pool(2) as p: assert p.map(abs, [-1, -2]) == [1, 2]\n"
            "    assert subprocess.check_output(['/bin/echo', 'ok']) == b'ok\\n'\n")
    (tmp_path / "p.py").write_text(code)
    run = _run(_floor("clicked", tmp_path), [sys.executable, "p.py"], tmp_path)
    assert run.returncode == 0, run.stderr


@pytest.mark.macos
@macos
@pytest.mark.skipif(SWIFTC is None, reason="no swiftc on this machine")
def test_a_swift_program_still_compiles(tmp_path):
    (tmp_path / "h.swift").write_text('print("built")\n')
    run = _run(_floor("clicked", tmp_path), [SWIFTC, "-o", "h", "h.swift"], tmp_path, timeout=300)
    assert run.returncode == 0 and os.access(tmp_path / "h", os.X_OK), run.stdout + run.stderr


@pytest.mark.macos
@macos
async def test_a_failure_the_terminal_tool_reports_says_the_network_was_off(tmp_path):
    out = await terminal_exec.run("defaults read zz.arslan.none", cwd=tmp_path, offline=True)
    assert out["ok"] is False and out["sandbox"] == "outside" and out["note"] == terminal_exec.NETWORK_OFF_NOTE
    online = await terminal_exec.run("defaults read zz.arslan.none", cwd=tmp_path)
    assert online["ok"] is False and "note" not in online
    plain = await terminal_exec.run("grep zz /dev/null", cwd=tmp_path, offline=True)
    assert plain["ok"] is False and "note" not in plain


# ── what the model is told (every CI job) ───────────────────────────────────────────────────────────────────────

OURS = "Even outside the sandbox a command cannot read or write Arslan's own data"


def _told(tmp_path, stderr: str, *, ask: bool = False, no_launchctl: bool = False, **more) -> str:
    result = {"ok": False, "exit_code": 1, "stdout": "", "stderr": stderr, "sandbox": "outside", "offline": True,
              **more}
    token = terminal_exec.ASK_NETWORK.set(ask)
    try:
        return terminal_exec.explain(result, cwd=tmp_path, closed=[], mode=result["sandbox"], timed_out=False,
                                     command="zz", no_launchctl=no_launchctl).get("note") or ""
    finally:
        terminal_exec.ASK_NETWORK.reset(token)


@pytest.mark.parametrize("stderr", [
    "curl: (6) Could not resolve host: example.test",
    "Error Domain=NSURLErrorDomain Code=-1 \"unknown error\"",
    "CoreSimulatorService connection became invalid.  Simulator services will no longer be available.",
    "Error: Domain 'com.example.zz' not found.",
    "hdiutil: create failed - Device not configured",
    "framework being unavailable: DiskArbitration",
    "No user exists for uid 501",
    "mount_nfs: can't mount / from 127.0.0.1 onto /tmp/m: Operation not permitted",
    "36:40: execution error: Can’t get application \"Reminders\". (-1728)",
    "zsh:1: operation not permitted: launchctl",
    "PermissionError: [Errno 1] Operation not permitted\n  sock.connect(address)",
])
def test_a_failure_that_reads_as_the_network_or_a_service_says_it_was_off(tmp_path, stderr):
    assert _told(tmp_path, stderr) == terminal_exec.NETWORK_OFF_NOTE
    assert _told(tmp_path, stderr, ask=True) == terminal_exec.NETWORK_OFF_ASK_NOTE


def test_the_sentence_says_how_it_ran_and_no_cause():
    for note in (terminal_exec.NETWORK_OFF_NOTE, terminal_exec.NETWORK_OFF_ASK_NOTE):
        assert note.startswith("This command ran with the network off, so it could reach neither the network nor "
                               "other apps' services") and note.count(". ") == 0 and "because" not in note
    assert "network: true" in terminal_exec.NETWORK_OFF_ASK_NOTE and "card" in terminal_exec.NETWORK_OFF_ASK_NOTE


@pytest.mark.parametrize("stderr", ["", "make: *** [all] Error 2", "error: type mismatch in connection.swift",
                                    "fatal: not a git repository"])
def test_a_failure_that_shows_neither_gets_no_note(tmp_path, stderr):
    assert _told(tmp_path, stderr) == ""


def test_a_refusal_that_could_be_either_gets_both(tmp_path):
    note = _told(tmp_path, "cat: /zz: Operation not permitted")
    assert note.startswith(OURS) and note.endswith(terminal_exec.NETWORK_OFF_NOTE)


@pytest.mark.parametrize("more", [{"offline": False}, {"ok": True, "exit_code": 0}, {"sandbox": "off"}])
def test_online_a_success_or_a_run_with_no_floor_never_says_it(tmp_path, more):
    assert "network off" not in _told(tmp_path, "curl: (6) Could not resolve host: example.test", **more)
    assert "network off" not in _told(tmp_path, "cat: /zz: Operation not permitted", **more)
    assert "network off" not in _told(tmp_path, "Failed to create PreventUserIdleSystemSleep assertion", **more)


def test_a_background_commands_end_note_says_it_too():
    for told in (terminal_exec.NETWORK_OFF_NOTE, terminal_exec.NETWORK_OFF_ASK_NOTE):
        assert background_tasks.fixed_told({"note": f"zz.example {told} zz"}) == told
    assert background_tasks.fixed_told({"note": "zz.example"}) is None and background_tasks.fixed_told({}) is None


async def test_it_offers_the_network_only_where_the_user_can_be_asked(execution_db, monkeypatch):
    from tests.server import test_s2a1_sandbox as s2a1
    seen = []

    class Exec(s2a1._NetExec):
        async def execute(self, args):
            seen.append((terminal_exec.OFFLINE.get(), terminal_exec.ASK_NETWORK.get()))
            return await super().execute(args)
    monkeypatch.setattr(s2a1, "_NetExec", Exec)

    async def ran(asker):
        await s2a1._after_outside_content(monkeypatch, "python3 collect.py", asker=asker, outside=True,
                                          cards=s2a1._UserClick(True))
        return seen.pop()
    assert await ran(s2a1._Asker()) == (True, True)
    token = terminal_exec.OFFLINE.set(True)                          # the run is wrapping up: nothing turns it on
    try:
        assert await ran(s2a1._Asker()) == (True, False)
    finally:
        terminal_exec.OFFLINE.reset(token)
    assert terminal_exec.ASK_NETWORK.get() is False


async def test_it_never_offers_the_network_with_nobody_to_ask_or_online():
    """The tool loop's own step: the network cut and no asker (an unattended run), with one, and online."""
    from server.orchestrator import command_gate, tool_execute
    from server.services import permissions
    from tests.server.test_b5_plan_mode_reads import _Turn
    from tests.server import test_s2a1_sandbox as s2a1
    seen = []

    class Exec:
        key = "run_command"

        async def execute(self, args):
            seen.append((terminal_exec.OFFLINE.get(), terminal_exec.ASK_NETWORK.get()))
            return {"ok": True, "exit_code": 0, "stdout": "", "stderr": ""}
    for asker, network in ((None, {"offline": True}), (s2a1._Asker(), {"offline": True}), (s2a1._Asker(), {})):
        plan = command_gate.CommandPlan(command="ls", run_outside=True, network=network)
        with permissions.asking_with(asker):
            await tool_execute.run_executor("run_command", {"command": "ls"}, Exec(), plan, None, _Turn())
        assert terminal_exec.ASK_NETWORK.get() is False                     # only for that call
    assert seen == [(True, False), (True, True), (False, False)]
