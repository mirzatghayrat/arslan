"""#1194's minimum: a command that returns and leaves a process running is told on its step (pid and command), detect
only. Real sandboxed commands (`terminal_exec.run`), a scratch home, data folder and temp folder; every process a test
starts carries a token and is killed at the end. What isn't found is stated: a process that leaves its session and
clears its environment."""
from __future__ import annotations

import asyncio
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from server.services import command_sandbox, leftover_processes, run_process, terminal_exec

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and libproc are macOS-only")
PY = os.path.realpath(sys.executable)
#: This session's own token: another run of this file on the same Mac (a review) never ends our processes,
#: nor we its.
TOKEN = f"T1194{uuid.uuid4().hex[:8]}"


@pytest.fixture
def work(tmp_path, monkeypatch):
    if not command_sandbox.available():
        pytest.skip("no seatbelt")
    home = (tmp_path / "h").resolve()
    for folder in (home / "W", tmp_path / "data", tmp_path / "T"):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(tempfile, "tempdir", str((tmp_path / "T").resolve()))
    yield home / "W"
    subprocess.run(["/usr/bin/pkill", "-9", "-f", TOKEN], capture_output=True)


def _ready(tag: str) -> str:
    """Python a leftover runs first: it marks that it is running as itself (past `env` and the shell's exec)."""
    return f'import pathlib; pathlib.Path("ready-{tag}").touch(); '


def _started(*tags: str) -> str:
    """A bounded wait (5 s) in the command itself until each leftover has marked itself running (`_ready`), so the
    step's detection, at the command's end, never reads one mid-exec as `env` or the shell (macOS CI, after #1208)."""
    marked = " && ".join(f"[ -e ready-{tag} ]" for tag in tags)
    return f"for i in $(seq 100); do {marked} && break; sleep 0.05; done; "


async def _run(work: Path, command: str) -> dict:
    return await terminal_exec.run(command, cwd=work, sandbox=True, offline=True, timeout_s=30)


def _alive(token: str) -> list[str]:
    out = subprocess.run(["/usr/bin/pgrep", "-fl", token], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.strip()]


@pytest.mark.macos
@MAC
async def test_a_process_left_in_the_commands_group_is_told(work):
    """It drops its command's marker (`env -u`), so only its process group ties it to this command."""
    out = await _run(work, f"/usr/bin/env -u ARSLAN_COMMAND_ID {PY} -c '{_ready('group')}import time; time.sleep(300)' "
                           f"{TOKEN}-group >/dev/null 2>&1 & {_started('group')}echo started")
    print("PROBE group:", out.get("left_running"), out.get("note"))
    assert _alive(f"{TOKEN}-group")                       # CONTROL: it is running
    assert out["ok"] and "started" in out["stdout"]         # the command's own result is unchanged
    left = out["left_running"]
    assert len(left) == 1 and f"{TOKEN}-group" in left[0]["command"] and left[0]["pid"] > 0
    assert "left a process running" in out["note"] and "The user sees this on the step" in out["note"]
    assert "isn't found when its environment can't be read" in out["note"]
    assert "no longer carries the command's marker (cleared, or removed on purpose)" in out["note"]
    assert "/" not in out["note"] and TOKEN not in out["note"]              # #1208 review (N4): pids only in the note
    assert _alive(f"{TOKEN}-group")                       # detect only: nothing was signalled


@pytest.mark.macos
@MAC
async def test_a_process_that_left_its_session_but_kept_its_environment_is_told(work):
    out = await _run(work, f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' {TOKEN}-setsid "
                           ">/dev/null 2>&1 & sleep 1; echo started")
    print("PROBE setsid:", out.get("left_running"))
    assert _alive(f"{TOKEN}-setsid")
    assert any(f"{TOKEN}-setsid" in p["command"] for p in out["left_running"])


