"""Once after the update to v0.1.69: the permission ledger's rows of conversations deleted before it go for good
(`server/services/ledger_clearing.py`). Every other row stays."""
import asyncio
import logging
import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from arslan.aio import within
from server.db.companion_models import ConversationContext
from server.db.models import (ApprovalEvent, ArslanMessage, PermissionGrant, PermissionRule, Run, ScheduledTask, Setting)
from server.services import ledger_clearing, permission_store, sub_sessions
from tests.server.test_task_grants_end_with_their_task import _boot_until_the_seeders

GOES = ["deleted", "sub-deleted", "side-deleted", "scheduled-deleted"]
#: One of each kind that must stay. `nothing-left` carries no mark, so it isn't known to be deleted.
STAYS = [None, "chat", "sub-kept", "side-1", "nothing-left", "a-tasks-own", "a-tasks-deleted", "scheduled-7", "scheduled-8"]


@pytest.fixture
async def ledger(client):
    """The ledger as an older version left it: written straight, since `permission_store.record` drops a deleted one's."""
    def task(number, cid):
        return ScheduledTask(id=number, name="t", prompt="p", conversation_id=cid, target="arslan", schedule_kind="interval",
                             interval_s=3600)
    async with client.db_maker() as db:
        db.add(ArslanMessage(conversation_id="chat", role="user", content="hi"))
        db.add_all([ConversationContext(id=cid, kind=kind, parent_id=parent) for cid, kind, parent in (
            ("sub-kept", "chat", None), ("side-1", sub_sessions.SIDE, "chat"), *((cid, sub_sessions.DELETED, None) for cid in (
                "deleted", "sub-deleted", "side-deleted", "scheduled-deleted", "a-tasks-deleted", "scheduled-7",
                "scheduled-8")))])
        db.add_all([task(1, "a-tasks-own"), task(2, "a-tasks-deleted"), task(7, None), task(8, "")])
        db.add(PermissionRule(kind="app", target="com.apple.Notes", conversation_id="deleted"))
        db.add(PermissionGrant(conversation_id="chat", kind="app", target="com.apple.mail"))
        db.add(Run(id=1, conversation_id="deleted", user_message="hi", status="recorded", kind="host"))
        await db.commit()
    await _put(client, *GOES, *STAYS)
    yield client
    await ledger_clearing.stop()


async def _put(client, *cids) -> None:
    async with client.db_maker() as db:
        db.add_all([ApprovalEvent(conversation_id=cid, kind="app", target="com.apple.Notes", detail="Notes", mode="ask",
                                  decided_by="user", decision="allow") for cid in cids])
        await db.commit()


async def _named(client) -> list[str | None]:
    async with client.db_maker() as db:
        return list((await db.scalars(select(ApprovalEvent.conversation_id).order_by(ApprovalEvent.id))).all())


async def _start() -> None:
    await ledger_clearing.start()
    if ledger_clearing._work is not None:
        await within(ledger_clearing._work, 10)


async def test_the_rows_of_conversations_deleted_before_go_and_one_of_each_other_kind_stays(ledger, caplog):
    with caplog.at_level(logging.INFO, logger="server.services.ledger_clearing"):
        await _start()
    assert await _named(ledger) == STAYS
    [said] = [r.getMessage() for r in caplog.records if r.name == "server.services.ledger_clearing"]
    assert said == f"permission ledger: {len(GOES)} row(s) of conversations deleted earlier cleared"      # the number, no id
    async with ledger.db_maker() as db:
        assert (await db.scalars(select(PermissionRule.target))).all() == ["com.apple.Notes"]
        assert (await db.scalars(select(PermissionGrant.conversation_id))).all() == ["chat"]
        assert (await db.scalars(select(Run.id))).all() == [1]
        assert (await db.scalars(select(ArslanMessage.conversation_id).order_by(ArslanMessage.id))).all() == ["chat"]


async def test_it_runs_once(ledger):
    await _start()
    await _put(ledger, "deleted")
    await _start()
    assert await _named(ledger) == [*STAYS, "deleted"]


async def test_only_rows_recorded_before_the_start_are_looked_at(ledger, monkeypatch):
    real, begun, go_on = ledger_clearing._clear, asyncio.Event(), asyncio.Event()

    async def held(newest):
        begun.set()
        await go_on.wait()
        await real(newest)
    monkeypatch.setattr(ledger_clearing, "_clear", held)
    await ledger_clearing.start()
    await within(begun.wait(), 30)
    await _put(ledger, "deleted")
    go_on.set()
    await within(ledger_clearing._work, 10)
    assert await _named(ledger) == [*STAYS, "deleted"]


@pytest.mark.parametrize("ends", ["a quit", "a crash"])
async def test_ended_in_the_middle_nothing_is_gone_and_the_next_start_does_it(ledger, monkeypatch, ends):
    real, at_commit, before = AsyncSession.commit, asyncio.Event(), await _named(ledger)

    async def commit(self):
        if not at_commit.is_set():
            at_commit.set()
            if ends == "a crash":
                raise RuntimeError("the process ended")
            await asyncio.Event().wait()
        await real(self)
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", commit)
        await ledger_clearing.start()
        await within(at_commit.wait(), 30)
        await ledger_clearing.stop()
    async with ledger.db_maker() as db:
        assert await db.get(Setting, ledger_clearing.DONE) is None
    assert await _named(ledger) == before
    await _start()
    assert await _named(ledger) == STAYS


