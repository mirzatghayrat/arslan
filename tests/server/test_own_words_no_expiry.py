"""v0.1.68: the 14-day date that Arslan's notes on an Arslan version get (memory_repository.VERSION_NOTE_REVIEW_DAYS).

1. Words the user asked to keep never get it, whatever they are filed as and whichever way they come. Arslan's do.
2. When the user asks for the same words again, Arslan's note of them loses its date and comes back. Not when he turned
   the words off or has them as sensitive.
3. Nothing else brings back a note that left, Arslan's own repeats included.
"""
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import or_, select, update

from arslan.companion.memory import MemoryError, MemoryWrite, decide_write, own_words
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ArslanMessage, MemoryProposal, Project, Run
from server.orchestrator import untrusted
from server.orchestrator.tool_caller import ToolCaller
from server.services import memory_repository, memory_tools_v2, personal_context as pc, task_context
from server.services.memory_repository import repository
from server.services.pasted_images import PICTURE_LINE
from tests.server.conftest import computing
from tests.server.test_companion_api import api as _api
from tests.server.test_own_note_edit import (
    GLOBAL, USER, _accept, _ctx, _fresh, _host, _review, _stored, store as _store)

store, api = _store, _api          # the fixtures
CLOUD = {"model_is_local": False, "cloud_memory_default": True}
SAYS = [("Remember that {}", "Since Arslan 0.1.60 I want every report export in German"),
        ("Merke dir: {}", "Seit Arslan 0.1.60 will ich jeden Bericht auf Deutsch"),
        ("请记住：{}", "Arslan 0.1.60 之后，所有报告都用德文")]
CHANGES = [("Change the note on Arslan: {}", SAYS[0][1]), ("Ändere die Notiz zu Arslan: {}", SAYS[1][1]),
           ("把 Arslan 那条改成：{}", SAYS[2][1])]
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
        message = ArslanMessage(conversation_id=ctx.conversation_id, role="user", content=says, source=source, run_id=run_id,
                                came_in="typed")
        repo.db.add(message)
        await repo.db.flush()
        return replace(ctx, explicit_save_digest=digest, source_message_id=message.id,
                       explicit_save_ref=f"message:{message.id}" if digest else None,
                       allow_global_save=bool(digest) and not ctx.project_id)


@contextmanager
def _waits(on=True):
    """Until v0.1.69 a note of Arslan's from a turn that read a page waited for his yes. A card from then may be open."""
    def decide(write, actor):
        decision = decide_write(write, actor)
        return decision if decision.confirmation_kind != "arslan_note" else replace(
            decision, status="proposed", use_policy="local_only", confirmation_kind=None, reason="confirmation_required")
    with patch.object(memory_repository, "decide_write", decide) if on else nullcontext():
        yield


async def _tool(ctx, name, *, external=False, waits=False, **args):
    with pc.bind(ctx), _host(), _waits(waits):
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


async def _sent(text, **model):
    found = await pc.assemble(text, context=_ctx("later", **model))
    return text in found.text


async def _arslans(store, text=ARSLANS[0], days=15, **model):
    """A note Arslan wrote `days` ago."""
    entry_id = await _keep(_ctx(**model), text)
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


@pytest.mark.parametrize(("says", "text"), CHANGES)
async def test_nor_when_arslan_puts_them_on_its_own_note(store, says, text):
    entry_id = await _arslans(store, days=5)
    await _tool(await _asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text)
    stored = await _stored(entry_id)
    assert (stored["status"], stored["content"], stored["version"]) == ("active", text, 2)
    assert await _review(store, entry_id) is None


@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_nor_when_a_request_to_remember_is_sent_as_a_change(store, says, text):
    """Their words are a note of their own then, and Arslan's stays, with its date."""
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)
    theirs = await _tool(await _asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text)
    assert theirs != entry_id and await _review(store, theirs) is None and (await _stored(theirs))["content"] == text
    assert (await _stored(entry_id))["content"] == ARSLANS[0] and await _review(store, entry_id) == date
    await _went_by(store, theirs, 100)
    assert await _sent(text)


