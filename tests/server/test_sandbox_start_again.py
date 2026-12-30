"""Whether macOS's sandbox starts here is tested by one thread, from the server's start on. An open answer counts as yes:
the command is started as confined or not at all. Only a definite no is "no sandbox", and it is tested again too."""
import asyncio
import contextlib
import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (background_tasks, checkpoints, command_confirm, command_sandbox, permission_store,
                             permissions, root_pin, run_registry, run_temp, settings_service, terminal_exec, workspace_paths)
from tests.server.conftest import SOON_S
from tests.server.test_s5a_permission_modes import _set

CONV = "c-start"
SLOW = subprocess.TimeoutExpired("sandbox-exec", 10)
NO_ANSWER = [SLOW, OSError(35, "too many processes"), -9]


def _until(holds, seconds=30.0) -> bool:
    end = time.monotonic() + seconds
    while not holds() and time.monotonic() < end:
        time.sleep(0.005)
    return bool(holds())


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """A stand-in for sandbox-exec: it notes that it was started and becomes the command, or, when a file of that name is
    beside it, fails as macOS's does (`broken`) or gives no answer (`hangs`)."""
    exe = tmp_path / "stand-in" / "sandbox-exec"
    exe.parent.mkdir()
    exe.write_text(f"""#!/bin/bash
echo started >> "{exe.parent}/log"
if [ -e "{exe.parent}/broken" ]; then echo "sandbox-exec: sandbox_apply: Operation not permitted" >&2; exit 71; fi
if [ -e "{exe.parent}/hangs" ]; then exec /bin/sleep 30; fi
shift 2; exec "$@"
""")
    exe.chmod(0o755)
    monkeypatch.setattr(command_sandbox, "_SANDBOX_EXEC", str(exe))
    if sys.platform != "darwin":           # Linux's own answer stays: macOS's call for it isn't there
        monkeypatch.setattr(workspace_paths, "name_on_disk", lambda path: None)
    monkeypatch.setattr(command_sandbox.sys, "platform", "darwin")
    command_sandbox._reset_for_tests()
    yield SimpleNamespace(folder=exe.parent, break_it=lambda: (exe.parent / "broken").touch(),
                          hang_it=lambda: (exe.parent / "hangs").touch(),
                          started=lambda: (exe.parent / "log").read_text().count("started")
                          if (exe.parent / "log").exists() else 0)
    command_sandbox._reset_for_tests()


@pytest.fixture
def starts(mac, monkeypatch):
    """What each start of the test answers, in order; the last one from then on."""
    plan, real = SimpleNamespace(answers=[SLOW], calls=[], told=[]), subprocess.Popen

    def start(argv, *args, **kw):
        if argv[0] != command_sandbox._SANDBOX_EXEC:
            return real(argv, *args, **kw)
        plan.calls.append(threading.current_thread())
        answer = plan.answers.pop(0) if len(plan.answers) > 1 else plan.answers[0]
        if isinstance(answer, OSError):
            raise answer

        def wait(timeout):
            if isinstance(answer, BaseException):
                raise answer
            return answer
        return SimpleNamespace(wait=wait, kill=lambda: None)
    monkeypatch.setattr(command_sandbox.subprocess, "Popen", start)
    monkeypatch.setattr(command_sandbox, "_AGAIN_S", (0.02,))
    plan.ask = lambda *answers: (setattr(plan, "answers", list(answers)), command_sandbox.start_asking(
        lambda: plan.told.append(command_sandbox.available())))
    yield plan
    command_sandbox.stop_asking()
    for thread in threading.enumerate():        # a test still under way would go on with the next one's stand-in
        if thread.name == "sandbox-start":
            thread.join(10)


# ── the answer ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("first", NO_ANSWER, ids=["out of time", "can't be started", "killed"])
def test_no_answer_counts_as_yes_and_is_asked_again(starts, monkeypatch, first):
    starts.ask(first, first, first)
    assert _until(lambda: len(starts.calls) > 3)
    assert command_sandbox.available() is True and command_sandbox.sure() is False
    starts.answers = [0]
    assert _until(command_sandbox.sure) and command_sandbox.available() is True
    asked = len(starts.calls)
    time.sleep(0.1)
    assert len(starts.calls) == asked                          # a yes is the last
    assert starts.told == []                                   # and nothing shown to him was wrong
    assert threading.current_thread() not in starts.calls      # no caller waits for a test


