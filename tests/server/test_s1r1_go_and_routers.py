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
}


@pytest.mark.parametrize("name", list(KEEPS_ITS_CARD))
async def test_a_delete_outside_the_runs_temp_keeps_its_card(gate, name):
    cards = []
    await _check(KEEPS_ITS_CARD[name], cards)
    assert len(cards) == 1 and cards[0].get("sandbox") != "outside"


async def test_a_variable_beside_a_delete_outside_is_refused(gate):
    """#1266 review 7 (B1): `"$TMPDIR/x"` can't be placed, so it can't ride on `~/zz-allowed/y`'s card."""
    cards = []
    out = await _check('rm -rf "$TMPDIR/x" ~/zz-allowed/y', cards)
    assert cards == [] and isinstance(out, dict) and out["ok"] is False


async def test_a_delete_outside_beside_another_command_is_refused(gate):
    """#1266 review 5: outside the working folder only a delete alone on its line asks; one beside another command (a
    `find` here) is refused, as on main."""
    cards = []
    out = await _check('rm -rf "$TMPDIR/x"; find ~/zz-allowed -name zz -delete', cards)
    assert cards == [] and isinstance(out, dict) and out["ok"] is False


async def test_a_delete_in_the_runs_own_temp_folder_by_its_path(gate, monkeypatch, tmp_path):
    """The run's temp folder and the commands cache, written as paths, count as the temp itself."""
    from server.services import execution_context, run_temp
    monkeypatch.setattr(run_temp, "folder", lambda key: tmp_path / "run-temp")
    monkeypatch.setattr(run_temp, "cache_area", lambda workspace, temp=None: tmp_path / "commands-cache")
    monkeypatch.setattr(run_temp, "is_lasting_area", lambda path: True)      # a lasting area (#1190 PR 2)

    async def folder():                 # #1190 (PR 2): the cache is the work folder's own area, so it needs one
        return tmp_path
    monkeypatch.setattr(command_gate, "run_folder", folder)
    with execution_context.bind_run(7):
        for command in (f"rm -rf {tmp_path}/run-temp/x", f"rm -rf {tmp_path}/commands-cache/npm"):
            cards = []
            await _check(command, cards)
            assert cards == [], command
        cards = []      # #1266 row 1: an absolute path in the work folder is inside, so elsewhere is beside it
        (tmp_path.parent / f"{tmp_path.name}-elsewhere").mkdir()      # design B: a card only for what is there
        await _check(f"rm -rf {tmp_path.parent}/{tmp_path.name}-elsewhere", cards)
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
    command. Since v0.1.66-beta.4 (D2) the model's own outside card is this time only too."""
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-s1r1").command(ROUTERS["keychain-write"], [], sandbox="outside",
                                                             once=routed)
    assert asker.frames[0]["options"] == ["once"]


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
    """v0.1.66-beta.4 (D3): /tmp and /var/tmp are writable in the sandbox, so the note no longer says /tmp is closed;
    in plan mode's read-only sandbox it says only the run's temp folder is writable, not even /tmp."""
    note = _note(stderr)
    assert "/tmp is closed" not in note and "(/var/zz-run-temp, $TMPDIR), /tmp, /var/tmp" in note
    plan = _note(stderr, read_only=True)
    assert "not even /tmp" in plan and "/var/zz-run-temp" in plan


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


def test_the_windows_confirm_command_passes_once_through():
    """#1085 review LOW 5: the chat window's `confirm_command` (server/ws/arslan.py) hands every keyword of
    `Confirmations.command` on, `once` included; without it a routed card in the window would offer "In this
    conversation". Read from the source, since that callback is built inside the socket handler."""
    import ast
    import inspect
    from pathlib import Path
    from server.services import command_confirm
    tree = ast.parse(Path("server/ws/arslan.py").read_text())
    [shell] = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "confirm_command"]
    [call] = [n for n in ast.walk(shell) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "command"]
    handed = {k.arg: ast.unparse(k.value) for k in call.keywords}
    wanted = [p.name for p in inspect.signature(command_confirm.Confirmations.command).parameters.values()
              if p.kind is inspect.Parameter.KEYWORD_ONLY]
    assert "once" in wanted and all(handed.get(name) == name for name in wanted), (wanted, handed)


