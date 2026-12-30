"""The shell's two addresses for a call (docs/specs/2026-12-23-voice.md, "How the sound travels"), and what Settings
offers. The words that are spoken come from the conversation the call names; nothing here takes any."""
from __future__ import annotations

import base64
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth import require_auth
from server.db.session import get_session
from server.services.voice import call as calls
from server.services.voice import ear_model, google, kokoro, own_server

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/voice/call")
async def call(conversation: str = Query(min_length=1, max_length=50), call: str = Query(min_length=1, max_length=40),
               lang: str = Query("", max_length=20)):
    """A call, for as long as the connection is open: commands for the helper, one JSON object a line. `lang` is the locale
    the helper hears in, so that the ear and the voice cannot be in two languages."""
    begun = await calls.begin(conversation, call, lang)
    begun.app_line("voice_hello")
    return StreamingResponse(begun.commands(), media_type="application/x-ndjson", headers={"cache-control": "no-store"})


@router.post("/voice/heard")
async def heard(call: str = Query(max_length=40), line: dict = Body()):
    """A line of the helper: what is being heard, what was stopped, and that it has ended."""
    current = calls.find(call)
    if current is None:
        raise HTTPException(status_code=404, detail="no such call")
    current.heard(line)
    return {"ok": True}


@router.post("/voice/line")
async def line(conversation: str = Body(max_length=50), line: Literal["still_there", "hanging_up", "cant_hear", "goodbye"] = Body()):
    """The window, which knows when nobody spoke for a while and when he said goodbye, has one of the app's lines said."""
    current = calls.of(conversation)
    if current is None:
        raise HTTPException(status_code=404, detail="no such call")
    current.app_line(f"voice_{line}")
    return {"ok": True}


@router.get("/voice/options")
async def options(db: AsyncSession = Depends(get_session)):
    """`server`: the name of his own speech server if he said yes to one, whether it is up or not. He says it in the Mac's
    window, over the shell, and nowhere here. `changed`: why the last call went on with the Mac's voice (`google.last_change`)."""
    return {"keys": await google.keys(db), "voices": list(google.VOICES), "chosen": await google.picked_id(db),
            "server": own_server.name(), "changed": await google.last_change(db)}


@router.get("/voice/default")
async def default(lang: str = Query("", max_length=20)):
    """Whether the default voice would speak in a call in this language. When he picked another, nobody is asked about."""
    return {"speaks": await calls.by_default(lang)}


async def _ear(db: AsyncSession) -> dict:
    return ear_model.MODEL.status() | {"offered": await ear_model.offered(db)}


@router.get("/voice/ear")
async def ear(db: AsyncSession = Depends(get_session)):
    """The model of the second ear: whether it is here, how far its download is, and whether a call has offered it to him."""
    return await _ear(db)


@router.post("/voice/ear")
async def download_ear(db: AsyncSession = Depends(get_session)):
    """His press, in the call or in Settings: the download begins, or goes on from where it stopped."""
    ear_model.MODEL.start()
    return await _ear(db)


@router.delete("/voice/ear")
async def remove_ear(db: AsyncSession = Depends(get_session)):
    """Cancelled, or not wanted any more: nothing of it stays on the disk."""
    await ear_model.MODEL.remove()
    return await _ear(db)


@router.post("/voice/ear/offered")
async def ear_offered(db: AsyncSession = Depends(get_session)):
    """He saw the offer in a call, so no later one makes it."""
    await ear_model.set_offered(db)
    return await _ear(db)


@router.get("/voice/mouth")
async def mouth():
    """The voice that is made on this Mac: whether it is here, and how far its download is."""
    return kokoro.MODEL.status()


@router.post("/voice/mouth")
async def download_mouth():
    """His press in Settings, as with the second ear."""
    kokoro.MODEL.start()
    return kokoro.MODEL.status()


@router.delete("/voice/mouth")
async def remove_mouth():
    await kokoro.MODEL.remove()
    return kokoro.MODEL.status()


@router.post("/voice/mouth/sample")
async def sample(voice: Literal["am_fenrir", "am_michael", "bm_daniel", "bm_george"] = Body(embed=True)):
    """His press on one of its voices in Settings: a sentence of it, 24 kHz mono, 16-bit little-endian. Never into a call."""
    if calls.talking() or not kokoro.usable("en"):
        raise HTTPException(status_code=409, detail="not now")
    try:
        return {"pcm": base64.b64encode(await kokoro.sample(voice)).decode()}
    except kokoro.Failed:
        raise HTTPException(status_code=503, detail="the voice did not speak") from None
