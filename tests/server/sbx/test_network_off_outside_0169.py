"""v0.1.69: with the network off, a command outside the sandbox has no way to the network, its own or another's.

Refusing the command's own sockets left it the network of whatever would work for it. The offline outside floor is now
an allow list (`command_sandbox._network_off`). The online floor is unchanged.

Everything here talks to listeners of the test's own on 127.0.0.1. Nothing opens a window or an app: where trying
would, the kernel is asked what it would answer (`sandbox_check`). Each refusal has a control beside it that gets
through."""
from __future__ import annotations

import asyncio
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

SILENT = '(deny process-exec ' + " ".join(f'(literal "{tool}")' for tool in command_sandbox.SILENT_TOOLS) + ")"
HOW = ["clicked", "full access, no click", "a stored grant, no click"]
LOOKUPS = ["com.apple.system.opendirectoryd.libinfo", "com.apple.sysmond"]            # on this floor only
MACH = ["com.apple.FSEvents", "com.apple.bsd.dirhelper", "com.apple.system.opendirectoryd.membership", *LOOKUPS]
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


def test_what_leaves_or_joins_the_sandboxes_lists_does_so_here_too(tmp_path, monkeypatch):
    """One list each, of services and of devices, for both. This floor has the two of `LOOKUPS` besides."""
    monkeypatch.setitem(sandbox_profile.SYSTEM_MACH_SERVICES, "com.zz.added", (NetworkMode.NONE,))
    monkeypatch.setitem(sandbox_profile.SYSTEM_MACH_SERVICES, "com.zz.online", (NetworkMode.PROXY,))
    monkeypatch.setattr(sandbox_profile, "written_devices", lambda **kw: ['(literal "/dev/zz")'])
    monkeypatch.setattr(command_sandbox, "written_devices", sandbox_profile.written_devices)
    inside = sandbox_profile.default_deny_profile(network=NetworkMode.NONE)
    inside = inside if isinstance(inside, str) else inside.text()
    for text in (inside, _floor("clicked", tmp_path)):
        assert "com.zz.added" in text and "com.zz.online" not in text and "/dev/zz" in text


def test_the_sandbox_itself_gets_neither_lookup(tmp_path):
    for offline in (True, False):
        text = command_sandbox.commands_profile(tmp_path, offline=offline)
        assert "opendirectoryd.membership" in text and not any(name in text for name in LOOKUPS)


@pytest.mark.parametrize("how", HOW)
def test_the_online_floor_has_none_of_it(tmp_path, how):
    """Its whole text is pinned in test_sbx1_profile_texts.py::test_outside_floor; here, for every way out."""
    online, offline = (_floor(how, tmp_path, offline=o).splitlines() for o in (False, True))
    assert online[:3] == ["(version 1)", "(allow default)", "(deny appleevent-send)"]
    launchctl = next(line for line in offline if "launchctl" in line)
    rest = offline[offline.index("(deny appleevent-send)"):]
    rest.remove("(deny network*)")
    rest.remove(SILENT)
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


