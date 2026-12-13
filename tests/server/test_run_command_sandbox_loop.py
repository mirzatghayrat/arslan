"""Leaving the sandbox is a click (0.1.51 P3): the model asks with a reason, and the card that carries it. Since
v0.1.66-beta.4 (the user's decision D2) that is the one way out: the card answers for this call only, and a grant for
the rest of a conversation (S4a's, tests/server/test_s4a_outside_remote.py) is no longer read. A stop itself shows no
card: it goes back to the model."""
import pytest

from server.orchestrator import tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.services import command_sandbox, terminal_exec
from server.orchestrator import command_gate


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    command_sandbox._reset_for_tests()

    async def no():
        return False

    async def yes():
        return True
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)
    monkeypatch.setattr(command_gate, "_sandbox_enabled", yes)
    # S2a-2 (R4): layer ③ runs with no card only where the sandbox can start; these tests are about
    # what happens after it starts, on every platform.
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    yield
    command_sandbox._reset_for_tests()


class _Exec:
    """Stand-in executor: 'stopped by the sandbox' unless the loop let it out."""
    key = "run_command"

    def __init__(self, stop=True):
        self.stop = stop
        self.outside: list[bool] = []

    async def execute(self, args):
        out = terminal_exec.OUTSIDE_SANDBOX.get()
        self.outside.append(out)
        if self.stop and not out:
            return {"ok": False, "exit_code": 1, "stdout": "", "stderr": "operation not permitted: /x",
                    "sandbox": "workspace", "sandbox_denied": True, "note": "stopped"}
        return {"ok": True, "exit_code": 0, "stdout": "done", "stderr": "", "sandbox": "off" if out else "workspace"}


class _Cards:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    async def __call__(self, command, argv, **kw):
        self.calls.append({"command": command, **kw})
        return self.answers.pop(0) if self.answers else False


async def _resolve():
    return [{"key": "run_command", "description": "run"}]


async def _dispatch(monkeypatch, args, *, executor, cards=None, cid="c1"):
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", executor)
    return await tool_loop._run_tool(
        "run_command", args, "{}", ToolTurn(resolve_tools=_resolve, emit=lambda e: None, tool_timeout_s=5,
        tool_trace=[], convo=[], confirm_command=cards, conversation_id=cid))


async def test_a_stopped_command_goes_back_to_the_model_with_no_card(monkeypatch):
    """The calibration of 2026-11-07: a denial goes back to the model to find another way. Layer ③ runs in the sandbox
    with no card (S2a-2), and a stop shows none either."""
    ex, cards = _Exec(), _Cards(True)
    r = await _dispatch(monkeypatch, {"command": "ls"}, executor=ex, cards=cards)
    assert ex.outside == [False] and cards.calls == []
    assert r["ok"] is False and r["sandbox_denied"] is True and "ran_outside_sandbox" not in r


async def test_after_a_stop_leaving_is_the_models_own_request_with_its_reason(monkeypatch):
    ex, cards = _Exec(), _Cards(True)
    await _dispatch(monkeypatch, {"command": "ls"}, executor=ex, cards=cards)
    r = await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True, "why": "it writes to ~/Library"},
                        executor=ex, cards=cards)
    assert [(c.get("sandbox"), c.get("why")) for c in cards.calls] == [("outside", "it writes to ~/Library")]
    assert ex.outside == [False, True] and r["ran_outside_sandbox"] is True


@pytest.mark.parametrize("why", [None, "", "   ", "\u00a0", "\u200b", "\u202e", "\u2800", "\ufeff", "\U000e0041",
                                 "\u3164", " \u200b\u202e "],
                         ids=["missing", "empty", "blank", "nbsp", "zero-width", "bidi", "braille-blank", "bom", "tag",
                              "hangul-filler", "mixed"])
