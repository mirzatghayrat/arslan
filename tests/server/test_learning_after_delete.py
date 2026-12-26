"""A Delete, or the chat line's Undo, stops what was said up to then from teaching again, not the conversation.

`memory_suppressions` keeps the sources of a deleted entry with a cutoff. The history a model reads already went by the
cutoff (`memory_history.suppressed_message`); the store refused the conversation for ever, so nothing the user said
later in it was noticed, and nothing said so. The model here is a stand-in that notices whatever the prompt it is given
still holds, in other words than the user's: what comes back came from what it was shown.

The rule: what the user sent before the delete never brings the note back; what they say after it is learned."""
import asyncio
import dataclasses
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite
from arslan.models import LLMResponse
from server.db.models import (
    ArslanMessage, ConversationEvent, Lesson, MemoryDeletion, MemoryEntry, MemoryRevision, MemorySuppression,
)
from server.orchestrator import arslan, memory, tool_loop
from server.services import background_jobs, lessons, presence, turn_facts
from server.services.memory_repository import MemoryRepository, repository
from server.services.memory_restore import mark_restored_sync
from tests.server.conftest import build_ws_client
from tests.server.test_arslan_loop import _LLMResp, _NativeAdapter, settle_after_turn

CID, OTHER = "c-long", "c-other"
TYPED = ("typed", None)                 # how a message came in (ws/protocol.came_in)
TEA, TEA_AGAIN = "I drink oolong every morning", "Oolong is the user's breakfast drink"
LATER = "My oolong tin is empty, where do I buy more"
#: what the user's words hold -> what the stand-in notices, first and when it reads the same words again
NOTICES = {"oolong": ["Drinks oolong every morning", TEA_AGAIN], "allotment": ["Rents an allotment"],
           "cello": ["Plays the cello"], "Porto": ["Lives in Porto"]}


@pytest.fixture
async def chat(client, monkeypatch):
    """`await chat("…")`: one real turn in CID with its post-turn job; the lines the window got after it. The message is
    typed unless `came_in` says otherwise. Each fact the stand-in names carries `turn.cites`, nothing at first."""
    prompts, during, practices, cites = [], [], [], {}

    class Notices:
        async def chat(self, system, user, **kwargs):
            prompts.append(user)
            found = [texts[min(sum(word in p for p in prompts[:-1]), len(texts) - 1)]
                     for word, texts in NOTICES.items() if word in user]
            if during:
                await during.pop()()
            return LLMResponse(usage={}, tool_calls=[], content=json.dumps(
                {"new_facts": [{"content": text, "sensitive": False, **cites} for text in found], "practices": practices}))

    async def adapter():
        return Notices()
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _NativeAdapter([_LLMResp(content="Noted: oolong.")]))

    async def turn(text, cid=CID, *, settle=True, came_in=TYPED, **kw):
        events = []
        await arslan.handle_user_message(cid, text, events.append, said_at=datetime.utcnow(), came_in=came_in, **kw)
        if settle:
            await settle_after_turn()
        return [event for event in events if event["type"] in ("fact_saved", "memory_proposed")]
    turn.prompts, turn.during, turn.practices, turn.cites, turn.client = prompts, during, practices, cites, client
    return turn


async def _live(maker) -> list[str]:
    async with maker() as db:
        return sorted((await db.scalars(select(MemoryRevision.content).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(
            MemoryEntry.status != "deleted"))).all())


async def _undo_line(client, saved):
    """What "remembered … [Undo]" sends (RememberedLine.tsx); Delete on the Memory page adds how many copies it says."""
    got = await client.delete(f"/api/v1/memory/entries/{saved['entry_id']}?expected_version={saved['version']}")
    assert got.status_code == 200, got.text


async def _delete_in_memory(client, saved):
    got = await client.delete(
        f"/api/v1/memory/entries/{saved['entry_id']}?expected_version={saved['version']}&expected_copies=1")
    assert got.status_code == 200, got.text


async def _noticing_fails(monkeypatch, chat, text):
    """A turn whose after-turn job is lost."""
    works = turn_facts._get_adapter

    async def down():
        raise RuntimeError("model down")
    monkeypatch.setattr(turn_facts, "_get_adapter", down)
    assert await chat(text) == []
    monkeypatch.setattr(turn_facts, "_get_adapter", works)


async def _undo_the_last_turn(client) -> int:
    async with client.db_maker() as db:
        reply = (await db.scalars(select(ArslanMessage).where(ArslanMessage.role == "arslan")
                                  .order_by(ArslanMessage.id.desc()))).first()
    got = await client.post(f"/api/v1/runs/{reply.run_id}/checkpoint/restore",
                            json={"what": "conversation", "last_message_id": reply.id})
    assert got.status_code == 200, got.text
    return got.json()["conversation"]["facts"]


