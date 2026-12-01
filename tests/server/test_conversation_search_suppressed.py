"""v0.1.66 privacy fix B: conversation_search skips a deleted memory's source messages.

Deleting a memory suppresses its sources (memory_suppressions): a conversation's own history no longer feeds them to a
model (memory_history.eligible_messages). conversation_search did not check, so any other conversation could read the
source message word for word after the memory was deleted. The sidebar's own search still shows the user their chats.
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.models import ArslanMessage, MemorySuppression
from server.services import conversation_search
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository

NOW = datetime.utcnow()


@pytest.fixture
async def chats(execution_db):
    from server.db.migrations.versions._0059_messages_fts import upgrade_sync
    async with execution_db() as db:
        db.add_all([
            ArslanMessage(conversation_id="c-src", role="user", content="My blood pressure pills are at 8am",
                          timestamp=NOW - timedelta(days=3)),
            ArslanMessage(conversation_id="c-src", role="arslan", content="Noted: pills at 8am.",
                          timestamp=NOW - timedelta(days=3)),
            ArslanMessage(conversation_id="c-other", role="user", content="The pills for the cat are at 9am",
                          timestamp=NOW - timedelta(days=2)),
        ])
        await db.commit()
    async with execution_db.kw["bind"].begin() as conn:
        await conn.run_sync(upgrade_sync)
    return execution_db


async def _suppress(db, kind, source_id, cutoff=NOW):
    async with db() as session:
        session.add(MemorySuppression(source_kind=kind, source_id=str(source_id), entry_id="gone", cutoff_at=cutoff))
        await session.commit()


async def _message(db, conversation, role="user"):
    async with db() as session:
        return (await session.scalars(select(ArslanMessage.id).where(
            ArslanMessage.conversation_id == conversation, ArslanMessage.role == role))).one()


async def test_a_suppressed_message_is_not_found(chats):
    await _suppress(chats, "message_id", await _message(chats, "c-src"))
    found = await conversation_search.search("pills")
    assert [r["conversation_id"] for r in found if r["who"] == "you"] == ["c-other"]
    assert not any("blood pressure" in r["snippet"] for r in found)


async def test_a_suppressed_conversation_hides_what_it_said_before_the_deletion_only(chats):
    await _suppress(chats, "conversation_id", "c-src", cutoff=NOW - timedelta(days=1))
    async with chats() as session:
        session.add(ArslanMessage(conversation_id="c-src", role="user", content="New pills schedule after the deletion",
                                  timestamp=NOW))
        await session.commit()
    found = await conversation_search.search("pills")
    texts = [r["snippet"] for r in found if r["conversation_id"] == "c-src"]
    assert texts == ["New pills schedule after the deletion"]
    # Nor is the conversation named by its suppressed first message.
    assert all("blood pressure" not in r["conversation"] for r in found)


async def test_the_sidebar_still_shows_the_user_their_own_chat(chats):
    await _suppress(chats, "message_id", await _message(chats, "c-src"))
    found = await conversation_search.search("pills", for_model=False)
    assert any("blood pressure" in r["snippet"] for r in found)


async def test_deleting_the_memory_keeps_its_source_out_of_another_conversations_search(chats):
    async with chats.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)
    source = await _message(chats, "c-src")
    async with repository() as repo:
        entry = await repo.create(MemoryWrite(content="Takes blood pressure pills at 8am", scope=MemoryScope(kind="global")),
                                  MemoryActor(origin="extractor", conversation_id="c-src", source_message_id=source))
        await repo.delete_entry(entry["id"], entry["version"], MemoryActor(origin="user"))
    found = await conversation_search.search("blood pressure", exclude_conversation="c-other")
    assert found == []
