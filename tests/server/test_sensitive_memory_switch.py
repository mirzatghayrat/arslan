"""v0.1.67 (the user, 2026-12-16): one switch in Settings › Memory for sensitive entries, in place of the tick each
conversation had. Off at first; it covers cloud models; an entry kept on this Mac only still never leaves it."""
from dataclasses import replace

import pytest

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.companion_models import ConversationContext
from server.db.models import Setting
from server.services import llm_factory, memory_stats, personal_context as pc, settings_service, sub_sessions, task_context
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import repository
from server.services.memory_restore import mark_restored_sync

KEY, REMEMBER = "sensitive_memory_in_conversations", "memory_in_conversations"
PHONE = "phone-0b0f2a1e-6c1d-4a57-8f3a-2f0e7a0c9d11"


@pytest.fixture
async def store(execution_db, monkeypatch):
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)

    async def cloud(db):
        return False
    monkeypatch.setattr(llm_factory, "memory_models_are_local", cloud)
    return execution_db


async def _set(db, **settings):
    async with db() as session:
        for key, value in settings.items():
            await session.merge(Setting(key=key, value=value))
        await session.commit()


async def _row(db, cid, **values):
    async with db() as session:
        session.add(ConversationContext(id=cid, **values))
        await session.commit()


async def _allowed(cid="c1"):
    return (await task_context.load(cid, user_message="hi")).allow_sensitive


async def _entry(content, use="cloud_allowed", sensitivity="sensitive"):
    async with repository() as repo:
        return await repo.create(MemoryWrite(content=content, scope=MemoryScope(kind="global"), sensitivity=sensitivity,
                                             sensitive_acknowledged=True, use_policy=use), MemoryActor(origin="user"))


async def test_it_is_off_until_turned_on_and_only_a_true_turns_it_on(store):
    assert await _allowed() is False
    for value, on in (("false", False), ("1", False), ("", False), ("true", True)):
        await _set(store, **{KEY: value})
        assert await _allowed() is on, value


async def test_it_needs_remember_me(store):
    await _set(store, **{KEY: "true", REMEMBER: "false"})
    assert await _allowed() is False


async def test_what_an_old_row_says_decides_nothing(store):
    await _row(store, "ticked", kind="chat", allow_sensitive=True, cloud_memory_allowed=True)
    assert await _allowed("ticked") is False
    await _set(store, **{KEY: "true"})
    await _row(store, "unticked", kind="chat")
    assert await _allowed("unticked") is True


async def test_a_phones_quick_question_and_what_it_starts_never_get_them(store):
    await _set(store, **{KEY: "true"})
    assert await _allowed(PHONE) is False                                     # no row stored
    await _row(store, "quick-1", kind="quick")
    assert await _allowed("quick-1") is False
    async with store() as session:
        child = (await sub_sessions.create_child(session, "quick-1", "sub-1")).id
        await session.commit()
    assert await _allowed(child) is False


async def test_a_sub_session_reads_the_same_switch_and_a_broken_chain_shows_no_memory(store):
    await _set(store, **{KEY: "true"})
    await _row(store, "root", kind="chat")
    async with store() as session:
        child = (await sub_sessions.create_child(session, "root", "sub-1")).id
        await session.commit()
    assert await _allowed(child) is True
    await _row(store, "stray", kind="sub", parent_id="gone")
    assert pc.may_show_memory(await task_context.load("stray", user_message="hi")) is False


@pytest.mark.parametrize("row", [{"temporary": True}, {"no_memory": True}], ids=["temporary", "no-memory"])
async def test_a_stricter_conversation_still_shows_none(store, row):
    await _set(store, **{KEY: "true"})
    await _entry("Headings in blue")
    await _row(store, "strict", kind="chat", **row)
    ctx = await task_context.load("strict", user_message="headings")
    assert (await pc.assemble("headings", context=ctx)).text == ""


async def test_a_cloud_model_gets_the_sensitive_entries_but_never_one_kept_on_this_mac(store):
    await _entry("Headings in blue")
    await _entry("Headings about pills", use="local_only")
    off = await task_context.load("c1", user_message="headings")
    assert "blue" not in (await pc.assemble("headings", context=off)).text
    await _set(store, **{KEY: "true"})
    on = await task_context.load("c1", user_message="headings")
    text = (await pc.assemble("headings", context=on)).text
    assert "blue" in text and "pills" not in text


async def test_a_specialist_in_the_turn_never_gets_them(store):
    await _set(store, **{KEY: "true"})
    assert pc.worker_context(await task_context.load("c1", user_message="hi"), "1").allow_sensitive is False


@pytest.mark.parametrize("off", [{KEY: "false"}, {REMEMBER: "false"}], ids=["sensitive-off", "remember-off"])
async def test_turned_off_while_a_job_runs_what_it_holds_is_no_longer_good(store, off):
    """The check before each model request (`task_service.check_memory`), with the scope the turn began with."""
    await _set(store, **{KEY: "true"})
    secret, plain = await _entry("Headings in blue"), await _entry("Headings in bold", sensitivity="normal")
    scope = pc.MemoryReadScope.from_context(await task_context.load("c1", user_message="headings"))

    def held(entry):
        return ((scope, ((entry["id"], entry["version"]),)),)
    assert await pc.dependencies_current(held(secret)) and await pc.dependencies_current(held(plain))
    await _set(store, **off)
    assert not await pc.dependencies_current(held(secret))
    assert await pc.dependencies_current(held(plain))


async def test_turned_on_while_a_turn_runs_it_gains_nothing(store):
    secret = await _entry("Headings in blue")
    scope = pc.MemoryReadScope.from_context(await task_context.load("c1", user_message="headings"))
    await _set(store, **{KEY: "true"})
    assert not await pc.dependencies_current(((scope, ((secret["id"], secret["version"]),)),))


async def test_the_after_turn_job_takes_the_stricter_of_then_and_now(store):
    from server.orchestrator import arslan
    await _set(store, **{KEY: "true"})
    turn = await task_context.load("c1", user_message="hi")
    assert (await arslan._job_context("c1", "hi", turn)).allow_sensitive is True
    assert (await arslan._job_context("c1", "hi", replace(turn, allow_sensitive=False))).allow_sensitive is False
    await _set(store, **{KEY: "false"})
    assert (await arslan._job_context("c1", "hi", turn)).allow_sensitive is False


async def test_restoring_a_backup_turns_it_off_and_leaves_remember_me(store):
    await _set(store, **{KEY: "true", REMEMBER: "true"})
    async with store.kw["bind"].begin() as connection:
        await connection.run_sync(mark_restored_sync)
    async with store() as session:
        assert await settings_service.sensitive_memory_in_conversations(session) is False
        assert await settings_service.memory_in_conversations(session) is True


async def test_the_memory_page_says_what_is_so(store):
    async with store() as session:
        assert (await memory_stats.stats(session))["sensitive_in_conversations"] is False
    await _set(store, **{KEY: "true"})
    async with store() as session:
        assert (await memory_stats.stats(session))["sensitive_in_conversations"] is True
    await _set(store, **{REMEMBER: "false"})
    async with store() as session:
        assert (await memory_stats.stats(session))["sensitive_in_conversations"] is False
