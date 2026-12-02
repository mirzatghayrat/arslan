"""A write that isn't the user's own, with the same words as an entry its context can't show (#1071 design note).

I1: it never makes or loosens an entry to be less restricted than an entry it matches (sensitivity, use, status).
I2: what the model is answered, and which id it gets, never depend on that entry: the same calls give the same results
in a store with the hidden entry and one without it ("two worlds"). I3: a model's edit is never refused for it.
I5: the memory block shows each statement once. Plus the room (option B): with what the model is shown deciding the
answer and what is stored deciding whether the write takes effect. Every value is synthetic.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryError, MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry, MemoryRevision
from server.db.models import MemoryProposal
from server.services import memory_tools_v2
from server.services import personal_context as pc
from server.services.memory_repository import repository
from tests.server.test_inb2_about_you_direct import USER, _ctx, _write, memory  # noqa: F401  (the fixture)
from tests.server.memory_outcome import became, version_of  # noqa: F401

TEXT = "Synthetic: the user takes the early train"
OFF = {"no_memory": True}
CLOUD = {"model_is_local": False, "cloud_memory_default": True, "cloud_memory_allowed": True}

# writer -> (tool, extra args, kind, core)
WRITERS = {
    "remember": ("remember", {}, "preference", None),
    "about_you": ("memory_note", {}, "preference", "about_you"),
    "notes": ("memory_note", {"set": "notes"}, "experience", "notes"),
}
# state -> (fields set on the hidden entry, the context the calls run in)
STATES = {
    "sensitive": ({"sensitivity": "sensitive"}, {}),
    "local-only-on-cloud": ({"use_policy": "local_only"}, CLOUD),
    "waiting": ({"status": "proposed", "confirmed_at": None, "confirmation_kind": None}, {}),
    "paused": ({"status": "paused"}, {}),
    "quarantined": ({"status": "quarantined"}, {}),
    "superseded": ({"status": "superseded"}, {}),
    "expired": ({"expires_at": datetime.utcnow() - timedelta(days=1)}, {}),
    "secret-never": ({"status": "quarantined", "sensitivity": "secret", "use_policy": "never"}, {}),
    "memory-off": ({}, OFF),
}
_SENS = ("normal", "unknown", "sensitive", "secret")
_USE = ("cloud_allowed", "local_only", "never")


async def _stored(text, *, kind, core, **fields):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=text, kind=kind, scope=MemoryScope(kind="global"), core=core,
                                             **fields), USER)


async def _hidden_twin(db, writer, state, text=TEXT):
    _, _, kind, core = WRITERS[writer]
    made = await _stored(text, kind=kind, core=core)
    fields = STATES[state][0]
    if fields:
        async with db() as session:
            await session.execute(update(MemoryEntry).where(MemoryEntry.id == made["id"]).values(**fields))
            await session.commit()
    return made["id"]


async def _call(writer, text, ctx):
    tool, extra, _, _ = WRITERS[writer]
    return await _write(tool, text, ctx=ctx, entry=extra or None)


async def _rows(db, text):
    async with db() as session:
        rows = (await session.execute(select(MemoryEntry, MemoryRevision).join(
            MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id).order_by(MemoryEntry.created_at))).all()
    return [entry for entry, revision in rows if revision.content == text]


def _normalized(results, hidden_id=None):
    """Ids replaced by the order they first appear in, so two worlds compare; a hidden id never appears."""
    names = {}
    out = []
    def name(value):
        assert value != hidden_id, "a hidden entry's id reached the model"
        return names.setdefault(value, f"id{len(names)}")
    for result in results:
        result = dict(result)
        if "id" in result:
            result["id"] = name(result["id"])
        if "entries" in result:
            result["entries"] = [{**row, "id": name(row["id"])} for row in result["entries"]]
        out.append(result)
    return out


# States whose twin binds nothing of the fresh entry (I1): there a later read is the same in both worlds too. Where I1
# binds (sensitivity, use, or a status that keeps it waiting), the fresh entry is missing from the writer's next
# listing: the one accepted difference, as if the user had tightened it in the meantime (I1 wins over I2).
UNBOUND = {"expired", "memory-off"}


async def _sequence(writer, ctx, state):
    """The same calls in each world: the write, the same write again, and (where nothing binds) the set's listing."""
    results = [await _call(writer, TEXT, ctx), await _call(writer, TEXT, ctx)]
    if WRITERS[writer][0] == "memory_note" and state in UNBOUND:
        member = WRITERS[writer][1].get("set", "about_you")
        results.append(await _write("memory_note", "x", ctx=ctx, action="replace",
                                    entry={"set": member, "id": "not-in-the-set"}))
    return results