async def test_asking_to_leave_needs_a_reason_the_user_can_read(monkeypatch, why):
    """What the card would show decides: a reason of invisible characters only is no reason."""
    ex, cards = _Exec(stop=False), _Cards(True)
    args = {"command": "ls", "outside_sandbox": True, **({} if why is None else {"why": why})}
    r = await _dispatch(monkeypatch, args, executor=ex, cards=cards)
    assert cards.calls == [] and ex.outside == []
    assert r["ok"] is False and "why" in r["error"]


async def test_the_card_gets_the_reason_as_the_user_will_read_it(monkeypatch):
    ex, cards = _Exec(stop=False), _Cards(True)
    await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True, "why": "\u202e it \u200bwrites to ~/Library "},
                    executor=ex, cards=cards)
    assert cards.calls[0]["why"] == "it writes to ~/Library" and ex.outside == [True]


async def _turn_of(monkeypatch, *steps, cards):
    """Steps of one turn, with its outside-content mark: what `_network_card_due` reads for the next card."""
    from server.orchestrator import untrusted
    monkeypatch.setitem(tool_loop.EXECUTORS, "run_command", _Exec(stop=False))
    token = untrusted.track_turn()
    convo: list = []
    try:
        results = [await tool_loop._run_tool(
            "run_command", args, "{}", ToolTurn(resolve_tools=_resolve, emit=lambda e: None, tool_timeout_s=5,
            tool_trace=[], convo=convo, confirm_command=cards, conversation_id="c1")) for args in steps]
        return results, convo, untrusted.external_seen()
    finally:
        untrusted.end_turn(token)


NETWORK_LOOKING = "curl -s http://127.0.0.1:9/"


async def test_a_request_with_no_reason_is_the_hosts_own_words_and_reads_nothing_from_outside(monkeypatch):
    """Nothing ran, so the turn hasn't read outside content, and the next command isn't asked about the network
    because of it. The error is Arslan's own, so it isn't framed as data, as the schema refusal's isn't."""
    from server.orchestrator import untrusted
    cards = _Cards(True)
    args = {"command": NETWORK_LOOKING, "outside_sandbox": True}
    results, convo, seen = await _turn_of(monkeypatch, args, cards=cards)
    assert seen is False and "why" in results[0]["error"]
    assert untrusted.TOOL_OPEN not in str(convo[-1]) and untrusted.DELIM_OPEN not in str(convo[-1])
    assert "outside_sandbox needs a why" in str(convo[-1])
    _, _, seen = await _turn_of(monkeypatch, args, {**args, "why": "it has to reach the service"}, cards=cards)
    assert cards.calls[-1]["why"] == "it has to reach the service" and "network" not in cards.calls[-1]
    assert seen is True                                 # the control: the command that did run counts as before


async def test_without_a_window_a_stop_is_final(execution_db, monkeypatch):
    """A turn with someone to ask but no card callback: the sandbox's stop stands. (A run with nobody to ask at
    all, a scheduled one, runs no command since v0.1.63: test_scheduled_run_no_command.)"""
    from server.services import permissions

    async def no_card(frame):
        raise AssertionError("no card in this test")
    ex = _Exec()
    with permissions.asking_with(no_card):
        r = await _dispatch(monkeypatch, {"command": "ls"}, executor=ex, cards=None)
    assert ex.outside == [False] and r["sandbox_denied"] is True


async def test_asking_up_front_takes_one_card_that_covers_the_command_too(monkeypatch):
    ex, cards = _Exec(stop=False), _Cards(True)
    r = await _dispatch(monkeypatch, {"command": "rm old.dmg", "outside_sandbox": True,
                                      "why": "clean up Downloads"}, executor=ex, cards=cards)
    assert len(cards.calls) == 1                   # rm would card anyway: still ONE card
    assert cards.calls[0]["sandbox"] == "outside" and cards.calls[0]["why"] == "clean up Downloads"
    assert ex.outside == [True] and r["ran_outside_sandbox"] is True


