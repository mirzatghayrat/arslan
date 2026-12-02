"""A model's write that repeats an entry its context can't show changes nothing of that entry (review of #1064).

Before, `create` sent the repeat through `revise`: a waiting, quarantined or superseded note came back to active at
version 2, and an "about you" repeat of a hidden preference filed a proposal on it. The model was answered as for a
fresh write at version 1 (#1064's `_answer`), then saw the old entry at version 2 in its next listing. Now such a repeat
is a fresh entry beside the hidden one, which stays as it was. And with memory off, `memory_note`'s room check leaves
out the entries it never shows, so a refused add no longer tells their size. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry
from server.services import memory_tools_v2
from server.services.memory_repository import repository
from tests.server.test_inb2_about_you_direct import USER, _ctx, _pending, _write, memory  # noqa: F401  (the fixture)

NOTE = "Synthetic: the build machine uses fish"


async def _stored(text, *, kind="experience", core="notes", **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind=kind, scope=MemoryScope(kind="global"), core=core,
                                             **fields), USER)


async def _rows(db, text):
    async with db() as session:
        return [(row.id, row.status, row.version) for row in (await session.scalars(
            select(MemoryEntry).order_by(MemoryEntry.created_at))).all()
            if row.id and await _content(session, row) == text]


async def _content(session, row):
    from server.db.companion_models import MemoryRevision
    return (await session.get(MemoryRevision, row.current_revision_id)).content


HIDDEN = {
    "waiting": {"status": "proposed", "confirmed_at": None, "confirmation_kind": None},
    "quarantined": {"status": "quarantined"},
    "superseded": {"status": "superseded"},
}


@pytest.mark.parametrize("state", list(HIDDEN))
async def test_a_repeat_of_a_hidden_note_is_a_fresh_write_and_leaves_it_alone(memory, state):  # noqa: F811
    stored = await _stored(NOTE)
    async with memory() as session:
        other = (await _stored("Synthetic: the newer note")) if state == "superseded" else None
        values = {**HIDDEN[state], **({"superseded_by": other["id"]} if other else {})}
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == stored["id"]).values(**values))
        await session.commit()
    out = await _write("memory_note", NOTE, entry={"set": "notes"})
    rows = dict((entry_id, (status, version)) for entry_id, status, version in await _rows(memory, NOTE))
    assert rows[stored["id"]] == (HIDDEN[state]["status"], stored["version"])       # untouched
    assert out["id"] != stored["id"] and rows[out["id"]] == (out["status"], 1) and out["version"] == 1
    again = await _write("memory_note", NOTE, entry={"set": "notes"})                # no third entry
    assert len(await _rows(memory, NOTE)) == 2 and again["id"] in rows


async def test_an_about_you_repeat_of_a_hidden_preference_files_nothing_on_it(memory):  # noqa: F811
    """The user's sensitive preference is hidden where sensitive memory isn't allowed: the model's note of the same
    words used to file a proposal against it ("put it in view")."""
    mine = await _stored("Synthetic: the user is training for a marathon", kind="preference", core=None,
                         sensitivity="sensitive", sensitive_acknowledged=True)
    out = await _write("memory_note", "Synthetic: the user is training for a marathon")
    assert await _pending(memory, mine["id"]) == 0 and out["id"] != mine["id"] and out["version"] == 1
    async with memory() as session:
        assert (await session.get(MemoryEntry, mine["id"])).version == mine["version"]


async def test_a_repeat_of_an_entry_the_model_sees_still_lands_on_it(memory):  # noqa: F811
    stored = await _stored(NOTE)
    out = await _write("memory_note", NOTE, entry={"set": "notes"})
    assert out["id"] == stored["id"] and len(await _rows(memory, NOTE)) == 1


async def test_with_memory_off_a_full_set_holds_the_add_and_answers_as_for_one_that_fits(memory, monkeypatch):  # noqa: F811
    """A hidden entry and a full room: a refused add told the model the hidden entry's size (review of #1064); not
    refusing let a memory-off add push the user's older entry out of the memory block, which fills each set newest
    first (review of #1071). Now an add that doesn't fit waits for the user ("To sort"). The audit's three conditions:
    (1) the answer is byte for byte the one an add that fits gets, apart from the new entry's own id, `note` included;
    (2) that id is always the new entry's; (3) the user's yes meets the same room check."""
    from arslan.companion.memory import MemoryError
    from server.db.models import MemoryProposal
    from server.services import personal_context as pc
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 100))
    monkeypatch.setattr(pc, "CORE_ABOUT_YOU_CHARS", 100)
    older = "Synthetic: hidden entry of forty chars.."
    kept = await _stored(older, kind="preference", core="about_you")
    off = dataclasses.replace(_ctx(), no_memory=True)
    fits = await _write("memory_note", "y" * 50, ctx=off)                        # 40 + 50 fit in 100
    overflows = await _write("memory_note", "x" * 55, ctx=off)                   # 90 + 55 don't
    assert {k: v for k, v in fits.items() if k != "id"} == {k: v for k, v in overflows.items() if k != "id"}  # (1)
    assert fits["status"] == "active" and fits["note"] == "Takes effect from the next turn."
    assert "used_chars" not in overflows and "entries" not in overflows
    rows = {text: await _rows(memory, text) for text in ("y" * 50, "x" * 55)}
    assert rows == {"y" * 50: [(fits["id"], "active", 1)], "x" * 55: [(overflows["id"], "proposed", 1)]}   # (2)
    assert kept["id"] not in (fits["id"], overflows["id"])
    block = await pc.assemble(context=_ctx())
    assert older in block.text and "x" * 55 not in block.text                   # the older entry keeps its place
    async with memory() as session:
        [proposal] = (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == overflows["id"], MemoryProposal.status == "pending"))).all()
    async with repository() as repo:                                             # (3) the user decides what gives way
        with pytest.raises(MemoryError, match="core_set_full"):
            await repo.resolve_proposal(proposal.id, accept=True, actor=USER)
    async with repository() as repo:
        await repo.set_status(fits["id"], 1, "paused", USER)
    async with repository() as repo:
        assert (await repo.resolve_proposal(proposal.id, accept=True, actor=USER))["status"] == "active"


async def test_an_explicit_save_repeating_a_waiting_entry_is_a_fresh_write(memory):  # noqa: F811
    """`remember` on the user's explicit request to save these words, where memory is off: the waiting entry used to
    come back to active at version 2. (A plain repeat of a waiting preference changes nothing: INB2 keeps it waiting.)"""
    import hashlib

    from arslan.companion.memory import MemoryActor, normalized_memory
    text = "Synthetic: prefers window seats"
    async with repository() as repo:
        waiting = await repo.create(MemoryWrite(content=text, kind="preference", scope=MemoryScope(kind="global")),
                                    MemoryActor(origin="extractor", conversation_id="c-elsewhere"))
    assert waiting["status"] == "proposed"
    ctx = dataclasses.replace(_ctx(), model_is_local=False, no_memory=True, explicit_save_ref="m-1",
                              explicit_save_digest=hashlib.sha256(normalized_memory(text).encode()).hexdigest(),
                              allow_global_save=True)
    out = await _write("remember", text, ctx=ctx)
    rows = dict((entry_id, (status, version)) for entry_id, status, version in await _rows(memory, text))
    assert rows[waiting["id"]] == ("proposed", waiting["version"]) and rows[out["id"]] == ("active", 1)
    assert out["status"] == "active" and out["version"] == 1


async def test_repeats_the_model_never_sees_add_one_entry_and_always_answer_with_it(memory):  # noqa: F811
    """F1 of #1071's review: with memory off every entry is hidden. The first "about you" repeat of an unmarked
    preference makes one entry beside it; later repeats land on that one, never on the hidden preference (its id)."""
    text = "Synthetic: prefers aisle seats"
    hidden = await _stored(text, kind="preference", core=None)
    off = dataclasses.replace(_ctx(), no_memory=True)
    answers = [await _write("memory_note", text, ctx=off) for _ in range(3)]
    assert len(await _rows(memory, text)) == 2
    assert len({out["id"] for out in answers}) == 1 and answers[0]["id"] != hidden["id"]


async def test_same_words_rows_without_a_key_never_swallow_the_write(memory):  # noqa: F811
    """F2 of #1071's review: rows migrated from v1 carry no `dedup_key`, so an upgraded install can hold two hidden rows
    with the same words. A model's note answered "saved" with one of their ids, and nothing took effect."""
    from server.db.companion_models import MemoryRevision
    first = await _stored(NOTE)
    async with memory() as session:
        entry = await session.get(MemoryEntry, first["id"])
        revision = await session.get(MemoryRevision, entry.current_revision_id)
        twin_id, twin_revision = "00000000-0000-4000-8000-0000000000aa", "00000000-0000-4000-8000-0000000000ab"
        session.add(MemoryEntry(**{c.name: getattr(entry, c.name) for c in MemoryEntry.__table__.columns
                                   if c.name not in {"id", "current_revision_id", "dedup_key"}},
                                id=twin_id, current_revision_id=twin_revision, dedup_key=None))
        await session.flush()
        session.add(MemoryRevision(**{c.name: getattr(revision, c.name) for c in MemoryRevision.__table__.columns
                                      if c.name not in {"id", "entry_id"}}, id=twin_revision, entry_id=twin_id))
        await session.execute(update(MemoryEntry).where(MemoryEntry.id.in_((first["id"], twin_id))).values(
            status="quarantined", dedup_key=None))
        await session.commit()
    out = await _write("memory_note", NOTE, entry={"set": "notes"})
    rows = dict((entry_id, (status, version)) for entry_id, status, version in await _rows(memory, NOTE))
    assert out["id"] not in (first["id"], twin_id) and rows[out["id"]] == ("active", 1) == (out["status"], 1)
    assert rows[first["id"]][0] == rows[twin_id][0] == "quarantined"


async def test_the_users_yes_to_an_entry_made_beside_a_hidden_one_takes_effect(memory):  # noqa: F811
    """F3 of #1071's review: the entry made beside a hidden one has no key, and accepting its proposal (its own words)
    was refused with memory_already_stored while the hidden one kept the key."""
    from server.db.models import MemoryProposal
    text = "Synthetic: the user is learning the cello"
    hidden = await _stored(text, kind="preference", core=None, sensitivity="sensitive", sensitive_acknowledged=True)
    out = await _write("memory_note", text, present=False)                   # not present: it waits
    assert out["id"] != hidden["id"]
    async with memory() as session:
        [proposal] = (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == out["id"], MemoryProposal.status == "pending"))).all()
    async with repository() as repo:
        accepted = await repo.resolve_proposal(proposal.id, accept=True, actor=USER, sensitive_acknowledged=True)
    assert accepted["status"] == "active"


