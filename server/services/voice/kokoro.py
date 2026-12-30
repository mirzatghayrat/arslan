"""The voice that is made on this Mac (section 3 of the spec): Kokoro, in a program of its own without network
(packaging/listen/mouth). It is there once he has downloaded it; nothing of what it says leaves the Mac."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import struct
import sys
from collections.abc import AsyncIterator
from pathlib import Path

from arslan.aio import within
from server.db import session as db_session
from server.services import settings_service
from server.services.voice.pinned import File, Model
from server.services.voice.sounds import Sounds

logger = logging.getLogger(__name__)

#: The languages it speaks. A call in another one has the Mac's own voice.
LANGUAGES = ("en",)
#: The four voices the owner kept for English, the first one unless he picks another: its place in voices.bin, and how fast it
#: is asked to speak so that all four go at the same pace. The names stand in web/src/lib/callModels.ts too.
VOICES = {"am_fenrir": (14, 0.9), "am_michael": (16, 1.05), "bm_daniel": (24, 1.1), "bm_george": (26, 1.19)}
FIRST = next(iter(VOICES))
#: What a voice says when he picks it in Settings.
SAMPLE = "Good evening. Everything is quiet here. Shall we have a look at tomorrow?"
#: How long the program may take: to start, for any sentence, and for each of its sounds. On an M4 Pro at work: under 1 s to
#: start, 1 s for 60 sounds, 7 s for the 500 of the longest. Beyond that he would only wait in silence.
_START_S, _SENTENCE_S, _SOUND_S = 8.0, 4.0, 0.04
#: The longest sound it may hand over, in samples: 90 s, three times what the longest text makes. Its word is not taken for more.
_MOST = 90 * 24_000
#: So many sounds of sentences he stopped may still be in the making: 2 s of work on an M4 Pro. A new program speaks after 0.8 s.
_OWED = 200
_PIECE = 48000                           # bytes of sound handed over at once: a second


class Failed(Exception):
    """No sound; says why without the text. `slow`: it had its time, so asking again would only double the silence."""
    def __init__(self, why: str, slow: bool = False):
        super().__init__(why)
        self.slow = slow


def program() -> Path | None:
    """The folder of the program: beside the packaged server (Contents/Resources/listen), or `ARSLAN_MOUTH` in development."""
    if getattr(sys, "frozen", False):
        folder = Path(sys.executable).resolve().parent.parent / "listen" / "mouth"
    else:
        configured = os.environ.get("ARSLAN_MOUTH", "").strip()
        folder = Path(configured).resolve() if configured else None
    return folder if folder is not None and os.access(folder / "arslan-mouth", os.X_OK) else None


def lowest_macos() -> str | None:
    """What the library beside the program needs, as the build wrote it down (packaging/build_mouth.sh)."""
    folder = program()
    try:
        return (folder / "macos").read_text().strip() or None if folder is not None else None
    except OSError:
        return None


MODEL = Model("the voice", "voice",
              "https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0/resolve/8da34122463e59320677a45b8b86ff182ba07c82/", (
                  File("tokens.txt", 687, "6ebb6bb288f20f3ae8d004d3c2ca27697da27c037d75e81a60e2a6a663f95425"),
                  File("lexicon-us-en.txt", 5_956_885, "7daaab53a181be9885b853a8582bf1838186317e5dadacbcef9c426d6fa0da14"),
                  File("voices.bin", 28_200_960, "1c5a5b983d3d50d8586d437a51f3faa2da7919ce76a013c081e65671a3447c29"),
                  File("model.onnx", 325_560_556, "b40f62b166ac8164b0627ef48a0b358eda0985e272fb03ef5252e7206305da11")), 8 << 30, lowest_macos)


async def picked() -> str | None:
    """The one of its voices he picked in Settings, or none. A call asks once, when it begins."""
    async with db_session.AsyncSessionLocal() as db:
        name = await settings_service.voice_english(db)
    return name if name in VOICES else None


def usable(lang: str) -> bool:
    return lang[:2] in LANGUAGES and MODEL.ready() and MODEL.fits()


class Mouth:
    """One call's. The program runs as long as the call; when it falls or hangs, the next sentence starts another."""

    def __init__(self, voice: str = FIRST) -> None:
        self.speaker, self.speed = VOICES[voice]
        self.sounds = Sounds(MODEL.folder)
        self.process: asyncio.subprocess.Process | None = None
        self.made: asyncio.Queue = asyncio.Queue()      # (id, sound) as the program makes them; None: it is gone
        self.reader: asyncio.Task | None = None
        self.one = asyncio.Lock()        # one sentence is made at a time, in the order they came
        self.id = 0
        self.asked: dict[int, int] = {}  # what this program still owes an answer to, and of how many sounds
        self.closed = False

    def can_say(self, text: str) -> bool:
        return self.sounds.ids(text) is not None

    async def _started(self) -> asyncio.subprocess.Process:
        if self.process is not None and self.process.returncode is None:
            return self.process
        folder, pack = program(), MODEL.folder.resolve()
        if folder is None or self.closed:
            raise Failed("not there")
        self.process = await asyncio.create_subprocess_exec(
            "/usr/bin/sandbox-exec", "-D", f"MOUTH={folder}", "-D", f"PACK={pack}", "-f", str(folder / "mouth.sb"),
            str(folder / "arslan-mouth"), str(pack / "model.onnx"), str(pack / "voices.bin"), str(self.speaker),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env={}, cwd="/")
        self.made, self.asked = asyncio.Queue(), {}
        self.reader = asyncio.create_task(self._read(self.process, self.made, self.asked))
        if self.closed:
            self._kill()
            raise Failed("the call is over")
        return self.process

    @staticmethod
    async def _read(process: asyncio.subprocess.Process, made: asyncio.Queue, asked: dict[int, int]) -> None:
        """Apart from the sentence that waits, since one that is stopped in the middle must not leave half an answer behind.
        The program is the one part that handles a file from outside: an answer nobody asked for, or one that says it is longer
        than speech can be, is not read, and the program counts as fallen."""
        try:
            while True:
                number, count = struct.unpack("<II", await process.stdout.readexactly(8))
                if number not in asked or count > _MOST:
                    logger.warning("voice: the voice on this Mac answered what it was not asked")
                    break
                del asked[number]
                made.put_nowait((number, await process.stdout.readexactly(2 * count)))
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            made.put_nowait(None)
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
            with contextlib.suppress(OSError):
                while await process.stdout.read(1 << 16):            # what it still said: unread, it would never count as ended
                    pass
            await process.wait()

    async def warm(self) -> None:
        """Starts it before the first sentence is there."""
        async with self.one:
            await self._started()

    async def speak(self, text: str) -> AsyncIterator[str]:
        """The sound of `text`: base64 pieces of 24 kHz mono, 16-bit little-endian."""
        parts = self.sounds.ids(text)
        if parts is None:
            raise Failed("a word without a sound")
        async with self.one:
            for ids in parts:
                sound = await self._made(ids)
                for at in range(0, len(sound), _PIECE):
                    yield base64.b64encode(sound[at:at + _PIECE]).decode()

    async def _made(self, ids: list[int]) -> bytes:
        if sum(self.asked.values()) > _OWED:                         # a new program is there sooner, and this one may hang
            self._kill()
        new = self.process is None or self.process.returncode is not None
        try:
            process = await self._started()
            self.id += 1
            self.asked[self.id] = len(ids)
            process.stdin.write(struct.pack(f"<IIf{len(ids)}i", self.id, len(ids), self.speed, *ids))
            return await within(self._answer(), _SENTENCE_S + _SOUND_S * sum(self.asked.values()) + (_START_S if new else 0))
        except (OSError, TimeoutError) as exc:
            self._kill()
            raise Failed(type(exc).__name__, slow=type(exc) is TimeoutError) from None

    async def _answer(self) -> bytes:
        while answer := await self.made.get():
            if answer[0] == self.id:                                 # else it is of one he stopped while it was made
                if not answer[1]:
                    raise Failed("the voice could not make it")
                return answer[1]
        self._kill()
        raise Failed("it fell")

    def _kill(self) -> None:
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
        self.process = None

    def close(self) -> None:
        self.closed = True
        self._kill()


_sample: Mouth | None = None             # one at a time


async def sample(voice: str) -> bytes:
    """What `voice` sounds like. A newer one, or a call that begins, ends this one: it raises `Failed` then."""
    global _sample
    stop_sample()
    try:
        mouth = _sample = Mouth(voice)
    except (OSError, ValueError, IndexError):
        raise Failed("its lists cannot be read") from None
    try:
        return b"".join([base64.b64decode(piece) async for piece in mouth.speak(SAMPLE)])
    finally:
        mouth.close()
        if _sample is mouth:
            _sample = None


def stop_sample() -> None:
    if _sample is not None:
        _sample.close()
