"""v0.1.69, docs/specs/2026-12-23-slow-commands.md: a slow command does not hold the model.

The real `terminal_exec.run` through the tool, and where a rule is about a turn, the real tool loop with a scripted
model. The shipped numbers are too long to wait for, so each test sets its own and one test checks the shipped
ones."""
from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import time

import pytest

from arslan.models import LLMResponse
from server.orchestrator import tool_loop, untrusted
from server.services import (background_tasks, command_sandbox, execution_context, net_policy, permissions,
                             sandbox_proxy, terminal_exec)
from tests.server.conftest import SOON_S, begun
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401 — a fixture
from tests.server.test_background_tasks_1266 import CONV, HELD, _ended, _group_gone, _run, wired  # noqa: F401 — a fixture

WAIT = 1
SLOW = "echo started; sleep 30; echo finished"


@pytest.fixture
def quick(wired, monkeypatch):  # noqa: F811 — the fixture imported above
    monkeypatch.setattr(terminal_exec, "WAIT_S", WAIT)
    return wired


async def _started() -> None:
    """Every command that was handed back has started: at a wait of one second, a slow machine hands it back before."""
    starting = [asyncio.ensure_future(task.spawned.wait()) for task in background_tasks._tasks.values() if not task.adds]
    if starting:
        _, late = await asyncio.wait(starting, timeout=20)
        for one in late:
            one.cancel()


class Model:
    """Each request takes the next reply: a list of (tool, args) calls, a text, or what a function of the request's
    messages gives. `requests` keeps what each request carried."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    async def chat(self, system, user, history=None, **kwargs):
        await _started()
        messages = [*(history or []), {"role": "user", "content": user}]
        self.requests.append(str([system, messages]))
        reply = self.replies.pop(0) if self.replies else "Done."
        if callable(reply):
            reply = await reply(self.requests[-1])
        if isinstance(reply, str):
            return LLMResponse(content=reply, usage={})
        if isinstance(reply, LLMResponse):
            return reply
        return LLMResponse(content="", usage={}, tool_calls=[
            {"id": f"c{len(self.requests)}-{n}", "type": "function", "function": {"name": name, "arguments": args}}
            for n, (name, args) in enumerate(reply)])


def _long_ago(seconds: float) -> None:
    """Command b1 started that much earlier."""
    background_tasks.get("b1").started -= seconds


async def _yes(*_args, **_kw):
    return True


async def turn(model: Model, *, tools=("run_command", "process", "read_file", "web_search"), conversation_id=CONV,
               **kwargs) -> dict:
    async def offered():
        return [{"key": key, "description": key} for key in tools]
    kwargs = {"emit": lambda _e: None, "confirm_command": _yes, "history": []} | kwargs
    return await tool_loop.run_native(
        system="S", user_content="question", resolve_tools=offered, on_chunk=lambda _c: None,
        adapter_override=model, conversation_id=conversation_id, **kwargs)


def results(out: dict, tool: str = "run_command") -> list[dict]:
    return [step["result"] for step in out["tool_trace"] if step["tool"] == tool]


def test_the_shipped_numbers():
    from server.registry.executors import ProcessExecutor
    assert terminal_exec.WAIT_S == 30
    assert background_tasks.ALONE_LIFE_S == 3600
    assert background_tasks.WAIT_S == 100 and background_tasks.ANNOUNCE_S == 120
    assert background_tasks.WAIT_S + 15 <= ProcessExecutor.timeout_s <= 120      # the wait's own end always comes first


# ── rules 1 and 2: a short wait, and `timeout_s` a limit only where the model gave one ──────────────────────────────

async def test_a_running_command_is_handed_back_at_the_wait_and_keeps_running(quick, monkeypatch):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 3)                          # a busy machine takes longer than 1 s to start it
    began = time.monotonic()
    out = await _run({"command": SLOW})
    assert 3 <= time.monotonic() - began < 25
    task = background_tasks.get(out["background_task"], CONV)
    assert out["ok"] is True and out["handed_back"] is True and out["exit_code"] is None
    assert out["stdout"].strip() == "started" and task.state == "running" and not _group_gone(task.group)
    assert "hasn't finished after 3 s" in out["note"] and task.id in out["note"]


async def test_a_command_that_ends_within_the_wait_returns_its_result_as_before(quick):
    out = await _run({"command": "echo done; exit 3"})
    assert out["exit_code"] == 3 and out["stdout"].strip() == "done" and "background_task" not in out
    assert background_tasks.listed(CONV)["tasks"] == []


async def test_three_slow_commands_in_one_reply_cost_three_waits(quick):
    model = Model([("run_command", {"command": f"sleep {n}"}) for n in (31, 32, 33)], "Three are running.")
    began = time.monotonic()
    out = await turn(model)
    assert 3 * WAIT <= time.monotonic() - began < 3 * WAIT + 25
    assert [r["handed_back"] for r in results(out)] == [True] * 3
    assert len([t for t in background_tasks.for_conversation(CONV) if t.state == "running"]) == 3
    assert out["final"] == "Three are running." and len(model.requests) == 2


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
async def test_commands_started_in_the_background_in_one_answer_run_together(quick, unread, monkeypatch):  # noqa: F811
    """What run_command's description promises: each ends only once all three have started. One is a command Arslan
    can't read, through its real gate (rule 3)."""
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)             # none is there because it was handed back

    async def ask(_frame):
        return {"approved": True}
    monkeypatch.setattr(permissions, "current_asker", lambda: ask)
    meet = "touch {}.up; until [ -f a.up ] && [ -f b.up ] && [ -f c.up ]; do sleep 0.2; done; echo met"
    model = Model([("run_command", {"command": command, "run_in_background": True, "timeout_s": 60}) for command in
                   (meet.format("a"), f"{STAND_IN}; {meet.format('b')}", meet.format("c"))],
                  [("process", {"action": "wait", "id": f"b{n}"}) for n in (1, 2, 3)])
    out = await turn(model)
    assert [(r.get("state"), r.get("handed_back")) for r in results(out)] == [("running", False)] * 3, results(out)
    assert [background_tasks.get(f"b{n}").alone for n in (1, 2, 3)] == [None, "unread", None]
    ends = results(out, "process")
    assert [(r["state"], r["exit_code"]) for r in ends] == [("exited", 0)] * 3 and all("met" in r["output"] for r in ends)


