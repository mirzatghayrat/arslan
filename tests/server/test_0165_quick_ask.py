"""v0.1.65 quick ask: the hand-off names the phone's button in the reply's language only, and my_status is a
quick tool (decision A4), so "How is my Mac doing?" is answered from it instead of handed off.

v0.1.64's note named both 「新对话」 and "New conversation", and an English reply on an English iPhone carried the
Chinese label.
"""
import re

from server.orchestrator import arslan
from tests.server.test_0164_attach_resident import QUICK_ID, _capture, _store

CJK = re.compile(r"[　-〿぀-ヿ一-鿿＀-￯]")


async def _quick_turn(db, monkeypatch, message):
    await _store(db, QUICK_ID, "quick")
    seen = _capture(monkeypatch)
    await arslan._handle_answer(QUICK_ID, message, lambda e: None, source="phone")
    return seen


async def test_an_english_quick_turn_has_no_cjk_in_its_guidance(execution_db, monkeypatch):
    seen = await _quick_turn(execution_db, monkeypatch, "send me a screenshot of my desktop")
    assert '"New conversation"' in seen["notes"]
    assert not CJK.search(seen["notes"]), CJK.findall(seen["notes"])


async def test_a_chinese_quick_turn_names_only_the_chinese_button(execution_db, monkeypatch):
    seen = await _quick_turn(execution_db, monkeypatch, "帮我截个屏发过来")
    assert "「新对话」" in seen["notes"] and "New conversation" not in seen["notes"]


def test_the_note_follows_the_reply_language():
    assert arslan.quick_note("Chinese") != arslan.quick_note("English")
    assert not CJK.search(arslan.quick_note("Spanish"))  # a language without its own label gets the English one


async def test_how_is_my_mac_doing_can_call_my_status(execution_db, monkeypatch):
    seen = await _quick_turn(execution_db, monkeypatch, "How is my Mac doing?")
    assert "my_status" in seen["shown"] and "my_status" in seen["callable"]
    assert "use_tool" not in seen["callable"] and "find_tools" not in seen["callable"]
    assert "my_status" in seen["notes"]
