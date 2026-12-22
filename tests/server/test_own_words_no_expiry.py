"""v0.1.68: the 14-day date that Arslan's notes on an Arslan version get (memory_repository.VERSION_NOTE_REVIEW_DAYS).

1. Words the user asked to keep never get it, whatever they are filed as and whichever way they come. Arslan's do.
2. The same words saved again get a new date, so a note that left comes back. One the user turned off stays off.
3. Nothing that left before comes back by itself.
"""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryWrite, decide_write, own_words
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.models import MemoryProposal
from server.orchestrator import untrusted
from server.orchestrator.tool_caller import ToolCaller
from server.services import memory_tools_v2, personal_context as pc, task_context
from server.services.memory_repository import repository
from tests.server.test_own_note_edit import (
    GLOBAL, USER, _accept, _ctx, _fresh, _host, _review, _stored, store as _store)

store = _store          # the fixture
HOST = MemoryActor(origin="host", auto_activate_own_notes=True)
SAYS = [("Remember that {}", "Since Arslan 0.1.60 I want every report export in German"),
        ("Merke dir: {}", "Seit Arslan 0.1.60 will ich jeden Bericht auf Deutsch"),
        ("请记住：{}", "Arslan 0.1.60 之后，所有报告都用德文")]
HIS_SALARY = [("Remember that {}", "Since Arslan 0.1.60 my salary report goes out in German"),       # waits for his yes
              ("请记住：{}", "Arslan 0.1.60 之后，工资报告都用德文")]
ARSLANS = ["Arslan 0.1.60 needs a restart after an update", "Arslan 0.1.60 braucht nach dem Update einen Neustart",
           "Arslan 0.1.60 更新后要重启"]
OTHER = "The sidecar needs a restart"


def _asked(says):
    """The context of a turn in which the user typed `says`."""
    digest = task_context.explicit_save_digest(says)
    assert digest
    return replace(_ctx(), explicit_save_digest=digest, explicit_save_ref="message:1", allow_global_save=True)


async def _tool(ctx, name, *, external=False, **args):
    with pc.bind(ctx), _host():
        if external:
            untrusted.mark_external()
        out = await getattr(memory_tools_v2, name)(args, ToolCaller(actor="host", spawn_id=None,
                                                                    conversation_id=ctx.conversation_id))
    assert out["ok"], out
    return out["id"]


async def _learn(ctx, text, **kw):
    return await _tool(ctx, "remember", action="append", kind="learning", content=text, **kw)


async def _keep(ctx, text, **kw):
    return await _tool(ctx, "note", action="add", set="notes", text=text, **kw)


async def _went_by(store, entry_id, days=15):
    """As if everything about the entry had been written `days` earlier."""
    past = timedelta(days=days)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        for name in ("created_at", "updated_at", "confirmed_at", "review_at"):
            if getattr(entry, name):
                setattr(entry, name, getattr(entry, name) - past)
        for table, names in ((MemoryRevision, ("created_at",)), (MemorySource, ("observed_at",)),
                             (MemoryProposal, ("created_at", "resolved_at"))):
            column = MemoryProposal.target_entry_id if table is MemoryProposal else table.entry_id
            for row in await db.scalars(select(table).where(column == entry_id)):
                for name in names:
                    if getattr(row, name):
                        setattr(row, name, getattr(row, name) - past)
        await db.commit()


async def _sent(text):
    found = await pc.assemble(text, context=_ctx("later"))
    return text in found.text


async def _arslans(store, text=ARSLANS[0], days=15):
    """A note Arslan wrote `days` ago."""
    entry_id = await _keep(_ctx(), text)
    assert _fresh(await _review(store, entry_id))
    await _went_by(store, entry_id, days)
    return entry_id


async def _entries(store):
    async with store() as db:
        return (await db.scalars(select(MemoryEntry.id))).all()


# ── 1. the user's words ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way", ["a learning", "a note in view", "from a turn that read a page"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_words_he_asked_to_keep_never_expire(store, says, text, way):
    ctx = _asked(says.format(text))
    entry_id = await (_keep if way == "a note in view" else _learn)(ctx, text, external=way.startswith("from"))
    assert await _review(store, entry_id) is None
    await _went_by(store, entry_id, 100)
    assert await _sent(text)