#: What needs to know who the account is or which processes run. Git's identity is given where it isn't the question.
AS_T = "git -c user.name=t -c user.email=t@example.com -c gpg.format=ssh -c user.signingkey=$PWD/k.pub"
LOOKS_UP = {
    "a signed commit and tag": "ssh-keygen -q -t ed25519 -N '' -C t -f k && git init -q r && cd r && cp ../k* . && "
                               f"{AS_T} commit -qS --allow-empty -m m && {AS_T} tag -s v1 -m v1 && "
                               "git cat-file commit HEAD | grep -q 'BEGIN SSH SIGNATURE'",
    "a new ssh key": "ssh-keygen -q -t ed25519 -N '' -C t -f k && test -s k.pub",
    "a commit with no identity set": "git init -q r && cd r && git commit -q --allow-empty -m m",
    "getpwuid": f"{sys.executable} -I -c 'import os, pwd; assert pwd.getpwuid(os.getuid()).pw_uid == os.getuid()'",
    "whoami": "test \"$(whoami)\" != \"$(id -u)\"",
    "pgrep and pkill of its own child": "sleep 30 & test \"$(pgrep -P $$ sleep)\" = $! && pkill -P $$ sleep && "
                                        "! wait $!",
}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("what", LOOKS_UP)
def test_what_looks_up_the_account_or_the_processes_works(tmp_path, what):
    run = _run(_floor("clicked", tmp_path), ["/bin/bash", "-c", LOOKS_UP[what]], tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr


#: Every way a script asks for a host's address; each ends with 0 only when it got one.
RESOLVES = {
    "getaddrinfo": [sys.executable, "-I", "-c", "import socket; socket.getaddrinfo('example.com', 80)"],
    "gethostbyname": [sys.executable, "-I", "-c", "import socket; socket.gethostbyname('example.com')"],
    "dscacheutil": ["/bin/bash", "-c", "dscacheutil -q host -a name example.com | grep -q address"],
}


@pytest.mark.macos
@macos
def test_the_account_lookup_resolves_no_host_name(tmp_path):
    """example.com, on both floors: online each way gets its address, so offline it is the floor that refuses it."""
    ends = {offline: {way: _run(_floor("clicked", tmp_path, offline=offline), argv, tmp_path).returncode == 0
                      for way, argv in RESOLVES.items()} for offline in (True, False)}
    assert not any(ends[True].values()), ends
    if not any(ends[False].values()):
        pytest.skip("this machine resolves no host name itself")
    assert all(ends[False].values()), ends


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
    code = f"{sys.executable} -c 'import socket; socket.create_connection((\"127.0.0.1\", 9))'"
    out = await terminal_exec.run(code, cwd=tmp_path, offline=True)
    assert out["ok"] is False and out["sandbox"] == "outside" and terminal_exec.NETWORK_OFF_NOTE in out["note"]
    online = await terminal_exec.run(code, cwd=tmp_path)
    assert online["ok"] is False and "note" not in online
    for plain in ("grep zz /dev/null", "defaults read zz.arslan.none"):     # a setting that isn't there: a true answer
        out = await terminal_exec.run(plain, cwd=tmp_path, offline=True)
        assert out["ok"] is False and "note" not in out, plain


# ── tools that didn't say their service is closed ───────────────────────────────────────────────────────────────

#: Each with arguments that make no sound and touch nothing. `out.aiff` is written in the test's folder.
SILENT_ARGS = {"/usr/bin/mdfind": "-name zz-arslan-none", "/usr/bin/mdls": "/System/Library/CoreServices/Finder.app",
               "/usr/bin/mdimport": "-L", "/usr/bin/lsappinfo": "front", "/usr/bin/say": "-o out.aiff hello"}


def test_every_such_tool_is_here_and_named_in_each_closed_profile(tmp_path):
    assert set(SILENT_ARGS) == set(command_sandbox.SILENT_TOOLS)
    for how in HOW:
        assert SILENT in _floor(how, tmp_path).splitlines() and SILENT not in _floor(how, tmp_path, offline=False)
    for offline in (True, False):       # the sandbox closes those services online too
        assert SILENT in command_sandbox.commands_profile(tmp_path, offline=offline).splitlines()


@pytest.mark.macos
@macos
@pytest.mark.parametrize("where", ["in the sandbox", "in the sandbox, offline", "outside, offline"])
@pytest.mark.parametrize("tool", SILENT_ARGS)
def test_it_fails_with_the_kernels_words_in_a_script_too(tmp_path, tool, where):
    closed = (_floor("clicked", tmp_path) if where.startswith("outside")
              else command_sandbox.commands_profile(tmp_path, offline=where.endswith("offline")))
    name, args = Path(tool).name, SILENT_ARGS[tool]
    (tmp_path / "s.sh").write_text(f"#!/bin/bash\n{name} {args}\n")
    for argv in (["/bin/bash", "-c", f"{name} {args}"], ["/bin/bash", "-c", f"{tool} {args}"], ["/bin/bash", "s.sh"]):
        run = _run(closed, argv, tmp_path)
        assert run.returncode == 126 and f"{tool}: Operation not permitted" in run.stderr, run.stdout + run.stderr
    assert not (tmp_path / "out.aiff").exists()


@pytest.mark.macos
@macos
def test_a_tool_with_a_right_use_there_still_starts(tmp_path):
    """`mdutil -s` is wrong there, and `mdutil -t`, which finds a file by its number, is right: so it still starts."""
    (tmp_path / "a.txt").write_text("a")
    for closed in (_floor("clicked", tmp_path), command_sandbox.commands_profile(tmp_path, offline=True)):
        run = _run(closed, ["/usr/bin/mdutil", "-t", "/", (tmp_path / "a.txt").stat().st_ino], tmp_path)
        assert run.returncode == 0 and run.stdout.strip().endswith("/a.txt"), run.stdout + run.stderr


@pytest.mark.macos
@macos
def test_online_outside_it_still_starts(tmp_path):
    for tool, args in SILENT_ARGS.items():
        run = _run(_floor("clicked", tmp_path, offline=False), ["/bin/bash", "-c", f"{tool} {args}"], tmp_path)
        assert run.returncode != 126 and "Operation not permitted" not in run.stderr, run.stderr


@pytest.mark.macos
@macos
async def test_what_the_model_reads_when_one_is_refused(tmp_path):
    """Alone, and in a pipeline that ends well: the step is a success there, and the kernel's words are in it."""
    alone = await terminal_exec.run("mdfind zz-arslan-none", cwd=tmp_path, offline=True)
    assert alone["exit_code"] == 126 and alone["note"] == terminal_exec.NETWORK_OFF_NOTE
    inside = await terminal_exec.run("mdfind zz-arslan-none", cwd=tmp_path, sandbox=True)
    assert inside["exit_code"] == 126 and inside["error"].startswith("the sandbox stopped this command")
    for kw in ({"offline": True}, {"sandbox": True}):
        piped = await terminal_exec.run("mdfind zz-arslan-none | head -1", cwd=tmp_path, **kw)
        assert piped["ok"] is True and piped["stdout"] == ""
        assert "/usr/bin/mdfind: Operation not permitted" in _read_by_the_model(piped)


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
    "hdiutil: create failed - Device not configured",
    "framework being unavailable: DiskArbitration",
    "mount_nfs: can't mount / from 127.0.0.1 onto /tmp/m: Operation not permitted",
    "36:40: execution error: Can’t get application \"Reminders\". (-1728)",
    "zsh:1: operation not permitted: launchctl",
    "/bin/bash: /usr/bin/mdfind: Operation not permitted",
    "PermissionError: [Errno 1] Operation not permitted: 'lsappinfo'",
    "PermissionError: [Errno 1] Operation not permitted\n  sock.connect(address)",
])
def test_a_failure_that_reads_as_the_network_or_a_service_says_it_was_off(tmp_path, stderr):
    assert _told(tmp_path, stderr) == terminal_exec.NETWORK_OFF_NOTE
    assert _told(tmp_path, stderr, ask=True) == terminal_exec.NETWORK_OFF_ASK_NOTE


