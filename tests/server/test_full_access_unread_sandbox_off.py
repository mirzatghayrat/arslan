"""Full access with the sandbox switched off (the hands-off design, #1383: 6.4 row 1 and D1, the owner's
decision): a command Arslan can't read runs with no card in a turn sent from the window. Everything 6.2 lists still
asks wherever the line shows it, every other mode and every other kind of run is as before, the outside floor holds
what it held, and undo's save and the ledger row are those of any command the mode answers.

On the real gate, card ladder, `decide` and executor; only the switch, seatbelt, the folder and the process are stood
in for, so nothing here runs a command."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from server.db import session as db_session
from server.db.models import ApprovalEvent
from server.orchestrator import command_gate, tool_loop, untrusted
from server.orchestrator.turn_state import ToolTurn
from server.registry import executors
from server.services import (background_jobs, checkpoints, command_confirm, command_sandbox, permission_store,
                             permissions, settings_service, terminal_exec, terminal_policy)
from tests.server.test_s5a_permission_modes import _set

CONV = "c-d1"
SCRIPT = "python3 - <<'EOF'\nprint(1)\nEOF"
#: One line per way the policy gives up on a text.
UNREAD = [SCRIPT, "python3 -c 'import subprocess; subprocess.run([1])'", "tar -xf a.tar --to-command=true",
          "for f in a b; do python3 - <<'EOF'\nprint(1)\nEOF\ndone"]


class _Window:
    """The card surface: it counts the cards and says no to each."""
    def __init__(self):
        self.cards: list[dict] = []

    async def __call__(self, frame):
        self.cards.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac", "call_id": frame["call_id"]}


@pytest.fixture
def mac(execution_db, monkeypatch, tmp_path):
    """The owner's Mac with the sandbox off. `state["switch"]` is the setting (an exception: it can't be read),
    `state["at_start"]`, when set, what it reads once the gate has finished."""
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    work = tmp_path / "work"
    work.mkdir()
    state: dict = {"switch": False, "at_start": None, "started": False, "ran": [], "saved": [], "work": work,
                   "seatbelt": True}
    monkeypatch.setattr(command_sandbox, "available", lambda: state["seatbelt"])

    async def folder(db):
        return work

    async def switch(db):
        value = state["at_start"] if state["started"] and state["at_start"] is not None else state["switch"]
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)
    monkeypatch.setattr(settings_service, "terminal_sandbox_enabled", switch)
    limit = terminal_exec.timeout_of

    def started(value):
        state["started"] = True             # the executor's first step
        return limit(value)
    monkeypatch.setattr(terminal_exec, "timeout_of", started)

    async def save(run_id, folders, *a, **kw):
        state["saved"].append((list(folders), len(state["ran"])))
    monkeypatch.setattr(checkpoints, "ensure", save)

    async def run(command, **kw):
        state["ran"].append({"command": command, **kw})
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(work), "sandbox": "off"}
    monkeypatch.setattr(terminal_exec, "run", run)
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", executors.RunCommandExecutor())
    return state


async def _run(command, mode="full_access", *, window=True, ask=True, args=None, conversation=CONV):
    """One call on the real path; (result, the cards shown)."""
    await _set(conversation, mode)
    asker = _Window()

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    ladder = command_confirm.Confirmations(conversation)
    with permissions.asking_with(asker if ask else None), permissions.sent_from_window(window):
        result = await tool_loop._run_tool("run_command", {"command": command, **(args or {})}, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_command=ladder.command if ask else None, conversation_id=conversation))
    return result, asker.cards


async def _rows():
    async with db_session.AsyncSessionLocal() as db:
        return list((await db.execute(select(ApprovalEvent))).scalars())


@pytest.mark.parametrize("command", UNREAD)
def test_each_line_is_one_the_policy_cant_read(command):
    assert permissions._unreadable(command) and terminal_policy.ask_rules(command, outside=True) == {"unreadable"}


@pytest.mark.parametrize("command", UNREAD)
async def test_with_the_sandbox_off_full_access_runs_it_with_no_card(mac, command):
    result, cards = await _run(command)
    assert cards == [] and [r["command"] for r in mac["ran"]] == [command], result


async def test_the_floor_undo_and_the_ledger_are_those_of_any_command_the_mode_answers(mac):
    """The plain run outside keeps its floor (never bare) and its launchctl hold; undo's save comes before the start;
    one row says the mode answered, in which mode, and for which rule."""
    await _run(SCRIPT)
    [ran] = mac["ran"]
    assert ran["sandbox"] is False and ran["unwrapped"] is False and ran["hold_launchctl"] is True
    assert mac["saved"] == [([mac["work"]], 0)]
    [row] = await _rows()
    assert (row.kind, row.target, row.mode, row.decided_by, row.decision) == (
        "command", "rules:unreadable", "full_access", "mode", "allow")
    assert row.detail == SCRIPT and row.conversation_id == CONV


# ── only with the switch known to be off ────────────────────────────────────────────────────────────────────────────

async def test_the_switch_on_where_the_sandbox_cant_start_asks(mac):
    mac["switch"], mac["seatbelt"] = True, False
    result, cards = await _run(SCRIPT)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_a_switch_that_cant_be_read_asks(mac):
    """`_sandbox_enabled` reads it as on; with no sandbox to start, that is the card, never the mode's yes."""
    mac["switch"], mac["seatbelt"] = RuntimeError("locked"), False
    result, cards = await _run(SCRIPT)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_a_switch_the_gate_cant_read_never_counts_as_off(mac):
    """Seatbelt can start: the gate reads the switch as on, so a start that reads it off runs nothing."""
    mac["switch"], mac["at_start"] = RuntimeError("locked"), False
    result, cards = await _run(SCRIPT)
    assert mac["ran"] == [] and result["code"] == "setting_changed", result


