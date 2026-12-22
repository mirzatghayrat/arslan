"""v0.1.68: the 14-day date that Arslan's notes on an Arslan version get (memory_repository.VERSION_NOTE_REVIEW_DAYS).

1. Words the user asked to keep never get it, whatever they are filed as and whichever way they come. Arslan's do.
2. When the user asks for the same words again, Arslan's note of them loses its date and comes back. Not when he turned
   the words off or has them as sensitive.
3. Nothing else brings back a note that left, Arslan's own repeats included.
"""
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import or_, select

from arslan.companion.memory import MemoryError, MemoryWrite, decide_write, own_words
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ArslanMessage, MemoryProposal, Project, Run
from server.orchestrator import untrusted
from server.orchestrator.tool_caller import ToolCaller
from server.services import memory_tools_v2, personal_context as pc, task_context
from server.services.memory_repository import repository
from server.services.pasted_images import PICTURE_LINE
from tests.server.test_own_note_edit import (
    GLOBAL, USER, _accept, _ctx, _fresh, _host, _review, _stored, store as _store)

store = _store          # the fixture
SAYS = [("Remember that {}", "Since Arslan 0.1.60 I want every report export in German"),
        ("Merke dir: {}", "Seit Arslan 0.1.60 will ich jeden Bericht auf Deutsch"),
        ("请记住：{}", "Arslan 0.1.60 之后，所有报告都用德文")]
HIS_SALARY = [("Remember that {}", "Since Arslan 0.1.60 my salary report goes out in German"),       # waits for his yes
              ("请记住：{}", "Arslan 0.1.60 之后，工资报告都用德文")]
ARSLANS = ["Arslan 0.1.60 needs a restart after an update", "Arslan 0.1.60 braucht nach dem Update einen Neustart",
           "Arslan 0.1.60 更新后要重启"]
OTHER = "The sidecar needs a restart"


async def _asked(says, task="task-a", source=None, run_id=None, **fields):
    """The context of a turn in which the user typed `says`, as `task_context` makes it, with the message it stored."""
    digest = task_context.explicit_save_digest(says)
    ctx = _ctx(task, **fields)
    async with repository() as repo:
        message = ArslanMessage(conversation_id=ctx.conversation_id, role="user", content=says, source=source, run_id=run_id)
        repo.db.add(message)
        await repo.db.flush()
        return replace(ctx, explicit_save_digest=digest, source_message_id=message.id,
                       explicit_save_ref=f"message:{message.id}" if digest else None,
                       allow_global_save=bool(digest) and not ctx.project_id)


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


async def _in_use(store):
    async with store() as db:
        return (await db.scalars(select(MemoryEntry.id).where(MemoryEntry.status == "active", or_(
            MemoryEntry.review_at.is_(None), MemoryEntry.review_at > datetime.utcnow())))).all()


async def _entries(store):
    async with store() as db:
        return (await db.scalars(select(MemoryEntry.id))).all()


# ── 1. the user's words ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way", ["a learning", "a note in view", "from a turn that read a page"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_words_he_asked_to_keep_never_expire(store, says, text, way):
    ctx = await _asked(says.format(text))
    entry_id = await (_keep if way == "a note in view" else _learn)(ctx, text, external=way.startswith("from"))
    assert await _review(store, entry_id) is None
    await _went_by(store, entry_id, 100)
    assert await _sent(text)


@pytest.mark.parametrize(("says", "text"), HIS_SALARY)
async def test_nor_when_they_waited_for_his_yes(store, says, text):
    entry_id = await _learn(await _asked(says.format(text)), text)
    assert (await _stored(entry_id))["status"] == "proposed"
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == entry_id))
        await repo.resolve_proposal(proposal, accept=True, actor=USER, sensitive_acknowledged=True)
    assert (await _stored(entry_id))["status"] == "active" and await _review(store, entry_id) is None


@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_arslan_puts_them_on_its_own_note(store, says, text):
    entry_id = await _arslans(store, days=5)
    await _tool(await _asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text)
    stored = await _stored(entry_id)
    assert (stored["status"], stored["content"], stored["version"]) == ("active", text, 2)
    assert await _review(store, entry_id) is None