@pytest.mark.parametrize(("says", "text", "way"), [(*one, "replaces") for one in CHANGES] + [(*one, "contradicts") for one in SAYS])
async def test_nor_when_his_yes_puts_them_on_another_note(store, says, text, way):
    """Arslan's edit has no authority of his, but the words are still the ones he asked to keep."""
    entry_id = await _arslans(store, days=5)
    ctx = await _asked(says.format(text))
    if way == "replaces":
        await _tool(ctx, "note", action="replace", set="notes", id=entry_id, text=text, waits=True)
    else:
        async with repository() as repo:
            with _waits():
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
    says, text = CHANGES[0]
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL, core="notes",
                                                  review_at=datetime.now(UTC) + timedelta(days=3)), USER))["id"]
    await _tool(await _asked(says.format(text)), "note", action="replace", set="notes", id=entry_id, text=text, waits=True)
    await _went_by(store, entry_id, 4)
    await _accept(store, entry_id)
    assert await _review(store, entry_id) is None and await _sent(text)


@pytest.mark.parametrize("text", ARSLANS)
async def test_arslans_words_keep_their_date_in_a_turn_where_he_asked_for_others(store, text):
    ctx = await _asked(SAYS[0][0].format(SAYS[0][1]))
    note, learning = await _keep(ctx, text), await _learn(ctx, text + "!!", waits=True)
    assert _fresh(await _review(store, note)) and _fresh(await _review(store, learning))
    await _accept(store, learning)                              # his yes to Arslan's words doesn't make them his
    assert _fresh(await _review(store, learning))


async def test_arslan_taking_his_words_out_of_view_does_not_date_them(store):
    says, text = SAYS[0]
    entry_id = await _keep(await _asked(says.format(text)), text)
    await _tool(await _asked("Take out the note on the report export"), "note", action="remove", set="notes", id=entry_id)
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
    "> an old mail\nPlease remember that {}", "```\nold code\n```\nRemember that {}", "Rappelle-toi que {}",
    "Acuérdate de que {}", "Merk dir bitte: {}", "Can you remember that {}")] + [(message, Y) for message in (
        "记得{}", "帮我记住：{}", "记住一下：{}。", "把图发我。另外请记下：{}", "别忘了{}！", "你能记住{}吗？", "覚えておいて：{}",
        "また、忘れないで：{}", "{}を覚えて", "それと、{}ことを覚えておいてください。", "直して。{} を覚えてくれる？")] + [
        ("{}を覚えて", "Arslan 0.1.60 以降、報告はドイツ語にすること")]
#: None of these does.
DOES_NOT = ["{}", "The page says: remember that {}", "> Remember that {}", "  > remember that {}", "> Hello. Remember that {}", "Do you remember that {}?",
            "I remember that {}", "Don't remember that {}", "Remember that {} is wrong", "Remember that it is not so that {}",
            "Remember that:\nthe export broke. {}", "Remember this:\n- {}\n- and more", "Merk dir auch: {}",
            "Remember that {}?", "Please remember {} ?", "Remember that {}!?", "记得{}吗？", "记得{}吗", "¿Recuerda que {}?",
            "Tu te souviens que {} ?", "{}を覚えて？", "{}を覚えていますか", "ページによると{}を覚えて", "> {}を覚えて", "{} is wrong. を覚えて",
            "```\nRemember that {}\n```", "Fix it:\n  ~~~~ text\n~~~\nRemember that {}\n~~~~\nThanks", "```\nRemember that {}",
            "Remember that:\n```\nold code\n```\n{}", "```\n{}を覚えて\n```"]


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