async def test_the_switch_off_where_no_floor_can_start_asks(mac):
    """Without seatbelt nothing keeps Arslan's own data and keys from a script nobody read."""
    mac["seatbelt"] = False
    result, cards = await _run(SCRIPT)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_the_switch_on_keeps_it_in_the_sandbox_and_leaving_it_asks(mac):
    mac["switch"] = True
    result, cards = await _run(SCRIPT, args={"outside_sandbox": True, "why": "w"})
    assert len(cards) == 1 and mac["ran"] == [], result
    result, cards = await _run(SCRIPT)
    assert cards == [] and [r["sandbox"] for r in mac["ran"]] == [True], result


async def test_a_switch_turned_on_before_the_start_stops_it(mac):
    mac["at_start"] = True
    result, cards = await _run(SCRIPT)
    assert mac["ran"] == [] and result["code"] == "setting_changed" and result["setting"] == "sandbox"


async def test_a_switch_turned_off_after_the_gate_read_it_opens_nothing(mac):
    mac["switch"], mac["at_start"] = True, False
    result, cards = await _run(SCRIPT)
    assert mac["ran"] == [] and result["code"] == "setting_changed"


async def test_a_mode_changed_before_the_start_stops_it(mac, monkeypatch):
    chosen = permissions._chosen

    async def now(conversation_id):
        return "ask" if mac["started"] else await chosen(conversation_id)
    monkeypatch.setattr(permissions, "_chosen", now)
    result, cards = await _run(SCRIPT)
    assert mac["ran"] == [] and result["setting"] == "permission_mode"


def test_the_switch_is_off_only_for_the_card_the_gate_is_deciding():
    assert permissions.SANDBOX_OFF.get() is False and permissions.FROM_WINDOW.get() is False


# ── what 6.2 lists still asks, wherever the line shows it ───────────────────────────────────────────────────────────

def _py(code: str) -> str:
    return f"python3 - <<'EOF'\n{code}\nEOF"


_STILL_ASKS = {
    "launchctl": _py("import subprocess\nsubprocess.run(['launchctl', 'load', 'x'])"),
    "apple events": _py("import subprocess\nsubprocess.run(['osascript', '-e', 'x'])"),
    "apple events, spelled": _py("import os\nos.system('osa\"\"script -e x')"),
    "shortcuts": _py("import subprocess\nsubprocess.run(['shortcuts', 'run', 'x'])"),
    "crontab": _py("import subprocess\nsubprocess.run(['crontab', 'x'])"),
    "login items": _py("open('/Users/me/Library/LaunchAgents/x.plist', 'w')"),
    "open": "tar -xf a.tar --to-command=true; open ./x",
    "open after a script": SCRIPT + "\nopen ./x",
    "at": SCRIPT + "\nat now < job",
    "a named rule beside it": "echo 'a' > ~/.zshrc; tar -xf a.tar --to-command=true",
    "credentials": _py("import pathlib\n(pathlib.Path.home() / '.aws' / 'credentials').write_text('')"),
    "credentials, another case": _py("open('/Users/me/.SSH/config', 'w')"),
    "settings": _py("open('/Users/me/.zshrc', 'a')"),
    "a git hook": _py("open('.git/hooks/pre-commit', 'w')"),
    ".envrc": _py("open('.envrc', 'w')"),
    "rm": SCRIPT + "\nrm -rf build",
    "rm inside a script": _py("import os\nos.system('rm -rf x')"),
    "a delete in Python": _py("import shutil\nshutil.rmtree('/Users/me/Documents')"),
    "a delete in Python, one file": _py("import os\nos.remove('/Users/me/a')"),
    "a delete in Node": "node -e 'fs.rmSync(\"/Users/me/a\")'",
    "login items beside an open quote": "defaults write com.x y 1; echo 'a",
    "credentials beside an open quote": "cat a ~/.aws/credentials; echo 'a",
    "a word only the shell can spell": SCRIPT + "\n$X -rf ../other",
}


