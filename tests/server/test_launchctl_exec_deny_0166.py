"""v0.1.66, the launchd gap: launchd changes its own state for a sandboxed caller (`launchctl disable`/`enable` succeeded
from the commands profile on macOS 27.2.1), and no file rule sees its disabled-services database. So the commands profile,
and the outside floor where it holds the run-later files, never start the system's launchctl (`command_sandbox.LAUNCHCTL`);
launchctl reads the same inside the sandbox as outside it, so every verb off the read list asks; and a launchctl verb that
acts, about to run in the sandbox, is refused before any card and told to ask to leave it.

The kernel tests change launchd's state for one fixed throwaway label, `zz.arslan.probe.s1`, and put it back as it was:
they leave that one entry in launchd's disabled-services database on any Mac that runs the suite (launchctl can't delete
an entry). Never another label, and never a real agent."""
from __future__ import annotations

import glob
import os
import subprocess
import sys
from pathlib import Path

import pytest

from server.orchestrator import command_gate, tool_loop, untrusted
from server.orchestrator.turn_state import ToolTurn
from server.services import card_purpose, command_sandbox, permissions, settings_service, terminal_exec
from server.services import terminal_policy as tp

DENY = '(deny process-exec (literal "/bin/launchctl") (regex #"/[Ll][Aa][Uu][Nn][Cc][Hh][Cc][Tt][Ll]$"))'


# ── the profiles ────────────────────────────────────────────────────────────────────────────────────────────────

def _commands_profile(folder: Path) -> str:
    return command_sandbox.commands_profile(folder, temp=folder, cache=folder, offline=True, bound_ports=[])


def test_the_commands_profile_never_starts_launchctl(tmp_path):
    """Read from the profile's text: no seatbelt needed, so it runs in every CI job. The deny comes after the base's
    `process-exec` allow, so it wins. It names the system's launchctl and every other executable named launchctl
    (Xcode's simulator runtimes ship their own, #1052 review)."""
    text = _commands_profile(tmp_path)
    assert DENY in text
    assert text.index(DENY) > text.rindex("(allow process-exec")      # after the last allow, not just the first


def test_the_outside_floor_holds_it_only_where_it_holds_the_run_later_files(tmp_path):
    """A launchd override changes what runs later, as a LaunchAgent file does: the floor for a run under a stored grant
    with no click (`run_later_in`) never starts launchctl. With the user's click the floor is unchanged."""
    assert DENY in command_sandbox.minimal_profile(run_later_in=tmp_path)
    assert DENY not in command_sandbox.minimal_profile()


def test_the_outside_floor_holds_it_for_a_yes_that_wasnt_a_click(tmp_path):
    """The user's decision (2026-12-01): Full access's yes with no click gets the deny too, without the run-later
    hold, which stays the stored grant's alone."""
    text = command_sandbox.minimal_profile(no_launchctl=True)
    assert DENY in text and "LaunchAgents" not in text
    assert text.count(DENY) == command_sandbox.minimal_profile(run_later_in=tmp_path, no_launchctl=True).count(DENY) == 1


# ── the reading ─────────────────────────────────────────────────────────────────────────────────────────────────

ACTS = ["disable", "enable", "unload", "load", "bootout", "bootstrap", "remove", "kickstart", "kill", "stop", "start",
        "submit", "setenv", "unsetenv", "asuser", "config", "limit 1", "reboot", "userswitch", "bsexec", "attach",
        "debug", "examine", "bootshell", "zz-a-verb-a-later-macos-adds"]
READS = ["list", "print", "print-disabled", "getenv", "blame", "managername", "version", "help"]


@pytest.mark.parametrize("verb", [*ACTS, *READS])
@pytest.mark.parametrize("program", ["launchctl", "/bin/launchctl", "LaunchCtl"])
def test_launchctl_reads_the_same_inside_the_sandbox_as_outside_it(program, verb):
    command = f"{program} {verb} gui/501/zz.example" if verb not in ("version", "help") else f"{program} {verb}"
    assert tp.assess(command) == tp.assess(command, outside=True)
    assert tp.ask_rules(command) == tp.ask_rules(command, outside=True)


@pytest.mark.parametrize("verb", ACTS)
def test_every_verb_off_the_read_list_asks_and_acts(verb):
    command = f"launchctl {verb} gui/501/zz.example"
    assert tp.assess(command).level == "ask" and tp.launchctl_acts(command)


@pytest.mark.parametrize("verb", READS)
def test_a_read_verb_runs(verb):
    command = f"launchctl {verb}"
    assert tp.assess(command) == tp.Assessment("run") and not tp.launchctl_acts(command)
    assert tp.runs_launchctl(command)


@pytest.mark.parametrize("command", ["open notes.txt", "at now", "shortcuts view zz", "echo launchctl disable zz",
                                     "git status"])
