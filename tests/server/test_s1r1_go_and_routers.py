"""S1-R1 (the S1 table §6; the user's decision S1 of 2026-11-30, applied by the rule table, #1041): inside the sandbox,
where the sandbox is the boundary,

- the **go** rules show no card: `force-kill` (signals reach only the same sandbox) and `delete-outside` where no
  writable root holds home (the kernel refuses a delete outside the work folder). Where the work folder is home or
  holds it, `delete-outside` keeps its card, and so does every rule outside the sandbox;
- the **router** rules go straight to the card that leaves the sandbox, raised by the gate with no reason of the
  model's on it, instead of a card that runs the command inside where it can't work: `keychain-write`,
  `system-settings`, `open-app`, `screen-clipboard`, `login-items` (launchd and `defaults`, not crontab) and
  `outside-reach` (read inside only for launchctl, #1052, whose refusal before any card this replaces);
- run 766's note says what the sandbox refused: /tmp (and the run's own temp folder to use), or a credential folder
  (and the tool whose sign-in it holds).

`terminal_policy`'s verdicts are unchanged: this is the gate's choice of card only."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.orchestrator.turn_state import ToolTurn
from server.services import (card_purpose, command_sandbox, net_policy, permissions, settings_service,
                             terminal_exec)


def _turn(cards):
    async def card(*args, **kw):
        cards.append(kw)
        return True
    return ToolTurn(resolve_tools=None, emit=lambda frame: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=card, conversation_id="c-s1r1")


@pytest.fixture
def gate(monkeypatch):
    """As on a Mac where the sandbox can start; no grant; the work folder isn't home unless a test says so."""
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
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", no)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(net_policy, "judging", yes)
    monkeypatch.setattr(card_purpose, "language", english)
    permissions.LAST_DECISION.set(None)
    return monkeypatch


async def _check(command, cards, **args):
    return await command_gate.check("run_command", {"command": command, **args}, _turn(cards))


def _home(gate, holds: bool):
    async def answer():
        return holds
    gate.setattr(command_gate, "_work_folder_holds_home", answer)


# ── go ──────────────────────────────────────────────────────────────────────────────────────────────────────────

GO = {"force-kill": "kill -9 4242", "delete-outside": "rm -rf ~/old-build",
      "run 766's delete in its own temp": 'WORKDIR="$TMPDIR/review"; rm -rf "$WORKDIR" && mkdir -p "$WORKDIR"'}


@pytest.mark.parametrize("name", list(GO))
async def test_a_go_rule_inside_the_sandbox_shows_no_card(gate, name):
    cards = []
    plan = await _check(GO[name], cards)
    assert isinstance(plan, command_gate.CommandPlan) and not plan.run_outside and cards == []


@pytest.mark.parametrize("command", [GO["delete-outside"], GO["run 766's delete in its own temp"]])
async def test_where_the_work_folder_is_home_a_delete_still_asks(gate, command):
    """The decision's condition, kept exactly: no card only where no writable root holds home."""
    _home(gate, True)
    cards = []
    await _check(command, cards)
    assert len(cards) == 1 and cards[0].get("sandbox") != "outside"


async def test_force_kill_needs_no_home_condition(gate):
    _home(gate, True)
    cards = []
    await _check(GO["force-kill"], cards)
    assert cards == []


async def test_ask_every_step_still_asks_for_a_go_rule(gate):
    async def yes():
        return True
    gate.setattr(command_gate, "_asks_for_everything", yes)
    cards = []
    await _check(GO["delete-outside"], cards)
    assert len(cards) == 1


async def test_outside_the_sandbox_a_go_rule_keeps_its_card(gate):
    """Until S1-R6: with the sandbox off the command runs outside, where nothing but this card holds it."""
    async def no():
        return False
    gate.setattr(command_gate, "_sandbox_enabled", no)
    cards = []
    await _check(GO["delete-outside"], cards)
    assert len(cards) == 1


async def test_a_go_rule_with_another_rule_keeps_the_card(gate):
    cards = []
    await _check("rm -rf ~/old-build && git push origin main", cards)
    assert len(cards) == 1 and cards[0].get("sandbox") != "outside"


# ── routers ─────────────────────────────────────────────────────────────────────────────────────────────────────