def test_the_sentence_says_how_it_ran_and_no_cause():
    for note in (terminal_exec.NETWORK_OFF_NOTE, terminal_exec.NETWORK_OFF_ASK_NOTE):
        assert note.startswith("This command ran outside the sandbox with the network off, so it could reach neither "
                               "the network nor other apps' services")
        assert note.count(". ") == 0 and "because" not in note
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
        assert background_tasks.fixed_told({"note": f"zz.example {told} zz"}, "run_command") == told
    assert background_tasks.fixed_told({"note": "zz.example"}, "run_command") is None and background_tasks.fixed_told({}, "run_command") is None
    git = command_sandbox.git_note()
    assert background_tasks.fixed_told({"note": f"{git} {terminal_exec.NETWORK_OFF_NOTE}"}, "run_command") == \
        f"{git} {terminal_exec.NETWORK_OFF_NOTE}"


# ── what the model reads on every such result, whatever it printed (every CI job) ───────────────────────────────

@pytest.fixture
def floor(monkeypatch):
    """The outside floor stood in for, so these run where seatbelt can't: how it ran is what is told, not held."""
    monkeypatch.setattr(command_sandbox, "outside_wrapper", lambda **kw: ["/usr/bin/env"])
    monkeypatch.setattr(command_sandbox, "check_pins", lambda path: None)
    monkeypatch.setattr(command_sandbox, "release_pins", lambda path: None)