# ── #1085 review: go is decided on the whole reading ──────────────────────────────────────────────────────────────

UNREAD_CURL = "c=cu; c=${c}rl; $c -s https://example.com/x"


async def test_an_unread_line_alone_runs_offline_with_no_card_as_on_main(gate):
    cards = []
    plan = await _check(UNREAD_CURL, cards)
    assert cards == [] and plan.offline_reason == "unreadable"


@pytest.mark.parametrize("go", ["; pkill -9 zz-none", "; kill -9 4242", '; rm -rf "$TMPDIR/x"'])
async def test_a_go_rule_never_hides_an_unread_line(gate, go):
    """MUST 1: `ask_rules` drops `unreadable` once a named rule matched; a go rule beside an unread line still gets its
    card, never a run with no card (and online)."""
    cards = []
    await _check(UNREAD_CURL + go, cards)
    assert len(cards) == 1, cards


async def test_with_the_network_asked_for_a_go_rule_keeps_the_unread_lines_card(gate):
    cards = []
    await _check(UNREAD_CURL, cards, network=True)
    assert len(cards) == 1
    cards = []
    await _check(UNREAD_CURL + '; rm -rf "$TMPDIR/x"', cards, network=True)
    assert len(cards) == 1, cards


async def test_with_home_as_the_work_folder_a_go_rule_keeps_the_unread_lines_card(gate):
    async def yes():
        return True
    gate.setattr(command_gate, "_work_folder_holds_home", yes)
    for command in (UNREAD_CURL, UNREAD_CURL + "; kill -9 4242"):
        cards = []
        await _check(command, cards)
        assert len(cards) == 1, command


@pytest.mark.parametrize("command", ["kill -9 4242; launchctl bootout gui/501/zz.example",
                                     'rm -rf "$TMPDIR/x" && launchctl disable gui/501/zz.example',
                                     "pbpaste; launchctl bootout gui/501/zz.example"])
async def test_a_launchctl_verb_beside_another_rule_routes_out(gate, command):
    """LOW 2: `outside-reach` is named only with no other rule; a launchctl verb that acts routes out whatever else
    matched (main refused these), and the card's rules say launchctl."""
    cards = []
    plan = await _check(command, cards)
    assert [c.get("sandbox") for c in cards] == ["outside"] and plan.holds_launchctl


async def test_a_card_that_leaves_with_a_launchctl_verb_names_it(execution_db, gate):
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-s1r1").command("pbpaste; launchctl bootout gui/501/zz.example", [],
                                                             sandbox="outside", once=True)
    assert "outside-reach" in asker.frames[0]["rules"], asker.frames[0]


@pytest.mark.parametrize("command", [
    'export TMP\\DIR=/; rm -rf "$TMPDIR/x"', "read -r TMP''DIR; rm -rf \"$TMPDIR/x\"",
    'declare -x TMP\\DIR=/; rm -rf "$TMPDIR/x"', '. ./env.sh; rm -rf "$TMPDIR/x"',
    'BASH_ENV=./env.sh bash -c \'rm -rf "$TMPDIR/x"\'', 'rm -rf "$TMPDIR/$x"', 'rm -rf "$TMPDIR"/.?/.?',
    'mv ~/a "$TMPDIR/x" && rm -rf "$TMPDIR/x"', 'rm -rf $TMPDIR/x',
    'rm -rf "$TMPDIR/../x"'])
