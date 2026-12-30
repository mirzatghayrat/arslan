"""Which words of a message are the user's own (docs/specs/2026-12-22-saving-notes.md, section 9, cut 2a).

What a message says of itself decides (`ArslanMessage.came_in`, `pasted_at`; `ws/protocol.came_in`): typed or spoken,
it is his; mixed, all but its places is; pasted or not known, nothing is. A message from the iPhone that says nothing is
his by the way it came, until its app says how the text came in. Lines that quote a reply ("> ", web/src/lib/quote.ts)
are nobody's here and are left out, as is all from the first line that names a file or a picture on
(`arslan.split_files`). Not for the sites a message names: there a pasted place is pasted whole, whatever its lines
start with (`pastes`, `net_policy._read`).
What stands in the place of a sentence of a call that the user took back (`memory.UNSAID`) is nobody's either: not
theirs, nor a text of others.
Every place that takes a stored message as the user's words goes through here
(tests/server/test_one_function_says_whose_words.py); what it does with the rest is its own rule.

A place is found by comparing the text before and after a paste, so it may begin or end inside a word: "8090" pasted
over "8080" marks the "9". It is widened to the whole run of letters and digits it stands in, with the signs inside a
number or a name, so that no half of one reads as his. It stops at a letter of a script that writes no spaces: there no
word ends to widen to, and his whole sentence right beside a paste would go with it. A place that doesn't fit the text
makes all of it not his."""
from __future__ import annotations

import json
import unicodedata

#: The ways a message comes in whose words are all the user's.
HIS = ("typed", "spoken")
#: Signs that hold a number together between two digits (one space too), and a word or a name between two letters.
_IN_A_NUMBER = frozenset(".,:;/'- \u00b7\u00a0\u2009\u202f\u2019\u2010\u2011\u2012\u2013\u2212\u066b\u066c\uff0c\uff0e\uff1a")
_IN_A_WORD = frozenset(".'@/\\+-&#%=~\u00b7\u2019\u2010\u2011")
#: The scripts of `WORD` in web/src/lib/cameIn.ts, by how Unicode names their characters, and the sign for a long vowel,
#: which belongs to no one script (so not to the window's either, which asks about whole words). Both suites read
#: tests/fixtures/whose_words_cases.json, so neither list changes alone.
_NO_SPACES = ("CJK ", "IDEOGRAPHIC ", "HANGZHOU ", "HIRAGANA ", "HENTAIGANA ", "KATAKANA ", "HALFWIDTH KATAKANA ",
              "KATAKANA-HIRAGANA ", "HALFWIDTH KATAKANA-HIRAGANA ", "THAI ", "LAO ", "KHMER ",
              "MYANMAR ")


def letter(char: str) -> bool:
    """A letter, a digit, or what belongs to the one before it (an accent, a character that shows nothing)."""
    return char.isalnum() or char == "_" or unicodedata.category(char) in ("Mn", "Mc", "Me", "Cf")


def _inside(text: str, at: int) -> bool:
    """Whether the sign at `at` stands inside a number or a word."""
    if not 0 < at < len(text) - 1:
        return False
    before, after = text[at - 1], text[at + 1]
    return (before.isdigit() and after.isdigit() and text[at] in _IN_A_NUMBER
            or letter(before) and letter(after) and text[at] in _IN_A_WORD)


def _sign(char: str) -> bool:
    """A sign that changes the number it stands beside."""
    return char in "+-\u2212%\u2030\u00b0" or unicodedata.category(char) == "Sc"


def _one_run(text: str, at: int, outside: int) -> bool:
    """Whether the characters on both sides of `at` belong to one word or number, so that a place that ends there takes
    the one `outside` it too."""
    if not 0 < at < len(text):
        return False
    before, after = text[at - 1], text[at]
    ends = letter(text[outside]) and unicodedata.name(text[outside], "").startswith(_NO_SPACES)
    return (before.isdigit() and after.isdigit()
            or not ends and all(letter(text[i]) or _inside(text, i) for i in (at - 1, at))
            or _sign(before) and after.isdigit() or before.isdigit() and _sign(after))