def _read_by_the_model(result: dict) -> str:
    from server.orchestrator import tool_loop
    convo = []
    tool_loop._record_tool_result("run_command", {"command": "zz"}, dict(result), lambda event: None, [], "", convo)
    return json.dumps(convo[-1], ensure_ascii=False, default=str).replace('\\"', '"')


ENDINGS = {"a success": "echo fine", "a success that hides a failure": "false | cat", "a plain failure": "exit 3",
           "a file refused": "echo 'cat: /zz: Operation not permitted' >&2; exit 1", "silence": "true",
           "its time limit": "sleep 30",
           "more than is shown": "head -c 200000 /dev/zero | tr '\\0' 'a'; "
                                 "head -c 200000 /dev/zero | tr '\\0' 'b' >&2; exit 1"}


@pytest.mark.parametrize("ending", ENDINGS)
async def test_the_model_reads_on_every_result_that_it_ran_outside_offline(tmp_path, floor, ending):
    out = await terminal_exec.run(ENDINGS[ending], cwd=tmp_path, offline=True, timeout_s=2)
    read = _read_by_the_model(out)
    assert '"sandbox": "outside", "offline": true' in read, read[:300]
    online = _read_by_the_model(await terminal_exec.run("exit 3", cwd=tmp_path))
    assert '"sandbox": "outside"' in online and '"offline"' not in online


async def test_a_long_output_with_long_notes_hides_neither(tmp_path, floor):
    """What is cut out of a long result is its middle, and notes come last: how it ran stands before the output."""
    out = await terminal_exec.run(ENDINGS["more than is shown"], cwd=tmp_path, offline=True)
    assert '"sandbox": "outside", "offline": true' in _read_by_the_model(out | {"note": "z" * 3000})


async def _background(command: str, tmp_path, *, offline: bool = True, stop: bool = False):
    """A command outside the sandbox, moved to the background: (its start result, a read of it, its end note)."""
    task = background_tasks.begin(command, conversation_id="", cwd=tmp_path, run_id=None, unattended=False,
                                  background=True)
    background_tasks.launch(task, lambda: terminal_exec.run(command, cwd=tmp_path, offline=offline, timeout_s=20))
    await task.spawned.wait()
    background_tasks.to_background(task, moved=False)
    started = background_tasks.started_result(task, wait=20, moved=False)
    if stop:
        await background_tasks.stop(task, by="model")
    await asyncio.gather(task.future, return_exceptions=True)
    while not task.told:
        await asyncio.sleep(0.01)
    return started, background_tasks.read(task), background_tasks.ended_note(task)


@pytest.mark.parametrize("command, stop", [("echo fine", False), ("exit 3", False), ("sleep 30", True),
                                           ("echo 'Could not resolve host: zz' >&2; exit 6", False)])
async def test_a_background_command_says_so_when_it_starts_is_read_and_ends(tmp_path, floor, monkeypatch, command,
                                                                            stop):
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    background_tasks._reset_for_tests()
    try:
        started, read, note = await _background(command, tmp_path, stop=stop)
        for result in (started, read):
            assert (result["sandbox"], result["offline"]) == ("outside", True)
        assert note.count(terminal_exec.RAN_OFFLINE_OUTSIDE) == 1, note
        started, read, note = await _background("exit 3", tmp_path, offline=False)
        assert "offline" not in started and "offline" not in read and "network off" not in note
    finally:
        background_tasks._reset_for_tests()


