"""A deleted conversation takes its rows of the permission ledger with it (docs/specs/2026-12-23-butler.md, the end of
3.1): its own, those of what is deleted with it, and one written while or after the delete. What he answered "Always"
stays."""
import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from arslan.aio import within
from server.db.companion_models import ConversationContext
from server.db.models import AppEvent, ApprovalEvent, ArslanMessage, PermissionGrant, Run
from server.services import app_events, approvals, backup, permission_store, permissions, run_registry, sub_sessions
from server.services.permissions import Context, Request
from tests.server.test_app_events import crash, written
from tests.server.test_card_row import NOTES, _fresh, _what_readers_show, answer, ask, card  # noqa: F401  (the fixture)

GONE = Context(conversation_id="gone", task_id="turn-1", run_id="run:1")
STAYS = Context(conversation_id="stays", task_id="turn-2", run_id="run:2")
MAIL = Request(kind="app", target="com.apple.mail", title="Use Mail?", detail="Mail, for the list", always_label="Mail")


@pytest.fixture(autouse=True)
def _forget_deletes():
    sub_sessions._deleted.clear()
    yield
    sub_sessions._deleted.clear()


async def _put(maker, *conversations, **more) -> None:
    async with maker() as db:
        for cid in conversations:
            await permission_store.record(db, **{"conversation_id": cid, "run_id": None, "kind": "app", "target": "com.apple.Notes",
                                                 "detail": "Notes", "mode": "ask", "decided_by": "user", "decision": "allow"} | more)
        await db.commit()


async def _named(maker) -> list[str | None]:
    """Whose rows the ledger holds."""
    await written()
    async with maker() as db:
        return list((await db.scalars(select(ApprovalEvent.conversation_id).order_by(ApprovalEvent.id))).all())


async def _delete(client, query="") -> None:
    got = await client.delete(f"/api/v1/conversations/gone{query}")
    assert got.status_code == 200, got.text


@pytest.mark.parametrize("choice", ["delete", "keep"])
async def test_a_delete_takes_the_rows_of_all_that_goes_and_of_nothing_else(client, choice):
    async with client.db_maker() as db:
        db.add(ConversationContext(id="gone"))
        await db.flush()
        await sub_sessions.create_child(db, "gone", "sub-1")
        await sub_sessions.create_child(db, "sub-1", "sub-2")
        db.add(ConversationContext(id="side-1", kind=sub_sessions.SIDE, parent_id="gone"))
        await db.commit()
    await _put(client.db_maker, "gone", "sub-1", "stays", "sub-2", "side-1", None, "gone")
    await _delete(client, f"?sub_sessions={choice}")
    assert await _named(client.db_maker) == {"delete": ["stays", None], "keep": ["sub-1", "stays", "sub-2", None]}[choice]


@pytest.mark.parametrize("query, cid", [("?sub_session=true", "sub-1"), ("?side_chat=true", "side-1")])
async def test_a_child_deleted_alone_leaves_its_parents_rows(client, query, cid):
    async with client.db_maker() as db:
        db.add(ConversationContext(id="gone"))
        await db.flush()
        await sub_sessions.create_child(db, "gone", "sub-1")
        db.add(ConversationContext(id="side-1", kind=sub_sessions.SIDE, parent_id="gone"))
        await db.commit()
    await _put(client.db_maker, "gone", "sub-1", "side-1")
    assert (await client.delete(f"/api/v1/conversations/{cid}{query}")).status_code == 200
    assert await _named(client.db_maker) == [c for c in ("gone", "sub-1", "side-1") if c != cid]


@pytest.mark.parametrize("restarted", [False, True])
async def test_a_row_written_after_the_delete_goes_too(client, restarted):
    """By each way a row is written. The step itself is not this cut's: nothing of a deleted conversation starts."""
    await app_events.start()
    await _put(client.db_maker, "gone")
    await _delete(client)
    if restarted:
        sub_sessions._deleted.clear()               # its tombstone is all that says so
    for context in (GONE, STAYS):
        await permissions.record_standing(NOTES, context)
        await permissions.refuse_unattended(NOTES, context)
        asking = ask(context=context)               # its row from the opening, then the answer's
        shown = await card()
        await written()
        answer(shown)
        assert (await within(asking, 5)).allowed
        asking = asyncio.create_task(permissions.ask_card(
            approvals.BroadcastAsker(context.conversation_id), {"call_id": f"c-{context.task_id}", "type": "propose_capability"},
            Request(kind="capability", target="skill:notes", title="Add notes?"), context))
        answer(await card(), False)
        await asking
    assert await _named(client.db_maker) == ["stays"] * 4