@pytest.mark.parametrize("forget", [_undo_line, _delete_in_memory])
async def test_what_the_user_says_after_a_delete_is_noticed_and_what_went_stays_gone(chat, forget):
    maker = chat.client.db_maker
    [saved] = await chat(TEA)
    await forget(chat.client, saved)
    [after] = await chat("I rent an allotment")
    assert after["content"] == "Rents an allotment"
    assert "oolong" not in chat.prompts[-1].lower()            # neither the message nor the reply that quoted it
    await chat("I play the cello")
    assert await _live(maker) == ["Plays the cello", "Rents an allotment"]


async def test_a_job_that_read_the_words_before_the_delete_cannot_save_them_after(chat):
    """The next turn's job reads the earlier messages too; the delete lands while its model is still answering."""
    [saved] = await chat(TEA)
    chat.during.append(lambda: _undo_line(chat.client, saved))
    assert await chat("I rent an allotment") == []
    assert await _live(chat.client.db_maker) == []
    [after] = await chat("I play the cello")                    # and the conversation still teaches
    assert after["content"] == "Plays the cello"


async def test_a_message_sent_before_the_delete_teaches_nothing_after_it(chat):
    """Two jobs in a row: the delete lands during the first; the second's message was sent before, its job runs after."""
    [saved] = await chat(TEA)
    sent = asyncio.Event()

    async def undo_once_both_are_sent():
        await sent.wait()
        await _undo_line(chat.client, saved)
    chat.during.append(undo_once_both_are_sent)
    await chat("What's the time?", settle=False)
    await chat("I rent an allotment", settle=False)
    sent.set()
    await settle_after_turn()
    assert await _live(chat.client.db_maker) == []


async def test_the_same_message_sent_again_after_the_delete_teaches_nothing(chat, monkeypatch):
    """The model fails, the turn's words are noticed all the same, the user takes that back, then presses "switch this
    chat and retry", which sends the message again: a new row, later than the delete."""
    works = tool_loop._get_adapter

    class Down:
        async def chat(self, *args, **kwargs):
            raise RuntimeError("model down")
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: Down())
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    monkeypatch.setattr(tool_loop, "_get_adapter", works)
    assert await chat(TEA) == []
    [after] = await chat("I rent an allotment")                 # nor as an earlier message of the next turn's job
    assert after["content"] == "Rents an allotment" and "oolong" not in chat.prompts[-1].lower()
    assert await _live(chat.client.db_maker) == ["Rents an allotment"]


@pytest.mark.parametrize("again", [TEA + ".", TEA + " ?", TEA.lower(), TEA.replace("every ", "every  "), f"> Noted.\n\n{TEA}"],
                         ids=["full stop", "question mark", "case", "spaces", "a quote before it"])
async def test_nor_when_it_is_written_a_little_differently(chat, again):
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    assert await chat(again) == []


async def test_nor_as_the_cut_copy_of_a_long_one(chat, monkeypatch):
    """The window hands the noticing step its oldest message cut to fit, which equals nothing that is stored."""
    long = f"{TEA}. " + " ".join(f"Point {n}: keep the plan short and check the dates twice." for n in range(30))
    [saved] = await chat(long)
    await _undo_line(chat.client, saved)
    assert await chat(long) == []
    answer = " ".join(f"Line {n} of a long and detailed answer about the plan." for n in range(200))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _NativeAdapter([_LLMResp(content=answer)]))
    [after] = await chat("I rent an allotment")
    assert after["content"] == "Rents an allotment" and "oolong" not in chat.prompts[-1].lower()


@pytest.mark.parametrize("first", ["delete", "undo"])
async def test_nor_when_its_turn_was_undone(chat, monkeypatch, first):
    """Nothing is left in the history to tell the words by: a keyed digest is, whichever turn they came from."""
    await chat("I play the cello")
    [saved] = await chat(TEA)
    with monkeypatch.context() as known:                        # mentioned again while known: nothing noticed, no source
        known.delitem(NOTICES, "oolong")
        assert await chat(LATER) == []
    if first == "undo":
        await _undo_the_last_turn(chat.client)
    await _undo_line(chat.client, saved)
    if first == "delete":
        await _undo_the_last_turn(chat.client)
    assert await chat(LATER) == []
    [after] = await chat("I rent an allotment")                 # and the conversation still teaches
    assert after["content"] == "Rents an allotment"
    async with chat.client.db_maker() as db:
        kept = (await db.scalars(select(MemorySuppression.source_id).where(
            MemorySuppression.source_kind == "undone_words"))).all()
    assert len(kept) == 1 and len(kept[0]) == 64


async def test_what_was_said_after_the_delete_and_undone_can_be_said_again(chat):
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    [cello] = await chat("I play the cello")
    assert await _undo_the_last_turn(chat.client) == 1
    [again] = await chat("I play the cello")
    assert again["content"] == cello["content"]