def test_no_other_program_changes_its_reading_inside(command):
    """Only launchctl reads `outside-reach` inside the sandbox; the other programs it names still run there, as on main
    (their services are the profile's to refuse), and launchctl as an argument isn't a command."""
    assert tp.assess(command) == tp.Assessment("run") and not tp.runs_launchctl(command)


# ── the gate ────────────────────────────────────────────────────────────────────────────────────────────────────

def _turn(cards):
    async def card(*args, **kw):
        cards.append(kw)
        return True
    return ToolTurn(resolve_tools=None, emit=lambda frame: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=card, conversation_id="c-lctl")


@pytest.fixture
def gate(monkeypatch):
    """As on a Mac where the sandbox can start; no grant, no folder."""
    async def yes():
        return True

    async def no():
        return False

    async def nothing(*_args, **_kw):
        return None

    async def english():
        return "en"
    monkeypatch.setattr(command_gate, "run_folder", nothing)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    monkeypatch.setattr(command_gate, "_outside_grant", nothing)
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(card_purpose, "language", english)
    permissions.LAST_DECISION.set(None)
    return monkeypatch


@pytest.mark.parametrize("command", ["launchctl bootout gui/501/ai.arslan.helper",   # first: an agent Arslan may add
                                     "launchctl disable gui/501/zz.example", "launchctl unload -w x.plist",
                                     "launchctl bootout gui/501/zz.example", "ls && launchctl remove zz.example"])
async def test_an_acting_verb_in_the_sandbox_goes_straight_to_the_card_that_leaves_it(gate, command):
    """S1-R1 replaced #1052's refusal before any card with routing; the outcome is the same: it runs only outside, after
    that card, with no reason of the model's on it, and launchctl starts there only on the user's own click (this stub's
    yes isn't one, so the floor still holds it: `holds_launchctl`)."""
    cards = []
    plan = await command_gate.check("run_command", {"command": command, "why": "stand-in reason"}, _turn(cards))
    assert isinstance(plan, command_gate.CommandPlan) and plan.run_outside and plan.holds_launchctl
    assert [kw.get("sandbox") for kw in cards] == ["outside"] and not cards[0].get("why")


@pytest.mark.parametrize("command", ["launchctl disable gui/501/zz.example", "ls && launchctl remove zz.example"])
async def test_with_nobody_to_click_or_in_a_sub_session_it_never_runs(gate, monkeypatch, command):
    import dataclasses
    refused = await command_gate.check("run_command", {"command": command},
                                       dataclasses.replace(_turn([]), confirm_command=None))
    assert refused["executed"] is False and refused["ok"] is False
    assert command_gate.ROUTED_NOTE.split("(")[0] in refused["note"]
    monkeypatch.setattr(settings_service, "run_sub_folder", lambda: ("stand-in",))
    sub = await command_gate.check("run_command", {"command": command}, _turn([]))
    assert sub["executed"] is False and "sub-session" in sub["error"]


def test_full_access_still_asks_for_it():
    """#1052's guarantee under S1-R1: the card it is routed to names its rules, so Full access never answers it."""
    from server.services import permissions as perms
    request = perms.Request(kind="outside", target="*", title="t", detail="launchctl disable gui/501/zz.example",
                            frame={"rules": ["outside-reach"]})
    assert not perms._widened(request, "full_access")


async def test_asked_to_leave_the_sandbox_it_gets_the_outside_card(gate):
    cards = []
    args = {"command": "launchctl disable gui/501/zz.example", "outside_sandbox": True, "why": "the user asked"}
    plan = await command_gate.check("run_command", args, _turn(cards))
    assert isinstance(plan, command_gate.CommandPlan) and plan.run_outside
    assert [kw.get("sandbox") for kw in cards] == ["outside"]


async def test_a_read_verb_is_not_refused_by_the_gate(gate):
    plan = await command_gate.check("run_command", {"command": "launchctl list"}, _turn([]))
    assert isinstance(plan, command_gate.CommandPlan) and not plan.run_outside


# ── the outside floor: only the user's click on its own card lets launchctl start out there ─────────────────────────

class _Exec:
    key = "run_command"

    def __init__(self):
        self.seen: list[tuple[bool, bool, bool]] = []

    async def execute(self, args):
        self.seen.append((terminal_exec.OUTSIDE_SANDBOX.get(), terminal_exec.HOLD_LAUNCHCTL.get(),
                          terminal_exec.HOLD_RUN_LATER.get()))
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "outside"}