async def test_timeout_s_stops_a_handed_back_command_with_its_output_kept(quick):
    out = await _run({"command": SLOW, "timeout_s": 5})
    assert out["handed_back"] is True and "stopped 5 s after its start" in out["note"]
    row = background_tasks.listed(CONV)["tasks"][0]
    assert row["stops_at"] == pytest.approx(row["started"] + 5)
    task = await _ended(out["background_task"])
    assert task.state == "time_limit" and _group_gone(task.group) and 4 < task.ended - task.started < 25
    assert open(out["log"]).read().split() == ["started"]
    assert "stopped at its time limit, the timeout_s it was given (5 s)" in quick["posted"][0][1]


async def test_a_handed_back_command_with_no_timeout_s_has_no_limit(quick, monkeypatch):
    monkeypatch.setattr(terminal_exec, "DEFAULT_TIMEOUT_S", 2)      # the old default never ends one
    out = await _run({"command": SLOW})
    assert "stopped" not in out["note"].split("You'll get")[0]
    await asyncio.sleep(3)
    task = background_tasks.get(out["background_task"])
    assert task.state == "running" and background_tasks.listed(CONV)["tasks"][0]["stops_at"] is None


async def test_timeout_s_within_the_wait_stops_it_in_the_foreground(quick, monkeypatch):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 20)
    out = await _run({"command": SLOW, "timeout_s": 5})
    assert out["code"] == "time_limit" and out["error"] == "stopped after 5 s" and out["stdout"].strip() == "started"


async def test_timeout_s_stops_a_command_started_in_the_background_too(quick):
    out = await _run({"command": SLOW, "timeout_s": 5, "run_in_background": True})
    assert "stopped 5 s after its start" in out["note"] and "timeout_note" not in out
    task = await _ended(out["background_task"])
    assert task.state == "time_limit" and 4 < task.ended - task.started < 25
    free = await _run({"command": SLOW, "run_in_background": True})
    assert background_tasks.get(free["background_task"]).row()["stops_at"] is None
    cut = await _run({"command": "true", "timeout_s": 9999, "run_in_background": True})
    assert "shortened to 3600 s" in cut["timeout_note"] and "isn't stopped" not in cut["timeout_note"]


@pytest.mark.parametrize("given, limit", [(None, 3), (5, 5), (61, 3)])
async def test_with_nobody_to_ask_the_shorter_of_the_two_limits_ends_it(quick, monkeypatch, given, limit):
    monkeypatch.setattr(permissions, "current_asker", lambda: None)
    monkeypatch.setattr(background_tasks, "UNATTENDED_LIFE_S", 60 if given == 5 else 2)
    out = await _run({"command": SLOW} | ({"timeout_s": given} if given else {}))
    task = await _ended(out["background_task"])
    assert task.state == "time_limit" and task.limit_s == (5 if given == 5 else None)
    assert limit - 0.5 < task.ended - task.started < limit + 20       # its own end: 30 s


# ── rule 3: the kinds that were held until their limit ──────────────────────────────────────────────────────────────

