"""0112 (v0.1.68): notes with the user's own words lose the 14-day date once, and those that had left come back marked.

The notes are made by the ways that make them, then given the date and the age v0.1.67 would have left them with. The
mark (`brought_back`) ends with any change of the note, or with "Keep all"; "Delete all" is the ordinary delete.
"""
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy import insert, select, update

from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite
from server.db.companion_models import MemoryEntry, MemoryRevision, MemorySource
from server.db.migrations import runner
from server.db.migrations.versions._0112_bring_back_own_words import upgrade_sync
from server.db.models import (
    ArslanMessage, ConversationEvent, MemoryDeletion, MemoryProposal, MemorySuppression, Project, Run)
from server.orchestrator import memory
from server.services.memory_repository import MemoryRepository, repository
from server.services.pasted_images import PICTURE_LINE
from tests.server.test_companion_api import api as _api
from tests.server.test_learning_after_delete import NOTICES, chat as _chat
from tests.server.test_own_note_edit import GLOBAL, USER, _accept, _ctx, _stored, store as _store
from tests.server.test_own_words_no_expiry import _asked, ARSLANS, HIS_SALARY, OTHER, SAYS, _keep, _learn, _sent, _tool, _went_by

store, api, chat = _store, _api, _chat          # the fixtures
SAID, TEXT = SAYS[0][0].format(SAYS[0][1]), SAYS[0][1]


async def _dated(store, entry_id, days=15):
    """The date v0.1.67 put on it when it was written, `days` ago."""
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=14)
        await db.commit()
    await _went_by(store, entry_id, days)
    return entry_id


async def _his(store, days=15, says=SAID, text=TEXT):
    return await _dated(store, await _keep(await _asked(says), text), days)


async def _step(store):
    async with store.kw["bind"].begin() as conn:
        await conn.run_sync(upgrade_sync)


async def _state(store):
    """Every entry as the store has it: what a step that changes nothing leaves the same."""
    async with store() as db:
        return {row["id"]: dict(row) for row in (await db.execute(select(MemoryEntry.__table__))).mappings()}


async def _unchanged(store):
    before = await _state(store)
    await _step(store)
    assert await _state(store) == before


async def _batch():
    async with repository() as repo:
        return [row["id"] for row in await repo.list_entries(brought_back=True)]


# ── whose words ────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("way", ["a learning", "a note in view"])
@pytest.mark.parametrize(("says", "text"), SAYS)
async def test_words_he_asked_to_keep_come_back_marked(store, says, text, way):
    ctx = await _asked(says.format(text))
    entry_id = await _dated(store, await (_keep if way == "a note in view" else _learn)(ctx, text))
    assert not await _sent(text)
    before = (await _state(store))[entry_id]
    await _step(store)
    assert await _sent(text) and await _batch() == [entry_id]
    assert (await _state(store))[entry_id] == {**before, "review_at": None, "brought_back": before["version"]}


@pytest.mark.parametrize("says", ["Fix the export. Also remember that {}", "Remember that {}. Now export the report.",
                                  "Keep in mind that {}", "Can you remember that {}?", "Don't forget: {}."])
async def test_whose_words_they_are_is_read_as_the_app_reads_it(store, says):
    """`memory.own_words`: the note's source names the message, with or without the stricter mark of a request."""
    entry_id = await _his(store, says=says.format(TEXT))
    await _step(store)
    assert await _batch() == [entry_id]


async def test_words_he_sent_while_the_turn_ran_are_his(store):
    async with repository() as repo:
        run = Run(conversation_id="talk-task-a", status="done")
        repo.db.add(run)
        await repo.db.flush()
        run_id = run.id
    await _asked(f"Also {SAID}", run_id=run_id)
    entry_id = await _dated(store, await _keep(replace(await _asked("Fix the export"), source_run_id=run_id), TEXT))
    await _step(store)
    assert await _batch() == [entry_id]


@pytest.mark.parametrize("source", ["brief", "side_back"])
async def test_a_message_he_did_not_type_is_not_his(store, source):
    await _dated(store, await _keep(await _asked(SAID, source=source), TEXT))
    await _unchanged(store)


async def test_the_step_again_changes_nothing(store):
    await _his(store)
    await _dated(store, await _keep(_ctx(), ARSLANS[0]))
    await _step(store)
    await _unchanged(store)


@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("text", ARSLANS)
async def test_what_arslan_wrote_keeps_its_date(store, text, days):
    """Also in a turn in which the user asked to keep other words, and after his yes to it."""
    note = await _dated(store, await _keep(await _asked(SAID), text), days)
    learning = await _learn(await _asked(SAID), text + "!!")
    await _accept(store, learning)
    await _dated(store, learning, days)
    await _unchanged(store)
    assert await _batch() == [] and await _sent(text) == (days < 14)
    assert {note, learning} <= set(await _state(store))


async def test_his_words_whose_date_is_ahead_lose_it_without_a_mark(store):
    entry_id = await _his(store, days=5)
    await _step(store)
    assert (await _stored(entry_id))["review_at"] is None and await _batch() == []