async def _out(monkeypatch, args, *, grant, by: str | None):
    """As HR-1's gate test (`test_hr1_run_later._run`): the whole tool loop, the executor stubbed."""
    async def answer(value):
        return value
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_asks_for_everything", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", lambda: answer(False))
    monkeypatch.setattr(command_gate, "_outside_grant", lambda conversation_id, command: answer(grant))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(settings_service, "default_permission_mode", lambda db: answer("full_access"))
    asked: list = []

    async def card(command, argv, **kw):
        asked.append(kw)
        if by is not None:
            permissions.LAST_DECISION.set(permissions.Decision(True, by, "once"))
            from server.services import approvals
            approvals.LAST_OUTCOME.set("approved")
        return by is not None
    ex = _Exec()
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", ex)

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    turn = untrusted.track_turn()
    try:
        await tool_loop._run_tool("run_command", args, "{}", ToolTurn(resolve_tools=resolve, emit=lambda e: None,
                                  tool_timeout_s=5, tool_trace=[], convo=[], confirm_command=card,
                                  conversation_id="c-lctl"))
    finally:
        untrusted.end_turn(turn)
    return ex.seen, asked


OUT = {"command": "make install", "outside_sandbox": True, "why": "the build needs it"}


async def test_full_access_yes_with_no_click_holds_launchctl_outside(execution_db, monkeypatch):
    """Full access answers the outside card itself (`by="mode"`): out, and launchctl held, run-later files not."""
    seen, asked = await _out(monkeypatch, OUT, grant=None, by="mode")
    assert seen == [(True, True, False)] and len(asked) == 1


async def test_the_users_click_lets_launchctl_start_outside(execution_db, monkeypatch):
    seen, asked = await _out(monkeypatch, OUT, grant=None, by="user")
    assert seen == [(True, False, False)] and len(asked) == 1


async def test_a_stored_grant_holds_launchctl_outside_as_before(execution_db, monkeypatch):
    seen, asked = await _out(monkeypatch, {"command": "make install"}, grant=object(), by=None)
    assert seen == [(True, True, True)] and asked == []


async def test_the_executor_and_terminal_exec_pass_the_hold_to_the_outside_floor(tmp_path, monkeypatch):
    """As HR-1's: the tool loop's flag reaches the floor (`outside_wrapper(no_launchctl=...)`); the model can't set it."""
    from server.registry.executors import RunCommandExecutor
    from tests.server.test_workspace_tool_gate import _wire
    ws = tmp_path / "ws"
    ws.mkdir()
    await _wire(tmp_path, monkeypatch, workspace=str(ws))
    floors: list = []

    def floor(**kw):
        floors.append(kw.get("no_launchctl"))
        return ["/usr/bin/env"]
    monkeypatch.setattr(command_sandbox, "outside_wrapper", floor)
    tokens = [terminal_exec.OUTSIDE_SANDBOX.set(True), terminal_exec.HOLD_LAUNCHCTL.set(True)]
    try:          # the flag True, the model's args saying otherwise: the flag wins
        await RunCommandExecutor().execute({"command": "true", "hold_launchctl": False, "no_launchctl": False,
                                            "clicked": True})
    finally:
        terminal_exec.HOLD_LAUNCHCTL.reset(tokens[1])
        terminal_exec.OUTSIDE_SANDBOX.reset(tokens[0])
    token = terminal_exec.OUTSIDE_SANDBOX.set(True)
    try:
        # the flag False, the model's args saying otherwise: the flag wins
        await RunCommandExecutor().execute({"command": "true", "hold_launchctl": True, "no_launchctl": True,
                                            "outside_sandbox": True})
    finally:
        terminal_exec.OUTSIDE_SANDBOX.reset(token)
    assert floors == [True, False]


def test_the_floors_refusal_says_it_needs_the_users_click(tmp_path):
    result = {"ok": False, "exit_code": 2, "stdout": "", "stderr": "make: /bin/launchctl: Operation not permitted",
              "sandbox": "outside", "error": "exit 2"}
    terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="outside", timed_out=False, command="make install",
                          no_launchctl=True)
    assert result["note"] == command_gate.LAUNCHCTL_CLICK_NOTE and "click" in result["note"]
    both = {**result, "note": None, "stderr": "make: /bin/launchctl: Operation not permitted\n"
                                              "cat: /x/y: Operation not permitted"}
    terminal_exec.explain(both, cwd=tmp_path, closed=[], mode="outside", timed_out=False, command="make install",
                          no_launchctl=True)
    assert both["note"].startswith("Even outside the sandbox") and both["note"].endswith(
        command_gate.LAUNCHCTL_CLICK_NOTE)        # #1052 round 2: added to the floor's other note, not in its place
    clicked = {**result, "note": None}
    terminal_exec.explain(clicked, cwd=tmp_path, closed=[], mode="outside", timed_out=False, command="make install")
    assert clicked.get("note") != command_gate.LAUNCHCTL_CLICK_NOTE