# -- I2: two worlds ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_i2_the_model_gets_the_same_results_with_or_without_a_hidden_twin(memory, writer, state):  # noqa: F811
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    execution_db = memory
    without = _normalized(await _sequence(writer, ctx, state))
    # The second world: the same store after a reset, with the hidden entry written first.
    async with execution_db() as session:
        for table in ("memory_proposals", "memory_sources", "memory_revisions", "memory_entries"):
            await session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        await session.commit()
    hidden_id = await _hidden_twin(execution_db, writer, state)
    with_twin = _normalized(await _sequence(writer, ctx, state), hidden_id)
    assert with_twin == without


# -- I1: never less restricted -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", [s for s in STATES if s != "memory-off"])
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_i1_nothing_says_the_words_less_restrictedly_than_the_hidden_twin(memory, writer, state):  # noqa: F811
    hidden_id = await _hidden_twin(memory, writer, state)
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    await _call(writer, TEXT, ctx)
    rows = await _rows(memory, TEXT)
    twin = next(row for row in rows if row.id == hidden_id)
    held = twin.status in ("proposed", "paused", "quarantined", "superseded")
    for row in rows:
        if row.id == hidden_id:
            continue
        assert _SENS.index(row.sensitivity) >= _SENS.index({"secret": "unknown"}.get(twin.sensitivity, twin.sensitivity))
        assert _USE.index(row.use_policy) >= _USE.index(twin.use_policy)
        assert not (held and row.status == "active"), (state, row.status)
    assert (twin.version, twin.status) == (1, STATES[state][0].get("status", "active"))       # the twin is untouched


async def test_i1_a_noticed_repeat_lands_on_a_restricted_entry_unchanged_and_says_nothing(memory):  # noqa: F811
    """The extractor answers no model, so it may land on any entry it leaves unchanged; a restricted one's words are
    never stored again beside it."""
    from server.services import turn_facts
    hidden_id = await _hidden_twin(memory, "remember", "secret-never")
    with pc.bind(dataclasses.replace(_ctx(), auto_activate_noticed=True, cloud_memory_allowed=True)):
        assert await turn_facts.save_facts([{"content": TEXT}]) == []
    assert [row.id for row in await _rows(memory, TEXT)] == [hidden_id]


async def test_i1_an_explicit_save_is_the_users_yes(memory):  # noqa: F811
    """A waiting twin binds a write to wait, except the user's own explicit request to save these words."""
    import hashlib

    from arslan.companion.memory import normalized_memory
    await _hidden_twin(memory, "remember", "waiting")
    ctx = dataclasses.replace(_ctx(), **OFF, explicit_save_ref="m-1", allow_global_save=True,
                              explicit_save_digest=hashlib.sha256(normalized_memory(TEXT).encode()).hexdigest())
    out = await _write("remember", TEXT, ctx=ctx)
    assert next(row for row in await _rows(memory, TEXT) if row.id == out["id"]).status == "active"


# -- the other direction: a twin the context can see is landed on --------------------------------------------------

@pytest.mark.parametrize("writer", list(WRITERS))
async def test_a_twin_the_model_can_see_still_takes_the_repeat(memory, writer):  # noqa: F811
    _, _, kind, core = WRITERS[writer]
    seen = await _stored(TEXT, kind=kind, core=core)
    out = await _call(writer, TEXT, _ctx())
    assert out["id"] == seen["id"] and [row.id for row in await _rows(memory, TEXT)] == [seen["id"]]


