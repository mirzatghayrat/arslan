"""R5 (v0.1.66): a refusal from the command gate says the command never started (`executed: False`).

Every refusal `command_gate.check` answers with comes before the executor (`tool_loop._run_tool` calls the gate first),
so nothing ran. Before R5 most of them didn't say so, and recording one for a command that looks like a network command
marked the turn as having read outside content (`tool_loop._record_tool_result`, S64-0c). The mark only tightens what
comes after, so the error was too strict; R5 loosens it, refusal class by refusal class, and a network command that ran
and failed stays marked."""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate, tool_loop, untrusted
from server.orchestrator.turn_state import ToolTurn
from server.services import card_purpose, command_sandbox, net_policy, permissions, settings_service

NETWORK = "curl -fsS https://example.invalid/data.json -o data.json"


def _turn(answer, cards):
    async def card(*args, **kw):
        cards.append((args, kw))
        return answer
    return ToolTurn(resolve_tools=None, emit=lambda frame: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=None if answer is None else card, conversation_id="c-r5")


@pytest.fixture
def gate(monkeypatch):
    """The gate's lookups as on a Mac where the sandbox can start, with no grant and no folder; nobody-to-ask
    refusals answer with their text, and no store is written."""
    async def yes():
        return True

    async def nothing(*_args, **_kw):
        return None

    async def unattended(error, _request, _conversation_id):
        return error or "refused and listed"

    async def english():
        return "en"
    monkeypatch.setattr(command_gate, "run_folder", nothing)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    monkeypatch.setattr(command_gate, "_outside_grant", nothing)
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", yes)
    monkeypatch.setattr(command_gate, "_unattended", unattended)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(net_policy, "judging", yes)
    monkeypatch.setattr(card_purpose, "language", english)
    permissions.LAST_DECISION.set(None)
    return monkeypatch


def _ask_every_step(monkeypatch, on: bool = True):
    async def asks():
        return on
    monkeypatch.setattr(command_gate, "_asks_for_everything", asks)


def _recorded_marks(result: dict, command: str = NETWORK) -> bool:
    """Record `result` as a clean turn records run_command's result; whether the turn now counts as having read
    outside content."""
    seen = untrusted.track_turn(None)
    try:
        tool_loop._record_tool_result("run_command", {"command": command}, dict(result), lambda e: None, [], "", [])
        return untrusted.external_seen()
    finally:
        untrusted.end_turn(seen)


def test_the_command_looks_like_a_network_one():
    """The premise: without `executed: False` this command's failure is counted as having reached the outside."""
    assert untrusted.counts_as_external("run_command", {"command": NETWORK})
    assert _recorded_marks({"ok": False, "error": "a refusal that doesn't say it never ran"}) is True


# ── each refusal class, through the real stages ──────────────────────────────────────────────────────────────

NEVER_RUNS = [
    pytest.param(f"{NETWORK} ; rm -rf /", "Arslan never runs this", id="forbidden"),
    pytest.param(f"X=$(cat <<EOF\nhi\nEOF\n) ; {NETWORK}", "A here-document inside $( )", id="here-document"),
    pytest.param(f"osascript -l JavaScript -e x ; {NETWORK}", "JXA (osascript -l JavaScript)", id="JXA"),
]


@pytest.mark.parametrize("command,says", NEVER_RUNS)
async def test_a_refusal_before_any_card_says_nothing_ran(gate, command, says):
    cards = []
    result = await command_gate.check("run_command", {"command": command}, _turn(True, cards))
    assert result["error"].startswith(says) and result["executed"] is False and cards == []
    assert _recorded_marks(result, command) is False


async def test_a_sub_sessions_command_asked_to_leave_the_sandbox_says_nothing_ran(gate):
    gate.setattr(settings_service, "run_sub_folder", lambda: ("child",))
    result = await command_gate.check("run_command", {"command": NETWORK, "outside_sandbox": True}, _turn(True, []))
    assert "a sub-session's commands run only in the sandbox" in result["error"] and result["executed"] is False
    assert _recorded_marks(result) is False


@pytest.mark.parametrize("answer,why,says", [
    pytest.param(None, "it needs the keychain", "running a command outside the sandbox needs the user's click",
                 id="nobody-to-ask"),
    pytest.param(True, "", "outside_sandbox needs a why", id="no-why"),
    pytest.param(False, "it needs the keychain", "user declined running this command outside the sandbox",
                 id="declined"),
])
async def test_the_outside_cards_refusals_say_nothing_ran(gate, answer, why, says):
    _ask_every_step(gate, False)
    args = {"command": NETWORK, "outside_sandbox": True, "why": why}
    result = await command_gate.check("run_command", args, _turn(answer, []))
    assert result["error"].startswith(says) and result["executed"] is False, result
    assert _recorded_marks(result) is False


@pytest.mark.parametrize("answer,says", [
    pytest.param(None, "run_command requires user confirmation", id="nobody-to-ask"),
    pytest.param(False, "user declined this command", id="declined"),
])
async def test_the_commands_own_cards_refusals_say_nothing_ran(gate, answer, says):
    _ask_every_step(gate)
    cards = []
    result = await command_gate.check("run_command", {"command": NETWORK}, _turn(answer, cards))
    assert result["error"].startswith(says) and result["executed"] is False, result
    assert len(cards) == (0 if answer is None else 1)
    assert _recorded_marks(result) is False