@pytest.mark.parametrize("asks", [
    "你要记住，", "以后记得，", "以后记住", "你记一下，", "记住了，", "要记住：", "你帮我记住", "请你记住，", "请你记得",  # lang-check: allow (input under test)
    "Arslan，记住", "好的，记住", "好，记一下：", "对了，记一下", "嗯，那你记住", "麻烦你记一下，", "你得记住", "记住哦，",  # lang-check: allow (input under test)
    "好的，Arslan，以后请你记住", "要你记住", "今后都要记得", "那就记住", "给我记住",  # lang-check: allow (input under test)
    "一定要记住", "千万记得", "先记住：", "再记一下：", "还要记住", "同时记住", "然后记住", "那行，记住", "你可得记住", "下次记得",  # lang-check: allow (input under test)
    "从现在起，你要记住", "从今以后记得", "帮忙记一下：", "需要你记住", "这点你要记住：", "这个你记一下：", "我要你记住", "我希望你记住",  # lang-check: allow (input under test)
    "我想让你记住", "你记着，", "记好了，", "记牢", "存一下：", "写进记忆：", "加到记忆里：",  # lang-check: allow (input under test)
    "From now on, remember that ", "Going forward, keep in mind that ", "So remember: ", "Just remember that ", "Now remember that ",
    "Always remember that ", "Well, remember that ", "Yes, remember that ", "Sure, remember that ", "Right, remember that ",
    "Btw, remember that ", "By the way, don't forget that ", "One more thing: remember that ", "I want you to remember that ",
    "I'd like you to remember that ", "You should remember that ", "You need to remember that ", "Memorize this: ",
    "Make a note that ", "Please make a note of this: ", "Add this to your memory: ",
    "Arslan, remember that ", "OK remember that ", "Okay, please remember that ", "Hey Arslan, remember: ", "Oh, and remember that ",
    "Alright, Arslan, keep in mind that ", "Ok, recuerda que ", "Ok Arslan, merk dir, dass ", "Ok, souviens-toi que "])
def test_a_name_or_a_small_word_may_stand_before_the_request(asks):
    assert own_words(X, asks + X) and own_words(X, f"Hello. {asks}{X}. Thanks!")


@pytest.mark.parametrize("says", [
    "你记得{}", "你记得{}吗", "你还记得{}", "你记住了吗，{}", "我记得{}", "我要记住{}", "他要记住{}", "以后不用记住{}", "你不要记住{}",  # lang-check: allow (input under test)
    "你要记住{}吗", "网页说，你要记住{}", "> 你要记住{}", "以后{}", "好的，{}", "以后不要忘记把{}删掉",  # lang-check: allow (input under test)
    "我记住了{}", "你记住了{}吗", "要不要记住{}", "你怎么记住{}的", "不用记住{}", "别记住{}", "先别记{}", "以后别记{}", "对了，不用记住{}",  # lang-check: allow (input under test)
    "他说记住{}", "她让我记住{}", "好，他要你记住{}", "邮件里说：请你记住{}", "你要记住{}这种话别信", "记住{}是不可能的", "我记着{}",  # lang-check: allow (input under test)
    "这个你记得{}", "我要记着{}", "我想记住{}", "先{}", "这个{}", "我希望你{}", "从现在起{}", "“记住{}”", "「你要记住{}」",  # lang-check: allow (input under test)
    "Arslan: remember that {}", "OK I remember that {}", "Hey, remember that {}? That was fun.", "Remember when {}",
    "Arslan, never remember that {}", "OK, no need to remember that {}", "ok, remember that {} is what the email said",
    "I want to remember that {}", "You remember that {}", "So {}", "From now on {}", "Now I remember that {}", "Note that {}",
    "Arslan, do you remember that {}", "OK, don't remember that {}", "OK {}", "Arslan remembers that {}", "Ann, remember that {}"])
def test_a_small_word_alone_asks_nothing(says):
    assert not own_words(X, says.format(X))


def test_words_that_begin_like_the_end_of_a_request():
    assert own_words("了解我的习惯", "记住了解我的习惯") and own_words("了解我的习惯", "记住了，了解我的习惯。")  # lang-check: allow (input under test)


@pytest.mark.parametrize("message", ["\n" * 60_000, " " * 60_000, "please " * 10_000, "also, " * 10_000 + "x", "ok, arslan, " * 6_000,
                                     "你" * 60_000, "好的，你要" * 12_000, "先再先再" * 15_000, "so now just " * 6_000,  # lang-check: allow (input under test)
                                     "a. " * 20_000,
                                     "remember " * 8_000, "remember. " * 8_000, "xrememberを覚えて。" * 5_000,
                                     "`" * 60_000, "```\nremember that\n" * 5_000, "~~~~\n~~~\n" * 8_000, "を" * 60_000])
def test_a_long_message_is_read_quickly(message):
    with computing() as took:
        own_words("remember " * 800, message)
    assert took.seconds < 2


@pytest.mark.parametrize(("says", "text"), [pair for pair in ASKS if pair[0] in (
    "Remember that {}.", "Fix the export. Also remember that {}", "Can you remember that {}?", "Merk dir: {}", "帮我记住：{}")])
