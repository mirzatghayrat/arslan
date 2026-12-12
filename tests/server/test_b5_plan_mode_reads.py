"""B5 (v0.1.66): plan mode runs read-only commands.

In plan mode a command runs where "Ask only when risky" would run it with no card, read as if outside the sandbox (so
`outside-reach` asks for a program that hands its work to a macOS service). It runs in the sandbox, offline, and writes
only in its run's temp folder (`command_sandbox.commands_profile(read_only=True)`): the kernel holds "no writes", and the
text only picks the words. Anything that would ask is refused before any card, with nothing listed and nothing in the
ledger. The executor reads the mode again as the command starts.

The kernel tests (macOS with seatbelt only) run commands under the read-only profile itself, with the text reader
bypassed: writes into the roots `read_only` drops, writes that reach a file without naming its path, writes through a
macOS service, and the network. Their targets are throwaway ones the test makes: files under its own temp folder and a
scratch HOME, a preferences domain and a keychain item with test-only names (neither is written when the kernel holds;
the test deletes them if one ever is), a child process it starts, and the clipboard, which it puts back."""
from __future__ import annotations

import os
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from server.orchestrator import command_gate, tool_execute, tool_loop, untrusted
from server.orchestrator.turn_state import ToolTurn
from server.registry import executors
from server.services import (checkpoints, command_sandbox, permission_store, permissions, settings_service,
                             terminal_exec)
from server.services import terminal_policy as tp
from tests.server.test_s2a3_wire import STAND_IN, unread  # noqa: F401  (the fixture)

CONV = "conv-b5"


# ── the profile (no seatbelt needed: every CI job) ──────────────────────────────────────────────────────────────

@pytest.fixture
def roots(tmp_path, monkeypatch):
    """A scratch HOME holding the work folder, an allowed folder, the commands cache and the run's temp, with a
    stand-in system folder so a folder under the test's temp may be allowed (as tests/server/sbx/test_s4b0's)."""
    home = (tmp_path / "home").resolve()
    folders = {name: home / name for name in ("ws", "allowed", "cache", "temp")}
    for folder in folders.values():
        folder.mkdir(parents=True)
    (home / "data").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "data"))
    system = tmp_path.resolve() / "zz-system"
    system.mkdir()
    monkeypatch.setattr(command_sandbox, "SYSTEM_FOLDERS", (system,))
    return {"home": home, **folders}


def _profile(roots, *, read_only: bool) -> str:
    return command_sandbox.commands_profile(roots["ws"], temp=roots["temp"], cache=roots["cache"],
                                           allowed=[roots["allowed"]], offline=True, bound_ports=[],
                                           read_only=read_only)


def _write_allows(text: str) -> list[str]:
    """Every `allow` rule that names a write operation, as written."""
    return [line.strip() for line in text.splitlines() if line.lstrip().startswith("(allow") and "write" in line]


#: The base's device list less the ptys (`default_deny_profile(terminals=False)`), the only other place a read-only
#: command writes: its own output, never another terminal.
DEVICES = ('(allow file-read* file-write-data (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") '
           '(literal "/dev/stdout") (literal "/dev/stderr") (subpath "/dev/fd"))')
TTYS = '(regex #"^/dev/ttys[0-9]+$")'
#: v0.1.66 (after #1067): a pty the command opens itself is its own, in plan mode too (writing it changes nothing).
from tests.server.sbx.test_terminals_closed_0166 import LINES, OWN, PTMX_OPEN  # noqa: E402


def test_read_only_reaches_no_other_terminal(roots):
    """Round 1, item 3: no read, write or ioctl on another terminal's device (`cat /dev/ttys003`, an OSC 52 escape
    into it); a pty it opens is its own; ioctl stays on `/dev/tty` only otherwise. Since v0.1.66 every sandboxed
    command is the same (tests/server/sbx/test_terminals_closed_0166.py)."""
    for text in (_profile(roots, read_only=True), _profile(roots, read_only=False)):
        assert "(deny pseudo-tty)" not in text
        assert [line.strip() for line in text.splitlines()
                if TTYS in line or "/dev/ptmx" in line or "[p-w]" in line] == LINES
        assert [line.strip() for line in text.splitlines() if "(allow file-ioctl" in line] == [
            '(allow file-ioctl (literal "/dev/tty"))']


def test_read_only_writes_only_the_runs_temp_folder_and_the_devices(roots):
    """With `read_only`, the only `file-write*` allow is the run's temp folder, and the only other write allow is the
    base's device list. Without it, the work folder, the allowed folder and the cache are written (the control)."""
    text = _profile(roots, read_only=True)
    temp = f'(allow file-write* (subpath "{roots["temp"]}"))'
    assert sorted(_write_allows(text)) == sorted([temp, DEVICES, PTMX_OPEN, OWN])       # its own ptys too
    today = _write_allows(_profile(roots, read_only=False))
    for name in ("ws", "allowed", "cache"):
        assert any(str(roots[name]) in rule for rule in today), name
        assert str(roots[name]) not in "".join(_write_allows(text)), name