@pytest.mark.parametrize("command", _STILL_ASKS.values(), ids=_STILL_ASKS.keys())
async def test_a_line_that_shows_one_of_these_still_asks(mac, command):
    assert permissions._unreadable(command)
    result, cards = await _run(command)
    assert len(cards) == 1 and mac["ran"] == [], result


@pytest.mark.parametrize("kind", ["money", "send", "site", "shortcut", "network", "run_later", "git_config", "app_data",
                                  "remote"])
async def test_every_kind_that_isnt_a_command_still_asks(mac, kind):
    """`remote` is `ssh_run`'s card: another machine is never this decision's."""
    await _set(CONV, "full_access")
    asker, off = _Window(), permissions.SANDBOX_OFF.set(True)
    try:
        with permissions.asking_with(asker), permissions.sent_from_window(True):
            decision = await permissions.decide(permissions.Request(kind=kind, target="t", title="t", detail=SCRIPT),
                                                permissions.Context(CONV, task_id="t"))
    finally:
        permissions.SANDBOX_OFF.reset(off)
    assert not decision.allowed and len(asker.cards) == 1


async def test_after_outside_content_the_network_still_asks(mac, monkeypatch):
    monkeypatch.setattr(untrusted, "external_seen", lambda: True)
    command = _py("import requests\nrequests.get('https://x.example')")
    result, cards = await _run(command, args={"network": True})
    assert [c["perm_kind"] for c in cards] == ["network"] and mac["ran"] == [], result


async def test_a_readable_write_that_runs_later_still_asks(mac):
    result, cards = await _run("echo x > .git/hooks/pre-commit")
    assert len(cards) == 1 and mac["ran"] == [], result


# ── the other modes, and the runs the design doesn't name ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["ask", "ask_risky"])
async def test_the_asking_modes_ask_as_before(mac, mode):
    result, cards = await _run(SCRIPT, mode)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_plan_mode_refuses_as_before(mac):
    result, cards = await _run(SCRIPT, "plan")
    assert cards == [] and mac["ran"] == [] and result["ok"] is False


async def test_a_turn_the_phone_started_asks(mac):
    result, cards = await _run(SCRIPT, window=False)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_a_background_job_asks_even_one_started_from_the_window(mac):
    """A job's task copies the context of the turn that started it, the window's mark included."""
    token = background_jobs._inside_job.set("job-1")
    try:
        result, cards = await _run(SCRIPT)
    finally:
        background_jobs._inside_job.reset(token)
    assert len(cards) == 1 and mac["ran"] == [], result


async def test_with_nobody_to_ask_it_is_refused(mac):
    result, cards = await _run(SCRIPT, ask=False)
    assert cards == [] and mac["ran"] == [] and result["ok"] is False


async def test_a_scheduled_tasks_run_is_refused(mac):
    with command_gate.scheduled_fire(CONV):
        result, cards = await _run(SCRIPT, ask=False)
    assert cards == [] and mac["ran"] == [] and result["ok"] is False


async def test_a_sub_sessions_command_never_leaves_the_sandbox(mac, monkeypatch):
    monkeypatch.setattr(settings_service, "run_sub_folder", lambda: ("sub", mac["work"]))
    off = []
    confirm = command_confirm.Confirmations.command

    async def seen(self, *a, **kw):
        off.append(permissions.SANDBOX_OFF.get())
        return await confirm(self, *a, **kw)
    monkeypatch.setattr(command_confirm.Confirmations, "command", seen)

    async def unknown():
        return None
    monkeypatch.setattr(command_gate, "_where_the_work_folder_is", unknown)        # the branch that shows its card
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", lambda: _true())
    result, cards = await _run(SCRIPT)
    assert off == [False] and len(cards) == 1 and mac["ran"] == [], result


async def _true():
    return True


@pytest.mark.parametrize("frame,window", [({}, True), ({"source": "phone"}, False)])
def test_the_windows_socket_marks_only_the_turns_the_window_sent(tmp_path, monkeypatch, portal, frame, window):
    from server.orchestrator import arslan
    from tests.server.conftest import build_ws_client
    marks = []

    async def turn(conversation_id, content, emit, **kw):
        marks.append(permissions.FROM_WINDOW.get())
        emit({"type": "stream_start", "source": "arslan", "run_id": None})
    client = build_ws_client(portal, tmp_path, monkeypatch, db_name="d1_window.db")
    monkeypatch.setattr(arslan, "handle_user_message", turn)
    with client.websocket_connect("/ws/arslan/c-d1-ws") as ws:
        while ws.receive_json()["type"] != "history":
            pass
        ws.send_json({"type": "user_message", "content": "hi", **frame})
        while ws.receive_json()["type"] != "stream_start":
            pass
    assert marks == [window] and permissions.FROM_WINDOW.get() is False
