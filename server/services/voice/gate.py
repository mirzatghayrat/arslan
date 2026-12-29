"""The one gate for everything that is spoken (section 4 of the spec): the server cuts the sentences out of the reply it
is streaming, and only what comes out here reaches a voice.

It does three things. It does not spell out code, tables, links and markup. It leaves out a sentence that the voice of this
call cannot say whole. And it holds back passwords and keys: from the
place where one is found, the rest of its paragraph or list is left out, since recovery codes or a second value carry no
label; after a line that ends in a label, what stands under it is left out too, also as the next paragraph. Looked at
are both the text as it came and the words as they would be spoken. What a secret is, `secret.py`
says, and its limits are the gate's: they go by form and wording.

A sentence is spoken before its paragraph is complete, or a long answer would start late. What is checked with it is all
that has arrived of the paragraph, so a sentence can only be out before a find that had not been written yet.

The checks take the time here, and the server does nothing else meanwhile. So a stretch gets a fixed number of them, and
what comes after that stays on the screen; and who gives a long text at once has it dealt with in parts (`feed`)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterator

from server.services.voice.secret import ends_in_label, holds_secret

#: Stands for the fixed line that something is on the screen; the call puts it into the language of the reply.
ON_SCREEN = object()
#: The same line for a reply of which only code and tables are left out.
CODE_ON_SCREEN = object()

#: A full stop after a word of one or two letters or a list's number ends no sentence ("Dr.", "e.g.", "2.").
_END = re.compile(r"[。！？!?；;…]+[”’\"'」』）)\]*_]*|(?:(?<=[^\W_]{3})|(?<=\d\d)|(?<=[)\]”’\"'*`%]))\.[”’\"')\]*_]*(?=\s)")
_LONG = 4000                # characters without a sentence's end: nothing to say aloud, and the patterns would take long
_LOOK = 2000                # characters of the paragraph looked back at with each sentence; one held stays held
_MOST = 300                 # pieces checked in one stretch, about a quarter of an hour of speech
_FENCE = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})")
_CLOSED = re.compile(r"(`{3,}+).+?\1`*")                               # code that opens and closes on its line
_OPEN = re.compile(r"(?<!`)`{3,}+(?=([^`]*)$)")                        # code that opens behind other words
_INDENTED = re.compile(r"(?: {4}|\t)\s*\S")                            # code too, after an empty line and in no list
#: May still become a fence or an item.
_UNDECIDED = re.compile(r"\s*(?:(?:#{1,6}|>|[-*+•]|\d{1,3}[.)])\s+)*(?:[`~]{0,3}|#{1,6}|>|[-*+•]|\d{1,3}[.)]?)")
_ITEM = re.compile(r"\s*(?:[-*+•]|\d{1,3}[.)])\s")
_MARK = re.compile(r"^\s*(?:(?:#{1,6}|>|[-*+•]|\d{1,3}[.)])\s+)+")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_ADDRESS = re.compile(r"(?:https?|ftp|file)://(?:www\.)?([\w.-]*)[^\s，。；！？、）】]*", re.IGNORECASE)
_CODE = re.compile(r"`+([^`]*)`+")
#: Where a mark ends no sentence: in code, a link or an address, also one that has not fully come yet.
_WHOLE = re.compile(rf"`{{3,}}(?!`).*?(?:`{{3,}}|$)|`+[^`]*(?:`+|$)|!?\[[^\]]*(?:\]\([^)]*(?:\)|$)|\]?$)|{_ADDRESS.pattern}", re.IGNORECASE)
_WORDS = re.compile(r"[\w .+#-]{1,40}")


def _plain(text: str) -> str:
    """A piece of the reply as it is spoken; empty if nothing of it is words."""
    text = _LINK.sub(r"\1", _CLOSED.sub(" ", _MARK.sub("", text)))
    text = _ADDRESS.sub(lambda m: m.group(1).rstrip("."), text)
    text = _CODE.sub(lambda m: m.group(1) if _WORDS.fullmatch(m.group(1)) else " ", text)
    text = re.sub(r"</?[A-Za-z][^<>]*>|[*~`|]+|(?<!\w)_+|_+(?!\w)", "", text)
    text = "".join(c for c in text if not (c >= "☀" and unicodedata.category(c) == "So") and c != "️")
    text = " ".join(text.split())
    return text if any(c.isalnum() for c in text) else ""


def _has_word(text: str) -> bool:
    return bool(re.search(r"[^\W_]", re.sub(r"<[^<>]*>", "", text)))


def _sentence_ends(line: str) -> Iterator[int]:
    kept = _WHOLE.finditer(line)
    whole = next(kept, None)
    for end in _END.finditer(line):
        while whole and whole.end() <= end.start():
            whole = next(kept, None)
        if not (whole and whole.start() <= end.start()):
            yield end.end()


class Gate:
    """One reply. `feed` takes its text as it comes, `finish` says that a stretch of it is over; both return what is to be
    spoken: sentences, and `ON_SCREEN` or `CODE_ON_SCREEN` at most once."""

    def __init__(self, can_say: Callable[[str], bool] | None = None) -> None:
        self.can_say = can_say         # none: the voice says anything
        self.text = ""                 # what has come and is not dealt with yet
        self.block = ""                # what has been dealt with of the paragraph at hand
        self.spoken = ""               # and what of it was spoken
        self.held = False              # the rest of it is left out
        self.item = False              # it is, or belongs to, a list
        self.after_label = False       # the paragraph before ended in a label
        self.after_list = False        # it was, or belonged to, a list
        self.held_list = False         # and was held
        self.code = ""                 # the marks that opened the code at hand
        self.within = False            # they stood behind other words: then they may close it there too
        self.waits = False             # nothing is decided about the line at hand before it has all come
        self.checks = 0                # how many pieces of this stretch were checked
        self.over = False              # as many as there may be: the rest of it is held, and read only for where it ends
        self.more = False              # it stopped after `most` checks, see `feed`
        self.met = 0                   # in how many stretches that was so
        self.said = self.shown = self.told = False     # something was spoken; something was left out; and he was told so

    def feed(self, piece: str, most: int | None = None) -> list:
        """With `most` it stops after so many checks; `more` is true then, and `feed("", most)` goes on where it was. The text
        itself is always given whole: what stands further on in a paragraph can hold back its first sentence."""
        self.text += piece
        return self._take(False, most)

    def finish(self) -> list:
        out = self._take(True)
        self._end_block()
        self.code = ""
        if self.shown and not self.said:
            out.append(CODE_ON_SCREEN)
        self.said = self.shown = self.told = self.waits = self.over = False
        self.checks = 0
        return out

    def _on_screen(self) -> list:
        if self.told:
            return []
        self.told = self.said = True
        return [ON_SCREEN]

    def _end_block(self) -> None:
        if _has_word(self.block):                              # a rule or an ornament alone changes nothing
            self.after_label, self.after_list, self.held_list = ends_in_label(self.block), self.item, self.held and self.item
        self.block, self.spoken, self.held, self.item = "", "", False, False

    def _take(self, last: bool, most: int | None = None) -> list:
        out: list = []
        text, at, until = self.text, 0, None if most is None else self.checks + most
        self.more = False
        while at < len(text):
            if self.checks == until:
                self.more = True
                break
            to = text.find("\n", at)
            whole = to >= 0 or last
            if self.waits and not whole:
                break
            self.waits = False
            line, newline = (text[at:to], "\n") if to >= 0 else (text[at:], "")
            if self.code or not self.block or self.block.endswith("\n"):          # at the start of a line
                bare, item = _MARK.sub("", line), bool(_ITEM.match(line))
                fence = _FENCE.match(bare)
                closed = _CLOSED.match(bare.strip())                    # not fullmatch: a line may begin and end with code
                alone = (closed and closed.end() == len(closed.string)) or (
                    not self.block and not item and not self.after_list and _INDENTED.match(line))
                if not whole and (self.code or fence or alone or _UNDECIDED.fullmatch(line)):
                    self.waits = len(line) > 2 * _LONG
                    break                                      # not enough of it to tell what it is
                if self.code or fence or alone or bare.lstrip().startswith("|"):
                    if not whole:
                        break
                    if self.code:
                        if self.code in line if self.within else fence and fence.group(1).startswith(self.code):
                            self.code = ""
                    elif fence or alone:
                        self._end_block()
                        self.code, self.within, self.after_label = fence.group(1) if fence else "", False, False
                    self.shown, at = True, at + len(line) + 1
                    continue
                if not line.strip():
                    self._end_block()
                    at += len(line) + 1
                    continue
                if not self.block:
                    self.item = item or (self.after_list and line[:1].isspace())
                    held = self.over or self.after_label or (self.held_list and self.item)
                else:
                    self.item, held = self.item or item, not self.held and ends_in_label(self.block)
                if held and not self.held:
                    self.held = True
                    out += self._on_screen()
            ends = _sentence_ends(line[:2 * _LONG])                # looked at with every piece: never at more than this
            end = next(ends, None)
            long = (len(line) if end is None else end) > _LONG
            if long and not self.held:
                self.held = True
                out += self._on_screen()
            if self.held:                                          # none of its sentences is spoken: all of them at once
                end = max((e for e in ends if whole or e < len(line)), default=end)
            if end is None and not whole:
                self.waits = len(line) > 2 * _LONG
                break
            if end is not None and end == len(line) and not whole:
                break                                          # a closing quote may still follow
            size = end if end is not None else len(line) + len(newline)
            piece = text[at:at + size]
            opens = _OPEN.search(line if long else _CLOSED.sub(lambda m: " " * len(m.group()), line)) if end is None else None
            self.shown = self.shown or "```" in piece
            words = "" if self.held else _plain(piece[:opens.start()] if opens else piece)
            if not self.held and not piece.isspace():              # what is left of a line behind its last sentence is no piece
                self.checks += 1
                self.over = self.checks > _MOST
                self.met += self.over
                come, *more = re.split(r"\n[^\S\n]*\n", text[at:at + 2 * _LOOK], maxsplit=1)
                come += "\n" if more or last else ""
                # As it came, with what is there of the rest; and all that would be spoken now.
                if self.over or holds_secret(self.block[-_LOOK:] + come) or holds_secret(self.spoken[-_LOOK:] + words):
                    self.held, words = True, ""
                    out += self._on_screen()
                elif words and self.can_say and not self.can_say(words):
                    words = ""
                    out += self._on_screen()
            self.block, at = self.block + piece, at + size
            if self.held:
                if len(self.block) > 16 * _LOOK:                   # still asked for: its end, and whether it has a word
                    cut = max(0, len(self.block.rstrip()) - _LOOK)
                    self.block = "x" * _has_word(self.block[:cut]) + self.block[cut:]
            else:
                self.spoken += words + ("\n" if piece.endswith("\n") else " ")
            if words:
                self.said = True
                out.append(words)
            if opens and newline and len(opens.group(1).split()) < 2:              # else one talks about the marks
                self._end_block()
                self.code, self.within, self.after_label = opens.group(), True, False
        self.text = text[at:]
        return out
