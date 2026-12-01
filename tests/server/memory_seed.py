"""Test helpers: a memory the user wrote (what POST /memory/entries stores), and the live ones as text.

They replace the fact-shaped helpers that went with /facts (orchestrator.memory.add_manual_fact, list_facts).
`id` is the entry's numeric alias, which the memory tools still accept as a `target_id`."""
from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.models import MemoryEntry, MemoryRevision
from server.services.memory_repository import repository


async def add_manual_fact(content: str, sensitive: bool = False) -> SimpleNamespace:
    async with repository() as repo:
        value = await repo.create(MemoryWrite(
            content=content, scope=MemoryScope(kind="global"),
            sensitivity="sensitive" if sensitive else "normal", sensitive_acknowledged=sensitive,
        ), MemoryActor(origin="user"))
        alias = await repo.compatibility_id(await repo.get(value["id"]))
    return SimpleNamespace(id=alias, entry_id=value["id"], version=value["version"],
                           status=value["status"], content=value["content"])


async def active_contents() -> list[str]:
    """The text of every active entry, oldest first."""
    async with repository() as repo:
        rows = (await repo.db.execute(select(MemoryRevision.content).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id,
        ).where(MemoryEntry.status == "active").order_by(MemoryEntry.created_at, MemoryEntry.id))).all()
    return [content for (content,) in rows]