async def test_what_the_next_start_records_of_a_deleted_conversation_goes_too(client):
    """A command that was still there when the server died, its conversation deleted before that."""
    await app_events.start()
    await _delete(client)
    sub_sessions._deleted.clear()                   # its tombstone is all that says so
    for cid in ("gone", "stays", None):
        app_events.note("command_left", word="gone", ref="b1", conversation_id=cid)
    await written()
    async with client.db_maker() as db:
        assert list((await db.scalars(select(AppEvent.conversation_id).where(
            AppEvent.kind == "command_left").order_by(AppEvent.id))).all()) == ["stays", None]


@pytest.mark.parametrize("which_first", ["the delete", "the row"])
async def test_a_row_written_while_the_delete_runs_goes_too(client, monkeypatch, which_first):
    """SQLite lets one writer in at a time. The delete ends in the moment before the row goes in, or the row is there, not
    committed yet, and the delete waits for it."""
    await _put(client.db_maker, "stays")
    if which_first == "the delete":
        real, due = AsyncSession.flush, [1]

        async def flush(db, *args):
            if due:                                 # whatever `record` read before its insert, it read too early
                due.clear()
                await _delete(client)
            await real(db, *args)
        monkeypatch.setattr(AsyncSession, "flush", flush)
        await _put(client.db_maker, "gone")
        assert not due
    else:
        async with client.db_maker() as db:
            await permission_store.record(db, conversation_id="gone", kind="app", target="x", mode="ask", decided_by="user",
                                          decision="allow")
            deleting = asyncio.create_task(_delete(client))
            await asyncio.sleep(0.3)
            assert not deleting.done()
            await db.commit()
        await within(deleting, 10)
    assert await _named(client.db_maker) == ["stays"]


@pytest.mark.parametrize("stops", [True, False])
async def test_a_card_that_is_open_while_its_conversation_is_deleted(client, monkeypatch, stops):
    """The delete stops the turn that asked, and its card with it. One that outlives the wait can still be answered: no row
    comes back, and what was answered "Always" stays."""
    await app_events.start()
    if not stops:
        monkeypatch.setattr(sub_sessions, "STOP_WAIT_S", 0.05)
        monkeypatch.setattr(run_registry, "cancel", lambda run_id: False)
    asking = ask(context=GONE)
    shown = await card()
    assert await _named(client.db_maker) == ["gone"]
    run_registry.register(1, "gone", asking)
    try:
        await _delete(client)
        assert await _named(client.db_maker) == []
        if stops:
            assert asking.cancelled() and not approvals.all_pending()
        else:
            answer(shown, scope="always")
            assert (await within(asking, 5)).allowed
    finally:
        run_registry.unregister(1, "gone")
    assert await _named(client.db_maker) == []
    async with client.db_maker() as db:
        assert [rule.target for rule in await permission_store.list_rules(db)] == ([] if stops else ["com.apple.Notes"])


async def test_a_restart_in_the_middle_of_the_delete_leaves_all_or_nothing(client, monkeypatch):
    await app_events.start()
    async with client.db_maker() as db:
        db.add(ArslanMessage(conversation_id="gone", role="user", content="hi"))
        await db.commit()
    await _put(client.db_maker, "gone")
    asking = ask(context=GONE)
    await card()
    await written()

    async def killed(db, ids):
        raise RuntimeError
    with monkeypatch.context() as patch:
        patch.setattr(sub_sessions, "tombstone", killed)            # after the rows went, before the commit
        with pytest.raises(RuntimeError):
            await _delete(client)
    await crash()
    asking.cancel()
    sub_sessions._deleted.clear()
    await app_events.start()
    async with client.db_maker() as db:
        assert (await db.scalars(select(ArslanMessage.content))).all() == ["hi"]
        assert [(row.conversation_id, row.decided_by) for row in (await db.scalars(select(ApprovalEvent).order_by(
            ApprovalEvent.id))).all()] == [("gone", "user"), ("gone", "server_stopped")]
    await _delete(client)
    assert await _named(client.db_maker) == []


async def test_the_rows_are_gone_with_the_commit_that_deletes_the_conversation(client, monkeypatch):
    """Ended right after that commit."""
    await _put(client.db_maker, "gone")
    real = AsyncSession.commit

    async def commit(db):
        await real(db)
        if await db.scalar(select(ConversationContext.kind).where(ConversationContext.id == "gone")) == sub_sessions.DELETED:
            raise RuntimeError
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", commit)
        with pytest.raises(RuntimeError):
            await _delete(client)
    assert await _named(client.db_maker) == []


