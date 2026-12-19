"""v0.1.67 (the user, 2026-12-16): one switch in Settings › Memory for sensitive entries, in place of the tick each
conversation had. Off at first; it covers cloud models; an entry kept on this Mac only still never leaves it."""
import asyncio
import json
from dataclasses import replace

import pytest

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from sqlalchemy import select, update

from server.db.companion_models import ContextReceiptRecord, ConversationContext
from server.db.models import ArslanMessage, CompanionTask, MemoryEntry, Setting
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


# ── the checks at the edges of a turn (max review of #1372) ─────────────────────────────────────────────────────────

async def _ask(monkeypatch, cid, text, sent, replies, meanwhile=None):
    """One turn against a stand-in Claude; `meanwhile` runs inside its page reads. Returns its pause reasons."""
    from server.orchestrator import arslan
    from server.registry import executors
    from tests.server.test_keep_tool_context import PAGE, _claude

    class Page:
        async def execute(self, args):
            if meanwhile is not None:
                await meanwhile()
            return {"ok": True, "url": args["url"], "text": PAGE}
    _claude(monkeypatch, sent, replies)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", Page())
    events = []
    try:
        await arslan.handle_user_message(cid, text, events.append)
    except Exception as exc:  # noqa: BLE001 - the way a turn ends is what is asserted
        events.append({"type": "task_state", "pause_reason": str(exc)})
    return {e["pause_reason"] for e in events if e.get("type") == "task_state" and e.get("pause_reason")}


@pytest.mark.parametrize("change", ["switched off", "deleted", "kept on this Mac", "nothing"])
async def test_an_earlier_turn_sent_again_is_checked_before_each_request_too(store, monkeypatch, change):
    """Turn 1's block showed the entry; turn 2 sends turn 1 again as it was, and its own block doesn't show it. A change
    while turn 2 runs stops its next request; before, turn 1's entries were judged only when turn 2 opened."""
    from tests.server.test_keep_tool_context import _end, _use
    await _set(store, **{KEY: "true"})
    secret = await _entry("The first ferry: takes metformin before it")
    sent = []
    await _ask(monkeypatch, "c1", "when is the first ferry?", sent, [_use("t1", "https://ferry.test/a"), _end("07:40")])
    first = len(sent)

    async def meanwhile():
        if change == "switched off":
            await _set(store, **{KEY: "false"})
        elif change == "deleted":
            async with repository() as repo:
                await repo.delete_entry(secret["id"], secret["version"], MemoryActor(origin="user"))
        elif change == "kept on this Mac":
            async with store() as session:
                await session.execute(update(MemoryEntry).where(MemoryEntry.id == secret["id"]).values(
                    use_policy="local_only"))
                await session.commit()
    stopped = await _ask(monkeypatch, "c1", "tell me about marble quarries", sent,
                         [_use("t2", "https://ferry.test/b"), _end("Grey ones.")], meanwhile)
    held = ["metformin" in json.dumps(request) for request in sent[first:]]
    if change == "nothing":
        assert held == [True, True] and stopped == set()            # CONTROL: the earlier turn does carry it
    else:
        assert held == [True] and "task_memory_changed" in stopped


@pytest.mark.parametrize("then, now, given", [("false", "true", False), ("true", "false", False), ("true", "true", True)])
async def test_a_goal_starts_and_resumes_with_the_stricter_of_then_and_now(store, monkeypatch, tmp_path, then, now, given):
    """`then`: the switch when the goal was set; `now`: when it starts. The first start took only `now`."""
    from server.orchestrator import tool_loop
    from server.services import background_jobs, runtime_messages, task_service, task_validation
    from tests.server import test_l7_goal_start as goals
    background_jobs._reset_for_tests()

    async def english():
        return "en"

    async def disk(started_at):
        return {"roots": [tmp_path.resolve()], "workspace": tmp_path.resolve(), "since": None}
    monkeypatch.setattr(runtime_messages, "selected_locale", english)
    monkeypatch.setattr(task_validation, "_disk_context", disk)
    (tmp_path / "notes.md").write_text("INV-07")
    model = goals.Model({"criteria": [goals.DRAFT["criteria"][0]]})
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: model)
    try:
        await _entry("The first ferry: takes metformin before it")
        await _set(store, **{KEY: then})
        await goals._say("/goal Write notes.md about the first ferry")
        row = await goals._row(store)
        assert row.privacy["allow_sensitive"] is (then == "true")
        drafted = len(model.requests)
        await _set(store, **{KEY: now})
        await goals._say("/goal start")
        await asyncio.wait_for(background_jobs.goal_job(row.id).task, 20)
        ran = model.requests[drafted:]
        assert ran and any("metformin" in str(request["user"]) for request in ran) is given
        async with repository_of_tasks() as repo:
            await repo._advance(await repo.get(row.id), "state_changed", changes={
                "phase": "waiting_user", "pause_reason": "goal_stopped"})
        ctx = await task_context.load(goals.CID, user_message="first ferry")
        _value, _progress, resumed, _driver = await task_service.prepare_resume(
            row.id, (await goals._row(store)).version, goals.CID, ctx, goal=True, driver={"kind": "background", "goal": True})
        assert resumed.allow_sensitive is given
    finally:
        background_jobs._reset_for_tests()