async def test_the_recap_line_keeps_no_words_of_a_note(chat):
    async def lines():
        async with chat.client.db_maker() as db:
            return (await db.scalars(select(ConversationEvent.summary).where(ConversationEvent.kind == "memory"))).all()
    [saved] = await chat(TEA)
    assert await lines() == [""]
    async with chat.client.db_maker() as db:                    # as an older version wrote it
        await db.execute(update(ConversationEvent).values(summary=f"{saved['content'][:24]} · Plays the cello"))
        db.add(ConversationEvent(conversation_id=CID, kind="mcp_degrade_hint", summary="a tool failed"))
        await db.commit()
    await _undo_line(chat.client, saved)
    assert await lines() == [""]
    async with chat.client.db_maker() as db:
        assert await db.scalar(select(func.count()).where(ConversationEvent.summary == "a tool failed")) == 1


async def test_the_digests_of_undone_words_go_with_their_conversation(chat):
    for cid in (CID, OTHER):
        await chat(TEA, cid)
        await _undo_the_last_turn(chat.client)
    assert (await chat.client.delete(f"/api/v1/conversations/{CID}")).status_code == 200
    async with chat.client.db_maker() as db:
        assert (await db.scalars(select(MemorySuppression.entry_id).where(
            MemorySuppression.source_kind == "undone_words"))).all() == [OTHER]


async def test_a_quoted_reply_is_not_the_users_own_words(chat):
    """"Reply" and "Bring back to main" put Arslan's words, "> " before each line, above what the user writes."""
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    [after] = await chat("> Noted: oolong every morning.\n> Always.\n\nI rent an allotment")
    assert after["content"] == "Rents an allotment"
    await chat("I play the cello")                              # nor as an earlier message
    assert not any("oolong" in prompt.lower() or "Always" in prompt for prompt in chat.prompts[1:])
    assert "- I rent an allotment\n" in chat.prompts[-1]


async def test_a_message_said_before_still_teaches_how_to_work(chat, monkeypatch):
    """A practice is no memory entry: "from now on ..." typed again after a delete is one, as before."""
    ask = "From now on use EventKit for reminders"

    async def worth(point, *args, **kwargs):
        return point == "memory.worth"
    monkeypatch.setattr(lessons, "_yes", worth)
    [saved] = await chat(TEA)
    await _noticing_fails(monkeypatch, chat, ask)
    await _undo_line(chat.client, saved)
    chat.practices.append({"situation": "adding reminders", "advice": "use EventKit", "avoid": False, "kind": "standing"})
    await chat(ask)
    await asyncio.gather(*list(lessons._background))
    async with chat.client.db_maker() as db:
        assert (await db.scalars(select(Lesson.advice))).all() == ["use EventKit"]


async def test_and_what_was_said_since_is_still_caught_up_on(chat, monkeypatch):
    [saved] = await chat(TEA)
    await chat("ok")
    await _undo_line(chat.client, saved)
    await _noticing_fails(monkeypatch, chat, "I rent an allotment")
    [after] = await chat("ok")
    assert after["content"] == "Rents an allotment"


def test_the_noticing_prompt_says_that_a_request_not_to_remember_is_no_fact():
    assert "What the user asks not to remember or to forget" in turn_facts._SYSTEM


async def test_a_deleted_text_stays_refused_and_the_log_holds_no_words(chat, caplog):
    """The deletion record of the text itself has no cutoff: said anew, noticed in the very words that were deleted."""
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    chat.prompts.clear()                                        # the stand-in uses its first wording again
    with caplog.at_level(logging.INFO, logger=turn_facts.logger.name):
        assert await chat("As I said, oolong every single morning") == []
    assert await _live(chat.client.db_maker) == []
    refused = [r.getMessage() for r in caplog.records if r.name == turn_facts.logger.name]
    assert "noticed fact refused: memory_previously_deleted" in refused
    assert not any("oolong" in line.lower() for line in refused)


async def test_undoing_a_turn_leaves_the_conversation_teaching(chat):
    await chat("I play the cello")
    [saved] = await chat(TEA)
    assert await _undo_the_last_turn(chat.client) == 1
    [after] = await chat("I rent an allotment")
    assert after["content"] == "Rents an allotment" and "oolong" not in chat.prompts[-1].lower()
    assert await _live(chat.client.db_maker) == ["Plays the cello", "Rents an allotment"]


# -- the store's own rule ------------------------------------------------------------------------------------------

NOW = datetime(2026, 1, 5, 12, 0, 0)          # in the past: a source with no time must not pass as said just now


async def _message(maker, at, cid=CID) -> int:
    message = await memory.add_message(cid, "user", "a message", came_in=TYPED)
    async with maker() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.id == message).values(timestamp=at))
        await db.commit()
    return message


async def _suppress(maker, kind, source_id):
    """What a delete at NOW leaves for one of the entry's sources, and the record of the delete itself."""
    async with maker() as db:
        db.add(MemoryDeletion(id=f"d-{kind}", instance_id="i", entry_id="gone", epoch=1, content_digest="d",
                              scope_kind="global", scope_key="", created_at=NOW))
        db.add(MemorySuppression(source_kind=kind, source_id=str(source_id), entry_id="gone", cutoff_at=NOW))
        await db.commit()


