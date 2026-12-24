"""v0.1.69, docs/specs/2026-12-23-slow-commands.md, section 5: nothing holds the model longer than two minutes of its
own work, but the tools on one short list.

The clock runs through the loop's own `_run_tool` and the two real askers' wait, on a clock that jumps
(`jumping_clock`). The tools' numbers are read from the tools."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

import pytest

from arslan import execution_budget
from server.orchestrator import tool_batch, tool_loop
from server.orchestrator.turn_state import TOOL_TIMEOUT_S, ToolTurn
from server.registry import hands_tools, tool_defs, tool_time
from server.registry.executors import EXECUTORS, resolve_executor
from server.services import approvals, permissions, run_registry
from tests.server.jumping_clock import clock  # noqa: F401 — a fixture

# ── the list, and every tool the loop can call ──────────────────────────────────────────────────────────────────────

#: The third way a tool reaches the loop: the loop answers these itself, with no executor. All but one only read or
#: change what Arslan has in memory or in its database, some after a card. The one is `propose_capability`, which
#: installs, starts and tries a program: it is under the same clock (below) and handed back
#: (tests/server/test_capability_handed_back.py).
ANSWERED_BY_THE_LOOP = {"escalate", "find_tools", "use_tool", "ask_user_choice", "update_plan", "propose_plan_change",
                        "propose_capability", "create_skill", "import_memories"}
LISTED = {"browser_open", "browser_look", "browser_back", "browser_click", "browser_type", "browser_select",
          "browser_press", "desktop_apps", "desktop_look", "desktop_access", "desktop_click", "desktop_type",
          "desktop_select", "desktop_scroll", "desktop_press", "desktop_menu", "desktop_batch", "mac_run_shortcut",
          "mac_applescript", "mcp_*"}


def _faults(executors: dict, listed: dict) -> set[str]:
    """What is wrong with `listed` for these tools: {"tool: why"}."""
    found = {f"{key}: no reason or no removal condition" for key, entry in listed.items()
             if not entry.reason.strip() or not entry.until.strip()}
    found |= {f"{key}: no such tool" for key in listed if key not in executors}
    for key, executor in executors.items():
        own, entry = getattr(executor, "timeout_s", TOOL_TIMEOUT_S), listed.get(key)
        if entry is None and own > tool_time.MOST_S:
            found.add(f"{key}: longer than two minutes, not listed")
        elif entry is not None and own <= tool_time.MOST_S:
            found.add(f"{key}: needs no entry")
        elif entry is not None and own != entry.bound:
            found.add(f"{key}: listed with another bound than its own")
    return found


async def _every_executor() -> dict:
    """Every tool that runs through `run_executor`: the executors by key, and the one that stands for a connected
    server's tools."""
    from server.mcp.executor import MCPProxyExecutor
    return {**EXECUTORS, "mcp_*": MCPProxyExecutor(1, "t")}


async def test_no_tool_holds_the_model_past_two_minutes_but_the_listed_ones():
    executors = await _every_executor()
    assert _faults(executors, tool_time.HOLDS_LONGER) == set()
    assert set(tool_time.HOLDS_LONGER) == LISTED            # it shrinks; to add one is to change the page
    assert tool_time.MOST_S == 120 and tool_time.most("mcp_3_shot") == 150 and tool_time.most("mcp") == 120
    assert tool_time.most("write_file") == tool_time.most("a tool nobody knows") == 120


async def test_every_way_a_tool_reaches_the_loop_is_walked():
    assert set(tool_batch._BEFORE_UNWRAP) | set(tool_batch._AFTER_UNWRAP) <= ANSWERED_BY_THE_LOOP
    executors = await _every_executor()
    offered = {tool.name for tool in tool_defs.TOOLS} | set(tool_defs.UNLISTED)
    assert offered == (offered & set(executors)) | (offered & ANSWERED_BY_THE_LOOP)
    assert not set(executors) & ANSWERED_BY_THE_LOOP
    assert set(EXECUTORS) <= offered
    assert await resolve_executor("a tool nobody knows") is None
    host = {tool.name for tool in tool_defs.TOOLS if tool.host}
    assert host <= ANSWERED_BY_THE_LOOP


