"""v0.1.69: the user's Stop ends what that turn started in the background, handed back or asked for alike, but for a
command that listens on a port then. What is left wakes no turn, and the conversation says what it is.

A whole run (`host_run.execute`) with a scripted model and real commands, stopped as the window stops it
(POST /runs/{id}/cancel)."""
from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys

import pytest
from sqlalchemy import select

from arslan import execution_budget
from server.api import runs
from server.db import session as db_session
from server.db.models import ArslanMessage
from server.orchestrator import untrusted
from server.services import (background_jobs, background_tasks, command_sandbox, permissions, run_redact,
                             run_registry, running_now, sub_sessions)
from server.ws import arslan as ws_arslan
from tests.server.test_background_tasks_1266 import CONV, _ended, _group_gone, _run, wired  # noqa: F401 — a fixture
from tests.server.test_slow_commands import Model, app_folder, carrying, quick, turn  # noqa: F401 — fixtures
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401 — a fixture
from tests.server.test_slow_commands_reply import reply

POST = background_tasks._post                    # `wired` replaces it
MAC = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(),
                         reason="which process listens is read from macOS's libproc")
BOTH = pytest.mark.parametrize("asked", [True, False], ids=["run_in_background", "handed back"])
#: Listens, in `how`'s process, then writes its number to `up`; ends once there is a file `end`.
CODE = """
import os, socket, sys, time
if "apart" in sys.argv:
    if os.fork():
        time.sleep(60)
    os.setsid()
s = socket.socket()
s.bind(("127.0.0.1", 0))
if "deaf" not in sys.argv:
    s.listen()
open("up.new", "w").write(str(os.getpid()))
os.rename("up.new", "up")
while not os.path.exists("end"):
    time.sleep(0.1)
"""
SERVER = "python3 server.py"


def call(command: str, asked: bool = True) -> tuple:
    return "run_command", {"command": command, **({"run_in_background": True} if asked else {})}


@pytest.fixture(autouse=True)
def _stopped_runs(monkeypatch):
    """Run numbers start again in the next test's database."""
    monkeypatch.setattr(sub_sessions, "_stopped_runs", set())


@pytest.fixture
def stopped(quick, monkeypatch):  # noqa: F811
    """`await stopped(calls)`: a turn that makes them is stopped by the user while its model answers. Whether the
    conversation is idle is really asked."""
    monkeypatch.setattr(background_tasks, "_idle", sub_sessions._idle)
    (quick["ws"] / "server.py").write_text(CODE)

    async def run(calls, *, up: bool = False, stop=press) -> None:
        async def model(_request):
            for _ in range(200 if up else 0):
                if (quick["ws"] / "up").exists():
                    break
                await asyncio.sleep(0.05)
            quick["pressed"] = asyncio.create_task(stop(run_registry.active_for(CONV)[0]))
            await asyncio.sleep(30)
        await reply(Model(calls, model))
        await quick["pressed"]
        await said()
    return run


async def press(run_id: int) -> None:
    async with db_session.AsyncSessionLocal() as db:
        await runs.cancel_run(run_id, db)


async def said() -> None:
    """What a stop or an end still says is said."""
    while going := {one for one in background_tasks._enders if not one.done()}:
        await asyncio.wait(going)


async def left() -> list[tuple]:
    """The conversation's lines about what the stop left, as the window has them after a reload."""
    rows = [row["background_end"] for row in await ws_arslan._history(CONV) if row.get("background_end")]
    return [(row["left"], row["command"], row["state"]) for row in rows]


def states() -> list[tuple]:
    return [(task.state, task.stopped_by) for task in background_tasks.for_conversation(CONV)]


# ── gone, with no note and no turn ──────────────────────────────────────────────────────────────────────────────────

@BOTH
async def test_a_scan_ends_with_no_note_and_no_turn(stopped, quick, asked):  # noqa: F811
    await stopped([call("sleep 60 & sleep 61", asked), call("sleep 62", asked)])
    assert states() == [("stopped", "run_end")] * 2
    assert all(_group_gone(task.group) for task in background_tasks.for_conversation(CONV))
    assert quick["posted"] == [] and quick["woken"] == [] and await left() == []
    assert not background_tasks.running_runs()


