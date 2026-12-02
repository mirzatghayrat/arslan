"""v0.1.66 (the user's decision of 2026-12-02): a card for a command already let out of the sandbox (a stored "In this
conversation", the sandbox setting off, seatbelt unable to start) is marked `unsandboxed`, so the window leads with the
code's reading of the command and puts the model's reason under "Arslan says", as on the card that leaves the sandbox
(#1080). The gate says so (`let_out`); a command in the sandbox isn't marked."""
from __future__ import annotations


import pytest

from server.orchestrator import command_gate
from server.orchestrator.turn_state import ToolTurn
from server.services import card_purpose, command_sandbox, net_policy, permissions


def _turn(cards):
    async def card(*args, **kw):
        cards.append(kw)
        return False
    return ToolTurn(resolve_tools=None, emit=lambda frame: None, tool_timeout_s=5, tool_trace=[], convo=[],
                    confirm_command=card, conversation_id="c-let-out")


@pytest.fixture
def gate(monkeypatch):
    async def yes():
        return True

    async def no():
        return False

    async def nothing(*_a, **_kw):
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


async def _card(command: str) -> dict:
    cards = []
    await command_gate.check("run_command", {"command": command, "why": "ship it"}, _turn(cards))
    assert len(cards) == 1, cards
    return cards[0]


async def test_in_the_sandbox_the_card_isnt_marked(gate):
    assert "let_out" not in await _card("git push origin main")


@pytest.mark.parametrize("how", ["the sandbox setting off", "seatbelt can't start", "a stored grant"])
async def test_a_command_already_let_out_marks_its_card(gate, how):
    async def no():
        return False

    async def grant(*_a, **_kw):
        return object()
    if how == "the sandbox setting off":
        gate.setattr(command_gate, "_sandbox_enabled", no)
    elif how == "seatbelt can't start":
        gate.setattr(command_sandbox, "available", lambda: False)
    else:
        gate.setattr(command_gate, "_outside_grant", grant)
    assert (await _card("git push origin main")).get("let_out") is True


class _Asker:
    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac"}


@pytest.mark.parametrize("let_out", [True, False])
async def test_the_frame_carries_it(execution_db, gate, let_out):
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-let-out").command("git push origin main", [], why="ship it",
                                                                let_out=let_out)
    assert bool(asker.frames[0].get("unsandboxed")) is let_out, asker.frames[0]


def test_the_windows_confirm_command_hands_let_out_on():
    import ast
    from pathlib import Path
    tree = ast.parse(Path("server/ws/arslan.py").read_text())
    [shell] = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "confirm_command"]
    [call] = [n for n in ast.walk(shell) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "command"]
    assert {k.arg: ast.unparse(k.value) for k in call.keywords}.get("let_out") == "let_out"




async def test_a_let_out_card_is_read_and_titled_as_running_outside(execution_db, gate):
    """#1097 review: `let_out` reads the command as running outside (as `outside` does), so the phone's heading says
    so first ("No sandbox · …") and the rules read the outside way."""
    from server.services import command_confirm
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-let-out").command("git push origin main", [], why="ship it",
                                                                let_out=True)
    frame = asker.frames[0]
    assert frame["title"].startswith("No sandbox · ") and frame["unsandboxed"] is True, frame["title"]
