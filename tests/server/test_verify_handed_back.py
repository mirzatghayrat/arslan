"""v0.1.69, docs/specs/2026-12-23-slow-commands.md, section 6: `verify` is handed back like a command.

The real tool on a real project, in the sandbox where seatbelt is there. Where only the result counts, the run is a
stand-in that gives what `terminal_exec.run` can give."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time

import pytest

from server.orchestrator import turn_tools, untrusted
from server.services import (background_tasks, command_sandbox, project_verify, run_temp, sandbox_proxy,
                             terminal_exec)
from tests.server.test_background_tasks_1266 import CONV, _ended, _group_gone, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, quick, results, turn  # noqa: F401 — a fixture
from tests.server.test_slow_commands_reply import frames, line, reply, told  # noqa: F401 — a fixture

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="process groups' start times come from macOS's libproc")
SLOW = "echo started; sleep 30; echo finished"


@pytest.fixture
def held(tmp_path):
    """(a line of shell that lasts until, what ends it)"""
    go = tmp_path.resolve() / "go"
    return f"until [ -e {go} ]; do sleep 0.1; done", go.touch


@pytest.fixture
def check(quick, tmp_path, monkeypatch):  # noqa: F811
    """`check(line)`: a project whose test is that line of shell. The copies go to a temp folder of this test."""
    temp = (tmp_path / "T").resolve()
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(project_verify, "_AT_START", [])
    if not command_sandbox.available():         # CI's Linux backend: the same line, not in a sandbox
        real = terminal_exec.run

        async def bare(command, *, cwd, timeout_s, **_kw):
            return await real(command, cwd=cwd, timeout_s=timeout_s, sandbox=False, unwrapped=True)
        monkeypatch.setattr(command_sandbox, "available", lambda: True)
        monkeypatch.setattr(terminal_exec, "run", bare)

    def project(text: str) -> dict:
        folder = quick["ws"] / "proj"
        folder.mkdir(exist_ok=True)
        (folder / "Makefile").write_text(f"test:\n\t@{text}\n")
        return {"folder": "proj"}
    return project


async def _verify(args: dict) -> dict:
    from server.registry.executors import VerifyExecutor
    return await VerifyExecutor().execute(args)


async def _process(action: str, task_id: str = "b1") -> dict:
    from server.registry.executors import ProcessExecutor
    return await ProcessExecutor().execute({"action": action, "id": task_id})


def _copies() -> list:
    root = run_temp.verify_root()
    return list(root.iterdir()) if root.is_dir() else []


async def _until(true, seconds: float = 30.0) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end
        await asyncio.sleep(0.05)


# ── the hand-back, the wait, and the end ────────────────────────────────────────────────────────────────────────────

async def test_a_check_that_takes_longer_is_handed_back_and_waited_for(check, held, wired, monkeypatch):  # noqa: F811
    monkeypatch.setattr(terminal_exec, "WAIT_S", 3)                 # a busy machine takes longer than 1 s to start it
    until, end_it = held
    out = await asyncio.wait_for(_verify(check(f"echo started; {until}; echo finished")), 60)
    assert (out["ok"], out["exit_code"], out["background_task"], out["state"]) == (True, None, "b1", "running")
    assert "started" in out["stdout"] and "finished" not in out["stdout"] and "stdout_tail" not in out
    assert out["found_in"] and out["network"] == "off" and out["external"] is True and out["outside_text"]
    assert "It is stopped 300 s after its start, the check's own limit." in out["note"] and "you gave" not in out["note"]
    assert "running in the background (b1)" in out["summary"] and len(_copies()) == 1
    [row] = (await _process("list"))["tasks"]
    assert (row["id"], row["command"], row["state"]) == ("b1", "make test", "running")
    end_it()
    end = await _process("wait")
    assert (end["exit_code"], end["state"]) == (0, "exited") and "finished" in end["output"]
    assert _copies() == []


async def test_one_that_ends_in_its_call_answers_as_before(check):
    out = await _verify(check("echo fine"))
    assert (out["ok"], out["exit_code"], out["stdout_tail"], out["command"]) == (True, 0, "fine", "make test")
    assert "background_task" not in out and background_tasks._tasks == {} and _copies() == []


async def test_its_end_is_told_in_the_conversation(check, wired):  # noqa: F811
    await _verify(check("sleep 2.5; exit 3"))
    await _ended("b1")
    [(task_id, note)] = wired["posted"]
    assert task_id == "b1" and "`make test`" in note and "exit code" in note and wired["woken"] == ["b1"]


async def test_its_own_limit_ends_it_after_the_hand_back(check, monkeypatch):
    """One limit for the copying and the run, and one number told, whatever the copying took of it."""
    copy = project_verify.copy_project

    def slow(*args, **kw):
        time.sleep(1.5)
        copy(*args, **kw)
    monkeypatch.setattr(project_verify, "copy_project", slow)
    out = await _verify(check(SLOW) | {"timeout_s": 5})
    assert out["state"] == "running" and "stopped 5 s after its start" in out["note"]
    end = await _process("wait")
    assert (end["state"], end["code"], end["error"]) == ("time_limit", "time_limit", "stopped after 5 s")
    assert "stopped at its time limit, the check's own limit (5 s)" in end["ended"] and _copies() == []


async def test_the_copying_counts_into_its_limit_and_can_be_handed_back(check, monkeypatch):
    """A disk that stalls: the call ends all the same, and so does the run."""
    let_go = threading.Event()
    monkeypatch.setattr(project_verify, "copy_project", lambda *_a, stopped, **_kw: let_go.wait(20))
    monkeypatch.setattr(project_verify, "_COPY_ENDS_S", 0.1)
    out = await _verify(check(SLOW) | {"timeout_s": 5})
    assert out["state"] == "running" and out["sandbox"] is None
    end = await _process("wait")
    let_go.set()
    assert end["code"] == "time_limit" and "while the folder was still being copied" in end["error"]
    assert end.get("exit_code") is None


# ── one source for what is said of it ───────────────────────────────────────────────────────────────────────────────

_RAN = {"ok": False, "exit_code": 1, "stdout": "1 failed", "stderr": "", "sandbox": "workspace"}


@pytest.mark.parametrize("ran", [
    _RAN | {"ok": True, "exit_code": 0, "stdout": "4 passed"},
    _RAN,
    _RAN | {"stderr": "ModuleNotFoundError: No module named 'x'"},
    _RAN | {"stderr": "getaddrinfo ENOTFOUND example.org"},
    _RAN | {"sandbox_denied": True},
    _RAN | {"net_refused": ["example.org"], "note": "refused: example.org"},
    _RAN | {"exit_code": None, "code": "time_limit", "error": "stopped after 9 s"},
    _RAN | {"exit_code": None, "code": "root_swapped", "error": "swapped", "note": "a folder"},
    _RAN | {"ended_left_running": 2},
    _RAN | {"ok": True, "exit_code": 0, "fell_offline": True},
], ids=["passed", "failed", "missing", "network", "denied", "refused", "limit", "swapped", "left", "offline"])
async def test_its_end_says_what_its_call_would_have_said(check, monkeypatch, ran):
    released = asyncio.Event()

    async def stand_in(command, **_kw):
        await released.wait()
        return dict(ran)

    async def yes(*_args):
        return True, ""

    async def port():
        return 1
    monkeypatch.setattr(terminal_exec, "run", stand_in)
    monkeypatch.setattr(project_verify, "_network_allowed", yes)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    args = check("true") | {"network": "fell_offline" in ran or "net_refused" in ran}
    handed_back = await _verify(args)
    assert handed_back["state"] == "running"
    released.set()
    in_call = await _verify(args)
    end = await _process("wait", handed_back["background_task"])
    told_in_call = {key: value for key, value in in_call.items()
                    if key not in project_verify.IN_CALL_ONLY and value is not None}
    assert {key: end.get(key) for key in told_in_call} == told_in_call and len(told_in_call) >= 7
    facts = {key: value for key, value in told_in_call.items() if key in handed_back and value == handed_back[key]}
    assert {"external", "found_in", "runner_order", "ran_on", "outside_text"} <= set(facts)


async def test_its_output_is_the_projects_wherever_it_is_read(check):
    """`verify` counts as outside content in its call; so does what `process` reads of it."""
    await _verify(check(SLOW))
    read, args = await _process("read"), {"action": "read", "id": "b1"}
    assert read["external"] is True and untrusted.counts_as_external("process", args, read)
    assert untrusted.from_the_web("process", args, read) == untrusted.from_the_web("verify", {}, {})
    assert background_tasks._online(background_tasks.get("b1"))


async def test_a_hint_for_its_end_is_verifys_never_a_commands(check, monkeypatch):
    from server.orchestrator import recovery_hints
    seen = []
    monkeypatch.setattr(recovery_hints, "hint_for", lambda tool, result: seen.append((tool, "stdout" in result)))
    await turn(Model([("verify", check("sleep 2.5; exit 2"))], [("process", {"action": "wait", "id": "b1"})]),
               tools=("verify", "process"))
    assert seen[-1] == ("verify", False)


# ── a reply can't look complete ─────────────────────────────────────────────────────────────────────────────────────

async def test_the_reply_names_the_check_that_still_runs(check, held, frames, monkeypatch):  # noqa: F811
    from tests.server import test_slow_commands_reply as replies
    until, end_it = held
    args = check(until)
    monkeypatch.setattr(replies, "turn", lambda model, **kw: turn(model, tools=("verify", "process"), **kw))
    await reply(Model([("verify", args)], "All tests pass."))
    assert told(await line()) == [("make test", "running", None)]
    end_it()
    await _ended("b1")
    assert await line() == [] and frames[-1]["commands"] == []


async def test_the_next_turns_read_that_it_wasnt_finished(check):
    out = await turn(Model([("verify", check(SLOW))]), tools=("verify", "process"))
    [result] = results(out, "verify")
    assert result["state"] == "running"
    assert "not finished in the call: it went on in the background as b1" in turn_tools.block(out["tool_trace"])


# ── the copy goes, however it ends ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@MAC
@pytest.mark.parametrize("how", ["process", "user", "quit"])
async def test_a_stop_ends_its_programs_and_removes_its_copy(check, how):
    await _verify(check(SLOW))
    task = background_tasks.get("b1")
    assert len(_copies()) == 1 and not _group_gone(task.group)
    if how == "process":
        assert (await _process("stop"))["note"] == "stopped"
    elif how == "user":
        await background_tasks.stop(task, by="user")
    else:
        await background_tasks.stop_all()
    assert _group_gone(task.group) and _copies() == []
    assert task.state == "stopped"


@pytest.mark.macos
@MAC
async def test_after_a_crash_the_next_start_ends_its_programs_and_removes_its_copy(check, monkeypatch):
    await _verify(check(SLOW))
    task = background_tasks.get("b1")

    async def gone(_task):
        pass
    monkeypatch.setattr(background_tasks, "_ended", gone)
    monkeypatch.setattr(project_verify, "_cleanup", lambda _area: None)         # the server that would have is dead
    background_tasks._reset_for_tests()
    assert not _group_gone(task.group)
    background_tasks.boot_sweep()                                               # as `main.lifespan` orders them
    await asyncio.wait({task.future}, timeout=10)
    assert _group_gone(task.group) and len(_copies()) == 1
    project_verify.sweep()
    assert _copies() == []


async def test_a_turn_stopped_during_the_wait_stops_it(check, monkeypatch):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 20)
    call = asyncio.ensure_future(_verify(check(SLOW)))
    await _until(lambda: background_tasks._in_call)
    [task] = background_tasks._in_call.values()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await _until(lambda: _group_gone(task.group))              # a slow machine clears a killed program away a moment later
    assert _group_gone(task.group) and _copies() == [] and background_tasks._tasks == {}


async def test_one_stopped_while_its_folder_is_copied_leaves_no_copy(check, monkeypatch):
    """The thread that copies can't be stopped from outside: it must see the stop, or it writes on into a folder that
    is being removed."""
    wrote = []

    def slow(_src, dst, *, stopped, **_kw):
        dst.mkdir()
        for n in range(200):
            if stopped():
                return
            time.sleep(0.2)
            (dst / f"{n}").mkdir(parents=True)          # the write that was under way as the stop came
            (dst / f"{n}" / "file").write_text("x")
            wrote.append(n)
    monkeypatch.setattr(project_verify, "copy_project", slow)
    out = await _verify(check(SLOW))
    assert out["state"] == "running"
    await _until(lambda: wrote)
    await _process("stop")
    count = len(wrote)
    assert _copies() == []
    await asyncio.sleep(0.5)
    assert len(wrote) == count < 200 and _copies() == []


def test_a_stopped_copy_puts_nothing_more_into_the_folder(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    for n in range(20):
        (source / f"f{n}").write_text("x")
    asked = iter([False] * 7 + [True] * 100)
    project_verify.copy_project(source, tmp_path / "dst", stopped=lambda: next(asked))
    assert 0 < len(list((tmp_path / "dst").iterdir())) < 20


# ── beside a command that runs alone ────────────────────────────────────────────────────────────────────────────────

async def test_a_command_that_began_alone_during_its_card_keeps_it_from_starting(check, monkeypatch):
    async def meanwhile(*_args):
        task = background_tasks.begin("git config", conversation_id=CONV, cwd="/", run_id=None, unattended=False,
                                      background=False)
        task.alone, task.future = "git_config", asyncio.get_running_loop().create_future()
        background_tasks._alone[task.id] = task
        return True, ""

    async def port():
        return 1
    monkeypatch.setattr(project_verify, "_network_allowed", meanwhile)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    out = await _verify(check(SLOW) | {"network": True})
    assert (out["executed"], out["code"]) == (False, "command_running") and _copies() == []