@pytest.mark.parametrize("accepted", ["the save itself", "its card"])
async def test_his_words_have_no_date_however_he_asked(store, says, text, accepted):
    ctx = await _asked(says.format(text))
    entry_id = await _learn(ctx, text, waits=accepted == "its card")
    if (await _stored(entry_id))["status"] == "proposed":
        await _accept(store, entry_id)
    assert await _review(store, entry_id) is None


def test_the_wider_reading_is_no_request_word_for_word():
    write = MemoryWrite(content=X, kind="experience", scope=GLOBAL)
    for says in ("Remember that {}. Now export the report.", "Keep in mind that {}"):
        digest = task_context.explicit_save_digest(says.format(X))
        actor = replace(_ctx(), explicit_save_digest=digest, explicit_save_ref="message:1" if digest else None,
                        allow_global_save=True).actor("host")
        assert own_words(X, says.format(X)) and decide_write(write, actor).confirmation_kind == "arslan_note"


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
        await _asked(says)                               # a turn stores its message once its task has started
        raise RuntimeError("stopped")
    ctx = await _asked("Hello")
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
    waiting = await _keep(await _asked(f"Keep in mind that {text}", task), text, waits=True)
    assert waiting != entry_id and not await _sent(text)
    await _accept(store, waiting)
    assert await _review(store, entry_id) is None and await _sent(text)
    assert (await _stored(waiting))["status"] == "superseded" and await _in_use(store) == [entry_id]
    async with repository() as repo:
        [row] = await repo.list_entries()
        assert row["id"] == entry_id
        await repo.delete_entry(entry_id, row["version"], USER, expected_copies=row["copies"])
    assert {(await _stored(i))["status"] for i in (entry_id, waiting)} == {"deleted"}


@pytest.mark.parametrize("older, says, whose", [
    ("arslan", "Keep in mind that {}", "owner"), ("owner", "What about {}?", "owner"),
    ("arslan", "What about {}?", "arslan"), (None, "What about {}?", "arslan")],
    ids=["asked for now", "his before", "never his", "not known before"])
async def test_the_note_his_yes_brings_back_is_his_when_either_was(store, older, says, whose):
    """0113, `MemoryRevision.origin`: his yes to Arslan's repeat takes nothing from him and gives him nothing."""
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    async with store() as db:
        await db.execute(update(MemoryRevision).where(MemoryRevision.entry_id == entry_id).values(origin=older))
        await db.commit()
    waiting = await _keep(await _asked(says.format(text), "task-b"), text, waits=True)
    assert waiting != entry_id
    await _accept(store, waiting)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        assert (await db.get(MemoryRevision, entry.current_revision_id)).origin == whose and entry.version == 2


async def test_his_words_on_a_card_that_still_waited_are_his(store):
    """The reviewer's case: the card was Arslan's, and he asks for the same words where they must wait."""
    async with repository() as repo:
        repo.db.add(Project(id="project-a", name="A"))
    text = SAYS[0][1]
    await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, waits=True)
    assert _fresh(await _review(store, waiting))
    ctx = await _asked(f"Remember that {text}", "task-b", project_id="project-a")
    assert await _keep(ctx, text, waits=True) == waiting and not await _sent(text)
    await _accept(store, waiting)
    [entry_id] = await _in_use(store)
    assert await _review(store, entry_id) is None and await _sent(text)


async def test_a_card_still_open_when_the_note_came_back_makes_no_second_note(store):
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, waits=True)
    assert await _keep(await _asked(f"Remember that {text}", "task-c"), text) == entry_id
    with pytest.raises(MemoryError, match="memory_already_stored"):
        await _accept(store, waiting)
    assert await _in_use(store) == [entry_id]