@pytest.mark.parametrize("code", [71, 65, 1])
def test_an_error_is_a_no_until_a_later_test_starts_it(starts, code):
    starts.ask(SLOW, code)
    assert _until(lambda: not command_sandbox.available())
    starts.answers = [SLOW]                                    # no answer changes nothing
    time.sleep(0.1)
    assert command_sandbox.available() is False
    starts.answers = [0]
    assert _until(command_sandbox.available)
    assert _until(lambda: starts.told == [False, True])        # each change once


def test_available_starts_nothing_and_waits_for_nothing(starts, monkeypatch):
    goes = threading.Event()
    monkeypatch.setattr(command_sandbox, "_starts", lambda begun: goes.wait(60))
    assert command_sandbox.available() is True and command_sandbox._asking is None      # nobody asked: it doesn't either
    starts.ask(0)
    began = time.monotonic()
    assert command_sandbox.available() is True and command_sandbox.sure() is False      # while a test is under way
    assert time.monotonic() - began < SOON_S and starts.calls == []
    goes.set()
    assert _until(command_sandbox.sure)


def test_nor_with_no_folder_to_test_it_in(starts, monkeypatch):
    real, fails = command_sandbox.tempfile.TemporaryDirectory, [1, 1]

    def folder(*args, **kw):
        if fails:
            fails.pop()
            raise OSError(28, "no space")
        return real(*args, **kw)
    monkeypatch.setattr(command_sandbox.tempfile, "TemporaryDirectory", folder)
    starts.ask(0)
    assert _until(command_sandbox.sure) and starts.told == []


@pytest.mark.parametrize("missing", ["not a Mac", "no sandbox-exec"])
def test_where_there_is_nothing_to_test_it_is_a_no_at_once(starts, monkeypatch, missing):
    if missing == "not a Mac":
        monkeypatch.setattr(command_sandbox.sys, "platform", "linux")
    else:
        monkeypatch.setattr(command_sandbox, "_SANDBOX_EXEC", "/nowhere/sandbox-exec")
    starts.ask(0)
    assert command_sandbox.available() is False and command_sandbox._asking is None and starts.calls == []


def test_the_tests_grow_apart_and_dont_end(starts, monkeypatch):
    waited = []
    monkeypatch.undo()
    monkeypatch.setattr(command_sandbox, "_available", None)
    answers = [None, False, None, False, False, None, True]
    monkeypatch.setattr(command_sandbox, "_starts", lambda begun: answers.pop(0))
    asking = command_sandbox._Asking(lambda: None)
    asking.poke = SimpleNamespace(wait=waited.append, clear=lambda: None)
    asking.run()
    assert waited == [5, 15, 60, 300, 300, 300] and answers == []


def test_an_error_of_arslans_own_doesnt_end_them(starts, monkeypatch):
    written, fails = command_sandbox.commands_profile, [1]

    def profile(*args, **kw):
        if fails:
            fails.pop()
            raise ValueError("a folder that can't be written into a profile")
        return written(*args, **kw)
    monkeypatch.setattr(command_sandbox, "commands_profile", profile)
    starts.ask(0)
    assert _until(command_sandbox.sure)


