"""v0.1.69: which words of a stored message are the user's (`whose_words`)."""
import json
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from server.db.models import ArslanMessage
from server.orchestrator import arslan
from server.services import whose_words
from server.ws import protocol
from tests.server.test_came_in import _clean, app_client, k9b  # noqa: F401 — its fixtures
from tests.server.test_run_command_confirm_flow import _collect_until

#: What web/src/__tests__/came-in.test.tsx reads too: the scripts that write no spaces, and messages with their places.
SHARED = json.loads((Path(__file__).parents[1] / "fixtures" / "whose_words_cases.json").read_text(encoding="utf-8"))
# Chinese, as escapes: "please", "my new address is", "remember", a street and number, "is my address"
PLEASE, MY_ADDRESS, REMEMBER = "\u8bf7", "\u6211\u7684\u65b0\u5730\u5740\u662f", "\u8bb0\u4f4f"
STREET, FULL_STOP = "\u6d77\u68e0\u8def8090\u53f7", "\u3002"


def mixed(*parts: tuple[str, bool]) -> tuple[str, tuple]:
    """A message of these parts (text, pasted), and what the window says of it."""
    text, places = "", []
    for part, pasted in parts:
        if pasted:
            places.append([len(text), len(text) + len(part)])
        text += part
    return text, protocol.came_in({"came_in": "mixed", "pasted_at": places, "content": text})


def his(text: str, places: list | str | None, came_in: str = "mixed", origin: str | None = None) -> list[str]:
    at = json.dumps(places) if isinstance(places, list) else places
    return [text[start:end].strip() for start, end, own in whose_words.spans(text, came_in, at, origin) if own]


def others(text: str, places: list) -> list[str]:
    return [text[a:b].strip() for a, b, own in whose_words.spans(text, "mixed", json.dumps(places)) if not own]


# -- whose the words are ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("came_in, origin, theirs", [
    ("typed", None, True), ("spoken", None, True), ("typed", "phone", True), (None, "phone", True),
    ("pasted", None, False), (None, None, False), ("dictated", None, False), ("", None, False),
    ("pasted", "phone", False), ("mixed", "phone", False), ("Typed", None, False),
])
def test_only_what_is_known_to_be_theirs_is(came_in, origin, theirs):
    assert his("I live in Porto", None, came_in, origin) == (["I live in Porto"] if theirs else [])


@pytest.mark.parametrize("places", [None, "", "[]", "{}", "[[0]]", "[[3, 3]]", "[[4, 2]]", "[[-1, 2]]", "nonsense",
                                    '[["a", 2]]', "7", "[7]"])
def test_a_mixed_message_whose_places_cannot_be_read_is_nobodys(places):
    assert his("Keep this: rent an allotment", places) == []


@pytest.mark.parametrize("line", ["Attached from iPhone: rent an allotment.pdf \u2192 /tmp/rent an allotment.pdf",
                                  f"{arslan.PICTURE_LINE} rent an allotment.png]", f"{arslan.PHONE_FILES_NOTE}]"])
@pytest.mark.parametrize("came_in, places, origin", [
    ("typed", None, None), (None, None, "phone"), ("pasted", None, None), ("mixed", [[0, 4]], None)])
def test_a_files_line_and_what_stands_below_it_are_nobodys(line, came_in, places, origin):
    text = f"Read this\n\n{line}\nand rent an allotment"
    whole = whose_words.spans(text, came_in, json.dumps(places) if places else None, origin)
    assert whole and max(end for _, end, _ in whole) <= len("Read this")


def test_his_words_stand_apart_where_something_else_stood_between():
    text, (came_in, at) = mixed(("I live in ", False), ("Porto", True), (" with my cat\n> a quote", False))
    assert whose_words.words(text, came_in, at) == "I live in\nwith my cat"
    assert whose_words.words("I live in Porto", "typed") == "I live in Porto"
    assert whose_words.words("I live in Porto", None) == whose_words.words("> a quote", "typed") == ""


@pytest.mark.parametrize("text, at, piece", [
    ("Pay 8090 now", (5, 6), "8090"),                       # "8090" pasted over "8080": only the "9" is new
    ("Pay 18,090.50 now", (5, 6), "18,090.50"),
    ("Pay -8090 now", (7, 8), "-8090"), ("Pay $8090 now", (7, 8), "$8090"), ("Pay 80% now", (4, 5), "80%"),
    ("Call 555 010 99 now", (9, 10), "555 010 99"), ("At 12:30 today", (6, 7), "12:30"),
    ("Mail ana@example.net now", (9, 16), "ana@example.net"), ("Ask Ana-Maria today", (8, 13), "Ana-Maria"),
    ("Ask O\u2019Neill today", (6, 11), "O\u2019Neill"), ("Ask Zoe\u0308 today", (4, 7), "Zoe\u0308"),
    ("Ask Jo\u200bAnn today", (7, 10), "Jo\u200bAnn"), ("see note_7 now", (9, 10), "note_7"),
    ("Pay \u0e58\u0e50\u0e59\u0e50 now", (6, 7), "\u0e58\u0e50\u0e59\u0e50"),       # a number in Thai digits is one too
])
def test_a_place_that_cuts_a_word_or_a_number_is_widened_to_all_of_it(text, at, piece):
    assert others(text, [list(at)]) == [piece]
    assert piece not in "".join(his(text, [list(at)]))
    assert "".join(his(text, [list(at)])).replace(" ", "") == text.replace(piece, "", 1).replace(" ", "")