@pytest.mark.parametrize(("says", "text"), HIS_SALARY)
async def test_nor_when_they_waited_for_his_yes(store, says, text):
    entry_id = await _learn(_asked(says.format(text)), text)
    assert (await _stored(entry_id))["status"] == "proposed"
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == entry_id))
        await repo.resolve_proposal(proposal, accept=True, actor=USER, sensitive_acknowledged=True)
    assert (await _stored(entry_id))["status"] == "active" and await _review(store, entry_id) is None


@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_arslan_puts_them_on_its_own_note(store, says, text):
    entry_id = await _arslans(store, days=5)
    await _tool(_asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text)
    stored = await _stored(entry_id)
    assert (stored["status"], stored["content"], stored["version"]) == ("active", text, 2)
    assert await _review(store, entry_id) is None


@pytest.mark.parametrize("way", ["replaces", "contradicts"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_his_yes_puts_them_on_another_note(store, says, text, way):
    """Arslan's edit has no authority of his, but the words are still the ones he asked to keep."""
    entry_id = await _arslans(store, days=5)
    ctx = _asked(says.format(text))
    if way == "replaces":
        await _tool(ctx, "note", action="replace", set="notes", id=entry_id, text=text, external=True)
    else:
        async with repository() as repo:
            await repo.place(SimpleNamespace(id=entry_id, version=1, relation=way),
                             MemoryWrite(content=text, kind="experience", scope=GLOBAL, core="notes"),
                             replace(ctx.actor("host"), explicit_save_ref=None, allow_global_save=False))
    await _accept(store, entry_id)
    assert (await _stored(entry_id))["content"] == text and await _review(store, entry_id) is None


@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("way", ["chat", "form"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_arslan_had_noted_the_same_words_first(store, says, text, way, days):
    entry_id = await _arslans(store, text, days)
    if way == "chat":
        assert await _keep(_asked(says.format(text)), text) == entry_id
    else:
        async with repository() as repo:
            assert (await repo.create(MemoryWrite(content=text, kind="experience", scope=GLOBAL), USER))["id"] == entry_id
    assert await _review(store, entry_id) is None and await _entries(store) == [entry_id]
    assert await _sent(text)


async def test_nor_when_arslans_note_of_the_same_words_still_waited(store):
    says, text = HIS_SALARY[0]
    entry_id = await _learn(_ctx(), text)
    assert _fresh(await _review(store, entry_id))
    assert await _learn(_asked(says.format(text)), text) == entry_id
    assert (await _stored(entry_id))["status"] == "proposed" and await _review(store, entry_id) is None


@pytest.mark.parametrize("text", [text for _, text in SAYS])
async def test_nor_when_he_writes_them_over_arslans_on_the_memory_page(store, text):
    """The page sends the entry's date back with his words."""
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)

    async def edit(version, words, **fields):
        async with repository() as repo:
            await repo.revise(entry_id, version, MemoryWrite(**{"content": words, "kind": "experience", "scope": GLOBAL,
                                                                "review_at": date.replace(tzinfo=UTC), **fields}), USER)
    await edit(1, ARSLANS[0])                                   # out of view, the words Arslan's: they keep their date
    assert await _review(store, entry_id) == date
    await edit(2, text)
    assert await _review(store, entry_id) is None


async def test_nor_when_he_makes_arslans_note_a_preference(store):
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)
    async with repository() as repo:
        await repo.revise(entry_id, 1, MemoryWrite(content=ARSLANS[0], kind="preference", scope=GLOBAL,
                                                   review_at=date.replace(tzinfo=UTC)), USER)
    assert await _review(store, entry_id) is None


@pytest.mark.parametrize("days", [13, 15])
async def test_a_date_he_chose_is_his_while_it_lies_ahead(store, days):
    """Two weeks out, as the rule's is. Once it has passed, asking for the words again is his newer wish."""
    says, text = SAYS[0]
    chosen = datetime.now(UTC) + timedelta(days=14)
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=text, kind="experience", scope=GLOBAL, review_at=chosen),
                                      USER))["id"]
    await _went_by(store, entry_id, days)
    assert await _learn(_asked(says.format(text)), text) == entry_id
    assert await _review(store, entry_id) == ((chosen - timedelta(days=days)).replace(tzinfo=None) if days < 14 else None)