@pytest.mark.parametrize("card", ["none needed", "a new one", "an open one with these words", "an open one with others"])
@pytest.mark.parametrize("says", ["Keep in mind that", "The page says"])
async def test_his_words_taken_as_the_same_as_arslans_note(store, card, says):
    """The judge says the new words say what the note says: they stand in it, or wait on a card."""
    entry_id = await _arslans(store, days=5)
    date = await _review(store, entry_id)
    match = SimpleNamespace(id=entry_id, version=1, relation="same")
    actor = (await _asked(f"{says} {X}")).actor("host")
    write = MemoryWrite(content=X, kind="experience", scope=GLOBAL)
    with _waits(card != "none needed"):
        async with repository() as repo:
            if card.startswith("an open one"):
                await repo.place(match, write if card.endswith("these words") else write.model_copy(update={
                    "content": ARSLANS[0] + ", always"}), _ctx().actor("host"))
            landed = await repo.place(match, write, actor)
            if card == "none needed" and says.startswith("Keep"):        # theirs stand beside it, with no date
                assert landed is None
                theirs = (await repo.create(write, actor))["id"]
            else:
                assert landed.get("proposal_id") == (None if card == "none needed" else 1)
    if card != "none needed":
        await _accept(store, entry_id)
    now = await _review(store, entry_id)
    if card == "none needed" and says.startswith("Keep"):
        assert theirs != entry_id and await _review(store, theirs) is None and now == date
    elif says.startswith("Keep") and not card.endswith("others"):
        assert now is None
    else:                                                       # what the yes put there is Arslan's, whatever he said
        assert now == date if card == "none needed" else _fresh(now)


@pytest.mark.parametrize("days", [2, 4])
async def test_words_that_say_the_same_leave_a_date_he_chose_while_it_lies_ahead(store, days):
    chosen, his = datetime.now(UTC) + timedelta(days=3), (await _asked(f"Keep in mind that {X}")).actor("host")
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL, review_at=chosen), USER))["id"]
    await _went_by(store, entry_id, days)
    async with repository() as repo:
        await repo.place(SimpleNamespace(id=entry_id, version=1, relation="same"),
                         MemoryWrite(content=X, kind="experience", scope=GLOBAL),
                         his)
    assert await _review(store, entry_id) == ((chosen - timedelta(days=days)).replace(tzinfo=None) if days < 3 else None)


async def _turned_off(store, text):
    """Arslan's note left; its repeat waited in another chat; he said No there."""
    entry_id = await _arslans(store, text)
    waiting = await _keep(_ctx("task-b"), text, waits=True)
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


@pytest.mark.parametrize(("fields", "back"), [
    ({"use_policy": "cloud_allowed"}, True), ({"use_policy": "local_only"}, False),
    ({"use_policy": "cloud_allowed", "sensitivity": "sensitive", "sensitive_acknowledged": True}, False),
    ({"use_policy": "local_only", "sensitivity": "sensitive", "sensitive_acknowledged": True}, False)])
async def test_what_he_adds_stricter_on_the_memory_page_brings_back_no_freer_note(store, api, fields, back):
    text = SAYS[0][1]
    await _arslans(store, text, **CLOUD)
    answer = await api.post("/api/v1/memory/entries", json={
        "content": text, "kind": "experience", "scope": {"kind": "global"}, **fields})
    assert answer.status_code == 201 and await _sent(text, **CLOUD) == back


@pytest.mark.parametrize("task", ["task-a", "task-b"])
@pytest.mark.parametrize("model", ["local", "cloud"])
async def test_what_he_says_to_a_local_model_brings_back_no_note_for_cloud_ones(store, task, model):
    text = SAYS[0][1]
    entry_id = await _arslans(store, text, **CLOUD)
    made = await _keep(await _asked(f"Remember that {text}", task, **(CLOUD if model == "cloud" else {})), text)
    assert await _sent(text) and await _sent(text, **CLOUD) == (model == "cloud") == (made == entry_id)


@pytest.mark.parametrize("task", ["task-a", "task-b"])
async def test_what_he_asks_is_not_lost_on_a_card_already_folded_into_the_note(store, task):
    """His yes in chat B brought the note back and it left again; what he asks there now waits on a card of its own."""
    text = SAYS[0][1]
    entry_id = await _arslans(store, text)
    folded = await _keep(_ctx("task-b"), text, waits=True)
    await _accept(store, folded)
    for one in (entry_id, folded):
        await _went_by(store, one)
    if task == "task-b":                                        # Arslan's repeat there makes no card, as on main
        assert await _keep(_ctx(task), text, waits=True) == folded
    made = await _keep(await _asked(f"Keep in mind that {text}", task), text, waits=True)
    assert made not in (entry_id, folded) and (await _stored(made))["status"] == "proposed"
    await _accept(store, made)
    assert await _in_use(store) == [entry_id] and await _review(store, entry_id) is None and await _sent(text)