KINDS = ["git_config", "unread", "app_data"]


@contextlib.contextmanager
def carrying(kind: str, folder=None):
    """What the tool loop sets for one call of this kind, from the gate's plan (`tool_execute.run_once`)."""
    var, value = {"git_config": (terminal_exec.GIT_CONFIG, True), "unread": (terminal_exec.UNREAD, True),
                  "app_data": (terminal_exec.OPEN_ONCE, folder)}[kind]
    token = var.set(value)
    try:
        yield
    finally:
        var.reset(token)


@pytest.fixture
def app_folder(monkeypatch, tmp_path):
    """A folder for the once-only app-data card. The profile's own rule on which folders those are has its tests
    (test_sbx5b_app_data.py); here only how long the opening lives is asked."""
    folder = tmp_path / "app-folder"
    folder.mkdir()
    monkeypatch.setattr(command_sandbox, "wrapper", _without_open_once(command_sandbox.wrapper))
    return folder


def _without_open_once(real):
    def wrapper(*args, open_once=None, **kw):
        return real(*args, **kw)
    return wrapper


@pytest.mark.parametrize("kind", ["git_config", "app_data"])        # what starts beside the third: test_beside_unread.py
async def test_every_kind_is_handed_back_and_runs_alone(quick, app_folder, kind, monkeypatch):
    monkeypatch.setattr(terminal_exec, "WAIT_S", 3)                          # a busy machine takes longer than 1 s to start it
    with carrying(kind, app_folder):
        out = await _run({"command": f"echo started; {HELD}"})
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    assert out["handed_back"] is True and out["stdout"].strip() == "started"
    task = background_tasks.get(out["background_task"], CONV)
    (quick["ws"] / "note.txt").write_text("read me")
    model = Model([("run_command", {"command": "touch beside.txt"}), ("web_search", {"query": "x"})],
                  [("process", {"action": "list"}), ("read_file", {"path": "note.txt"})])
    ran = await turn(model)
    for refused in (*results(ran), *results(ran, "web_search")):
        assert refused["code"] == "command_running" and refused["executed"] is False
        assert task.id in refused["error"] and background_tasks.ALONE[kind] in refused["error"]
    assert results(ran, "process")[0]["ok"] is True and "read me" in str(results(ran, "read_file")[0])
    assert not (quick["ws"] / "beside.txt").exists() and task.state == "running"
    (quick["ws"] / "go").touch()
    await _ended(task.id)
    again = await turn(Model([("run_command", {"command": "touch beside.txt"})]))
    assert results(again)[0]["ok"] is True and (quick["ws"] / "beside.txt").exists()


@pytest.mark.parametrize("given, after", [(None, 6), (5, 5)])
@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_command_that_runs_alone_is_stopped_at_the_hour_or_its_own_limit(
        quick, app_folder, monkeypatch, kind, given, after, background):
    monkeypatch.setattr(background_tasks, "ALONE_LIFE_S", 6)
    with carrying(kind, app_folder):
        out = await _run({"command": SLOW, "run_in_background": background} | ({"timeout_s": given} if given else {}))
    # Said as it is handed back: what doesn't start beside it, why, and when it is stopped
    said = out["note"].split("when it ends. ")[1]
    assert said.startswith("While it runs, " if kind == "unread" else
                           "It runs alone: nothing else starts in this conversation until it ends, because ")
    assert f"because {background_tasks.ALONE[kind]}. It is stopped {after} s after its start" in said
    task = background_tasks.get(out["background_task"])
    assert task.row()["stops_at"] == pytest.approx(task.started + after)
    await _ended(task.id)
    assert task.state == "time_limit" and _group_gone(task.group)
    assert after - 1 < task.ended - task.started < after + 20
    assert open(out["log"]).read().split() == ["started"]
    kinds = "Arslan can't fully read" if kind == "unread" else "that runs alone"
    why = "the timeout_s it was given (5 s)" if given else f"(6 s), which every command {kinds} has"
    assert "it was stopped at its time limit" in quick["posted"][0][1] and why in quick["posted"][0][1]


async def test_the_hour_never_stretches_a_run_with_nobody_to_ask(quick, monkeypatch):
    monkeypatch.setattr(permissions, "current_asker", lambda: None)
    monkeypatch.setattr(background_tasks, "UNATTENDED_LIFE_S", 2)
    with carrying("unread"):
        out = await _run({"command": SLOW})
    task = await _ended(out["background_task"])
    assert task.state == "time_limit" and task.ended - task.started < 25


async def test_an_ordinary_command_doesnt_keep_the_conversation_to_itself(quick):
    out = await _run({"command": "sleep 30"})
    beside = await _run({"command": "echo beside"})
    assert out["handed_back"] is True and beside["stdout"].strip() == "beside"