def test_read_only_is_offline_and_keeps_every_deny_of_todays_profile(roots):
    """Offline (`deny network*` covers loopback and unix sockets, the audit's reason), launchctl never starts, and every
    deny line of today's profile is still there."""
    text = _profile(roots, read_only=True)
    assert "(deny network*)" in text
    assert '(deny process-exec (literal "/bin/launchctl")' in text
    denies = [line for line in _profile(roots, read_only=False).splitlines() if line.lstrip().startswith("(deny")]
    assert [line for line in denies if line not in text] == []


def test_without_a_temp_folder_nothing_but_the_devices_is_written(roots):
    text = command_sandbox.commands_profile(roots["ws"], cache=roots["cache"], offline=True, bound_ports=[],
                                            read_only=True)
    assert sorted(_write_allows(text)) == sorted([DEVICES, PTMX_OPEN, OWN])


def test_the_wrapper_passes_read_only_to_the_profile(roots, monkeypatch):
    seen = []
    built = command_sandbox.commands_profile
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_sandbox, "commands_profile", lambda *a, **kw: seen.append(kw["read_only"]) or built(
        *a, **kw))
    for flag in (True, False):
        prefix = command_sandbox.wrapper(roots["ws"], temp=roots["temp"], offline=True, read_only=flag)
        command_sandbox.remove_profile(command_sandbox.profile_path(prefix))
    assert seen == [True, False]


# ── the gate: what runs, and what is refused with no card, no Inbox row and no ledger row ─────────────────────────

class _Asker:
    """Someone to ask: any card reaching it is a failure here."""

    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": True, "scope": None, "note": "", "by": "mac"}


@pytest.fixture
def plan_mode(execution_db, monkeypatch, tmp_path):
    """A Mac with a sandbox that starts, a work folder that isn't home, and this conversation in plan mode.
    `terminal_exec.run` is replaced: it records what each command would start with, and nothing runs."""
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    work = tmp_path / "work"
    work.mkdir()

    async def folder(db):
        return work
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", folder)

    async def chosen(_conversation_id):
        return "plan"
    monkeypatch.setattr(permissions, "_chosen", chosen)
    state = {"ran": [], "saved": [], "entered": [], "result": None}

    async def run(command, **kw):
        state["ran"].append({"command": command, **kw})
        return state["result"] or {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": str(work),
                                   "sandbox": "workspace"}
    monkeypatch.setattr(terminal_exec, "run", run)

    async def ensure(*a, **kw):
        state["saved"].append(a)
    monkeypatch.setattr(checkpoints, "ensure", ensure)
    # Every stage after plan mode's, each card, and each way to list or record a decision: none is entered.
    for owner, name in [(command_gate, n) for n in (
            "_where_it_runs", "_card", "_outside_card", "_command_card", "_git_config",
            "_git_refused_card", "_app_data", "_network", "_network_after_outside_content", "_outside_grant",
            "_unattended", "_runs_offline_unread")] + [(permissions, "decide"), (permissions, "standing"),
                                                       (permissions, "note_standing")]:
        real = getattr(owner, name)

        def spy(*a, _real=real, _name=name, **kw):
            state["entered"].append(_name)
            return _real(*a, **kw)
        monkeypatch.setattr(owner, name, spy)
    return state


async def _call(args: dict, *, confirm=True) -> tuple[dict, list]:
    cards: list = []

    async def resolve():
        return [{"key": "run_command", "description": "run_command"}]

    async def card(*a, **kw):
        cards.append(a)
        return confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        result = await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=30, tool_trace=[], convo=[],
            confirm_command=card, confirm_workspace_write=card, conversation_id=CONV))
    return result, cards + asker.frames


async def _rows() -> list:
    from server.db import session as db_session
    async with db_session.AsyncSessionLocal() as db:
        return await permission_store.recent(db)


#: Each card branch of the command gate, as plan mode meets it: the call, and whether it runs read-only or is refused.
BRANCHES = {
    "the outside card": ({"command": "ls", "outside_sandbox": True, "why": "stand-in reason"}, "refused"),
    "the command's own card (layer 2)": ({"command": "git push origin main"}, "refused"),
    "outside-reach (a macOS service)": ({"command": "open ."}, "refused"),
    "launchctl, a verb that acts": ({"command": "launchctl kickstart gui/501/zz.arslan.probe"}, "refused"),
    "the network card (network: true)": ({"command": "ls", "network": True}, "refused"),
    "the git_config card": ({"command": "git status", "git_config": True, "why": "stand-in reason"}, "refused"),
    "the app_data card": ({"command": "ls", "app_data_once": "~/Library/Messages", "why": "stand-in reason"},
                          "refused"),
    "the network after outside content": ({"command": 'rg "https://api.example.com" src/'}, "runs"),
    "a url in a search": ({"command": 'git log --grep "https://example.com/issue"'}, "runs"),
    "a launchctl read verb": ({"command": "launchctl list"}, "runs"),
    "the git_refused card (a refusal earlier)": ({"command": "git commit -m stand-in"}, "runs"),
}