@pytest.mark.parametrize(("says", "text"), HIS_SALARY)
async def test_his_words_that_waited_for_his_yes_come_back(store, says, text):
    """The yes left no mark of whose words they were: the message is read again."""
    entry_id = await _learn(await _asked(says.format(text)), text)
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == entry_id))
        await repo.resolve_proposal(proposal, accept=True, actor=USER, sensitive_acknowledged=True)
    assert (await _stored(entry_id))["confirmation_kind"] == "user_form"
    await _dated(store, entry_id)
    await _step(store)
    assert await _batch() == [entry_id]


@pytest.mark.parametrize("by", ["Arslan", "the user", "no one named"])
@pytest.mark.parametrize("dated_from", ["the proposal", "the yes"])
async def test_arslans_date_on_an_edit_is_known_too(store, dated_from, by):
    """Arslan's edit waited five days for his yes; then he wrote his own words over it, and the date stayed."""
    entry_id = await _dated(store, await _keep(_ctx(), OTHER), 0)
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0], external=True)
    await _went_by(store, entry_id, 5)
    await _accept(store, entry_id)
    async with store() as db:
        [proposal] = await db.scalars(select(MemoryProposal))
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = (proposal.created_at if dated_from == "the proposal" else proposal.resolved_at) + timedelta(days=14)
        await db.commit()
    await _edited(entry_id, TEXT)
    async with store() as db:
        [proposal] = await db.scalars(select(MemoryProposal))
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = (proposal.created_at if dated_from == "the proposal" else proposal.resolved_at) + timedelta(days=14)
        await db.commit()
        if by != "Arslan":                               # not known to be Arslan's date then: it stays
            proposal.provenance = {"source_kind": "user"} if by == "the user" else {}
        await db.commit()
    await _went_by(store, entry_id, 15)
    await _step(store)
    assert await _batch() == ([entry_id] if by == "Arslan" else [])


async def test_a_date_he_set_two_weeks_out_is_his(store):
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL), USER))["id"]
        await repo.revise(entry_id, 1, MemoryWrite(content=TEXT, kind="experience", scope=GLOBAL,
                                                   review_at=datetime.now(UTC) + timedelta(days=14)), USER)
    await _went_by(store, entry_id, 15)
    await _unchanged(store)


async def test_a_message_with_a_picture_is_read_without_its_file_name(store):
    ctx = await _asked(SAID)
    entry_id = await _dated(store, await _keep(replace(ctx, allow_global_save=False), TEXT))        # Arslan's note then
    async with store() as db:
        await db.execute(update(ArslanMessage).values(content=f"{SAID}\n[图片: chart.png]"))
        await db.commit()
    assert (await _stored(entry_id))["confirmation_kind"] == "arslan_note"
    await _step(store)
    assert await _batch() == [entry_id]


async def test_a_pictures_file_name_is_not_what_he_said(store):
    entry_id = await _his(store)
    async with store() as db:
        await db.execute(update(ArslanMessage).values(content=f"What is this?\n{PICTURE_LINE}a\n{SAID}\n.png]"))
        await db.commit()
    await _unchanged(store)
    assert (await _stored(entry_id))["status"] == "active"


async def _edited(entry_id, text, **fields):
    row = await _stored(entry_id)
    async with repository() as repo:
        return await repo.revise(entry_id, row["version"], MemoryWrite(
            content=text, kind="experience", scope=GLOBAL, core="notes",
            review_at=datetime.fromisoformat(row["review_at"]), **fields), USER)


async def _carried(store, entry_id, days=15):
    """v0.1.67 kept Arslan's date through the user's edit."""
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=14)
        await db.commit()
    await _went_by(store, entry_id, days)


async def test_words_he_wrote_over_arslans_come_back_also_after_a_pause(store):
    entry_id = await _dated(store, await _keep(_ctx(), ARSLANS[0]), 0)
    await _edited(entry_id, TEXT)
    async with repository() as repo:
        await repo.set_status(entry_id, 2, "paused", USER)
        await repo.set_status(entry_id, 3, "active", USER)
    await _carried(store, entry_id)
    await _step(store)
    assert await _batch() == [entry_id]


async def test_a_proposal_he_turned_down_is_not_his_version(store):
    entry_id = await _dated(store, await _keep(_ctx(), ARSLANS[0]), 0)
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0] + " or two", external=True)
    async with repository() as repo:
        await repo.resolve_proposal((await repo.db.scalars(select(MemoryProposal))).one().id, accept=False, actor=USER)
    await _edited(entry_id, TEXT)
    await _carried(store, entry_id)
    await _step(store)
    assert await _batch() == [entry_id]


@pytest.mark.parametrize("how", ["only its use", "a full stop", "his yes to Arslan's edit", "Arslan's own edit"])
async def test_a_version_of_his_with_arslans_words_does_not_count(store, how):
    entry_id = await _dated(store, await _keep(_ctx(), ARSLANS[0]), 0)
    if how == "only its use":
        await _edited(entry_id, ARSLANS[0], use_policy="cloud_allowed")
    elif how == "a full stop":
        await _edited(entry_id, ARSLANS[0].upper() + ".")
    else:
        waits = how.startswith("his yes")
        await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0] + " or two", external=waits)
        if waits:
            await _accept(store, entry_id)
    assert (await _stored(entry_id))["version"] == 2
    await _carried(store, entry_id)
    await _unchanged(store)