def test_without_a_thread_it_stays_open(starts, monkeypatch):
    def started(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(threading.Thread, "start", started)
    starts.ask(0)
    assert command_sandbox.available() is True and command_sandbox.sure() is False


def test_a_stopped_server_asks_no_more(starts, monkeypatch):
    starts.ask(SLOW)
    assert _until(lambda: starts.calls)
    monkeypatch.setattr(command_sandbox, "_AGAIN_S", (60,))
    asking = command_sandbox._asking
    monkeypatch.setattr(command_sandbox, "_starts", lambda begun: starts.told.append("asked"))
    command_sandbox.stop_asking()
    time.sleep(0.1)
    assert asking.stopped and starts.told == []


def test_an_answer_after_the_stop_counts_for_nothing(starts, monkeypatch):
    goes, ends = threading.Event(), threading.Event()

    def slow(begun):
        goes.wait(60)
        ends.set()
        return False
    monkeypatch.setattr(command_sandbox, "_starts", slow)
    starts.ask(SLOW)
    command_sandbox.stop_asking()
    goes.set()
    assert ends.wait(30)
    time.sleep(0.1)
    assert command_sandbox.available() is True and starts.told == []


def _files(kind="start-test-") -> list:
    return sorted(one.name for one in command_sandbox.profile_folder().glob(f"{kind}*"))


def test_a_test_that_gives_no_answer_ends_at_its_limit(mac, monkeypatch):
    mac.hang_it()
    assert command_sandbox._START_TEST_S == 10
    monkeypatch.setattr(command_sandbox, "_START_TEST_S", 0.3)
    children, began = [], time.monotonic()
    assert command_sandbox._starts(children.append) is None
    assert 0.3 <= time.monotonic() - began < 10 and children[0].poll() is not None and _files() == []


@pytest.mark.parametrize("by", ["the server's stop", "a new start"])
def test_a_test_under_way_leaves_nothing_behind(mac, by):
    mac.hang_it()
    command_sandbox.start_asking(lambda: None)
    asking = command_sandbox._asking
    assert _until(lambda: asking.child is not None) and asking.child.poll() is None and len(_files()) == 1
    began = time.monotonic()
    if by == "a new start":
        (mac.folder / "hangs").unlink()
        command_sandbox.start_asking(lambda: None)
        assert _until(command_sandbox.sure)
    else:
        command_sandbox.stop_asking()
    assert not asking.is_alive() and asking.stopped and asking.child.poll() is not None
    assert time.monotonic() - began < 5 and _until(lambda: _files() == [])


def test_nor_one_whose_process_starts_as_the_server_stops(mac):
    mac.hang_it()
    asking = command_sandbox._Asking(lambda: None)
    asking.end()
    began, children = time.monotonic(), []
    assert command_sandbox._starts(lambda child: (children.append(child), asking.begun(child))) is None
    assert time.monotonic() - began < 5 and children[0].poll() is not None


def test_what_a_killed_server_left_goes_at_the_next_start_and_only_that(starts):
    folder = command_sandbox.profile_folder()
    left, commands = folder / "start-test-1-a.sb", folder / "1-a.sb"
    left.touch()
    commands.touch()
    try:
        starts.ask(0)
        assert _until(command_sandbox.sure) and _until(lambda: not left.exists()) and commands.exists()
    finally:
        left.unlink(missing_ok=True)
        commands.unlink()


async def test_the_server_asks_from_its_start_and_tells_its_windows(starts, monkeypatch):
    """A window that says "the sandbox isn't running" reads its mode again; undo's own notice stays as it was."""
    from server import main
    seen, loop = [], threading.current_thread()
    real = permissions.ask_windows_again
    monkeypatch.setattr(permissions, "ask_windows_again", lambda: (seen.append(("on", threading.current_thread())), real()))
    monkeypatch.setattr(permissions, "_NO_CHECKPOINT", {"b"})
    sinks = {one: lambda frame, one=one: seen.append((one, frame)) for one in "ab"}
    for one, sink in sinks.items():
        run_registry.attach_sink(one, sink)
    starts.answers = [SLOW, 71]
    app = main.create_app()
    try:
        async with main.lifespan(app):
            for _ in range(500):
                if len(seen) >= 3:
                    break
                await asyncio.sleep(0.01)
            assert command_sandbox.available() is False
        assert command_sandbox._asking is None
    finally:
        for one, sink in sinks.items():
            run_registry.detach_sink(one, sink)
    assert seen.pop(0) == ("on", loop)                         # a socket is written to from its own thread
    assert sorted(seen, key=str) == [("a", {"type": "permission_mode_changed", "undo_off": False}),
                                     ("b", {"type": "permission_mode_changed", "undo_off": True})]


# ── one command ──────────────────────────────────────────────────────────────

@pytest.fixture
async def command(mac, execution_db, monkeypatch, tmp_path):
    """run_command as the model calls it, with the real gate and executor and the stand-in for sandbox-exec."""
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    work, cards = tmp_path / "work", []
    work.mkdir()

    async def answer(value):
        return value
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", lambda db: answer(work))
    monkeypatch.setattr(settings_service, "workspace_dir", lambda db: answer(work))
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_where_the_work_folder_is", lambda: answer("elsewhere"))
    monkeypatch.setattr("server.services.sandbox_proxy.port", lambda: answer(None))
    monkeypatch.setattr(command_sandbox, "_pty_issue", "file-issue-extension")

    async def run(command="echo hi > made.txt", *, tool="run_command", before=None, click=False, host_check=False,
                  ladder=False, **args):
        """`before`: what happens after the gate, right before the command's sandbox is made. `ladder`: what the mode
        answers by itself is answered so."""
        build = command_sandbox.in_thread

        async def later(made, *a, **kw):
            if before is not None:
                before()
            return await build(made, *a, **kw)
        monkeypatch.setattr(command_sandbox, "in_thread", later)

        async def card(command, argv, **kw):
            cards.append(command)
            allowed = click() if callable(click) else click
            permissions.LAST_DECISION.set(permissions.Decision(allowed, "user"))
            return allowed

        async def surface(frame):
            cards.append(frame.get("perm_kind"))
            return {"approved": False, "scope": None, "note": "", "by": "mac", "call_id": frame.get("call_id")}
        nobody = command_gate.fire_runs_commands(CONV)
        try:
            with contextlib.nullcontext() if nobody else permissions.asking_with(surface):
                return await tool_loop._run_tool(tool, {"command": command, **args} if tool == "run_command" else args, "{}",
                                                 ToolTurn(resolve_tools=lambda: answer([{"key": tool, "description": "run"}]),
                                                          emit=lambda e: None, tool_timeout_s=20, tool_trace=[], convo=[],
                                                          confirm_command=command_confirm.Confirmations(CONV).command
                                                          if ladder else card, conversation_id=CONV, host_check=host_check))
        finally:
            monkeypatch.setattr(command_sandbox, "in_thread", build)
    yield SimpleNamespace(run=run, cards=cards, work=work, mac=mac, made=lambda: (work / "made.txt").exists())


def _turns_to_no():
    command_sandbox._available = False


async def test_while_the_answer_is_open_a_command_runs_confined_with_no_card(command):
    await _set(CONV, "ask_risky")
    result = await command.run()
    assert (result["ok"], result["sandbox"], result["stderr"]) == (True, "workspace", "")
    assert command.cards == [] and command.made() and command.mac.started() == 1


async def test_a_no_asks_and_a_later_yes_doesnt(command):
    await _set(CONV, "ask_risky")
    _turns_to_no()
    assert (await permissions.mode_for(CONV)).fallback == "sandbox_off"
    await command.run()
    assert command.cards and not command.made() and command.mac.started() == 0
    command_sandbox._available = True
    assert (await permissions.mode_for(CONV)).fallback == ""
    command.cards.clear()
    assert (await command.run())["sandbox"] == "workspace" and command.cards == [] and command.made()


async def test_the_mode_says_when_the_sandbox_cant_start_here(command):
    from server.api.conversations import _permission_mode_out
    from server.db import session as db_session

    async def said():
        async with db_session.AsyncSessionLocal() as db:
            out = await _permission_mode_out(db, CONV)
        return out["mode"], out["no_sandbox"]
    await _set(CONV, "full_access")
    assert await said() == ("full_access", False)              # nobody knows yet: nothing is shown
    _turns_to_no()
    assert await said() == ("full_access", True)
    command_sandbox._available = True
    assert await said() == ("full_access", False)


async def _foreground(command):
    return await command.run(before=_turns_to_no)


async def _background(command):
    background_tasks._reset_for_tests()
    task = await command.run(before=_turns_to_no, run_in_background=True)
    for _ in range(500):
        if command.mac.started() or command.made():
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    return task


async def _fire(command):
    with command_gate.scheduled_fire(CONV):
        return await command.run("echo hi", before=_turns_to_no)


async def _goal_check(command):
    return await command.run(before=_turns_to_no, host_check=True)


async def _plan(command):
    await _set(CONV, "plan")
    return await command.run("echo hi", before=_turns_to_no)


async def _unread(command):
    await _set(CONV, "full_access")
    return await command.run("tar -cf made.txt --to-command=true .", before=_turns_to_no)


async def _verify(command):
    (command.work / "Makefile").write_text("test:\n\techo hi\n")
    return await command.run(tool="verify", before=_turns_to_no)


async def _outside(command):
    """His click lets it out: it still has the floor it was judged with."""
    return await command.run(before=_turns_to_no, click=True, outside_sandbox=True, why="w")


@pytest.mark.parametrize("way", [_foreground, _background, _fire, _goal_check, _plan, _unread, _verify, _outside])
async def test_what_was_judged_as_confined_starts_so_though_the_answer_turned_to_no(command, way):
    await _set(CONV, "ask_risky")
    result = await way(command)
    assert command_sandbox._available is False and command.mac.started() == 1, result
    assert command.made() or way in (_fire, _plan, _unread, _verify), result
    assert result.get("sandbox") != "unavailable"


@pytest.mark.parametrize("way", [_foreground, _background, _fire, _goal_check, _plan, _unread, _verify, _outside])
async def test_and_where_the_sandbox_cant_start_nothing_runs(command, way):
    command.mac.break_it()
    await _set(CONV, "ask_risky")
    result = await way(command)
    assert command.mac.started() == 1 and not command.made(), result
    assert result.get("sandbox") != "unavailable"


async def test_a_sub_sessions_command_too(command, monkeypatch):
    monkeypatch.setattr(settings_service, "run_sub_folder", lambda: ("sub",))
    result = await command.run(before=_turns_to_no)
    assert command.mac.started() == 1 and result["sandbox"] == "workspace"


async def test_a_yes_that_comes_while_its_card_is_open_counts_from_the_next_command(command):
    await _set(CONV, "ask_risky")
    _turns_to_no()

    def click():
        command_sandbox._available = True
        return True
    result = await command.run(click=click)
    assert (result["sandbox"], command.mac.started()) == ("unavailable", 0)        # as his click's card said
    command.cards.clear()
    assert (await command.run())["sandbox"] == "workspace" and command.cards == []


@pytest.mark.parametrize("asks_to_leave", [False, True])
async def test_with_no_card_a_yes_that_has_come_by_the_start_confines_it(command, monkeypatch, asks_to_leave):
    """Full access: nobody was told that it runs without the sandbox, so it doesn't once the sandbox is known to work."""
    await _set(CONV, "full_access")
    _turns_to_no()

    async def saved(*args, **kw):
        command_sandbox._available = True
    monkeypatch.setattr(checkpoints, "ensure", saved)
    result = await command.run(ladder=True, **({"outside_sandbox": True, "why": "w"} if asks_to_leave else {}))
    assert command.cards == [] and command.made() and command.mac.started() == 1, result
    assert result["sandbox"] == ("outside" if asks_to_leave else "workspace")


async def test_a_call_made_within_another_begins_with_the_answer_as_it_is_now(command):
    _turns_to_no()
    with command_sandbox.one_answer():
        command_sandbox._available = True
        assert command_sandbox.available() is False
        with command_sandbox.one_answer():
            assert command_sandbox.available() is True
        assert command_sandbox.available() is False


async def test_a_background_command_that_never_started_ends_by_saying_so(command):
    command.mac.break_it()
    background_tasks._reset_for_tests()
    started = await command.run("echo hi", run_in_background=True)
    task = background_tasks._tasks[started["background_task"]]
    for _ in range(500):
        if task.state == "failed":
            break
        await asyncio.sleep(0.01)
    note = background_tasks.ended_note(task)
    assert "it never started" in note and "nothing ran" in note and "run again" in note
    for untrue in ("in the sandbox with", "couldn't run on", "after 0 s", "output"):
        assert untrue not in note
    assert background_tasks._tail(task) == ""
    assert "nothing ran" in background_tasks.read(task)["error"]


async def test_verify_says_with_it_that_nothing_ran_and_to_run_it_again(command):
    command.mac.break_it()
    result = await _verify(command)
    assert (result["executed"], result["code"]) == (False, "sandbox_not_started")
    assert result["note"] == terminal_exec.NOT_STARTED["note"]


@pytest.mark.parametrize("fails", ["a folder was replaced", "its pins can't be read", "its temp folder can't be held"])
async def test_a_start_that_fails_leaves_no_descriptor_open(command, monkeypatch, fails):
    def raising(error):
        def raises(*args, **kw):
            raise error
        return raises
    await command.run("echo hi")
    if fails == "its temp folder can't be held":
        monkeypatch.setattr(run_temp, "hold", raising(OSError(24, "too many open files")))
    else:
        monkeypatch.setattr(command_sandbox, "check_pins", raising(
            root_pin.Swapped(command.work, "isn't the folder it was") if fails == "a folder was replaced"
            else OSError(5, "input/output error")))
    open_now = len(os.listdir("/dev/fd"))
    results = [await command.run("echo hi") for _ in range(3)]
    assert not any(result["ok"] for result in results) and len(os.listdir("/dev/fd")) <= open_now
    if fails == "a folder was replaced":                       # that is why nothing ran, not the sandbox
        assert {result["code"] for result in results} == {"root_swapped"}


async def test_what_never_started_uses_no_grant(command, monkeypatch):
    """`not_started` in the result: the execute stage writes no use of a standing permission for it."""
    command.mac.break_it()
    result = await terminal_exec.run("echo hi", cwd=command.work, sandbox=True)
    assert result["not_started"] is True and "not_started" not in await command.run()


def test_a_pipe_still_open_in_something_means_it_began():
    read, write = os.pipe()
    os.set_blocking(read, False)
    try:
        assert terminal_exec._began(read) is True
        os.close(write)
        assert terminal_exec._began(read) is False             # closed with nothing said
    finally:
        os.close(read)


async def test_a_sandbox_that_doesnt_start_says_so_plainly(command):
    command.mac.break_it()
    asked = []
    command_sandbox._asking = SimpleNamespace(poke=SimpleNamespace(set=lambda: asked.append(1)), end=lambda: None)
    result = await command.run()
    assert {key: result[key] for key in ("ok", "executed", "exit_code", "code", "stderr")} == {
        "ok": False, "executed": False, "exit_code": None, "code": "sandbox_not_started", "stderr": ""}
    assert result["summary"].endswith(result["error"])                             # what the step shows him
    assert "nothing ran" in result["error"] and "again" in result["note"] and "sandbox_apply" not in str(result)
    assert asked == [1] and not command.made()                                     # and it is tested now


async def test_a_command_cant_pass_itself_off_as_one_that_didnt_start(command):
    """It ran, whatever it prints and however it ends: its output came from it."""
    result = await command.run('echo hi > made.txt; echo "sandbox-exec: sandbox_apply: Operation not permitted" >&2; exit 71')
    assert (result["exit_code"], result.get("code")) == (71, None) and "sandbox_apply" in result["stderr"]
    assert result.get("executed") is not False


async def test_nothing_is_added_to_a_command_once_the_sandbox_started(command, monkeypatch):
    seen, real = [], asyncio.create_subprocess_exec

    async def spawned(*argv, **kw):
        seen.append(argv[3:])
        return await real(*argv, **kw)
    monkeypatch.setattr(terminal_exec.asyncio, "create_subprocess_exec", spawned)
    await command.run("echo hi")
    before = len(os.listdir("/dev/fd"))
    await command.run("echo hi")
    command_sandbox._available = True
    await command.run("echo hi")
    assert len(seen[0]) > len(seen[2]) and seen[2] == (*terminal_exec.SHELL, "-c", "echo hi")
    assert len(os.listdir("/dev/fd")) <= before
    command_sandbox._available = None
    opened = await command.run("echo /dev/fd/*")
    command_sandbox._available = True
    assert len(opened["stdout"].split()) == len((await command.run("echo /dev/fd/*"))["stdout"].split())      # nor is a descriptor


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
async def test_with_the_answer_open_a_command_really_runs_in_the_sandbox(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    command_sandbox._reset_for_tests()
    result = await terminal_exec.run(f"echo in > a.txt; echo out > {tmp_path}/b.txt", cwd=work, sandbox=True)
    assert not command_sandbox.sure()
    assert result["sandbox"] == "workspace" and (work / "a.txt").exists() and not (tmp_path / "b.txt").exists()
    assert command_sandbox._starts() is True