async def test_a_repeat_lands_on_the_entry_its_own_earlier_write_made(memory):  # noqa: F811
    """With memory off every entry is hidden: the first repeat of an unmarked preference makes one entry, and the
    repeats after it land there (its writer holds that id), never on the hidden preference."""
    hidden = await _stored(TEXT, kind="preference", core=None)
    answers = [await _write("memory_note", TEXT, ctx=dataclasses.replace(_ctx(), **OFF)) for _ in range(3)]
    assert len({out["id"] for out in answers}) == 1 and answers[0]["id"] != hidden["id"]
    assert len(await _rows(memory, TEXT)) == 2


async def test_v1_same_words_rows_without_a_key_never_swallow_the_write(memory):  # noqa: F811
    """v1-migrated rows carry no `dedup_key`, so an upgraded install can hold two hidden rows with the same words."""
    first = await _hidden_twin(memory, "notes", "quarantined")
    async with memory() as session:
        entry = await session.get(MemoryEntry, first)
        revision = await session.get(MemoryRevision, entry.current_revision_id)
        twin_id, twin_revision = "00000000-0000-4000-8000-0000000000aa", "00000000-0000-4000-8000-0000000000ab"
        session.add(MemoryEntry(**{c.name: getattr(entry, c.name) for c in MemoryEntry.__table__.columns
                                   if c.name not in {"id", "current_revision_id", "dedup_key"}},
                                id=twin_id, current_revision_id=twin_revision, dedup_key=None))
        await session.flush()
        session.add(MemoryRevision(**{c.name: getattr(revision, c.name) for c in MemoryRevision.__table__.columns
                                      if c.name not in {"id", "entry_id"}}, id=twin_revision, entry_id=twin_id))
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == first).values(dedup_key=None))
        await session.commit()
    out = await _call("notes", TEXT, _ctx())
    assert out["id"] not in (first, twin_id) and len(await _rows(memory, TEXT)) == 3


# -- I3: a model's edit ------------------------------------------------------------------------------------------------

async def test_i3_a_model_edit_onto_a_hidden_entrys_words_is_never_refused(memory):  # noqa: F811
    mine = await _write("memory_note", "Synthetic: uses zsh", entry={"set": "notes"})
    hidden = await _hidden_twin(memory, "notes", "waiting", text="Synthetic: uses fish")
    out = await _write("memory_note", "Synthetic: uses fish", action="replace", entry={"set": "notes", "id": mine["id"]})
    assert out.get("code") is None and (await became(out)) == "active", out
    async with memory() as session:
        assert (await session.get(MemoryEntry, mine["id"])).dedup_key is None
        assert (await session.get(MemoryEntry, hidden)).status == "proposed"


async def test_i3_a_hidden_entrys_id_behaves_as_one_that_does_not_exist(memory):  # noqa: F811
    hidden = await _hidden_twin(memory, "about_you", "sensitive")
    for target in (hidden, "00000000-0000-4000-8000-0000000000ff"):
        assert (await _write("memory_note", "x", action="remove", entry={"id": target}))["code"] == "memory_note_not_in_set"
    async with memory() as session:
        assert (await session.get(MemoryEntry, hidden)).version == 1


async def test_the_users_yes_to_an_entry_made_beside_a_hidden_one_takes_effect(memory):  # noqa: F811
    """Round 1, F3: that entry has no key, and accepting it with its own words was refused as another's. (A twin live in
    the same set still refuses the yes: two live entries would say the same, 0103's known refusal.)"""
    await _hidden_twin(memory, "remember", "sensitive")                        # outside the set
    out = await _write("memory_note", TEXT, present=False)                     # not present: it waits
    async with memory() as session:
        [proposal] = (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == out["id"], MemoryProposal.status == "pending"))).all()
    async with repository() as repo:
        accepted = await repo.resolve_proposal(proposal.id, accept=True, actor=USER, sensitive_acknowledged=True)
    assert accepted["status"] == "active"


