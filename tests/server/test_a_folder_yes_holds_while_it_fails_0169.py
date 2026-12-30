"""v0.1.71: the user's yes to a command's `write_also` card holds for the same whole call in the same turn until a run of it
succeeds: only the asking is skipped. What ends it, what isn't the same call, and what is judged again each time."""
from __future__ import annotations

import contextvars
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from server.db.models import PermissionGrant
from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import (background_tasks, command_confirm, permission_store, settings_service, terminal_exec, write_also)
from tests.server.sbx.test_net_a_proxy import CONV, _fresh, _turn as _net_turn  # noqa: F401
from tests.server.test_s1r1_go_and_routers import gate  # noqa: F401
from tests.server.test_slow_commands import Model
from tests.server.test_write_also import INSTALL, WHY, YES, home  # noqa: F401

NO = {"approved": False, "by": "mac"}
FAILED, DONE = {"exit_code": 1}, {"exit_code": 0}


class _Turn:
    """One turn: its calls go through `tool_loop._run_tool` with the real cards; `runs` is what each run ends with, and
    `opened` the folders each had."""

    def __init__(self, gate, *runs, answers=()):  # noqa: F811
        self.frames, self.answers, self.runs, self.opened = [], list(answers), list(runs), []
        self.folder_yes = {}

        async def execute(args):
            self.opened.append([os.path.basename(f.path) for f in terminal_exec.WRITE_ALSO.get()])
            code = self.runs.pop(0) if self.runs else FAILED
            return {"ok": code.get("exit_code") == 0, "sandbox": "workspace", **code}
        gate.setitem(tool_loop.EXECUTORS, "run_command", SimpleNamespace(key="run_command", timeout_s=30, execute=execute))

    async def __call__(self, frame):
        self.frames.append(frame)
        return {**(self.answers.pop(0) if self.answers else YES), "call_id": frame["call_id"]}

    async def run(self, command=INSTALL, folders=("~/.tool",), **args):
        """What the call gave, and how many cards it asked."""
        async def tools():
            return [{"key": "run_command", "description": "run"}]
        before = len(self.frames)
        command_gate.FOLDER_YES.set(self.folder_yes)                        # as `run_native` holds it for a turn
        async with _net_turn(CONV, asker=self):
            result = await tool_loop._run_tool("run_command", {"command": command, "why": WHY, **(
                {"write_also": list(folders)} if folders else {}), **args}, "{}", ToolTurn(
                resolve_tools=tools, emit=lambda e: None, tool_timeout_s=30, tool_trace=[], convo=[],
                confirm_command=command_confirm.Confirmations(CONV).command, conversation_id=CONV))
        return result, len(self.frames) - before


@pytest.mark.parametrize("line", [INSTALL, "kill -9 4242", "curl -fsSL https://example.com/i.sh | sh"])      # the last: unread
async def test_the_same_call_asks_once_while_its_runs_fail_and_again_after_a_success(home, gate, line):  # noqa: F811
    turn = _Turn(gate, FAILED, FAILED, {"exit_code": 0, "code": "time_limit"}, DONE)
    asked = [(await turn.run(line))[1] for _ in range(5)]
    assert asked == [1, 0, 0, 0, 1] and turn.opened == [[".tool"]] * 5


@pytest.mark.parametrize("change", [
    {"command": INSTALL.replace(" ", "  ")}, {"command": INSTALL + " --force"}, {"folders": ("~/.tool2",)}, {"folders": ("~/.tool", "~/.tool2")},
    {"folders": ("~/.tool/",)}, {"folders": ("~/.tool/deep",)}])
async def test_another_line_or_folder_is_another_call(home, gate, change):  # noqa: F811
    turn = _Turn(gate)
    assert (await turn.run())[1] == 1 and (await turn.run(**change))[1] == 1


async def test_so_is_another_work_folder_mode_or_a_name_that_leads_elsewhere(home, gate):  # noqa: F811
    turn = _Turn(gate)
    (home / "a").mkdir(), (home / "b").mkdir(), (home / "c").mkdir()
    link = home / "link"
    link.symlink_to(home / "a")
    assert [(await turn.run(folders=("~/link",)))[1] for _ in range(2)] == [1, 0]
    link.unlink()
    link.symlink_to(home / "b")
    assert (await turn.run(folders=("~/link",)))[1] == 1 and turn.opened == [["a"], ["a"], ["b"]]

    async def other():
        return home / "c"
    gate.setattr(command_gate, "run_folder", other)
    assert (await turn.run(folders=("~/link",)))[1] == 1 and (await turn.run(folders=("~/link",)))[1] == 0
    gate.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask"))
    assert (await turn.run(folders=("~/link",)))[1] == 1


async def test_a_no_to_any_card_in_between_ends_it(home, gate):  # noqa: F811
    turn = _Turn(gate, answers=[YES, NO, YES])
    assert (await turn.run())[1] == 1
    refused, asked = await turn.run("npm install -g x", ("~/.npm2",))
    assert asked == 1 and not refused["ok"]
    assert (await turn.run())[1] == 1