async def _stores(actor, text="Rents an allotment") -> bool:
    try:
        async with repository() as repo:
            await repo.create(MemoryWrite(content=text, scope=MemoryScope(kind="global")), actor)
        return True
    except MemoryError as exc:
        assert exc.code == "memory_source_deleted"
        return False


@pytest.mark.parametrize("kind", ["conversation_id", "task_id", "another conversation"])
@pytest.mark.parametrize("at,teaches", [(NOW - timedelta(microseconds=1), False), (NOW, False),
                                        (NOW + timedelta(microseconds=1), True), (None, False)],
                         ids=["before", "same-instant", "after", "no-time"])
async def test_a_conversation_or_task_is_refused_up_to_the_cutoff(execution_db, kind, at, teaches):
    message = await _message(execution_db, at)
    await _suppress(execution_db, kind, {"conversation_id": CID, "task_id": "t-1"}.get(kind, OTHER))
    actor = MemoryActor(origin="extractor", conversation_id=CID, task_id="t-1", source_message_id=message)
    assert await _stores(actor) is teaches


async def _delete_a_note(cid=None, text="Collects stamps"):
    """A real delete, now, of a note that conversation taught (None: written in Memory)."""
    user = MemoryActor(origin="user", conversation_id=cid)
    async with repository() as repo:
        made = await repo.create(MemoryWrite(content=text, scope=MemoryScope(kind="global")), user)
    async with repository() as repo:
        await repo.delete_entry(made["id"], made["version"], user)


@pytest.mark.parametrize("cid", [CID, OTHER])
@pytest.mark.parametrize("by", ["this version", "an older one"])
async def test_the_newest_delete_counts(execution_db, by, cid):
    message = await _message(execution_db, NOW + timedelta(minutes=1), cid)
    await _suppress(execution_db, "conversation_id", CID)
    actor = MemoryActor(origin="extractor", conversation_id=cid, source_message_id=message)
    assert await _stores(actor, "Plays the cello")
    if by == "this version":
        await _delete_a_note(CID)
    else:                                                       # it kept no message id, only the time
        async with execution_db() as db:
            db.add(MemoryDeletion(id="d-later", instance_id="i", entry_id="gone-later", epoch=2, content_digest="later",
                                  scope_kind="global", scope_key="", created_at=NOW + timedelta(minutes=2)))
            await db.commit()
    assert not await _stores(actor)


@pytest.mark.parametrize("cid", [CID, OTHER])
async def test_a_clock_that_was_ahead_at_a_delete_stops_nothing_later(execution_db, monkeypatch, cid):
    """The delete is dated two hours from now; the clock was put right after it. What was there goes by its row, and
    what was sent while the clock ran ahead, stored only now, by a time that has not come yet."""
    before = await memory.add_message(cid, "user", LATER, said_at=datetime.utcnow(), came_in=TYPED)
    asked_before = await memory.add_message(cid, "user", "Remember that I live in Porto", said_at=datetime.utcnow(), came_in=TYPED)

    class Ahead(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.utcnow() + timedelta(hours=2)
    from server.services import memory_repository
    with monkeypatch.context() as clock:
        clock.setattr(memory_repository, "datetime", Ahead)
        await _delete_a_note(CID)
    waited = await memory.add_message(cid, "user", LATER, said_at=Ahead.utcnow() - timedelta(minutes=1), came_in=TYPED)
    after = await memory.add_message(cid, "user", "I rent an allotment", said_at=datetime.utcnow(), came_in=TYPED)

    def noticed(message):
        return MemoryActor(origin="extractor", conversation_id=cid, source_message_id=message)
    assert not await _stores(noticed(before)) and not await _stores(noticed(waited))
    assert await _stores(noticed(after))
    asked = await memory.add_message(cid, "user", "Remember that I play the cello", said_at=datetime.utcnow(), came_in=TYPED)
    assert await _stores(dataclasses.replace(_asked(asked), conversation_id=cid), "Plays the cello")
    assert await _stores(dataclasses.replace(_asked(asked_before), conversation_id=cid), "Lives in Porto") is (cid != CID)


async def test_a_delete_never_lands_between_the_check_and_the_write(execution_db, monkeypatch):
    """It is seen, or it waits until the note is stored."""
    message = await memory.add_message(CID, "user", "I rent an allotment", said_at=datetime.utcnow(), came_in=TYPED)
    checks, deletes = MemoryRepository._not_suppressed, []

    async def and_then_a_delete(self, write, actor):
        digest = await checks(self, write, actor)
        if actor.origin == "extractor":
            deletes.append(asyncio.create_task(_delete_a_note(OTHER)))
            await asyncio.sleep(0.3)
            assert not deletes[0].done()
        return digest
    monkeypatch.setattr(MemoryRepository, "_not_suppressed", and_then_a_delete)
    try:
        assert await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=message))
    finally:
        await asyncio.gather(*deletes)