# ── what the record can't show ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("gone", ["the conversation", "the message", "the source", "another speaker"])
async def test_a_note_whose_message_is_gone_stays_out(store, gone):
    entry_id = await _his(store)
    async with store() as db:
        if gone == "the source":                          # an undone turn, of a note something else backs too
            await db.execute(sa.delete(MemorySource).where(MemorySource.entry_id == entry_id))
        elif gone == "another speaker":
            await db.execute(update(ArslanMessage).values(role="arslan"))
        elif gone == "the message":
            await db.execute(sa.delete(ArslanMessage))
        else:
            await db.execute(update(ArslanMessage).values(conversation_id="other"))
        await db.commit()
    await _unchanged(store)


_LONG = "[" * 100_000
#: What stands in the record of his first note instead; none of it was ever written by the app.
DAMAGE = [
    ("memory_entries SET review_at = ?", "soon"), ("memory_entries SET review_at = ?", b"\xff"),
    ("memory_entries SET review_at = ?", "0001-01-05T00:00:00"), ("memory_entries SET review_at = ?", 5),
    ("memory_entries SET review_at = ?", "2026-01-05T00:00:00+02:00"),
    ("memory_entries SET expires_at = ?", "later"), ("memory_entries SET normalized_hash = ?", b"\xff\xfe"),
    ("memory_entries SET normalized_hash = CAST(? AS TEXT)", b"\xff\xfe"),
    ("memory_entries SET scope_id = CAST(? AS TEXT)", b"\xff\xfe"),
    ("memory_revisions SET content = ?", b"secret words"), ("memory_revisions SET content = CAST(? AS TEXT)", b"secret \xff"),
    ("memory_revisions SET created_at = ?", "then"),
    ("memory_sources SET source_ref = ?", "{"), ("memory_sources SET source_ref = ?", "[1]"),
    ("memory_sources SET source_ref = ?", '{"message_id": [1], "conversation_id": "talk-task-a"}'),
    ("memory_sources SET source_ref = ?", '{"message_id": 99999999999999999999999, "conversation_id": "talk-task-a"}'),
    ("memory_sources SET source_ref = ?", '{"message_id": 1, "conversation_id": ["secret words"]}'),
    ("memory_sources SET source_ref = ?", _LONG),
    ("arslan_messages SET content = CAST(? AS TEXT)", b"secret \xff"), ("arslan_messages SET content = ?", b"secret words"),
]


@pytest.mark.parametrize(("damage", "value"), DAMAGE, ids=[str(n) for n in range(len(DAMAGE))])
async def test_what_cannot_be_read_stays_out_and_stops_nothing(store, caplog, damage, value):
    """The other notes come back. The log names the kind of error, and no stored word."""
    broken = await _his(store)
    whole = await _his(store, says=SAYS[1][0].format(SAYS[1][1]), text=SAYS[1][1])
    where = f"{'id' if 'entries' in damage else 'entry_id'} = '{broken}'" if "memory" in damage else "id = 1"
    async with store.kw["bind"].begin() as conn:
        await conn.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
        await conn.exec_driver_sql(f"UPDATE {damage} WHERE {where}", (value,))
    raw = "SELECT id, CAST(review_at AS BLOB), version, brought_back FROM memory_entries WHERE id = ?"
    async with store.kw["bind"].begin() as conn:
        before = (await conn.exec_driver_sql(raw, (broken,))).all()
        await conn.run_sync(upgrade_sync)
        assert (await conn.exec_driver_sql(raw, (broken,))).all() == before
        assert (await conn.exec_driver_sql(raw, (whole,))).one()[1:] == (None, 1, 1)
    assert "secret" not in caplog.text and "xff" not in caplog.text
    for record in caplog.records:
        assert record.exc_info is None


async def test_the_log_says_how_many_could_not_be_read(store, caplog):
    await _his(store)
    async with store.kw["bind"].begin() as conn:
        await conn.exec_driver_sql("UPDATE memory_revisions SET content = ?", (b"secret words",))
        await conn.run_sync(upgrade_sync)
    [line] = [record.getMessage() for record in caplog.records if "0112" in record.getMessage()]
    assert "1 of the dated notes" in line and "Error" in line


@pytest.mark.parametrize("fault", ["a write", "an import"])
async def test_a_fault_that_is_no_damaged_record_undoes_the_step(store, monkeypatch, fault):
    """It isn't recorded as done then: the next start does it. A failing write may have rolled the others back."""
    ids = [await _his(store, says=says.format(text), text=text) for says, text in SAYS]
    if fault == "a write":
        async with store.kw["bind"].begin() as conn:
            await conn.exec_driver_sql(f"CREATE TRIGGER full BEFORE UPDATE ON memory_entries WHEN OLD.id = '{ids[1]}' "
                                       "BEGIN SELECT RAISE(ROLLBACK, 'disk full'); END")
    else:
        monkeypatch.setitem(sys.modules, "server.orchestrator.arslan", None)
    before = await _state(store)
    with pytest.raises((sa.exc.DBAPIError, ImportError)):
        await _step(store)
    assert await _state(store) == before
    async with store.kw["bind"].begin() as conn:
        await conn.exec_driver_sql("DROP TRIGGER IF EXISTS full")
    monkeypatch.undo()


async def test_arslans_wording_of_what_he_asked_stays_out(store):
    ctx = await _asked(SAID)
    await _dated(store, await _keep(ctx, "The user wants every report in German since Arslan 0.1.60"))
    await _unchanged(store)