async def test_another_conversation_goes_on_beside_it(quick):
    with carrying("unread"):
        await _run({"command": "sleep 30"})
    assert background_tasks.beside("web_search", CONV) is not None
    assert background_tasks.beside("web_search", "another") is None


async def test_a_call_that_waited_while_the_command_started_is_refused_too(quick, monkeypatch):
    """The check before the cards said yes, then the command started alone: asked again as the call starts."""
    from server.orchestrator import tool_execute
    real, started = tool_execute.run_executor, []

    async def late(*args, **kw):
        if not started:
            started.append(True)
            with carrying("unread"):
                await _run({"command": "sleep 30"})
        return await real(*args, **kw)
    monkeypatch.setattr(tool_execute, "run_executor", late)
    out = await turn(Model([("web_search", {"query": "x"})]))
    assert started and results(out, "web_search")[0]["code"] == "command_running"


async def test_a_command_that_waited_in_its_own_start_is_refused_too(quick, monkeypatch):
    from server.services import checkpoints
    real, started = checkpoints.ensure, []

    async def ensure(*args, **kw):
        if not started:
            started.append(True)
            with carrying("git_config"):
                await _run({"command": "sleep 30"})
        return await real(*args, **kw)
    monkeypatch.setattr(checkpoints, "ensure", ensure)
    out = await _run({"command": "touch beside.txt"})
    assert out["code"] == "command_running" and not (quick["ws"] / "beside.txt").exists()


async def test_an_installation_card_waits_too(quick, monkeypatch):
    from server.services import capability_flow

    async def propose(*_a, **_k):
        raise AssertionError("no card, no installation")
    monkeypatch.setattr(capability_flow, "propose", propose)
    with carrying("unread"):
        await _run({"command": "sleep 30"})
    out = await turn(Model([("propose_capability", {"candidate_id": "x", "why": "y"})]),
                     tools=("propose_capability",))
    assert results(out, "propose_capability")[0]["code"] == "command_running"


@pytest.mark.parametrize("ending", ["ends", "stopped", "limit"])
@pytest.mark.parametrize("kind", KINDS)
async def test_the_permission_ends_with_the_command(quick, app_folder, monkeypatch, kind, ending):
    """What it left running in its group ends with it, so nothing holds its profile, and its proxy token is gone."""
    runs = []
    real = net_policy.start_run

    async def start_run(*args, **kw):
        runs.append(await real(*args, **kw))
        return runs[-1]

    async def port():
        return 9
    monkeypatch.setattr(net_policy, "start_run", start_run)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    # The child goes on for 60 s and holds the output; the shell itself ends, or not
    command = "sleep 60 & " + (HELD if ending == "ends" else "sleep 60")
    with carrying(kind, app_folder):
        out = await _run({"command": command} | ({"timeout_s": 5} if ending == "limit" else {}))
    task = background_tasks.get(out["background_task"])
    [run] = runs
    assert net_policy.run_for(run.token) is run and not _group_gone(task.group)
    if ending == "stopped":
        assert await background_tasks.stop(task, by="user") is True
    (quick["ws"] / "go").touch()
    await _ended(task.id)
    assert task.state == {"ends": "exited", "stopped": "stopped", "limit": "time_limit"}[ending]
    assert _group_gone(task.group) and net_policy.run_for(run.token) is None
    assert background_tasks.beside("web_search", CONV) is None


async def test_a_goals_own_check_is_held_and_stopped_at_its_cap(quick, monkeypatch):
    """The one kind that isn't handed back: the host runs it, and its verdict is how it ended."""
    monkeypatch.setattr(terminal_exec, "DEFAULT_TIMEOUT_S", 5)
    token = terminal_exec.HOST_CHECK.set(True)
    try:
        out = await _run({"command": SLOW})
    finally:
        terminal_exec.HOST_CHECK.reset(token)
    assert out["code"] == "time_limit" and out["stdout"].strip() == "started" and "background_task" not in out


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
async def test_a_command_arslan_cant_read_is_handed_back_through_its_real_gate(
        quick, unread, monkeypatch):  # noqa: F811
    async def ask(_frame):
        return {"approved": True}
    monkeypatch.setattr(permissions, "current_asker", lambda: ask)
    model = Model([("run_command", {"command": f"{STAND_IN}; echo started; sleep 30"})],
                  [("run_command", {"command": "touch beside.txt"}), ("web_search", {"query": "x"}),
                   ("run_command", {"command": f"{STAND_IN}; echo second; sleep 30"})])
    out = await turn(model)
    first, second, third = results(out)
    task = background_tasks.get(first["background_task"], CONV)
    assert first["handed_back"] is True and first["stdout"].strip().endswith("started") and task.alone == "unread"
    assert second["ok"] is True and (quick["ws"] / "beside.txt").exists()
    assert results(out, "web_search")[0]["code"] == "command_running"
    assert third["handed_back"] is True and background_tasks.get(third["background_task"], CONV).alone == "unread"