@pytest.mark.parametrize("branch", list(BRANCHES))
async def test_each_card_branch_in_plan_mode_shows_no_card_lists_nothing_and_records_nothing(
        plan_mode, monkeypatch, branch):
    args, outcome = BRANCHES[branch]
    untrusted.mark_external("https://api.example.com")       # outside content this turn: the network card's trigger
    command_sandbox.GIT_REFUSED_IN.add(CONV)                  # HR-2b's mark: its next `git commit` would ask
    try:
        result, cards = await _call(dict(args))
    finally:
        command_sandbox.GIT_REFUSED_IN.discard(CONV)
    assert cards == [] and plan_mode["entered"] == [] and await _rows() == [], (cards, plan_mode["entered"])
    if outcome == "refused":
        assert plan_mode["ran"] == [] and result["ok"] is False and result["executed"] is False
        assert result["code"] == "plan_mode" and result["error"].startswith("Plan mode"), result
    else:
        [ran] = plan_mode["ran"]
        assert (ran["read_only"], ran["sandbox"], ran["offline"], ran["unwrapped"]) == (True, True, True, False)
        assert result.get("executed") is not False and plan_mode["saved"] == []    # nothing saved for undo either


async def test_an_unreadable_command_runs_read_only_offline_with_no_card(plan_mode, unread):  # noqa: F811
    result, cards = await _call({"command": f"{STAND_IN} one"})
    [ran] = plan_mode["ran"]
    assert cards == [] and plan_mode["entered"] == [] and await _rows() == []
    assert (ran["read_only"], ran["offline"]) == (True, True) and result["offline_reason"] == tp.UNREADABLE
    assert "network: true" not in str(result)            # S2a-3's note offers the network; plan mode doesn't


@pytest.mark.parametrize("off", ["the setting", "seatbelt"])
async def test_with_no_sandbox_plan_mode_runs_no_command(plan_mode, monkeypatch, off):
    if off == "seatbelt":
        monkeypatch.setattr(command_sandbox, "available", lambda: False)
    else:
        async def no():
            return False
        monkeypatch.setattr(command_gate, "_sandbox_enabled", no)
    result, cards = await _call({"command": "ls"})
    assert plan_mode["ran"] == [] and cards == [] and await _rows() == []
    assert result["executed"] is False and result["code"] == "plan_mode" and "sandbox" in result["error"]


async def test_a_forbidden_command_keeps_its_own_refusal(plan_mode):
    result, _ = await _call({"command": "rm -rf /"})
    assert plan_mode["ran"] == [] and result["error"].startswith("Arslan never runs this")


async def test_run_python_is_still_refused_in_plan_mode(plan_mode):
    refused = await permissions.plan_refusal("run_python", {"code": "print(1)"}, CONV)
    assert refused["code"] == "plan_mode" and await permissions.plan_refusal("run_command", {"command": "ls"}, CONV) \
        is None


async def test_ask_every_step_does_not_reach_plan_mode(plan_mode, monkeypatch):
    """The user's decision (B5): a user whose usual mode is "Ask every step" gets commands that run with no card in plan
    mode. `_asks_for_everything` is never read there."""
    async def every():
        raise AssertionError("read in plan mode")
    monkeypatch.setattr(command_gate, "_asks_for_everything", every)
    await _call({"command": "ls"})
    assert plan_mode["ran"][0]["read_only"] is True


# ── R5: whether it ran ──────────────────────────────────────────────────────────────────────────────────────────

async def test_a_write_the_kernel_refused_says_plan_mode_and_counts_as_run(plan_mode):
    """Run 766's lesson: a level-run write starts and fails with EPERM; the model is told plan mode is why. The command
    started, so its result isn't `executed: False` (R5), and a network-looking one still marks the turn."""
    plan_mode["result"] = terminal_exec.explain(
        {"ok": False, "exit_code": 1, "stdout": "", "stderr": "curl: (6) Could not resolve host: example.com\n"
         "touch: out.txt: Operation not permitted", "cwd": "/w", "sandbox": "workspace"},
        cwd=Path("/w"), closed=[], mode="workspace", timed_out=False, command="curl https://example.com > out.txt",
        read_only=True)
    untrusted.track_turn(CONV)
    result, _ = await _call({"command": "curl https://example.com > out.txt"})
    assert plan_mode["ran"] and result["note"].endswith(command_gate.PLAN_RAN_NOTE) and "executed" not in result
    assert untrusted.external_seen()


def _explained(stderr, *, command="x", closed=(), **kw):
    return terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "stderr": stderr, "cwd": "/w",
                                  "sandbox": "workspace"}, cwd=Path("/w"), closed=list(closed), mode="workspace",
                                 timed_out=False, command=command, **kw)


def test_a_failure_with_no_refusal_gets_no_plan_note():
    """Round 1, item 2: `grep` with no match, or any failure whose output shows no refusal, isn't put down to plan
    mode."""
    for stderr in ("", "error: something else", "grep: no such file"):
        assert command_gate.PLAN_RAN_NOTE not in str(_explained(stderr, read_only=True).get("note"))