# ── what he decided since ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("since", ["deleted", "replaced", "turned off", "his own date", "expired", "waits"])
async def test_what_he_decided_since_stands(store, since, days):
    entry_id = await _his(store, days)
    version = (await _stored(entry_id))["version"]
    if since == "deleted":
        async with repository() as repo:
            await repo.delete_entry(entry_id, version, USER)
    elif since == "replaced":
        async with store() as db:
            await db.execute(update(MemoryEntry).values(status="superseded"))
            await db.commit()
    elif since == "turned off":
        async with repository() as repo:
            await repo.set_status(entry_id, version, "paused", USER)
    elif since == "waits":
        async with store() as db:
            await db.execute(update(MemoryEntry).values(status="proposed"))
            await db.commit()
    else:
        async with store() as db:
            entry = await db.get(MemoryEntry, entry_id)
            if since == "expired":
                entry.expires_at = datetime.utcnow() - timedelta(hours=1)
            else:
                entry.review_at -= timedelta(days=1)
            await db.commit()
    await _unchanged(store)
    assert await _batch() == []


@pytest.mark.parametrize("how", ["an edit", "a contradiction"])
@pytest.mark.parametrize("days", [5, 15])
async def test_a_note_with_a_correction_waiting_stays_out(store, how, days):
    """And its card stays as it is. A date still ahead goes as for any other: the note is in use beside the card."""
    entry_id = await _his(store, 0)
    if how == "an edit":
        await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0], external=True)
    else:
        async with repository() as repo:
            await repo.place(SimpleNamespace(id=entry_id, version=1, relation="contradicts"),
                             MemoryWrite(content=ARSLANS[0], kind="experience", scope=GLOBAL), _ctx().actor("host"))
    await _dated(store, entry_id, days)
    await _step(store)
    assert await _batch() == [] and ((await _stored(entry_id))["review_at"] is None) == (days == 5)
    async with store() as db:
        assert (await db.scalars(select(MemoryProposal.status))).all() == ["pending"]


@pytest.mark.parametrize("kind", ["experience", "preference"])
async def test_a_request_for_the_same_words_that_waits_keeps_them_out(store, kind):
    entry_id = await _his(store)
    waiting = await _copy(store, entry_id, status="proposed", kind=kind)
    await _step(store)
    assert await _batch() == [] and (await _stored(waiting))["status"] == "proposed"


async def test_words_he_replaced_with_others_are_judged_as_they_stand(store):
    """His words went when Arslan's took their place, at his yes: Arslan's date is on Arslan's words."""
    entry_id = await _his(store, 0)
    await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0], external=True)
    await _accept(store, entry_id)
    await _carried(store, entry_id)
    await _unchanged(store)


# ── several notes with the same words ──────────────────────────────────────────────────────────────────────────────

async def _copy(store, entry_id, **values):
    """A second note with the same words, as Arslan makes one in a chat that can't see the first."""
    async with store() as db:
        first = await db.get(MemoryEntry, entry_id)
        words = {"normalized_hash": first.normalized_hash, "kind": first.kind, "dedup_key": None}
    other = await _keep(_ctx("task-b"), ARSLANS[1])
    async with store() as db:
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == other).values(**{**words, **values}))
        await db.commit()
    return other


async def test_of_two_that_left_his_own_comes_back(store):
    """Not the newer one, as at first: Arslan's copy may be less free to be used, and then nothing was in use again."""
    old = await _his(store, 30)
    new = await _dated(store, await _copy(store, old, use_policy="never"))     # the row shows the old one: used more freely
    await _step(store)
    state = await _state(store)
    assert state[old]["brought_back"] and state[old]["review_at"] is None and state[new]["review_at"]
    async with repository() as repo:
        [row] = await repo.list_entries(brought_back=True)
        assert row["id"] == old and row["copies"] == 2 and row["brought_back"] and await _sent(TEXT)
        assert (await repo.delete_entries([(old, row["version"], 1)], USER)) == {"deleted": [], "left": [old]}
        assert (await repo.delete_entries([(row["id"], row["version"], 2)], USER)) == {"deleted": [row["id"]], "left": []}
    assert {row["status"] for row in (await _state(store)).values()} == {"deleted"}


@pytest.mark.parametrize("freer", ["his", "Arslan's"])
async def test_an_edit_of_that_row_changes_the_one_in_use(store, freer):
    """The row is the note that came back, also when Arslan's copy, still out, may be used more freely."""
    old = await _his(store, 30)
    copy = await _dated(store, await _copy(store, old))
    async with store() as db:
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == (copy if freer == "his" else old)).values(use_policy="never"))
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == (old if freer == "his" else copy)).values(
            use_policy="cloud_allowed"))
        await db.commit()
    await _step(store)
    async with repository() as repo:
        [row] = await repo.list_entries(brought_back=True)
        assert row["id"] == old and row["loosest_use"] == row["use_policy"]       # "Local only" by the note in use alone
        await repo.revise(row["id"], row["version"], MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL,
                                                                 use_policy="cloud_allowed"), USER)
    assert await _sent(OTHER) and not await _sent(TEXT) and await _batch() == []


async def test_a_request_whose_note_was_replaced_brings_no_copy_back(store):
    old = await _his(store, 40)
    copy = await _dated(store, await _copy(store, old), 30)
    async with store() as db:
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == old).values(status="superseded"))
        await db.commit()
    assert copy in await _state(store)
    await _unchanged(store)