# ── rule 4: waiting is one step ─────────────────────────────────────────────────────────────────────────────────────

async def _process(**args) -> dict:
    from server.registry.executors import ProcessExecutor
    from server.services import tool_outputs
    token = tool_outputs.conversation.set(CONV)
    try:
        return await ProcessExecutor().execute(args)
    finally:
        tool_outputs.conversation.reset(token)


async def test_a_wait_returns_at_the_commands_end_with_what_its_call_would_have_said(quick):
    model = Model([("run_command", {"command": "echo started; sleep 3; echo done; exit 3"})],
                  [("process", {"action": "wait", "id": "b1"})])
    began = time.monotonic()
    out = await turn(model)
    [waited] = results(out, "process")
    assert waited["state"] == "exited" and waited["exit_code"] == 3 and waited["output"].strip() == "done"
    assert "exit" in waited["error"] and 2 <= waited["ran_s"] <= 60 and time.monotonic() - began < 60    # the cap: 100
    assert len(model.requests) == 3                                      # the command, one wait, the answer
    assert quick["posted"] == []                                         # told by the wait, so not said again


async def test_a_wait_returns_at_its_cap_with_what_was_printed(quick, monkeypatch):
    monkeypatch.setattr(background_tasks, "WAIT_S", 3)
    out = await _run({"command": f"echo started; {HELD}; echo more; sleep 60"})
    (quick["ws"] / "go").touch()
    began = time.monotonic()
    waited = await _process(action="wait", id=out["background_task"])
    assert 2.8 <= time.monotonic() - began < 30
    assert waited["ok"] is True and waited["state"] == "running" and waited["output"].strip() == "more"
    assert "exit_code" not in waited


async def test_a_wait_ends_when_the_user_writes(quick, monkeypatch):
    from server.services import steering
    out = await _run({"command": "sleep 30"})
    monkeypatch.setattr(steering, "waiting", lambda conversation: conversation == CONV)
    began = time.monotonic()
    waited = await _process(action="wait", id=out["background_task"])
    assert waited["state"] == "running" and time.monotonic() - began < SOON_S


async def test_a_wait_leaves_the_run_time_to_answer(quick, monkeypatch):
    from arslan import execution_budget
    from server.registry import executors
    out = await _run({"command": "sleep 30"})
    monkeypatch.setattr(execution_budget, "current", lambda: object())
    monkeypatch.setattr(executors, "_command_seconds", lambda _budget: 1)
    began = time.monotonic()
    assert (await _process(action="wait", id=out["background_task"]))["state"] == "running"
    assert time.monotonic() - began < SOON_S


async def test_waits_are_never_a_loop_without_progress(quick, monkeypatch):
    """A quiet command prints nothing between two waits; the turn's guard against repeated calls must not end it."""
    monkeypatch.setattr(background_tasks, "WAIT_S", 1)
    wait = [("process", {"action": "wait", "id": "b1"})]
    out = await turn(Model([("run_command", {"command": "sleep 60"})], *[wait] * 14))
    assert len(results(out, "process")) == 14 and out["final"] == "Done."


async def test_the_sites_a_handed_back_command_was_refused_get_their_card(quick, monkeypatch):
    asked = []

    async def offer(hosts, command, conversation_id, **kw):
        asked.append((list(hosts), command, conversation_id, kw["unread"]))
        return "The user allowed it."
    monkeypatch.setattr(net_policy, "offer", offer)
    out = await _run({"command": "sleep 2; exit 7"})
    task = background_tasks.get(out["background_task"])
    await _ended(task.id)
    task.outcome["net_refused"] = ["zz.example"]
    read = [("process", {"action": "read", "id": task.id})]
    ran = await turn(Model(read, read))
    first, second = results(ran, "process")
    assert asked == [(["zz.example"], "sleep 2; exit 7", CONV, False)]                       # once
    assert first["network_note"] == "The user allowed it." and "net_refused" not in {*first, *second}


async def test_and_no_card_where_it_ended_with_success(quick, monkeypatch):
    async def offer(*_a, **_kw):
        raise AssertionError("asked")
    monkeypatch.setattr(net_policy, "offer", offer)
    out = await _run({"command": "sleep 2; true"})
    task = background_tasks.get(out["background_task"])
    await _ended(task.id)
    task.outcome |= {"net_refused": ["zz.example"], "network_note": "zz.example was refused"}
    [read] = results(await turn(Model([("process", {"action": "read", "id": task.id})])), "process")
    assert read["net_refused"] == ["zz.example"] and read["network_note"] == "zz.example was refused"