async def test_only_a_strictly_literal_temp_path_goes(gate, command):
    """LOW 3: anything but a quoted `"$TMPDIR/<plain names>"`, with nothing in the line that sets, reads in, sources or
    moves, keeps its card."""
    cards = []
    await _check(command, cards)
    assert len(cards) == 1, command


async def test_a_temp_path_written_with_ansi_c_escapes_is_refused(gate):
    """#1266 review 2-5: `$'\\x2e\\x2e'` is `..` to bash; a delete written with `$'…'` is refused, never decoded."""
    cards = []
    refused = await _check("rm -rf \"$TMPDIR/\"$'\\x2e\\x2e'", cards)
    assert isinstance(refused, dict) and refused["ok"] is False and "$'" in refused["error"] and cards == []


# ── S1-R1 follow-up ───────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", [
    'rm -rf "$TMPDIR/l/"', 'rm -rf "${TMPDIR}/l/"', 'rm -rf "$TMPDIR/"', 'rm -rf "$TMPDIR/r/l"',
    'tar -x -C "$TMPDIR" -f ./a.tar && rm -rf "$TMPDIR/l/"',
    'git clone https://example.com/r.git "$TMPDIR/r" && rm -rf "$TMPDIR/r/l/"',
    'rm -rf "$TMPDIR/."'])
async def test_a_temp_delete_is_go_only_for_one_name_with_no_trailing_slash(gate, command):
    """A: on macOS `rm -rf link/` removes what a link points to, and a deeper path can pass through a link the same line
    plants; only one name under the temp folder, with no trailing slash, goes."""
    cards = []
    await _check(command, cards)
    assert len(cards) == 1, command


async def test_the_cache_path_written_out_follows_the_same_rule(gate, monkeypatch, tmp_path):
    from server.services import run_temp
    cache = "/zz/arslan-cache/commands"
    monkeypatch.setattr(run_temp, "cache_area", lambda workspace, temp=None: cache)
    monkeypatch.setattr(run_temp, "is_lasting_area", lambda path: True)      # a lasting area (#1190 PR 2)

    async def folder():                 # #1190 (PR 2): the cache is the work folder's own area, so it needs one
        return tmp_path
    monkeypatch.setattr(command_gate, "run_folder", folder)
    for command, cards_expected in ((f"rm -rf {cache}/x", 0), (f"rm -rf {cache}/x/", 1), (f"rm -rf {cache}/a/b", 1)):
        cards = []
        await _check(command, cards)
        assert len(cards) == cards_expected, command


async def test_with_no_work_folder_a_delete_in_a_cache_keeps_its_card(gate, monkeypatch):
    """#1190 (PR 2): the cache that goes without a card is the work folder's own area; with no work folder known there
    is none, so a delete there keeps its card (closed)."""
    from server.services import run_temp
    monkeypatch.setattr(run_temp, "cache_area", lambda workspace, temp=None: "/zz/arslan-cache/commands")

    async def folder():
        return None
    monkeypatch.setattr(command_gate, "run_folder", folder)
    cards = []
    await _check("rm -rf /zz/arslan-cache/commands/x", cards)
    assert len(cards) == 1


async def test_a_routed_card_names_a_part_arslan_cant_read(execution_db, gate):
    """B: `unreadable` is dropped once a named rule matched, so the routed card would list only the router; the click
    runs the unread part outside too, so the card says it."""
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-s1r1").command("pbpaste; " + UNREAD_CURL, [], sandbox="outside",
                                                             once=True)
    assert {"screen-clipboard", "unreadable"} <= set(asker.frames[0]["rules"]), asker.frames[0]["rules"]
    cards = []
    await _check("pbpaste; " + UNREAD_CURL, cards)
    assert [c.get("sandbox") for c in cards] == ["outside"]       # routed, never run in the sandbox with no card


# ── #1090 review: changing folder first, a quote or a quoted blank, temp recreated mid-line ──────────────────────────

CACHE = "/zz/arslan-cache/commands"


