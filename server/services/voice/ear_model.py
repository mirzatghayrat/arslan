"""The model of the second ear, Transcribe 2, and whether a call has offered it to him."""
from __future__ import annotations

from server.services.voice.pinned import File, Model

#: Less memory than this and the ear is not started (packaging/listen/voice/SecondEar.swift): then it is not offered either.
MEMORY = 16 << 30
# The download needs the length announced. On 2026-12-25 the host did: 200 for the whole file, content-length 2352361856.
MODEL = Model("the second ear's model", "hearing",                   # with the file as in desktop/src-tauri/src/voice.rs
              "https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf/resolve/c5ee570b152bafdede71a08da15a10526d889209/",
              (File("cohere-transcribe-2.0-Q8_0.gguf", 2_352_361_856,
                    "5541edf296d1c2eac72aa299d653ad750dc1161c8986e1a3df560c3f1507d9ca"),), MEMORY)
_OFFERED = "voice_ear_offered"


async def offered(db) -> bool:
    """A call has offered it to him, so no later one does. With the settings, not in the window: what that keeps goes when
    the server gets another port."""
    from server.db.models import Setting
    return await db.get(Setting, _OFFERED) is not None


async def set_offered(db) -> None:
    from server.db.models import Setting
    await db.merge(Setting(key=_OFFERED, value="true"))
    await db.commit()