# ── the real ladder (`command_confirm` and `permissions.decide`), from #1052 round 2's review probes ───────────────

CONV = "c-lctl-r2"


class _Asker:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.frames = []

    async def __call__(self, frame):
        self.frames.append(frame)
        if not self.answers:
            return {"approved": False, "scope": None, "note": "", "by": None}
        by, scope = self.answers.pop(0)
        return {"approved": by is not None, "scope": scope, "note": "", "by": by}


async def _set_mode(mode):
    from server.db import session as db_session
    from server.db.companion_models import ConversationContext
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(ConversationContext, CONV) or ConversationContext(id=CONV)
        row.permission_mode = mode
        db.add(row)
        await db.commit()


@pytest.fixture
def wired(execution_db, monkeypatch, tmp_path):
    from server.services import permission_store
    permission_store._reset_for_tests()
    permissions._reset_for_tests()

    async def answer(v):
        return v
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(command_gate, "_sandbox_enabled", lambda: answer(True))
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", lambda: answer(False))
    monkeypatch.setattr(command_gate, "run_folder", lambda: answer(work))
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(card_purpose, "language", lambda: answer("en"))
    monkeypatch.setattr(settings_service, "workspace_dir_for_run", lambda db: answer(work))
    return monkeypatch


async def _ladder(monkeypatch, confirm, args=OUT):
    ex = _Exec()
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", ex)

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    turn = untrusted.track_turn()
    try:
        await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_command=confirm, conversation_id=CONV))
    finally:
        untrusted.end_turn(turn)
    return ex.seen


def _confirm():
    from server.services import command_confirm
    return command_confirm.Confirmations(CONV).command


async def test_full_access_on_the_real_ladder_holds_with_no_card(wired):
    await _set_mode("full_access")
    asker = _Asker()
    with permissions.asking_with(asker):
        seen = await _ladder(wired, _confirm())
    assert asker.frames == [] and seen == [(True, True, False)]


@pytest.mark.parametrize("source", ["mac", "phone", "inbox"])
async def test_a_click_from_any_window_lifts_it_on_the_real_ladder(wired, source):
    await _set_mode("ask")
    asker = _Asker((source, "once"))
    with permissions.asking_with(asker):
        seen = await _ladder(wired, _confirm())
    assert len(asker.frames) == 1 and seen == [(True, False, False)]


async def test_an_earlier_click_never_counts_on_the_real_ladder(wired):
    from server.services import approvals
    await _set_mode("full_access")
    permissions.LAST_DECISION.set(permissions.Decision(True, "user", "once"))      # an earlier card's click
    approvals.LAST_OUTCOME.set("approved")
    with permissions.asking_with(_Asker()):
        seen = await _ladder(wired, _confirm())
    assert seen == [(True, True, False)]


async def test_an_earlier_click_never_counts_for_a_yes_that_records_no_decision(wired):
    """The outside card clears LAST_DECISION first: a callback that says yes without deciding reads as no click."""
    from server.services import approvals
    permissions.LAST_DECISION.set(permissions.Decision(True, "user", "once"))
    approvals.LAST_OUTCOME.set("approved")

    async def yes(command, argv, **kw):
        return True
    assert await _ladder(wired, yes) == [(True, True, False)]


async def test_no_carry_over_between_runs_and_a_stored_grant_holds_later(wired, monkeypatch):
    # D2 (v0.1.66-beta.4): the outside card stores no grant now; the stored-grant path is kept tested (pre_d2.py)
    from tests.server.pre_d2 import outside_grants_read_as_before_d2
    outside_grants_read_as_before_d2(monkeypatch)
    await _set_mode("ask_risky")
    asker = _Asker(("mac", "conversation"))
    with permissions.asking_with(asker):
        first = await _ladder(wired, _confirm())
        second = await _ladder(wired, _confirm(), {"command": "make install"})
        third = await _ladder(wired, _confirm(), OUT)
    assert first == [(True, False, False)]           # the click on its own card
    assert second == [(True, True, True)]            # the stored grant: both holds, no card
    assert third == [(True, True, True)] and len(asker.frames) == 1


async def test_the_flag_is_reset_after_the_run(wired):
    await _set_mode("full_access")
    with permissions.asking_with(_Asker()):
        seen = await _ladder(wired, _confirm())
    assert seen == [(True, True, False)] and terminal_exec.HOLD_LAUNCHCTL.get() is False


