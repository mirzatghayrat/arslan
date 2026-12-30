"""Google's voice (section 3 of the spec): one sentence in, its sound out. Google speaks what Arslan wrote; no Gemini
model takes part in the conversation.

Used only in a call that began while the owner had picked one of his own Gemini keys for it in Settings
(`voice_google_config_id`). A call keeps the key and the voice it began with. That they still hold is looked up before every
sentence, so nothing more is sent once it is switched off. The key and the text go to Google's own host only."""
from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import ClassVar

import httpx
from sqlalchemy import delete, select

from arslan.llm import http_pool, usage_sink
from arslan.llm.providers.gemini_provider import GeminiProvider
from server.db import session as db_session
from server.db.models import ProviderConfig, Setting
from server.services import provider_config_service, settings_service
from server.services.voice.asked import Failed, failed

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash-tts"
#: Google's names; the first is used until he picks another.
VOICES = ("Kore", "Puck", "Charon", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr")
#: Not a setting he makes, so neither GET nor PUT /settings knows it.
_CHANGED = "voice_google_changed"
_URL = f"{GeminiProvider.DEFAULT_BASE_URL}/interactions"
#: Between two pieces of an answer, the first included: past it the system voice takes over.
_TIMEOUT = httpx.Timeout(6.0, connect=4.0)
_BYTES_PER_SECOND = 48000                # 24 kHz mono, 16 bits
_TOKENS_PER_SECOND = 25                  # as Google counts sound
_transport: httpx.AsyncBaseTransport | None = None      # the tests' stand-in
#: When a request last left its connection open, and for how long that is trusted: half the time the pool keeps it.
_used: float | None = None
FRESH_S = http_pool.KEEPALIVE_S / 2


@dataclass(frozen=True)
class Choice:
    key: str = field(repr=False)
    voice: str
    config: int
    name: ClassVar[str] = "google"
    turn: ClassVar = nullcontext()                                   # it makes several sentences at once

    async def holds(self) -> bool:
        return await holds(self)

    async def open_early(self) -> None:
        await open_early(self)

    def speak(self, text: str, fresh: bool = False) -> AsyncIterator[str]:
        return speak(self, text, fresh)


def usable(row: ProviderConfig) -> bool:
    """A Gemini key that talks to Google itself; a proxy's key is never sent to Google."""
    return row.provider == "gemini" and GeminiProvider(model=MODEL, base_url=row.base_url or "").on_google


async def keys(db) -> list[dict]:
    """The keys he can pick, by name only."""
    rows = (await db.scalars(select(ProviderConfig).order_by(ProviderConfig.id))).all()
    return [{"id": row.id, "label": row.label} for row in rows if usable(row)]


async def recheck(db) -> None:
    """Called in the transaction that adds, changes or deletes a key. A choice whose key is gone or no longer talks to
    Google is cleared: SQLite gives a deleted row's number to a later key, and that one was never picked."""
    if await _picked(db) is None:
        await db.execute(delete(Setting).where(Setting.key == "voice_google_config_id"))


async def _picked(db) -> ProviderConfig | None:
    config = await settings_service.voice_google_config_id(db)
    row = await db.get(ProviderConfig, config) if config else None
    return row if row is not None and usable(row) else None


async def picked_id(db) -> int | None:
    """The key that holds, for Settings; None is the Mac's own voice."""
    row = await _picked(db)
    return row.id if row else None


async def last_change(db) -> str | None:
    """Why the last call changed from Google's voice to the Mac's: "limit" or "failed"; None: it did not."""
    row = await db.get(Setting, _CHANGED)
    return row.value if row is not None else None


async def note_change(why: str | None) -> None:
    """A call is over. Its one word replaces that of the call before; a fault here costs nothing but the line in Settings."""
    try:
        async with db_session.AsyncSessionLocal() as db:
            if await last_change(db) == why:
                return
            if why is None:
                await db.execute(delete(Setting).where(Setting.key == _CHANGED))
            else:
                await db.merge(Setting(key=_CHANGED, value=why))
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("voice: why the voice changed was not kept: %s", type(exc).__name__)


async def chosen() -> Choice | None:
    """What the settings say now; None is the Mac's own voice."""
    async with db_session.AsyncSessionLocal() as db:
        row = await _picked(db)
        if row is None:
            return None
        key = await provider_config_service.get_decrypted_key(db, row.id)
        name = await settings_service.voice_google_voice(db)
    return Choice(key, name if name in VOICES else VOICES[0], row.id) if key else None


async def holds(begun: Choice) -> bool:
    """Whether a call may go on with what it began with: Google's voice is not switched off, and this key is there as it was
    and still talks to Google. Another key or voice picked since is for the next call."""
    async with db_session.AsyncSessionLocal() as db:
        if await _picked(db) is None:
            return False
        row = await db.get(ProviderConfig, begun.config)
        return row is not None and usable(row) and await provider_config_service.get_decrypted_key(db, row.id) == begun.key


async def open_early(begun: Choice) -> None:
    """Opens the connection that the next sentence will use, which is about half a second it need not wait. The request
    has no key and no text in it, and its answer is not looked at. None when the choice no longer holds."""
    global _used
    if _used is not None and time.monotonic() - _used < FRESH_S or not await holds(begun):
        return
    async with http_pool.borrowed("gemini", _URL, transport=_transport) as http:
        await http.head(httpx.URL(_URL).join("/"), timeout=_TIMEOUT)
    _used = time.monotonic()


async def speak(choice: Choice, text: str, fresh: bool = False) -> AsyncIterator[str]:
    """The sound of `text` as it is made: base64 pieces of 24 kHz mono, 16-bit little-endian. `fresh`: on a new connection, not
    a kept one. Nothing here or below asks a second time by itself: httpx sends a request again only when it was not sent."""
    body = {"model": MODEL, "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
            "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": choice.voice}]},
            "stream": True, "store": False}
    global _used
    size, whole, answered = 0, False, False
    try:
        async with http_pool.borrowed("gemini", _URL, transport=_transport, fresh=fresh) as http, \
                http.stream("POST", _URL, headers={"x-goog-api-key": choice.key}, json=body, timeout=_TIMEOUT) as reply:
            answered = True
            if reply.status_code != 200:
                raise Failed(f"HTTP {reply.status_code}", "limit" if reply.status_code == 429 else "refused")
            async for line in reply.aiter_lines():
                if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                    continue
                event = json.loads(line[5:])
                delta = event.get("delta") or {}
                if event.get("event_type") == "error":
                    raise Failed("an error in the middle")
                if event.get("event_type") == "step.delta" and delta.get("type") == "audio" and delta.get("data"):
                    size += len(base64.b64decode(delta["data"]))
                    yield delta["data"]
        whole = True
        if not size:
            raise Failed("no sound")
    except httpx.HTTPError as exc:
        raise failed(exc, answered) from None
    except (ValueError, AttributeError) as exc:
        raise Failed(type(exc).__name__) from None
    finally:
        _used = time.monotonic() if whole and not fresh else None        # one that breaks off closes its connection, too
        if size:                         # no price is on file for it, so the usage shows it without one
            usage_sink.report_detail(tokens_in=len(text), tokens_out=round(size / _BYTES_PER_SECOND * _TOKENS_PER_SECOND),
                                     model=MODEL, provider="gemini")