async def _his_too(store, old, new):
    """The copy is from a request of his as well."""
    async with store() as db:
        for table in (MemoryRevision, MemorySource):
            [row] = await db.scalars(select(table).where(table.entry_id == old))
            values = {"content": row.content} if table is MemoryRevision else {"source_ref": row.source_ref}
            await db.execute(update(table).where(table.entry_id == new).values(**values))
        await db.commit()


async def test_of_two_of_his_the_newer_comes_back(store):
    old = await _his(store, 40)
    new = await _dated(store, await _copy(store, old), 20)
    await _his_too(store, old, new)
    await _step(store)
    assert (await _state(store))[new]["brought_back"] and not (await _state(store))[old]["brought_back"]


@pytest.mark.parametrize("live", ["Arslan's date ahead", "no date"])
async def test_words_in_use_anyway_need_nothing_back_and_stay_in_use(store, live):
    old = await _his(store, 30)
    new = await _copy(store, old)
    if live == "no date":
        async with store() as db:
            await db.execute(update(MemoryEntry).where(MemoryEntry.id == new).values(review_at=None))
            await db.commit()
    else:
        await _dated(store, new, 5)
    await _step(store)
    assert await _batch() == [] and (await _state(store))[new]["review_at"] is None


@pytest.mark.parametrize("status", ["paused", "quarantined"])
@pytest.mark.parametrize("kind", ["experience", "preference"])
async def test_words_he_turned_off_on_another_note_stay_off(store, kind, status):
    """Of any kind, as a delete counts. One set aside for his review counts too."""
    old = await _his(store, 30)
    await _copy(store, old, status=status, kind=kind)
    await _unchanged(store)


ELSEWHERE = [{"scope_kind": "project", "scope_id": "project-a"}, {"scope_kind": "domain", "scope_id": "project-a"},
             {"owner_id": "someone"}]


@pytest.mark.parametrize("where", ELSEWHERE)
async def test_what_he_decided_elsewhere_does_not_count_here(store, where):
    """A pause, a card, a note in use: each in another scope, or another owner's."""
    async with repository() as repo:
        repo.db.add(Project(id="project-a", name="A"))
    old = await _his(store, 30)
    for status in ("paused", "proposed", "active"):
        await _copy(store, old, status=status, review_at=None, **where)
    await _step(store)
    assert [key for key, row in (await _state(store)).items() if row["brought_back"]] == [old]


@pytest.mark.parametrize("scope", [("project", "project-b"), ("domain", "project-a")])
async def test_two_scopes_are_judged_apart(store, scope):
    """The words are in use in one; in the other his note had left."""
    async with repository() as repo:
        repo.db.add_all([Project(id="project-a", name="A"), Project(id="project-b", name="B")])
    old = await _his(store, 30)
    other = await _copy(store, old, review_at=None, scope_kind=scope[0], scope_id=scope[1])
    async with store() as db:
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == old).values(scope_kind="project", scope_id="project-a"))
        await db.commit()
    await _step(store)
    state = await _state(store)
    assert state[old]["brought_back"] and state[other]["brought_back"] is None


@pytest.mark.parametrize("other", [{"kind": "preference"}, {"scope_kind": "project", "scope_id": "project-b"},
                                   {"scope_kind": "domain", "scope_id": "project-a"}, {"owner_id": "someone"}])
async def test_his_words_come_back_in_each_place_he_asked_for_them(store, other):
    async with repository() as repo:
        repo.db.add_all([Project(id="project-a", name="A"), Project(id="project-b", name="B")])
    old = await _his(store, 30)
    async with store() as db:
        await db.execute(update(MemoryEntry).values(scope_kind="project", scope_id="project-a"))
        await db.commit()
    new = await _dated(store, await _copy(store, old, **{"scope_kind": "project", "scope_id": "project-a", **other}), 20)
    await _his_too(store, old, new)
    await _step(store)
    assert all(row["brought_back"] for row in (await _state(store)).values())


async def test_a_note_of_another_kind_in_use_is_another_note(store):
    old = await _his(store, 30)
    await _copy(store, old, review_at=None, kind="preference")
    await _step(store)
    assert (await _state(store))[old]["brought_back"]


@pytest.mark.parametrize("scope", [MemoryScope(kind="project", id="project-a"), MemoryScope(kind="project", id="project-b"),
                                   MemoryScope(kind="domain", id="project-a")])
async def test_words_he_deleted_in_a_project_come_back_elsewhere(store, scope):
    async with repository() as repo:
        repo.db.add_all([Project(id="project-a", name="A"), Project(id="project-b", name="B")])
    old = await _his(store)
    if scope != MemoryScope(kind="project", id="project-a"):             # his note is another place's
        async with store() as db:
            await db.execute(update(MemoryEntry).values(scope_kind="project", scope_id="project-a"))
            await db.commit()
    async with repository() as repo:
        other = await repo.create(MemoryWrite(content=TEXT, scope=scope), USER)
        await repo.delete_entry(other["id"], 1, USER)
    await _step(store)
    assert (await _state(store))[old]["brought_back"]


@pytest.mark.parametrize("days", [1, 13.5, 20, 60])
async def test_a_date_of_his_at_any_other_distance_is_his(store, days):
    entry_id = await _keep(await _asked(SAID), TEXT)
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=days)
        await db.commit()
    await _went_by(store, entry_id, days + 1)
    await _unchanged(store)