async def test_one_that_is_offline_in_the_sandbox_is_not_said_to_be_outside(tmp_path, monkeypatch):
    """`offline` alone isn't the outside floor: each result names the mode beside it, as the command's own call does,
    and its end says which of the two it was."""
    monkeypatch.setattr("server.config.data_dir", lambda: tmp_path / "data")
    (tmp_path / "data").mkdir()
    background_tasks._reset_for_tests()
    try:
        task = background_tasks.begin("zz", conversation_id="", cwd=tmp_path, run_id=None, unattended=False,
                                      background=True)
        task.offline = True
        inside, outside = terminal_exec.RAN_OFFLINE_INSIDE, terminal_exec.RAN_OFFLINE_OUTSIDE
        for mode, says, never in (("workspace", inside, outside), ("outside", outside, inside)):
            task.mode = mode
            started, read = background_tasks.started_result(task, wait=20, moved=False), background_tasks.read(task)
            assert [(result["sandbox"], result["offline"]) for result in (started, read)] == [(mode, True)] * 2
            note = background_tasks.ended_note(task)
            assert note.count(f"{says}.") == 1 and never not in note, note
    finally:
        background_tasks._reset_for_tests()


async def test_its_environment_names_the_user_as_the_servers_does(tmp_path, floor, monkeypatch):
    """Without USER and the account look-up, xcodebuild for one ends in an abort."""
    monkeypatch.setenv("USER", "zz-user")
    monkeypatch.setenv("LOGNAME", "zz-logname")
    out = await terminal_exec.run('echo "$USER $LOGNAME"', cwd=tmp_path, offline=True)
    assert out["stdout"].strip() == "zz-user zz-logname"


# ── one card for a command that hands its work to another program (every CI job) ────────────────────────────────

HANDS_OVER = ["open https://example.test/page", "open report.pdf", "cd out && open index.html", "sh -c 'open a.pdf'",
              "launchctl kickstart gui/501/zz.arslan.none", "launchctl list", "simctl list",
              "xcrun simctl boot zz-none", "/usr/bin/open report.pdf", "cd out && /usr/bin/open index.html",
              "/bin/launchctl list", "xcrun --sdk iphonesimulator simctl list", "/usr/bin/xcrun simctl list"]


@pytest.mark.parametrize("command", HANDS_OVER)
async def test_after_outside_content_its_one_card_asks_for_the_network_too(execution_db, monkeypatch, command):
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(), s2a1._UserClick(True)
    ex, _ = await s2a1._after_outside_content(monkeypatch, command, asker=asker, cards=cards, outside_sandbox=True,
                                              why="shows it")
    assert [(card["sandbox"], card.get("network")) for card in cards.calls] == [("outside", True)]
    assert asker.frames == [] and ex.runs == [(True, False)]


@pytest.mark.parametrize("command", ["open https://example.test/page", "launchctl kickstart gui/501/zz.arslan.none"])
async def test_so_does_the_card_the_gate_raises_by_itself(execution_db, monkeypatch, command):
    """The model didn't ask to leave the sandbox; the gate reads that it can't work there (S1-R1)."""
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(), s2a1._UserClick(True)
    ex, _ = await s2a1._after_outside_content(monkeypatch, command, asker=asker, cards=cards)
    assert [(card["sandbox"], card.get("network")) for card in cards.calls] == [("outside", True)]
    assert asker.frames == [] and ex.runs == [(True, False)]


@pytest.mark.parametrize("command", ["xcodebuild test", "python3 collect.py", "echo open", "git open",
                                     "ls /usr/bin/open report.pdf", "xcrun --sdk iphoneos clang a.c", "out/bin/open a"])
