"""The butler's records (docs/specs/2026-12-23-butler.md, 3.1): a card's ledger row is there from its opening. The answer
or the expiry fills it in; one that got neither says what ended it; and every reader shows what it showed before."""
import ast
import asyncio
import itertools
import re
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from arslan.aio import within
from scripts import usage_report
from server.db.models import ApprovalEvent, ArslanMessage, Run
from server.services import (app_events, approvals, permission_store, permissions, phone_stats, progress, progress_page,
                             run_redact, self_status)
from server.services.permissions import Context, Request
from tests.server.conftest import SOON_S
from tests.server.test_app_events import crash, written

CTX = Context(conversation_id="conv-1", task_id="turn-1", run_id="run:1")
NOTES = Request(kind="app", target="com.apple.Notes", title="Use Notes?", detail="Notes, for the list", always_label="Notes",
                extra={"app": "Notes", "bundle_id": "com.apple.Notes"})


@pytest.fixture(autouse=True)
async def _fresh():
    def reset():
        permission_store._reset_for_tests()
        permissions._reset_for_tests()
        approvals._reset_for_tests()
        run_redact._going.clear()
        run_redact._erased.clear()
        phone_stats._cache.clear()
    reset()
    yield
    await app_events._reset_for_tests()
    reset()


async def rows(maker) -> list[ApprovalEvent]:
    await written()
    async with maker() as db:
        return list((await db.scalars(select(ApprovalEvent).order_by(ApprovalEvent.id))).all())


async def said(maker) -> list[tuple[str, str]]:
    return [(row.decided_by, row.decision) for row in await rows(maker)]


def ask(request=NOTES, context=CTX, asker=None) -> asyncio.Task:
    async def run():
        with permissions.asking_with(asker or approvals.BroadcastAsker(context.conversation_id)):
            return await permissions.decide(request, context)
    return asyncio.create_task(run())


async def card() -> dict:
    """The card on screen."""
    for _ in range(500):
        if waiting := approvals.all_pending():
            return waiting[0]["frame"]
        await asyncio.sleep(0.005)
    raise AssertionError("no card opened")


def answer(shown: dict, approve=True, scope=None, **more) -> bool:
    kind = shown["type"].removeprefix("propose_")
    return approvals.answer({"type": f"{'confirm' if approve else 'cancel'}_{kind}", "call_id": shown["call_id"],
                             "scope": scope, **more})


# -- one row, from the opening to its end ----------------------------------------------------------------------------

async def test_the_row_is_there_while_the_card_waits_and_a_stopped_server_closes_it(execution_db):
    await app_events.start()
    asking = ask()
    await card()
    [row] = await rows(execution_db)
    opened = row.created_at
    assert (row.decided_by, row.decision, row.wait_ms) == ("open", "open", None)
    assert (row.kind, row.target, row.detail, row.run_id, row.conversation_id) == (
        "app", "com.apple.Notes", "Notes, for the list", "run:1", "conv-1")
    await crash()                                               # killed while the card waited
    await app_events.start()
    [row] = await rows(execution_db)
    assert (row.decided_by, row.decision, row.created_at, row.wait_ms) == ("server_stopped", "stopped", opened, None)
    asking.cancel()


@pytest.mark.parametrize("approve, scope, decision", [(True, "conversation", "allow"), (True, "always", "allow"),
                                                      (False, None, "deny")])
async def test_an_answer_fills_that_row(execution_db, approve, scope, decision):
    await app_events.start()
    asking = ask()
    shown = await card()
    [opened] = await rows(execution_db)
    await asyncio.sleep(0.03)
    answer(shown, approve, scope=scope)
    assert (await asking).allowed is approve
    [row] = await rows(execution_db)
    assert (row.id, row.decided_by, row.decision, row.scope) == (opened.id, "user", decision, scope)
    assert row.wait_ms >= 30 and row.created_at > opened.created_at, "when it was decided, as before"
    assert (row.target, row.detail, row.extra) == (opened.target, opened.detail, opened.extra)
    assert (row.grant_id is not None, row.rule_id is not None) == (scope == "conversation", scope == "always")