ROUTERS = {"keychain-write": "security add-generic-password -s zz-arslan -a zz -w zz",
           "system-settings": "pmset -a sleep 0", "open-app": "open -a Terminal",
           "screen-clipboard": "pbpaste", "login-items": "defaults write com.example.zz key value",
           "outside-reach": "launchctl kickstart gui/501/zz.example"}


@pytest.mark.parametrize("rule", list(ROUTERS))
async def test_a_router_goes_straight_to_the_card_that_leaves_the_sandbox(gate, rule):
    cards = []
    plan = await _check(ROUTERS[rule], cards, why="the model's own words")
    assert isinstance(plan, command_gate.CommandPlan) and plan.run_outside
    [card] = cards
    assert card.get("sandbox") == "outside" and not card.get("why")          # never the model's reason
    assert plan.holds_launchctl                    # the stub's yes isn't the user's click: the floor still holds it


@pytest.mark.parametrize("rule", ["keychain-write", "open-app"])
async def test_a_routed_card_refused_runs_nothing(gate, rule):
    cards = []

    async def no(*a, **kw):
        cards.append(kw)
        return False
    turn = dataclasses.replace(_turn([]), confirm_command=no)
    result = await command_gate.check("run_command", {"command": ROUTERS[rule]}, turn)
    assert result["ok"] is False and result["executed"] is False and [c.get("sandbox") for c in cards] == ["outside"]


async def test_with_nobody_to_click_a_routed_command_is_refused(gate):
    result = await command_gate.check("run_command", {"command": ROUTERS["open-app"]},
                                      dataclasses.replace(_turn([]), confirm_command=None))
    assert result["executed"] is False and "open-app" in result["note"]


async def test_a_sub_sessions_routed_command_is_refused(gate):
    gate.setattr(settings_service, "run_sub_folder", lambda: ("stand-in",))
    cards = []
    result = await _check(ROUTERS["keychain-write"], cards)
    assert result["executed"] is False and "sub-session" in result["error"] and cards == []


@pytest.mark.parametrize("command", ["crontab /tmp/zz.cron", "osascript -e 'tell application \"Finder\" to quit'"])
async def test_crontab_and_apple_events_keep_their_own_card(gate, command):
    """`login-items` routes for launchd and `defaults`, not crontab; `apple-events` and `shortcuts` aren't routers."""
    cards = []
    await _check(command, cards)
    assert len(cards) == 1 and cards[0].get("sandbox") != "outside"


def test_full_access_still_asks_on_a_routed_card():
    request = permissions.Request(kind="outside", target="*", title="t", detail=ROUTERS["keychain-write"],
                                  frame={"rules": ["keychain-write"]})
    assert not permissions._widened(request, "full_access")


# ── run 766's note ──────────────────────────────────────────────────────────────────────────────────────────────

def _note(stderr: str, **kw) -> str:
    return terminal_exec.explain({"ok": False, "exit_code": 1, "stdout": "", "stderr": stderr, "cwd": "/w",
                                  "sandbox": "workspace"}, cwd=Path("/w"), closed=[], mode="workspace",
                                 timed_out=False, command="x", temp="/var/zz-run-temp", **kw)["note"]


@pytest.mark.parametrize("stderr", ["curl: (23) /tmp/x.json: Operation not permitted",
                                    "/bin/bash: /private/tmp/out.txt: Operation not permitted"])
def test_a_refused_write_to_tmp_names_the_runs_own_temp_folder(stderr):
    note = _note(stderr)
    assert "/tmp is closed in the sandbox" in note and "/var/zz-run-temp ($TMPDIR)" in note and "mktemp -d" in note


@pytest.mark.parametrize("entry", [".config/gh", ".aws", ".kube", ".npmrc"])
def test_a_refused_credential_folder_names_whose_sign_in_it_holds(entry):
    note = _note(f"open {Path.home()}/{entry}/config: operation not permitted")
    assert f"~/{entry} holds {command_sandbox.SECRET_TOOLS[entry]}'s sign-in" in note


def test_a_refusal_elsewhere_keeps_the_general_note():
    note = _note("touch: /etc/zz: Operation not permitted")
    assert "/tmp is closed" not in note and "sign-in" not in note and note.startswith("The sandbox stopped")


def test_every_tool_named_is_for_a_folder_the_sandbox_closes():
    """One list of what is closed: `SECRET_TOOLS` is keyed by `_SECRETS`' own entries."""
    assert set(command_sandbox.SECRET_TOOLS) <= set(command_sandbox._SECRETS)