async def test_a_noticed_repeat_never_revives_a_hidden_entry(memory):  # noqa: F811
    """F5 of #1071's review: the after-turn extractor created without `shows`, so a noticed repeat brought a quarantined
    entry back at version 2."""
    from server.services import personal_context as pc
    from server.services import turn_facts
    text = "Synthetic: the user prefers metric units"
    hidden = await _stored(text, kind="preference", core=None)
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == hidden["id"]).values(
            **HIDDEN["quarantined"]))
        await session.commit()
    with pc.bind(dataclasses.replace(_ctx(), auto_activate_noticed=True)):
        [fact] = await turn_facts.save_facts([{"content": text}])
    rows = dict((entry_id, (status, version)) for entry_id, status, version in await _rows(memory, text))
    assert rows[hidden["id"]] == ("quarantined", hidden["version"]) and fact.entry_id != hidden["id"]




async def test_after_the_hidden_entry_comes_back_a_repeat_still_answers_with_the_one_made_beside_it(memory):  # noqa: F811
    """F1 of #1071's review, the other order: a waiting note is hidden, so a repeat (memory off) makes one beside it.
    The user then confirms the waiting one: both now take the repeat unchanged, and the repeat answers with the newest,
    the id the model already had, not the confirmed entry's."""
    stored = await _stored(NOTE)
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == stored["id"]).values(**HIDDEN["waiting"]))
        await session.commit()
    off = dataclasses.replace(_ctx(), no_memory=True)
    first = await _write("memory_note", NOTE, ctx=off, entry={"set": "notes"})
    assert first["id"] != stored["id"]
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == stored["id"]).values(
            status="active", confirmation_kind="user_form", confirmed_at=datetime.utcnow()))
        await session.commit()
    again = await _write("memory_note", NOTE, ctx=off, entry={"set": "notes"})
    assert again["id"] == first["id"] and len(await _rows(memory, NOTE)) == 2