async def test_one_that_ends_by_itself_as_the_stop_runs_wakes_no_turn(stopped, quick, monkeypatch):  # noqa: F811
    """Its end is being told when Stop is pressed; it was not stopped, so its message stays."""
    telling, on, real = asyncio.Event(), asyncio.Event(), background_tasks._say

    async def say(task):
        telling.set()
        await on.wait()
        return await real(task)
    monkeypatch.setattr(background_tasks, "_say", say)

    async def stop(run_id):
        await telling.wait()
        await press(run_id)
        while run_registry.active_for(CONV):
            await asyncio.sleep(0.05)
        on.set()
    await stopped([call("sleep 1")], stop=stop)
    assert states() == [("exited", None)]
    assert [one for one, _ in quick["posted"]] == ["b1"] and quick["woken"] == []


@pytest.mark.parametrize("early", [True, False], ids=["just before", "just after"])
async def test_one_that_is_handed_back_as_the_stop_runs_ends(quick, monkeypatch, early):  # noqa: F811
    real = background_tasks.to_background

    def handing(task, *, moved):
        if early:
            assert run_registry.cancel(task.run_id)
        real(task, moved=moved)
        quick["pressed"], quick["group"] = asyncio.create_task(press(task.run_id)), task.group
    monkeypatch.setattr(background_tasks, "to_background", handing)
    if early:                           # the mark goes first, as in `cancel_run`
        monkeypatch.setattr(sub_sessions, "was_stopped", lambda _run_id: True)
    await reply(Model([call("sleep 60", False)], lambda _request: asyncio.sleep(30)))
    await asyncio.wait({quick["pressed"]})      # a run that is over by then has nothing to cancel
    await said()
    assert states() == [("stopped", "run_end")] and _group_gone(quick["group"])
    assert quick["posted"] == [] and quick["woken"] == [] and await left() == []


async def test_a_second_press_cuts_nothing_short(stopped, quick, monkeypatch):  # noqa: F811
    """Pressed again while it is still being read what listens: everything ends all the same."""
    real, reading = background_tasks._listening, asyncio.Event()

    async def slowly(tasks):
        reading.set()
        await asyncio.sleep(0.5)
        return await real(tasks)
    monkeypatch.setattr(background_tasks, "_listening", slowly)

    async def stop(run_id):
        await press(run_id)
        await reading.wait()
        assert run_registry.cancel(run_id)
    await stopped([call("sleep 60")], stop=stop)
    assert states() == [("stopped", "run_end")] and quick["posted"] == []


async def test_what_cant_be_read_is_ended(stopped, monkeypatch):
    def unreadable(_groups):
        raise running_now.Unreadable("no list")
    monkeypatch.setattr(running_now, "listening", unreadable)
    await stopped([call("sleep 60")])
    assert states() == [("stopped", "run_end")] and await left() == []


async def test_what_an_earlier_turn_started_goes_on_and_its_end_wakes_a_turn(stopped, quick):  # noqa: F811
    await reply(Model([call("sleep 5")], "Started."))
    await stopped([call("sleep 60"), ("process", {"action": "read", "id": "b1"})])
    assert states() == [("running", None), ("stopped", "run_end")] and await left() == []
    await _ended("b1")
    assert [one for one, _ in quick["posted"]] == ["b1"] and quick["woken"] == ["b1"]


async def test_the_stop_of_a_job_ends_its_commands_too(quick, monkeypatch):  # noqa: F811
    """A sub-session's turn, and any other job, is stopped through its job (`background_jobs.stop`)."""
    job = background_jobs.Job("job-1", CONV, "goal", [])
    monkeypatch.setitem(background_jobs._jobs, "job-1", job)

    async def model(_request):
        assert background_jobs.stop(CONV, "job-1")
        await asyncio.sleep(30)

    async def work():
        background_jobs._inside_job.set("job-1")
        await reply(Model([call("sleep 60")], model))
    job.task = asyncio.create_task(work())
    await asyncio.wait({job.task})
    await said()
    assert states() == [("stopped", "run_end")] and quick["posted"] == []


