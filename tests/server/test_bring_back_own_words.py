"""0112 (v0.1.68): notes with the user's own words lose the 14-day date once, and those that had left come back marked.

The notes are made by the ways that make them, then given the date and the age v0.1.67 would have left them with. The
mark (`brought_back`) ends with any change of the note, or with "Keep all"; "Delete all" is the ordinary delete.
"""
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy import insert, select, update

from arslan.companion.memory import MemoryActor, MemoryWrite
from server.db.companion_models import MemoryEntry, MemorySource
from server.db.migrations import runner
from server.db.migrations.versions._0112_bring_back_own_words import upgrade_sync
from server.db.models import ArslanMessage, MemoryProposal, Run
from server.services import task_context
from server.services.memory_repository import MemoryRepository, repository
from tests.server.test_companion_api import api as _api
from tests.server.test_own_note_edit import GLOBAL, USER, _accept, _ctx, _stored, store as _store
from tests.server.test_own_words_no_expiry import ARSLANS, HIS_SALARY, OTHER, SAYS, _keep, _learn, _sent, _tool, _went_by

store, api = _store, _api          # the fixtures
SAID, TEXT = SAYS[0][0].format(SAYS[0][1]), SAYS[0][1]


async def _asked(store, says):
    """The context of a turn in which the user typed `says`, with the message it stored."""
    ctx = _ctx()
    async with store() as db:
        message = ArslanMessage(conversation_id=ctx.conversation_id, role="user", content=says)
        db.add(message)
        await db.commit()
        digest = task_context.explicit_save_digest(says)
        return replace(ctx, explicit_save_digest=digest, source_message_id=message.id,
                       explicit_save_ref=f"message:{message.id}" if digest else None, allow_global_save=True)


async def _dated(store, entry_id, days=15):
    """The date v0.1.67 put on it when it was written, `days` ago."""
    async with store() as db:
        entry = await db.get(MemoryEntry, entry_id)
        entry.review_at = entry.created_at + timedelta(days=14)
        await db.commit()
    await _went_by(store, entry_id, days)
    return entry_id


async def _his(store, days=15, says=SAID, text=TEXT):
    return await _dated(store, await _keep(await _asked(store, says), text), days)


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
    ctx = await _asked(store, says.format(text))
    entry_id = await _dated(store, await (_keep if way == "a note in view" else _learn)(ctx, text))
    assert not await _sent(text)
    before = (await _state(store))[entry_id]
    await _step(store)
    assert await _sent(text) and await _batch() == [entry_id]
    assert (await _state(store))[entry_id] == {**before, "review_at": None, "brought_back": before["version"]}


async def test_the_step_again_changes_nothing(store):
    await _his(store)
    await _dated(store, await _keep(_ctx(), ARSLANS[0]))
    await _step(store)
    await _unchanged(store)


@pytest.mark.parametrize("days", [5, 15])
@pytest.mark.parametrize("text", ARSLANS)
async def test_what_arslan_wrote_keeps_its_date(store, text, days):
    """Also in a turn in which the user asked to keep other words, and after his yes to it."""
    note = await _dated(store, await _keep(await _asked(store, SAID), text), days)
    learning = await _learn(await _asked(store, SAID), text + "!!")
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
    entry_id = await _learn(await _asked(store, says.format(text)), text)
    async with repository() as repo:
        proposal = await repo.db.scalar(select(MemoryProposal.id).where(MemoryProposal.target_entry_id == entry_id))
        await repo.resolve_proposal(proposal, accept=True, actor=USER, sensitive_acknowledged=True)
    assert (await _stored(entry_id))["confirmation_kind"] == "user_form"
    await _dated(store, entry_id)
    await _step(store)
    assert await _batch() == [entry_id]


@pytest.mark.parametrize("dated_from", ["the proposal", "the yes"])
async def test_arslans_date_on_an_edit_is_known_too(store, dated_from):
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
    await _went_by(store, entry_id, 15)
    await _step(store)
    assert await _batch() == [entry_id]


async def test_a_date_he_set_two_weeks_out_is_his(store):
    async with repository() as repo:
        entry_id = (await repo.create(MemoryWrite(content=OTHER, kind="experience", scope=GLOBAL), USER))["id"]
        await repo.revise(entry_id, 1, MemoryWrite(content=TEXT, kind="experience", scope=GLOBAL,
                                                   review_at=datetime.now(UTC) + timedelta(days=14)), USER)
    await _went_by(store, entry_id, 15)
    await _unchanged(store)