# -- I5: the block shows each statement once ---------------------------------------------------------------------------

async def test_i5_the_block_shows_twins_once(memory):  # noqa: F811
    await _stored(TEXT, kind="preference", core="about_you")
    await _write("memory_note", TEXT, ctx=dataclasses.replace(_ctx(), **OFF))     # a twin, made beside it
    async with memory() as session:
        await session.execute(update(MemoryEntry).values(status="active", confirmed_at=datetime.utcnow(),
                                                          confirmation_kind="user_form"))
        await session.commit()
    assert len(await _rows(memory, TEXT)) == 2
    block = await pc.assemble("", context=_ctx())
    assert block.text.count(TEXT) == 1


# -- the room (option B) -----------------------------------------------------------------------------------------------

async def test_a_full_set_holds_the_add_and_answers_as_for_one_that_fits(memory, monkeypatch):  # noqa: F811
    """The audit's three conditions: (1) the same answer as an add that fits, apart from the new entry's own id (the
    uniform `recorded` answer); (2) that id is always the new entry's; (3) the user's yes meets the same room check."""
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 100))
    monkeypatch.setattr(pc, "CORE_ABOUT_YOU_CHARS", 100)
    older = "Synthetic: hidden entry of forty chars.."
    kept = await _stored(older, kind="preference", core="about_you")
    off = dataclasses.replace(_ctx(), **OFF)
    fits = await _write("memory_note", "y" * 50, ctx=off)                        # 40 + 50 fit in 100
    overflows = await _write("memory_note", "x" * 55, ctx=off)                   # 90 + 55 don't
    assert {k: v for k, v in fits.items() if k != "id"} == {k: v for k, v in overflows.items() if k != "id"}
    assert (await became(fits)) == "active" and (await became(overflows)) == "proposed"
    assert [(r.id, r.status) for r in await _rows(memory, "y" * 50)] == [(fits["id"], "active")]
    assert [(r.id, r.status) for r in await _rows(memory, "x" * 55)] == [(overflows["id"], "proposed")]
    assert kept["id"] not in (fits["id"], overflows["id"])
    block = await pc.assemble(context=_ctx())
    assert older in block.text and "x" * 55 not in block.text
    async with memory() as session:
        [proposal] = (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == overflows["id"], MemoryProposal.status == "pending"))).all()
    async with repository() as repo:
        with pytest.raises(MemoryError, match="core_set_full"):
            await repo.resolve_proposal(proposal.id, accept=True, actor=USER)
    async with repository() as repo:
        await repo.set_status(fits["id"], 1, "paused", USER)
    async with repository() as repo:
        assert (await repo.resolve_proposal(proposal.id, accept=True, actor=USER))["status"] == "active"


async def test_with_memory_on_hidden_entries_take_no_room_in_the_answer(memory, monkeypatch):  # noqa: F811
    """I2 for the room: a hidden sensitive entry filling the set changes neither the answer nor its listing; the add
    is held instead of pushing the user's entry out."""
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 60))
    await _stored("s" * 50, kind="preference", core="about_you", sensitivity="sensitive", sensitive_acknowledged=True)
    out = await _write("memory_note", "Synthetic: prefers tea", ctx=_ctx())
    assert set(out) == {"ok", "id", "recorded"} and (await became(out)) == "proposed"     # held, answered as any write
    assert [r.status for r in await _rows(memory, "Synthetic: prefers tea")] == ["proposed"]
    listed = await _write("memory_note", "x", action="replace", entry={"id": "not-in-the-set"})
    assert listed["used_chars"] == 0 and listed["entries"] == []


async def test_with_memory_off_an_add_longer_than_the_set_is_refused(memory, monkeypatch):  # noqa: F811
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "about_you", ("preference", 20))
    out = await _write("memory_note", "z" * 21, ctx=dataclasses.replace(_ctx(), **OFF))
    assert (out["code"], out["entries"], out["next_action"]) == ("core_set_full", [], "shorten it to fit the set")
    assert await _rows(memory, "z" * 21) == []