async def test_a_command_off_the_list_runs_offline_and_asks_then(execution_db, monkeypatch, command):
    """`xcodebuild` too: a macOS command-line project builds with the network off when USER is set, as Arslan sets it;
    with neither USER nor the account look-up it aborts. iOS, signed and package-based projects weren't tried."""
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(), s2a1._UserClick(True)
    ex, _ = await s2a1._after_outside_content(monkeypatch, command, asker=asker, cards=cards, outside_sandbox=True,
                                              why="builds it")
    assert [card.get("network") for card in cards.calls] == [None]
    assert asker.frames == [] and ex.runs == [(True, True)]


async def test_before_any_outside_content_the_card_is_as_it_was(monkeypatch):
    from server.orchestrator import untrusted
    from server.services import permissions
    from tests.server import test_s2a1_sandbox as s2a1
    s2a1._seatbelt(monkeypatch)
    ex, cards = s2a1._NetExec(), s2a1._UserClick(True)
    seen = untrusted.track_turn()                          # a turn that read nothing from outside
    try:
        with permissions.asking_with(s2a1._Asker()):
            await s2a1._dispatch(monkeypatch, "open report.pdf", ex, cards, outside_sandbox=True, why="shows it")
    finally:
        untrusted.end_turn(seen)
    assert [card.get("network") for card in cards.calls] == [None] and ex.runs == [(True, False)]


async def test_a_yes_covers_that_one_call(execution_db, monkeypatch):
    """One turn: the yes to `open` turns the network on for no later command, `open` again included."""
    from server.orchestrator import untrusted
    from server.services import permissions
    from tests.server import test_s2a1_sandbox as s2a1
    s2a1._seatbelt(monkeypatch)
    seen = untrusted.track_turn()
    untrusted.mark_external()
    ex, asker = s2a1._NetExec(), s2a1._Asker()
    try:
        with permissions.asking_with(asker):
            async def run(command, answer=True):
                cards = s2a1._UserClick(answer)
                await s2a1._dispatch(monkeypatch, command, ex, cards, outside_sandbox=True, why="shows it")
                return [card.get("network") for card in cards.calls]
            assert await run("open report.pdf") == [True]
            assert await run("python3 collect.py") == [None]
            assert await run("open report.pdf", answer=False) == [True]        # asked again; the no runs nothing
    finally:
        untrusted.end_turn(seen)
    assert ex.runs == [(True, False), (True, True)] and asker.frames == []


async def test_with_nobody_to_ask_or_while_wrapping_up_no_card_asks_for_the_network(execution_db, monkeypatch):
    from tests.server import test_s2a1_sandbox as s2a1

    async def ran(command, asker):
        cards = s2a1._UserClick(True)
        ex, result = await s2a1._after_outside_content(monkeypatch, command, asker=asker, cards=cards,
                                                       outside_sandbox=True, why="shows it")
        assert [card.get("network") for card in cards.calls] == [None] and (asker is None or asker.frames == [])
        return ex.runs, result.get("network_note")
    assert await ran("open report.pdf", None) == ([(True, True)], None)          # the plain note is the runner's own
    token = terminal_exec.OFFLINE.set(True)
    try:
        for command in ("open report.pdf", "open https://example.test/page"):
            assert await ran(command, s2a1._Asker()) == ([(True, True)], None)
    finally:
        terminal_exec.OFFLINE.reset(token)


@pytest.mark.parametrize("approve", [True, False])
async def test_a_stored_yes_to_leave_is_none_to_the_network(execution_db, monkeypatch, approve):
    """Let out by the conversation's stored answer, with no click: the network is asked for alone."""
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(approve=approve), s2a1._Cards()
    ex, _ = await s2a1._after_outside_content(monkeypatch, "simctl list", asker=asker, cards=cards, outside=True)
    assert cards.calls == [] and [(f["perm_kind"], f["options"]) for f in asker.frames] == [("network", ["once"])]
    assert ex.runs == ([(True, False)] if approve else [])