@pytest.mark.parametrize("kind", ["message_id", "run_id"])
async def test_the_deleted_entrys_own_message_and_run_never_teach_again(execution_db, kind):
    message = await _message(execution_db, NOW + timedelta(minutes=1))
    await _suppress(execution_db, kind, {"message_id": message, "run_id": 7}[kind])
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=message,
                                         source_run_id=7))


async def test_a_write_that_names_no_message_stays_refused(execution_db):
    """A job, or a message that is gone (its conversation was deleted): nothing says it came after the delete."""
    assert await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=999), "Plays the cello")
    await _suppress(execution_db, "conversation_id", CID)
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID))
    for cid in (CID, OTHER):
        assert not await _stores(MemoryActor(origin="extractor", conversation_id=cid, source_message_id=999))


async def test_arslans_own_writes_stay_refused_there(execution_db):
    """What the model writes during a turn comes from all it read, not from the latest message."""
    message = await _message(execution_db, NOW + timedelta(minutes=1))
    await _suppress(execution_db, "conversation_id", CID)
    assert not await _stores(MemoryActor(origin="host", conversation_id=CID, source_message_id=message,
                                         asked=True))


async def test_a_restored_backups_messages_never_teach_and_new_ones_do(execution_db):
    before = await memory.add_message(CID, "user", TEA, came_in=TYPED)
    async with execution_db.kw["bind"].begin() as connection:
        await connection.run_sync(mark_restored_sync)
    after = await memory.add_message(CID, "user", "I rent an allotment", said_at=datetime.utcnow(), came_in=TYPED)
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=before))
    assert await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=after))


# -- the other conversations ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("closed", [False, True], ids=["open", "had a delete of its own"])
async def test_what_another_conversation_said_before_the_delete_never_brings_it_back(chat, closed):
    """It was known when it was said there too, so nothing was kept and nothing names that conversation as a source."""
    if closed:
        [cello] = await chat("I play the cello", OTHER)
        await _undo_line(chat.client, cello)
    [saved] = await chat(TEA)
    with pytest.MonkeyPatch.context() as known:
        known.delitem(NOTICES, "oolong")
        assert await chat(LATER, OTHER) == []
    await _undo_line(chat.client, saved)
    assert await chat("What's the time?", OTHER) == []
    assert await chat(LATER, OTHER) == []                       # nor sent again there
    [after] = await chat("I rent an allotment", OTHER)          # and what is said there since is learned
    assert after["content"] == "Rents an allotment"
    assert "oolong" not in chat.prompts[-1].lower()


async def test_a_delete_while_another_conversations_job_runs(chat, monkeypatch):
    """The job read the words before the delete: neither a fact nor a practice comes from them after it."""
    async def worth(point, *args, **kwargs):
        return point == "memory.worth"
    monkeypatch.setattr(lessons, "_yes", worth)
    [saved] = await chat(TEA)
    chat.practices.append({"situation": "adding reminders", "advice": "use EventKit", "avoid": False, "kind": "standing"})
    chat.during.append(lambda: _undo_line(chat.client, saved))
    assert await chat("From now on use EventKit for reminders. I rent an allotment", OTHER) == []
    await asyncio.gather(*list(lessons._background))
    assert await _live(chat.client.db_maker) == []
    async with chat.client.db_maker() as db:
        assert (await db.scalars(select(Lesson.advice))).all() == []


@pytest.mark.parametrize("merges", [False, True], ids=["a new one", "one Arslan has"])
@pytest.mark.parametrize("delete", [False, True])
async def test_a_delete_while_a_practice_is_judged(chat, monkeypatch, delete, merges):
    """The judge takes seconds: whether the message still teaches is asked again as the practice is stored."""
    [saved] = await chat(TEA)
    if merges:
        async with chat.client.db_maker() as db:
            db.add(Lesson(situation="adding reminders", advice="use EventKit for reminders", polarity="do", source="detour",
                          evidence={}, status="proposed"))
            await db.commit()

    async def judge(point, *args, **kwargs):
        if point == "memory.worth" and delete:
            await _undo_line(chat.client, saved)
        return point in ("memory.worth", "memory.merge")
    monkeypatch.setattr(lessons, "_yes", judge)
    chat.practices.append({"situation": "adding reminders", "advice": "use EventKit", "avoid": False, "kind": "standing"})
    await chat("From now on use EventKit for reminders", OTHER)
    await asyncio.gather(*list(lessons._background))
    async with chat.client.db_maker() as db:
        kept = [(row.advice, row.status) for row in await db.scalars(select(Lesson))]
    assert kept == ([("use EventKit for reminders", "proposed")] if merges and delete else [] if delete
                    else [("use EventKit", "active")])