async def test_a_delete_that_fails_leaves_no_note_that_it_was_done(ledger, caplog):
    before = await _named(ledger)
    async with ledger.db_maker() as db:
        await db.execute(text("CREATE TRIGGER refuse BEFORE DELETE ON approval_events BEGIN SELECT RAISE(ABORT, 'refused'); END"))
        await db.commit()
    await _start()
    assert "not cleared: IntegrityError" in caplog.text
    async with ledger.db_maker() as db:
        assert await db.get(Setting, ledger_clearing.DONE) is None
        await db.execute(text("DROP TRIGGER refuse"))
        await db.commit()
    assert await _named(ledger) == before
    await _start()
    assert await _named(ledger) == STAYS


async def _one_deleted(maker) -> None:
    async with maker() as db:
        db.add(ConversationContext(id="deleted", kind=sub_sessions.DELETED))
        db.add(ApprovalEvent(conversation_id="deleted", kind="app", target="t", mode="ask", decided_by="user", decision="allow"))
        await db.commit()


async def _left(maker) -> tuple[int, bool]:
    async with maker() as db:
        return len((await db.scalars(select(ApprovalEvent.id))).all()), await db.get(Setting, ledger_clearing.DONE) is not None


async def test_while_another_holds_the_write_lock_nothing_is_done_and_the_next_start_does_it(execution_db, tmp_path, caplog):
    await _one_deleted(execution_db)

    @event.listens_for(execution_db.kw["bind"].sync_engine, "checkout")
    def _short_wait(connection, _record, _proxy):          # not the app's five seconds
        connection.cursor().execute("PRAGMA busy_timeout=50")
    with closing(sqlite3.connect(tmp_path / "execution.db", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        await _start()
        assert "not cleared: OperationalError" in caplog.text
        assert await _left(execution_db) == (1, False)
    await _start()
    assert await _left(execution_db) == (0, True)


async def test_two_at_once_are_as_one(execution_db, caplog):
    await _one_deleted(execution_db)
    with caplog.at_level(logging.INFO, logger="server.services.ledger_clearing"):
        await within(asyncio.gather(ledger_clearing._clear(9), ledger_clearing._clear(9)), 10)
    said = [r.getMessage() for r in caplog.records if r.name == "server.services.ledger_clearing"]
    assert sorted(said) == [f"permission ledger: {n} row(s) of conversations deleted earlier cleared" for n in (0, 1)]
    assert await _left(execution_db) == (0, True)


async def test_the_apps_start_does_it_before_anything_can_ask(execution_db, tmp_path, monkeypatch):
    """`main.lifespan` itself, up to the first step after the database's own repairs."""
    from server.services import project_folders
    real, order = ledger_clearing.start, []

    async def start():
        order.append("the clearing")
        await real()

    async def folders(_db):
        order.append("the first step that looks at his folders")
    monkeypatch.setattr(ledger_clearing, "start", start)
    monkeypatch.setattr(project_folders, "startup", folders)
    await _one_deleted(execution_db)
    await _boot_until_the_seeders(monkeypatch, tmp_path, execution_db)()
    await within(ledger_clearing._work, 10)
    await ledger_clearing.stop()
    assert order == ["the clearing", "the first step that looks at his folders"]
    async with execution_db() as db:
        assert (await db.scalars(select(ApprovalEvent.id))).all() == []


async def test_the_live_ledger_drops_what_is_written_later_by_itself(ledger):
    """The other half, which needs no clearing: `permission_store.record`."""
    async with ledger.db_maker() as db:
        await permission_store.record(db, conversation_id="deleted", kind="app", target="t", mode="ask", decided_by="user",
                                      decision="allow")
        await db.commit()
    assert (await _named(ledger)).count("deleted") == 1


async def test_quitting_ends_it_before_the_database_closes(ledger, monkeypatch):
    from types import SimpleNamespace

    from server import main
    from server.api import browser
    from server.mcp.session import manager
    from server.mcp.supervisor import supervisor
    from server.services import scheduler

    async def nothing():
        pass

    async def closed():
        assert ledger_clearing._work is None
    for owner, name in ((scheduler, "stop"), (supervisor, "stop"), (browser, "shutdown"), (manager, "aclose_all")):
        monkeypatch.setattr(owner, name, nothing)
    monkeypatch.setattr(main, "engine", SimpleNamespace(dispose=closed))
    monkeypatch.setattr(ledger_clearing, "_clear", lambda newest: asyncio.Event().wait())
    await ledger_clearing.start()
    work = ledger_clearing._work
    await main._shutdown_services(SimpleNamespace(state=SimpleNamespace(shutdown_complete=False)))
    assert work.cancelled()