def _mode_yes(s2a1):
    """A card the mode answers (Full access): the decision is recorded, and it is no click."""
    from server.services import permissions

    class Mode(s2a1._Cards):
        async def __call__(self, command, argv, **kw):
            answer = await super().__call__(command, argv, **kw)
            permissions.LAST_DECISION.set(permissions.Decision(answer, "mode", "once"))
            return answer
    return Mode(True)


@pytest.mark.parametrize("card", ["to leave the sandbox", "its own"])
async def test_the_modes_yes_on_either_card_is_none_to_the_network(execution_db, monkeypatch, card):
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(), _mode_yes(s2a1)
    out = {"outside_sandbox": True, "why": "shows it"} if card.startswith("to leave") else {"outside": True}
    ex, _ = await s2a1._after_outside_content(monkeypatch, "open https://example.test/page", asker=asker, cards=cards,
                                              **out)
    assert [(c.get("sandbox"), c.get("network")) for c in cards.calls] == [
        ("outside" if card.startswith("to leave") else None, True)]
    assert [f["perm_kind"] for f in asker.frames] == ["network"] and ex.runs == [(True, False)]


@pytest.mark.parametrize("command, asked", [
    ("launchctl list", []), ("launchctl list; open report.pdf", ["network"])])
@pytest.mark.parametrize("let_out_by", ["a stored yes", "the mode"])
async def test_a_launchctl_that_wont_start_asks_for_no_network(execution_db, monkeypatch, command, asked, let_out_by):
    """With no click on its card launchctl is held, so a yes to the network would change nothing."""
    from tests.server import test_s2a1_sandbox as s2a1
    held = []

    class Exec(s2a1._NetExec):
        async def execute(self, args):
            held.append(terminal_exec.HOLD_LAUNCHCTL.get())
            return await super().execute(args)
    monkeypatch.setattr(s2a1, "_NetExec", Exec)
    asker, cards = s2a1._Asker(), _mode_yes(s2a1)
    out = {"outside": True} if let_out_by == "a stored yes" else {"outside_sandbox": True, "why": "lists them"}
    ex, _ = await s2a1._after_outside_content(monkeypatch, command, asker=asker, cards=cards, **out)
    assert [f["perm_kind"] for f in asker.frames] == asked and held == [True]
    assert ex.runs == [(True, not asked)]


@pytest.mark.parametrize("holds, asked", [(True, []), (False, ["network"])])
async def test_with_the_sandbox_off_it_asks_only_where_nothing_holds_launchctl(execution_db, monkeypatch, holds, asked):
    """Switched off, the outside floor still holds it. On a Mac where seatbelt can't start, nothing does."""
    from server.orchestrator import command_gate, untrusted
    from server.services import permissions
    from tests.server import test_s2a1_sandbox as s2a1
    monkeypatch.setattr(command_sandbox, "available", lambda: holds)
    asker, seen = s2a1._Asker(), untrusted.track_turn()
    untrusted.mark_external()
    try:
        with permissions.asking_with(asker):
            got = await command_gate._network_after_outside_content(
                "launchctl list", {}, sandbox_on=False, run_outside=False, unwrapped=False, conversation_id="c1")
    finally:
        untrusted.end_turn(seen)
    assert [f["perm_kind"] for f in asker.frames] == asked and got == ({"offline": True} if holds else {})


async def test_nor_is_a_yes_to_leave_that_no_click_gave(execution_db, monkeypatch):
    """The outside card answered by the mode, not by a click on it (Full access)."""
    from tests.server import test_s2a1_sandbox as s2a1
    asker, cards = s2a1._Asker(), s2a1._Cards(True)                # approved, and no user's click recorded
    ex, _ = await s2a1._after_outside_content(monkeypatch, "simctl list", asker=asker, cards=cards,
                                              outside_sandbox=True, why="lists them")
    assert [f["perm_kind"] for f in asker.frames] == ["network"] and ex.runs == [(True, False)]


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