async def test_a_message_with_a_picture_is_read_without_its_file_name(store):
    ctx = await _asked(store, SAID)
    entry_id = await _dated(store, await _keep(replace(ctx, allow_global_save=False), TEXT))        # Arslan's note then
    async with store() as db:
        await db.execute(update(ArslanMessage).values(content=f"{SAID}\n[图片: chart.png]"))
        await db.commit()
    assert (await _stored(entry_id))["confirmation_kind"] == "arslan_note"
    await _step(store)
    assert await _batch() == [entry_id]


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


@pytest.mark.parametrize("how", ["only its use", "his yes to Arslan's edit", "Arslan's own edit"])
async def test_a_version_of_his_with_arslans_words_does_not_count(store, how):
    entry_id = await _dated(store, await _keep(_ctx(), ARSLANS[0]), 0)
    if how == "only its use":
        await _edited(entry_id, ARSLANS[0], use_policy="cloud_allowed")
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


@pytest.mark.parametrize("damage", ["memory_sources SET source_ref = '{'", "memory_sources SET source_ref = '[1]'",
                                    "memory_revisions SET created_at = 'then'", "memory_entries SET review_at = 'soon'",
                                    "memory_entries SET review_at = '2026-01-01T00:00:00+00:00'"])
async def test_what_cannot_be_read_stays_out_and_stops_nothing(store, damage):
    await _his(store)
    async with store.kw["bind"].begin() as conn:
        await conn.exec_driver_sql(f"UPDATE {damage}")
        raw = "SELECT id, review_at, version FROM memory_entries"
        before = (await conn.exec_driver_sql(raw)).all()
        await conn.run_sync(upgrade_sync)
        assert (await conn.exec_driver_sql(raw)).all() == before


async def test_arslans_wording_of_what_he_asked_stays_out(store):
    ctx = await _asked(store, SAID)
    await _dated(store, await _keep(ctx, "The user wants every report in German since Arslan 0.1.60"))
    await _unchanged(store)


async def test_a_message_that_says_the_words_without_asking_does_not_count(store):
    """A headless turn stores its instruction as a message, and no request of the user's with it."""
    ctx = replace(await _asked(store, SAID), explicit_save_digest=None, explicit_save_ref=None)
    await _dated(store, await _keep(ctx, TEXT))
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
        words, kind = first.normalized_hash, first.kind
    other = await _keep(_ctx("task-b"), ARSLANS[1])
    async with store() as db:
        await db.execute(update(MemoryEntry).where(MemoryEntry.id == other).values(
            normalized_hash=words, kind=kind, dedup_key=None, **values))
        await db.commit()
    return other


async def test_of_two_that_left_the_newer_comes_back(store):
    old = await _his(store, 30)
    new = await _dated(store, await _copy(store, old, use_policy="never"))     # the row shows the old one: used more freely
    await _step(store)
    state = await _state(store)
    assert state[new]["brought_back"] and state[new]["review_at"] is None and state[old]["review_at"]
    async with repository() as repo:
        [row] = await repo.list_entries(brought_back=True)
        assert row["id"] == old and row["copies"] == 2 and row["brought_back"]
        assert (await repo.delete_entries([(old, row["version"], 1)], USER)) == {"deleted": [], "left": [old]}
        assert (await repo.delete_entries([(row["id"], row["version"], 2)], USER)) == {"deleted": [row["id"]], "left": []}
    assert {row["status"] for row in (await _state(store)).values()} == {"deleted"}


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


async def test_words_he_turned_off_on_another_note_stay_off(store):
    old = await _his(store, 30)
    await _copy(store, old, status="paused")
    await _unchanged(store)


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
    await _keep(await _asked(store, SAID), TEXT)                          # his words again bring it back themselves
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


async def test_a_batch_clears_the_run_prompts_once_and_is_recorded_for_backups(store, api, monkeypatch):
    ids = [await _his(store, says=says.format(text), text=text) for says, text in SAYS]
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
    assert boot() == ["0112"] and boot() == []
    [archive] = (path.parent / "backups").glob("upgrade-*.zip")
    assert "0110" in archive.name and "0112" in archive.name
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
