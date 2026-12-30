"""What the voices asked over a connection have in common: Google's (`google.py`) and a speech server of the owner's own
(`own_server.py`). A call knows either only by its `Choice`: `name`, for the counts; `turn`, held while a sentence is asked
for; `holds()`, whether the call may go on with it; `open_early()`; and `speak(text, fresh)`, base64 pieces of 24 kHz mono,
16 bits."""
from __future__ import annotations

import httpx

#: httpcore's words for a connection that closed before an answer began. A nonsensical answer is the same class of fault.
_CLOSED = "Server disconnected without sending a response"


class Failed(Exception):
    """There was no sound, or not all of it. Says why without the text or a key. `how`, for the count: "slow", "limit" (the
    account has used up what the service allows), "refused" (it answered otherwise, and not with sound) or "fell" (the
    connection). `unanswered`: it closed before an answer began."""
    def __init__(self, why: str, how: str = "refused", unanswered: bool = False) -> None:
        super().__init__(why)
        self.how, self.unanswered = how, unanswered


def failed(exc: httpx.HTTPError, answered: bool) -> Failed:
    """What a fault of the connection means. `answered`: the head of an answer had come."""
    if isinstance(exc, httpx.TimeoutException):
        return Failed(type(exc).__name__, "slow")
    closed = isinstance(exc, (httpx.ReadError, httpx.WriteError)) or str(exc).startswith(_CLOSED)
    return Failed(type(exc).__name__, "fell", closed and not answered)