async def test_the_users_own_edit_into_a_full_set_meets_the_room_check(memory, monkeypatch):  # noqa: F811
    """"Keep in view" and the user's edit go through `revise` as the yes does; a shortening always goes through."""
    monkeypatch.setattr(pc, "CORE_ABOUT_YOU_CHARS", 60)
    big = await _stored("a" * 50, kind="preference", core="about_you")
    other = await _stored("Synthetic: twenty chars", kind="preference", core=None)
    async with repository() as repo:
        with pytest.raises(MemoryError, match="core_set_full"):
            await repo.revise(other["id"], other["version"], MemoryWrite(
                content="Synthetic: twenty chars", kind="preference", scope=MemoryScope(kind="global"),
                core="about_you"), USER)
    async with repository() as repo:
        with pytest.raises(MemoryError, match="core_set_full"):
            await repo.revise(big["id"], big["version"], MemoryWrite(
                content="a" * 61, kind="preference", scope=MemoryScope(kind="global"), core="about_you"), USER)
    crowd = await _stored("b" * 30, kind="preference", core=None)                 # over the budget by an older rule
    async with memory() as session:
        revision = await session.get(MemoryRevision, (await session.get(MemoryEntry, crowd["id"])).current_revision_id)
        revision.structured_value = {**(revision.structured_value or {}), "core": "about_you"}
        await session.commit()
    async with repository() as repo:                                             # 30 + 45 > 60, but it shrinks
        assert (await repo.revise(big["id"], big["version"], MemoryWrite(
            content="a" * 45, kind="preference", scope=MemoryScope(kind="global"), core="about_you"),
            USER))["version"] == 2


async def test_an_entry_past_its_review_date_takes_no_room_in_the_users_yes(memory, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pc, "CORE_ABOUT_YOU_CHARS", 60)
    due = await _stored("a" * 50, kind="preference", core="about_you")
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == due["id"]).values(
            review_at=datetime.utcnow() - timedelta(days=1)))
        await session.commit()
    other = await _stored("Synthetic: twenty chars", kind="preference", core=None)
    async with repository() as repo:
        assert (await repo.revise(other["id"], other["version"], MemoryWrite(
            content="Synthetic: twenty chars", kind="preference", scope=MemoryScope(kind="global"),
            core="about_you"), USER))["version"] == 2


async def test_a_noticed_repeat_never_revives_a_hidden_entry(memory):  # noqa: F811
    from server.services import turn_facts
    hidden_id = await _hidden_twin(memory, "remember", "quarantined")
    with pc.bind(dataclasses.replace(_ctx(), auto_activate_noticed=True)):
        assert await turn_facts.save_facts([{"content": TEXT}]) == []
    assert [(row.id, row.status, row.version) for row in await _rows(memory, TEXT)] == [(hidden_id, "quarantined", 1)]


# -- honest answers (the audit's property after #1071) -------------------------------------------------------------
# A write the user didn't make is answered only with what is true in both worlds, the same fields either way: that it
# was recorded, and its id. Never a status, a version, or "saved".

@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_every_write_is_answered_recorded_and_nothing_else(memory, writer, state):  # noqa: F811
    await _hidden_twin(memory, writer, state)
    out = await _call(writer, TEXT, dataclasses.replace(_ctx(), **STATES[state][1]))
    assert out == {"ok": True, "id": out["id"], "recorded": True}