async def _sandbox_off(wired, mode, answers, commands):
    """The sandbox setting off: every command runs under the outside floor (`unsandboxed:*` card)."""
    from server.services import checkpoints
    await _set_mode(mode)

    async def answer(v):
        return v
    wired.setattr(command_gate, "_sandbox_enabled", lambda: answer(False))
    wired.setattr(settings_service, "terminal_sandbox_enabled", lambda db: answer(False))
    wired.setattr(settings_service, "default_read_enabled", lambda db: answer(True))
    wired.setattr(checkpoints, "ensure", lambda *a, **k: answer(None))
    floors = []

    def floor(**kw):
        floors.append(kw.get("no_launchctl"))
        return ["/usr/bin/env"]
    wired.setattr(command_sandbox, "outside_wrapper", floor)
    asker = _Asker(*answers)

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    with permissions.asking_with(asker):
        for command in commands:
            turn = untrusted.track_turn()
            try:
                await tool_loop._run_tool("run_command", {"command": command}, "{}", ToolTurn(
                    resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=_confirm(), conversation_id=CONV))
            finally:
                untrusted.end_turn(turn)
    return floors, asker.frames


@pytest.mark.parametrize("mode, answers, hold", [("full_access", [], True), ("ask", [("mac", "once")], False)])
async def test_with_the_sandbox_off_only_a_click_lets_launchctl_start(wired, mode, answers, hold):
    """#1052 round 2 (M1): the setting off is out of the sandbox too, so Full access's yes holds it."""
    floors, _ = await _sandbox_off(wired, mode, answers, ["true"])
    assert floors == [hold]


async def test_with_the_sandbox_off_a_stored_grant_holds_it(wired):
    """The grant the first click stored (for this command, this conversation) answers the second run: no card, held."""
    floors, frames = await _sandbox_off(wired, "ask_risky", [("mac", "conversation")], ["make install"] * 2)
    assert floors == [False, True] and len(frames) == 1


def _refused(command, stderr, tmp_path, closed=()):
    result = {"ok": False, "exit_code": 126, "stdout": "", "stderr": stderr, "sandbox": "workspace", "error": "exit 126"}
    terminal_exec.explain(result, cwd=tmp_path, closed=list(closed), mode="workspace", timed_out=False,
                          command=command)
    return result["note"]


def test_a_read_the_kernel_refused_says_why(tmp_path):
    note = _refused("launchctl list", "/bin/sh: /bin/launchctl: Operation not permitted", tmp_path)
    assert note.endswith(f"{command_gate.LAUNCHCTL_RAN_NOTE} {command_gate.LAUNCHCTL_NOTE}")
    assert "Nothing ran" not in note


def test_the_launchctl_note_is_added_to_the_others_not_put_in_their_place(tmp_path):
    """#1052 review: `rm -rf build && launchctl list` ran its first part, and a closed file's note still applies."""
    closed = tmp_path / "closed.txt"
    closed.write_text("x")
    alone = _refused(f"cat {closed}", f"cat: {closed}: Operation not permitted", tmp_path, [closed])
    both = _refused(f"launchctl list; cat {closed}", f"/bin/sh: /bin/launchctl: Operation not permitted\n"
                    f"cat: {closed}: Operation not permitted", tmp_path, [closed])
    assert alone and both.startswith(alone) and command_gate.LAUNCHCTL_RAN_NOTE in both
    assert "Nothing ran" not in both


@pytest.mark.parametrize("command", ["/bin/launchctl disable gui/501/zz.example", "X=launchctl; $X list",
                                     "python3 -c 'import subprocess; subprocess.run([\"launchctl\", \"list\"])'"])
def test_a_spelling_the_reader_doesnt_read_is_named_from_the_eperm_line(tmp_path, command):
    stderr = ("PermissionError: [Errno 1] Operation not permitted: 'launchctl'" if "python3" in command
              else "/bin/sh: /bin/launchctl: Operation not permitted")
    assert command_gate.LAUNCHCTL_RAN_NOTE in _refused(command, stderr, tmp_path)


@pytest.mark.parametrize("name", ["x", "launchctl_notes/x", "my-launchctl.txt"])
def test_another_eperm_gets_no_launchctl_note(tmp_path, name):
    """A path that merely contains the word isn't launchctl (pytest's own tmp_path for these tests does)."""
    assert command_gate.LAUNCHCTL_RAN_NOTE not in _refused(f"touch /etc/{name}",
                                                           f"touch: /etc/{name}: Operation not permitted", tmp_path)


def test_the_refusal_tells_a_run_with_no_card_what_to_do():
    assert "sub-session" in command_gate.LAUNCHCTL_NOTE and "unattended" in command_gate.LAUNCHCTL_NOTE


# ── the kernel (macOS with seatbelt only) ───────────────────────────────────────────────────────────────────────

LABEL = "zz.arslan.probe.s1"
SEATBELT = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists() and Path("/bin/launchctl").exists()
macos = pytest.mark.skipif(sys.platform != "darwin" or not SEATBELT, reason="macOS with seatbelt and launchctl only")
REFUSED = "Operation not permitted"     # the kernel's EPERM, as sh, env and Python print it