async def test_a_date_of_his_that_is_ahead_stays_and_holds_nothing_back(store):
    """On a copy of the words that is in use: it is his, and his other note need not come back."""
    old = await _his(store, 30)
    ahead = await _copy(store, old, review_at=datetime.utcnow() + timedelta(days=90))
    await _unchanged(store)
    assert ahead in await _state(store)


@pytest.mark.parametrize("newer", ["his own date", "Arslan's date"])
async def test_a_passed_date_of_his_on_any_copy_keeps_the_words_out(store, newer):
    old = await _his(store, 30)
    copy = await _dated(store, await _copy(store, old), 20)
    async with store() as db:
        (await db.get(MemoryEntry, copy if newer == "his own date" else old)).review_at -= timedelta(days=1)
        await db.commit()
    await _unchanged(store)


async def test_an_expiry_ahead_holds_nothing_back(store):
    entry_id = await _his(store)
    async with store() as db:
        await db.execute(update(MemoryEntry).values(expires_at=datetime.utcnow() + timedelta(days=90)))
        await db.commit()
    await _step(store)
    assert await _batch() == [entry_id]


async def test_words_he_deleted_on_another_note_stay_out(store):
    old = await _his(store)
    async with repository() as repo:                       # a preference of the same words, in the same scope
        other = await repo.create(MemoryWrite(content=TEXT, scope=GLOBAL), USER)
        await repo.delete_entry(other["id"], 1, USER)
    assert old in await _state(store)
    await _unchanged(store)


# ── the mark ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change", ["edited", "replaced", "turned off and on"])
async def test_a_change_takes_a_note_out_of_the_batch(store, change):
    entry_id = await _his(store)
    other = await _his(store, says=SAYS[1][0].format(SAYS[1][1]), text=SAYS[1][1])
    await _step(store)
    assert set(await _batch()) == {entry_id, other}
    async with repository() as repo:
        if change == "edited":
            await repo.revise(entry_id, 1, MemoryWrite(content=TEXT + " and French", kind="experience", scope=GLOBAL), USER)
        elif change == "turned off and on":
            await repo.set_status(entry_id, 1, "paused", USER)
            await repo.set_status(entry_id, 2, "active", USER)
    if change == "replaced":
        await _tool(_ctx(), "note", action="replace", set="notes", id=entry_id, text=ARSLANS[0])
    assert await _batch() == [other] and (await _stored(entry_id))["brought_back"] is False


async def test_nothing_else_sets_the_mark(store):
    entry_id = await _his(store)
    await _keep(await _asked(SAID), TEXT)                          # his words again bring it back themselves
    assert await _sent(TEXT) and (await _stored(entry_id))["brought_back"] is False and await _batch() == []


async def test_keep_all_takes_the_marks_and_leaves_the_notes(store, api):
    entry_id = await _his(store)
    await _step(store)
    before = (await _state(store))[entry_id]
    [row] = (await api.get("/api/v1/memory/entries", params={"brought_back": True})).json()
    assert row["id"] == entry_id and row["brought_back"] is True
    assert (await api.post("/api/v1/memory/brought-back/keep")).json() == {"kept": 1}
    assert (await api.get("/api/v1/memory/entries", params={"brought_back": True})).json() == []
    assert (await _state(store))[entry_id] == {**before, "brought_back": None} and await _sent(TEXT)


async def test_the_list_shows_the_batch_however_many_newer_notes_there_are(store, api):
    entry_id = await _his(store)
    await _step(store)
    await _keep(_ctx(), ARSLANS[0])
    first = (await api.get("/api/v1/memory/entries", params={"limit": 1})).json()
    assert [row["brought_back"] for row in first] == [False]
    assert [row["id"] for row in (await api.get("/api/v1/memory/entries",
                                                params={"limit": 1, "brought_back": True})).json()] == [entry_id]


async def test_delete_all_takes_what_was_shown_and_names_what_changed(store, api, monkeypatch):
    texts = [text for _, text in SAYS]
    ids = [await _his(store, says=says.format(text), text=text) for says, text in SAYS]
    await _step(store)
    shown = (await api.get("/api/v1/memory/entries", params={"brought_back": True})).json()
    assert {row["id"] for row in shown} == set(ids)
    async with repository() as repo:
        await repo.revise(ids[0], 1, MemoryWrite(content=texts[0] + "!!", kind="experience", scope=GLOBAL), USER)
        await repo.delete_entry(ids[1], 1, USER)                         # gone since, in another window
    async with store() as db:
        await db.execute(insert(Run).values(conversation_id="c", status="done", system_prompt="kept words"))
        await db.commit()
    cleared, execute = [], MemoryRepository._erase_all

    async def counted(self, entries):
        cleared.append(len(list(entries := list(entries))))
        return await execute(self, entries)
    monkeypatch.setattr(MemoryRepository, "_erase_all", counted)
    answer = await api.post("/api/v1/memory/entries/delete", json={"entries": [
        {"id": row["id"], "expected_version": row["version"], "expected_copies": row["copies"]} for row in shown]})
    assert answer.status_code == 200
    assert sorted(answer.json()["deleted"]) == sorted(ids[1:]) and answer.json()["left"] == [ids[0]]
    state = await _state(store)
    assert [state[i]["status"] for i in ids] == ["active", "deleted", "deleted"]
    async with store() as db:
        assert await db.scalar(select(Run.system_prompt)) is None
    assert cleared == [1]
    async with repository() as repo:                                     # and a deleted one, asked for as it is now
        now = [(ids[1], state[ids[1]]["version"], 1)]
        assert await repo.delete_entries(now, USER) == {"deleted": [ids[1]], "left": []}


