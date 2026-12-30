"""A speech server of the owner's own, on this Mac (section 5 of the spec): one sentence in, one WAV back.

It listens on one socket, in a folder of Arslan's data that Arslan makes. No command in the sandbox and no file tool can put
another in its place. Outside the sandbox the floor refuses that to the command's own processes. It does not hold what such a
command has macOS start or do for it with no profile ("A speech server of your own" in SECURITY.md has the whole of it). There is
no host and no port, so nothing is looked up, no proxy is asked and no page or other machine reaches it.

That he said yes to it, and to which name, comes in one way only: over the pipe on which the Mac shell holds this process
(`packaging/server_entry.py`), after his answer to the question macOS asked. No route, no tool and no row of the settings
can say it, so it is kept in memory and nowhere else here.

The name is what the program calls itself. It is asked for as a call begins, which tells whether the program is there, and
it proves nothing. The program gets every sentence and decides what he hears; it gets nothing else, and all that is taken
from it is its name and sound of one form, within bounds."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import stat
import struct
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import httpx

from arslan.llm import http_pool
from server import config
from server.services.voice.asked import Failed, failed

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(6.0, connect=4.0)
#: For its name, all in all, as a call begins: he waits for that long at most when it is up and says nothing.
_NAME_S = 1.0
#: What the answer with its name may have at most; the same in the shell (`speech_server.rs`).
_ANSWER = 4096
#: What a socket's path has room for on macOS.
_PATH = 103
#: A tenth of a second of sound: so much is handed over at a time.
_PIECE = 4800
#: How much may come before the sound, and the longest sound: 90 s, three times what the longest text makes.
_HEAD, _LONGEST = 4096, 90 * 48000
#: The name he said yes to. Empty: none.
_approved = ""
#: Lines of the shell that held no name.
ignored = 0


def use(name: str) -> None:
    """What the shell says: the name he said yes to, or nothing when he took it back. Anything else is ignored and counted."""
    global _approved, ignored
    if name and not (len(name) <= 40 and name.isprintable()):
        ignored += 1
        logger.warning("voice: what the shell said of a speech server is no name; ignored (%s)", ignored)
        return
    _approved = name


def name() -> str | None:
    """For Settings: whether he said yes to one, and what it is called."""
    return _approved or None


def _place() -> Path | None:
    """Its socket, when what is there is one: of this user, in a folder only this user may enter, and neither is a link."""
    folder = config.data_dir().absolute() / "speech"
    try:
        holds, there = os.lstat(folder), os.lstat(folder / "s")
    except OSError:
        return None
    own = holds.st_uid == there.st_uid == os.geteuid()
    fits = len(os.fsencode(folder / "s")) <= _PATH
    return folder / "s" if own and fits and stat.S_ISDIR(holds.st_mode) and stat.S_IMODE(holds.st_mode) == 0o700 \
        and stat.S_ISSOCK(there.st_mode) else None


def _to(place: Path):
    """A connection of its own to that socket. The host in the requests is only a word there: nothing looks it up."""
    return http_pool.borrowed("own_server", "http://localhost", trust_env=False, transport=httpx.AsyncHTTPTransport(uds=str(place)))


async def _calls_itself() -> str | None:
    """What the program there says it is called; None when there is none, or it doesn't answer as it should in time."""
    if (place := _place()) is None:
        return None
    answer = b""
    try:
        async with asyncio.timeout(_NAME_S), _to(place) as http, \
                http.stream("GET", "http://localhost/v1/audio/voices", headers={"accept-encoding": "identity"}) as reply:
            async for data in reply.aiter_raw(_ANSWER):
                answer += data
                if len(answer) > _ANSWER:
                    return None
        said = json.loads(answer) if reply.status_code == 200 else None
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return None
    return said.get("name") if isinstance(said, dict) and isinstance(said.get("name"), str) else None


async def chosen() -> Choice | None:
    """For a call that begins: the program there, if it bears the name he said yes to. None is no fault: another voice speaks."""
    approved = _approved
    return Choice(approved) if approved and await _calls_itself() == approved else None


@dataclass(frozen=True)
class Choice:
    approved: str
    name: ClassVar[str] = "server"
    turn: asyncio.Lock = field(default_factory=asyncio.Lock, compare=False, repr=False)     # a voice on this Mac makes one at a time

    async def holds(self) -> bool:
        """He has not taken it back, nor said yes to another since."""
        return _approved == self.approved

    async def open_early(self) -> None:
        """A connection on this Mac costs nothing."""

    def speak(self, text: str, fresh: bool = False) -> AsyncIterator[str]:
        return speak(text)


async def speak(text: str) -> AsyncIterator[str]:
    """The sound of `text` as it comes: base64 pieces of 24 kHz mono, 16-bit little-endian. Each sentence has a connection of
    its own."""
    if (place := _place()) is None:
        raise Failed("no server there", "fell")
    wav, answered = Wav(), False
    body = {"model": "default", "voice": "default", "input": text, "response_format": "wav"}
    try:
        async with _to(place) as http, http.stream("POST", "http://localhost/v1/audio/speech", json=body,
                                                   headers={"accept-encoding": "identity"}, timeout=_TIMEOUT) as reply:
            answered = True
            if reply.status_code != 200:
                raise Failed(f"HTTP {reply.status_code}")
            async for data in reply.aiter_raw(_PIECE):
                if sound := wav.feed(data):
                    yield base64.b64encode(sound).decode()
                if wav.whole:
                    break
    except httpx.HTTPError as exc:
        raise failed(exc, answered) from None
    if not wav.size:
        raise Failed("no sound")
    if wav.end is not None and not wav.whole:
        raise Failed("it ended before the length it stated")


class Wav:
    """Takes the sound out of a WAV as it comes: PCM, one channel, 16 bits, 24,000 a second, and nothing else. The length in it
    only ever makes it shorter. One that is written while it is made says 0 or a very large one, which counts as none."""
    def __init__(self) -> None:
        self.head: bytearray | None = bytearray()                    # until the sound begins
        self.size, self.end, self.odd = 0, None, b""
        self.whole = False

    def feed(self, data: bytes) -> bytes:
        if self.head is not None:
            self.head += data
            if (at := self._begins()) is None:
                return b""
            data, self.head = bytes(self.head[at:]), None
        self.size += len(data)
        if self.end is None and self.size > _LONGEST:
            raise Failed("longer than any sentence")
        if self.end is not None and self.size >= self.end:
            data, self.size, self.whole = data[:len(data) - (self.size - self.end)], self.end, True
        data = self.odd + data
        cut = len(data) - len(data) % 2
        self.odd = data[cut:]
        return data[:cut]

    def _begins(self) -> int | None:
        """Where the sound begins, once that has come."""
        head, at, known = bytes(self.head), 12, False
        if len(head) < 12:
            return None
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise Failed("not a WAV")
        while at + 8 <= min(len(head), _HEAD):
            kind, size = struct.unpack_from("<4sI", head, at)
            if kind == b"data":
                if not known:
                    raise Failed("a WAV that does not say what it is")
                if 0 < size <= _LONGEST:
                    self.end = size
                return at + 8
            if kind == b"fmt ":
                if len(head) < at + 24:
                    return None
                tag, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", head, at + 8)
                if size < 16 or (tag, channels, rate, bits) != (1, 1, 24000, 16):
                    raise Failed("a WAV of another form")
                known = True
            at += 8 + size + size % 2
        if at + 8 > _HEAD or len(head) > _HEAD:
            raise Failed("no sound at the beginning")
        return None
