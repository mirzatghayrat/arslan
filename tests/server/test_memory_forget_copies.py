"""I5, the user's side (the user, 2026-12-03: delete them together). Copies of the same words, of the same kind, in the
same scope (a model's repeat made beside an entry its context couldn't show, #1071) are one row in the Memory list,
and Delete takes every copy, each erased in full. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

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
        result = await repo.delete_entry(row["id"], row["version"], USER, expected_copies=row["copies"])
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
    ctx = dataclasses.replace(_ctx(), model_is_local=False, cloud_memory_default=True)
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
async def test_a_row_shows_its_most_live_copy_and_warns_with_the_strictest_sensitivity(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, second, status="paused", sensitivity="sensitive")
    await _set(memory, first, use_policy="local_only")
    [row] = await _listed()
    # A row never reads paused while a copy is still active; its use is that copy's own.
    assert (row["id"], row["status"], row["use_policy"]) == (first, "active", "local_only")
    assert (row["sensitivity"], row["strictest_sensitivity"]) == ("normal", "sensitive")


@pytest.mark.asyncio
async def test_deleting_from_any_copy_takes_them_all_and_a_stale_version_still_conflicts(memory):  # noqa: F811
    first, second = await _copy(memory)
    async with repository() as repo:
        entry = await repo.get(second)
        from arslan.companion.memory import MemoryError
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.delete_entry(second, entry.version + 1, USER, expected_copies=2)
        result = await repo.delete_entry(second, entry.version, USER, expected_copies=2)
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


# -- review of #1116, M1: the row is its most exposed copy ---------------------------------------------------------

async def _core(db, entry_id, core):
    async with db() as session:
        entry = await session.get(MemoryEntry, entry_id)
        revision = await session.get(MemoryRevision, entry.current_revision_id)
        revision.structured_value = {**(revision.structured_value or {}), "core": core}
        await session.commit()


@pytest.mark.asyncio
async def test_the_reviewers_probe_the_row_is_the_copy_that_goes_out(memory):  # noqa: F811
    """The user's entry, cloud-allowed and in view; the model's later copy beside it, local only and not in view. The
    row is the user's entry with its own use and membership, so it never reads "Local only" while that one goes out,
    and keep-in-view or edit reach it."""
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="cloud_allowed")
    await _core(memory, first, "about_you")
    await _set(memory, second, use_policy="local_only")
    [row] = await _listed()
    assert (row["id"], row["use_policy"], row["core"], row["copies"]) == (first, "cloud_allowed", "about_you", 2)


@pytest.mark.asyncio
async def test_the_loosest_use_leads_even_when_older(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="cloud_allowed")
    await _set(memory, second, use_policy="local_only")
    [row] = await _listed()
    assert (row["id"], row["use_policy"]) == (first, "cloud_allowed")


@pytest.mark.asyncio
async def test_an_older_copy_in_view_leads(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="local_only")
    await _set(memory, second, use_policy="local_only")
    await _core(memory, first, "about_you")
    [row] = await _listed()
    assert (row["id"], row["core"]) == (first, "about_you")


@pytest.mark.asyncio
async def test_alike_copies_show_the_newest(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="local_only")
    await _set(memory, second, use_policy="local_only")
    [row] = await _listed()
    assert row["id"] == second


@pytest.mark.asyncio
async def test_sensitivity_warns_with_the_strictest_but_the_row_keeps_its_own(memory):  # noqa: F811
    """The tag warns with the strictest copy's sensitivity; the row's own value, which an edit sends back, is the
    lead's, so keep-in-view never quietly tightens the lead."""
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="cloud_allowed")
    await _set(memory, second, use_policy="local_only", sensitivity="sensitive")
    [row] = await _listed()
    assert (row["id"], row["sensitivity"], row["strictest_sensitivity"]) == (first, "normal", "sensitive")


@pytest.mark.asyncio
async def test_a_copy_in_another_project_is_its_own_row_and_stays(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, scope_kind="project", scope_id="p-one")
    await _set(memory, second, scope_kind="project", scope_id="p-two")
    rows = await _listed()
    assert sorted(row["copies"] for row in rows) == [1, 1]
    await _delete(next(row for row in rows if row["id"] == first))
    assert (await _entries(memory, [second]))[second].status == "active"


@pytest.mark.asyncio
async def test_another_owners_copy_is_never_counted_or_deleted(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, second, owner_id="someone-else")
    [row] = await _listed()
    assert (row["id"], row["copies"]) == (first, 1)
    await _delete(row)
    assert (await _entries(memory, [second]))[second].status == "active"


@pytest.mark.asyncio
async def test_a_copy_gone_since_the_row_was_shown_refuses_the_delete(memory):  # noqa: F811
    ids = await _three(memory)
    [row] = await _listed()
    assert row["copies"] == 3
    await _set(memory, ids[2], status="deleted", normalized_hash=None)        # gone meanwhile
    from arslan.companion.memory import MemoryError
    async with repository() as repo:
        current = await repo.get(row["id"])
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.delete_entry(row["id"], current.version, USER, expected_copies=3)
    assert {entry.status for entry in (await _entries(memory, ids[:2])).values()} == {"active"}


# -- #1116 round 3 (P3 redesign): the row's tags are aggregates over its copies -----------------------------------