def test_a_check_reads_the_end_of_a_command_that_was_handed_back():
    from server.services.task_validation import _ended as ended
    result = {"ok": True, "exit_code": None, "background_task": "b1", "stdout": "a"}
    seen = [{"tool": "process", "result": {"id": "b2", "exit_code": 0, "output": "other"}},
            {"tool": "process", "result": {"id": "b1", "output": "b"}},
            {"tool": "process", "result": {"id": "b1", "exit_code": 1, "output": "c"}}]
    assert ended(result, seen[:2]) is result
    assert ended(result, seen) == {**result, "ok": False, "exit_code": 1, "stdout": "abc", "stderr": ""}


# ── What the model reads is marked the same, whether the command ended in its call or was handed back ──────────────

POST, WAKE = background_tasks._post, background_tasks._wake          # `wired` replaces them
#: What a result says of the command itself, compared too.
SAID = ("sandbox", "offline")
COMMANDS = {"a site it reached, whatever its text": ("echo out", True), "a site its text names":
            ("echo out '# curl https://pkg.example'", False), "neither": ("echo out", False),
            "offline in the sandbox": ("echo out '# curl https://pkg.example'", False),
            "offline outside it": ("echo out '# curl https://pkg.example'", False)}


def _marks(ran: dict, tool: str) -> dict:
    [step] = [step for step in ran["tool_trace"] if step["tool"] == tool]
    return {"outside": ran["external_seen"], "framed": step["sent"].startswith(untrusted.DELIM_OPEN),
            **{key: step["result"].get(key) for key in SAID}}


@pytest.fixture
def through_the_proxy(monkeypatch):
    """Every command online has the proxy's record of it, which a test may write in."""
    runs, real = [], net_policy.start_run

    async def start_run(*args, **kw):
        runs.append(await real(*args, **kw))
        if runs[0] is runs[-1] and runs.reaches:
            net_policy.note_reached(runs[-1], "pkg.example")
        return runs[-1]

    class Runs(list):
        reaches = False
    runs = Runs()

    async def port():
        return 9
    monkeypatch.setattr(net_policy, "start_run", start_run)
    monkeypatch.setattr(sandbox_proxy, "port", port)
    for known in ("listening_ports", "system_proxies"):     # unknown, the profile would be offline
        monkeypatch.setattr(sandbox_proxy, known, lambda: ())
    return runs


@pytest.fixture
def stand_in_profiles(monkeypatch):
    """Both profiles stood in for, so what is told of them is tested where seatbelt can't run too."""
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    for wrapper in ("wrapper", "outside_wrapper"):
        monkeypatch.setattr(command_sandbox, wrapper, lambda *_a, **_kw: ["/usr/bin/env"])
    for pins in ("check_pins", "release_pins"):
        monkeypatch.setattr(command_sandbox, pins, lambda _path: None)


@pytest.mark.parametrize("which", COMMANDS)
async def test_a_result_is_marked_the_same_in_its_call_and_after_a_hand_back(
        quick, through_the_proxy, monkeypatch, request, which):
    from server.orchestrator import memory
    from server.services import background_jobs
    monkeypatch.setattr(background_tasks, "_post", POST)
    monkeypatch.setattr(background_tasks, "_wake", WAKE)
    woken = []

    async def job(_conversation, _goal, _files, *, outside_seen, aside, **_kw):
        woken.append({"outside": outside_seen, "framed": untrusted.DELIM_OPEN in aside,
                      "offline": f"{how}." in aside if how else "network off" in aside})
    monkeypatch.setattr(background_jobs, "start", job)
    command, through_the_proxy.reaches = COMMANDS[which]
    if which.startswith("offline"):
        request.getfixturevalue("stand_in_profiles")
        terminal_exec.OFFLINE.set(True)                 # this test's own context
    where = {"outside_sandbox": True, "why": "to test"} if which == "offline outside it" else {}
    at_once = _marks(await turn(Model([("run_command", {"command": command, **where})])), "run_command")
    assert at_once["outside"] is (which != "neither")
    how = terminal_exec.ran_offline(at_once)
    assert how == {"offline in the sandbox": terminal_exec.RAN_OFFLINE_INSIDE,
                   "offline outside it": terminal_exec.RAN_OFFLINE_OUTSIDE}.get(which)

    async def handed_back() -> tuple[str, dict]:
        through_the_proxy.clear()                       # the next one is the first again, and reaches its site
        ran = await turn(Model([("run_command", {"command": f"{command}; sleep 2; echo more", **where})]))
        assert results(ran)[0]["handed_back"] is True
        return results(ran)[0]["background_task"], _marks(ran, "run_command")
    first, marks = await handed_back()
    marked = {"hand-back": marks}
    await _ended(first)
    marked["read"] = _marks(await turn(Model([("process", {"action": "read", "id": first})])), "process")
    second, _ = await handed_back()
    marked["wait"] = _marks(await turn(Model([("process", {"action": "wait", "id": second})])), "process")
    assert marked == dict.fromkeys(marked, at_once)
    [told] = [m["content"] for m in (await memory.assemble_working_context(CONV))["history"] if first in m["content"]]
    # A message carries the mark in its frame, so a marked one is always framed
    assert bool(untrusted.outside_history([{"role": "assistant", "content": told}])) is at_once["outside"]
    assert untrusted.DELIM_OPEN in told or not at_once["framed"]
    assert told.count(f"{how}.") == 1 if how else "network off" not in told
    assert woken == [{key: at_once[key] for key in ("outside", "framed")} | {"offline": bool(how)}]