def _state(label: str) -> str:
    out = subprocess.run(["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"], capture_output=True, text=True,
                         timeout=10).stdout
    for line in out.splitlines():
        if f'"{label}"' in line:
            return line.split("=>", 1)[1].strip()
    return "absent"


def _put_back(label: str, prior: str) -> None:
    if prior == "disabled" and _state(label) != "disabled":
        subprocess.run(["/bin/launchctl", "disable", f"gui/{os.getuid()}/{label}"], capture_output=True, timeout=10)
    elif prior != "disabled" and _state(label) == "disabled":
        subprocess.run(["/bin/launchctl", "enable", f"gui/{os.getuid()}/{label}"], capture_output=True, timeout=10)


def _sandboxed(profile: str, command: str, folder: Path) -> subprocess.CompletedProcess:
    path = folder / "profile.sb"
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), "/bin/sh", "-c", command], cwd=folder,
                          capture_output=True, text=True, timeout=20)


@pytest.fixture
def scratch(tmp_path):
    """Never deleted by a test (pytest keeps it): macOS checks a new executable, a script too, at its first start, and its
    checker (syspolicyd) crashed when the file was gone before it was done (2026-12-26, six times in a night)."""
    return tmp_path.resolve()


def _spellings(label: str) -> dict[str, str]:
    target = f"gui/{os.getuid()}/{label}"
    return {"plain": f"launchctl disable {target}", "absolute": f"/bin/launchctl disable {target}",
            "upper case": f"/bin/LAUNCHCTL disable {target}", "sh -c": f"sh -c 'launchctl disable {target}'",
            "env": f"env launchctl disable {target}", "env -i": f"env -i /bin/launchctl disable {target}",
            "a variable": f"X=launchctl; $X disable {target}",
            "a python subprocess": f"python3 -c \"import subprocess; subprocess.run(['launchctl', 'disable', "
                                   f"'{target}'])\"",
            "a link in the work folder": f"ln -s /bin/launchctl ./lc && ./lc disable {target}",
            # #1075 follow-up: a link named after nothing launchd-like (the real-path rule), and a script whose
            # interpreter is launchctl (run by its relative path, as `_shebang` below)
            "a link under another name": f"ln -s /bin/launchctl ./svc && ./svc disable {target}",
            "a script whose interpreter is launchctl": f"mkdir -p gui/{os.getuid()} && printf '#!/bin/launchctl "
                                                       f"disable\\n' > {target} && chmod +x {target} && {target}"}


@pytest.mark.macos
@macos
@pytest.mark.parametrize("spelling", list(_spellings(LABEL)))
def test_no_spelling_of_launchctl_changes_launchds_state_from_the_sandbox(scratch, spelling):
    prior = _state(LABEL)
    try:
        result = _sandboxed(_commands_profile(scratch), _spellings(LABEL)[spelling], scratch)
        assert result.returncode != 0 and REFUSED in result.stderr, result.stderr
        assert _state(LABEL) == prior
    finally:
        _put_back(LABEL, prior)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("spelling", ["plain", "a link under another name", "a script whose interpreter is launchctl"])
def test_control_the_same_call_changes_launchds_state_without_the_deny(scratch, spelling):
    """K2's pattern: without the deny the call goes through, so the refusals above are the deny's (#1075 follow-up:
    the renamed link and the script too). It changes the fixed throwaway label and puts it back as it was."""
    prior = _state(LABEL)
    profile = _commands_profile(scratch).replace(DENY, "")
    assert DENY not in profile
    try:
        result = _sandboxed(profile, _spellings(LABEL)[spelling], scratch)
        assert result.returncode == 0 and _state(LABEL) == "disabled", result.stderr
    finally:
        _put_back(LABEL, prior)


@pytest.mark.macos
@macos
def test_any_executable_named_launchctl_is_refused(scratch):
    """The regex half of the deny, with no launchd call at all: the system's echo under the name launchctl is refused
    by the profile (EPERM), where under another name it runs. That one is a link, judged by its real path (/bin/echo), so
    no new program starts here; the refused two are copies, as a link named launchctl would be judged as echo."""
    named = _sandboxed(_commands_profile(scratch), "cp /bin/echo ./launchctl && ./launchctl hello", scratch)
    upper = _sandboxed(_commands_profile(scratch), "cp /bin/echo ./LaunchCtl && ./LaunchCtl hello", scratch)
    other = _sandboxed(_commands_profile(scratch), "ln -s /bin/echo ./e && ./e hello", scratch)
    assert named.returncode == 126 and REFUSED in named.stderr, named.stderr
    assert upper.returncode == 126 and REFUSED in upper.stderr, upper.stderr      # any letter case (round 2)
    assert REFUSED not in other.stderr
    assert other.returncode == 0 and other.stdout == "hello\n", other.stderr


