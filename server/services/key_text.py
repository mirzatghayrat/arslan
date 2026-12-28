"""A model key beside text: whether a header can carry it, and how to take it out of an error that quotes it."""
from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import unquote

#: A run of a key this long may not stay in a text. A provider's own mask shows less: the public prefix.
_PIECE = 12


def _undone(text: str) -> str:
    """`text` as a reader would undo it: JSON's, percent and HTML escapes, and the characters nobody sees."""
    text = re.sub(r"(?<!\\)\\+u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text).replace("\\", "")
    return "".join(c for c in html.unescape(unquote(text)) if unicodedata.category(c) != "Cf")


def without_key(text: str, api_key: str) -> str:
    """`text` with the key taken out, as written and as Python's repr of a str or bytes writes it (h11's refusal of an
    illegal header value escapes what it quotes); "" when a run of it is still there after that, cut or written with
    escapes. Decide what the error is about before this, on the error itself."""
    if len(api_key) < 4:         # a placeholder for a local server, not a secret
        return text
    for form in (repr(api_key.encode("utf-8", "replace"))[2:-1], repr(api_key)[1:-1], api_key):
        text = text.replace(form, "[redacted]")
    run, views = min(_PIECE, len(api_key)), (text, _undone(text))     # a key can hold what looks like an escape
    return "" if any(api_key[i:i + run] in view for i in range(len(api_key) - run + 1) for view in views) else text


def sendable(api_key: str) -> bool:
    """Whether a newly typed key looks like one. Real keys are printable ASCII with no spaces; anything else is a bad
    paste."""
    return all(33 <= ord(c) < 127 for c in api_key)


def fits_a_header(api_key: str) -> bool:
    """Whether a header can carry this key at all: h11's own rule for a value, in ASCII. Looser than `sendable`: a server
    on this Mac may take "lm studio" for a key, and a test must not call a row broken that works in a chat. Sending what
    doesn't fit would only earn an error that quotes it."""
    return api_key.isascii() and re.fullmatch(r"(?:[^\0\s]+(?:[ \t]+[^\0\s]+)*)?", api_key, re.ASCII) is not None