def repository_of_tasks():
    from server.services.task_repository import repository as tasks
    return tasks()


@pytest.mark.parametrize("then", ["true", "false"])
async def test_a_turns_task_stores_what_it_had(store, monkeypatch, then):
    """What a resumed task is held to (`task_service._within`) is what its row says it had."""
    from server.services import task_service
    from tests.server.test_keep_tool_context import _end
    await _set(store, **{KEY: then})
    await _ask(monkeypatch, "c1", "hello", [], [_end("Hi.")])
    async with store() as session:
        row = (await session.scalars(select(CompanionTask).where(CompanionTask.conversation_id == "c1"))).one()
    assert row.privacy["allow_sensitive"] is (then == "true")
    everything = replace(await task_context.load("c1", user_message="hi"), allow_sensitive=True, cloud_memory_default=True,
                         cloud_memory_allowed=True, no_learning=False)
    held = task_service._within(everything, row.privacy)
    assert held.allow_sensitive is (then == "true") and held.cloud_memory_default is True
    nothing = task_service._within(everything, {})                          # an old task's row: no key is no
    assert (nothing.allow_sensitive, nothing.cloud_memory_default, nothing.cloud_memory_allowed,
            nothing.no_learning) == (False, False, False, True)


@pytest.mark.parametrize("local", [False, True], ids=["cloud", "local"])
async def test_a_reply_that_used_an_entry_kept_on_this_mac_isnt_found_for_a_cloud_model(store, monkeypatch, local):
    """A conversation that used one never goes on with a cloud model (`conversation_local_history`); another one could
    still read its replies word for word, through conversation_search and by name in progress_report."""
    from server.services import conversation_search, progress

    async def locality(db):
        return local
    monkeypatch.setattr(llm_factory, "memory_models_are_local", locality)
    async with store() as session:                                          # neither conversation has a settings row
        for cid, used in (("private", True), ("plain", False)):
            session.add(ArslanMessage(conversation_id=cid, role="arslan", content=f"Pack your metformin ({cid})."))
            session.add(ContextReceiptRecord(id=f"receipt-{cid}", conversation_id=cid, task_id="t", run_id="r", receipt={
                "memory_mode": "normal", "cloud_use": "not_sent" if used else "sent", "local_only_used": used,
                "used": [{"kind": "memory", "id": "m", "revision": 1}]}))
        await session.commit()
    expected = {"private", "plain"} if local else {"plain"}
    with pc.bind(await task_context.load("another", user_message="which medicine?")):
        assert {r["conversation_id"] for r in await conversation_search.search("metformin")} == expected
        async with store() as session:
            assert await progress.private(session, {"private", "plain"}) == {"private", "plain"} - expected
        assert {r["conversation_id"] for r in await conversation_search.search("metformin", for_model=False)} == {
            "private", "plain"}                                              # the sidebar's own search shows the user all


@pytest.mark.parametrize("now", ["true", "false"])
async def test_a_memory_tools_answer_after_the_switch_goes_off_has_none(store, now):
    """A turn that began with the switch on: memory_note lists a set and recall hands entries back, and only the block's
    own were checked before the next request (cloud audit of #1372). Each tool call reads the switch again."""
    from server.orchestrator.tool_caller import ToolCaller
    from server.services import memory_tools_v2
    await _set(store, **{KEY: "true"})
    async with repository() as repo:
        await repo.create(MemoryWrite(content="Takes metformin at eight", core="about_you", kind="preference",
                                      scope=MemoryScope(kind="global"), sensitivity="sensitive",
                                      sensitive_acknowledged=True, use_policy="cloud_allowed"), MemoryActor(origin="user"))
    ctx = await task_context.load("c1", user_message="hello")
    assert ctx.allow_sensitive is True
    await _set(store, **{KEY: now})
    caller = ToolCaller("host", None, "c1")
    with pc.bind(ctx):
        listed = await memory_tools_v2.note({"action": "remove", "set": "about_you", "id": "no-such-entry"}, caller)
        recalled = await memory_tools_v2.recall({"query": "metformin"}, caller)
    assert listed["code"] == "memory_note_not_in_set"
    assert ("metformin" in str(listed)) is ("metformin" in str(recalled)) is (now == "true")