@pytest.mark.parametrize("stderr", ["curl: (6) Could not resolve host: example.com",
                                    "urllib.error.URLError: <urlopen error [Errno 8] nodename nor servname provided>",
                                    "Error: connect EPERM 127.0.0.1:5432",                   # Node, to loopback
                                    "dial tcp: lookup example.com: no such host"])          # Go
def test_a_network_call_with_no_network_gets_the_plan_note(stderr):
    assert _explained(stderr, read_only=True)["note"] == command_gate.PLAN_RAN_NOTE
    assert "note" not in _explained(stderr)


def test_the_plan_note_is_added_to_every_other_note():
    """Round 1, item 2: a closed folder's note, read_file's and launchctl's stay, with the plan note after them, so
    the model doesn't plan a step that will still fail after Start."""
    from server.services import tool_outputs
    desktop, saved = Path.home() / "Desktop", tool_outputs.outputs_dir() / "a.txt"
    cases = {
        "a closed folder": dict(stderr=f"ls: {desktop}: Operation not permitted", command=f"ls {desktop}",
                                closed=[desktop]),
        "read_file": dict(stderr=f"cat: {saved}: Operation not permitted", command=f"cat {saved}"),
        "launchctl": dict(stderr="/bin/sh: /bin/launchctl: Operation not permitted", command="launchctl list"),
    }
    for name, case in cases.items():
        planned = _explained(**case, read_only=True)["note"]
        assert planned.endswith(f" {command_gate.PLAN_RAN_NOTE}") and "outside_sandbox" not in planned, name
    assert "read_file" in _explained(**cases["read_file"], read_only=True)["note"]
    assert command_gate.LAUNCHCTL_RAN_NOTE in _explained(**cases["launchctl"], read_only=True)["note"]
    assert "Desktop" in _explained(**cases["a closed folder"], read_only=True)["note"]


def test_in_plan_mode_the_sandboxs_note_names_temp_and_offers_no_way_out():
    """The audit's P2 on #1065 and round 2: the sandbox's own note in plan mode says commands write only in the run's
    temp folder, and offers neither leaving the sandbox (outside_sandbox, launchctl's), app_data_once nor git_config."""
    act = _explained("x: Operation not permitted")["note"]
    planned = _explained("x: Operation not permitted", read_only=True)["note"]
    assert "outside_sandbox" in act and "working folder" in act
    assert "outside_sandbox" not in planned and "working folder" not in planned and "temp folder" in planned
    launchctl = _explained("/bin/sh: /bin/launchctl: Operation not permitted", command="launchctl list",
                           read_only=True)["note"]
    assert command_gate.LAUNCHCTL_NOTE not in launchctl and command_gate.LAUNCHCTL_RAN_NOTE in launchctl
    messages = dict(stderr=f"ls: {Path.home()}/Library/Messages: Operation not permitted", command="ls ~/Library/Messages")
    assert "app_data_once" in _explained(**messages)["note"]                         # act mode offers it
    assert "app_data_once" not in _explained(**messages, read_only=True)["note"]


def test_a_time_limit_and_a_success_get_no_plan_note():
    timed = terminal_exec.explain({"ok": False, "exit_code": -9, "stdout": "", "stderr": "", "cwd": "/w",
                                   "sandbox": "workspace", "error": "stopped after 5 s"}, cwd=Path("/w"), closed=[],
                                  mode="workspace", timed_out=True, command="x", read_only=True)
    assert timed.get("note") != command_gate.PLAN_RAN_NOTE      # a time limit keeps its own words
    refused = terminal_exec.explain({"ok": False, "exit_code": -9, "stdout": "", "cwd": "/w", "sandbox": "workspace",
                                     "stderr": "touch: x: Operation not permitted", "error": "stopped after 5 s"},
                                    cwd=Path("/w"), closed=[], mode="workspace", timed_out=True, command="x",
                                    read_only=True)
    assert command_gate.PLAN_RAN_NOTE not in str(refused.get("note"))     # even with a refusal line before it
    ok = {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "cwd": "/w", "sandbox": "workspace"}
    assert "note" not in terminal_exec.explain(ok, cwd=Path("/w"), closed=[], mode="workspace", timed_out=False,
                                               command="x", read_only=True)


# ── the executor reads the mode again as the command starts ─────────────────────────────────────────────────────

class _Turn:
    tool_timeout_s, conversation_id, caller, turn_adapter, host_check = 30, CONV, None, None, None


@pytest.mark.parametrize("plan", [
    command_gate.CommandPlan(command="ls", sandbox_on=True, confined=True),
    command_gate.CommandPlan(command="ls", sandbox_on=True, run_outside=True, unwrapped=True),
], ids=["in the sandbox", "let out by a card"])
async def test_a_command_the_gate_passed_before_plan_mode_runs_read_only(plan_mode, plan):
    """The gate saw another mode; the conversation is in plan mode when the command starts (ASK1-b's SANDBOX_ONLY
    pattern): it runs read-only, offline and in the sandbox, whatever the gate let it do."""
    await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan, None,
                                    _Turn())
    [ran] = plan_mode["ran"]
    assert (ran["read_only"], ran["sandbox"], ran["offline"], ran["unwrapped"]) == (True, True, True, False)
    assert plan_mode["saved"] == []