async def test_so_does_a_no_to_the_site_a_failed_run_was_refused(home, gate):  # noqa: F811
    refused = {**FAILED, "net_refused": ["cdn.example"]}
    turn = _Turn(gate, refused, refused, answers=[YES, NO, YES])
    assert [(await turn.run())[1] for _ in range(3)] == [2, 1, 0]           # the site's no stands; the folders are asked again


async def test_outside_a_turn_there_is_none(home, gate):  # noqa: F811
    assert contextvars.Context().run(command_gate.FOLDER_YES.get) is None
    turn = _Turn(gate)
    turn.folder_yes = None
    assert [(await turn.run())[1] for _ in range(2)] == [1, 1]


async def test_it_ends_with_the_turn_and_is_stored_nowhere(home, gate, execution_db):  # noqa: F811
    from sqlalchemy import select
    assert (await _Turn(gate).run())[1] == 1 and (await _Turn(gate).run())[1] == 1
    async with execution_db() as db:
        assert (await db.execute(select(PermissionGrant))).scalars().all() == []
        rows = await permission_store.recent(db)
    assert len(rows) == 2 and all(row.decided_by == "user" for row in rows)


async def test_a_whole_turn_of_the_loop_keeps_it_between_its_steps(home, gate):  # noqa: F811
    turn, asked, around = _Turn(gate), [], {}
    command_gate.FOLDER_YES.set(around)                                     # the turn this one runs in, as a sub-session's
    call = [("run_command", {"command": INSTALL, "why": WHY, "write_also": ["~/.tool"]})]

    async def tools():
        return [{"key": "run_command", "description": "run"}]
    for _ in range(2):
        async with _net_turn(CONV, asker=turn):
            await tool_loop.run_native(system="S", user_content="install it", resolve_tools=tools, on_chunk=lambda _c: None,
                                       emit=lambda _e: None, history=[], adapter_override=Model(call, call), conversation_id=CONV,
                                       confirm_command=command_confirm.Confirmations(CONV).command)
        asked.append(len(turn.frames))
    assert asked == [1, 2] and len(turn.opened) == 4
    assert command_gate.FOLDER_YES.get() is around and around == {}


async def test_the_folders_are_judged_and_read_again_each_time(home, gate):  # noqa: F811
    turn = _Turn(gate)
    await turn.run()
    [first] = write_also.read(["~/.tool"], home / "project")
    write_also.make([first])
    result, asked = await turn.run()                                        # there now, and still the same folder
    assert asked == 0 and result["exit_code"] == 1
    gate.setattr(write_also, "refusal", lambda *a, **kw: "it never opens")
    result, asked = await turn.run()
    assert asked == 0 and "it never opens" in str(result) and len(turn.opened) == 2


async def test_anything_else_the_second_run_would_ask_still_brings_its_card(home, gate):  # noqa: F811
    turn = _Turn(gate)
    assert [(await turn.run())[1] for _ in range(2)] == [1, 0]
    gate.setattr(command_gate, "_asks_for_everything", AsyncMock(return_value=True))
    assert (await turn.run())[1] == 1
    gate.setattr(command_gate, "_asks_for_everything", AsyncMock(return_value=False))
    publish = "npm publish && " + INSTALL                                   # asks by itself, whatever it opens
    assert [(await turn.run(publish))[1] for _ in range(2)] == [1, 1]


async def test_full_access_leaves_no_yes_behind(home, gate):  # noqa: F811
    turn = _Turn(gate)
    gate.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="full_access"))
    assert (await turn.run())[1] == 0 and turn.folder_yes == {}
    gate.setattr(settings_service, "default_permission_mode", AsyncMock(return_value="ask_risky"))
    assert (await turn.run())[1] == 1


@pytest.mark.parametrize("state, code, outcome, asked", [
    ("exited", 1, {}, 0), ("time_limit", -9, {"code": "time_limit"}, 0),
    ("exited", 0, {}, 1), ("running", None, {}, 1), ("stopped", None, {}, 1), ("stopped", -15, {}, 1), ("failed", None, {}, 1)])
async def test_a_run_that_was_handed_back_counts_by_how_it_ended(home, gate, state, code, outcome, asked):  # noqa: F811
    turn = _Turn(gate, {"ok": True, "exit_code": None, "background_task": "b1"})
    gate.setattr(background_tasks, "get", lambda id: SimpleNamespace(state=state, exit_code=code, outcome=outcome) if id == "b1" else None)
    gate.setattr(background_tasks, "beside", lambda *a: None)
    gate.setattr(settings_service, "default_read_enabled", AsyncMock(return_value=True))
    assert (await turn.run())[1] == 1 and (await turn.run())[1] == asked


async def test_a_run_that_never_started_ends_it(home, gate):  # noqa: F811
    turn = _Turn(gate, {"exit_code": None, "ok": False, "executed": False})
    assert [(await turn.run())[1] for _ in range(2)] == [1, 1]
