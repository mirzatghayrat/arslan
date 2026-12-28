"""A model key beside text: whether a header can carry it, and how to take it out of an error that quotes it."""
from __future__ import annotations


def without_key(text: str, api_key: str) -> str:
    """`text` with the key taken out, as written and as Python's repr of a str or bytes writes it (h11's refusal of an
    illegal header value escapes what it quotes). A key no header can carry never gets this far: sendable."""
    if api_key:
        for form in (repr(api_key.encode("utf-8", "replace"))[2:-1], repr(api_key)[1:-1], api_key):
            text = text.replace(form, "[redacted]")
    return text


def sendable(api_key: str) -> bool:
    """Whether a header can carry this key. Real keys are printable ASCII with no spaces; anything else is a bad paste,
    and sending it would only earn an error that quotes it."""
    return all(33 <= ord(c) < 127 for c in api_key)