@pytest.fixture
def cache(monkeypatch, tmp_path):
    """The commands cache at a fixed path, and a real work folder (the reader follows `cd` out of it)."""
    from server.services import run_temp
    monkeypatch.setattr(run_temp, "cache_area", lambda workspace, temp=None: CACHE)
    monkeypatch.setattr(run_temp, "is_lasting_area", lambda path: True)      # a lasting area (#1190 PR 2)
    work = tmp_path / "work"
    work.mkdir()

    async def folder():
        return work
    monkeypatch.setattr(command_gate, "run_folder", folder)
    return CACHE


@pytest.mark.parametrize("command", [
    'tar -x -C "$TMPDIR" -f ./a.tar && cd "$TMPDIR" && rm -rf l/',
    'git clone https://example.com/r.git "$TMPDIR/r" && cd "$TMPDIR/r" && rm -rf l/',
    'cd "$TMPDIR/l" && rm -rf x',
    'cd "$TMPDIR/l" && find ./ -delete',
    f'rm -rf "{CACHE}"/l/',
    f'rm -rf "{CACHE}/l"/y',
    f'rm -rf "{CACHE}/l /"',
    f'tar -x -C "{CACHE}" -f ./a.tar && rm -rf "{CACHE}"/l/',
    'rm -rf "$TMPDIR" && tar -x -C ./ -f ./a.tar && rm -rf "$TMPDIR/x"',      # temp swapped mid-line
    'rm -rf "$TMPDIR" && mkdir -p "$TMPDIR" && rm -rf "$TMPDIR/x"',
    'pushd "$TMPDIR" && rm -rf l/',
])
async def test_no_way_round_the_one_name_rule(gate, cache, command):
    cards = []
    await _check(command, cards)
    assert len(cards) == 1, command


@pytest.mark.parametrize("command", ['rm -rf "$TMPDIR"', 'rm -rf "$TMPDIR/review" && mkdir -p "$TMPDIR/review"',
                                     f"rm -rf {CACHE}/x"])
async def test_the_plain_forms_still_go(gate, cache, command):
    cards = []
    await _check(command, cards)
    assert cards == [], command


@pytest.mark.parametrize("command", [
    '"cd" "$TMPDIR/l" && rm -rf x', 'c"d" "$TMPDIR/l" && rm -rf x', '"c"d "$TMPDIR/l" && rm -rf x',
    'cd"" "$TMPDIR/l" && rm -rf x', '""cd "$TMPDIR/l" && rm -rf x', '"pushd" "$TMPDIR/l" && rm -rf x',
    '( "cd" "$TMPDIR/l" ) && rm -rf x', '"cd" "$TMPDIR/l" && find ./ -delete',
    '"mv" /zz/allowed/x "$TMPDIR/x" && rm -rf "$TMPDIR/x"', '"ln" -s /zz/allowed "$TMPDIR/l" && rm -rf "$TMPDIR/l"'])
async def test_a_quoted_command_name_is_read_as_the_shell_reads_it(gate, cache, command):
    """#1090 review round 2: bash and the reader strip the quotes, so `"cd"` is `cd`."""
    cards = []
    await _check(command, cards)
    assert len(cards) == 1, command


@pytest.mark.parametrize("folders", [(("",), ("elsewhere",)), (("",), ())], ids=["changed", "unknown"])
def test_a_command_not_in_the_work_folder_keeps_its_card(monkeypatch, folders):
    """#1090 review round 2: a second line under the first-word check: whatever changed the folder, a command that
    doesn't run in the work folder (or whose folder the reader can't tell) keeps its card."""
    from server.services import shell_grammar
    reading = shell_grammar.Reading(understood=True, commands=(("true",), ("rm", "-rf", "x")), folders=folders)
    monkeypatch.setattr(shell_grammar, "read", lambda text, **kw: reading)
    assert command_gate._stand_in_words_hold('true && rm -rf "./.arslan-run-temp/x"') is False