async def test_a_date_he_chose_that_passed_before_his_yes_to_his_words_is_not_theirs(store):
    says, text = SAYS[0]
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL, core="notes",
                                                  review_at=datetime.now(UTC) + timedelta(days=3)), USER))["id"]
    await _tool(_asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text, external=True)
    await _went_by(store, entry_id, 4)
    await _accept(store, entry_id)
    assert await _review(store, entry_id) is None and await _sent(text)


@pytest.mark.parametrize("text", ARSLANS)
async def test_arslans_words_keep_their_date_in_a_turn_where_he_asked_for_others(store, text):
    ctx = _asked(SAYS[0][0].format(SAYS[0][1]))
    note, learning = await _keep(ctx, text), await _learn(ctx, text + "!!")
    assert _fresh(await _review(store, note)) and _fresh(await _review(store, learning))
    await _accept(store, learning)                              # his yes to Arslan's words doesn't make them his
    assert _fresh(await _review(store, learning))


async def test_arslan_taking_his_dated_words_out_of_view_dates_them_no_more(store):
    """Saved before v0.1.68, with the date, and it hasn't passed."""
    says, text = SAYS[0]
    entry_id = await _keep(_asked(says.format(text)), text)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=14)
        await db.commit()
    await _tool(_ctx(), "note", action="remove", set="notes", id=entry_id)
    assert (await _stored(entry_id))["core"] is None and await _review(store, entry_id) is None


async def test_his_words_that_left_before_come_back_undated_when_arslan_saves_them_again(store):
    says, text = SAYS[0]
    entry_id = await _keep(_asked(says.format(text)), text)
    await _went_by(store, entry_id)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=14)
        await db.commit()
    assert not await _sent(text)
    assert await _keep(_ctx(), text) == entry_id
    assert await _review(store, entry_id) is None and await _sent(text)


def test_whose_words_they_are():
    write = MemoryWrite(content="Since  Arslan 0.1.60 I want German", scope=GLOBAL)
    digest = task_context.explicit_save_digest("remember that Since Arslan 0.1.60 I want German")
    assert own_words(write, USER) and own_words(write, MemoryActor(origin="host", explicit_save_digest=digest))
    for actor in (MemoryActor(origin="host"), MemoryActor(origin="host", explicit_save_ref="message:1"),
                  MemoryActor(origin="worker", explicit_save_digest=digest),
                  MemoryActor(origin="extractor", explicit_save_digest=digest)):
        assert not own_words(write, actor)


def test_whose_words_they_are_does_not_say_whether_they_take_effect():
    says, text = SAYS[0]
    actor, write = _asked(says.format(text)).actor("host"), MemoryWrite(content=text, kind="experience", scope=GLOBAL)
    assert decide_write(write, actor).confirmation_kind == "explicit_user_request"
    for less in ({"explicit_save_ref": None}, {"allow_global_save": False}):         # an edit; a chat in a project
        held = replace(actor, **less)
        assert own_words(write, held) and decide_write(write, held).status == "proposed"


# ── 2. the same words again ────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["the same chat", "another chat", "no chat"])
@pytest.mark.parametrize("text", ARSLANS)
async def test_the_same_words_again_renew_the_date_and_the_note_is_sent(store, text, where):
    entry_id = await _arslans(store, text)
    assert not await _sent(text)
    if where == "no chat":
        async with repository() as repo:
            await repo.create(MemoryWrite(content=text, kind="experience", scope=GLOBAL), HOST)
    else:
        await _keep(_ctx() if where == "the same chat" else _ctx("task-b"), text)
    assert await _entries(store) == [entry_id] and _fresh(await _review(store, entry_id)) and await _sent(text)
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=OTHER)
    assert await _review(store, entry_id) is None               # Arslan's next edit still reads that date as the rule's


async def test_words_again_before_the_date_count_from_now(store):
    entry_id = await _arslans(store, days=13)
    await _keep(_ctx(), ARSLANS[0])
    assert await _entries(store) == [entry_id] and _fresh(await _review(store, entry_id))


@pytest.mark.parametrize("where", ["the same chat", "another chat"])
async def test_words_again_that_must_wait_come_back_with_his_yes(store, where):
    entry_id = await _arslans(store)
    date = await _review(store, entry_id)
    for _ in range(2):                                          # asked once, however often Arslan says it
        landed = await _keep(_ctx() if where == "the same chat" else _ctx("task-b"), ARSLANS[0], external=True)
        assert await _review(store, entry_id) == date and not await _sent(ARSLANS[0])
    assert (landed == entry_id) == (where == "the same chat")
    async with store() as db:
        assert len((await db.scalars(select(MemoryProposal))).all()) == 1
    await _accept(store, landed)
    assert _fresh(await _review(store, landed)) and await _sent(ARSLANS[0])
    assert (await _stored(landed))["core"] == "notes"