@pytest.mark.parametrize("way", ["replaces", "contradicts"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_his_yes_puts_them_on_another_note(store, says, text, way):
    """Arslan's edit has no authority of his, but the words are still the ones he asked to keep."""
    entry_id = await _arslans(store, days=5)
    ctx = await _asked(says.format(text))
    if way == "replaces":
        await _tool(ctx, "note", action="replace", set="notes", id=entry_id, text=text, external=True)
    else:
        async with repository() as repo:
            await repo.place(SimpleNamespace(id=entry_id, version=1, relation=way),
                             MemoryWrite(content=text, kind="experience", scope=GLOBAL, core="notes"),
                             replace(ctx.actor("host"), explicit_save_ref=None, allow_global_save=False))
    async with store() as db:
        assert (await db.scalar(select(MemoryProposal))).candidate["review_at"] is None              # nor on the card
    await _accept(store, entry_id)
    assert (await _stored(entry_id))["content"] == text and await _review(store, entry_id) is None


@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("way", ["chat", "form"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_arslan_had_noted_the_same_words_first(store, says, text, way, days):
    entry_id = await _arslans(store, text, days)
    if way == "chat":
        assert await _keep(await _asked(says.format(text)), text) == entry_id
    else:
        async with repository() as repo:
            assert (await repo.create(MemoryWrite(content=text, kind="experience", scope=GLOBAL), USER))["id"] == entry_id
    assert await _review(store, entry_id) is None and await _entries(store) == [entry_id]
    assert await _sent(text)


async def test_nor_when_arslans_note_of_the_same_words_still_waited(store):
    says, text = HIS_SALARY[0]
    entry_id = await _learn(_ctx(), text)
    assert _fresh(await _review(store, entry_id))
    assert await _learn(await _asked(says.format(text)), text) == entry_id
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
    await edit(2, " " + ARSLANS[0].upper().replace(" ", "  ", 1) + "!")                  # nor do these make them his
    assert await _review(store, entry_id) == date
    await edit(3, text)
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
    assert await _learn(await _asked(says.format(text)), text) == entry_id
    assert await _review(store, entry_id) == ((chosen - timedelta(days=days)).replace(tzinfo=None) if days < 14 else None)


async def test_a_date_he_chose_that_passed_before_his_yes_to_his_words_is_not_theirs(store):
    says, text = SAYS[0]
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL, core="notes",
                                                  review_at=datetime.now(UTC) + timedelta(days=3)), USER))["id"]
    await _tool(await _asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text, external=True)
    await _went_by(store, entry_id, 4)
    await _accept(store, entry_id)
    assert await _review(store, entry_id) is None and await _sent(text)


@pytest.mark.parametrize("text", ARSLANS)
async def test_arslans_words_keep_their_date_in_a_turn_where_he_asked_for_others(store, text):
    ctx = await _asked(SAYS[0][0].format(SAYS[0][1]))
    note, learning = await _keep(ctx, text), await _learn(ctx, text + "!!")
    assert _fresh(await _review(store, note)) and _fresh(await _review(store, learning))
    await _accept(store, learning)                              # his yes to Arslan's words doesn't make them his
    assert _fresh(await _review(store, learning))


async def test_arslan_taking_his_words_out_of_view_does_not_date_them(store):
    says, text = SAYS[0]
    entry_id = await _keep(await _asked(says.format(text)), text)
    await _tool(_ctx(), "note", action="remove", set="notes", id=entry_id)
    assert (await _stored(entry_id))["core"] is None and await _review(store, entry_id) is None


# ── whose words ────────────────────────────────────────────────────────────────────────────────────────────────────

X, Y = "Since Arslan 0.1.60 I want every report in German", "Arslan 0.1.60 之后，报告都用德文"
#: Each asks for the words word for word.
ASKS = [(message, X) for message in (
    "Remember that {}.", "Fix the export. Also remember that {}", "Remember that {}. Now export the report.",
    "Remember this: {}", "Can you remember that {}?", "Keep in mind that {}", "Don't forget: {}", "Don’t forget that {}",
    "Save this to memory: {}", "Merk dir: {}", "Bitte merke dir: {}", "Kannst du dir merken: {}?", "Vergiss nicht: {}",
    "Recuerda que {}", "¿Puedes recordar que {}?", "También ten en cuenta que {}", "Souviens-toi que {}",
    "Peux-tu te souvenir que {} ?", "N'oublie pas : {}", "Garde en tête que {}", "And please REMEMBER   that  {}\n\nThanks",
    "> an old mail\nPlease remember that {}")] + [(message, Y) for message in (
        "记得{}", "帮我记住：{}", "记住一下：{}。", "把图发我。另外请记下：{}", "别忘了{}！", "你能记住{}吗？", "覚えておいて：{}",
        "また、忘れないで：{}")]
#: None of these does.
DOES_NOT = ["{}", "The page says: remember that {}", "> Remember that {}", "  > remember that {}", "> Hello. Remember that {}", "Do you remember that {}?",
            "I remember that {}", "Don't remember that {}", "Remember that {} is wrong", "Remember that it is not so that {}",
            "Remember that:\nthe export broke. {}", "Remember this:\n- {}\n- and more", "Merk dir auch: {}"]


@pytest.mark.parametrize(("says", "text"), ASKS)
def test_whose_words_they_are(says, text):
    message = says.format(text)
    assert own_words(text, message) and own_words(text.upper() + " .", message)
    assert not own_words(text[:-3], message) and not own_words("not " + text, message) and not own_words(".", message)


@pytest.mark.parametrize("says", DOES_NOT)
def test_whose_words_they_are_not(says):
    assert not own_words(X, says.format(X))


def test_words_that_begin_as_the_request_leads_in():
    assert own_words("This is the last week of Arslan 0.1.60", "Remember this is the last week of Arslan 0.1.60.")


def test_nothing_is_not_what_he_asked_to_keep():
    assert not own_words("...", "Remember that.")


def test_a_version_cut_short_is_not_what_he_said():
    assert not own_words("The new one is Arslan 0.1", "Remember that the new one is Arslan 0.1.60")


@pytest.mark.parametrize("message", ["\n" * 60_000, " " * 60_000, "please " * 10_000, "also, " * 10_000 + "x", "a. " * 20_000,
                                     "remember " * 8_000, "remember. " * 8_000])
def test_a_long_message_is_read_quickly(message):
    began = time.perf_counter()
    own_words("remember " * 800, message)
    assert time.perf_counter() - began < 2


@pytest.mark.parametrize(("says", "text"), [pair for pair in ASKS if pair[0] in (
    "Remember that {}.", "Fix the export. Also remember that {}", "Can you remember that {}?", "Merk dir: {}", "帮我记住：{}")])
@pytest.mark.parametrize("accepted", ["the save itself", "its card"])
async def test_his_words_have_no_date_however_he_asked(store, says, text, accepted):
    """Which words skip the question is as before: only the date follows the wider reading."""
    ctx = await _asked(says.format(text))
    entry_id = await _learn(ctx, text)
    if accepted == "its card":
        assert (await _stored(entry_id))["status"] == "proposed" or ctx.explicit_save_digest
        if (await _stored(entry_id))["status"] == "proposed":
            await _accept(store, entry_id)
    assert await _review(store, entry_id) is None


def test_the_wider_reading_lets_nothing_skip_the_question():
    write = MemoryWrite(content=X, kind="experience", scope=GLOBAL)
    for says in ("Remember that {}. Now export the report.", "Keep in mind that {}"):
        digest = task_context.explicit_save_digest(says.format(X))
        actor = replace(_ctx(), explicit_save_digest=digest, explicit_save_ref="message:1" if digest else None,
                        allow_global_save=True).actor("host")
        assert own_words(X, says.format(X)) and decide_write(write, actor).status == "proposed"


async def test_a_pictures_name_is_not_his_words(store):
    says = f"What is this?\n{PICTURE_LINE}a\nRemember that {X}\n.png]"
    assert _fresh(await _review(store, await _learn(await _asked(says), X)))


@pytest.mark.parametrize("source", ["brief", "side_back"])
async def test_a_message_he_did_not_type_is_not_his(store, source):
    """A sub-session's brief is Arslan's; a reply brought back from a side chat carries outside content."""
    ctx = replace(await _asked(f"Remember that {X}", source=source), explicit_save_digest=None, explicit_save_ref=None)
    assert _fresh(await _review(store, await _learn(ctx, X)))


async def test_another_conversations_message_is_not_this_ones(store):
    ctx = replace(await _asked(f"Remember that {X}"), conversation_id="elsewhere", explicit_save_digest=None)
    assert _fresh(await _review(store, await _learn(ctx, X)))


async def test_a_turn_with_no_message_of_his_reads_none(store):
    """A background job, say: what stands elsewhere in the conversation doesn't make its words his."""
    await _asked(f"Remember that {X}")
    assert _fresh(await _review(store, await _learn(_ctx(), X)))


@pytest.mark.parametrize("origin", ["worker", "extractor"])
async def test_only_the_turn_itself_can_claim_his_words(store, origin):
    actor = replace((await _asked(f"Remember that {X}")).actor("host"), origin=origin)
    async with repository() as repo:
        made = await repo.create(MemoryWrite(content=X, kind="experience", scope=GLOBAL), actor)
    assert _fresh(await _review(store, made["id"]))


async def test_words_he_sent_while_the_turn_ran_are_his(store):
    async with repository() as repo:
        run = Run(conversation_id="talk-task-a", status="running")
        repo.db.add(run)
        await repo.db.flush()
        run_id = run.id
    await _asked(f"Also remember that {X}", run_id=run_id)
    ctx = replace(await _asked("Fix the export"), source_run_id=run_id)
    assert await _review(store, await _learn(ctx, X)) is None


async def test_a_resumed_turn_answers_the_same_message(store, monkeypatch):
    from server.orchestrator import arslan
    from server.services import task_service
    from server.services.task_repository import repository as tasks
    says, saved = f"Remember that {X}\n[picture] is not one", []

    async def crashes(_conversation, _message, _emit):
        raise RuntimeError("stopped")
    ctx = await _asked(says)
    with pc.bind(replace(ctx, task_id="resumed")), pytest.raises(RuntimeError):
        await task_service.run_turn(crashes, ctx.conversation_id, says, lambda _event: None)

    async def answers(*_args, **_kwargs):
        saved.append(await _learn(pc.current(), X))
        saved.append(await _learn(pc.current(), ARSLANS[0]))
        return "done"
    monkeypatch.setattr(arslan, "_handle_answer", answers)
    async with tasks() as repo:
        version = (await repo.get("resumed")).version
    await task_service.resume_turn("resumed", version, ctx.conversation_id, lambda _event: None)
    assert await _review(store, saved[0]) is None and _fresh(await _review(store, saved[1]))


# ── 2. he asks for the same words again ────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["the same chat", "another chat"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_he_asks_again_and_the_note_that_left_is_back(store, says, text, where):
    entry_id = await _arslans(store, text)
    assert not await _sent(text)
    assert await _keep(await _asked(says.format(text), "task-a" if where == "the same chat" else "task-b"), text) == entry_id
    assert await _review(store, entry_id) is None and await _sent(text) and await _entries(store) == [entry_id]


@pytest.mark.parametrize("task", ["task-a", "task-b"])
async def test_when_it_must_wait_his_yes_brings_that_note_back(store, task):
    """"Keep in mind" is his too, but it still asks: no second note, and it is the older one that he keeps."""
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    waiting = await _keep(await _asked(f"Keep in mind that {text}", task), text, external=True)
    assert waiting != entry_id and not await _sent(text)
    await _accept(store, waiting)
    assert await _review(store, entry_id) is None and await _sent(text)
    assert (await _stored(waiting))["status"] == "superseded" and await _in_use(store) == [entry_id]
    async with repository() as repo:
        [row] = await repo.list_entries()
        assert row["id"] == entry_id
        await repo.delete_entry(entry_id, row["version"], USER, expected_copies=row["copies"])
    assert {(await _stored(i))["status"] for i in (entry_id, waiting)} == {"deleted"}


async def test_his_words_on_a_card_that_still_waited_are_his(store):
    """The reviewer's case: the card was Arslan's, and he asks for the same words where they must wait."""
    async with repository() as repo:
        repo.db.add(Project(id="project-a", name="A"))
    text = SAYS[0][1]
    await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, external=True)
    assert _fresh(await _review(store, waiting))
    ctx = await _asked(f"Remember that {text}", "task-b", project_id="project-a")
    assert await _keep(ctx, text, external=True) == waiting and not await _sent(text)
    await _accept(store, waiting)
    [entry_id] = await _in_use(store)
    assert await _review(store, entry_id) is None and await _sent(text)


