"""From an English sentence to the sounds that the voice on this Mac is given: the one place where figures, times and dates
become words, and words become sounds.

The sounds of a word are the publisher's own, from the lists that come with the voice. What has no entry there is written
out, by rule only: an ending on a word that has one, capitals as letters, words joined by a hyphen or a dot apart. For
anything else there is no sound, and then for the whole sentence none, since he would hear one with a hole in it: the gate
puts it on the screen. There is no list of words of our own, but for one name."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path

#: As many as the voice takes in one go.
LONGEST = 500
#: The name, which no list has.
_NAME = tuple("ˈɑɹslɑn")

# ── figures ──────────────────────────────────────────────────────────────────

_LOW = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NTH = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
        "twelve": "twelfth"}
_MONTHS = "January February March April May June July August September October November December".split()
_MONEY = {"$": "dollar", "€": "euro", "£": "pound", "¥": "yuan"}

_DATE = re.compile(r"(?<![\d-])(\d{4})-(\d\d?)-(\d\d?)(?![\d-])")
_CLOCK = re.compile(r"(?<![\d:.])(\d\d?):([0-5]\d)(?![\d:])(\s*[AaPp]\.?[Mm]\b)?")
#: Not a figure beside a colon that made no time ("16:9"): it stays as it is, and so has no sound.
_FIGURE = re.compile(r"(?<!\d:)(?<!\d:\d)(?P<minus>(?<![\w.])-)?(?P<money>[$€£¥])?(?P<whole>\d{1,3}(?:,\d{3})+(?!\d)|\d++)(?P<rest>(?:\.\d++)*)"
                     r"(?P<tail>(?:st|nd|rd|th)\b|\s*%|\s*°[CF]?)?(?!\d*:\d)")
_RANGE = re.compile(r"(?<![\d.,-])([1-9]\d{0,3})\s*[-–]\s*([1-9]\d{0,3})(?![\d.,-])")
#: So many figures one after the other are read out; more are on the screen.
_READ_OUT = 40


def _number(n: int) -> str:
    if n < 100:
        return _LOW[n] if n < 20 else _TENS[n // 10 - 2] + (" " + _LOW[n % 10] if n % 10 else "")
    size, name = next(s for s in ((10**9, "billion"), (10**6, "million"), (1000, "thousand"), (100, "hundred")) if n >= s[0])
    return f"{_number(n // size)} {name}" + (" " + _number(n % size) if n % size else "")


def _nth(n: int) -> str:
    *front, last = _number(n).split()
    return " ".join([*front, _NTH.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")])


def _year(n: int) -> str:
    if n % 1000 < 10 or not 1100 <= n < 2100 or 2000 <= n < 2010:
        return _number(n)
    return f"{_number(n // 100)} " + ("hundred" if not n % 100 else ("oh " if n % 100 < 10 else "") + _number(n % 100))


def _one_by_one(digits: str) -> str:
    return " ".join(_LOW[int(c)] for c in digits)


def _date(m: re.Match) -> str:
    year, month, day = m[1], int(m[2]), int(m[3])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return m[0]
    return f"{_MONTHS[month - 1]} {_nth(day)}, {_year(int(year))}"


def _clock(m: re.Match) -> str:
    hour, minute, half = int(m[1]), int(m[2]), (m[3] or "").strip().replace(".", "").upper()
    if hour > 23:
        return m[0]
    said = _number(hour)
    if minute:
        said += (" oh " if minute < 10 else " ") + _number(minute)
    elif not half:
        said += " o'clock" if 1 <= hour <= 12 else " hundred"
    return f"{said} {half}".strip()


def _figure(m: re.Match) -> str:
    whole, rest, tail = m["whole"], m["rest"], (m["tail"] or "").strip()
    if len(whole) + len(rest) > _READ_OUT:
        return m[0]
    digits, n = whole.replace(",", ""), int(whole.replace(",", ""))
    alone = not (rest or tail or m["money"] or m["minus"])
    one_by_one = len(digits) > 1 and digits[0] == "0" or "," not in whole and len(digits) > 6 or n >= 10**12
    if tail in ("st", "nd", "rd", "th"):
        return _nth(n)
    said = _one_by_one(digits) if one_by_one else _year(n) if alone and len(digits) == 4 and "," not in whole else _number(n)
    unit = _MONEY.get(m["money"] or "")
    if unit and re.fullmatch(r"\.\d\d", rest):            # with cents, as one says a price
        said, cents = f"{said} {unit}" + ("" if n == 1 or m['money'] == "¥" else "s"), int(rest[1:])
        said += f" and {_number(cents)} " + ("fen" if m["money"] == "¥" else "pence" if m["money"] == "£" else "cents") if cents else ""
    else:
        for part in re.findall(r"\.(\d+)", rest):
            said += " point " + _one_by_one(part)
        if unit:
            said += f" {unit}" + ("" if n == 1 and not rest or m["money"] == "¥" else "s")
    if tail == "%":
        said += " percent"
    elif tail:
        said += " degree" + ("" if n == 1 and not rest else "s")
    return ("minus " if m["minus"] else "") + said


def words(text: str) -> str:
    """The sentence with its figures in words, and with one kind of each mark."""
    text = unicodedata.normalize("NFKC", text.replace("…", "\0")).replace("\0", "…").replace("’", "'")
    text = _DATE.sub(lambda m: _apart(m, _date(m)), text)
    text = _CLOCK.sub(lambda m: _apart(m, _clock(m)), text)
    text = _RANGE.sub(lambda m: f"{m[1]} to {m[2]}", text)
    return _FIGURE.sub(lambda m: _apart(m, _figure(m)), text)


def _apart(m: re.Match, said: str) -> str:
    """No figure grows together with the letters beside it: "8GB", "v2"."""
    if said == m[0]:
        return said
    before, after = m.string[m.start() - 1:m.start()], m.string[m.end():m.end() + 1]
    return (" " if before.isalnum() else "") + said + (" " if after.isalnum() else "")


# ── the sounds of an English word that has no entry ──────────────────────────

_HISS, _DULL = frozenset("szʃʒʧʤ"), frozenset("ptkfθ")
_VOWELS = frozenset("aeiouæɑɐɒɔəɛɜɪʊʌAIOWYᵻɹ")
_Sounds = tuple[str, ...]


def _soft(p: _Sounds) -> _Sounds:
    """Before a vowel, as the publisher writes it: a t between vowels is a flap, and the small vowel before l goes."""
    if p[-1] == "t" and len(p) > 1 and p[-2] in _VOWELS:
        return (*p[:-1], "ɾ")
    return (*p[:-2], "l") if p[-2:] == ("ᵊ", "l") else p


def _s(p: _Sounds) -> _Sounds:
    return p + (("ᵻ", "z") if p[-1] in _HISS else ("s",) if p[-1] in _DULL else ("z",))


def _ed(p: _Sounds) -> _Sounds:
    return (*_soft(p), "ᵻ", "d") if p[-1] in "tdɾ" else (*p, "t") if p[-1] in _DULL or p[-1] in "sʃʧ" else (*p, "d")


def _ing(p: _Sounds) -> _Sounds:
    return (*_soft(p), "ɪ", "ŋ")


def _stems(w: str) -> Iterator[tuple[str, Callable[[_Sounds], _Sounds]]]:
    """What the word may be an ending on, the likeliest first."""
    if w.endswith("'s"):
        yield w[:-2], _s
        return
    if w.endswith("s'"):
        yield w[:-1], tuple
        yield w[:-2], _s
        return
    if w.endswith("ies") and len(w) > 4:
        yield w[:-3] + "y", _s
    if w.endswith(("ses", "xes", "zes", "ches", "shes")):
        yield w[:-2], _s
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        yield w[:-1], _s
    for end, rule in (("ed", _ed), ("ing", _ing)):
        stem = w[:-len(end)]
        if not w.endswith(end) or len(stem) < 3:
            continue
        if end == "ed" and stem[-1] == "i":
            yield stem[:-1] + "y", rule
        if stem[-1] == stem[-2] and stem[-1] in "bdglmnprt":
            yield stem[:-1], rule
        with_e = stem[-1] not in "aeiou" and stem[-2] in "aeiou" and stem[-3] not in "aeiou"
        yield (stem + "e" if with_e else stem), rule
        yield (stem if with_e else stem + "e"), rule


# ── a sentence ───────────────────────────────────────────────────────────────

_PIECE = re.compile(r"(?P<en>[A-Za-zÀ-ɏ]+(?:['-][A-Za-zÀ-ɏ]+)*(?:(?<=s)')?)|(?P<dot>(?<=[A-Za-z])\.(?=[A-Za-z]))"
                    r"|(?P<space>\s+)|(?P<mark>.)", re.DOTALL)
_MARKS = {"–": "—", "“": '"', "”": '"'}
_STOPS = frozenset(",;:.!?…—")
#: These say something, but not to the voice: without a word for them the sentence is on the screen.
_MEANT = frozenset("/%#@&*\\")


class Sounds:
    """The list of one pack. It is searched as it lies there: as a table it would take many times the memory."""

    def __init__(self, folder: Path):
        rows = (folder / "tokens.txt").read_text(encoding="utf-8").splitlines()
        self.signs = {row.rsplit(" ", 1)[0] or " ": int(row.rsplit(" ", 1)[1]) for row in rows if row.strip()}
        self._en = b"\n" + (folder / "lexicon-us-en.txt").read_bytes()
        self._entry = lru_cache(4096)(self._find)

    def _find(self, word: str) -> _Sounds | None:
        key = b"\n" + word.encode() + b" "
        at = self._en.find(key)
        if at < 0:
            return None
        end = self._en.find(b"\n", at + 1)
        return tuple(self._en[at + len(key):end if end >= 0 else None].decode().split()) or None

    def _word(self, word: str) -> list[_Sounds] | None:
        """One word; more than one when it is said in parts."""
        low = word.lower()
        if low == "arslan" or low == "arslan's":
            return [_s(_NAME) if low[-2:] == "'s" else _NAME]
        if entry := self._entry(low):
            return [entry]
        for stem, rule in _stems(low):
            if len(stem) > 1 and (entry := self._entry(stem)):
                return [rule(entry)]
        if "-" in word:
            parts = [self._word(part) for part in word.split("-")]
            return None if None in parts else [sounds for part in parts for sounds in part]
        if word.isupper() and word.isascii() and 1 < len(word) <= 5:
            letters = [self._entry(c) for c in low]
            return None if None in letters else letters
        return None

    def _signs(self, text: str) -> list[str] | None:
        """Its sounds and marks in their order; None: something in it has no sound."""
        said: list[tuple[str, _Sounds | list[str]]] = []                   # the kind of each piece, and its sounds
        pieces = [(m.lastgroup, m.group()) for m in _PIECE.finditer(words(text))]
        for i, (kind, piece) in enumerate(pieces):
            if kind in ("en", "dot"):
                found = self._word("dot" if kind == "dot" else piece)
                if found is None:
                    return None
                if piece == "a" or piece == "A" and i == 0 and len(pieces) > 1:
                    found = [("ɐ",)]                                 # the list has the letter
                said += [("the" if piece.lower() == "the" else "en", sounds) for sounds in found]
            elif kind == "mark":
                mark = _MARKS.get(piece, piece)
                if mark == "-":
                    continue
                if mark in self.signs and unicodedata.category(mark)[0] == "P":
                    said.append(("mark", [mark]))
                elif piece in _MEANT or unicodedata.category(piece)[0] not in "PCZM" and unicodedata.category(piece) not in ("So", "Sk"):
                    return None
        return self._joined(said)

    @staticmethod
    def _joined(said: list) -> list[str] | None:
        out: list[str] = []
        before = ""
        for i, (kind, sounds) in enumerate(said):
            if kind == "the":                                        # before a vowel it keeps the long one
                after = next((c for c in said[i + 1][1] if c not in "ˈˌ"), "") if i + 1 < len(said) else ""
                kind, sounds = "en", ("ð", "i") if after in _VOWELS - {"ɹ"} else ("ð", "ə")
            if out and "en" in (kind, before) and not (kind == "mark" and sounds[0] in _STOPS) and out[-1] != '"':
                out.append(" ")
            out += sounds
            before = kind
        return out if any(kind != "mark" for kind, _ in said) else None

    def ids(self, text: str) -> list[list[int]] | None:
        """What the voice is given, in as many parts as it needs; None: the sentence cannot be said whole."""
        signs = self._signs(text)
        if signs is None or any(sign not in self.signs for sign in signs):
            return None
        parts, rest = [], signs
        while len(rest) > LONGEST:
            ends = [i + 1 for i, sign in enumerate(rest[:LONGEST]) if sign in _STOPS] \
                or [i + 1 for i, sign in enumerate(rest[:LONGEST]) if sign == " "] or [LONGEST]
            parts.append(rest[:ends[-1]])
            rest = rest[ends[-1]:]
        return [[self.signs[sign] for sign in part] for part in [*parts, rest] if part]