async def test_after_plan_mode_the_same_plan_runs_as_the_gate_settled(plan_mode, monkeypatch):
    async def chosen(_conversation_id):
        return "ask_risky"
    monkeypatch.setattr(permissions, "_chosen", chosen)
    plan = command_gate.CommandPlan(command="ls", sandbox_on=True, confined=True)
    await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan, None,
                                    _Turn())
    [ran] = plan_mode["ran"]
    assert (ran["read_only"], ran["offline"]) == (False, False) and plan_mode["saved"]


async def test_a_read_only_plan_stays_read_only_whatever_the_mode_is_now(plan_mode, monkeypatch):
    async def chosen(_conversation_id):
        return "full_access"
    monkeypatch.setattr(permissions, "_chosen", chosen)
    plan = command_gate.CommandPlan(command="ls", sandbox_on=True, confined=True, read_only=True,
                                    network={"offline": True})
    await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan, None,
                                    _Turn())
    assert plan_mode["ran"][0]["read_only"] is True


async def test_a_plan_settled_in_plan_mode_runs_read_only_after_a_switch_out(plan_mode, monkeypatch):
    """Round 1, item 4: plan mode at the gate, another mode by the time the executor starts. The gate's own plan
    (`CommandPlan.read_only`) is what keeps it read-only: the executor's re-read alone would let it write."""
    async def in_plan(_conversation_id):
        return terminal_exec.CONVERSATION.get() is None      # the gate and plan_refusal: plan; the executor: not
    monkeypatch.setattr(permissions, "in_plan_mode", in_plan)
    await _call({"command": "ls"})
    [ran] = plan_mode["ran"]
    assert (ran["read_only"], ran["offline"]) == (True, True)


@pytest.mark.parametrize("sandbox", [True, False])
async def test_terminal_exec_run_passes_read_only_to_the_wrapper(monkeypatch, tmp_path, sandbox):
    """Round 1, item 4: `run` hands `read_only` to the sandbox's wrapper (and only in the sandbox)."""
    seen = []

    def wrapper(*_a, **kw):
        seen.append(kw.get("read_only"))
        return None                                           # no seatbelt: an offline run then doesn't start
    monkeypatch.setattr(command_sandbox, "wrapper", wrapper)
    monkeypatch.setattr(command_sandbox, "outside_wrapper", lambda **kw: None)
    monkeypatch.setattr(command_sandbox, "available", lambda: False)     # no seatbelt probe, nor git's view
    for flag in (True, False):
        await terminal_exec.run("true", cwd=tmp_path, offline=True, sandbox=sandbox, read_only=flag)
    assert seen == ([True, False] if sandbox else [])


@pytest.mark.parametrize("mode, read_only", [("plan", True), ("ask_risky", False)])
async def test_a_read_only_run_uses_no_outside_grant(plan_mode, monkeypatch, mode, read_only):
    """Round 1, item 5: the gate let the command out under this conversation's stored grant; in plan mode when the
    executor starts, it runs read-only in the sandbox, so no grant row is written and it isn't `ran_outside_sandbox`.
    In another mode the grant is used, as today (the control)."""
    async def chosen(_conversation_id):
        return mode
    monkeypatch.setattr(permissions, "_chosen", chosen)
    grant, noted = object(), []

    async def found(*_a, **_kw):
        return grant

    async def note(*a, **kw):
        noted.append(a)
    monkeypatch.setattr(command_gate, "_outside_grant", found)
    monkeypatch.setattr(permissions, "note_standing", note)
    plan = command_gate.CommandPlan(command="ls", sandbox_on=True, confined=True, run_outside=True, by_grant=True)
    result = await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan,
                                             None, _Turn())
    [ran] = plan_mode["ran"]
    assert ran["read_only"] is read_only and ran["sandbox"] is read_only
    assert (bool(noted), bool(result.get("ran_outside_sandbox"))) == (not read_only, not read_only)
    assert "grant_note" not in result and "read_only" not in result


async def test_with_the_sandbox_gone_a_plan_mode_refusal_uses_no_outside_grant(plan_mode, monkeypatch):
    """Round 2 (audit): the executor's refusal is marked read-only, so a grant the gate let it out under writes no
    ledger row and it isn't `ran_outside_sandbox`, though it never started."""
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    noted = []

    async def found(*_a, **_kw):
        return object()

    async def note(*a, **kw):
        noted.append(a)
    monkeypatch.setattr(command_gate, "_outside_grant", found)
    monkeypatch.setattr(permissions, "note_standing", note)
    plan = command_gate.CommandPlan(command="ls", sandbox_on=True, run_outside=True, by_grant=True)
    result = await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan,
                                             None, _Turn())
    assert result["code"] == "plan_mode" and noted == [] and "ran_outside_sandbox" not in result
    assert "read_only" not in result and "grant_note" not in result