async def test_a_proposal_that_hangs_is_cut_as_a_tool_is(clock, monkeypatch, caplog):  # noqa: F811
    """The one that works for long among those the loop answers itself. A card's time isn't its own."""
    from server.services import capability_flow
    from tests.server.test_slow_commands import Model, results, turn
    steps = []

    async def hangs(args, *, conversation_id, ask, emit):
        with execution_budget.paused():
            await asyncio.sleep(1500)
        steps.append(clock())
        await asyncio.sleep(10_000)
    monkeypatch.setattr(capability_flow, "propose", hangs)
    with caplog.at_level(logging.ERROR):
        out = await turn(Model([("propose_capability", {"candidate_id": "x", "why": "y"})]),
                         tools=("propose_capability",))
    [result] = results(out, "propose_capability")
    assert result["ok"] is False and result["code"] == "time_limit" and "nothing was added" in result["error"]
    assert 1500 <= steps[0] < 1502 and 119 <= clock() - steps[0] <= 121 and "propose_capability hung" in caplog.text


def test_the_walk_names_each_fault():
    class Tool:
        def __init__(self, seconds):
            self.timeout_s = seconds
    fine = tool_time.Longer(150, "why", "when")
    assert _faults({"a": Tool(150), "b": Tool(120), "c": object()}, {"a": fine}) == set()
    for executors, listed, why in (
            ({"a": Tool(121)}, {}, "a: longer than two minutes, not listed"),
            ({"a": Tool(120)}, {"a": fine}, "a: needs no entry"),
            ({"a": Tool(200)}, {"a": fine}, "a: listed with another bound than its own"),
            ({}, {"a": fine}, "a: no such tool"),
            ({"a": Tool(150)}, {"a": tool_time.Longer(150, " ", "when")}, "a: no reason or no removal condition"),
            ({"a": Tool(150)}, {"a": tool_time.Longer(150, "why", "")}, "a: no reason or no removal condition")):
        assert _faults(executors, listed) == {why}


# ── the clock ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def _card() -> bool:
    call = uuid.uuid4().hex
    return (await permissions._ASKER.get()({"type": "propose_action", "kind": "app", "call_id": call, "title": call,
                                            "detail": {}}))["approved"]


class Tool:
    """`steps`: seconds of work, or "card": a card asked as every tool asks one."""

    def __init__(self, *steps, timeout_s=10_000, together=False):
        self.steps, self.timeout_s, self.together, self.answers = steps, timeout_s, together, []

    async def execute(self, args):
        async def do(step):
            if step == "card":
                self.answers.append(await _card())
            elif callable(step):
                step()
            else:
                await asyncio.sleep(step)
        if self.together:
            await asyncio.gather(*(do(step) for step in self.steps))
        else:
            for step in self.steps:
                await do(step)
        return {"ok": True, "external": False, "text": "done"}


@pytest.fixture
def user(monkeypatch):
    """The window: each card is answered after so many seconds of `answers` (None: never)."""
    shown, answers = [], []

    def emit(frame):
        if frame.get("type") == "propose_action":
            shown.append(frame["call_id"])
            after = answers.pop(0)
            if after is not None:
                asyncio.get_running_loop().call_later(
                    after, lambda: approvals.answer({"type": "confirm_action", "call_id": frame["call_id"],
                                                     "scope": "once"}))
    monkeypatch.setattr(run_registry, "make_emit", lambda _conversation: emit)
    yield answers
    approvals._reset_for_tests()


