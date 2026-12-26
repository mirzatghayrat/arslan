"""The butler's records (docs/specs/2026-12-23-butler.md, 3.1): what happened to the app itself, in `app_events`, and
its three counts. Records only: no text, and never in the way of what they record."""
import asyncio
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from scripts import butler_counts
from server.db.migrations import runner
from server.db.migrations.versions._0116_app_events import upgrade_sync
from server.db.models import AppEvent, ApprovalEvent, Run
from server.services import app_events, approvals, background_jobs, background_tasks, backup, desktop_status, run_redact, sub_sessions
from tests.server.test_note_origin import ARCHIVE, _boot, _unpack

SENTENCE = "Send the invoice to Anna"
RESIDENT = Path(__file__).resolve().parents[2] / "desktop/src-tauri/src/resident.rs"


@pytest.fixture(autouse=True)
async def _fresh():
    desktop_status._reset_for_tests()
    background_jobs._reset_for_tests()
    yield
    await app_events._reset_for_tests()
    desktop_status._reset_for_tests()
    background_jobs._reset_for_tests()


async def written() -> None:
    """Everything in line until now is in the database."""
    done = app_events.submit(lambda db: asyncio.sleep(0))
    if done is not None:
        await done


async def rows(maker, *kinds) -> list[AppEvent]:
    await written()
    async with maker() as db:
        query = select(AppEvent).order_by(AppEvent.id)
        return list((await db.scalars(query.where(AppEvent.kind.in_(kinds)) if kinds else query)).all())


async def crash() -> None:
    """The process is killed: nothing more is written."""
    await written()
    await app_events._reset_for_tests()


# -- the table -------------------------------------------------------------------------------------------------------

def _columns(path) -> dict[str, str]:
    with closing(sqlite3.connect(path)) as db:
        return {row[1]: row[2] for row in db.execute("PRAGMA table_info(app_events)")}


async def test_no_column_can_hold_a_sentence(execution_db, tmp_path):
    """Read from the schema, so a column added later is asked too."""
    path = tmp_path / "execution.db"
    columns = _columns(path)
    assert set(columns.values()) <= {"INTEGER", "DATETIME", "BOOLEAN"} | {
        kind for kind in columns.values() if kind.startswith("VARCHAR(")}, "no TEXT, no JSON"
    texts = [name for name, kind in columns.items() if kind.startswith("VARCHAR(")]
    assert len(texts) == 6
    with closing(sqlite3.connect(path)) as db:
        for name in texts:
            for value in (SENTENCE, "a" * 101, "caf\u00e9", "two\nlines"):
                row = {"at": "2026-12-24 10:00:00.000000", "kind": "mac_slept"} | {name: value}
                with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                    db.execute(f"INSERT INTO app_events ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                               list(row.values()))


def test_every_kind_and_word_fits_its_column():
    for kind, words in app_events.KINDS.items():
        assert all(re.fullmatch(r"[a-z_]{1,20}", text) for text in (kind, *words))
    assert {kind for kind, _ in app_events.FROM_SHELL} <= set(app_events.KINDS)
    assert all(not word or word in app_events.KINDS[kind] for kind, word in app_events.FROM_SHELL)


async def test_the_migration_makes_the_table_a_new_database_has(execution_db, tmp_path):
    def shape(path):
        with closing(sqlite3.connect(path)) as db:
            checks = db.execute("SELECT sql FROM sqlite_master WHERE name = 'app_events'").fetchone()[0]
            return (db.execute("PRAGMA table_info(app_events)").fetchall(),
                    sorted(row[1] for row in db.execute("PRAGMA index_list(app_events)")),
                    sorted(re.findall(r"CONSTRAINT (\w+) CHECK \((.+?'\))\)?", checks)), "AUTOINCREMENT" in checks)
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        upgrade_sync(connection)
        upgrade_sync(connection)
    engine.dispose()
    assert shape(tmp_path / "old.db") == shape(tmp_path / "execution.db")


async def test_either_lane_may_bring_its_migration_first(tmp_path):
    """0115 is another lane's: a database that ran 0116 takes it later, and one that ran it takes 0116."""
    def fake(connection):
        connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS another_lane (id INTEGER PRIMARY KEY)")
    registered = list(runner.MIGRATIONS)
    ours = [one for one in registered if one[0] <= "0116" and one[0] != "0115"]
    both = sorted([*ours, ("0115", fake)], key=lambda one: one[0])
    without = [one for one in both if one[0] != "0116"]
    for first in (ours, without):
        engine = sa.create_engine(f"sqlite:///{tmp_path / f'{len(first)}{first is ours}.db'}")
        try:
            for registry in (first, both):
                runner.MIGRATIONS[:] = registry
                with engine.begin() as connection:
                    connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY)")
                    connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS schema_version "
                                               "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
                    for done, _ in (one for one in ours if one[0] < "0115"):
                        connection.exec_driver_sql(
                            f"INSERT OR IGNORE INTO schema_version VALUES ('{done}', '2026-12-24')")
                    applied = runner.apply_pending(connection)
            with engine.connect() as connection:
                have = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master")}
                assert applied == ["0115" if first is ours else "0116"]
                assert {"app_events", "another_lane"} <= have
        finally:
            runner.MIGRATIONS[:] = registered
            engine.dispose()