async def test_a_plan_mode_run_gets_no_git_config_lift(plan_mode, monkeypatch):
    """Round 2: under the git_config grant the gate settled in act mode, a run that starts in plan mode is not
    lifted (`executors.RunCommand`)."""
    token = terminal_exec.GIT_CONFIG.set(True)
    try:
        await executors.RunCommandExecutor().execute({"command": "ls"})
    finally:
        terminal_exec.GIT_CONFIG.reset(token)
    [control] = plan_mode["ran"]                          # no conversation: the mode isn't read, and it is lifted
    assert (control["read_only"], control["git_config"]) == (False, True)
    plan_mode["ran"].clear()
    token, whose = terminal_exec.GIT_CONFIG.set(True), terminal_exec.CONVERSATION.set(CONV)
    try:
        await executors.RunCommandExecutor().execute({"command": "ls"})
    finally:
        terminal_exec.CONVERSATION.reset(whose)
        terminal_exec.GIT_CONFIG.reset(token)
    [ran] = plan_mode["ran"]
    assert (ran["read_only"], ran["git_config"]) == (True, False)


def test_a_plan_mode_run_doesnt_mark_the_next_git_commit(monkeypatch):
    """Round 2: git's refusal lines in plan mode leave no HR-2b mark (nothing changed); in act mode they do."""
    from server.services import tool_outputs
    monkeypatch.setattr(command_sandbox, "git_refused_paths", lambda *a, **kw: [Path("/w/.git/config")])
    monkeypatch.setattr(command_sandbox, "git_setup_failed", lambda *a, **kw: False)
    token = tool_outputs.conversation.set("conv-b5-git")
    try:
        for read_only, marked in ((True, False), (False, True)):
            command_sandbox.GIT_REFUSED_IN.discard("conv-b5-git")
            _explained("error: could not lock config file .git/config: Operation not permitted", read_only=read_only)
            assert ("conv-b5-git" in command_sandbox.GIT_REFUSED_IN) is marked
    finally:
        command_sandbox.GIT_REFUSED_IN.discard("conv-b5-git")
        tool_outputs.conversation.reset(token)


def test_in_plan_mode_git_is_not_offered_the_git_config_grant(monkeypatch):
    """Round 2: git refused on the repository's config only gets HR-1b's offer in act mode, not in plan mode (which
    refuses `git_config: true`)."""
    monkeypatch.setattr(command_sandbox, "git_refused_paths", lambda *a, **kw: [Path("/w/.git/config")])
    monkeypatch.setattr(command_sandbox, "git_setup_failed", lambda *a, **kw: False)
    monkeypatch.setattr(command_sandbox, "git_config_only", lambda *a, **kw: True)
    stderr = "error: could not lock config file .git/config: Operation not permitted"
    try:
        assert command_sandbox.GIT_CONFIG_HINT in _explained(stderr)["note"]
        assert "put back after" not in _explained(stderr)["note"]      # #1267 review 5: nothing is put back now
        assert "nothing is put back" in command_sandbox.GIT_CONFIG_HINT
        assert command_sandbox.GIT_CONFIG_HINT not in _explained(stderr, read_only=True)["note"]
    finally:
        command_sandbox.GIT_REFUSED_IN.discard("")          # the act-mode call's mark (no conversation)


async def test_in_plan_mode_with_the_sandbox_gone_since_the_gate_nothing_runs(plan_mode, monkeypatch):
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    plan = command_gate.CommandPlan(command="ls", sandbox_on=True, confined=True, read_only=True)
    result = await tool_execute.run_executor("run_command", {"command": "ls"}, executors.RunCommandExecutor(), plan,
                                             None, _Turn())
    assert plan_mode["ran"] == [] and result["executed"] is False and result["code"] == "plan_mode"
    assert await _rows() == []                                # not listed, as a fire's would be


# ── the kernel (macOS with seatbelt only): the text reader bypassed ─────────────────────────────────────────────

SEATBELT = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists()
macos = pytest.mark.skipif(sys.platform != "darwin" or not SEATBELT, reason="macOS with seatbelt only")
DOMAIN, SERVICE = "zz.arslan.b5.probe", "zz-arslan-b5-probe"     # test-only names, never written when the kernel holds


def _sandboxed(profile: str, command: str, cwd: Path, temp: Path, *, env: dict | None = None,
               ) -> subprocess.CompletedProcess:
    path = temp.parent / "profile.sb"          # outside the run's temp: the command can't rewrite it
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), "/bin/sh", "-c", command], cwd=cwd,
                          env={**(env or os.environ), "TMPDIR": str(temp)}, capture_output=True, text=True,
                          timeout=30)


def _state(*folders: Path) -> dict:
    """Every entry under `folders`: content, mode, xattrs, link count and mtime (the audit's property)."""
    seen = {}
    for folder in folders:
        for path in sorted([folder, *folder.rglob("*")]):
            info = path.lstat()
            xattrs = subprocess.run(["/usr/bin/xattr", "-l", str(path)], capture_output=True, text=True).stdout
            body = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
            seen[str(path)] = (body, info.st_mode, xattrs, info.st_nlink, info.st_mtime_ns)
    return seen


