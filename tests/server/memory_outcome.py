"""What a memory tool's write became, read from the store. The model's answer no longer says (the audit's property
after #1071): a write the user didn't make is answered `{"ok", "id", "recorded"}`, plus `waits: true` when it waits for
a reason the model can see, the same either way, so tests that check the outcome read it here."""
from __future__ import annotations

from sqlalchemy import select

from server.db.models import MemoryEntry, MemoryProposal
from server.services.memory_repository import repository

ANSWER = {"ok", "id", "recorded"}


async def became(out: dict) -> str:
    """The entry's status, or "proposed" for an active entry with an edit waiting on it (a model's supersede or replace
    is a proposal against the entry). Asserts the answer is the uniform one."""
    assert set(out) - {"waits"} == ANSWER and out["recorded"] is True and out.get("waits", True) is True, out
    async with repository() as repo:
        entry = await repo.db.get(MemoryEntry, out["id"])
        waiting = await repo.db.scalar(select(MemoryProposal.id).where(
            MemoryProposal.target_entry_id == out["id"], MemoryProposal.status == "pending").limit(1))
    return "proposed" if entry.status == "active" and waiting is not None else entry.status


async def version_of(out: dict) -> int:
    """The stored version of the entry a write was answered with."""
    assert set(out) - {"waits"} == ANSWER, out
    async with repository() as repo:
        return (await repo.db.get(MemoryEntry, out["id"])).version