def cuts_a_word(text: str, at: int) -> bool:
    """Whether `at` stands inside a word or a number. Never beside a letter of a script that writes no spaces."""
    return _one_run(text, at, at) and _one_run(text, at, at - 1)


def _places(text: str, pasted_at: str | None) -> list[tuple[int, int]]:
    """The places as the message names them. Places that can't be read, stand out of order or past the end: all of the
    text."""
    try:
        places = [(int(start), int(end)) for start, end in json.loads(pasted_at or "")]
    except (TypeError, ValueError):
        places = []
    ends = [0, *(end for _, end in places)]
    if not places or ends[-1] > len(text) or any(not last <= start < end for last, (start, end) in zip(ends, places)):
        return [(0, len(text))]
    return places


def widened(text: str, places: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The places, each to the ends of the run it stands in."""
    out, done = [], 0                                # no character is gone over twice, however many places a run holds
    for start, end in places:
        while start > done and _one_run(text, start, start - 1):
            start -= 1
        end = max(end, done)
        while _one_run(text, end, end):
            end += 1
        out.append((start, end))
        done = end
    return out


def spans(text: str, came_in: str | None, pasted_at: str | None = None, source: str | None = None
          ) -> list[tuple[int, int, bool]]:
    """`text` (a message as it was sent, or as it is stored) in pieces, in order: from, to, and whether they are the user's
    words. Without the lines that quote a reply, the files' lines and the pieces that hold nothing but space."""
    from server.orchestrator.arslan import typed_text
    from server.orchestrator.memory import UNSAID
    if text == UNSAID:
        return []
    if came_in in HIS or (came_in is None and source == "phone"):
        places = []
    else:
        places = widened(text, _places(text, pasted_at))
    out: list[tuple[int, int, bool]] = []

    def add(start: int, end: int, his: bool) -> None:
        if start >= end:
            return
        if out and out[-1][1:] == (start, his):
            out[-1] = (out[-1][0], end, his)
        else:
            out.append((start, end, his))
    at = place = 0
    for line in text[:len(typed_text(text))].splitlines(keepends=True):       # the places are held against all of it
        end = at + len(line)
        while at < end and not line.lstrip().startswith(">"):
            while place < len(places) and places[place][1] <= at:
                place += 1
            start, stop = places[place] if place < len(places) else (end, end)
            to = min(start if at < start else stop, end)
            add(at, to, at < start)
            at = to
        at = end
    return [piece for piece in out if text[piece[0]:piece[1]].strip()]


def pastes(text: str, came_in: str | None, pasted_at: str | None = None) -> list[tuple[int, int]]:
    """Where the text that came in otherwise than from the user stands, whole and not widened: all of the message where
    the places aren't known. None in a message that is the user's, or that doesn't say."""
    return [] if came_in in (*HIS, None) else _places(text, pasted_at)


def words(text: str, came_in: str | None, pasted_at: str | None = None, source: str | None = None) -> str:
    """The user's words in `text` and nothing else, for a reader that judges or quotes them: a line apart where something
    else stood between."""
    return "\n".join(text[start:end].strip() for start, end, his in spans(text, came_in, pasted_at, source) if his)


def part(text: str, came_in: str | None, pasted_at: str | None = None, source: str | None = None, *,
         his: bool = True) -> str:
    """`text` with only the user's words in it, or only the others (`his` False): a sign that belongs to no word stands
    for each character of the rest, so nothing on its two sides reads as one."""
    out = [char if char.isspace() else "\N{REPLACEMENT CHARACTER}" for char in text]
    for start, end, own in spans(text, came_in, pasted_at, source):
        if own is his:
            out[start:end] = text[start:end]
    return "".join(out)