async def test_a_card_that_runs_out_fills_that_row(execution_db, monkeypatch):
    monkeypatch.setattr(approvals, "TIMEOUT_S", 0.1)
    await app_events.start()
    assert (await ask()).by == "expired"
    [row] = await rows(execution_db)
    assert (row.decided_by, row.decision) == ("expired", "expired") and row.wait_ms >= 90


async def test_each_ask_on_one_card_has_its_row(execution_db):
    await app_events.start()
    first, second = ask(), ask()
    shown = await card()
    while approvals.waiters(shown["call_id"]) < 2:
        await asyncio.sleep(0.005)
    assert await said(execution_db) == [("open", "open")] * 2
    answer(shown)
    await asyncio.gather(first, second)
    assert await said(execution_db) == [("user", "allow")] * 2


async def test_a_card_that_never_opened_writes_its_row_once(execution_db):
    await app_events.start()
    asker = approvals.BroadcastAsker("conv-1")
    asker.unanswered = True
    await ask(asker=asker)
    assert await said(execution_db) == [("away", "expired")]


async def test_a_card_outside_decide_has_its_row_from_the_opening_too(execution_db):
    """To install a capability, to import memories, to save a skill (`permissions.ask_card`)."""
    await app_events.start()
    request = Request(kind="capability", target="skill:notes", title="Add notes?")
    asking = asyncio.create_task(permissions.ask_card(
        approvals.BroadcastAsker("conv-1"), {"call_id": "c-9", "type": "propose_capability", "key": "SECRET"}, request, CTX))
    shown = await card()
    [opened] = await rows(execution_db)
    assert (opened.decision, opened.kind) == ("open", "capability")
    answer(shown, False)
    assert (await asking)["approved"] is False
    [row] = await rows(execution_db)
    assert (row.id, row.decided_by, row.decision) == (opened.id, "user", "deny")
    asking = asyncio.create_task(permissions.ask_card(
        approvals.BroadcastAsker("conv-1"), {"call_id": "c-10", "type": "propose_capability"}, request, CTX))
    await card()
    asking.cancel()
    await asyncio.wait({asking})
    assert (await said(execution_db))[1:] == [("turn_stopped", "stopped")]


def test_no_card_with_a_ledger_row_asks_past_the_helper():
    """The three flows' own cards ask through `permissions.ask_card`, or their row would come only with the answer."""
    services = Path(permissions.__file__).parent
    asking = {path.name for path in services.glob("*.py") if "record_card_outcome(" in path.read_text()}
    assert asking == {"permissions.py"}


# -- two ends at one moment ------------------------------------------------------------------------------------------

async def test_a_stop_ends_the_row_and_not_as_a_refusal(execution_db):
    await app_events.start()
    asking = ask()
    await card()
    asking.cancel()
    await asyncio.wait({asking})
    [row] = await rows(execution_db)
    assert (row.decided_by, row.decision) == ("turn_stopped", "stopped") and row.wait_ms is not None


async def test_a_stop_in_the_moment_of_the_answer_is_the_stop(execution_db):
    """The step never ran, whatever was clicked."""
    await app_events.start()
    asking = ask()
    shown = await card()
    answer(shown)
    asking.cancel()
    await asyncio.wait({asking})
    assert asking.cancelled()
    assert await said(execution_db) == [("turn_stopped", "stopped")]


@pytest.mark.parametrize("when", ["before it is committed", "after"])
async def test_a_stop_while_the_answer_is_stored_leaves_one_true_row(execution_db, monkeypatch, when):
    await app_events.start()
    real = permission_store.end_card
    asking = None

    async def end_card(db, row_id, **fields):
        done = await real(db, row_id, **fields)
        if fields["decided_by"] == "user":
            if when == "after":
                await db.commit()
            asking.cancel()
            await asyncio.sleep(0)
        return done
    monkeypatch.setattr(permission_store, "end_card", end_card)
    asking = ask()
    answer(await card())
    await asyncio.wait({asking})
    assert await said(execution_db) == [("user", "allow") if when == "after" else ("turn_stopped", "stopped")]