# ── kept: it listens ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@MAC
@BOTH
async def test_a_server_that_listens_stays_is_shown_and_wakes_nothing_when_it_ends(stopped, quick, asked):  # noqa: F811
    await stopped([call(f"{SERVER} | cat", asked), call("sleep 60", asked)], up=True)        # a child of the command
    assert states() == [("running", None), ("stopped", "run_end")]
    assert await left() == [("listens", f"{SERVER} | cat", "running")] and quick["posted"] == []
    [message] = [row for row in await ws_arslan._history(CONV) if row.get("background_end")]
    assert "b1" in message["content"] and "Background page" in message["content"]
    assert [row["state"] for row in background_tasks.listed(CONV)["tasks"]] == ["running", "stopped"]
    (quick["ws"] / "end").touch()
    await _ended("b1")
    assert [one for one, _ in quick["posted"]] == ["b1"] and quick["woken"] == []       # the next turn reads it


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("how", ["not yet", "bound only"])
async def test_a_server_that_doesnt_listen_yet_is_ended(stopped, how):
    await stopped([call(f"sleep 2; {SERVER}" if how == "not yet" else f"{SERVER} deaf")], up=how != "not yet")
    assert states() == [("stopped", "run_end")] and await left() == []


@pytest.mark.macos
@MAC
async def test_what_the_user_stops_later_is_told_as_ever(stopped, quick):  # noqa: F811
    await stopped([call(SERVER)], up=True)
    await background_tasks.stop(background_tasks.get("b1"), by="user")
    await _ended("b1")
    assert "the user stopped it" in quick["posted"][0][1] and quick["woken"] == []


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("kind, kept", [("unread", True), ("git_config", False), ("app_data", False), ("verify", False),
                                        ("propose_capability", False), ("unread and app_data", False),
                                        ("unread and git_config", False)])
async def test_which_kinds_are_kept(quick, app_folder, kind, kept):  # noqa: F811
    """Never one whose permission was for that command alone, nor what isn't a command of the model's."""
    (quick["ws"] / "server.py").write_text(CODE)
    kinds = [one for one in kind.split(" and ") if one in background_tasks.ALONE]
    with contextlib.ExitStack() as marks:
        for one in kinds:
            marks.enter_context(carrying(one, app_folder))
        out = await _run(call(SERVER)[1])
    task = background_tasks.get(out["background_task"])
    while not (quick["ws"] / "up").exists():
        await asyncio.sleep(0.05)
    assert task.alone == (kinds[-1] if kinds else None)
    if not kinds:
        task.tool = kind
    assert await background_tasks._listening([task]) == ([task] if kept else [])
    task.tool = "run_command"


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("opened", [True, False], ids=["an app's folder open", "none open"])
async def test_an_unread_server_is_ended_when_an_apps_folder_is_open_to_it(
        stopped, quick, unread, monkeypatch, tmp_path, opened):  # noqa: F811
    """Through the real gate and the real Stop: it counts as `app_data`, though it can't be read either."""
    home = tmp_path.resolve() / "home"
    (home / "Library/Messages").mkdir(parents=True)
    (home / "Library/Messages/chat.txt").write_text("private")
    monkeypatch.setenv("HOME", str(home))

    async def ask(frame):
        return {"approved": True, "by": "mac", "scope": "once", "note": "", "call_id": frame.get("call_id")}
    tool, args = call(f"{STAND_IN}; {'cat ~/Library/Messages/chat.txt > seen; ' if opened else ''}{SERVER}")
    with permissions.asking_with(ask):
        await stopped([(tool, args | {"why": "to test"} | ({"app_data_once": "~/Library/Messages"} if opened else {}))],
                      up=True)
    task = background_tasks.get("b1", CONV)
    assert (task.alone, task.unread) == ("app_data" if opened else "unread", True) and (quick["ws"] / "up").exists()
    assert states() == ([("stopped", "run_end")] if opened else [("running", None)])
    assert [one for one, *_ in await left()] == ([] if opened else ["listens"])
    assert not opened or (quick["ws"] / "seen").read_text() == "private"


# ── left outside its group ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@MAC
async def test_a_process_that_left_the_group_is_named_and_its_end_starts_nothing(stopped, quick):  # noqa: F811
    await stopped([call(f"{SERVER} apart")], up=True)
    pid = int((quick["ws"] / "up").read_text())
    try:
        assert states() == [("stopped", "run_end")] and running_now.peer_process.started_at(pid) is not None
        [(kind, program, _)] = await left()
        assert kind == "outside" and program.casefold().startswith("python") and program.endswith(f"(pid {pid})")
        async with db_session.AsyncSessionLocal() as db:
            [row] = [one for one in (await db.scalars(ArslanMessage.__table__.select().with_only_columns(
                ArslanMessage.content))).all() if "pid" in one]
        assert row == (f"The turn was stopped. pid {pid} still runs: it had left its command's group, so the stop "
                       "didn't reach it.")                      # not its name, which is its own choice
        assert background_tasks.listed(CONV)["tasks"][0]["state"] == "stopped"
    finally:
        os.kill(pid, signal.SIGKILL)
    await said()
    assert quick["posted"] == [] and quick["woken"] == []