async def test_an_edit_held_for_the_room_is_answered_as_an_edit_that_fits(memory, monkeypatch):  # noqa: F811
    """The rewrite that answered a room-held replace as saved, at its next version, is gone: both answers are the
    uniform one, and what is stored says which took effect and which waits."""
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 100))
    monkeypatch.setattr(pc, "CORE_NOTES_CHARS", 100)
    await _stored("s" * 40, kind="experience", core="notes", sensitivity="sensitive", sensitive_acknowledged=True)
    mine = await _write("memory_note", "Synthetic: short", entry={"set": "notes"})
    fits = await _write("memory_note", "Synthetic: still short", action="replace", entry={"set": "notes", "id": mine["id"]})
    async with repository() as repo:
        assert (await repo.get(mine["id"])).status == "active"
    held = await _write("memory_note", "h" * 70, action="replace", entry={"set": "notes", "id": mine["id"]})
    assert fits == held == {"ok": True, "id": mine["id"], "recorded": True}
    async with memory() as session:
        pending = (await session.scalars(select(MemoryProposal).where(
            MemoryProposal.target_entry_id == mine["id"], MemoryProposal.status == "pending"))).all()
    assert [proposal.candidate["content"] for proposal in pending] == ["h" * 70]


@pytest.mark.parametrize("field,value", [("sensitivity", "sensitive"), ("use_policy", "local_only")])
async def test_an_explicit_save_is_the_users_yes_for_status_only(memory, field, value):  # noqa: F811
    """The user's explicit request to save these words lifts I1's status bind, never its sensitivity or use."""
    import hashlib

    from arslan.companion.memory import normalized_memory
    hidden = await _stored(TEXT, kind="preference", core=None)
    async with memory() as session:
        await session.execute(update(MemoryEntry).where(MemoryEntry.id == hidden["id"]).values(**{field: value}))
        await session.commit()
    ctx = dataclasses.replace(_ctx(), **CLOUD, explicit_save_ref="m-1", allow_global_save=True,
                              explicit_save_digest=hashlib.sha256(normalized_memory(TEXT).encode()).hexdigest())
    out = await _write("remember", TEXT, ctx=ctx)
    [made] = [row for row in await _rows(memory, TEXT) if row.id == out["id"]]
    assert made.id != hidden["id"]
    assert _SENS.index(made.sensitivity) >= _SENS.index("sensitive" if field == "sensitivity" else "normal")
    assert _USE.index(made.use_policy) >= _USE.index("local_only" if field == "use_policy" else "cloud_allowed")


# -- waits: true (the coordinator's call on #1117) ---------------------------------------------------------------------
# A write that waits for a reason the model can see (its own sensitive mark, the user away, outside content read this
# turn) says so: a notes or learning entry gets no chat line, so the model tells the user. The flag comes from the
# write's own decision or an entry the model sees, so it reads the same in both worlds.

REASONS = {"none": {}, "sensitive": {"entry": {"sensitive": True}}, "away": {"present": False},
           "outside": {"outside": True}}


async def _own(writer, reason, ctx):
    tool, extra, _, _ = WRITERS[writer]
    kw = dict(REASONS[reason])
    entry = {**extra, **kw.pop("entry", {})}
    return await _write(tool, TEXT, ctx=ctx, entry=entry or None, **kw)


def _expected_wait(writer, reason):
    # Arslan's own notes about this Mac take effect while the turn read nothing from outside, present or not.
    return reason != "none" and not (writer == "notes" and reason == "away")


@pytest.mark.parametrize("reason", list(REASONS))
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_waits_is_said_exactly_when_the_write_waits_with_nothing_hidden(memory, writer, reason):  # noqa: F811
    out = await _own(writer, reason, _ctx())
    assert out.get("waits", False) is _expected_wait(writer, reason)
    assert ((await became(out)) == "proposed") is _expected_wait(writer, reason)


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("reason", list(REASONS))
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_waits_reads_the_same_with_or_without_a_hidden_twin(memory, writer, reason, state):  # noqa: F811
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    without = _normalized([await _own(writer, reason, ctx), await _own(writer, reason, ctx)])
    async with memory() as session:
        for table in ("memory_proposals", "memory_sources", "memory_revisions", "memory_entries"):
            await session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        await session.commit()
    hidden_id = await _hidden_twin(memory, writer, state)
    with_twin = _normalized([await _own(writer, reason, ctx), await _own(writer, reason, ctx)], hidden_id)
    assert with_twin == without