@pytest.mark.parametrize("way", ["upgraded", "restored"])
async def test_a_v0167_store_gets_the_table_and_starts(tmp_path, monkeypatch, way):
    if way == "upgraded":
        path = _unpack(tmp_path / "profile")
    else:
        path = tmp_path / "restored" / "arslan.db"
        backup.restore(ARCHIVE, path.parent)
    await _boot(path)
    assert "kind" in _columns(path)


# -- the server's starts and stops -----------------------------------------------------------------------------------

async def test_a_start_tells_how_the_run_before_it_ended(execution_db, monkeypatch):
    """A stop of its own, none, and the Mac started in between."""
    boot = {"id": "A-1"}
    monkeypatch.setattr(app_events, "boot_id", lambda: boot["id"])
    from server import config
    settings = config.settings
    monkeypatch.setattr(config, "settings", replace(settings, app_version="0.1.67"))
    await app_events.start()
    await app_events.stop()                                         # a graceful stop
    monkeypatch.setattr(config, "settings", replace(settings, app_version="0.1.68"))
    await app_events.start()
    await crash()                                                   # killed, on a Mac that went on
    await app_events.start()
    assert await app_events.report("server_stopping", "", "quit")   # the shell said so, then killed it
    await crash()
    boot["id"] = "B-2"
    await app_events.start()
    await crash()
    boot["id"] = "C-3"
    await app_events.start()                                        # the power went
    starts = await rows(execution_db, "server_started")
    assert [(row.word, row.version_before, row.version, row.mac_started) for row in starts] == [
        ("first", None, "0.1.67", None), ("own_stop", "0.1.67", "0.1.68", False), ("no_stop", "0.1.68", "0.1.68", False),
        ("own_stop", "0.1.68", "0.1.68", True), ("no_stop", "0.1.68", "0.1.68", True)]
    assert [row.word for row in await rows(execution_db, "server_stopping")] == ["asked", "quit"]


async def test_a_quit_after_an_update_was_installed_is_the_updates(execution_db):
    await app_events.start()
    assert await app_events.report("update_looked", "0.1.69-beta.1", "found")
    assert await app_events.report("update_installed", "0.1.69-beta.1", "")
    assert await app_events.report("server_stopping", "", "quit")
    assert not await app_events.report("server_stopping", "", "quit"), "one stop per start"
    assert [(row.kind, row.word, row.version) for row in await rows(execution_db)][1:] == [
        ("update_looked", "found", "0.1.69-beta.1"), ("update_installed", None, "0.1.69-beta.1"),
        ("server_stopping", "update", None)]


async def test_the_id_of_the_macs_start_is_read():
    assert re.fullmatch(r"[0-9A-Fa-f-]{36}", app_events.boot_id() or "")
    assert app_events.boot_id() == app_events.boot_id()