@pytest.mark.asyncio
async def test_the_reviewers_memory_note_probe_shows_what_is_in_effect(memory):  # noqa: F811
    """#1071's memory_note path: the user's A, cloud-allowed and not in view; the model's "about you" add of the same
    words in a context that can't show A makes B beside it, local only and in view. The row says what is in effect:
    in view (B) and cloud-allowed (A), and that its copies differ."""
    user = await _stored(use_policy="cloud_allowed")
    hidden = dataclasses.replace(_ctx(), model_is_local=False, cloud_memory_default=False)
    out = await _write("memory_note", TEXT, ctx=hidden)
    assert out["id"] != user["id"]
    model = (await _entries(memory, [out["id"]]))[out["id"]]
    assert (model.status, model.use_policy) == ("active", "local_only")
    [row] = await _listed()
    assert (row["in_view"], row["loosest_use"], row["copies_differ"], row["copies"]) == (
        "about_you", "cloud_allowed", True, 2)
    assert [copy["id"] for copy in row["in_view_copies"]] == [out["id"]]


@pytest.mark.asyncio
async def test_only_active_copies_say_what_is_in_effect(memory):  # noqa: F811
    """A paused copy, in view and cloud-allowed, neither puts the row in view nor lifts "Local only"; the active copy
    leads; sensitivity still warns with the strictest of all."""
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="local_only")
    await _set(memory, second, status="paused", use_policy="cloud_allowed", sensitivity="sensitive")
    await _core(memory, second, "about_you")
    [row] = await _listed()
    assert (row["id"], row["status"]) == (first, "active")
    assert (row["in_view"], row["loosest_use"], row["in_view_copies"]) == (None, "local_only", [])
    assert (row["strictest_sensitivity"], row["copies_differ"]) == ("sensitive", True)


@pytest.mark.asyncio
async def test_every_active_in_view_copy_is_listed_for_take_out(memory):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="local_only", sensitivity="sensitive")
    await _set(memory, second, use_policy="local_only")
    await _core(memory, first, "about_you")
    await _core(memory, second, "about_you")
    [row] = await _listed()
    assert sorted((c["id"], c["sensitivity"]) for c in row["in_view_copies"]) == sorted(
        [(first, "sensitive"), (second, "normal")])
    assert (row["in_view"], row["copies_differ"]) == ("about_you", False)


@pytest.mark.asyncio
async def test_a_single_entry_reads_as_itself(memory):  # noqa: F811
    alone = await _stored("Synthetic: a single memory", use_policy="local_only")
    [row] = [r for r in (await _listed("Synthetic: a single memory"))]
    assert row["id"] == alone["id"]
    assert (row["copies"], row["loosest_use"], row["in_view"], row["in_view_copies"], row["copies_differ"]) == (
        1, "local_only", None, [], False)


@pytest.mark.asyncio
async def test_the_repository_default_never_deletes_a_twin(memory):  # noqa: F811
    first, second = await _copy(memory)
    from arslan.companion.memory import MemoryError
    async with repository() as repo:
        entry = await repo.get(first)
        with pytest.raises(MemoryError, match="memory_version_conflict"):
            await repo.delete_entry(first, entry.version, USER)
    assert {e.status for e in (await _entries(memory, [first, second])).values()} == {"active"}


@pytest.mark.asyncio
@pytest.mark.parametrize("axis", ["use", "view"])
async def test_copies_differ_on_either_axis_alone(memory, axis):  # noqa: F811
    first, second = await _copy(memory)
    await _set(memory, first, use_policy="local_only")
    await _set(memory, second, use_policy="cloud_allowed" if axis == "use" else "local_only")
    if axis == "view":
        await _core(memory, first, "about_you")
    [row] = await _listed()
    assert row["copies_differ"] is True


@pytest.mark.asyncio
async def test_pausing_every_listed_active_copy_leaves_none_active(memory):  # noqa: F811
    """The audit on round 3: two active copies, Pause (the page pauses each copy the row lists), none active, and the
    row then reads paused."""
    first, second = await _copy(memory)
    [row] = await _listed()
    assert sorted(copy["id"] for copy in row["active_copies"]) == sorted([first, second])
    for copy in row["active_copies"]:
        async with repository() as repo:
            await repo.set_status(copy["id"], copy["version"], "paused", USER)
            await repo.db.commit()
    assert {e.status for e in (await _entries(memory, [first, second])).values()} == {"paused"}
    [row] = await _listed()
    assert (row["status"], row["active_copies"]) == ("paused", [])


async def test_the_entries_in_view_are_listed_whatever_their_age(memory, api):  # noqa: F811
    """The Memory page loads the newest 100 rows; its card "always in view" lists these, each row as the list has it."""
    first, second = await _copy(memory)
    old = datetime.utcnow() - timedelta(days=90)
    await _set(memory, first, updated_at=old)
    await _set(memory, second, updated_at=old)
    await _core(memory, first, "about_you")
    notes = await _stored("Synthetic: the shed key hangs left", kind="experience", core="notes")
    paused = await _stored("Synthetic: a paused habit", core="about_you")
    await _set(memory, paused["id"], status="paused")
    out = await _stored("Synthetic: taken out of view", core="about_you")
    await _core(memory, out["id"], None)
    await _stored("Synthetic: never in view")
    rows = (await api.get("/api/v1/memory/entries?in_view=true")).json()
    assert [(row["id"], row["in_view"], row["copies"]) for row in rows] == [(notes["id"], "notes", 1), (first, "about_you", 2)]
    every = (await api.get("/api/v1/memory/entries")).json()
    assert len(every) == 5                                                              # the plain list is as it was
    assert [row for row in every if row["in_view"] and row["status"] == "active"] == rows
