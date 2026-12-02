"""S1-R1 (the S1 table §6; the user's decision S1 of 2026-11-30, applied by the rule table, #1041): inside the sandbox,
where the sandbox is the boundary,

- the **go** rules show no card: `force-kill` (signals reach only the same sandbox) and `delete-outside` only for a
  delete whose every target is in the run's own temp folder or the commands cache (the audit's narrowing: the user's
  allowed folders are writable roots too, and a delete there is permanent). Every other delete keeps its card, and so
  does every rule wherever the command isn't confined for this run;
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


# ── go ──────────────────────────────────────────────────────────────────────────────────────────────────────────

GO = {"force-kill": "kill -9 4242", "a delete in the run's temp": 'rm -rf "$TMPDIR/review" && mkdir -p "$TMPDIR/review"',
      "the whole temp folder": 'rm -rf "${TMPDIR}"'}


@pytest.mark.parametrize("name", list(GO))
async def test_a_go_rule_inside_the_sandbox_shows_no_card(gate, name):
    cards = []
    plan = await _check(GO[name], cards)
    assert isinstance(plan, command_gate.CommandPlan) and not plan.run_outside and cards == []


#: Deletes that keep their card: anywhere the kernel would let them through but the run's temp and cache (an allowed
#: folder is a writable root: the user's own, where a delete is permanent), and every form the reading can't pin.
KEEPS_ITS_CARD = {
    "an allowed folder": "rm -rf ~/zz-allowed/build",
    "home": "rm -rf ~/old-build",
    "a variable the reading can't follow (run 766's own line)":
        'WORKDIR="$TMPDIR/review"; rm -rf "$WORKDIR" && mkdir -p "$WORKDIR"',
    "a command that sets TMPDIR": 'TMPDIR=~/zz-allowed rm -rf "$TMPDIR/x"',
    "a default it falls back to": 'rm -rf "${TMPDIR:-/tmp}/x"',
    "out of temp by ..": 'rm -rf "$TMPDIR/../x"',
    "a second target elsewhere": 'rm -rf "$TMPDIR/x" ~/zz-allowed/y',
    "another delete beside it": 'rm -rf "$TMPDIR/x"; find ~ -name zz -delete',
}


@pytest.mark.parametrize("name", list(KEEPS_ITS_CARD))
async def test_a_delete_outside_the_runs_temp_keeps_its_card(gate, name):
    cards = []
    await _check(KEEPS_ITS_CARD[name], cards)
    assert len(cards) == 1 and cards[0].get("sandbox") != "outside"


async def test_a_delete_in_the_runs_own_temp_folder_by_its_path(gate, monkeypatch, tmp_path):
    """The run's temp folder and the commands cache, written as paths, count as the temp itself."""
    from server.services import execution_context, run_temp
    monkeypatch.setattr(run_temp, "folder", lambda key: tmp_path / "run-temp")
    monkeypatch.setattr(run_temp, "cache", lambda preset: tmp_path / "commands-cache")
    with execution_context.bind_run(7):
        for command in (f"rm -rf {tmp_path}/run-temp/x", f"rm -rf {tmp_path}/commands-cache/npm"):
            cards = []
            await _check(command, cards)
            assert cards == [], command
        cards = []
        await _check(f"rm -rf {tmp_path}/elsewhere", cards)
        assert len(cards) == 1


async def test_ask_every_step_still_asks_for_a_go_rule(gate):
    async def yes():
        return True
    gate.setattr(command_gate, "_asks_for_everything", yes)
    cards = []
    await _check(GO["a delete in the run's temp"], cards)
    assert len(cards) == 1


# ── "go" means confined for this run (the launchctl hold's matrix) ─────────────────────────────────────────────

@pytest.mark.parametrize("command", [GO["force-kill"], GO["a delete in the run's temp"]])
@pytest.mark.parametrize("where", ["confined", "let out with a click", "a stored grant", "sandbox off",
                                   "seatbelt unavailable"])
async def test_a_go_rule_shows_no_card_only_where_the_run_is_confined(gate, command, where):
    """Until S1-R6, a command that runs outside keeps its card for a go rule, however it got out: a click on its
    outside card (which names the rule), a stored grant (no click: the command's own card), the sandbox switched off or
    unable to start. Full access's no-click yes on that card is `test_full_access_never_answers_a_go_rule_outside`."""
    args = {}
    if where == "let out with a click":
        args = {"outside_sandbox": True, "why": "stand-in reason"}
    elif where == "a stored grant":
        async def grant(*_a, **_kw):
            return object()
        gate.setattr(command_gate, "_outside_grant", grant)
    elif where == "sandbox off":
        async def no():
            return False
        gate.setattr(command_gate, "_sandbox_enabled", no)
    elif where == "seatbelt unavailable":
        gate.setattr(command_sandbox, "available", lambda: False)
    cards = []
    await _check(command, cards, **args)
    assert (cards == []) is (where == "confined"), cards
    if where == "let out with a click":
        assert [c.get("sandbox") for c in cards] == ["outside"]


def test_full_access_never_answers_a_go_rule_outside():
    for rules in (["force-kill"], ["delete-outside"]):
        request = permissions.Request(kind="outside", target="*", title="t", detail="kill -9 4242",
                                      frame={"rules": rules})
        assert not permissions._widened(request, "full_access"), rules


async def test_a_go_rule_with_another_rule_keeps_the_card(gate):
    cards = []
    await _check('rm -rf "$TMPDIR/x" && git push origin main', cards)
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
    assert card.get("once") is True                # this time only: the routed card offers no wider scope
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


class _Asker:
    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac"}


@pytest.mark.parametrize("routed", [True, False])
async def test_a_routed_card_offers_this_time_only(execution_db, gate, routed):
    """The audit's property: a card reached by routing a rule offers no scope wider than that rule's own card (once-only
    for keychain-write and system-settings): no "In this conversation", which would store S4a's grant for every later
    command. The model's own outside card keeps it (the control)."""
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-s1r1").command(ROUTERS["keychain-write"], [], sandbox="outside",
                                                             once=routed)
    assert asker.frames[0]["options"] == (["once"] if routed else ["once", "conversation"])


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