def test_a_piece_that_ends_with_its_word_takes_no_more():
    text = "Remember: Rose Lane 4. Thanks, that is all"
    assert his(text, [[10, 21]]) == ["Remember:", ". Thanks, that is all"]


@pytest.mark.parametrize("letter, stops", [
    *((letter, True) for letters in SHARED["no_spaces"].values() for letter in letters),
    *((letter, False) for letter in SHARED["spaces"])])
def test_it_stops_at_a_script_that_writes_no_spaces(letter, stops):
    """There a word has no end to widen to: his words right beside a paste stay his."""
    text = f"{letter * 2}Rose{letter * 2}"
    assert his(text, [[2, 6]]) == ([letter * 2] * 2 if stops else [])
    assert others(text, [[2, 6]]) == ["Rose" if stops else text]


@pytest.mark.parametrize("places", [[[0, 3], [2, 6]], [[8, 99]], [[0, 3], [8, 19]], [[14, 18], [0, 3]], [[0, 3], [0, 3]]])
def test_with_a_place_that_cannot_be_trusted_nothing_is_theirs(places):
    """Past the text, over another, out of order: the window never says so (ws/protocol.came_in)."""
    assert his("one two three four", places) == []


def test_a_long_run_of_places_is_gone_over_once():
    many = "9" * 4000
    assert his(many, [[at, at + 1] for at in range(0, 4000, 20)]) == []


@pytest.mark.parametrize("came_in", ["typed", "mixed"])
def test_a_line_that_quotes_a_reply_is_nobodys(came_in):
    text = "> Remember Zanzibar\n  > and Porto\nI agree: yes"
    pieces = whose_words.spans(text, came_in, json.dumps([[43, 46]]))
    assert [text[a:b].strip() for a, b, _ in pieces] == (["I agree: yes"] if came_in == "typed" else ["I agree:", "yes"])


def test_a_line_is_one_by_any_line_end():
    text = "I agree\u2028> Remember Zanzibar\u2028yes"
    assert [text[a:b].strip() for a, b, _ in whose_words.spans(text, "typed")] == ["I agree", "yes"]


@pytest.mark.parametrize("case", SHARED["messages"], ids=lambda case: case["name"])
def test_the_places_the_window_says_are_the_ones_read_back(app_client, monkeypatch, case):  # noqa: F811
    """The frame the window sends (its own test holds it to the same text and places), over the socket, to the row the
    call after the turn reads: the same characters at both ends."""
    k9b._wire(monkeypatch, k9b._Model())
    with app_client.websocket_connect("/ws/arslan/places") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": case["sent"], "came_in": "mixed", "pasted_at": case["pasted_at"],
                      **({"images": [{"name": "a.png", "mime_type": "image/png", "data": "AAAA"}]} if case.get("picture") else {})})
        _collect_until(ws, "stream_end")

    async def stored():
        async with app_client.db_maker() as db:
            return (await db.scalars(select(ArslanMessage).where(ArslanMessage.role == "user"))).one()
    row = app_client.portal.call(stored)
    text = arslan.typed_text(row.content)
    pieces = whose_words.spans(text, row.came_in, row.pasted_at, row.source)
    assert text == case["sent"] and (row.content != text) is bool(case.get("picture"))
    assert [text[a:b].strip() for a, b, own in pieces if own] == case["his"]
    assert [text[a:b].strip() for a, b, own in pieces if not own] == case["theirs"]


def test_a_long_message_is_read_quickly():
    lines = "a\n" * 100_000
    began = time.perf_counter()
    pieces = whose_words.spans(lines, "mixed", json.dumps([[at, at + 1] for at in range(0, 200_000, 1000)]))
    assert len(pieces) == 400 and time.perf_counter() - began < 2


def test_the_pasted_places_are_whole_and_all_of_the_message_where_they_are_not_known():
    text = "Look at a.example/x now\n> quoted\nAttached from iPhone: a.pdf \u2192 /x/a.pdf"
    whole = [(0, len(text))]
    assert whose_words.pastes(text, "mixed", "[[8, 13], [14, 40]]") == [(8, 13), (14, 40)]
    assert whose_words.pastes(text, "pasted") == whose_words.pastes(text, "mixed", "[[90000, 90001]]") == whole
    assert whose_words.pastes(text, "pasted", "[[0, 23]]") == [(0, 23)]
    assert whose_words.pastes(text, "typed") == whose_words.pastes(text, "spoken") == whose_words.pastes(text, None) == []