async def _call(monkeypatch, tool, *, key="write_note", setting=TOOL_TIMEOUT_S) -> dict:
    monkeypatch.setitem(tool_loop.EXECUTORS, key, tool)

    async def resolve():
        return [{"key": key, "description": key}]
    with permissions.asking_with(approvals.BroadcastAsker("c1")):
        return await tool_loop._run_tool(key, {}, json.dumps({"tool": key}), ToolTurn(
            resolve_tools=resolve, emit=lambda _e: None, tool_timeout_s=setting, tool_trace=[], convo=[],
            conversation_id="c1"))


async def test_a_card_open_for_longer_than_two_minutes_is_not_the_tools_time(monkeypatch, clock, user):  # noqa: F811
    user += [1500]
    tool = Tool(50, "card", 50)
    result = await _call(monkeypatch, tool)
    assert result["ok"] is True and tool.answers == [True] and 1600 <= clock() < 1602


async def test_the_same_tool_is_cut_after_two_minutes_of_work(monkeypatch, clock, user, caplog):  # noqa: F811
    result = await _call(monkeypatch, Tool(50, 50, 50))
    assert result["ok"] is False and 119 < clock() < 122
    assert result["error"] == ("tool 'write_note' timed out. It isn't known whether it finished: check what it did "
                               "before you call it again")
    [fault] = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert "write_note" in fault.getMessage() and "120 s" in fault.getMessage()


async def test_the_work_before_and_after_a_card_is_one_time(monkeypatch, clock, user):  # noqa: F811
    user += [600]
    result = await _call(monkeypatch, Tool(70, "card", 70))
    assert result["ok"] is False and 719 < clock() < 722            # 70 s, the card, and the 50 s that were left


async def test_two_cards_one_after_the_other(monkeypatch, clock, user):  # noqa: F811
    user += [600, 900]
    tool = Tool(30, "card", 30, "card", 30)
    result = await _call(monkeypatch, tool)
    assert result["ok"] is True and tool.answers == [True, True] and 1590 <= clock() < 1592


async def test_two_cards_open_at_once_stop_the_clock_until_the_last_is_answered(monkeypatch, clock, user):  # noqa: F811
    user += [300, 900]
    result = await _call(monkeypatch, Tool("card", "card", together=True))
    assert result["ok"] is True and 900 <= clock() < 902
    user += [300, 900]
    result = await _call(monkeypatch, Tool("card", "card", 1100, together=True))   # its work goes on beside them ...
    assert result["ok"] is False and 1919 < clock() < 1923          # ... and is counted again once both are answered


async def test_a_card_that_expires_starts_the_clock_again(monkeypatch, clock, user):  # noqa: F811
    user += [None]
    tool = Tool("card", 130)
    result = await _call(monkeypatch, tool)
    assert tool.answers == [False] and result["ok"] is False and 1919 < clock() < 1923      # 30 minutes and two


async def test_a_card_answered_as_the_time_runs_out(monkeypatch, clock, user):  # noqa: F811
    """What was left when the card opened is left when it is answered, however little."""
    user += [600]
    tool = Tool(119.5, "card", 0.2)
    assert (await _call(monkeypatch, tool))["ok"] is True and tool.answers == [True]


async def test_a_card_that_opens_as_the_time_runs_out_is_closed_with_its_call(monkeypatch, clock, user):  # noqa: F811
    """Both timers are due in one round of the loop: the limit fires first and is on its way when the tool's next step
    opens its card. No card may hold a call that is over."""
    user += [None]
    tool = Tool(lambda: asyncio.get_running_loop().call_later(0.05, time.sleep, 0.2), 0.101, "card", timeout_s=0.1)
    result = await _call(monkeypatch, tool, setting=0.1)
    assert result["ok"] is False and "timed out" in result["error"] and clock() < 5
    assert tool.answers == [] and approvals._pending == {}


