"""I5, the user's side (the user, 2026-12-03: delete them together). Copies of the same words, of the same kind, in the
same scope (a model's repeat made beside an entry its context couldn't show, #1071) are one row in the Memory list,
and Delete takes every copy, each erased in full. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.models import MemoryProposal
from server.services.memory_repository import repository
from tests.server.test_companion_api import api  # noqa: F401  (the fixture)
from tests.server.test_inb2_about_you_direct import USER, _ctx, _write, memory  # noqa: F401  (the fixture)

TEXT = "Synthetic: the user waters the plants on Sundays"


async def _stored(text=TEXT, *, kind="preference", scope=None, **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind=kind, scope=scope or MemoryScope(kind="global"),
                                             **fields), USER)


async def _set(db, entry_id, **values):
    async with db() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == entry_id).values(**values))
        await session.commit()


async def _copy(db, **fields):
    """A second entry with the same words and no key, as a copy made beside an entry is (#1071)."""
    first = await _stored(**fields)
    second = await _stored(TEXT + " (draft)", **fields)
    async with db() as session:
        entry = await session.get(MemoryEntry, first["id"])
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == second["id"]).values(
            normalized_hash=entry.normalized_hash, dedup_key=None))
        await session.execute(update(MemoryRevision).where(
            MemoryRevision.id == second["revision_id"]).values(content=TEXT))
        await session.commit()
    return first["id"], second["id"]


async def _listed(text=TEXT):
    async with repository() as repo:
        return [row for row in await repo.list_entries() if row["content"] == text]


async def _delete(row):
    async with repository() as repo:
        result = await repo.delete_entry(row["id"], row["version"], USER)
        await repo.db.commit()
        return result


async def _entries(db, ids):
    async with db() as session:
        return {row.id: row for row in (await session.execute(
            select(MemoryEntry).where(MemoryEntry.id.in_(ids)))).scalars().all()}


@pytest.mark.asyncio
async def test_a_repeat_made_beside_a_hidden_entry_is_one_row_and_one_delete_takes_both(memory):  # noqa: F811
    """The case #1071 left open: the model's repeat of a sensitive entry it can't see makes a copy beside it."""
    hidden = await _stored(sensitivity="sensitive")
    ctx = dataclasses.replace(_ctx(), model_is_local=False, cloud_memory_default=True, cloud_memory_allowed=True)
    await _write("remember", TEXT, ctx=ctx)
    async with memory() as session:
        copies = (await session.execute(select(MemoryEntry.id).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).where(
            MemoryRevision.content == TEXT, MemoryEntry.status != "deleted"))).scalars().all()
    assert len(copies) == 2 and hidden["id"] in copies
    [row] = await _listed()
    assert row["copies"] == 2 and row["sensitivity"] == "sensitive"
    result = await _delete(row)
    assert set(result["copies_deleted"]) | {result["id"]} == set(copies)
    assert all(entry.status == "deleted" for entry in (await _entries(memory, copies)).values())
    assert await _listed() == []


@pytest.mark.asyncio
async def test_each_copy_is_erased_in_full(memory):  # noqa: F811
    first, second = await _copy(memory)
    async with memory() as session:
        session.add(MemoryProposal(table_name="memory_entries", target_entry_id=first, kind="edit", status="pending", reason="synthetic",
                                   candidate={"content": TEXT}))
        await session.commit()
    [row] = await _listed()
    await _delete(row)
    async with memory() as session:
        for entry_id in (first, second):
            entry = await session.get(MemoryEntry, entry_id)
            assert (entry.status, entry.normalized_hash, entry.dedup_key) == ("deleted", None, None)
            revisions = (await session.execute(select(MemoryRevision).where(
                MemoryRevision.entry_id == entry_id))).scalars().all()
            assert [r.content for r in revisions] == [None]
            assert not (await session.execute(select(MemorySource).where(
                MemorySource.entry_id == entry_id))).scalars().all()
        proposal = (await session.execute(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == first))).scalars().one()
        assert (proposal.status, proposal.candidate) == ("dismissed", None)


@pytest.mark.asyncio
async def test_other_kinds_and_scopes_with_the_same_words_stay(memory):  # noqa: F811
    first, _ = await _copy(memory)
    other_kind = await _stored(kind="experience")
    other_scope = await _stored(TEXT + " (elsewhere)")
    async with memory() as session:
        twin = (await session.execute(select(MemoryEntry).where(MemoryEntry.id == first))).scalars().one()
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == other_scope["id"]).values(
            scope_kind="project", scope_id="p-forget", normalized_hash=twin.normalized_hash))
        await session.execute(update(MemoryRevision).where(
            MemoryRevision.id == other_scope["revision_id"]).values(content=TEXT))
        await session.commit()
    rows = await _listed()
    assert sorted(row["copies"] for row in rows) == [1, 1, 2]
    await _delete(next(row for row in rows if row["copies"] == 2))
    kept = await _entries(memory, [other_kind["id"], other_scope["id"]])
    assert {entry.status for entry in kept.values()} == {"active"}
    assert sorted(row["id"] for row in await _listed()) == sorted([other_kind["id"], other_scope["id"]])