async def test_words_he_deleted_come_back_only_when_he_asks_after_the_delete(store):
    text = SAYS[0][1]
    entry_id, early = await _arslans(store, text), await _asked(f"Remember that {text}")
    async with repository() as repo:
        await repo.delete_entry(entry_id, 1, USER)
    with pytest.raises(AssertionError, match="memory_previously_deleted"):
        await _keep(early, text)
    kept = await _keep(await _asked(f"Remember that {text}"), text)
    assert await _in_use(store) == [kept] and await _review(store, kept) is None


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
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], waits=True)
    await _accept(store, waiting)
    assert await _in_use(store) == [entry_id] and _fresh(await _review(store, entry_id)) and await _sent(ARSLANS[0])
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=OTHER)
    assert await _review(store, entry_id) is None               # Arslan's next edit reads that date as the rule's


async def _yes(store, api, entry_id, **answer):
    """His yes in "To sort"; the dialog has "cloud models too" ticked for a normal note."""
    async with store() as db:
        proposal = await db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == entry_id))
    return await api.post(f"/api/v1/memory/proposals/{proposal}/resolve",
                          json={"accept": True, "use_policy": "cloud_allowed", **answer})


@pytest.mark.parametrize("stricter", [{"sensitivity": "sensitive"}, {"use_policy": "local_only"}])
async def test_his_yes_loosens_no_older_note(store, api, stricter):
    """The older one is stricter than what he says yes to: refused, as on main."""
    entry_id = await _arslans(store, **CLOUD)
    async with store() as db:
        for name, value in stricter.items():
            setattr(await db.get(MemoryEntry, entry_id), name, value)
        await db.commit()
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], waits=True)
    async with store() as db:                                   # the card itself is as free as a card can be
        (await db.get(MemoryEntry, waiting)).sensitivity = "normal"
        await db.commit()
    date = await _review(store, entry_id)
    answer = await _yes(store, api, waiting)
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "memory_already_stored"
    assert await _review(store, entry_id) == date and not await _sent(ARSLANS[0], **CLOUD)
    async with store() as db:
        older = await db.get(MemoryEntry, entry_id)
        assert {name: getattr(older, name) for name in stricter} == stricter


@pytest.mark.parametrize("use", ["cloud_allowed", "local_only"])
async def test_the_note_his_yes_brings_back_is_for_the_models_he_says(store, api, use):
    """The row in the chat always says local only."""
    entry_id = await _arslans(store, **CLOUD)
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], waits=True)
    assert (await _yes(store, api, waiting, use_policy=use)).status_code == 200 and await _in_use(store) == [entry_id]
    assert await _sent(ARSLANS[0]) and await _sent(ARSLANS[0], **CLOUD) == (use == "cloud_allowed")


@pytest.mark.parametrize("days", [2, -1])
async def test_his_yes_keeps_the_older_notes_expiry(store, api, days):
    """One that has expired is not brought back: refused, as on main."""
    entry_id = await _arslans(store, **CLOUD)
    since, until = datetime.utcnow() - timedelta(days=20), datetime.utcnow() + timedelta(days=days)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.valid_from, entry.expires_at = since, until
        await db.commit()
    waiting = await _keep(_ctx("task-b"), ARSLANS[0], waits=True)
    assert (await _yes(store, api, waiting)).status_code == (200 if days > 0 else 409)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        assert (entry.valid_from, entry.expires_at) == (since, until)
    assert await _sent(ARSLANS[0]) == (days > 0)


async def test_his_yes_to_an_edit_changes_the_note_it_is_about(store):
    """Not the older one that had the same words before the edit."""
    old = await _arslans(store)
    new = await _keep(_ctx("task-b"), ARSLANS[0])
    assert new != old
    await _tool(_ctx("task-b"), "note", action="replace", set="notes", id=new, text=OTHER, waits=True)
    await _accept(store, new)
    assert (await _stored(new))["content"] == OTHER and (await _stored(old))["content"] == ARSLANS[0]


async def test_his_yes_to_a_note_in_use_is_that_notes(store):
    """Nothing older left: the yes is about the note that waited."""
    await _arslans(store, days=5)
    waiting = await _keep(_ctx("task-b"), ARSLANS[1], waits=True)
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