# -- the Mac's sleep -------------------------------------------------------------------------------------------------

class Clocks:
    """The two raw clocks of a Mac, and what moves them."""

    def __init__(self, monkeypatch):
        self.uptime, self.runs_on = 1000.0, 1000.0
        monkeypatch.setattr(time, "CLOCK_UPTIME_RAW", "still", raising=False)
        monkeypatch.setattr(time, "CLOCK_MONOTONIC_RAW", "on", raising=False)
        monkeypatch.setattr(time, "clock_gettime", lambda which: self.uptime if which == "still" else self.runs_on)
        monkeypatch.setattr(app_events.sys, "platform", "darwin")

    def awake(self, seconds):
        self.uptime, self.runs_on = self.uptime + seconds, self.runs_on + seconds

    def asleep(self, seconds):
        self.runs_on += seconds


async def _looks(monkeypatch, between: list) -> list[dict]:
    """The watch, with one of `between` happening while it waits for each look."""
    noted, left = [], list(between)

    async def wait(_seconds):
        if not left:
            raise asyncio.CancelledError
        left.pop(0)()
    monkeypatch.setattr(app_events.asyncio, "sleep", wait)
    monkeypatch.setattr(app_events, "note", lambda kind, **row: noted.append({"kind": kind, **row}))
    with pytest.raises(asyncio.CancelledError):
        await app_events._watch_sleep()
    return noted


async def test_a_gap_between_the_clocks_is_one_sleep(monkeypatch):
    clocks = Clocks(monkeypatch)
    began = datetime.utcnow()
    [slept] = await _looks(monkeypatch, [lambda: clocks.awake(5), lambda: (clocks.awake(2), clocks.asleep(3600)),
                                         lambda: clocks.awake(5), lambda: clocks.awake(5)])
    assert slept["kind"] == "mac_slept"
    assert slept["until"] - slept["at"] == timedelta(hours=1)
    assert abs((slept["until"] - began).total_seconds()) < 5


async def test_a_busy_server_and_a_changed_system_time_are_no_sleep(monkeypatch):
    clocks = Clocks(monkeypatch)
    assert await _looks(monkeypatch, [
        lambda: clocks.awake(40),                                                   # the loop stood still
        lambda: monkeypatch.setattr(time, "time", lambda: 99_999_999_999.0),        # the clock on the wall was set
        lambda: (clocks.awake(5), clocks.asleep(3)),                                # too short to be one
        lambda: (clocks.awake(5), clocks.asleep(9))]) == []


async def test_a_stall_between_the_two_readings_is_no_sleep(monkeypatch):
    """The process loses its turn after it read the one clock and before it reads the other."""
    clocks, stall = Clocks(monkeypatch), []

    def read(which):
        if which == "on" and stall:
            clocks.awake(stall.pop())
        return clocks.uptime if which == "still" else clocks.runs_on
    monkeypatch.setattr(time, "clock_gettime", read)
    assert await _looks(monkeypatch, [lambda: stall.append(40), lambda: clocks.awake(5), lambda: clocks.awake(5)]) == []


# -- jobs, and commands of the last run ------------------------------------------------------------------------------

async def _job(execution_db, monkeypatch, execute, cid="conv-1"):
    async def nothing(*args, **kwargs):
        return ""
    for name in ("_write_down", "_never_began", "_report", "_report_to_project"):
        monkeypatch.setattr(background_jobs, name, nothing)
    monkeypatch.setattr(background_jobs, "_execute", execute)
    return background_jobs.start_placed(cid, "Tidy the folder", [], (None, None), outside_seen=False)


async def test_a_job_is_recorded_from_its_queue_to_its_end(execution_db, monkeypatch):
    await app_events.start()

    async def execute(job):
        return "", "failed", "x"
    job = await _job(execution_db, monkeypatch, execute)
    await job.task
    told = await rows(execution_db, "job_queued", "job_started", "job_ended")
    assert [(row.kind, row.word, row.ref, row.conversation_id) for row in told] == [
        ("job_queued", None, job.job_id, "conv-1"), ("job_started", None, job.job_id, "conv-1"),
        ("job_ended", "blocked", job.job_id, "conv-1")]