async def test_keep_all_in_another_window_waits_while_a_delete_runs(store, tmp_path, monkeypatch):
    """Whichever comes first holds: nothing is kept between the delete's look at the mark and its write."""
    entry_id = await _his(store)
    await _step(store)
    look, tried = MemoryRepository._to_delete, []

    async def looks(self, *args):
        found = await look(self, *args)
        with closing(sqlite3.connect(tmp_path / "execution.db", timeout=0)) as other:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("UPDATE memory_entries SET brought_back = NULL")
            tried.append(True)
        return found
    monkeypatch.setattr(MemoryRepository, "_to_delete", looks)
    async with repository() as repo:
        assert await repo.delete_entries([(entry_id, 1, 1)], USER) == {"deleted": [entry_id], "left": []}
    async with repository() as repo:
        assert await repo.keep_brought_back() == {"kept": 0} and tried


@pytest.mark.parametrize("copy", [False, True])
async def test_a_delete_that_arrives_after_keep_all_deletes_nothing(store, api, copy):
    """Another window kept them; or one window with a slow server: Delete all, away, back, and Keep all."""
    entry_id = await _his(store, 30)
    if copy:
        await _dated(store, await _copy(store, entry_id))
    await _step(store)
    [row] = (await api.get("/api/v1/memory/entries", params={"brought_back": True})).json()
    on_its_way = {"entries": [{"id": row["id"], "expected_version": row["version"], "expected_copies": row["copies"]}]}
    assert (await api.post("/api/v1/memory/brought-back/keep")).json() == {"kept": 1}
    assert (await api.post("/api/v1/memory/entries/delete", json=on_its_way)).json() == {"deleted": [], "left": [row["id"]]}
    assert await _sent(TEXT)


async def test_a_batch_with_an_unknown_note_deletes_the_others(store, api):
    entry_id = await _his(store)
    await _step(store)
    answer = await api.post("/api/v1/memory/entries/delete", json={"entries": [
        {"id": "nowhere", "expected_version": 1}, {"id": entry_id, "expected_version": 1}]})
    assert answer.status_code == 200 and answer.json() == {"deleted": [entry_id], "left": ["nowhere"]}


async def test_keep_all_is_for_the_users_own_notes(store):
    entry_id = await _his(store)
    await _step(store)
    async with repository() as repo:
        assert await repo.keep_brought_back(owner_id="someone") == {"kept": 0}
    assert await _batch() == [entry_id]