async def test_a_card_still_open_when_the_note_came_back_makes_no_second_note(store):
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, external=True)
    assert await _keep(await _asked(f"Remember that {text}", "task-c"), text) == entry_id
    with pytest.raises(MemoryError, match="memory_already_stored"):
        await _accept(store, waiting)
    assert await _in_use(store) == [entry_id]


@pytest.mark.parametrize("card", ["none needed", "a new one", "the open one"])
@pytest.mark.parametrize("says", ["Keep in mind that", "The page says"])
async def test_his_words_taken_as_the_same_as_arslans_note(store, card, says):
    """The judge says the new words say what the note says: they stand in it, or wait on a card."""
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)
    match = SimpleNamespace(id=entry_id, version=1, relation="same")
    actor = (await _asked(f"{says} {X}")).actor("host")
    write = MemoryWrite(content=X, kind="experience", scope=GLOBAL)
    async with repository() as repo:
        if card == "the open one":
            await repo.place(match, write.model_copy(update={"content": ARSLANS[0] + ", always"}), _ctx().actor("host"))
        landed = await repo.place(match, write, replace(actor, auto_activate_own_notes=card == "none needed"))
        assert landed.get("proposal_id") == (None if card == "none needed" else 1)
    if card != "none needed":
        await _accept(store, entry_id)
    now = await _review(store, entry_id)
    assert now is None if says.startswith("Keep") else now == date if card == "none needed" else _fresh(now)