@pytest.mark.parametrize("source,kept", [("detour", 1), ("user_correction", 0)])
async def test_only_a_practice_in_the_users_words_is_asked_about(execution_db, monkeypatch, source, kept):
    """What Arslan learns from its own detours is no word of the user's. One of theirs that names no message is refused."""
    async def judge(point, *args, **kwargs):
        return point == "memory.worth"
    monkeypatch.setattr(lessons, "_yes", judge)
    await _delete_a_note()
    made = lessons.candidate("adding reminders", "use EventKit", source=source, evidence={})
    assert len(await lessons.capture([made], external_seen=False)) == kept


@pytest.mark.parametrize("delete", [False, True])
async def test_what_a_delete_costs_another_conversation(chat, monkeypatch, delete):
    """Only words no job had read yet, here as its model call failed: without a delete the next job catches up."""
    [cello] = await chat("I play the cello")
    [porto] = await chat("I live in Porto", OTHER)
    await _noticing_fails(monkeypatch, lambda text: chat(text, OTHER), "I rent an allotment")
    if delete:
        await _undo_line(chat.client, cello)
    assert [line["content"] for line in await chat("ok", OTHER)] == ([] if delete else ["Rents an allotment"])
    assert porto["content"] in await _live(chat.client.db_maker)


async def test_undoing_a_turn_is_no_delete_for_another_conversation(chat, monkeypatch):
    await _noticing_fails(monkeypatch, lambda text: chat(text, OTHER), "I rent an allotment")
    await chat(TEA)
    assert await _undo_the_last_turn(chat.client) == 1
    [after] = await chat("ok", OTHER)
    assert after["content"] == "Rents an allotment"


async def test_a_note_written_in_memory_counts_too(chat):
    """No conversation is its source; the user had mentioned the same thing in one."""
    made = await chat.client.post("/api/v1/memory/entries", json={"content": "Oolong first", "scope": {"kind": "global"}})
    with pytest.MonkeyPatch.context() as known:
        known.delitem(NOTICES, "oolong")
        assert await chat(TEA) == []
    await _delete_in_memory(chat.client, {"entry_id": made.json()["id"], "version": made.json()["version"]})
    assert await chat("What's the time?") == []


async def test_what_was_stored_before_the_delete_stays_so_when_the_clock_was_ahead(chat):
    [saved] = await chat(TEA)
    with pytest.MonkeyPatch.context() as known:
        known.delitem(NOTICES, "oolong")
        assert await chat(LATER) == []
    async with chat.client.db_maker() as db:
        await db.execute(update(ArslanMessage).values(timestamp=datetime.utcnow() + timedelta(days=1)))
        await db.commit()
    await _undo_line(chat.client, saved)
    assert await chat("What's the time?") == []
    [after] = await chat("I rent an allotment")
    assert after["content"] == "Rents an allotment"


# -- "remember ..." -------------------------------------------------------------------------------------------------

def _asked(message, digest=None) -> MemoryActor:
    return MemoryActor(origin="host", conversation_id=CID, source_message_id=message, explicit_save_ref=f"message:{message}",
                       explicit_save_digest=digest, allow_global_save=True, asked=True)


@pytest.mark.parametrize("text,at,stores", [
    ("Rents an allotment", NOW + timedelta(minutes=1), True),
    ("Rents an allotment", NOW, False),                         # asked before the delete, or at it
    ("Drinks oolong", NOW + timedelta(minutes=1), False),       # not what the user asked to keep
    ("Rents an allotment", None, False)])
async def test_what_the_user_asks_to_remember_after_the_delete_is_saved(execution_db, text, at, stores):
    message = await memory.add_message(CID, "user", "Remember that I rent an allotment", came_in=TYPED)
    async with execution_db() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.id == message).values(timestamp=at))
        await db.commit()
    await _suppress(execution_db, "conversation_id", CID)
    assert await _stores(_asked(message), text) is stores


@pytest.mark.parametrize("sent", ["before", "after", "no delete"])
@pytest.mark.parametrize("name,args", [
    ("remember", {"kind": "fact", "action": "append", "content": "I rent an allotment"}),
    ("memory_note", {"action": "add", "set": "about_you", "text": "I rent an allotment"})])
async def test_a_remember_that_waited_while_a_memory_was_deleted_waits_for_a_click(chat, monkeypatch, name, args, sent):
    """Typed in another conversation, queued behind an answer or with no connection. It could be what was deleted, in
    other words, and no code can tell: it goes to "To sort"."""
    if sent != "no delete":
        [saved] = await chat(TEA)
        await _undo_line(chat.client, saved)

    class Calls:
        async def chat(self, system, user, history=None, **kwargs):
            self.done = not getattr(self, "done", True)
            return _LLMResp(content="Done.") if self.done else _LLMResp(content="", tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": name, "arguments": args}}])
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda calls=Calls(): calls)
    said = datetime.utcnow() - timedelta(minutes=5 if sent == "before" else 0)
    events = []
    await arslan.handle_user_message(OTHER, "Remember that I rent an allotment", events.append, said_at=said, came_in=TYPED)
    await settle_after_turn()
    async with chat.client.db_maker() as db:
        rows = (await db.execute(select(MemoryRevision.content, MemoryEntry.status).join(
            MemoryEntry, MemoryEntry.current_revision_id == MemoryRevision.id).where(
            MemoryEntry.status != "deleted"))).all()
    waits = "proposed" if sent == "before" else "active"
    assert ("I rent an allotment", waits) in [tuple(row) for row in rows]
    assert {row.status for row in rows} == {waits}