async def test_a_grant_given_after_the_delete_goes_at_the_next_tidying(client):
    """An "In this conversation" for a conversation that is gone. The ledger's rows from before v0.1.69 are not this step's:
    he has not been asked about them."""
    await _put(client.db_maker, "gone")
    async with client.db_maker() as db:
        old = await db.scalar(select(ApprovalEvent))
        kept = {column.key: getattr(old, column.key) for column in ApprovalEvent.__table__.columns}
    await _delete(client)
    async with client.db_maker() as db:
        db.add(ApprovalEvent(**kept))
        for cid in ("gone", "stays"):
            await permission_store.add_grant(db, cid, "", "app", "x")
        await permission_store.add_rule(db, "app", "x", label="x", conversation_id="gone")
        await db.commit()
    permission_store._reset_for_tests()
    await _put(client.db_maker, "stays")
    async with client.db_maker() as db:
        assert (await db.scalars(select(PermissionGrant.conversation_id))).all() == ["stays"]
        assert len(await permission_store.list_rules(db)) == 1
    assert await _named(client.db_maker) == ["gone", "stays"]


async def test_what_he_answered_always_stays_and_still_answers(client):
    """From a card of the conversation, and from the Inbox over one of its refusals (`created_from` names that row)."""
    asking = ask(context=GONE)
    answer(await card(), scope="always")
    await asking
    await _put(client.db_maker, "gone", target=MAIL.target, decided_by="away", decision="expired",
               extra={permissions.ALWAYS_KEY: [["app", MAIL.target, "Mail"]]})
    async with client.db_maker() as db:
        refused = await db.scalar(select(ApprovalEvent.id).where(ApprovalEvent.decided_by == "away"))
    assert (await client.post("/api/v1/permissions/rules", json={"refused_id": refused})).status_code == 200
    before = (await client.get("/api/v1/permissions/rules")).json()
    assert len(before) == 2
    await _delete(client)
    after = await client.get("/api/v1/permissions/rules")
    assert after.status_code == 200 and after.json() == before
    for request in (NOTES, MAIL):
        decision = await within(ask(request, STAYS), 5)
        assert decision.allowed and decision.by == "rule"
    assert (await client.post("/api/v1/permissions/rules", json={"refused_id": refused})).status_code == 404


async def test_every_reader_shows_what_is_left(client, tmp_path):
    """The Inbox, the weekly report, the run's page and the others: as if that conversation had asked nothing. Its run stays,
    as before, and its page opens."""
    now = datetime.utcnow()
    async with client.db_maker() as db:
        for run_id, cid in ((1, "gone"), (2, "stays")):
            db.add(Run(id=run_id, conversation_id=cid, user_message="hi", status="recorded", kind="host",
                       started_at=now - timedelta(minutes=60), created_at=now - timedelta(minutes=60), ended_at=now))
        await db.commit()
    await _put(client.db_maker, "stays", run_id="run:2")
    nothing = await _what_readers_show(client, tmp_path / "app.db")
    await _put(client.db_maker, "gone", run_id="run:1")
    await _put(client.db_maker, "gone", run_id="run:1", decided_by="expired", decision="expired")
    shown = await _what_readers_show(client, tmp_path / "app.db")
    differ = {reader for reader in nothing if shown[reader] != nothing[reader]}
    assert differ >= {"the ledger", "refused", "the run's page", "the Inbox", "the weekly report", "the phone"}
    await _delete(client)
    assert await _what_readers_show(client, tmp_path / "app.db") == nothing


async def test_a_backup_brings_back_what_it_held(client, tmp_path):
    """One made before the delete: the conversation and its rows together. One made after it: neither."""
    (tmp_path / "data").mkdir()
    async with client.db_maker() as db:
        db.add(ArslanMessage(conversation_id="gone", role="user", content="hi"))
        await db.commit()
    await _put(client.db_maker, "gone")
    for name, held in (("before", 1), ("after", 0)):
        if not held:
            await _delete(client)
        backup.create(tmp_path / "data", tmp_path / f"{name}.zip", db_path=tmp_path / "app.db")
        backup.restore(tmp_path / f"{name}.zip", tmp_path / name)
        with closing(sqlite3.connect(tmp_path / name / "arslan.db")) as con:
            assert [con.execute(f"SELECT COUNT(*) FROM {table} WHERE conversation_id = 'gone'").fetchone()[0]
                    for table in ("arslan_messages", "approval_events")] == [held, held], name
