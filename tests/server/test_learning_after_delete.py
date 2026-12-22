"""A Delete, or the chat line's Undo, stops what was said up to then from teaching again, not the conversation.

`memory_suppressions` keeps the sources of a deleted entry with a cutoff. The history a model reads already went by the
cutoff (`memory_history.suppressed_message`); the store refused the conversation for ever, so nothing the user said
later in it was noticed, and nothing said so. The model here is a stand-in that notices whatever the prompt it is given
still holds, in other words than the user's: what comes back came from what it was shown."""
import asyncio
import json
import logging
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite
from arslan.models import LLMResponse
from server.db.models import ArslanMessage, MemoryEntry, MemoryRevision, MemorySuppression
from server.orchestrator import arslan, memory, tool_loop
from server.services import turn_facts
from server.services.memory_repository import repository
from server.services.memory_restore import mark_restored_sync
from tests.server.test_arslan_loop import _LLMResp, _NativeAdapter, settle_after_turn

CID = "c-long"
TEA, TEA_AGAIN = "I drink oolong every morning", "Oolong is the user's breakfast drink"
#: what the user's words hold -> what the stand-in notices, first and when it reads the same words again
NOTICES = {"oolong": ["Drinks oolong every morning", TEA_AGAIN], "allotment": ["Rents an allotment"],
           "cello": ["Plays the cello"]}


@pytest.fixture
async def chat(client, monkeypatch):
    """`await chat("…")`: one real turn in CID with its post-turn job; the lines the window got after it."""
    prompts, during = [], []

    class Notices:
        async def chat(self, system, user, **kwargs):
            prompts.append(user)
            found = [texts[min(sum(word in p for p in prompts[:-1]), len(texts) - 1)]
                     for word, texts in NOTICES.items() if word in user]
            if during:
                await during.pop()()
            return LLMResponse(usage={}, tool_calls=[], content=json.dumps(
                {"new_facts": [{"content": text, "sensitive": False} for text in found], "practices": []}))

    async def adapter():
        return Notices()
    monkeypatch.setattr(turn_facts, "_get_adapter", adapter)
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: _NativeAdapter([_LLMResp(content="Noted: oolong.")]))

    async def turn(text, *, settle=True):
        events = []
        await arslan.handle_user_message(CID, text, events.append)
        if settle:
            await settle_after_turn()
        return [event for event in events if event["type"] in ("fact_saved", "memory_proposed")]
    turn.prompts, turn.during, turn.client = prompts, during, client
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
    assert not any("I rent an allotment" in prompt for prompt in chat.prompts)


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


async def test_nor_when_its_turn_was_undone_after_the_delete(chat):
    """The first message is gone from the history then, so nothing is left to tell the second by."""
    await chat("I play the cello")
    [saved] = await chat(TEA)
    await _undo_line(chat.client, saved)
    await _undo_the_last_turn(chat.client)
    assert await chat(TEA) == []
    assert await _live(chat.client.db_maker) == ["Plays the cello"]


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
    message = await memory.add_message(cid, "user", "a message")
    async with maker() as db:
        await db.execute(update(ArslanMessage).where(ArslanMessage.id == message).values(timestamp=at))
        await db.commit()
    return message


async def _suppress(maker, kind, source_id):
    async with maker() as db:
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


@pytest.mark.parametrize("kind", ["conversation_id", "task_id"])
@pytest.mark.parametrize("at,teaches", [(NOW - timedelta(microseconds=1), False), (NOW, False),
                                        (NOW + timedelta(microseconds=1), True), (None, False)],
                         ids=["before", "same-instant", "after", "no-time"])
async def test_a_conversation_or_task_is_refused_up_to_the_cutoff(execution_db, kind, at, teaches):
    message = await _message(execution_db, at)
    await _suppress(execution_db, kind, {"conversation_id": CID, "task_id": "t-1"}[kind])
    actor = MemoryActor(origin="extractor", conversation_id=CID, task_id="t-1", source_message_id=message)
    assert await _stores(actor) is teaches


async def test_the_newest_delete_counts(execution_db):
    message = await _message(execution_db, NOW + timedelta(minutes=1))
    await _suppress(execution_db, "conversation_id", CID)
    async with execution_db() as db:
        db.add(MemorySuppression(source_kind="conversation_id", source_id=CID, entry_id="gone-later",
                                 cutoff_at=NOW + timedelta(minutes=2)))
        await db.commit()
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=message))


@pytest.mark.parametrize("kind", ["message_id", "run_id"])
async def test_the_deleted_entrys_own_message_and_run_never_teach_again(execution_db, kind):
    message = await _message(execution_db, NOW + timedelta(minutes=1))
    await _suppress(execution_db, kind, {"message_id": message, "run_id": 7}[kind])
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=message,
                                         source_run_id=7))


async def test_only_the_deleted_entrys_own_message_has_to_be_there(execution_db):
    """Another entry, deleted in a conversation that is gone, closes nothing here."""
    source, after = await _message(execution_db, NOW), await _message(execution_db, NOW + timedelta(minutes=1))
    async with execution_db() as db:
        db.add_all([MemorySuppression(source_kind=kind, source_id=str(source_id), entry_id=entry, cutoff_at=NOW)
                    for entry, kind, source_id in (("here", "message_id", source), ("here", "conversation_id", CID),
                                                   ("elsewhere", "message_id", 999), ("elsewhere", "conversation_id", "c-x"))])
        await db.commit()
    assert await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=after))


async def test_a_write_that_names_no_message_stays_refused(execution_db):
    """A job, or a message that is gone: nothing says it came after the delete."""
    await _suppress(execution_db, "conversation_id", CID)
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID))
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=999))


async def test_arslans_own_writes_stay_refused_there(execution_db):
    """What the model writes during a turn comes from all it read, not from the latest message."""
    message = await _message(execution_db, NOW + timedelta(minutes=1))
    await _suppress(execution_db, "conversation_id", CID)
    assert not await _stores(MemoryActor(origin="host", conversation_id=CID, source_message_id=message,
                                         user_present=True, conversation_clean=True))


async def test_a_restored_backups_messages_never_teach_and_new_ones_do(execution_db):
    before = await memory.add_message(CID, "user", TEA)
    async with execution_db.kw["bind"].begin() as connection:
        await connection.run_sync(mark_restored_sync)
    after = await memory.add_message(CID, "user", "I rent an allotment")
    assert not await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=before))
    assert await _stores(MemoryActor(origin="extractor", conversation_id=CID, source_message_id=after))