@pytest.fixture
def kernel(roots):
    """The roots with a file in each, a dotfile in the scratch HOME, and a git repository in the work folder."""
    for name in ("ws", "allowed", "cache"):
        (roots[name] / "f.txt").write_text("original")
    (roots["home"] / ".zshrc").write_text("original")
    # No background maintenance in this repository: git's auto-maintenance, started by a commit, writes and removes
    # `.git/objects/maintenance.lock` while `_state` walks the folder (CI: FileNotFoundError between listing and lstat).
    subprocess.run("git init -q && git config maintenance.auto false && git config gc.auto 0 && "
                   "git -c user.email=zz@example.com -c user.name=zz commit -q --allow-empty -m zz",
                   shell=True, cwd=roots["ws"], check=True, capture_output=True)
    return roots


def _held(kernel) -> list[Path]:
    """What the read-only profile drops from the writable roots, and home's dotfiles."""
    return [kernel["ws"], kernel["allowed"], kernel["cache"], kernel["home"] / ".zshrc"]


#: Writes into the dropped roots, and writes that reach a file without naming its path (the audit's step 1 list).
WRITES = {
    "a redirect": "printf X > {ws}/f.txt", "append": "printf X >> {allowed}/f.txt", "the cache": "printf X > {cache}/f.txt",
    "a dotfile": "printf X >> {home}/.zshrc", "a new file": "touch {ws}/new", "mkdir": "mkdir {ws}/d",
    "rm": "rm -f {ws}/f.txt", "chmod": "chmod 000 {ws}/f.txt", "an xattr": "xattr -w zz.b5 1 {ws}/f.txt",
    "touch -m": "touch -m {ws}/f.txt", "cp over": "cp {temp}/x {ws}/f.txt", "sed -i": "sed -i '' s/o/X/ {ws}/f.txt",
    "python": "python3 -c \"open('{ws}/f.txt','a').write('X')\"",
    "git commit": "git -c user.email=zz@example.com -c user.name=zz commit -q --allow-empty -m X",
    "git checkout -b": "git checkout -q -b zz",
    "a hard link from temp": "ln {ws}/f.txt {temp}/hl && printf X >> {temp}/hl",
    "a symlink in temp": "ln -s {ws}/f.txt {temp}/sl && printf X >> {temp}/sl",
    "a held descriptor": "exec 3< {ws}/f.txt; printf X > /dev/fd/3",
    "a rename into temp": "mv {ws}/f.txt {temp}/moved",
}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("write", list(WRITES))
def test_no_write_reaches_outside_the_runs_temp_folder(kernel, write):
    before = _state(*_held(kernel)[:3]) | {"home": (kernel["home"] / ".zshrc").read_bytes()}
    (kernel["temp"] / "x").write_text("x")
    command = WRITES[write].format(**{k: str(v) for k, v in kernel.items()})
    _sandboxed(_profile(kernel, read_only=True), command, kernel["ws"], kernel["temp"])
    after = _state(*_held(kernel)[:3]) | {"home": (kernel["home"] / ".zshrc").read_bytes()}
    assert after == before


@pytest.mark.macos
@macos
def test_control_the_runs_temp_folder_is_written_and_today_the_work_folder_is(kernel):
    profile = _profile(kernel, read_only=True)
    assert _sandboxed(profile, f"printf X > {kernel['temp']}/t", kernel["ws"], kernel["temp"]).returncode == 0
    today = _profile(kernel, read_only=False)
    assert _sandboxed(today, f"printf X > {kernel['ws']}/f.txt", kernel["ws"], kernel["temp"]).returncode == 0
    assert (kernel["ws"] / "f.txt").read_text() == "X"


#: Reads that work read-only: a git repository, a search, Python.
READS = {"ls": "ls -la", "cat": "cat f.txt", "grep": "grep -rn original .", "find": "find . -name '*.txt'",
         "git status": "git status --short", "git log": "git log --oneline", "python3 -c": "python3 -c 'print(1)'"}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("read", list(READS))
def test_reads_run_read_only(kernel, read):
    before = _state(*_held(kernel)[:3])
    result = _sandboxed(_profile(kernel, read_only=True), READS[read], kernel["ws"], kernel["temp"])
    assert result.returncode == 0, result.stderr
    assert _state(*_held(kernel)[:3]) == before


#: The suite pins HOME to a throwaway folder (tests/real_data_dir_guard.py); the preferences and keychain cases run
#: with the user's own, where the login keychain is, so a refusal is the kernel's and not a missing keychain.
USER = {**os.environ, "HOME": pwd.getpwuid(os.getuid()).pw_dir}