async def test_a_batch_clears_the_run_prompts_once_and_is_recorded_for_backups(store, api, monkeypatch):
    ids = [await _his(store, says=says.format(text), text=text) for says, text in SAYS]
    await _step(store)
    statements, synced = [], []

    async def sync(db):
        synced.append(await db.scalar(select(sa.func.count()).where(MemoryEntry.status == "deleted")))
    monkeypatch.setattr("server.services.memory_deletion_ledger.sync", sync)
    engine = store.kw["bind"].sync_engine
    sa.event.listen(engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    answer = await api.post("/api/v1/memory/entries/delete",
                            json={"entries": [{"id": i, "expected_version": 1} for i in ids]})
    assert answer.json() == {"deleted": ids, "left": []}
    assert len([s for s in statements if s.startswith("UPDATE runs SET")]) == 1
    assert synced == [len(ids)]


async def test_only_the_user_deletes_a_batch(store):
    entry_id = await _his(store)
    async with repository() as repo:
        with pytest.raises(ValueError, match="user_confirmation_required"):
            await repo.delete_entries([(entry_id, 1, 1)], MemoryActor(origin="host"))


# ── learning after "Delete all" ────────────────────────────────────────────────────────────────────────────────────

TALKS = ["talk-task-a", "talk-task-b"]


async def _batch_from_two_chats(chat, monkeypatch):
    """Two of his notes that came back, each asked for in its own conversation; Arslan would notice both again."""
    store = chat.client.db_maker
    for _, text in SAYS[:2]:
        monkeypatch.setitem(NOTICES, text, ["Wants his reports in German"])
    ids = [await _dated(store, await _keep(await _asked(says.format(text), talk.removeprefix("talk-")), text))
           for talk, (says, text) in zip(TALKS, SAYS)]
    await _step(store)
    assert sorted(await _batch()) == sorted(ids)
    return store, ids, (await chat.client.get("/api/v1/memory/entries", params={"brought_back": True})).json()


async def test_after_delete_all_every_conversation_goes_on_learning_and_nothing_comes_back(chat, monkeypatch):
    """Each note goes as a single delete takes one: what was sent before teaches nothing, what is said after does."""
    store, ids, shown = await _batch_from_two_chats(chat, monkeypatch)
    early = await _asked(SAID)                                  # asked for once more, not handled before the delete
    said = datetime.utcnow()
    async with store() as db:                                   # a line of the recap as an older version wrote it
        db.add(ConversationEvent(conversation_id=TALKS[1], kind="memory", summary=TEXT[:24]))
        await db.commit()
        newest = await db.scalar(select(sa.func.max(ArslanMessage.id)))
    answer = await chat.client.post("/api/v1/memory/entries/delete", json={"entries": [
        {"id": row["id"], "expected_version": row["version"], "expected_copies": row["copies"]} for row in shown]})
    assert sorted(answer.json()["deleted"]) == sorted(ids) and answer.json()["left"] == []
    async with store() as db:
        kept = {row.entry_id: row for row in await db.scalars(select(MemorySuppression).where(
            MemorySuppression.source_kind == "stored_by_a_delete"))}
        assert {i: row.source_id for i, row in kept.items()} == {i: str(newest) for i in ids}
        assert {row.entry_id: row.created_at for row in await db.scalars(select(MemoryDeletion))} == {
            i: row.cutoff_at for i, row in kept.items()}
        assert (await db.scalars(select(ConversationEvent.summary))).all() == [""]
    with pytest.raises(MemoryError, match="memory_previously_deleted"):
        async with repository() as repo:
            await repo.create(MemoryWrite(content=TEXT, kind="experience", scope=GLOBAL), MemoryActor(
                origin="host", conversation_id=TALKS[0], source_message_id=early.source_message_id,
                explicit_save_ref=early.explicit_save_ref, allow_global_save=True, user_present=True, conversation_clean=True))
    late = await memory.add_message(TALKS[1], "user", "My reports, as always in German", said_at=said)
    with pytest.raises(MemoryError, match="memory_source_deleted"):
        async with repository() as repo:
            await repo.create(MemoryWrite(content="Wants his reports in German", scope=GLOBAL), MemoryActor(
                origin="extractor", conversation_id=TALKS[1], source_message_id=late))
    for talk, says, fact in zip(TALKS, ("I rent an allotment", "I play the cello"), ("Rents an allotment", "Plays the cello")):
        assert [line["content"] for line in await chat(says, talk)] == [fact]
        assert "0.1.60" not in chat.prompts[-1]
    assert not await _sent(TEXT)
    again = await _keep(await _asked(SAID), TEXT)               # asked for after it: saved, and no part of any batch
    assert await _sent(TEXT) and again not in ids
    await _step(store)
    state = await _state(store)
    assert await _batch() == [] and {state[i]["status"] for i in ids} == {"deleted"}


@pytest.mark.parametrize("kept", [False, True], ids=["undone", "kept"])
async def test_an_undone_delete_all_and_keep_all_stop_no_conversation(chat, monkeypatch, kept):
    """Undo in the 10 seconds means that nothing was sent (memory-brought-back.test.tsx), so nothing is a delete here."""
    store, ids, _ = await _batch_from_two_chats(chat, monkeypatch)
    if kept:
        assert (await chat.client.post("/api/v1/memory/brought-back/keep")).json() == {"kept": 2}
    before = await _state(store)
    for talk, says, fact in zip(TALKS, ("I rent an allotment", "I play the cello"), ("Rents an allotment", "Plays the cello")):
        assert fact in [line["content"] for line in await chat(says, talk)]
    after = await _state(store)
    assert {i: after[i] for i in ids} == before and sorted(await _batch()) == ([] if kept else sorted(ids))
    assert await _sent(TEXT)
    async with store() as db:
        assert (await db.scalars(select(MemorySuppression.source_kind))).all() == []


# ── the upgrade ────────────────────────────────────────────────────────────────────────────────────────────────────

def _database(connection):
    return next(row[2] for row in connection.exec_driver_sql("PRAGMA database_list") if row[1] == "main")


async def test_an_upgrade_from_v0167_runs_it_once_after_the_backup(store, tmp_path):
    """v0.1.67's last migration is 0110; its store has no column for the mark."""
    his, arslans = await _his(store), await _dated(store, await _keep(_ctx(), ARSLANS[0]))
    async with store.kw["bind"].connect() as conn:
        source = await conn.run_sync(_database)
    path = tmp_path / "profile" / "arslan.db"
    path.parent.mkdir()
    with closing(sqlite3.connect(source)) as old, closing(sqlite3.connect(path)) as new:
        old.backup(new)
        new.execute("ALTER TABLE memory_entries DROP COLUMN brought_back")
        new.execute("CREATE TABLE IF NOT EXISTS schema_version (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        new.execute("DELETE FROM schema_version")
        new.executemany("INSERT INTO schema_version VALUES (?, 'then')",
                        [(version,) for version, _ in runner.MIGRATIONS if version <= "0110"])
        new.commit()

    def boot():
        engine = sa.create_engine(f"sqlite:///{path}")
        try:
            with engine.begin() as conn:
                return runner.apply_pending(conn)
        finally:
            engine.dispose()
    assert "0112" in boot() and boot() == []
    [archive] = (path.parent / "backups").glob("upgrade-*.zip")
    assert "0110" in archive.name
    with closing(sqlite3.connect(path)) as db:
        rows = dict((row[0], row[1:]) for row in db.execute("SELECT id, review_at IS NULL, brought_back FROM memory_entries"))
    assert rows == {his: (1, 1), arslans: (0, None)}


def test_a_database_without_memory_is_left_alone(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_sync(conn)
        conn.exec_driver_sql("CREATE TABLE memory_entries (id TEXT PRIMARY KEY)")
        upgrade_sync(conn)
        assert [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(memory_entries)")] == ["id", "brought_back"]
    engine.dispose()