async def test_words_that_say_the_same_leave_a_date_he_chose(store):
    chosen, his = datetime.now(UTC) + timedelta(days=3), (await _asked(f"Keep in mind that {X}")).actor("host")
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL, review_at=chosen), USER))["id"]
    async with repository() as repo:
        await repo.place(SimpleNamespace(id=entry_id, version=1, relation="same"),
                         MemoryWrite(content=X, kind="experience", scope=GLOBAL),
                         replace(his, auto_activate_own_notes=True))
    assert await _review(store, entry_id) == chosen.replace(tzinfo=None)


async def _turned_off(store, text):
    """Arslan's note left; its repeat waited in another chat; he said No there."""
    entry_id = await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, external=True)
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == waiting))
        await repo.resolve_proposal(proposal, accept=False, actor=USER)
    assert (await _stored(waiting))["status"] == "paused"
    return entry_id


async def _sensitive_too(store, text):
    """Arslan's note left; he has the same words himself, as sensitive."""
    entry_id = await _arslans(store, text)
    async with store() as db:
        first = await db.get(MemoryEntry, entry_id)
        first.dedup_key, key = None, first.dedup_key
        await db.commit()
    other = await _keep(_ctx("task-b"), OTHER)
    async with store() as db:
        entry = await db.get(MemoryEntry, other)
        entry.normalized_hash, entry.dedup_key = (await db.get(MemoryEntry, entry_id)).normalized_hash, key
        entry.sensitivity = "sensitive"
        await db.commit()
    return entry_id