async def test_a_write_into_a_file_that_runs_later_with_no_click_says_nothing_ran(gate):
    """HR-3 part 1's refusal said it already; it still does."""
    result = command_gate._run_later_refused(("~/.zshrc",))
    assert result["executed"] is False and _recorded_marks(result) is False


async def test_a_run_with_nobody_to_ask_that_runs_no_commands_says_nothing_ran(gate):
    """The tool loop's answer before any gate (`refuses_commands`), written in command_gate."""
    result = await command_gate._scheduled_command_refused({"command": NETWORK}, "c-r5")
    assert result["error"] == "this run runs no commands" and result["executed"] is False
    assert _recorded_marks(result) is False


# ── the stages after the card: whatever a stage's refusal leaves out, `check` says it ──────────────────────────

async def _refused(*_args, **_kw):
    return {"ok": False, "error": "a stage's refusal"}


async def _passes(*_args, **_kw):
    return None


@pytest.mark.parametrize("stage,value", [
    pytest.param("_git_config", _refused, id="git_config"),
    pytest.param("_git_include", _refused, id="git_include"),
    pytest.param("_git_refused_card", _refused, id="git_refused"),
    pytest.param("_app_data", _refused, id="app_data"),
])
async def test_every_later_stages_refusal_says_nothing_ran(gate, stage, value):
    gate.setattr(command_gate, "_card", _passes)
    gate.setattr(command_gate, stage, value)
    result = await command_gate.check("run_command", {"command": NETWORK}, _turn(True, []))
    assert result == {"ok": False, "error": "a stage's refusal", "executed": False}
    assert _recorded_marks(result) is False


async def test_the_network_cards_refusal_says_nothing_ran(gate):
    async def no(*_args, **_kw):
        return {"refused": "the user did not allow this command to use the network"}
    gate.setattr(command_gate, "_card", _passes)
    gate.setattr(command_gate, "_network_after_outside_content", no)
    result = await command_gate.check("run_command", {"command": NETWORK}, _turn(True, []))
    assert result["error"].startswith("the user did not allow") and result["executed"] is False
    assert _recorded_marks(result) is False


# ── what still marks ───────────────────────────────────────────────────────────────────────────────────────────

async def test_a_command_the_gate_lets_through_is_a_plan_not_a_refusal(gate):
    """`check`'s plan carries no `executed`; the executor's result is what is recorded then."""
    gate.setattr(command_gate, "_card", _passes)
    gate.setattr(command_gate, "_network", _passes)
    plan = await command_gate.check("run_command", {"command": NETWORK}, _turn(True, []))
    assert isinstance(plan, command_gate.CommandPlan) and plan.command == NETWORK


@pytest.mark.parametrize("result", [
    pytest.param({"ok": False, "exit_code": 6, "stdout": "", "stderr": "curl: (6) Could not resolve host",
                  "sandbox": "workspace"}, id="exit-code"),
    pytest.param({"ok": False, "exit_code": 22, "stdout": "", "stderr": "curl: (22) The requested URL returned "
                  "error: 403", "sandbox": "outside"}, id="http-error"),
    pytest.param({"ok": False, "exit_code": None, "stdout": "partial", "stderr": "", "error": "stopped: time limit",
                  "sandbox": "workspace"}, id="stopped"),
])
def test_a_network_command_that_ran_and_failed_is_still_marked(result):
    """The recorder's half of the plan's test: a network command that started and failed may have read what a site
    sent back. The tool loop's half is `test_..._through_the_tool_loop` below."""
    assert "executed" not in result and _recorded_marks(result) is True


def test_a_refusal_never_unmarks_a_turn_that_read_outside_content():
    seen = untrusted.track_turn(None)
    try:
        untrusted.mark_external()
        tool_loop._record_tool_result("run_command", {"command": NETWORK},
                                      {"ok": False, "executed": False, "error": "user declined this command"},
                                      lambda e: None, [], "", [])
        assert untrusted.external_seen() is True
    finally:
        untrusted.end_turn(seen)


class _RanAndFailed:
    """A stand-in executor whose network command started and failed, as terminal_exec reports one."""
    key = "run_command"

    def __init__(self):
        self.ran = 0

    async def execute(self, args):
        self.ran += 1
        return {"ok": False, "exit_code": 6, "stdout": "", "stderr": "curl: (6) Could not resolve host",
                "sandbox": "workspace"}


async def test_a_network_command_that_ran_and_failed_marks_the_turn_through_the_tool_loop(execution_db, monkeypatch):
    """#1043 review F3: through `tool_loop._run_tool`, as a turn runs it, with the executor answering exit 6. The turn is
    marked, so a rule that called every failed command "never ran" anywhere on this path would fail here (the review's
    mutation M2). The real gate lets the command through: the sandbox is on and can start, no "ask every step", and
    its card (if it asks) is answered yes. `check` itself is never patched: the tool holds it (test_tool_registry)."""
    async def yes():
        return True

    async def no():
        return False

    async def resolve():
        return [{"key": "run_command", "description": "run"}]

    async def card(*_args, **_kw):
        return True
    executor = _RanAndFailed()
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", executor)
    seen = untrusted.track_turn(None)
    try:
        result = await tool_loop._run_tool(
            "run_command", {"command": NETWORK}, "{}",
            ToolTurn(resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
                     confirm_command=card, conversation_id="c-r5"))
        marked = untrusted.external_seen()
    finally:
        untrusted.end_turn(seen)
    assert executor.ran == 1 and result.get("exit_code") == 6 and result.get("executed") is not False
    assert marked is True