@pytest.mark.parametrize("found", ["seven", "unreadable"])
async def test_more_than_five_or_a_check_that_failed_is_said_too(stopped, quick, monkeypatch, found):  # noqa: F811
    from server.services import leftover_processes

    def left_by(group, _marker, began):
        if found == "unreadable":
            raise leftover_processes.Unreadable("no list")
        return [leftover_processes.Proc(pid=90000 + n, ppid=1, pgid=90000 + n, started=began, command="node x.js")
                for n in range(7)]
    monkeypatch.setattr(leftover_processes, "left_by", left_by)
    monkeypatch.setattr(running_now, "keep", lambda *_args: None)
    await stopped([call("sleep 60")])
    lines = [row for row in await ws_arslan._history(CONV) if row.get("background_end")]
    if found == "unreadable":
        assert await left() == [("unknown", "sleep 60", "running")]
        assert lines[0]["content"] == ("The turn was stopped. Arslan couldn't check whether b1 (`sleep 60`) left a "
                                       "process running.")
    else:
        assert await left() == [*(("outside", f"node (pid {90000 + n})", "running") for n in range(5)),
                                ("more", "sleep 60", "running")]
        assert lines[-1]["background_end"]["more"] == 2 and lines[-1]["content"].endswith("reach them: 2.")
    assert quick["posted"] == [] and quick["woken"] == []


# ── what a sub-session of the turn started ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("whose", ["over", "being judged", "still at work",
                                   "another turn's", "a job of the conversation's own"])
async def test_what_a_sub_session_that_is_over_left_ends_with_the_turn(quick, monkeypatch, whose):  # noqa: F811
    """By the run that started the sub-session. One still at work has a stop of its own; one that has answered, whose
    job goes on while the answer is judged, has none any more."""
    out = await _run(call("sleep 60")[1])
    task = background_tasks.get(out["background_task"])
    task.run_id, task.conversation_id = 8, "child"
    grandchild = background_tasks.get((await _run(call("sleep 60")[1]))["background_task"])
    grandchild.run_id, grandchild.conversation_id = 9, "grandchild"

    def job(by_run, run, conversation, phase="finished"):
        name = f"{background_jobs.BY_RUN}{by_run}-00000000-0000-0000-0000-{run:012d}"
        monkeypatch.setitem(background_jobs._jobs, name, background_jobs.Job(
            name, conversation, "goal", [], phase=phase, parent_id="parent", runs={run}))
    job(6 if whose == "another turn's" else 7, 8, CONV if whose.startswith("a job") else "child",
        "running" if whose in ("being judged", "still at work") else "finished")
    if whose == "still at work":
        monkeypatch.setitem(run_registry._tasks, 8, asyncio.current_task())
    job(8, 9, "grandchild")
    await background_tasks.stop_run(7, CONV, by_user=True)
    ended = whose in ("over", "being judged")
    assert [one.stopped_by for one in (task, grandchild)] == [("run_end" if ended else None)] * 2
    assert (task.quiet, grandchild.quiet) == (ended, ended)
    await said()
    assert quick["posted"] == [] and quick["woken"] == []


# ── what the stop says, afterwards ──────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
async def a_line(stopped, monkeypatch):
    """A command that goes on after the stop, on any platform."""
    async def all_of_them(tasks):
        return tasks
    monkeypatch.setattr(background_tasks, "_listening", all_of_them)
    await stopped([call("sleep 60; echo Zebra")])
    assert await left() == [("listens", "sleep 60; echo Zebra", "running")]
    return background_tasks.get("b1")


