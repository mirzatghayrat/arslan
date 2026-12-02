"""A model's write that repeats an entry its context can't show changes nothing of that entry (review of #1064).

Before, `create` sent the repeat through `revise`: a waiting, quarantined or superseded note came back to active at
version 2, and an "about you" repeat of a hidden preference filed a proposal on it. The model was answered as for a
fresh write at version 1 (#1064's `_answer`), then saw the old entry at version 2 in its next listing. Now such a repeat
is a fresh entry beside the hidden one, which stays as it was. And with memory off, `memory_note`'s room check leaves
out the entries it never shows, so a refused add no longer tells their size. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses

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


async def test_with_memory_off_the_room_check_leaves_out_what_it_never_shows(memory, monkeypatch):  # noqa: F811
    """A 40-character hidden entry and a room of 100: a 61-character add was refused and a 59-character one saved,
    which told the model the hidden entry's size (review of #1064). Now both answer as with nothing stored."""
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 100))
    await _stored("Synthetic: hidden entry of forty chars..", kind="preference", core="about_you")
    off = dataclasses.replace(_ctx(), no_memory=True)
    for text in ("x" * 61, "y" * 59):
        out = await _write("memory_note", text, ctx=off)
        assert out.get("code") != "core_set_full" and out["version"] == 1, out
    refused = await _write("memory_note", "z" * 101, ctx=off)                      # the room itself still holds
    assert refused["code"] == "core_set_full" and "used_chars" not in refused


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


async def test_repeats_the_model_never_sees_add_one_entry_at_most(memory):  # noqa: F811
    """With memory off every entry is hidden: each "about you" repeat of a preference from outside the set would have
    made another entry beside it. One is made, then the repeats are deduplicated."""
    text = "Synthetic: prefers aisle seats"
    await _stored(text, kind="preference", core=None)
    off = dataclasses.replace(_ctx(), no_memory=True)
    for _ in range(3):
        await _write("memory_note", text, ctx=off)
    assert len(await _rows(memory, text)) == 2