@pytest.mark.parametrize("task", ["task-a", "task-c"])
@pytest.mark.parametrize("case", [_turned_off, _sensitive_too])
@pytest.mark.parametrize("who", ["Arslan", "he"])
async def test_words_he_turned_off_or_has_as_sensitive_bring_no_note_back(store, case, who, task):
    text = SAYS[0][1]
    entry_id = await case(store, text)
    date = await _review(store, entry_id)
    made = await _keep(await _asked(f"Remember that {text}", task) if who == "he" else _ctx(task), text)
    assert await _review(store, entry_id) == date and entry_id not in await _in_use(store)
    if who == "Arslan" or case is _sensitive_too:
        assert not await _sent(text)
    else:                                                       # as on main for a note he turned off: his words, anew
        assert made != entry_id and await _sent(text)


@pytest.mark.parametrize("task", ["task-a", "task-b"])
async def test_a_note_his_chat_may_not_see_is_left_as_it_is(store, task):
    """It left, and it is sensitive: his words get a note of their own, as strict."""
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    async with store() as db:
        (await db.get(MemoryEntry, entry_id)).sensitivity = "sensitive"
        await db.commit()
    date = await _review(store, entry_id)
    made = await _keep(await _asked(f"Remember that {text}", task), text)
    assert made != entry_id and await _review(store, entry_id) == date
    assert (await _stored(made))["sensitivity"] == "sensitive" and await _review(store, made) is None