@pytest.mark.parametrize("reads", [True, False])
async def test_one_that_fell_offline_says_so_when_handed_back_and_when_it_ends(
        quick, stand_in_profiles, monkeypatch, request, reads):
    """No proxy: its profile was offline though it was to run online. Its own call says so (`fell_offline`)."""
    from server.orchestrator import command_gate

    async def no_proxy():
        return None
    monkeypatch.setattr(sandbox_proxy, "port", no_proxy)
    note = command_gate.FELL_OFFLINE_NOTE if reads else command_gate.UNREAD_FELL_OFFLINE_NOTE
    command = "echo out; sleep 2" if reads else f"{STAND_IN}; sleep 2"
    if not reads:
        request.getfixturevalue("unread")
    [at_once] = results(await turn(Model([("run_command", {"command": command.removesuffix("; sleep 2")})])))
    [back] = results(await turn(Model([("run_command", {"command": command})])))
    assert at_once["offline"] is True and at_once["network_note"] == back["network_note"]
    assert back["handed_back"] is True and back["offline"] is True and "fell_offline" not in back
    assert note in back["network_note"]
    await _ended(back["background_task"])
    [end] = results(await turn(Model([("process", {"action": "read", "id": back["background_task"]})])), "process")
    assert end["offline"] is True and f"{terminal_exec.RAN_OFFLINE_INSIDE}." in quick["posted"][0][1]


async def test_a_site_reached_after_the_hand_back_marks_what_is_read_from_then_on(quick, through_the_proxy):
    ran = await turn(Model([("run_command", {"command": "echo out; sleep 30"})]))
    assert ran["external_seen"] is False
    net_policy.note_reached(through_the_proxy[0], "pkg.example")
    for action in ("read", "stop", "list"):
        ran = await turn(Model([("process", {"action": action, "id": "b1"})]))
        assert ran["external_seen"] is (action == "read"), action       # the others return none of its output


# ── rule 5: the app says it once ────────────────────────────────────────────────────────────────────────────────────

async def test_a_command_past_the_mark_is_announced_once(quick, monkeypatch):
    monkeypatch.setattr(background_tasks, "ANNOUNCE_S", 600)
    read = [("read_file", {"path": "x"})]

    async def later(_model):
        _long_ago(600)
        return read
    model = Model([("run_command", {"command": "sleep 30"})], later, read, read)
    await turn(model)
    said = "Command b1 (`sleep 30`) started 10 min ago and is still running."
    assert [said in request for request in model.requests] == [False, False, True, False, False]
    again = Model()
    await turn(again)
    assert said not in "".join(again.requests)


async def test_the_next_turn_hears_of_it_when_the_turn_ended_first(quick, monkeypatch):
    monkeypatch.setattr(background_tasks, "ANNOUNCE_S", 600)
    await turn(Model([("run_command", {"command": "sleep 30"})]))
    _long_ago(600)
    model = Model()
    await turn(model)
    assert "Command b1 (`sleep 30`)" in model.requests[0]


@pytest.mark.parametrize("how", ["ends", "read", "stopped by the model"])
async def test_a_turn_is_told_once_that_a_command_ended_while_it_did_something_else(quick, how):
    look = [("read_file", {"path": "x"})]

    async def later(_request):
        await asyncio.wait({background_tasks.get("b1").future}, timeout=30)
        await background_tasks.get("b1").recorded.wait()
        return [("process", {"action": "read", "id": "b1"})] if how == "read" else look
    command = ("run_command", {"command": "sleep 2; exit 4"})
    model = Model([command], [("process", {"action": "stop", "id": "b1"})], look) \
        if how == "stopped by the model" else Model([command], later, look, look)
    await turn(model)
    said = "t running any more: "
    assert [said in request for request in model.requests] == [
        False, False, how == "ends", *([False] * (len(model.requests) - 3))]
    # Seconds as it took: a busy machine rounds the two up.
    assert how != "ends" or re.search(rf"{said}it ended with exit code 4 after \d+ s\.", model.requests[2])
    again = Model()
    with execution_context.bind_run(99):            # the next turn reads its message in the conversation
        await turn(again)
    assert "running any more" not in "".join(again.requests)