async def test_words_again_that_must_wait_ask_nothing_while_the_note_is_in_use(store):
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)
    assert await _keep(_ctx(), ARSLANS[0], external=True) == entry_id
    async with store() as db:
        assert (await db.scalars(select(MemoryProposal))).all() == []
    assert await _review(store, entry_id) == date and await _sent(ARSLANS[0])


@pytest.mark.parametrize("where", ["the same chat", "another chat"])
async def test_a_set_that_is_full_holds_them_back(store, monkeypatch, where):
    entry_id = await _arslans(store)
    monkeypatch.setitem(memory_tools_v2.NOTE_SETS, "notes", ("experience", 60))
    async with repository() as repo:
        await repo.create(MemoryWrite(content="x" * 50, kind="experience", scope=GLOBAL, core="notes",
                                      sensitivity="sensitive", sensitive_acknowledged=True), USER)
    landed = await _keep(_ctx() if where == "the same chat" else _ctx("task-b"), ARSLANS[0])
    assert not await _sent(ARSLANS[0])
    async with store() as db:
        [proposal] = await db.scalars(select(MemoryProposal))
    assert proposal.status == "pending" and proposal.target_entry_id == landed
    assert (landed == entry_id) == (where == "the same chat")          # another chat isn't told of a note it can't see


@pytest.mark.parametrize("where", ["the same chat", "another chat", "no chat"])
async def test_a_note_he_turned_off_stays_off(store, where):
    entry_id = await _arslans(store)
    async with repository() as repo:
        await repo.set_status(entry_id, 1, "paused", USER)
    date = await _review(store, entry_id)
    if where == "no chat":
        async with repository() as repo:
            await repo.create(MemoryWrite(content=ARSLANS[0], kind="experience", scope=GLOBAL), HOST)
    else:
        await _keep(_ctx() if where == "the same chat" else _ctx("task-b"), ARSLANS[0])
    assert (await _stored(entry_id))["status"] == "paused" and await _review(store, entry_id) == date
    assert not await _sent(ARSLANS[0])


@pytest.mark.parametrize("days", [0, 4])
async def test_arslans_words_again_leave_a_date_he_chose(store, days):
    chosen = datetime.now(UTC) + timedelta(days=3)
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=ARSLANS[0], kind="experience", scope=GLOBAL, core="notes",
                                                  review_at=chosen), USER))["id"]
    await _went_by(store, entry_id, days)
    async with repository() as repo:
        await repo.create(MemoryWrite(content=ARSLANS[0], kind="experience", scope=GLOBAL), HOST)
    landed = await _keep(_ctx("task-b"), ARSLANS[0])            # once his date has passed: a note of its own, in use
    assert (landed == entry_id) == (days == 0) and await _sent(ARSLANS[0])
    assert await _review(store, entry_id) == (chosen - timedelta(days=days)).replace(tzinfo=None)


async def test_a_hidden_note_is_not_renewed_for_a_chat_that_may_not_see_it(store):
    entry_id = await _arslans(store)
    async with store() as db:
        (await db.get(MemoryEntry, entry_id)).sensitivity = "sensitive"
        await db.commit()
    date = await _review(store, entry_id)
    made = await _keep(_ctx("task-b"), ARSLANS[0])
    assert made != entry_id and await _review(store, entry_id) == date


# ── 3. what left before ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("whose", ["his", "Arslan's"])
async def test_a_note_that_left_before_does_not_come_back_by_itself(store, whose):
    """Whether his come back is his own decision."""
    says, text = SAYS[0] if whose == "his" else ("", ARSLANS[0])
    entry_id = await _keep(_asked(says.format(text)) if says else _ctx(), text)
    left = datetime.utcnow() - timedelta(days=1)
    async with store() as db:
        (await db.get(MemoryEntry, entry_id)).review_at = left
        await db.commit()
    assert not await _sent(text)
    await _keep(_ctx(), OTHER)
    async with repository() as repo:
        for status in ("paused", "active"):
            await repo.set_status(entry_id, (await repo.get(entry_id)).version, status, USER)
    assert await _review(store, entry_id) == left and not await _sent(text)