@pytest.mark.asyncio
async def test_a_row_shows_its_most_live_copy_and_the_strictest_settings(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, second, status="paused", sensitivity="sensitive")
    await _set(memory, first, use_policy="local_only")
    [row] = await _listed()
    # A row never reads paused while a copy is still active.
    assert (row["id"], row["status"]) == (first, "active")
    assert (row["sensitivity"], row["use_policy"]) == ("sensitive", "local_only")


@pytest.mark.asyncio
async def test_deleting_from_any_copy_takes_them_all_and_a_stale_version_still_conflicts(memory):  # noqa: F811
    first, second = await _copy(memory)
    async with repository() as repo:
        entry = await repo.get(second)
        from arslan.companion.memory import MemoryError
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.delete_entry(second, entry.version + 1, USER)
        result = await repo.delete_entry(second, entry.version, USER)
        await repo.db.commit()
    assert result["copies_deleted"] == [first]
    assert {entry.status for entry in (await _entries(memory, [first, second])).values()} == {"deleted"}


@pytest.mark.asyncio
async def test_pages_count_rows_not_copies(memory):  # noqa: F811
    await _copy(memory)
    for n in range(3):
        await _stored(f"Synthetic: plant number {n}")
    async with repository() as repo:
        everything = await repo.list_entries()
        first_page = await repo.list_entries(limit=2)
        rest = await repo.list_entries(limit=2, offset=2)
    assert len(everything) == 4
    assert [row["id"] for row in first_page + rest] == [row["id"] for row in everything]


async def _three(db):
    """Three copies of one statement, one of them waiting (To sort): the Memory list doesn't show that one."""
    first, second = await _copy(db)
    third = await _stored(TEXT + " (third)")
    async with db() as session:
        entry = await session.get(MemoryEntry, first)
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == third["id"]).values(
            normalized_hash=entry.normalized_hash, dedup_key=None, status="proposed", confirmed_at=None,
            confirmation_kind=None))
        await session.execute(update(MemoryRevision).where(
            MemoryRevision.id == third["revision_id"]).values(content=TEXT))
        await session.commit()
    return [first, second, third["id"]]


@pytest.mark.asyncio
async def test_the_count_a_row_shows_is_the_count_the_delete_removes(memory):  # noqa: F811
    """The audit (2026-12-03): one row that removes three must say three, unlisted copies included."""
    ids = await _three(memory)
    [row] = await _listed()
    assert row["copies"] == 3
    async with repository() as repo:
        result = await repo.delete_entry(row["id"], row["version"], USER, expected_copies=row["copies"])
        await repo.db.commit()
    removed = {result["id"], *result["copies_deleted"]}
    assert len(removed) == row["copies"] and removed == set(ids)
    assert {entry.status for entry in (await _entries(memory, ids)).values()} == {"deleted"}


@pytest.mark.asyncio
async def test_a_count_that_no_longer_holds_deletes_nothing(memory):  # noqa: F811
    """A copy made after the row was shown: the confirmation said two, so a delete of three is refused."""
    first, second = await _copy(memory)
    [row] = await _listed()
    assert row["copies"] == 2
    ids = await _three(memory)                                   # now three (and another statement's pair)
    from arslan.companion.memory import MemoryError
    async with repository() as repo:
        current = await repo.get(row["id"])
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.delete_entry(row["id"], current.version, USER, expected_copies=2)
    assert "deleted" not in {entry.status for entry in (await _entries(memory, [first, second, *ids])).values()}


@pytest.mark.asyncio
async def test_a_caller_that_names_no_count_deletes_one_entry_only(memory, api):  # noqa: F811
    """The API: the chat line's Undo names no count, so it never takes a copy it didn't make (refused instead); a
    single entry still goes."""
    first, second = await _copy(memory)
    alone = await _stored("Synthetic: a single memory")
    if True:
        entry = (await api.get(f"/api/v1/memory/entries/{first}")).json()
        refused = await api.delete(f"/api/v1/memory/entries/{first}", params={"expected_version": entry["version"]})
        assert refused.status_code == 409
        gone = await api.delete(f"/api/v1/memory/entries/{alone['id']}", params={"expected_version": alone["version"]})
        assert gone.status_code == 200
        both = await api.delete(f"/api/v1/memory/entries/{first}",
                                params={"expected_version": entry["version"], "expected_copies": 2})
        assert both.status_code == 200 and both.json()["copies_deleted"] == [second]