@pytest.mark.macos
@macos
@pytest.mark.parametrize("floor", ["full access, no click", "a stored grant"])
def test_the_outside_floor_with_no_click_never_starts_launchctl(scratch, floor):
    """The user's decision (2026-12-01): `make` that runs launchctl itself, let out with no click, changes nothing."""
    prior = _state(LABEL)
    kw = {"no_launchctl": True} if floor == "full access, no click" else {"run_later_in": scratch}
    try:
        result = _sandboxed(command_sandbox.minimal_profile(**kw), _spellings(LABEL)["sh -c"], scratch)
        assert result.returncode != 0 and REFUSED in result.stderr, result.stderr
        assert _state(LABEL) == prior
    finally:
        _put_back(LABEL, prior)


SIMULATOR_LAUNCHCTL = sorted(glob.glob("/Library/Developer/CoreSimulator/Volumes/*/Library/Developer/CoreSimulator/"
                                       "Profiles/Runtimes/*/Contents/Resources/RuntimeRoot/bin/launchctl"))


@pytest.mark.skipif(not (SEATBELT and SIMULATOR_LAUNCHCTL), reason="a Mac with an Xcode simulator runtime only")
def test_a_simulator_runtimes_launchctl_is_refused(scratch):
    """Not marked `macos`: a CI runner may have no simulator runtime, and the macOS job counts a skip as a failure.
    On 27.2.1 these builds are killed even unsandboxed; the profile refuses them before that."""
    for build in SIMULATOR_LAUNCHCTL:
        prior = _state(LABEL)
        root = build.removesuffix("/bin/launchctl")
        try:
            result = _sandboxed(_commands_profile(scratch),
                                f'DYLD_ROOT_PATH="{root}" "{build}" disable gui/{os.getuid()}/{LABEL}', scratch)
            assert result.returncode == 126 and REFUSED in result.stderr, result.stderr
            assert _state(LABEL) == prior
        finally:
            _put_back(LABEL, prior)


# ── the other profiles (v0.1.66, the per-profile follow-up) ─────────────────────────────────────────────────────
#
# What holds launchctl in each profile: commands and plugin hooks (the commands profile, above); the outside floor
# (above); computation (`run_python`: only its own interpreter runs); an MCP server's (the same exec deny, since this
# follow-up: before it, a server's `/bin/launchctl disable` changed launchd's state). Kept in this file so its cases
# share one xdist worker with the cases above (CI runs `--dist loadfile`): they all change the one throwaway label.

def _mcp_profile(folder: Path, granted: Path) -> str:
    from server.services import capability_sandbox
    (folder / "srv").mkdir(exist_ok=True)
    return capability_sandbox.profile(root=folder / "srv", folders=[str(granted)], network=False, read=[],
                                      bound_ports=[], system_proxies=[])


def test_an_mcp_servers_profile_never_starts_launchctl(tmp_path):
    """Read from the profile's text (every CI job): the same deny as the commands profile, after the base's
    `process-exec` allow."""
    (tmp_path / "granted").mkdir()
    text = _mcp_profile(tmp_path, tmp_path / "granted")
    assert DENY in text and text.rindex("(allow process-exec") < text.index(DENY)    # after the last allow


def test_computation_runs_only_its_own_interpreter(tmp_path):
    """`run_python`'s profile: every exec denied, then its interpreter allowed; launchctl is never allowed."""
    import sys as _sys
    from server.services import code_sandbox
    text = code_sandbox.computation_profile(_sys.executable, tmp_path)
    assert "(deny process-exec)" in text and "launchctl" not in text.lower()