async def test_the_deleted_text_itself_is_saved_when_asked_for_again(chat):
    maker = chat.client.db_maker
    [saved] = await chat(TEA)

    async def ask() -> bool:
        message = await memory.add_message(CID, "user", f"Remember that {TEA}", said_at=datetime.utcnow(), came_in=TYPED)
        return await _saves(message)

    async def _saves(message) -> bool:
        try:
            async with repository() as repo:
                await repo.create(MemoryWrite(content=saved["content"], scope=MemoryScope(kind="global")), _asked(message))
            return True
        except MemoryError as exc:
            assert exc.code == "memory_previously_deleted"
            return False
    await _undo_line(chat.client, saved)
    assert await ask()
    assert await _live(maker) == [saved["content"]]
    early = await memory.add_message("c-other", "user", f"Remember that {TEA}", said_at=datetime.utcnow(), came_in=TYPED)
    async with maker() as db:
        entry = await db.scalar(select(MemoryEntry).where(MemoryEntry.status != "deleted"))
    await _undo_line(chat.client, {"entry_id": entry.id, "version": entry.version})
    assert not await _saves(early)                              # deleted again: the newest delete counts
    assert await ask()


@pytest.mark.parametrize("name,args", [
    ("remember", {"kind": "fact", "action": "append", "content": "Rents an allotment on the hill"}),
    ("memory_note", {"action": "add", "set": "about_you", "text": "Rents an allotment on the hill"})])
@pytest.mark.parametrize("ask", ["Remember that I rent an allotment on the hill", "Could you keep my allotment in mind"])
async def test_what_the_tool_answers_is_true(chat, monkeypatch, name, args, ask):
    """It used to say it couldn't, and then the line under the reply said "Remembered"."""
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    seen = []

    class Calls:
        async def chat(self, system, user, history=None, **kwargs):
            seen.append(json.dumps([*(history or []), user], default=str))
            return _LLMResp(content="Done.") if len(seen) > 1 else _LLMResp(content="", tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": name, "arguments": args}}])
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda calls=Calls(): calls)
    await chat(ask)
    kept = "Rents an allotment on the hill" in await _live(chat.client.db_maker)
    if ask.startswith("Remember"):
        assert kept and "memory_source_deleted" not in seen[-1]
    else:                                                       # not a plain request: noticed after the reply instead
        assert not kept and "This call stored nothing" in seen[-1]


# -- sent before the delete, stored after it ------------------------------------------------------------------------

@pytest.mark.parametrize("said,marked", [(NOW - timedelta(microseconds=1), True), (NOW, True),
                                         (NOW + timedelta(microseconds=1), False), (None, True)],
                         ids=["before", "same-instant", "after", "not-known"])
@pytest.mark.parametrize("cid", [CID, "c-x"], ids=["the note's conversation", "another"])
async def test_a_message_goes_by_when_it_was_sent(execution_db, said, marked, cid):
    await _suppress(execution_db, "conversation_id", CID)
    message = await memory.add_message(cid, "user", "I rent an allotment", said_at=said, came_in=TYPED)
    assert await _stores(MemoryActor(origin="extractor", conversation_id=cid, source_message_id=message)) is not marked
    async with execution_db() as db:
        assert (await db.scalars(select(MemorySuppression.source_id).where(
            MemorySuppression.source_kind == "sent_before"))).all() == ([str(message)] if marked else [])
    if cid == CID:                                              # asked for there, it goes by the same time
        assert await _stores(_asked(message)) is not marked


async def test_one_that_was_undone_still_counts_as_sent_before(chat):
    [saved] = await chat(TEA)
    sent = datetime.utcnow()
    await _undo_line(chat.client, saved)
    await arslan.handle_user_message(CID, LATER, lambda _event: None, said_at=sent)
    await settle_after_turn()
    await _undo_the_last_turn(chat.client)
    assert await chat(LATER) == []
    assert await _live(chat.client.db_maker) == []


def test_when_a_frame_says_it_was_sent():
    early = datetime.now(timezone.utc) - timedelta(hours=3)
    naive = early.replace(tzinfo=None)

    def near_now(value):
        return abs(value - datetime.utcnow()) < timedelta(seconds=5)
    for source in ({}, {"source": "phone"}):
        assert presence.said_at({**source, "sent_at": early.isoformat()}) == naive
        assert near_now(presence.said_at({**source, "sent_at": (early + timedelta(days=1)).isoformat()}))   # a fast clock
    assert near_now(presence.said_at({})) and near_now(presence.said_at({"sent_at": "yesterday"}))
    for odd in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):          # no such moment in UTC
        assert near_now(presence.said_at({"sent_at": odd})) and presence.said_at({"source": "phone", "sent_at": odd}) is None
    assert presence.said_at({"source": "phone"}) is None and presence.said_at({"source": "phone", "sent_at": "x"}) is None