# ── #1381: what the round-2 review of #1372 left ────────────────────────────────────────────────────────────────────

async def _list_about_you(store, monkeypatch, use_policy):
    """A local model's `memory_note` answer lists the set word for word: its receipt, as stored."""
    from server.orchestrator.tool_caller import ToolCaller
    from server.services import memory_tools_v2

    async def local(db):
        return True
    monkeypatch.setattr(llm_factory, "memory_models_are_local", local)
    async with repository() as repo:
        await repo.create(MemoryWrite(content="Lives near the station", core="about_you", kind="preference",
                                      scope=MemoryScope(kind="global"), use_policy=use_policy), MemoryActor(origin="user"))
    async with store() as session:
        session.add(ArslanMessage(conversation_id="c1", role="arslan", content="You live near the station."))
        await session.commit()
    with pc.bind(await task_context.load("c1", user_message="hello")):
        listed = await memory_tools_v2.note({"action": "remove", "set": "about_you", "id": "no-such-entry"},
                                            ToolCaller("host", None, "c1"))
    assert "near the station" in str(listed)
    async with store() as session:
        return (await session.scalars(select(ContextReceiptRecord))).one().receipt


@pytest.mark.parametrize("use_policy", ["local_only", "cloud_allowed"])
async def test_a_listed_entry_kept_on_this_mac_keeps_its_conversation_from_a_cloud_model(store, monkeypatch, use_policy):
    """The block may leave such an entry out (the set is over its room) while memory_note lists it: the receipt said
    nothing of it, so a cloud model went on with the conversation, or found the reply from another one."""
    from server.services import conversation_search
    private = use_policy == "local_only"
    assert (await _list_about_you(store, monkeypatch, use_policy))["local_only_used"] is private

    async def cloud(db):
        return False
    monkeypatch.setattr(llm_factory, "memory_models_are_local", cloud)
    with pc.bind(await task_context.load("another", user_message="where do I live?")):
        assert len(await conversation_search.search("near the station")) == (0 if private else 1)
    if private:
        with pytest.raises(Exception, match="conversation_local_history"):
            await task_context.load("c1", user_message="and where is it?")
    else:
        assert (await task_context.load("c1", user_message="and where is it?")).model_is_local is False


async def test_an_old_receipt_is_judged_by_what_it_has_and_no_context_is_a_cloud_model(store):
    """Receipts from before `local_only_used`: one that used memory and sent nothing counts as private. With no turn
    bound, nothing says the model is local."""
    from server.services import conversation_search
    used = [{"kind": "memory", "id": "m", "revision": 1}]
    async with store() as session:
        for cid, receipt in (("old-private", {"cloud_use": "not_sent", "used": used}),
                             ("old-sent", {"cloud_use": "approved", "used": used}),
                             ("old-nothing", {"cloud_use": "not_sent", "used": []})):
            session.add(ArslanMessage(conversation_id=cid, role="arslan", content="Near the station."))
            session.add(ContextReceiptRecord(id=cid, conversation_id=cid, task_id="t", run_id="r", receipt=receipt))
        await session.commit()
    assert pc.current() is None
    found = {r["conversation_id"] for r in await conversation_search.search("near the station")}
    assert found == {"old-sent", "old-nothing"}


async def test_a_search_reads_the_receipts_once_not_for_every_message_it_finds(store):
    """Asked per message, one conversation of 3,000 turns took seconds. Read from the query's plan, not from a clock."""
    from sqlalchemy import event
    from server.services import conversation_search
    engine, ran = store.kw["bind"].sync_engine, []

    def keep(conn, cursor, statement, parameters, context, executemany):
        if "context_receipts" in statement:
            ran.append((statement, parameters))
    event.listen(engine, "before_cursor_execute", keep)
    try:
        await conversation_search.search("near the station")
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    (statement, parameters), = ran
    async with store.kw["bind"].connect() as db:
        rows = (await db.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)).all()
    plan = {row[0]: (row[1], row[3]) for row in rows}
    inside = [row[1] for row in rows if "context_receipts" in row[3]]
    assert inside, plan
    for parent in inside:
        while parent:
            parent, detail = plan[parent]
            assert "CORRELATED" not in detail, plan