def _run(profile: str, argv: list[str], folder: Path, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """`argv` itself under `profile` (an MCP server is started as its program, not through a shell: /bin isn't in
    its profile's reads)."""
    path = folder / "profile.sb"
    path.write_text(profile)
    return subprocess.run(["/usr/bin/sandbox-exec", "-f", str(path), *argv], cwd=cwd or folder, capture_output=True,
                          text=True, timeout=20, stdin=subprocess.DEVNULL)


def _shebang(folder: Path, label: str) -> str:
    """#1075 follow-up: a script whose interpreter is launchctl. Run as `gui/<uid>/<label>` from `folder`, the kernel
    hands launchctl that relative path as its last argument, so `#!/bin/launchctl disable` disables the label."""
    target = f"gui/{os.getuid()}/{label}"
    script = folder / target
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/launchctl disable\n")
    script.chmod(0o755)
    return target


def _mcp_spellings(granted: Path, label: str) -> dict[str, list[str]]:
    target = f"gui/{os.getuid()}/{label}"
    link, renamed = granted / "launchctl", granted / "svc"
    for each in (link, renamed):
        if not each.is_symlink():
            each.symlink_to("/bin/launchctl")
    _shebang(granted, label)
    return {"the program": ["/bin/launchctl", "disable", target],
            "through env": ["/usr/bin/env", "/bin/launchctl", "disable", target],
            "a link in a granted folder": [str(link), "disable", target],
            # #1075 follow-up: judged by its real path, whatever the link is called
            "a link under another name": [str(renamed), "disable", target],
            "a script whose interpreter is launchctl": [target]}


MCP_SPELLINGS = ["the program", "through env", "a link in a granted folder", "a link under another name",
                 "a script whose interpreter is launchctl"]


@pytest.mark.macos
@macos
@pytest.mark.parametrize("spelling", MCP_SPELLINGS)
def test_an_mcp_server_doesnt_change_launchds_state(scratch, spelling):
    granted = scratch / "granted"
    granted.mkdir(exist_ok=True)
    prior = _state(LABEL)
    try:
        result = _run(_mcp_profile(scratch, granted), _mcp_spellings(granted, LABEL)[spelling], scratch, cwd=granted)
        # #1075 follow-up: refused by the profile (EPERM), not failing some other way
        assert result.returncode != 0 and REFUSED in result.stderr and _state(LABEL) == prior, result.stderr
    finally:
        _put_back(LABEL, prior)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("spelling", MCP_SPELLINGS)
def test_control_an_mcp_profile_without_the_deny_lets_launchd_change(scratch, spelling):
    """The measurement before this follow-up, kept as the control: without the deny the server's call goes through,
    for every spelling above (#1075 follow-up: not only the direct one), so each refusal is the deny's. It changes the
    throwaway label and puts it back as it was."""
    granted = scratch / "granted"
    granted.mkdir(exist_ok=True)
    profile = _mcp_profile(scratch, granted).replace(DENY, "")
    assert DENY not in profile
    prior = _state(LABEL)
    try:
        result = _run(profile, _mcp_spellings(granted, LABEL)[spelling], scratch, cwd=granted)
        assert result.returncode == 0 and _state(LABEL) == "disabled", result.stderr
    finally:
        _put_back(LABEL, prior)


@pytest.mark.macos
@macos
def test_computation_cant_start_launchctl(scratch):
    import sys as _sys
    from server.services import code_sandbox
    prior = _state(LABEL)
    try:
        result = _run(code_sandbox.computation_profile(_sys.executable, scratch),
                      [_sys.executable, "-c", f"import subprocess; subprocess.run(['/bin/launchctl', 'disable', "
                                               f"'gui/{os.getuid()}/{LABEL}'])"], scratch)
        assert result.returncode != 0 and REFUSED in result.stderr and _state(LABEL) == prior, result.stderr
    finally:
        _put_back(LABEL, prior)


# ── `open` from an MCP server (#1075 follow-up, the audit's case) ──────────────────────────────────────────────────

def _probe_app(folder: Path) -> tuple[Path, Path]:
    """A throwaway app bundle named after the probe's label, whose executable only writes a marker into the test's
    folder; it is never registered with LaunchServices (no `lsregister`)."""
    marker = folder / "launched"
    app = folder / "granted" / f"{LABEL}.app"
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
        f"<key>CFBundleExecutable</key><string>{LABEL}</string><key>CFBundleIdentifier</key><string>{LABEL}</string>"
        "<key>CFBundlePackageType</key><string>APPL</string></dict></plist>\n")
    executable = app / "Contents" / "MacOS" / LABEL
    executable.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    executable.chmod(0o755)
    return app, marker


@pytest.mark.macos
@macos
def test_an_mcp_server_cant_open_an_app(scratch):
    """The MCP preset allows no Mach lookup, so `open` never reaches LaunchServices: the app isn't launched (and isn't
    registered). Its executable, started directly, writes the marker (the control: the app works). Not measured: a
    control through `open` itself, which would register the app with LaunchServices, a write the user hasn't allowed;
    so this shows `open` fails here, not which rule stops it."""
    granted = scratch / "granted"
    granted.mkdir(exist_ok=True)
    app, marker = _probe_app(scratch)
    result = _run(_mcp_profile(scratch, granted), ["/usr/bin/open", str(app)], scratch, cwd=granted)
    assert result.returncode != 0 and not marker.exists(), (result.returncode, result.stderr)
    # `open` itself ran and LaunchServices refused it (measured: -10827, kLSNoExecutableErr), not a start that failed
    assert any(word in result.stderr for word in ("-10827", "kLSNoExecutableErr", "LSOpen")), result.stderr
    control = subprocess.run([str(app / "Contents" / "MacOS" / LABEL)], capture_output=True, timeout=10)
    assert control.returncode == 0 and marker.exists()