@pytest.mark.parametrize("ago,marked", [(timedelta(0), False), (timedelta(hours=3), True), (None, True)],
                         ids=["now", "hours ago", "not known"])
async def test_the_goal_of_a_task_from_the_phone_goes_by_when_it_was_sent(client, monkeypatch, ago, marked):
    async def no_job(*args, **kwargs):
        return SimpleNamespace(job_id="j-1")
    monkeypatch.setattr(background_jobs, "start", no_job)
    await _delete_a_note()
    sent = {} if ago is None else {"sent_at": (datetime.now(timezone.utc) - ago).isoformat().replace("+00:00", "Z")}
    got = await client.post("/api/v1/phone/tasks", json={"goal": "Water my allotment", **sent})
    assert got.status_code == 200, got.text
    async with client.db_maker() as db:
        assert bool(await db.scalar(select(func.count()).where(MemorySuppression.source_kind == "sent_before"))) is marked


@pytest.fixture
def window(tmp_path, monkeypatch, portal):
    return build_ws_client(portal, tmp_path, monkeypatch, db_name="sent-before.db")


class _Slow:
    """Answers "ok"; "SLOW" only once released; "TOOL" calls a tool that ends once released."""

    def __init__(self):
        self.busy, self.release, self.called = threading.Event(), threading.Event(), False

    async def _held(self):
        self.busy.set()
        while not self.release.is_set():
            await asyncio.sleep(0.01)

    async def chat(self, system, user, history=None, **kwargs):
        if "TOOL" in str(user) and not self.called:
            self.called = True
            return LLMResponse(content="", usage={}, tool_calls=[
                {"id": "c1", "type": "function", "function": {"name": "fixture_wait", "arguments": {}}}])
        if "SLOW" in str(user):
            await self._held()
        return LLMResponse(content="ok", tool_calls=[], usage={})

    async def execute(self, _args):
        await self._held()
        return {"ok": True, "text": "waited"}


def _until(ws, *types):
    for _ in range(80):
        frame = ws.receive_json()
        if frame.get("type") in types:
            return frame
    raise AssertionError(types)


@pytest.mark.parametrize("how", ["queued", "read mid-turn", "from the phone", "the phone says no time"])
def test_sent_before_the_delete_and_stored_after_it(window, monkeypatch, how):
    """Over the socket: typed while an answer is written, while a tool runs, or hours ago on a phone with no
    connection; then the note is undone."""
    model, seen = _Slow(), []

    class Notices:
        async def chat(self, system, user, **kwargs):
            found = [texts[min(seen.count(word), len(texts) - 1)] for word, texts in NOTICES.items() if word in user]
            seen.extend(word for word in NOTICES if word in user)
            return LLMResponse(usage={}, tool_calls=[], content=json.dumps(
                {"new_facts": [{"content": text, "sensitive": False} for text in found], "practices": []}))

    async def adapter():
        return Notices()

    async def tools():
        return [{"key": "fixture_wait", "description": "Waits for the test."}]
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(arslan, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop.EXECUTORS, "fixture_wait", model)
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)

    def undo(saved):
        got = window.delete(f"/api/v1/memory/entries/{saved['entry_id']}?expected_version={saved['version']}")
        assert got.status_code == 200, got.text

    def say(ws, text, **more):
        ws.send_json({"type": "user_message", "content": text, **({} if "source" in more else {"came_in": "typed"}),
                      **more})

    def settled():
        end = time.monotonic() + 10
        while arslan._AFTER_TURN and time.monotonic() < end:
            time.sleep(0.02)
        assert not arslan._AFTER_TURN
    with window.websocket_connect(f"/ws/arslan/{CID}") as ws:
        ws.receive_json()
        say(ws, TEA)
        saved = _until(ws, "fact_saved")
        if how in ("queued", "read mid-turn"):
            say(ws, "SLOW" if how == "queued" else "TOOL")
            assert model.busy.wait(30)
            say(ws, LATER)
            _until(ws, "queued")
            undo(saved)
            model.release.set()
            _until(ws, "stream_end")
        else:
            undo(saved)
            sent = {"sent_at": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()}
            say(ws, LATER, source="phone", **(sent if how == "from the phone" else {}))
        if how != "read mid-turn":
            _until(ws, "stream_end")
        settled()
        say(ws, "I rent an allotment")                          # and what is said after it is learned
        assert _until(ws, "fact_saved")["content"] == "Rents an allotment"
        settled()
    assert window.portal.call(_live, window.db_maker) == ["Rents an allotment"]