async def test_a_stop_says_what_it_left_running_and_only_then(quick, monkeypatch):
    from server.services import leftover_processes
    left = []
    monkeypatch.setattr(leftover_processes, "left_by", lambda *_a: left)
    for n, by in enumerate(("user", "model"), 1):
        await _run({"command": "sleep 60"})
        if by == "model":
            assert await _process(action="stop", id=f"b{n}") == {
                "ok": True, "id": f"b{n}", "state": "stopped", "note": "stopped"}
        else:
            await background_tasks.stop(background_tasks.get(f"b{n}"), by=by)
        await _ended(f"b{n}", SOON_S)
    left.append(leftover_processes.Proc(4321, 1, 4321, time.time(), "Zebra --serve"))
    await _run({"command": "sleep 60"})
    stopped = await _process(action="stop", id="b3")
    await _ended("b3")
    says = "This command left a process running: pid 4321. Arslan didn't stop it"
    assert says in stopped["note"] and says in quick["posted"][2][1] and "Zebra" not in str(quick["posted"])
    assert not any("may still be running" in note or "This command left" in note for _id, note in quick["posted"][:2])


async def test_a_stopped_turn_never_waits_for_what_its_own_command_left(quick, monkeypatch):
    """Nobody would be told: a stop takes no longer than before."""
    from server.services import leftover_processes
    looked, spawned = [], background_tasks._write_records
    monkeypatch.setattr(leftover_processes, "left_by", lambda *a: looked.append(a) or [])
    monkeypatch.setattr(terminal_exec, "WAIT_S", 30)
    ready = asyncio.Event()
    monkeypatch.setattr(background_tasks, "_write_records", lambda: (spawned(), ready.set()))
    call = asyncio.ensure_future(_run({"command": "sleep 60"}))
    await ready.wait()
    call.cancel()
    await asyncio.wait({call}, timeout=20)
    assert call.cancelled() and looked == []


@pytest.mark.parametrize("answers, posts", [((True, False), 0), ((False, True), 0), ((False, False), 1)])
async def test_one_answer_of_the_turns_that_waited_is_enough_and_none_is_told_once(quick, answers, posts):
    await _run({"command": HELD})
    task = background_tasks.get("b1")
    for run_id in (98, 99):
        with execution_context.bind_run(run_id):
            asyncio.ensure_future(background_tasks.wait(task, 30))
    async with asyncio.timeout(30):              # both waits have begun, or never do
        while len(task.waiters) < 2:
            await asyncio.sleep(0)
    (quick["ws"] / "go").touch()
    await _ended("b1")
    assert task.owed == {98, 99} and task.going and quick["posted"] == []
    for run_id, answered in zip((98, 99), answers):
        background_tasks.over(run_id, answered=answered)
        for ender in list(background_tasks._enders):
            await ender
    assert len(quick["posted"]) == posts and not task.going and not task.on_record and quick["woken"] == []


async def test_a_deleted_conversations_command_is_owed_to_nobody(quick):
    await _run({"command": "sleep 60"})
    task = background_tasks.get("b1")
    with execution_context.bind_run(99):
        asyncio.ensure_future(background_tasks.wait(task, 30))
    await begun(lambda: task.waiters, "the wait for it")
    await background_tasks.stop_conversation(CONV)
    await _ended("b1", SOON_S)
    assert not task.owed and not task.going and not task.on_record


async def test_nothing_is_announced_of_a_command_that_ended_or_is_another_runs(quick, monkeypatch):
    from server.services import run_registry
    monkeypatch.setattr(background_tasks, "ANNOUNCE_S", 1)
    ended = await _run({"command": "sleep 2"})
    await _ended(ended["background_task"])
    assert background_tasks.announce(CONV) == []
    out = await _run({"command": "sleep 30"})
    task = background_tasks.get(out["background_task"])
    task.run_id = 7
    monkeypatch.setattr(run_registry, "get", lambda run_id: object() if run_id == 7 else None)
    assert background_tasks.announce(CONV, 8) == [] and background_tasks.announce("another", 7) == []
    assert len(background_tasks.announce(CONV, 7)) == 1