async def test_asking_up_front_always_cards_even_a_harmless_command(monkeypatch):
    ex, cards = _Exec(stop=False), _Cards(False)
    r = await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True, "why": "w"}, executor=ex, cards=cards)
    assert cards.calls[0]["sandbox"] == "outside"
    assert ex.outside == [] and r["ok"] is False and "declined" in r["error"]


async def test_asking_up_front_without_a_window_is_refused(monkeypatch):
    ex = _Exec(stop=False)
    r = await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True}, executor=ex, cards=None)
    assert ex.outside == [] and r["ok"] is False and "nobody to ask" in r["error"]  # S1 (U14 c): a scheduled run's refusal says what decide() says


async def test_a_stored_conversation_grant_no_longer_lets_a_command_out(execution_db, monkeypatch):
    """v0.1.66-beta.4 (D2): a grant stored before (the old "In this conversation") lets nothing out. The command starts
    in the sandbox; asking to leave shows the outside card again, this time only."""
    from server.db import session as db_session
    from server.services import permission_store
    async with db_session.AsyncSessionLocal() as db:
        await permission_store.add_grant(db, "c1", "", "outside", "*", call_id="card-1")
        await db.commit()
    ex, cards = _Exec(), _Cards()
    r = await _dispatch(monkeypatch, {"command": "ls"}, executor=ex, cards=cards, cid="c1")
    assert ex.outside == [False] and "ran_outside_sandbox" not in r and cards.calls == []
    ex, cards = _Exec(stop=False), _Cards(True)
    r = await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True, "why": "w"}, executor=ex, cards=cards,
                        cid="c1")
    assert [c.get("sandbox") for c in cards.calls] == ["outside"] and ex.outside == [True]


async def test_with_the_sandbox_switched_off_nothing_about_it_asks(monkeypatch):
    async def off():
        return False
    monkeypatch.setattr(command_gate, "_sandbox_enabled", off)
    ex, cards = _Exec(), _Cards(True)
    r = await _dispatch(monkeypatch, {"command": "ls", "outside_sandbox": True}, executor=ex, cards=cards)
    assert all(c.get("sandbox") is None for c in cards.calls)
    assert ex.outside == [False] and "ran_outside_sandbox" not in r


def test_the_card_frame_says_which_sandbox_question_it_is():
    from server.ws import protocol
    f = protocol.propose_run_command("id", "mv a b", [], reason="", sandbox="outside", why="w" * 400)
    assert f["sandbox"] == "outside" and len(f["why"]) == 300
    assert "sandbox" not in protocol.propose_run_command("id", "ls", [])
    assert "sandbox" not in protocol.propose_run_command("id", "ls", [], sandbox="sideways")


def _window(frames: list, approve: bool):
    """Every window on the conversation, played by the test: it keeps each card a job shows and
    answers it (0.1.61: a job's cards are its BroadcastAsker's, not `approvals.ask`)."""
    from server.services import approvals

    def window(frame):
        if frame["type"].startswith("propose_"):
            frames.append(frame)
            approvals.answer({"type": ("confirm_" if approve else "cancel_") + frame["type"].removeprefix("propose_"),
                              "call_id": frame["call_id"], "remember": True})
    return window


async def test_a_background_job_asks_with_a_card_and_a_bare_yes_grants_nothing(execution_db, monkeypatch):
    """A yes that names no scope (an old client's "remember") is the card's first choice, this time."""
    from server.services import approvals, run_registry
    frames = []
    monkeypatch.setattr(run_registry, "make_emit", lambda cid: _window(frames, True))
    job = approvals.JobConfirmations("c9")
    assert await job.command("mv a ~/b", [], sandbox="outside") is True
    assert frames[0]["sandbox"] == "outside" and frames[0]["options"] == ["once"]        # D2: this call only
    from sqlalchemy import select
    from server.db.models import PermissionGrant
    async with execution_db() as db:
        assert (await db.execute(select(PermissionGrant))).scalars().all() == []