async def test_a_replace_says_waits_from_its_own_decision_not_the_room(memory, monkeypatch):  # noqa: F811
    """A replace held only for the room the model can't see says nothing; an "about you" replace, which waits for the
    user whatever the room, says waits."""
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 100))
    monkeypatch.setattr(pc, "CORE_NOTES_CHARS", 100)
    await _stored("s" * 40, kind="experience", core="notes", sensitivity="sensitive", sensitive_acknowledged=True)
    mine = await _write("memory_note", "Synthetic: short", entry={"set": "notes"})
    held = await _write("memory_note", "h" * 70, action="replace", entry={"set": "notes", "id": mine["id"]})
    assert held == {"ok": True, "id": mine["id"], "recorded": True}
    about = await _write("memory_note", "Synthetic: likes tea")
    edit = await _write("memory_note", "Synthetic: likes green tea", action="replace", entry={"id": about["id"]})
    assert edit == {"ok": True, "id": about["id"], "recorded": True, "waits": True}
    assert await became(edit) == "proposed"


@pytest.mark.parametrize("writer", list(WRITERS))
async def test_a_repeat_landing_on_an_entry_the_model_sees_answers_from_that_entry(memory, writer):  # noqa: F811
    """Outside content read this turn would make a fresh write wait; a repeat of an entry the model sees lands there,
    unchanged and in effect, so it says nothing waits: that entry's own state, which it sees in both worlds."""
    _, _, kind, core = WRITERS[writer]
    seen = await _stored(TEXT, kind=kind, core=core)
    out = await _own(writer, "outside", _ctx())
    assert out == {"ok": True, "id": seen["id"], "recorded": True} and await became(out) == "active"


# -- #1117 round 3: a same-words landing changes nothing, so nothing of that write waits -----------------------------
# The reviewer's probes: a first write held by hidden state (a twin, or the room) becomes an entry the model holds; a
# second write of the same words with a reason to wait lands there unchanged. It must answer as the same write does in
# the world where it lands on the visible entry.

async def _reset(db):
    async with db() as session:
        for table in ("memory_proposals", "memory_sources", "memory_revisions", "memory_entries"):
            await session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        await session.commit()


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("writer", list(WRITERS))
async def test_a_reason_to_wait_on_a_repeat_reads_the_same_in_both_worlds(memory, writer, state):  # noqa: F811
    ctx = dataclasses.replace(_ctx(), **STATES[state][1])
    without = [await _own(writer, "none", ctx), await _own(writer, "outside", ctx)]
    await _reset(memory)
    hidden_id = await _hidden_twin(memory, writer, state)
    with_twin = [await _own(writer, "none", ctx), await _own(writer, "outside", ctx)]
    assert _normalized(with_twin, hidden_id) == _normalized(without)


async def test_a_reason_to_wait_on_a_repeat_held_for_the_room_reads_the_same(memory, monkeypatch):  # noqa: F811
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 100))
    monkeypatch.setattr(pc, "CORE_NOTES_CHARS", 100)
    text = "Synthetic: uses fish shell daily"

    async def calls():
        return [await _write("memory_note", text, entry={"set": "notes"}),
                await _write("memory_note", text, entry={"set": "notes"}, outside=True)]
    without = await calls()
    await _reset(memory)
    await _stored("s" * 80, kind="experience", core="notes", sensitivity="sensitive", sensitive_acknowledged=True)
    with_room = await calls()
    assert _normalized(with_room) == _normalized(without)
    assert all("waits" not in out for out in without)


async def test_a_repeat_landing_on_an_entry_that_took_effect_never_says_it_waits(memory):  # noqa: F811
    """Memory off: every entry is hidden; the repeat lands on the entry its own first write made, which took effect."""
    ctx = dataclasses.replace(_ctx(), **OFF)
    first = await _own("notes", "none", ctx)
    second = await _own("notes", "outside", ctx)
    assert second["id"] == first["id"] and await became(second) == "active"
    assert "waits" not in second