async def test_a_card_that_opens_just_past_the_time_is_still_the_users(monkeypatch, clock, user):  # noqa: F811
    """The loop was busy as the time ran out and the card came first: it is answered, then the call ends."""
    user += [600]
    tool = Tool(lambda: time.sleep(0.2), "card", 5, timeout_s=0.1)
    result = await _call(monkeypatch, tool, setting=0.1)
    assert tool.answers == [True] and result["ok"] is False and 600 <= clock() < 602


async def test_a_listed_tool_is_cut_at_its_bound_whatever_it_declares(monkeypatch, clock, user):  # noqa: F811
    assert (await _call(monkeypatch, Tool(230), key="desktop_look"))["ok"] is True
    began = clock()
    assert (await _call(monkeypatch, Tool(1000), key="desktop_look"))["ok"] is False
    assert 239 < clock() - began < 242


async def test_a_tool_that_declares_less_is_cut_there_and_the_setting_is_for_the_rest(
        monkeypatch, clock, user):  # noqa: F811
    for tool, setting, seconds in ((Tool(500, timeout_s=40), 120, 40), (Tool(500, timeout_s=5), 120, 20),
                                   (Tool(500, timeout_s=5), 10, 10)):
        began = clock()
        assert (await _call(monkeypatch, tool, setting=setting))["ok"] is False
        assert seconds - 1 < clock() - began < seconds + 2
    plain = Tool(500)
    del plain.timeout_s
    began = clock()
    assert (await _call(monkeypatch, plain, setting=60))["ok"] is False
    assert 59 < clock() - began < 62


async def test_a_read_that_is_cut_needs_no_check_of_what_it_did(monkeypatch, clock, user):  # noqa: F811
    result = await _call(monkeypatch, Tool(500), key="web_search")
    assert result["error"] == "tool 'web_search' timed out"


async def test_a_tools_own_timeout_is_not_the_cut(monkeypatch, clock, user, caplog):  # noqa: F811
    def fails():
        raise TimeoutError
    result = await _call(monkeypatch, Tool(1, fails))
    assert result["ok"] is False and not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_a_cut_while_a_file_is_written_says_that_it_isnt_known(monkeypatch, tmp_path):
    """A thread can't be stopped: the file is written after the cut, so nothing may say that it wasn't."""
    target = tmp_path / "note.txt"

    class Writer:
        timeout_s = 0.1

        async def execute(self, args):
            def write():
                time.sleep(0.5)
                target.write_text("whole")
            await asyncio.to_thread(write)
            return {"ok": True}
    result = await _call(monkeypatch, Writer(), setting=0.1)
    assert result["ok"] is False and "isn't known whether it finished" in result["error"] and not target.exists()
    await asyncio.sleep(0.8)
    assert target.read_text() == "whole"


async def test_a_stop_by_the_user_is_never_the_cut(monkeypatch, clock, user, caplog):  # noqa: F811
    for steps in ((100,), ("card",)):
        user += [None]
        running = asyncio.ensure_future(_call(monkeypatch, Tool(*steps)))
        await asyncio.sleep(60)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert approvals._pending == {}
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_the_cut_of_a_call_is_not_the_end_of_the_run(clock):  # noqa: F811
    """`wall_clock_expired` tells a run that ran out of time from the user's stop: a call that was cut is neither."""
    budget, seen = execution_budget.Budget(execution_budget.Limits(wall_seconds=600)), []

    async def tool():
        try:
            await asyncio.sleep(500)
        finally:
            seen.append(execution_budget.wall_clock_expired())
    limit = asyncio.timeout(budget.remaining_seconds())
    async with limit:
        with execution_budget.running_clock(budget, limit):
            with pytest.raises(execution_budget.OverTime):
                await execution_budget.own_work(tool, 120)
    assert seen == [False] and not limit.expired()


