"""v0.1.66 (the user's decision of 2026-12-02): on the phone, Arslan's reason is always its own row ("Arslan says"),
never part of the heading: every card with a why sends it in the frame's `phone.said` (cleaned, one line, at most 300
characters), and a command card's title (`action` on the phone) is the code's reading without it."""
from __future__ import annotations

import pytest

from server.orchestrator import command_gate
from server.services import card_purpose, command_confirm, permissions

WHY = "Ship the fix the user asked for"


class _Asker:
    def __init__(self):
        self.frames: list[dict] = []

    async def __call__(self, frame):
        self.frames.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac"}


@pytest.fixture
def english(monkeypatch):
    async def en():
        return "en"

    async def no():
        return False
    monkeypatch.setattr(card_purpose, "language", en)
    monkeypatch.setattr(command_gate, "_asks_for_everything", no)


async def _frame(command: str, **kw) -> dict:
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-said").command(command, [], why=WHY, **kw)
    return asker.frames[0]


async def test_the_card_that_leaves_the_sandbox_sends_the_reason_as_its_own_row(execution_db, english):
    frame = await _frame("git push origin main", sandbox="outside")
    assert frame["phone"]["said"] == WHY
    assert WHY not in frame["title"] and frame["title"]           # the heading is the code's reading
    assert frame["why"] == WHY                                     # the window's row is unchanged


async def test_a_command_with_no_sandbox_around_it_does_too(execution_db, english):
    frame = await _frame("git push origin main", outside=True)   # a rules card that runs outside (S2a-3 step 5)
    assert frame.get("unsandboxed") and frame["phone"]["said"] == WHY and WHY not in frame["title"]


@pytest.mark.parametrize("kw", [{}, {"remote_host": "zz@192.0.2.1"}], ids=["in the sandbox", "another machine"])
async def test_every_other_command_card_does_too(execution_db, english, kw):
    frame = await _frame("git push origin main", **kw)
    assert frame["phone"]["said"] == WHY and WHY not in frame["title"] and frame["title"]


async def test_a_card_with_no_why_sends_no_said(execution_db, english):
    asker = _Asker()
    with permissions.asking_with(asker):
        await command_confirm.Confirmations("c-said").command("git push origin main", [])
    assert "said" not in (asker.frames[0].get("phone") or {})


async def test_a_card_of_another_kind_with_a_why_sends_it(execution_db):
    """The network card, the apps card, git's settings: their why never was in the title; the phone now shows it."""
    asker = _Asker()
    request = permissions.Request(kind="network", target="network:*", title="Uses the network (curl)",
                                  detail="curl https://example.invalid", why=WHY)
    with permissions.asking_with(asker):
        await permissions.decide(request, permissions.Context("c-said"))
    assert asker.frames[0]["phone"]["said"] == WHY and asker.frames[0]["title"] == "Uses the network (curl)"


@pytest.mark.parametrize("why, said", [
    ("line one\nline two", "line one line two"), ("", None), ("x" * 500, None),
    ("see https://zz-user:FAKE@example.invalid/x", "see https://example.invalid/x")])
def test_said_is_cleaned_one_line_and_cut(why, said):
    frame: dict = {}
    card_purpose.said_on_phone(frame, why)
    got = (frame.get("phone") or {}).get("said")
    if why.startswith("x"):
        assert got is not None and len(got) <= card_purpose.SAID_MAX and "\n" not in got
    else:
        assert got == said, got


def test_it_keeps_the_frames_other_phone_fields():
    frame = {"phone": {"source": "https://example.invalid/x"}}
    card_purpose.said_on_phone(frame, WHY)
    assert frame["phone"] == {"source": "https://example.invalid/x", "said": WHY}


def test_said_loses_bidi_and_zero_width_characters():
    frame: dict = {}
    card_purpose.said_on_phone(frame, "Ship\u202e the\u200b fix\u2066")
    said = frame["phone"]["said"]
    assert said == "Ship the fix", repr(said)
    assert not any(ch in said for ch in "\u202e\u200b\u2066")


def test_said_is_cut_at_exactly_300():
    frame: dict = {}
    card_purpose.said_on_phone(frame, "x" * 500)
    assert len(frame["phone"]["said"]) == card_purpose.SAID_MAX == 300