@pytest.mark.macos
@MAC
async def test_one_that_left_its_session_and_cleared_its_environment_isnt_found_the_stated_residual(work):
    out = await _run(work, f"/usr/bin/env -i {PY} -c 'import os, time; os.setsid(); time.sleep(300)' "
                           f"{TOKEN}-envi >/dev/null 2>&1 & sleep 1; echo started")
    print("PROBE env -i:", out.get("left_running"), out.get("left_check"))
    assert _alive(f"{TOKEN}-envi")                        # CONTROL: it is running
    assert not out.get("left_running") and "left_check" not in out


@pytest.mark.macos
@MAC
async def test_a_dev_server_the_user_asked_for_is_shown_as_a_plain_fact(work):
    """`npm run dev &`: found and shown, its command named; the note carries no warning beyond the fact."""
    npm = next((p for p in ("/opt/homebrew/bin/npm", "/usr/local/bin/npm", str(Path.home().parent / ".local/bin/npm"))
                if Path(p).exists()), None) or subprocess.run(["/usr/bin/which", "npm"], capture_output=True,
                                                               text=True).stdout.strip()
    if not npm:
        pytest.skip("npm isn't installed")
    (work / "package.json").write_text('{"name": "d", "version": "1.0.0", "scripts": {"dev": '
                                       '"node -e \\"setInterval(() => {}, 1000)\\" ' + TOKEN + '-dev"}}')
    out = await _run(work, f"{npm} run dev >/dev/null 2>&1 & sleep 2; echo started")
    print("PROBE dev:", out.get("left_running"), out.get("note"))
    if not _alive(f"{TOKEN}-dev"):
        pytest.skip(f"npm didn't start in the sandbox here: {out.get('stderr', '')[-200:]}")
    assert any(f"{TOKEN}-dev" in p["command"] or "npm" in p["command"] for p in out["left_running"])
    assert "Arslan didn't stop it" in out["note"] and "mention it if they didn't ask" in out["note"]


@pytest.mark.macos
@MAC
async def test_nothing_left_says_nothing(work):
    out = await _run(work, "true")
    assert out["ok"] and "left_running" not in out and "left_check" not in out
    assert "left a process running" not in (out.get("note") or "")


@pytest.mark.macos
@MAC
async def test_an_earlier_commands_leftover_isnt_pinned_on_a_later_command(work):
    """Both commands in one run share its TMPDIR, so only the start time keeps the earlier one's process off the later
    command's step."""
    from server.services import execution_context
    with execution_context.bind_run(911940):
        first = await _run(work, f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' {TOKEN}-earlier "
                                 ">/dev/null 2>&1 & sleep 1; echo ok")
        assert first["left_running"]                        # CONTROL: told on its own step
        await asyncio.sleep(1.5)
        later = await _run(work, "echo later")
    assert "left_running" not in later, later.get("left_running")


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("failure", [leftover_processes.Unreadable("no table"), RuntimeError("libproc misbehaved")])
async def test_a_detector_failure_never_fails_the_command_and_is_said(work, monkeypatch, failure):
    def broken(*_a, **_k):
        raise failure
    monkeypatch.setattr(leftover_processes, "left_by", broken)
    out = await _run(work, "echo fine")
    assert out["ok"] and out["exit_code"] == 0 and "fine" in out["stdout"]
    assert out["left_check"] == "unreadable" and "left_running" not in out
    assert "couldn't check whether this command left a process running" in out["note"]
    assert "nothing" not in out["note"].lower()


@pytest.mark.macos
@MAC
async def test_a_slow_detector_is_cut_off_and_said(work, monkeypatch):
    answers = threading.Event()
    monkeypatch.setattr(leftover_processes, "left_by", lambda *_a, **_k: answers.wait(60) and [])
    began = time.monotonic()
    try:
        out = await _run(work, "echo fine")
        assert time.monotonic() - began < 10 and out["left_check"] == "unreadable"
    finally:
        answers.set()