async def test_a_takeover_the_user_paused_waits_for_him(monkeypatch, clock):  # noqa: F811
    """No card: he touched the mouse, and the island asks him whether Arslan may go on."""
    from server.services import hands_client, hands_service
    monkeypatch.setattr(hands_service, "stopped", lambda _job: False)

    async def status(op, args, **kw):
        return {"ok": True, "takeover": {"active": True, "paused": clock() < 1500}}
    monkeypatch.setattr(hands_client, "call", status)
    result = await execution_budget.own_work(lambda: hands_tools._wait_for_the_user("job"), 120)
    assert result["code"] == "takeover_resumed" and clock() >= 1500


async def test_a_commands_wait_ends_before_the_cut_whatever_came_before_its_start(clock):  # noqa: F811
    """A slow save for undo, say: its call hands it back in the time left, so the cut never meets a running command."""
    from server.registry import executors

    async def call(before):
        await asyncio.sleep(before)
        return executors._wait_seconds(None)
    for before, wait in ((0, 30), (70, 30), (90, 15), (110, 0)):
        given = await execution_budget.own_work(lambda b=before: call(b), executors.RunCommandExecutor.timeout_s)
        assert wait - 1 < given <= wait
    assert executors._wait_seconds(None) == 30          # outside the loop


# ── desktop_batch ───────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def desk(monkeypatch):
    """Steps and a look that take the seconds given, each step on the app it was given."""
    did = {"steps": [], "look": 0}

    class Step:
        async def execute(self, args):
            did["steps"].append(args["n"])
            await asyncio.sleep(args["s"])
            return {"ok": True, "outcome": "done", "text": f"did {args['n']}"}

    async def look(self, args):
        await asyncio.sleep(did["look"])
        return {"ok": True, "text": "THE WINDOW"}
    monkeypatch.setattr(hands_tools, "_BATCH_STEPS", {"click": Step, "type": Step})
    monkeypatch.setattr(hands_tools.DesktopLookExecutor, "execute", look)
    return did


async def _batch(monkeypatch, *seconds) -> dict:
    tool = hands_tools.DesktopBatchExecutor()
    steps = [{"action": "click" if n % 2 else "type", "n": n, "s": s} for n, s in enumerate(seconds, 1)]
    execute = tool.execute
    monkeypatch.setattr(tool, "execute", lambda _args: execute({"app": "Notes", "steps": steps}), raising=False)
    return await _call(monkeypatch, tool, key="desktop_batch")


async def test_a_batch_starts_no_step_after_two_minutes_and_names_those_it_left(
        monkeypatch, clock, user, desk):  # noqa: F811
    result = await _batch(monkeypatch, 10, 115, 5, 5)
    assert desk["steps"] == [1, 2] and result["ok"] is False and result["code"] == "batch_stopped"
    assert "2 of 4 steps went through" in result["text"] and "THE WINDOW" in result["text"]
    assert "these steps were not started: 3 click, 4 type" in result["text"] and "executed" not in result


async def test_a_batch_within_two_minutes_runs_whole(monkeypatch, clock, user, desk):  # noqa: F811
    result = await _batch(monkeypatch, *[14] * 8)
    assert desk["steps"] == [*range(1, 9)] and result["ok"] is True and "not started" not in result["text"]


async def test_a_batch_whose_look_hangs_still_tells_its_steps(monkeypatch, clock, user, desk):  # noqa: F811
    desk["look"] = 10_000
    result = await _batch(monkeypatch, 100, 230, 5)
    assert "2 of 3 steps went through" in result["text"] and "3 click" in result["text"]
    assert "not read: no time was left for it" in result["text"] and clock() < 360


async def test_a_batchs_cards_are_not_its_time(monkeypatch, clock, user, desk):  # noqa: F811
    asked = hands_tools._BATCH_STEPS["click"].execute

    async def asks(self, args):
        assert await _card()
        return await asked(self, args)
    monkeypatch.setattr(hands_tools._BATCH_STEPS["click"], "execute", asks)
    user += [400] * 3
    result = await _batch(monkeypatch, 20, 20, 20)
    assert desk["steps"] == [1, 2, 3] and result["ok"] is True and clock() >= 1200