@pytest.mark.parametrize("who, word", [("the user", "stopped"), ("the server's end", "cut")])
async def test_a_job_that_is_cancelled_says_by_whom(execution_db, monkeypatch, who, word):
    await app_events.start()
    began = asyncio.Event()

    async def execute(job):
        began.set()
        await asyncio.Event().wait()
    job = await _job(execution_db, monkeypatch, execute)
    await began.wait()
    if who == "the user":
        background_jobs.stop("conv-1", job.job_id)
    else:
        job.task.cancel()
    await job.task
    assert [row.word for row in await rows(execution_db, "job_ended")] == [word]


async def test_a_job_the_server_did_not_outlive_is_cut_at_the_next_start(execution_db):
    await app_events.start()
    for ref, kinds in {"job-1": ["job_queued", "job_started"], "job-2": ["job_queued", "job_started", "job_ended"],
                       "job-3": ["job_queued"], "goal-4": ["job_queued", "job_started", "job_ended", "job_queued"]}.items():
        for kind in kinds:
            app_events.note(kind, ref=ref, conversation_id="conv-1", word="done" if kind == "job_ended" else None)
    await crash()
    await app_events.start()
    await crash()
    await app_events.start()                    # once
    cut = [row for row in await rows(execution_db, "job_ended") if row.word == "cut"]
    assert sorted(row.ref for row in cut) == ["goal-4", "job-1", "job-3"]
    assert {row.conversation_id for row in cut} == {"conv-1"}


async def test_the_commands_of_the_last_run_are_recorded(execution_db, monkeypatch, tmp_path):
    file = tmp_path / "commands.json"
    file.write_text(json.dumps([{"id": "t3", "conversation_id": "conv-1", "run_id": 1, "command": SENTENCE},
                                {"id": "t4", "conversation_id": None, "run_id": 2, "command": SENTENCE},
                                {"id": "t6", "conversation_id": "conv-1", "run_id": 2, "adds": "skill:x"},
                                {"id": "t5", "conversation_id": "conv-1", "run_id": 3, "state": "exited"}]))
    monkeypatch.setattr(background_tasks, "_record_file", lambda: file)
    monkeypatch.setattr(background_tasks, "_write_records", lambda: None)
    monkeypatch.setattr(background_tasks, "_stop_group", lambda row: row["id"] == "t3")
    monkeypatch.setattr(background_tasks, "_left", [])
    await app_events.start()
    background_tasks.boot_sweep()
    assert [(row.ref, row.word, row.conversation_id) for row in await rows(execution_db, "command_left")] == [
        ("t3", "stopped", "conv-1"), ("t4", "gone", None)]


# -- notifications, and the shell's way in ---------------------------------------------------------------------------

def test_what_counts_as_raised_is_what_the_shell_makes_a_notification_of():
    arms = re.search(r"pub fn notification\(.+?_ => return None", RESIDENT.read_text(), re.S)[0]
    told = set()
    for kind, outcomes in re.findall(r'\("(\w+)", (_|Some\([^)]*\))\)', arms):
        told |= {(kind, word) for word in re.findall(r'"(\w+)"', outcomes)} or {(kind, None)}
    assert told == {*desktop_status.NOTIFIED, ("approval_needed", None), ("scheduled_paused", None)}


