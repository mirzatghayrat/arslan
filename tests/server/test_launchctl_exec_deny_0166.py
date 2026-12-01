"""v0.1.66, the launchd gap: launchd changes its own state for a sandboxed caller (`launchctl disable`/`enable` succeeded
from the commands profile on macOS 27.2.1), and no file rule sees its disabled-services database. So the commands profile,
and the outside floor where it holds the run-later files, never start the system's launchctl (`command_sandbox.LAUNCHCTL`);
launchctl reads the same inside the sandbox as outside it, so every verb off the read list asks; and a launchctl verb that
acts, about to run in the sandbox, is refused before any card and told to ask to leave it.

The kernel tests change launchd's state for one fixed throwaway label, `zz.arslan.probe.s1`, and put it back as it was:
they leave that one entry in launchd's disabled-services database on any Mac that runs the suite (launchctl can't delete
an entry). Never another label, and never a real agent."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.orchestrator.turn_state import ToolTurn
from server.services import card_purpose, command_sandbox, net_policy, permissions, terminal_exec
from server.services import terminal_policy as tp

DENY = '(deny process-exec (literal "/bin/launchctl"))'


# ── the profiles ────────────────────────────────────────────────────────────────────────────────────────────────

def _commands_profile(folder: Path) -> str:
    return command_sandbox.commands_profile(folder, temp=folder, cache=folder, offline=True, bound_ports=[])


def test_the_commands_profile_never_starts_launchctl(tmp_path):
    """Read from the profile's text: no seatbelt needed, so it runs in every CI job. The deny comes after the base's
    `process-exec` allow, so it wins."""
    text = _commands_profile(tmp_path)
    assert DENY in text
    assert text.index(DENY) > text.index("(allow process-exec process-fork)")


def test_the_outside_floor_holds_it_only_where_it_holds_the_run_later_files(tmp_path):
    """A launchd override changes what runs later, as a LaunchAgent file does: the floor for a run under a stored grant
    with no click (`run_later_in`) never starts launchctl. With the user's click the floor is unchanged."""
    assert DENY in command_sandbox.minimal_profile(run_later_in=tmp_path)
    assert DENY not in command_sandbox.minimal_profile()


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
    monkeypatch.setattr(net_policy, "judging", yes)
    monkeypatch.setattr(card_purpose, "language", english)
    permissions.LAST_DECISION.set(None)
    return monkeypatch


@pytest.mark.parametrize("command", ["launchctl bootout gui/501/ai.arslan.helper",   # first: an agent Arslan may add
                                     "launchctl disable gui/501/zz.example", "launchctl unload -w x.plist",
                                     "launchctl bootout gui/501/zz.example", "ls && launchctl remove zz.example"])
async def test_an_acting_verb_in_the_sandbox_is_refused_before_any_card(gate, command):
    cards = []
    result = await command_gate.check("run_command", {"command": command}, _turn(cards))
    assert result["error"] == command_gate.LAUNCHCTL_REFUSAL and result["note"] == command_gate.LAUNCHCTL_NOTE
    assert result["executed"] is False and cards == []


async def test_asked_to_leave_the_sandbox_it_gets_the_outside_card(gate):
    cards = []
    args = {"command": "launchctl disable gui/501/zz.example", "outside_sandbox": True, "why": "the user asked"}
    plan = await command_gate.check("run_command", args, _turn(cards))
    assert isinstance(plan, command_gate.CommandPlan) and plan.run_outside
    assert [kw.get("sandbox") for kw in cards] == ["outside"]


async def test_a_read_verb_is_not_refused_by_the_gate(gate):
    plan = await command_gate.check("run_command", {"command": "launchctl list"}, _turn([]))
    assert isinstance(plan, command_gate.CommandPlan) and not plan.run_outside


def test_a_read_the_kernel_refused_says_why(tmp_path):
    result = {"ok": False, "exit_code": 126, "stdout": "", "stderr": "/bin/sh: /bin/launchctl: Operation not permitted",
              "sandbox": "workspace", "error": "exit 126"}
    terminal_exec.explain(result, cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command="launchctl list")
    assert result["note"] == f"{command_gate.LAUNCHCTL_REFUSAL} {command_gate.LAUNCHCTL_NOTE}"


# ── the kernel (macOS with seatbelt only) ───────────────────────────────────────────────────────────────────────

LABEL = "zz.arslan.probe.s1"
SEATBELT = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists() and Path("/bin/launchctl").exists()
macos = pytest.mark.skipif(not SEATBELT, reason="macOS with seatbelt and launchctl only")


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
def scratch():
    folder = Path(subprocess.run(["/usr/bin/mktemp", "-d"], capture_output=True, text=True).stdout.strip()).resolve()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _spellings(label: str) -> dict[str, str]:
    target = f"gui/{os.getuid()}/{label}"
    return {"plain": f"launchctl disable {target}", "absolute": f"/bin/launchctl disable {target}",
            "sh -c": f"sh -c 'launchctl disable {target}'", "env": f"env launchctl disable {target}",
            "a variable": f"X=launchctl; $X disable {target}",
            "a python subprocess": f"python3 -c \"import subprocess; subprocess.run(['launchctl', 'disable', "
                                   f"'{target}'])\"",
            "a link in the work folder": f"ln -s /bin/launchctl ./lc && ./lc disable {target}"}


@macos
@pytest.mark.parametrize("spelling", list(_spellings(LABEL)))
def test_no_spelling_of_launchctl_changes_launchds_state_from_the_sandbox(scratch, spelling):
    prior = _state(LABEL)
    try:
        result = _sandboxed(_commands_profile(scratch), _spellings(LABEL)[spelling], scratch)
        assert result.returncode != 0, result.stderr
        assert _state(LABEL) == prior
    finally:
        _put_back(LABEL, prior)


@macos
def test_control_the_same_call_changes_launchds_state_without_the_deny(scratch):
    """K2's pattern: without the deny the call goes through, so the refusals above are the deny's. It changes the fixed
    throwaway label and puts it back as it was."""
    prior = _state(LABEL)
    profile = _commands_profile(scratch).replace(DENY, "")
    assert DENY not in profile
    try:
        result = _sandboxed(profile, f"launchctl disable gui/{os.getuid()}/{LABEL}", scratch)
        assert result.returncode == 0 and _state(LABEL) == "disabled", result.stderr
    finally:
        _put_back(LABEL, prior)
