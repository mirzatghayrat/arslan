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
import time
from pathlib import Path

import pytest

from server.services import command_sandbox, leftover_processes, run_process, terminal_exec

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt and libproc are macOS-only")
PY = os.path.realpath(sys.executable)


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
    subprocess.run(["/usr/bin/pkill", "-9", "-f", "TOKEN-1194-"], capture_output=True)


async def _run(work: Path, command: str) -> dict:
    return await terminal_exec.run(command, cwd=work, sandbox=True, offline=True, timeout_s=30)


def _alive(token: str) -> list[str]:
    out = subprocess.run(["/usr/bin/pgrep", "-fl", token], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.strip()]


@pytest.mark.macos
@MAC
async def test_a_process_left_in_the_commands_group_is_told(work):
    """It drops TMPDIR (`env -u`), so only its process group ties it to this command."""
    out = await _run(work, f"/usr/bin/env -u TMPDIR {PY} -c 'import time; time.sleep(300)' TOKEN-1194-group "
                           ">/dev/null 2>&1 & echo started")
    print("PROBE group:", out.get("left_running"), out.get("note"))
    assert _alive("TOKEN-1194-group")                       # CONTROL: it is running
    assert out["ok"] and "started" in out["stdout"]         # the command's own result is unchanged
    left = out["left_running"]
    assert len(left) == 1 and "TOKEN-1194-group" in left[0]["command"] and left[0]["pid"] > 0
    assert "left a process running" in out["note"] and "The user sees this on the step" in out["note"]
    assert "clears its environment isn't found" in out["note"]       # the residual, stated
    assert _alive("TOKEN-1194-group")                       # detect only: nothing was signalled


@pytest.mark.macos
@MAC
async def test_a_process_that_left_its_session_but_kept_its_environment_is_told(work):
    out = await _run(work, f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' TOKEN-1194-setsid "
                           ">/dev/null 2>&1 & sleep 1; echo started")
    print("PROBE setsid:", out.get("left_running"))
    assert _alive("TOKEN-1194-setsid")
    assert any("TOKEN-1194-setsid" in p["command"] for p in out["left_running"])


@pytest.mark.macos
@MAC
async def test_one_that_left_its_session_and_cleared_its_environment_isnt_found_the_stated_residual(work):
    out = await _run(work, f"/usr/bin/env -i {PY} -c 'import os, time; os.setsid(); time.sleep(300)' "
                           "TOKEN-1194-envi >/dev/null 2>&1 & sleep 1; echo started")
    print("PROBE env -i:", out.get("left_running"), out.get("left_check"))
    assert _alive("TOKEN-1194-envi")                        # CONTROL: it is running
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
                                       '"node -e \\"setInterval(() => {}, 1000)\\" TOKEN-1194-dev"}}')
    out = await _run(work, f"{npm} run dev >/dev/null 2>&1 & sleep 2; echo started")
    print("PROBE dev:", out.get("left_running"), out.get("note"))
    if not _alive("TOKEN-1194-dev"):
        pytest.skip(f"npm didn't start in the sandbox here: {out.get('stderr', '')[-200:]}")
    assert any("TOKEN-1194-dev" in p["command"] or "npm" in p["command"] for p in out["left_running"])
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
        first = await _run(work, f"{PY} -c 'import os, time; os.setsid(); time.sleep(300)' TOKEN-1194-earlier "
                                 ">/dev/null 2>&1 & sleep 1; echo ok")
        assert first["left_running"]                        # CONTROL: told on its own step
        await asyncio.sleep(1.5)
        later = await _run(work, "echo later")
    assert "left_running" not in later, later.get("left_running")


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


async def test_a_slow_detector_is_cut_off_and_said(work, monkeypatch):
    monkeypatch.setattr(leftover_processes, "left_by", lambda *_a, **_k: time.sleep(5) or [])
    began = time.monotonic()
    out = await _run(work, "echo fine")
    assert time.monotonic() - began < 4.5 and out["left_check"] == "unreadable"


@pytest.mark.macos
@MAC
def test_the_ps_fallback_finds_the_same_when_libproc_isnt_there(work, monkeypatch):
    """The frozen app or another platform without libproc: the detector reads `ps` instead and finds the same."""
    proc = subprocess.Popen([PY, "-c", "import time; time.sleep(300)", "TOKEN-1194-fallback"], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        fast = leftover_processes.left_by(proc.pid, None, time.time() - 5)

        def no_libproc():
            raise OSError("dlopen(/usr/lib/libproc.dylib) failed")
        monkeypatch.setattr(leftover_processes, "_fast_table", no_libproc)
        slow = leftover_processes.left_by(proc.pid, None, time.time() - 5)
        assert [p.pid for p in fast] == [p.pid for p in slow] == [proc.pid]
        assert "TOKEN-1194-fallback" in fast[0].command and "TOKEN-1194-fallback" in slow[0].command
    finally:
        proc.kill()


@pytest.mark.macos
@MAC
def test_the_check_costs_a_few_milliseconds(work):
    costs = []
    for _ in range(9):
        began = time.perf_counter()
        leftover_processes.left_by(os.getpgrp(), os.environ.get("TMPDIR"), time.time())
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