async def test_a_notification_is_followed_from_raised_to_clicked(execution_db):
    await app_events.start()
    shown = desktop_status.push("turn_finished", conversation_id="conv-1", outcome="ok", title=SENTENCE)
    held = desktop_status.push("approval_needed", conversation_id="conv-1")
    desktop_status.push("turn_finished", conversation_id="conv-1", outcome="cancelled")      # no notification
    desktop_status.push("lesson_learned", conversation_id="conv-1", summary=SENTENCE)
    assert await app_events.report("note_shown", str(shown["id"]), "")
    assert await app_events.report("note_held", str(held["id"]), "quiet_hours")
    assert await app_events.report("note_clicked", str(shown["id"]), "")
    assert not await app_events.report("note_clicked", str(shown["id"]), ""), "once"
    assert not await app_events.report("note_shown", "77", ""), "never raised"
    told = await rows(execution_db, "note_raised", "note_shown", "note_held", "note_clicked")
    assert [(row.kind, row.word, row.ref) for row in told] == [
        ("note_raised", "turn_finished", str(shown["id"])), ("note_raised", "approval_needed", str(held["id"])),
        ("note_shown", None, str(shown["id"])), ("note_held", "quiet_hours", str(held["id"])),
        ("note_clicked", None, str(shown["id"]))]
    assert {row.conversation_id for row in told} == {"conv-1"}


def test_an_id_is_not_given_again_after_a_restart():
    import subprocess
    import sys
    code = "from server.services import desktop_status as d; print(d.push('approval_needed')['id'])"
    first, second = (int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout)
                     for _ in range(2))
    assert second > first + desktop_status.MAX_EVENTS
    assert second < 2 ** 53, "the island reads it as a number"


@pytest.mark.parametrize("body", [
    {"kind": "job_ended", "word": "done"}, {"kind": "server_started"}, {"kind": "anything"}, {"word": "quit"}, {},
    {"kind": "note_shown", "id": SENTENCE}, {"kind": "note_shown", "id": ""}, {"kind": "note_shown", "id": 5},
    {"kind": "note_shown", "id": "5\n"}, {"kind": "note_held", "id": "5", "word": SENTENCE}, {"kind": "note_held", "id": "5"},
    {"kind": "note_shown", "id": "5", "text": SENTENCE}, {"kind": "note_shown", "id": "5", "conversation_id": "conv-1"},
    {"kind": "update_looked", "id": "0.1.69-anna", "word": "found"}, {"kind": "update_looked", "word": "found"},
    {"kind": "update_looked", "id": "0.1.69", "word": "failed"}, {"kind": "server_stopping", "word": "update"},
    {"kind": "server_stopping", "id": "1", "word": "quit"}])
async def test_the_way_in_takes_nothing_but_its_own_events(client, body):
    await app_events.start()
    answer = await client.post("/api/v1/desktop/event", json=body)
    assert answer.status_code == 422
    assert [row.kind for row in await rows(client.db_maker)] == ["server_started"]


async def test_the_way_in_asks_for_the_same_sign_in_as_the_list(client, monkeypatch):
    from server import auth
    body = {"kind": "server_stopping", "word": "quit"}
    await app_events.start()
    assert (await client.post("/api/v1/desktop/event", json=body)).json() == {"recorded": True}
    monkeypatch.setattr(auth, "active_token", lambda: "t0ken")
    for ask in (client.get("/api/v1/desktop/status"), client.post("/api/v1/desktop/event", json=body)):
        assert (await ask).status_code == 401
    answer = await client.post("/api/v1/desktop/event", json=body, headers={"Authorization": "Bearer t0ken"})
    assert answer.status_code == 200 and answer.json() == {"recorded": False}


async def test_a_shell_that_loops_tells_each_thing_once(execution_db):
    await app_events.start()
    event = desktop_status.push("approval_needed", conversation_id="conv-1")
    for _ in range(20):
        await app_events.report("note_clicked", str(event["id"]), "")
        await app_events.report("server_stopping", "", "quit")
    assert len(await rows(execution_db, "note_clicked", "server_stopping")) == 2


# -- how long a row stays --------------------------------------------------------------------------------------------