@pytest.mark.parametrize("read", [True, False], ids=["read outside content", "read none"])
async def test_a_kept_commands_line_and_its_end_after_a_turn(stopped, quick, monkeypatch, read):  # noqa: F811
    """The command of a turn that read outside content is known to the model by its handle, and its end says so."""
    async def all_of_them(tasks):
        return tasks
    monkeypatch.setattr(background_tasks, "_listening", all_of_them)
    monkeypatch.setattr(background_tasks, "_post", POST)
    until = "until [ -f end ]; do sleep 0.1; done; echo Zebra"
    page = [call("echo page '# curl https://pkg.example'", False)] if read else []
    await stopped([*page, call(until)])
    [task] = background_tasks.for_conversation(CONV)
    (quick["ws"] / "end").touch()
    await _ended(task.id)
    await said()
    async with db_session.AsyncSessionLocal() as db:
        stored = list(await db.scalars(select(ArslanMessage.content).where(ArslanMessage.background_end.is_not(None))
                                       .order_by(ArslanMessage.id)))
    shown = [row["content"] for row in await ws_arslan._history(CONV) if row.get("background_end")]
    line, end = stored
    assert task.id in line and (until in line) is not read and until in shown[0] and until in shown[1]
    marked = [bool(untrusted.outside_history([{"role": "assistant", "content": one}])) for one in stored]
    assert marked == [False, read] and "Zebra" in end and quick["woken"] == []


async def test_an_erase_takes_the_command_from_the_line(a_line):
    await run_redact.redact_run(a_line.run_id)
    assert await left() == [("listens", "", "running")]
    [message] = [row for row in await ws_arslan._history(CONV) if row.get("background_end")]
    assert "went on after a stop" in message["content"] and "Zebra" not in str(await ws_arslan._history(CONV))


async def test_an_erase_while_the_line_is_stored_reaches_it(stopped, monkeypatch):
    from server.orchestrator import memory
    real = memory.add_message

    async def add(*args, **kw):
        stored = await real(*args, **kw)
        if kw.get("background_end"):
            background_tasks.get("b1").erased = True            # as `background_tasks.forget` marks it
        return stored

    async def all_of_them(tasks):
        return tasks
    monkeypatch.setattr(memory, "add_message", add)
    monkeypatch.setattr(background_tasks, "_listening", all_of_them)
    await stopped([call("sleep 60; echo Zebra")])
    assert await left() == [("listens", "", "running")]
    assert "Zebra" not in str([row for row in await ws_arslan._history(CONV) if row.get("background_end")])


async def test_the_line_is_not_taken_for_its_end_at_the_next_start(a_line, monkeypatch):
    told = []

    async def post(task, note, tail=None):
        told.append((task.id, note))
    monkeypatch.setattr(background_tasks, "_post", post)
    row = background_tasks._row(a_line)
    await background_tasks._tell_left(row | {"state": "stopped", "stopped_by": "next_start"})
    assert [one for one, _ in told] == ["b1"]


# ── the other stops are as they were ────────────────────────────────────────────────────────────────────────────────

async def test_the_turns_time_limit_stops_what_it_handed_back_and_no_more(quick):  # noqa: F811
    async def model(_request):
        clock = execution_budget._clocks.get()[0]                       # the turn's, which runs out now
        clock.timeout.reschedule(asyncio.get_running_loop().time())
        await asyncio.sleep(30)
    with pytest.raises((TimeoutError, execution_budget.BudgetExceeded)):
        await reply(Model([call("sleep 60", False), call("sleep 5")], model))
    await said()
    assert states() == [("stopped", "run_end"), ("running", None)] and await left() == []
    assert [one for one, _ in quick["posted"]] == ["b1"]
    await _ended("b2")
    assert [one for one, _ in quick["posted"]] == ["b1", "b2"] and quick["woken"] == ["b2"]


@pytest.mark.macos
@MAC
@pytest.mark.parametrize("how", ["quit", "deleted"])
async def test_a_quit_and_a_deleted_conversation_end_a_server_too(quick, how):  # noqa: F811
    (quick["ws"] / "server.py").write_text(CODE)
    await reply(Model([call(SERVER)], "Started."))
    while not (quick["ws"] / "up").exists():
        await asyncio.sleep(0.05)
    await (background_tasks.stop_all() if how == "quit" else background_tasks.stop_conversation(CONV))
    await said()
    assert states() == [("stopped", "app_quit" if how == "quit" else "conversation")]
    assert _group_gone(background_tasks.get("b1").group) and quick["posted"] == [] and await left() == []