async def test_a_second_answer_changes_nothing(execution_db):
    await app_events.start()
    asking = ask()
    shown = await card()
    assert answer(shown, False, source="phone")
    answer(shown, True)
    assert not (await asking).allowed
    assert not answer(shown, True)
    assert await said(execution_db) == [("user", "deny")]


async def test_a_server_that_stops_leaves_the_card_to_the_next_start(execution_db):
    """Its turns are cancelled on the way out: that is the server's stop, not theirs."""
    await app_events.start()
    asking = ask()
    await card()
    await written()
    await app_events.stop()
    asking.cancel()
    await asyncio.wait({asking})
    assert await said(execution_db) == [("open", "open")]
    await app_events.start()
    assert await said(execution_db) == [("server_stopped", "stopped")]


async def test_an_answer_that_comes_after_the_row_was_closed_writes_its_own(execution_db):
    await app_events.start()
    asking = ask()
    shown = await card()
    await written()
    async with execution_db() as db:
        await permission_store.close_open_cards(db)
        await db.commit()
    answer(shown)
    assert (await asking).allowed
    assert await said(execution_db) == [("server_stopped", "stopped"), ("user", "allow")]


async def test_an_answer_that_cannot_be_stored_runs_nothing_and_says_so(execution_db, monkeypatch):
    await app_events.start()

    async def broken(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(permission_store, "add_grant", broken)
    asking = ask()
    shown = await card()
    await written()
    answer(shown, scope="conversation")
    with pytest.raises(OSError):
        await asking
    assert await said(execution_db) == [("failed", "stopped")]


# -- the opening is never in the way ---------------------------------------------------------------------------------

async def test_a_failing_opening_leaves_the_answers_row_as_before(execution_db, monkeypatch, caplog):
    await app_events.start()
    real, failed = permission_store.record, []

    async def record(db, **fields):
        if fields["decision"] == "open":
            failed.append(1)
            raise OSError(NOTES.detail)
        return await real(db, **fields)
    monkeypatch.setattr(permission_store, "record", record)
    asking = ask()
    shown = await card()
    await written()
    assert failed and await rows(execution_db) == [] and NOTES.detail not in caplog.text
    answer(shown)
    assert (await asking).allowed
    assert await said(execution_db) == [("user", "allow")]


async def test_a_card_opens_and_is_answered_while_records_wait(execution_db):
    """The line is held (a database that is locked): the card is there at once, and its answer waits for nothing."""
    await app_events.start()
    go = asyncio.Event()
    app_events.submit(lambda db: go.wait())
    asking = ask()
    answer(await card())
    assert (await within(asking, SOON_S)).allowed
    go.set()
    assert await said(execution_db) == [("user", "allow")], "the opening isn't written any more"


async def test_an_answer_while_the_opening_is_written_does_not_lock_itself_out(execution_db, monkeypatch):
    """"Always" writes its rule first: holding the lock, it would wait for an opening that waits for the lock."""
    await app_events.start()
    real, began, go, opening = permission_store.record, asyncio.Event(), asyncio.Event(), []

    async def record(db, **fields):
        if fields["decision"] != "open":
            return await real(db, **fields)
        began.set()
        await go.wait()
        opening.append("failed")
        row = await real(db, **fields)
        opening[:] = ["written"]
        return row
    monkeypatch.setattr(permission_store, "record", record)
    asking = ask()
    shown = await card()
    await began.wait()
    answer(shown, scope="always")
    await asyncio.sleep(0.05)
    go.set()
    assert (await within(asking, SOON_S)).allowed          # sooner than a wait for the lock ends by itself
    assert opening == ["written"]
    [row] = await rows(execution_db)
    assert (row.decided_by, row.decision, row.scope) == ("user", "allow", "always")


# -- "Erase details" -------------------------------------------------------------------------------------------------

async def _erase(maker, run_id=1):
    async with maker() as db:
        await run_redact.erase(db, {run_id})
        await db.commit()


async def _run(maker, run_id=1, status="recording"):
    async with maker() as db:
        db.add(Run(id=run_id, conversation_id="conv-1", user_message="hi", status=status, kind="host",
                   started_at=datetime.utcnow(), created_at=datetime.utcnow()))
        await db.commit()


@pytest.mark.parametrize("when", ["open", "being written"])
async def test_an_erase_while_the_card_waits_takes_its_texts_for_good(execution_db, monkeypatch, when):
    await app_events.start()
    await _run(execution_db)
    if when == "being written":
        real = permission_store.record

        async def record(db, **fields):
            if fields["decision"] == "open":            # its texts are ready, and now the erase comes first
                await _erase(execution_db)
            return await real(db, **fields)
        monkeypatch.setattr(permission_store, "record", record)
    asking = ask()
    shown = await card()
    [row] = await rows(execution_db)
    if when == "open":
        assert row.detail
        await _erase(execution_db)
        [row] = await rows(execution_db)
    assert (row.decision, row.target, row.detail, row.extra) == ("open", "", "", None)
    answer(shown)
    await asking
    [row] = await rows(execution_db)
    assert (row.decision, row.kind, row.target, row.detail, row.extra) == ("allow", "app", "", "", None)


async def test_an_erase_after_the_run_ended_takes_a_card_whose_row_still_waits(execution_db):
    """The turn is over and its details are erased before the row of its card, held up in line, is written."""
    await app_events.start()
    await _run(execution_db)
    go = asyncio.Event()
    app_events.submit(lambda db: go.wait())
    asking = ask()
    await card()
    asking.cancel()
    await asyncio.wait({asking})
    async with execution_db() as db:
        (await db.get(Run, 1)).status = "recorded"
        await db.commit()
    await run_redact.ended(1)
    await _erase(execution_db)
    go.set()
    [row] = await rows(execution_db)
    assert (row.target, row.detail, row.extra) == ("", "", None)


async def test_the_retention_limit_takes_a_stopped_cards_texts(execution_db):
    await _run(execution_db, status="recorded")
    async with execution_db() as db:
        (await db.get(Run, 1)).created_at = datetime.utcnow() - timedelta(days=31)
        await permission_store.record(db, conversation_id="conv-1", run_id="run:1", kind="app", target="x", detail="y",
                                      mode="ask", decided_by="server_stopped", decision="stopped")
        await db.commit()
    await run_redact.sweep(30)
    [row] = await rows(execution_db)
    assert (row.target, row.detail) == ("", "")


# -- every reader shows what it showed before ------------------------------------------------------------------------

#: Every place that names the table, so a new one is asked about its open and stopped rows: a function, a class or, with
#: no name, what stands outside of both. The writers, the model and the migrations are here too, and `butler_counts`,
#: which is what the stopped ones are for.
KNOWN = {
    "scripts/butler_counts.py:cards", "scripts/usage_report.py:", "server/api/conversations.py:delete_conversation",
    "server/api/permissions.py:_app_names", "server/api/permissions.py:allow_refused",
    "server/api/permissions.py:allow_refused_site", "server/db/migrations/versions/_0067_permissions.py:",
    "server/db/migrations/versions/_0067_permissions.py:downgrade_sync",
    "server/db/migrations/versions/_0067_permissions.py:upgrade_sync",
    "server/db/migrations/versions/_0116_app_events.py:", "server/db/models.py:ApprovalEvent",
    "server/services/judgment.py:", "server/services/ledger_clearing.py:_clear",
    "server/services/ledger_clearing.py:_of_a_deleted_one", "server/services/ledger_clearing.py:start",
    "server/services/permission_store.py:",
    "server/services/permission_store.py:_listed", "server/services/permission_store.py:_prune",
    "server/services/permission_store.py:close_open_cards", "server/services/permission_store.py:could_not_ask",
    "server/services/permission_store.py:end_card", "server/services/permission_store.py:erase_texts",
    "server/services/permission_store.py:recent", "server/services/permission_store.py:record",
    "server/services/permission_store.py:refused_by_user", "server/services/permission_store.py:refused_groups",
    "server/services/permission_store.py:settled",
    "server/services/permissions.py:", "server/services/permissions.py:_CardRow",
    "server/services/permissions.py:_record_in", "server/services/phone_stats.py:_build",
    "server/services/phone_stats.py:_tasks", "server/services/phone_stats.py:blocks",
    "server/services/progress.py:_latest_not_asked", "server/services/progress_page.py:detail",
    "server/services/run_redact.py:erase", "server/services/run_redact.py:sweep",
    "server/services/self_status.py:_failures"}


def _names_the_ledger(path: Path) -> set[str]:
    source = path.read_text()
    if not (named := re.compile(r"\bApprovalEvent\b|\bapproval_events\b")).search(source):
        return set()
    return {getattr(node, "name", "") for node in ast.parse(source).body
            if not isinstance(node, (ast.Import, ast.ImportFrom)) and named.search(ast.get_source_segment(source, node))}


def test_every_reader_of_the_ledger_is_known():
    root = Path(__file__).resolve().parents[2]
    found = {f"{path.relative_to(root)}:{name}" for folder in ("server", "scripts", "packaging")
             for path in (root / folder).rglob("*.py") for name in _names_the_ledger(path)}
    assert found == KNOWN, "a new reader leaves out open and stopped rows (`permission_store.settled`); then list it here"


async def _what_readers_show(client, path) -> dict:
    phone_stats._cache.clear()
    async with client.db_maker() as db:
        shown = {
            "the ledger": [row.id for row in await permission_store.recent(db)],
            "refused": [(row.id, count, first) for row, count, first in await permission_store.refused_groups(
                db, datetime.utcnow() - timedelta(days=7))],
            "waiting": await progress.waiting_reasons(db),
            "the run's page": await progress_page.detail(db, 1),
            "the list": await progress_page.listing(db, 7),
            "the phone": await phone_stats.blocks(db),
            "Arslan's own status": await self_status._failures(db),
        }
    shown["the Inbox"] = (await client.get("/api/v1/approvals/refused?hours=168")).json()
    with closing(usage_report.connect_ro(path)) as con:
        shown["the weekly report"] = usage_report.collect(con, usage_report.week_starts(date.today(), 2, None))
    return shown


async def test_no_reader_shows_or_counts_an_open_or_a_stopped_card(client, tmp_path):
    now = datetime.utcnow()

    def put(db, minutes, by, decision, **more):
        db.add(ApprovalEvent(**{"created_at": now - timedelta(minutes=minutes), "conversation_id": "conv-1", "run_id": "run:1",
                                "job_id": "job-1", "kind": "outside", "target": "ls", "detail": "ls ~/Desktop", "mode": "ask",
                                "decided_by": by, "decision": decision, "wait_ms": 4000,
                                "extra": {permissions.ALWAYS_KEY: [["app", "com.apple.Notes", "Notes"]]}} | more))
    async with client.db_maker() as db:
        db.add(Run(id=1, conversation_id="conv-1", user_message="hi", status="recorded", kind="host",
                   started_at=now - timedelta(minutes=60), created_at=now - timedelta(minutes=60), ended_at=now))
        await db.flush()
        db.add(ArslanMessage(conversation_id="conv-1", role="user", content="hi", timestamp=now, run_id=1))
        put(db, 50, "user", "allow")
        put(db, 40, "user", "deny")
        put(db, 30, "expired", "expired")
        put(db, 20, "away", "expired")
        put(db, 10, "policy", "deny", run_id=None)
        await db.commit()
    path = tmp_path / "app.db"
    before = await _what_readers_show(client, path)
    assert all(before.values()), "each of them has something to show"
    async with client.db_maker() as db:
        for minutes in (45, 35, 25, 15, 5, 1):
            for by, decision in (("open", "open"), ("turn_stopped", "stopped"), ("server_stopped", "stopped"),
                                 ("failed", "stopped")):
                put(db, minutes, by, decision, wait_ms=None if by == "open" else 4000)
        await db.commit()
        hidden = list((await db.scalars(select(ApprovalEvent.id).where(ApprovalEvent.decision.in_(("open", "stopped"))))).all())
    after = await _what_readers_show(client, path)
    for reader, shown in before.items():
        assert after[reader] == shown, reader
    for what in ("rules", "grants"):
        for row_id in hidden[:4]:
            answered = await client.post(f"/api/v1/permissions/{what}", json={"refused_id": row_id})
            assert answered.status_code == 409 and answered.json()["detail"]["code"] == "not_a_refusal"


async def test_the_newest_refusal_is_the_last_that_ended_not_the_last_that_opened(execution_db):
    """A card's id is from its opening. One that opened first and ran out last is the newest, as it was before."""
    now = datetime.utcnow()
    async with execution_db() as db:
        for target, by, decision, minutes in (("a", "expired", "expired", 1), ("b", "away", "expired", 9), ("a", "expired", "expired", 5)):
            db.add(ApprovalEvent(created_at=now - timedelta(minutes=minutes), conversation_id="conv-1", kind="app",
                                 target=target, detail=str(minutes), mode="ask", decided_by=by, decision=decision))
        await db.commit()
        groups = await permission_store.refused_groups(db, now - timedelta(hours=1))
    assert [(row.target, row.detail, count) for row, count, _ in groups] == [("a", "1", 2), ("b", "9", 1)]


@pytest.mark.parametrize("order", list(itertools.permutations([1, 5, 9])))
async def test_a_group_shows_its_newest_row_wherever_it_stands(execution_db, order):
    now = datetime.utcnow()
    async with execution_db() as db:
        for minutes in order:
            db.add(ApprovalEvent(created_at=now - timedelta(minutes=minutes), conversation_id="conv-1", kind="app", target="a",
                                 detail=str(minutes), mode="ask", decided_by="expired", decision="expired"))
            await db.flush()
        await db.commit()
        [(row, count, first)] = await permission_store.refused_groups(db, now - timedelta(hours=1))
    assert (row.detail, count, first) == ("1", 3, now - timedelta(minutes=9))


async def test_readers_that_go_by_the_order_go_by_the_ends(execution_db, monkeypatch):
    """The run's page looks a command's own yes up by time (`_outside`), and Arslan's status tells the latest refusals."""
    now = datetime.utcnow()
    await _run(execution_db, status="recorded")
    async with execution_db() as db:
        for kind, target, minutes in (("outside", "opened first, ended last", 1), ("app", "in between", 5)):
            db.add(ApprovalEvent(created_at=now - timedelta(minutes=minutes), conversation_id="conv-1", run_id="run:1", kind=kind,
                                 target=target, detail="ls", mode="ask", decided_by="user", decision="deny"))
        await db.commit()
        seen = []
        monkeypatch.setattr(progress_page, "_detail", lambda *args: seen.append([row.target for row in args[6]]))
        await progress_page.detail(db, 1)
        assert seen == [["in between", "opened first, ended last"]]
        monkeypatch.setattr(self_status, "FAILURES", 1)
        assert [one["what"] for one in await self_status._failures(db)] == ["refused: outside (by user)"]


async def test_the_phone_hears_of_an_answer_at_once(execution_db):
    """Its counts are kept a minute, unless something changed: the answer no longer brings a new row."""
    await app_events.start()
    async with execution_db() as db:
        def cards(body):
            return sum(day["counts"][2] for day in body["week"])
        assert cards(await phone_stats.blocks(db)) == 0
        asking = ask()
        shown = await card()
        await written()
        assert cards(await phone_stats.blocks(db)) == 0
        answer(shown)
        await asking
        assert cards(await phone_stats.blocks(db)) == 1