async def test_a_deleted_conversation_takes_its_rows_also_one_written_after(client):
    await app_events.start()
    for cid in ("conv-gone", "conv-stays"):
        app_events.note("job_queued", ref=f"job-{cid}", conversation_id=cid)
    app_events.note("mac_slept")
    await written()
    try:
        assert (await client.delete("/api/v1/conversations/conv-gone")).status_code == 200
        assert "conv-gone" not in [row.conversation_id for row in await rows(client.db_maker)]
        app_events.note("job_ended", word="stopped", ref="job-conv-gone", conversation_id="conv-gone")
        left = await rows(client.db_maker)
    finally:
        sub_sessions._deleted.discard("conv-gone")
    assert [(row.kind, row.conversation_id) for row in left] == [
        ("server_started", None), ("job_queued", "conv-stays"), ("mac_slept", None)]


async def test_the_retention_limit_takes_a_conversations_rows_and_ninety_days_the_rest(execution_db):
    now = datetime.utcnow()
    async with execution_db() as db:
        for days, cid in ((31, "conv-1"), (29, "conv-1"), (31, None), (91, None)):
            db.add(AppEvent(at=now - timedelta(days=days), kind="job_ended", word="done", ref=f"r{days}", conversation_id=cid))
        await db.commit()
    await run_redact.sweep(30)
    assert [(row.ref, row.conversation_id) for row in await rows(execution_db)] == [
        ("r29", "conv-1"), ("r31", None), ("r91", None)]
    await app_events.start()
    assert [row.ref for row in await rows(execution_db, "job_ended")] == ["r29", "r31"]


# -- recording is never in the way -----------------------------------------------------------------------------------

async def test_a_write_that_fails_stops_nothing_and_is_logged_without_its_values(execution_db, monkeypatch, caplog):
    await app_events.start()
    job_ran = []

    async def execute(job):
        job_ran.append(job.job_id)
        return "", "failed", "x"
    app_events.note("job_queued", ref=SENTENCE, conversation_id="conv-1")       # the table refuses it
    await (await _job(execution_db, monkeypatch, execute)).task
    app_events.note("mac_slept")
    assert [row.kind for row in await rows(execution_db)] == [
        "server_started", "job_queued", "job_started", "job_ended", "mac_slept"]
    assert job_ran and "a record was not written: IntegrityError" in caplog.text and SENTENCE not in caplog.text


async def test_nothing_is_recorded_and_nothing_fails_without_a_server(execution_db):
    app_events.note("mac_slept")
    app_events.note("no_such_kind")
    app_events.note("job_ended", word=SENTENCE)
    assert not await app_events.report("server_stopping", "", "quit")
    await app_events.stop()
    assert await rows(execution_db) == []


async def test_a_start_goes_on_when_its_record_cannot_be_written(execution_db, monkeypatch, caplog):
    async def broken(db):
        raise OSError(SENTENCE)
    monkeypatch.setattr(app_events, "_begin", broken)
    await app_events.start()
    app_events.note("mac_slept")
    assert [row.kind for row in await rows(execution_db)] == ["mac_slept"]
    assert "start not recorded: OSError" in caplog.text and SENTENCE not in caplog.text


async def test_a_stop_does_not_wait_for_a_database_that_is_held(execution_db, monkeypatch):
    monkeypatch.setattr(app_events, "STOP_S", 0.2)
    await app_events.start()
    began = asyncio.Event()

    async def held(db):
        began.set()
        await asyncio.Event().wait()
    app_events.submit(held)
    behind = app_events.submit(lambda db: asyncio.sleep(0))
    await began.wait()
    started = time.monotonic()
    await app_events.stop()
    assert time.monotonic() - started < 2.5               # the shipped STOP_S: 3 s
    assert behind.done() and behind.result() is None, "nobody waits for a write that never comes"


# -- the three counts ------------------------------------------------------------------------------------------------