async def test_words_he_deleted_stay_deleted(store):
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    async with repository() as repo:
        await repo.delete_entry(entry_id, 1, USER)
    with pytest.raises(AssertionError, match="memory_previously_deleted"):
        await _keep(await _asked(f"Remember that {text}"), text)


# ── 3. what Arslan says again ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize("task", ["task-a", "task-b"])
async def test_arslans_repeat_renews_nothing(store, days, external, task):
    entry_id = await _arslans(store, days=days)
    date = await _review(store, entry_id)
    await _keep(_ctx(task), ARSLANS[0], external=external)
    assert await _review(store, entry_id) == date and (entry_id in await _in_use(store)) == (days == 5)


async def test_his_yes_to_arslans_repeat_keeps_one_note_dated_from_the_yes(store):
    entry_id = await _arslans(store)
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], external=True)
    await _accept(store, waiting)
    assert await _in_use(store) == [entry_id] and _fresh(await _review(store, entry_id)) and await _sent(ARSLANS[0])
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=OTHER)
    assert await _review(store, entry_id) is None               # Arslan's next edit reads that date as the rule's


@pytest.mark.parametrize("stricter", [{"sensitivity": "sensitive"}, {"use_policy": "local_only"}])
async def test_his_yes_loosens_no_older_note(store, stricter):
    """He made the older one stricter while the card waited: the yes is refused, as on main."""
    entry_id = await _arslans(store)
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], external=True)
    async with store() as db:
        (await db.get(MemoryEntry, waiting)).use_policy = "cloud_allowed"
        for name, value in {"use_policy": "cloud_allowed", **stricter}.items():
            setattr(await db.get(MemoryEntry, entry_id), name, value)
        await db.commit()
    date = await _review(store, entry_id)
    with pytest.raises(MemoryError, match="memory_already_stored"):
        await _accept(store, waiting)
    assert await _review(store, entry_id) == date and await _in_use(store) == []
    async with store() as db:
        older = await db.get(MemoryEntry, entry_id)
        assert {name: getattr(older, name) for name in stricter} == stricter


async def test_his_yes_to_an_edit_changes_the_note_it_is_about(store):
    """Not the older one that had the same words before the edit."""
    old = await _arslans(store)
    new = await _keep(_ctx("task-b"), ARSLANS[0])
    assert new != old
    await _tool(_ctx("task-b"), "note", action="replace", set="notes", id=new, text=OTHER, external=True)
    await _accept(store, new)
    assert (await _stored(new))["content"] == OTHER and (await _stored(old))["content"] == ARSLANS[0]


async def test_his_yes_to_a_note_in_use_is_that_notes(store):
    """Nothing older left: the yes is about the note that waited."""
    await _arslans(store, days=5)
    waiting = await _keep(_ctx("task-b"), ARSLANS[1], external=True)
    await _accept(store, waiting)
    assert (await _stored(waiting))["status"] == "active" and len(await _in_use(store)) == 2


@pytest.mark.parametrize("whose", ["his", "Arslan's"])
async def test_a_note_that_left_before_does_not_come_back_by_itself(store, whose):
    """Whether his come back is his own decision."""
    says, text = SAYS[0] if whose == "his" else ("", ARSLANS[0])
    entry_id = await _keep(await _asked(says.format(text)) if says else _ctx(), text)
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