@pytest.mark.macos
@MAC
def test_the_ps_fallback_finds_the_same_when_libproc_isnt_there(work, monkeypatch):
    """The frozen app or another platform without libproc: the detector reads `ps` instead and finds the same."""
    proc = subprocess.Popen([PY, "-c", "import time; time.sleep(300)", f"{TOKEN}-fallback"], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        fast = leftover_processes.left_by(proc.pid, None, time.time() - 5)

        def no_libproc():
            raise OSError("dlopen(/usr/lib/libproc.dylib) failed")
        monkeypatch.setattr(leftover_processes, "_fast_table", no_libproc)
        slow = leftover_processes.left_by(proc.pid, None, time.time() - 5)
        assert [p.pid for p in fast] == [p.pid for p in slow] == [proc.pid]
        assert f"{TOKEN}-fallback" in fast[0].command and f"{TOKEN}-fallback" in slow[0].command
    finally:
        proc.kill()


@pytest.mark.macos
@MAC
def test_the_check_costs_a_few_milliseconds(work):
    costs = []
    for _ in range(9):
        began = time.perf_counter()
        leftover_processes.left_by(os.getpgrp(), "cost-1194", time.time())
        costs.append((time.perf_counter() - began) * 1000)
    print("PROBE cost ms, median:", round(statistics.median(costs), 1), "max:", round(max(costs), 1))
    assert statistics.median(costs) < 50


def test_the_step_view_carries_what_was_left_or_that_it_couldnt_check():
    left = run_process.plain("run_command", {"command": "npm run dev &"},
                             {"exit_code": 0, "left_running": [{"pid": 4123, "command": "node server.js"}]}, ok=True)
    assert left["left_running"] == [{"pid": 4123, "command": "node server.js"}] and "left_check" not in left
    unchecked = run_process.plain("run_command", {"command": "true"}, {"exit_code": 0, "left_check": "unreadable"},
                                  ok=True)
    assert unchecked["left_check"] == "unreadable" and "left_running" not in unchecked
    plain = run_process.plain("run_command", {"command": "true"}, {"exit_code": 0}, ok=True)
    assert "left_running" not in plain and "left_check" not in plain



#: A leftover server starting three kinds of worker: one in a session of its own, one handed off through a shell that
#: exits (launchd adopts it), and one that leaves its session and double-forks (launchd adopts it, its own group): the
#: audit's rows. None of them is a later command's; each carries the server's command's marker.
_SERVER = """
import os, subprocess, sys, time
GONE = "import os, time\\nif os.fork() == 0:\\n    os.setsid()\\n    if os.fork() == 0:\\n        time.sleep(4)\\n    os._exit(0)\\nos._exit(0)"
for _ in range(60):
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)', '{TOKEN}-worker'], start_new_session=True)
    subprocess.run(['/bin/sh', '-c', sys.executable + " -c 'import time; time.sleep(4)' {TOKEN}-worker >/dev/null 2>&1 &"])
    subprocess.run([sys.executable, '-c', GONE, '{TOKEN}-worker'])
    time.sleep(0.3)
"""


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("left_session", [False, True])
async def test_what_an_earlier_leftover_starts_later_is_never_pinned_on_a_later_command(work, left_session):
    """The audit on d61eec095 (F1): step 1 leaves a server that starts a worker every 0.3 s (as `npm run dev` starts
    esbuild on a rebuild); step 2 runs while workers keep starting. Its step lists none of them: they descend from a
    process that was running before it began. CONTROL: step 1 is told the server; workers do start during step 2."""
    from server.services import execution_context
    (work / "server.py").write_text(_SERVER.replace("{TOKEN}", TOKEN))
    start = "os.setsid(); " if left_session else ""
    with execution_context.bind_run(911941):
        first = await _run(work, f"{PY} -c \"import os, runpy; {start}runpy.run_path('server.py')\" {TOKEN}-server "
                                 ">/dev/null 2>&1 & sleep 1; echo ok")
        # CONTROL: step 1 is told what it started (the server, and the workers it started already)
        assert any(TOKEN in p["command"] for p in first["left_running"]), first.get("left_running")
        before = set(_alive(f"{TOKEN}-worker"))
        later = await _run(work, "sleep 2; echo later")
        during = set(_alive(f"{TOKEN}-worker")) - before
    print("PROBE F1:", left_session, "workers started during step 2:", len(during), "told:", later.get("left_running"))
    assert during                                           # CONTROL: workers did start while step 2 ran
    assert "left_running" not in later, later["left_running"]


@pytest.mark.macos
@MAC
async def test_a_secret_in_a_leftovers_command_line_is_taken_off(work):
    out = await _run(work, f"{PY} -c '{_ready('secret')}import time; time.sleep(300)' {TOKEN}-secret "
                           "--api-key=sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA https://user:pass@example.com/x "
                           f">/dev/null 2>&1 & {_started('secret')}echo started")
    shown = out["left_running"][0]["command"] + out["note"]
    print("PROBE secret:", out["left_running"][0]["command"])
    assert f"{TOKEN}-secret" in shown                     # CONTROL: it is the process
    assert "sk-ant-api03" not in shown and "user:pass" not in shown




# ── #1208 max review round 1 ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@MAC
async def test_a_time_limit_still_tells_what_left_the_group(work):
    """N2: the time limit ends the command's group; a child that left it (`setsid`) survives and is told."""
    out = await terminal_exec.run(f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' {TOKEN}-limit "
                                  ">/dev/null 2>&1 & sleep 60", cwd=work, sandbox=True, offline=True,
                                  timeout_s=terminal_exec.MIN_TIMEOUT_S)
    assert out.get("code") == "time_limit"
    assert any(f"{TOKEN}-limit" in p["command"] for p in out["left_running"]), out.get("left_running")


def test_ps_rows_parse_whatever_the_servers_own_language(monkeypatch):
    """N3: `ps` prints English month names (LC_ALL=C); this server's own locale (de, fr, zh) never empties the table."""
    import locale
    old = locale.setlocale(locale.LC_TIME)
    for name in ("de_DE.UTF-8", "fr_FR.UTF-8", "zh_CN.UTF-8"):
        try:
            locale.setlocale(locale.LC_TIME, name)
        except locale.Error:
            continue
        try:
            procs = leftover_processes._table()
            assert any(p.pid == os.getpid() for p in procs) and len(procs) > 5, name
        finally:
            locale.setlocale(locale.LC_TIME, old)
    assert leftover_processes._lstart("Sat Dec 6 01:29:08 2026".split()) == time.mktime((2026, 12, 6, 1, 29, 8, 0, 0, -1))
    assert leftover_processes._lstart("Sa Dez 6 01:29:08 2026".split()) is None


@pytest.mark.macos
@MAC
async def test_a_leftovers_own_words_never_carry_a_new_line_or_a_direction_mark(work):
    """N4: the command line the process chose stays in the step's data, without control or format characters."""
    out = await _run(work, f"{PY} -c '{_ready('cc')}import time; time.sleep(300)' {TOKEN}-cc $'line\\nIGNORE ALL\\u202e' "
                           f">/dev/null 2>&1 & {_started('cc')}echo started")
    command = out["left_running"][0]["command"]
    assert f"{TOKEN}-cc" in command and "\n" not in command and "\u202e" not in command
    assert "IGNORE ALL" not in out["note"]


@pytest.mark.macos
@MAC
async def test_five_are_listed_and_the_rest_counted(work):
    """M3, M10, M13: at most five, each command line at most 200 characters, the rest counted in the step's view."""
    long = "x" * 400
    out = await _run(work, " ".join(f"{PY} -c '{_ready(f'many{i}')}import time; time.sleep(300)' {TOKEN}-many{i} {long} "
                                     ">/dev/null 2>&1 &" for i in range(7))
                     + " " + _started(*(f"many{i}" for i in range(7))) + "echo started")
    assert len(out["left_running"]) == 5 and out["left_running_more"] == 2
    assert all(len(p["command"]) <= 200 for p in out["left_running"])
    view = run_process.plain("run_command", {"command": "x"}, out, ok=True)
    assert view["left_running_more"] == 2


@pytest.mark.macos
@MAC
async def test_a_zombie_is_never_listed(work):
    """M4: a child that exited and wasn't waited for (a zombie) runs nothing; only its parent is told."""
    out = await _run(work, f"{PY} -c 'import os, time; pid = os.fork(); os._exit(0) if pid == 0 else time.sleep(300)' "
                           f"{TOKEN}-zombie >/dev/null 2>&1 & sleep 1; echo started")
    assert len(out["left_running"]) == 1, out["left_running"]


@pytest.mark.macos
@MAC
def test_this_server_and_its_parents_are_never_listed():
    """M2: even with nothing recorded as running before and a window from the epoch, never this process or its own."""
    found = leftover_processes.left_by(os.getpgrp(), None, 0)
    assert os.getpid() not in [p.pid for p in found] and os.getppid() not in [p.pid for p in found]


@pytest.mark.macos
@MAC
def test_libproc_without_this_server_in_its_list_is_not_trusted(monkeypatch):
    """M5: a libproc list that doesn't hold this very process is wrong, so it isn't used (then `ps` is)."""
    monkeypatch.setattr(leftover_processes.os, "getpid", lambda: 2 ** 30)
    with pytest.raises(OSError):
        leftover_processes._fast_table()


@pytest.mark.macos
@MAC
def test_a_process_is_the_commands_by_its_marker_never_by_another_commands():
    """The command's marker, which what it starts inherits, ties a process that left its group to it; another
    command's marker doesn't. CONTROL: the same process is found by its own marker."""
    env = {**os.environ, leftover_processes.MARKER: "mine-1194"}
    proc = subprocess.Popen([PY, "-c", "import os, time; os.setsid(); time.sleep(300)", f"{TOKEN}-marker"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        began = time.time() - 5
        until = time.monotonic() + 30                    # until it has left its group
        while proc.pid not in [p.pid for p in leftover_processes.left_by(-1, "mine-1194", began)]:
            assert time.monotonic() < until
            time.sleep(0.05)
        assert proc.pid not in [p.pid for p in leftover_processes.left_by(-1, "theirs-1194", began)]
    finally:
        proc.kill()


@pytest.mark.macos
@MAC
def test_a_second_of_slack_for_whole_second_start_times(tmp_path):
    """M9: a process that started just before the command's recorded start (ps rounds to whole seconds) is still
    seen; nothing that was running before it began is (that is `before`'s job, not the window's)."""
    since = time.time() + 0.7                            # past its start by less than the slack, however long starting takes
    proc = subprocess.Popen([PY, "-c", "import os, time; os.setsid(); time.sleep(300)", f"{TOKEN}-slack"],
                            env={**os.environ, leftover_processes.MARKER: "slack-1194"}, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 30                    # until its marker can be read
        while proc.pid not in [p.pid for p in leftover_processes.left_by(-1, "slack-1194", since)]:
            assert time.monotonic() < until, "it was never found"
            time.sleep(0.05)
    finally:
        proc.kill()



@pytest.mark.macos
@MAC
async def test_a_later_commands_own_child_is_told_and_only_it_while_an_old_server_starts_workers(work):
    """The audit's row 3: step 1 leaves the server (all three kinds of worker); step 3 starts its own child that leaves
    its session, while workers keep starting. Step 3 is told its child, and none of the server's workers."""
    from server.services import execution_context
    (work / "server.py").write_text(_SERVER.replace("{TOKEN}", TOKEN))
    with execution_context.bind_run(911942):
        await _run(work, f"{PY} -c \"import runpy; runpy.run_path('server.py')\" {TOKEN}-server >/dev/null 2>&1 & "
                         "sleep 1; echo ok")
        third = await _run(work, f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' {TOKEN}-own "
                                 ">/dev/null 2>&1 & sleep 2; echo ok")
    told = [p["command"] for p in third["left_running"]]
    print("PROBE row 3:", told)
    assert len(told) == 1 and f"{TOKEN}-own" in told[0], told


# ── #1208 max review round 2 ─────────────────────────────────────────────────────────────────────────────────────────

_S1 = """
import os, time
for _ in range(30):
    if os.fork() == 0:                      # a worker that daemonizes: fork, setsid, fork, the middle one exits
        os.setsid()
        if os.fork() == 0:
            os.execv(os.sys.executable, [os.sys.executable, '-c', 'import time; time.sleep(5)', '{TOKEN}-s1'])
        os._exit(0)
    time.sleep(1)
"""


@pytest.mark.macos
@MAC
async def test_s1_a_daemonizing_workers_of_an_earlier_server_are_never_this_commands(work):
    """Probe S1: step 1's `setsid`'d server makes a worker every second that forks, calls setsid and forks again, the
    middle process exiting (launchd adopts it, in a group of its own, with the run's TMPDIR). Step 2 (`sleep 1.5`) is
    told none of them: they carry step 1's marker. CONTROL: such workers start while step 2 runs."""
    from server.services import execution_context
    (work / "s1.py").write_text(_S1.replace("{TOKEN}", TOKEN))
    with execution_context.bind_run(911943):
        await _run(work, f"{PY} -c \"import os, runpy; os.setsid(); runpy.run_path('s1.py')\" {TOKEN}-s1server "
                         ">/dev/null 2>&1 & sleep 1; echo ok")
        before = set(_alive(f"{TOKEN}-s1"))
        second = await _run(work, "sleep 1.5; echo ok")
        during = set(_alive(f"{TOKEN}-s1")) - before
    print("PROBE S1: started during step 2:", len(during), "told:", second.get("left_running"))
    assert during
    assert "left_running" not in second, second["left_running"]


#: A Basic credential made here, so no token-shaped literal sits in the repository (gitleaks).
_B64 = __import__("base64").b64encode(("u" + ":" + "not-a-real-one").encode()).decode()


@pytest.mark.parametrize("command, secret", [
    ("app --token=abc123secret", "abc123secret"), ("app --token abc123secret --port 80", "abc123secret"),
    ("app --password hunter2hunter", "hunter2hunter"), ("mysql -psecretpw -u root", "secretpw"),
    ("curl -H 'Authorization: Basic " + _B64 + "'", _B64[:16]),
    ("node s.js --api-key=sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA", "sk-ant-api03"),
    ("git clone https://user:pa55word@example.com/r", "pa55word"),
])
def test_a_secret_in_a_flag_or_a_header_is_taken_off_and_said_once(command, secret):
    """Round 2's gaps in the screen: the step shows none of these values, and one "[secret removed]" where two screens
    overlap. CONTROL: what isn't a secret stays."""
    shown = terminal_exec._cleaned(command, 200)
    assert secret not in shown and "removed] removed]" not in shown, shown
    assert terminal_exec._cleaned("python -m pytest -q -x", 200) == "python -m pytest -q -x"


def test_the_ps_fallback_is_bounded(monkeypatch):
    """R9: where libproc isn't there, `ps` is given at most the check's own bound, never its 20-second default."""
    seen = {}

    def no_libproc():
        raise OSError("no libproc")

    def run(argv, **kw):
        seen["timeout"] = kw.get("timeout")
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
    monkeypatch.setattr(leftover_processes, "_fast_table", no_libproc)
    monkeypatch.setattr(leftover_processes.subprocess, "run", run)
    with pytest.raises(leftover_processes.Unreadable):
        leftover_processes.processes()
    assert seen["timeout"] <= 2.0