async def test_the_counts_on_an_invented_store(execution_db, tmp_path, capsys):
    now = datetime.utcnow().replace(microsecond=0)

    def ago(hours):
        return now - timedelta(hours=hours)

    def card(hours, by, decision, waited):
        return ApprovalEvent(created_at=ago(hours), kind="command", target=SENTENCE, detail=SENTENCE, mode="ask",
                             conversation_id="conv-1", decided_by=by, decision=decision, wait_ms=waited)
    async with execution_db() as db:
        db.add_all([card(30, "expired", "expired", 1_800_000), card(29, "user", "allow", 5_000),
                    card(28, "turn_stopped", "stopped", 9_000), card(27, "server_stopped", "stopped", None),
                    card(0, "open", "open", None), card(26, "away", "expired", None)])
        for hours, status in ((50, "interrupted"), (39, "interrupted"), (38, "recorded"), (19, "interrupted"),
                              (18, "interrupted"), (9, "interrupted")):
            db.add(Run(conversation_id="conv-1", user_message=SENTENCE, started_at=ago(hours), status=status, kind="host"))
        for row in (AppEvent(at=ago(40), kind="server_started", word="first"),
                    AppEvent(at=ago(31), kind="server_stopping", word="update"),
                    AppEvent(at=ago(30), kind="server_started", word="own_stop", mac_started=False),
                    AppEvent(at=ago(30), kind="job_ended", word="cut", ref="job-1"),
                    AppEvent(at=ago(20), kind="server_started", word="no_stop", mac_started=False),
                    AppEvent(at=ago(11), kind="server_stopping", word="quit"),
                    AppEvent(at=ago(10), kind="server_started", word="own_stop", mac_started=True),
                    AppEvent(at=ago(8), kind="server_started", word="no_stop", mac_started=False)):
            db.add(row)
        for ref, told in (("1", ("shown", "clicked")), ("2", ("shown",)), ("3", ("held",)), ("4", ())):
            db.add(AppEvent(at=ago(5), kind="note_raised", word="approval_needed", ref=ref))
            for what in told:
                db.add(AppEvent(at=ago(4), kind=f"note_{what}", ref=ref, word="quiet_hours" if what == "held" else None))
        await db.commit()
    before = (tmp_path / "execution.db").read_bytes()
    assert butler_counts.main(["--db", str(tmp_path / "execution.db")]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "execution.db").read_bytes() == before
    opened = (ago(30.5) + (datetime.now() - datetime.utcnow())).strftime("%Y-%m-%d %H:")
    assert "answered 1, nobody answered 1, its turn ended first 1, the server ended first 1, answer not stored 0" in out
    assert re.search(rf"opened {opened}\d\d, open 30 min", out)
    causes = {line.rsplit(": ", 1)[0].strip(): line.rsplit(": ", 1)[1] for line in out.splitlines() if ": " in line}
    assert causes[butler_counts.CAUSES["unknown"]] == "1, 1, 0"
    assert causes[butler_counts.CAUSES["update"]] == "1, 1, 1"
    assert causes[butler_counts.CAUSES["mac"]] == "1, 2, 0"
    assert causes[butler_counts.CAUSES["none"]] == "2, 1, 0"
    assert "approval_needed: 4, 2, 1; 1, 0, 0" in out
    assert SENTENCE not in out


async def test_an_install_card_nobody_answered_was_open_for_the_full_time(execution_db, tmp_path):
    """The cards that don't ask through `decide` (to install, to import memories, to save a skill) store no wait."""
    assert butler_counts.CARD_S == approvals.TIMEOUT_S
    ended = datetime(2026, 12, 24, 3, 0)
    async with execution_db() as db:
        for minutes, waited in ((0, None), (90, 60_000)):
            db.add(ApprovalEvent(created_at=ended + timedelta(minutes=minutes), kind="capability", target="x", detail="", mode="ask",
                                 decided_by="expired", decision="expired", wait_ms=waited))
        await db.commit()
    with closing(butler_counts.connect_ro(tmp_path / "execution.db")) as con:
        ran_out = butler_counts.cards(con, "2026-12-01")["ran_out"]
    assert [(f"{opened:%H:%M}", minutes) for opened, minutes in ran_out] == [("02:30", 30), ("04:29", 1)]


def test_the_counts_say_when_there_is_no_database(tmp_path, capsys):
    assert butler_counts.main(["--db", str(tmp_path / "none.db")]) == 2
    assert not (tmp_path / "none.db").exists()