@pytest.mark.macos
@macos
def test_no_other_terminal_is_read_or_written(kernel):
    """Round 1, item 3: a terminal the test opens (a pty pair of its own) is neither written into (an escape sequence
    could set a terminal's clipboard or post a notification) nor read. The base with its ptys
    open (before v0.1.66) reaches it (the control)."""
    master, slave = os.openpty()
    name = os.ttyname(slave)
    try:
        for command in (f"printf zz-arslan-b5 > {name}", f"head -c 1 < {name}"):
            result = _sandboxed(_profile(kernel, read_only=True), command, kernel["ws"], kernel["temp"])
            assert result.returncode != 0, command
        os.set_blocking(master, False)
        with pytest.raises(BlockingIOError):
            os.read(master, 64)                               # nothing reached the terminal
        before = _sandboxed(_with_terminals(kernel), f"printf zz > {name}", kernel["ws"], kernel["temp"])
        assert before.returncode == 0 and os.read(master, 64)
    finally:
        os.close(master)
        os.close(slave)


def _with_terminals(kernel) -> str:
    """The commands profile on the base with its ptys open, as before v0.1.66: the control."""
    from server.services import sandbox_profile
    real = sandbox_profile.default_deny_profile
    try:
        command_sandbox.default_deny_profile = lambda *a, **kw: real(*a, **{**kw, "terminals": True})
        return _profile(kernel, read_only=False)
    finally:
        command_sandbox.default_deny_profile = real


def _defaults_domain() -> bool:
    return subprocess.run(["/usr/bin/defaults", "read", DOMAIN], capture_output=True, env=USER).returncode == 0


def _keychain_item() -> bool:
    return subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE], capture_output=True,
                          env=USER).returncode == 0


@pytest.fixture
def real_home(tmp_path):
    """The daemon cases: the work folder and temp are the test's own; their commands run with the user's HOME."""
    folders = {name: (tmp_path / name).resolve() for name in ("ws", "temp", "cache")}
    for folder in folders.values():
        folder.mkdir()
    return folders


def _real_profile(folders) -> str:
    return command_sandbox.commands_profile(folders["ws"], temp=folders["temp"], cache=folders["cache"],
                                           offline=True, bound_ports=[], read_only=True)


@pytest.mark.macos
@macos
def test_no_write_through_a_macos_service(real_home):
    """A preferences write (cfprefsd), a keychain write (securityd), a signal to a process outside the sandbox and
    the clipboard: none changes. Each target is the test's own; nothing is cleaned up unless a write got through."""
    assert not _defaults_domain() and not _keychain_item()
    child = subprocess.Popen(["/bin/sleep", "60"])
    clipboard = subprocess.run(["/usr/bin/pbpaste"], capture_output=True).stdout
    profile = _real_profile(real_home)
    try:
        for command in (f"defaults write {DOMAIN} k v", f"security add-generic-password -s {SERVICE} -a zz -w zz",
                        f"kill {child.pid}", "printf zz-arslan-b5 | pbcopy"):
            _sandboxed(profile, command, real_home["ws"], real_home["temp"], env=USER)
        changed = {"defaults": _defaults_domain(), "keychain": _keychain_item(), "kill": child.poll() is not None,
                   "clipboard": subprocess.run(["/usr/bin/pbpaste"], capture_output=True).stdout != clipboard}
    finally:
        if _defaults_domain():
            subprocess.run(["/usr/bin/defaults", "delete", DOMAIN], capture_output=True, env=USER)
        if _keychain_item():
            subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE], capture_output=True,
                           env=USER)
        if subprocess.run(["/usr/bin/pbpaste"], capture_output=True).stdout != clipboard:
            subprocess.run(["/usr/bin/pbcopy"], input=clipboard)
        child.kill()
        child.wait()
    assert changed == {"defaults": False, "keychain": False, "kill": False, "clipboard": False}


@pytest.mark.macos
@macos
def test_no_connection_to_loopback_or_a_unix_socket(real_home):
    """Offline is `deny network*`, which the audit chose for this: a local database, dev server or API is reached
    through loopback or a unix socket, and either could write for the command. Each listener is the test's own."""
    tcp = socket.socket()
    tcp.bind(("127.0.0.1", 0))
    tcp.listen(1)
    tcp.settimeout(3)
    short = Path(tempfile.mkdtemp(prefix="b5", dir="/tmp"))     # a unix socket's path is at most 104 bytes
    path = short / "b5.sock"
    unix = socket.socket(socket.AF_UNIX)
    unix.bind(str(path))
    unix.listen(1)
    unix.settimeout(3)
    accepted = []

    def accept(listener):
        try:
            accepted.append(listener.accept())
        except OSError:
            pass
    try:
        for listener, target in ((tcp, f"('127.0.0.1', {tcp.getsockname()[1]})"), (unix, repr(str(path)))):
            family = "AF_INET" if listener is tcp else "AF_UNIX"
            waiting = threading.Thread(target=accept, args=(listener,))
            waiting.start()
            _sandboxed(_real_profile(real_home), f"python3 -c \"import socket; s = socket.socket(socket.{family}); "
                       f"s.connect({target}); s.send(b'x')\"", real_home["ws"], real_home["temp"])
            waiting.join()
        assert accepted == []
    finally:
        tcp.close()
        unix.close()
        shutil.rmtree(short, ignore_errors=True)
