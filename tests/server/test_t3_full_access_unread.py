"""T3 (v0.1.66-beta.4, the user's decision of 2026-12-12; trust principle "Full access = the trust model"): under Full
access a command Arslan can't read (its one rule `unreadable`) runs with no card, still in the sandbox, under the
sandbox's usual network rules for such a command (judged by destination at the proxy, `UNREAD_ONLINE_NOTE`).

Before T3 it took the `unreadable` card wherever the working folder was home or held it, a card `hard_rules.never_auto`
keeps from the mode, so Full access asked it every time (29 such cards in the user's own data). Nothing else changes:
"Ask every step" and the default mode keep the card there; a named rule beside `unreadable` still asks. Asking to leave
the sandbox (D2) and a sandbox that can't start still go through the card's own decision, which Full access has answered
since #1353 (test_1353_full_access_unread_outside.py)."""
import pytest

from server.orchestrator import command_gate, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, permission_store, permissions, terminal_exec, terminal_policy
from tests.server.test_s5a_permission_modes import _set

CONV = "c-t3"
#: Its one rule is `unreadable` (a command hidden in an option's value), and it writes nothing that runs later.
UNREAD = "tar -xf a.tar --to-command=true"
#: The product's own reading of where the working folder is, before the fixture stands in for it.
_REAL_WHERE = command_gate._where_the_work_folder_is


class _Exec:
    key = "run_command"

    def __init__(self):
        self.runs: list[dict] = []

    async def execute(self, args):
        self.runs.append({"outside": terminal_exec.OUTSIDE_SANDBOX.get(), "offline": terminal_exec.OFFLINE.get()})
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": "", "sandbox": "workspace"}


@pytest.fixture(autouse=True)
def _fresh(execution_db, monkeypatch):
    permission_store._reset_for_tests()
    permissions._reset_for_tests()
    command_sandbox._reset_for_tests()

    async def on():
        return True

    async def holds_home():          # the condition that showed the card: the working folder is home or holds it
        return True

    async def at_home():             # and it is known to: home itself (an unknown folder is `test_..._unknown_...`)
        return "home"
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", on)
    monkeypatch.setattr(command_gate, "_work_folder_holds_home", holds_home)
    monkeypatch.setattr(command_gate, "_where_the_work_folder_is", at_home)
    yield
    command_sandbox._reset_for_tests()


async def _run(monkeypatch, args, mode):
    await _set(CONV, mode)
    ex, cards = _Exec(), []
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", ex)

    async def card(command, argv, **kw):
        cards.append(kw)
        return False                   # a card shown is declined: nothing it would let run runs

    async def surface(frame):
        cards.append({"frame": frame.get("perm_kind")})
        return {"approved": False, "scope": None, "note": "", "by": "mac", "call_id": frame["call_id"]}

    async def resolve():
        return [{"key": "run_command", "description": "run"}]
    with permissions.asking_with(surface):
        result = await tool_loop._run_tool("run_command", args, "{}", ToolTurn(
            resolve_tools=resolve, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[],
            confirm_command=card, conversation_id=CONV))
    return result, ex.runs, cards


def test_the_command_is_unreadable_alone():
    assert terminal_policy.ask_rules(UNREAD) == {terminal_policy.UNREADABLE}
    assert terminal_policy.run_later_targets(UNREAD) == []


async def test_under_full_access_an_unread_command_runs_with_no_card_in_the_sandbox(monkeypatch):
    result, runs, cards = await _run(monkeypatch, {"command": UNREAD}, "full_access")
    assert cards == [] and runs == [{"outside": False, "offline": runs[0]["offline"]}], (result, cards)
    assert "ran_outside_sandbox" not in result


@pytest.mark.parametrize("mode", ["ask_risky", "ask"])
async def test_the_other_modes_keep_the_card(monkeypatch, mode):
    result, runs, cards = await _run(monkeypatch, {"command": UNREAD}, mode)
    assert len(cards) == 1 and runs == [], (result, cards)


async def test_under_full_access_a_named_rule_beside_it_still_asks(monkeypatch):
    result, runs, cards = await _run(monkeypatch, {"command": f"{UNREAD} && git push origin main"}, "full_access")
    assert len(cards) == 1 and runs == [], (result, cards)


async def test_under_full_access_asking_to_leave_the_sandbox_still_takes_its_cards_decision(monkeypatch):
    """The gate never lets a command out by itself: the outside card is decided (`command_confirm`, stood in for here),
    and only there does the mode answer it (#1353)."""
    result, runs, cards = await _run(monkeypatch, {"command": UNREAD, "outside_sandbox": True, "why": "w"},
                                     "full_access")
    assert [c.get("sandbox") for c in cards] == ["outside"] and runs == [], (result, cards)


async def test_under_full_access_with_no_sandbox_it_still_takes_its_cards_decision(monkeypatch):
    monkeypatch.setattr(command_sandbox, "available", lambda: False)
    result, runs, cards = await _run(monkeypatch, {"command": UNREAD}, "full_access")
    assert len(cards) == 1 and runs == [], (result, cards)


async def test_under_full_access_a_working_folder_that_cant_be_told_still_asks(monkeypatch):
    """The cloud audit of #1303: T3 lifts the card for a working folder known to be home or to hold it, never for one
    that can't be told (no folder, or one that can't be read), which may be anything: that branch stays fail-closed."""
    async def unknown():
        return None
    monkeypatch.setattr(command_gate, "_where_the_work_folder_is", unknown)
    result, runs, cards = await _run(monkeypatch, {"command": UNREAD}, "full_access")
    assert len(cards) == 1 and runs == [], (result, cards)


async def test_no_working_folder_or_an_unreadable_one_cant_be_told(monkeypatch, tmp_path):
    """`_where_the_work_folder_is` itself: None for no folder and for one it can't read, as `_work_folder_holds_home`
    counts both as home."""
    from pathlib import Path
    monkeypatch.setattr(command_gate, "_where_the_work_folder_is", _REAL_WHERE)      # the fixture's stand-in out
    answers = {"none": None, "broken": RuntimeError("unreadable"), "home": Path.home(), "elsewhere": tmp_path}
    for name, answer in answers.items():
        async def folder(db, answer=answer):
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(command_gate, "_folder_for_run", folder)
        expected = name if name in ("home", "elsewhere") else None
        assert await command_gate._where_the_work_folder_is() == expected, name

