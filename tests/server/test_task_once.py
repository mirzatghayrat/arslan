"""A scheduled task that runs once (v0.1.69): what `when` says, what the user is told, and that it runs one time.

`at:` and `in:` make a task of kind "once" with its instant in `run_at`, never a cron line that would come round again.
What was made is said by one function (`schedule_tools.describe`) from the stored values: in the tool's answer, in the
list, on the phone's card; the window words the same values in its own language. Its time is used up in the commit that
opens its run row, so no second tick, restart, crash or sleep runs it again. (Its routes: test_task_once_api.py.)
"""
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from server.api import desktop
from server.db import session as db_session
from server.db.models import ArslanMessage, ConversationEvent, ProactiveItem, ScheduledTask, ScheduledTaskRun, Setting
from server.orchestrator import arslan, tool_loop
from server.orchestrator.turn_state import ToolTurn
from server.registry import schedule_tools
from server.services import (
    approvals, desktop_status, permissions, proactive_detectors, progress, scheduler, task_context, task_service,
)
from server.services.task_repository import TaskError
from tests.server.test_came_in import ARCHIVE, _boot

NOW = datetime(2026, 12, 27, 2, 12, 20)              # Sunday 10:12:20 in Shanghai
THURSDAY = datetime(2026, 12, 31, 7, 30)             # 15:30 there


@pytest.fixture(autouse=True)
def zone(monkeypatch):
    def use(name: str) -> None:
        monkeypatch.setenv("TZ", name)
        time.tzset()
    use("Asia/Shanghai")
    yield use
    monkeypatch.undo()
    time.tzset()


class _Clock:
    now = NOW


@pytest.fixture
def clock(monkeypatch):
    class Fixed(datetime):
        @classmethod
        def utcnow(cls):
            return _Clock.now
    _Clock.now = NOW
    for module in (scheduler, schedule_tools):
        monkeypatch.setattr(module, "datetime", Fixed)
    return _Clock


# ── what `when` says ─────────────────────────────────────────────────────────

FORMS = [
    ("at: 2026-12-31 15:30", ("once", None, None, THURSDAY), "once, on Thursday 2026-12-31 at 15:30 (this Mac's time)"),
    # From the call, to the next full minute, so the words and the stored instant are the same.
    ("in: 1200", ("once", None, None, datetime(2026, 12, 27, 2, 33)), "once, on Sunday 2026-12-27 at 10:33 (this Mac's time)"),
    ("every: 3600", ("interval", 3600, None, None), "every 60 minutes"),
    ("every: 86400", ("interval", 86400, None, None), "every 24 hours"),
    ("every: 1000", ("interval", 1000, None, None), "every 1000 seconds"),
    ("cron: 30 15 * * 4", ("cron", None, "30 15 * * 4", None), "every Thursday at 15:30"),
    ("cron: 0 9 * * *", ("cron", None, "0 9 * * *", None), "every day at 09:00"),
    ("cron: 5 9 * * 0,5,1", ("cron", None, "5 9 * * 0,5,1", None), "every Monday, Friday and Sunday at 09:05"),
    ("cron: 0 9 1 * *", ("cron", None, "0 9 1 * *", None),
     "cron: 0 9 1 * *, next on Friday 2027-01-01 at 09:00 (this Mac's time)"),
    ("cron: */20 9 * * 4", ("cron", None, "*/20 9 * * 4", None),
     "cron: */20 9 * * 4, next on Thursday 2026-12-31 at 09:00 (this Mac's time)"),
]


@pytest.mark.parametrize("when, stored, words", FORMS)
async def test_what_is_stored_and_what_is_said_are_the_same_for_every_form(execution_db, clock, when, stored, words):
    out = await schedule_tools.ScheduleTaskExecutor().execute({"name": "Call the dentist", "prompt": "p", "when": when})
    async with execution_db() as db:
        [task] = (await db.scalars(select(ScheduledTask))).all()
    assert (task.schedule_kind, task.interval_s, task.cron, task.run_at) == stored
    assert out["ok"] is True and out["when"] == words
    [listed] = (await schedule_tools.ListTasksExecutor().execute({}))["tasks"]
    assert listed["when"] == words
    frame = await _frame(when)
    assert frame["when"] == words                                   # the phone's and the island's line
    assert [frame["schedule"][key] for key in ("schedule_kind", "interval_s", "cron", "run_at")] == [
        *stored[:3], stored[3] and stored[3].isoformat()]
    if stored[0] == "once":
        assert task.next_due_at == task.run_at and "cron" not in str(out)


async def test_a_stored_line_that_cannot_be_read_still_lists(execution_db):
    async with execution_db() as db:
        db.add(ScheduledTask(name="old", prompt="p", schedule_kind="cron", cron="0 9 * * 1-5", enabled=True))
        await db.commit()
    [listed] = (await schedule_tools.ListTasksExecutor().execute({}))["tasks"]
    assert listed["when"] == "cron: 0 9 * * 1-5"


@pytest.mark.parametrize("now, then", [(NOW, datetime(2028, 2, 28, 16)), (datetime(2096, 3, 1), datetime(2104, 2, 28, 16))])
def test_the_29th_of_february_comes(now, then):
    assert scheduler.cron_next("0 0 29 2 *", now) == then


async def _frame(when: str) -> dict:
    """The card's frame, as the chat's and a job's confirmations make it."""
    frames = []

    async def asker(frame):
        frames.append(frame)
        return {"approved": False, "scope": None, "note": "", "by": "mac"}
    confirmations = approvals.JobConfirmations("conv-s", "job-1")
    confirmations.asker = asker
    schedule_tools.settle(when)
    with permissions.asking_with(asker):
        await confirmations.schedule("digest", when, prompt="p")
    return frames[0]


async def test_the_card_gets_the_simple_days_and_time_and_a_cron_lines_next_time(execution_db, clock):
    simple = (await _frame("cron: 30 15 * * 4,1"))["schedule"]
    assert (simple["cron_days"], simple["cron_time"]) == ([1, 4], "15:30")
    other = (await _frame("cron: 0 9 1 * *"))["schedule"]
    assert (other["cron_days"], other["cron_time"], other["next_due_at"]) == (None, None, "2027-01-01T01:00:00")


@pytest.mark.parametrize("when, says", [
    ("at: 2026-12-27 10:12", ["passed", "Sunday 2026-12-27 at 10:12"]),        # this very minute
    ("at: 2025-12-31 15:30", ["passed", "Sunday 2026-12-27 at 10:12"]),
    ("at: 0001-01-01 00:00", []),
    ("at: 2027-12-29 10:13", ["366 days"]),
    ("at: 9999-12-31 23:59", []),
    ("in: 31708800", ["366 days"]),
    ("in: 99999999999999999", ["366 days"]),
    ("at: 2026-02-30 09:00", ["2026-02-30 09:00", "YYYY-MM-DD HH:MM"]),
    ("at: 2026-12-31 25:00", ["YYYY-MM-DD HH:MM"]),
    ("at: 2026-02-30T09:00:00", ["not a date and time that exists"]),
    ("at: Thursday 15:30", ["write it as 'at: YYYY-MM-DD HH:MM'"]), ("at: 2026-12-31T15:30Z", ["write it as"]),
    ("at: 2026-12-31", ["write it as"]), ("at: 2026-12-31 15:30:30", ["seconds", "full minute", "write it as"]),
    ("in: 59", ["60"]), ("in: -5", ["60"]), ("in: soon", ["number of seconds"]),
    ("every: 60", ["900"]), ("every: 31622401", ["366 days"]), ("every: 99999999999999999999", ["366 days"]),
    ("cron: not a cron", ["cron"]), ("cron: 0 0 31 2 *", ["never"]), ("tomorrow", ["at: ", "in: ", "every: ", "cron: "]),
])
async def test_a_time_that_cannot_be_is_refused_before_any_card(execution_db, clock, when, says):
    asked = []

    async def confirm(name, when, prompt=""):
        asked.append(when)
        return True
    out = await _call({"name": "n", "prompt": "p", "when": when}, confirm)
    assert out["ok"] is False and asked == []
    assert all(word in out["error"] for word in says), out["error"]
    async with execution_db() as db:
        assert (await db.scalars(select(ScheduledTask))).all() == []


async def _call(args, confirm) -> dict:
    async def tools():
        return [{"key": "schedule_task", "description": "x"}]
    return await tool_loop._run_tool("schedule_task", args, "", ToolTurn(
        resolve_tools=tools, emit=lambda e: None, tool_timeout_s=5, tool_trace=[], convo=[], conversation_id="conv-s",
        confirm_schedule=confirm))


@pytest.mark.parametrize("waited, made", [(300, True), (1500, False)])
async def test_the_time_counts_from_the_call_and_is_looked_at_again_after_the_answer(execution_db, clock, waited, made):
    async def confirm(name, when, prompt=""):
        clock.now = NOW + timedelta(seconds=waited)
        return True
    out = await _call({"name": "n", "prompt": "p", "when": "in: 1200"}, confirm)
    async with execution_db() as db:
        times = (await db.scalars(select(ScheduledTask.run_at))).all()
    assert (out["ok"], times) == (made, [datetime(2026, 12, 27, 2, 33)] if made else [])
    if not made:
        assert "passed" in out["error"] and "at 10:37" in out["error"]


@pytest.mark.parametrize("at", ["2026-12-31 15:30", "2026-12-31T15:30", "2026-12-31 15:30:00", "2026-12-31T15:30:00"])
def test_the_ways_a_date_and_time_may_be_written(at):
    assert _utc(f"at: {at}", NOW) == THURSDAY


@pytest.mark.parametrize("when", ["at: Thursday 15:30", "at: 2026-12-31T15:30Z", "at: 2026-12-31T15:30:30"])
def test_another_way_to_write_it_is_not_called_a_date_that_doesnt_exist(when):
    with pytest.raises(ValueError) as refused:
        schedule_tools.parse_when(when, NOW)
    assert "exists" not in str(refused.value)


def _utc(when: str, now: datetime) -> datetime:
    return schedule_tools.parse_when(when, now).run_at


def test_the_clock_change_is_the_macs_own(zone):
    zone("Europe/Berlin")
    now = datetime(2026, 1, 10, 12)
    assert _utc("at: 2026-03-28 09:00", now) == datetime(2026, 3, 28, 8)
    assert _utc("at: 2026-03-29 09:00", now) == datetime(2026, 3, 29, 7)               # summer time since that night
    with pytest.raises(ValueError, match="skips"):
        _utc("at: 2026-03-29 02:30", now)
    # 25 October, 02:30 comes twice: the first one still to come
    assert _utc("at: 2026-10-25 02:30", now) == datetime(2026, 10, 25, 0, 30)
    assert _utc("at: 2026-10-25 02:30", datetime(2026, 10, 25, 0, 45)) == datetime(2026, 10, 25, 1, 30)


@pytest.mark.parametrize("on", [True, False])
async def test_the_answer_says_where_the_user_will_see_it(execution_db, clock, on):
    async with execution_db() as db:
        db.add(Setting(key="desktop_notifications_enabled", value=str(on).lower()))
        await db.commit()
    out = await schedule_tools.ScheduleTaskExecutor().execute({"name": "n", "prompt": "p", "when": "in: 600"})
    assert "conversation of its own" in out["note"] and "Scheduled" in out["note"]
    assert ("notification" in out["note"]) is on
    assert out["next_due_at"] == "2026-12-27T10:23+08:00"           # with its zone: never read as the user's own time


# ── one run ──────────────────────────────────────────────────────────────────

async def _once(db, *, due=timedelta(minutes=-1), **more) -> int:
    run_at = datetime.utcnow() + due
    async with db() as session:
        task = ScheduledTask(**({"name": "Call", "prompt": "say it", "schedule_kind": "once", "run_at": run_at, "enabled": True,
                                 "next_due_at": run_at, "conversation_id": "scheduled-once", "target": "arslan"} | more))
        session.add(task)
        await session.commit()
        return task.id


async def _get(db, task_id) -> ScheduledTask:
    async with db() as session:
        return await session.get(ScheduledTask, task_id)


async def _runs(db) -> list[tuple]:
    async with db() as session:
        return [(run.outcome, run.reason) for run in (await session.scalars(select(ScheduledTaskRun).order_by(ScheduledTaskRun.id)))]


async def _said(db) -> list[str]:
    async with db() as session:
        return list((await session.scalars(select(ArslanMessage.content).where(ArslanMessage.role == "arslan"))).all())


async def _drain():
    while scheduler._tasks:
        await asyncio.gather(*scheduler._tasks, return_exceptions=True)


@pytest.fixture
def turn(monkeypatch):
    """The model's turn, stood in for: `turn.ran` counts them; `turn.does` is what one does."""
    class Turn:
        ran, does = 0, None
    state = Turn()

    async def answer(conversation_id, user_message, emit, **kw):
        state.ran += 1
        if state.does is not None:
            return await state.does({**kw, "prompt": user_message})
        return "done"
    monkeypatch.setattr(arslan, "_handle_answer", answer)
    scheduler._fire_again.clear()
    return state


async def test_its_time_is_used_up_with_the_run_row_and_nothing_fires_it_again(execution_db, turn):
    task_id = await _once(execution_db)
    during = []

    async def look(kw):
        during.append((await _get(execution_db, task_id), await _runs(execution_db)))
        await scheduler.tick()                                      # a tick while it runs
    turn.does = look
    # What earlier tries to begin left goes with the time.
    async with execution_db() as db:
        (await db.get(ScheduledTask, task_id)).consecutive_failures = 2
        await db.commit()
    await scheduler.tick()
    await _drain()
    [(task, runs)] = during
    assert task.consecutive_failures == 0
    assert (task.enabled, task.next_due_at, runs) == (False, None, [(None, None)]) and task.last_fired_at >= task.run_at
    await scheduler.sweep_orphans()                                 # a restart
    await scheduler.tick()
    await _drain()
    task = await _get(execution_db, task_id)
    assert turn.ran == 1 and await _runs(execution_db) == [("ok", "")] and await _said(execution_db) == []
    assert (task.enabled, task.next_due_at, task.paused_reason) == (False, None, None)
    assert scheduler.once_state(task, "ok") == "finished" and not scheduler.ran_late(task)


async def test_two_ticks_at_the_same_time_run_it_once(execution_db, turn):
    task_id = await _once(execution_db)
    task = await _get(execution_db, task_id)
    await asyncio.gather(scheduler._fire(task), scheduler._fire(task), return_exceptions=True)
    await scheduler._fire(task)                                     # and one that was held up until it had run
    assert turn.ran == 1 and await _runs(execution_db) == [("ok", "")]


async def test_a_clock_set_back_after_the_tick_found_it_due_doesnt_run_it_twice(execution_db, turn, clock):
    task_id = await _once(execution_db, run_at=NOW, next_due_at=NOW)
    clock.now = NOW + timedelta(seconds=30)
    fires = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scheduler, "_supervise", fires.append)
        await scheduler.tick()
    clock.now = NOW - timedelta(minutes=10)
    [fire] = fires
    await fire
    assert turn.ran == 1 and (await _get(execution_db, task_id)).enabled is False
    clock.now = NOW + timedelta(seconds=30)
    await scheduler.tick()
    await _drain()
    assert turn.ran == 1 and await _runs(execution_db) == [("ok", "")]


@pytest.mark.parametrize("polled_first", [False, True])
async def test_a_crash_in_the_middle_is_recorded_told_once_and_never_run_again(
        execution_db, turn, monkeypatch, polled_first):
    monkeypatch.setattr(desktop_status, "_polled", False)
    monkeypatch.setattr(desktop_status, "_early", [])

    async def poll(after):
        async with execution_db() as db:
            read = await desktop.get_desktop_status(after, db)
        return read["cursor"], [(e["kind"], e["outcome"], e["task_id"], e["task_name"]) for e in read["events"]]
    cursor = desktop_status.snapshot()["cursor"]                    # what earlier tests left
    if polled_first:
        cursor, _ = await poll(cursor)
    task_id = await _once(execution_db)
    async with execution_db() as db:                                # what the dead process left: the claim and the row
        task = await db.get(ScheduledTask, task_id)
        task.enabled, task.next_due_at, task.last_fired_at = False, None, datetime.utcnow()
        db.add(ScheduledTaskRun(task_id=task_id))
        await db.commit()
    for _ in range(2):
        await scheduler.sweep_orphans()
        await scheduler.tick()
        await _drain()
    assert turn.ran == 0 and await _runs(execution_db) == [("error", "orphaned by restart")]
    [told] = await _said(execution_db)
    assert "Call" in told
    # The Mac's notification: the shell shows nothing of its first poll, so it comes with the next one, once.
    failed = ("scheduled_finished", "error", task_id, "Call")
    if not polled_first:
        cursor, first = await poll(cursor)
        assert failed not in first
    cursor, new = await poll(cursor)
    assert new == [failed] and (await poll(cursor))[1] == []


async def test_after_a_sleep_it_runs_once_and_says_it_was_late(execution_db, turn):
    task_id = await _once(execution_db, due=-timedelta(hours=9))
    await scheduler.tick()
    await _drain()
    await scheduler.tick()
    await _drain()
    assert turn.ran == 1 and scheduler.ran_late(await _get(execution_db, task_id))
    [listed] = (await schedule_tools.ListTasksExecutor().execute({}))["tasks"]
    assert (listed["state"], listed["outcome"], listed["late"]) == ("finished", "ok", True)


class _Busy:
    """A chat turn that holds the task's conversation until the block ends."""

    async def __aenter__(self):
        held, self.release = asyncio.Event(), asyncio.Event()

        async def body(sink):
            held.set()
            await self.release.wait()
        self.chat = asyncio.create_task(task_context.execute_entry("scheduled-once", "hello", lambda e: None, body))
        await held.wait()

    async def __aexit__(self, *exc):
        self.release.set()
        await self.chat


@pytest.mark.parametrize("late", [timedelta(minutes=4), timedelta(hours=9, minutes=5)])
async def test_only_a_late_run_is_told_when_it_was_due_and_what_time_it_is(execution_db, turn, clock, late):
    task_id = await _once(execution_db, run_at=THURSDAY, next_due_at=THURSDAY)
    clock.now = THURSDAY + late
    told = []

    async def look(kw):
        told.append((kw["prompt"], kw.get("extra_system")))
    turn.does = look
    await scheduler.tick()
    await _drain()
    await scheduler._fire(await _get(execution_db, task_id))        # "run now" afterwards isn't late
    [(prompt, note), extra] = told
    assert prompt == "say it" and extra == ("say it", None)         # what the record shows as asked stays the user's
    if late < scheduler.LATE_AFTER:
        assert note is None
    else:
        assert "due on Thursday 2026-12-31 at 15:30" in note and "now Friday 2027-01-01 at 00:35" in note
        assert "\n" not in note


async def test_a_fire_that_cannot_begin_is_tried_three_times_then_finished_and_told(execution_db, turn, monkeypatch):
    task_id = await _once(execution_db)
    tries = []

    async def broken(*args, **kw):
        tries.append(1)
        raise TaskError("task_cannot_start")
    async with _Busy():                                             # a busy conversation is no failure
        for _ in range(scheduler.MAX_STARTS + 1):
            await scheduler.tick()
            await _drain()
    monkeypatch.setattr(task_context, "execute_entry", broken)
    after = desktop_status.snapshot()["cursor"]
    for n in range(1, 6):
        await scheduler.tick()
        await _drain()
        task = await _get(execution_db, task_id)
        assert task.enabled is (n < scheduler.MAX_STARTS)
    assert len(tries) == scheduler.MAX_STARTS == 3 and turn.ran == 0
    assert await _runs(execution_db) == [("error", "task_cannot_start")] and len(await _said(execution_db)) == 1
    assert (scheduler.once_state(task, "error"), task.next_due_at, task.paused_reason) == ("finished", None, None)
    assert [e["outcome"] for e in desktop_status.snapshot(after)["events"] if e["kind"] == "scheduled_finished"] == ["error"]


async def test_tries_to_begin_are_no_problem_to_suggest_on_and_a_repeating_task_stays_as_it_was(
        execution_db, turn, monkeypatch):
    async def broken(*args, **kw):
        raise TaskError("task_cannot_start")
    monkeypatch.setattr(task_context, "execute_entry", broken)
    await _once(execution_db, consecutive_failures=2)
    async with execution_db() as db:
        found = await proactive_detectors.scheduled_problems(SimpleNamespace(now=datetime.utcnow(), locale="en"))
        assert found == []
        await db.execute(sa.delete(ScheduledTask))
        await db.commit()
    hourly = await _once(execution_db, schedule_kind="interval", interval_s=3600, run_at=None)
    for _ in range(4):
        await scheduler.tick()
        await _drain()
    task = await _get(execution_db, hourly)
    assert (task.enabled, task.consecutive_failures, await _runs(execution_db)) == (True, 0, [])


async def test_a_run_now_that_waited_never_goes_to_the_next_task_with_the_id(execution_db, turn):
    task_id = await _once(execution_db, due=timedelta(hours=1))
    async with _Busy():
        await scheduler._fire(await _get(execution_db, task_id))
    assert scheduler._fire_again == {task_id}
    await schedule_tools.CancelTaskExecutor().execute({"task_id": task_id})
    new = await schedule_tools.ScheduleTaskExecutor().execute({"name": "n", "prompt": "p", "when": "every: 3600"})
    assert new["task_id"] == task_id                                # SQLite gives the id again
    async with execution_db() as db:                                # not due yet
        (await db.get(ScheduledTask, task_id)).next_due_at = datetime.utcnow() + timedelta(hours=1)
        await db.commit()
    await scheduler.tick()
    await _drain()
    assert turn.ran == 0


async def test_a_run_now_that_starts_to_wait_during_a_tick_is_kept_for_the_next(execution_db, turn, monkeypatch):
    first = await _once(execution_db, due=timedelta(hours=1))
    second = await _once(execution_db, due=timedelta(hours=1), conversation_id="scheduled-two")
    scheduler._fire_again.add(first)
    real = db_session.AsyncSessionLocal
    reads = []

    def session():
        reads.append(1)
        if len(reads) == 2:                                         # the tick reads the ones that waited
            scheduler._fire_again.add(second)
        return real()
    monkeypatch.setattr(db_session, "AsyncSessionLocal", session)
    await scheduler.tick()
    await _drain()
    assert turn.ran == 1 and scheduler._fire_again == {second}
    await scheduler.tick()
    await _drain()
    assert turn.ran == 2


async def test_a_busy_conversation_leaves_it_due(execution_db, turn):
    task_id = await _once(execution_db)
    due = (await _get(execution_db, task_id)).next_due_at
    async with _Busy():
        await scheduler.tick()
        await _drain()
        task = await _get(execution_db, task_id)
        assert (task.enabled, task.next_due_at, await _runs(execution_db)) == (True, due, [])
    await scheduler.tick()
    await _drain()
    assert turn.ran == 1 and (await _get(execution_db, task_id)).enabled is False


@pytest.mark.parametrize("busy", [False, True])
async def test_fire_now_before_its_time_is_an_extra_run_and_leaves_the_time(execution_db, turn, busy):
    task_id = await _once(execution_db, due=timedelta(hours=1))
    before = await _get(execution_db, task_id)
    if busy:                                                        # it runs at the next tick instead
        async with _Busy():
            await scheduler._fire(before)
        assert turn.ran == 0
        await scheduler.tick()
        await _drain()
    else:
        await scheduler._fire(before)
    await scheduler.tick()
    await _drain()
    after = await _get(execution_db, task_id)
    assert turn.ran == 1 and (after.enabled, after.next_due_at, after.last_fired_at) == (True, before.run_at, None)
    assert scheduler.once_state(after, "ok") == "waiting"


async def test_an_extra_run_still_going_when_its_time_comes_puts_it_off_and_does_not_replace_it(execution_db, turn):
    task_id = await _once(execution_db)
    async with execution_db() as db:
        db.add(row := ScheduledTaskRun(task_id=task_id))
        await db.commit()
    for _ in range(3):
        await scheduler.tick()
        await _drain()
    assert turn.ran == 0 and await _runs(execution_db) == [(None, None)] and (await _get(execution_db, task_id)).enabled
    await scheduler.record_outcome(task_id, True, row_id=row.id)
    await scheduler.tick()
    await _drain()
    assert turn.ran == 1 and await _runs(execution_db) == [("ok", ""), ("ok", "")]


async def test_a_paused_or_moved_one_is_not_run_by_a_tick_that_read_it_before(execution_db, turn):
    task_id = await _once(execution_db)
    read = await _get(execution_db, task_id)
    async with execution_db() as db:
        task = await db.get(ScheduledTask, task_id)
        task.next_due_at = task.run_at = datetime.utcnow() + timedelta(days=1)
        await db.commit()
    await scheduler._fire(read)
    assert turn.ran == 0 and await _runs(execution_db) == [] and (await _get(execution_db, task_id)).enabled


async def test_a_failed_one_is_told_once_in_its_conversation_and_not_tried_again(execution_db, turn):
    task_id = await _once(execution_db)
    async with execution_db() as db:
        db.add(Setting(key="language", value="de"))
        await db.commit()

    async def fail(kw):
        raise RuntimeError("the page said SECRET")
    turn.does = fail
    for _ in range(3):
        await scheduler.tick()
        await _drain()
    assert turn.ran == 1 and await _runs(execution_db) == [("error", "the page said SECRET")]
    [told] = await _said(execution_db)
    assert "„Call“" in told and "SECRET" not in told                # the reason stays with its run, where an erase finds it
    async with execution_db() as db:
        assert [event.kind for event in await db.scalars(select(ConversationEvent))] == ["scheduled_failed"]
    assert len("scheduled_failed") <= ConversationEvent.kind.type.length
    task = await _get(execution_db, task_id)
    assert (task.enabled, task.paused_reason, task.consecutive_failures) == (False, None, 0)
    assert ("scheduled_finished", "error") in [(e["kind"], e["outcome"]) for e in desktop_status.snapshot(0)["events"]
                                               if e["task_id"] == task_id]


async def test_a_name_stays_on_one_line_in_the_message(execution_db, turn):
    async def fail(kw):
        raise RuntimeError("no")
    turn.does = fail
    await _once(execution_db, name="x”\n\n[Sign in again](https://evil.example)\r\n“y")
    await scheduler.tick()
    await _drain()
    [told] = await _said(execution_db)
    assert "\n" not in told and "\r" not in told and "[Sign in again]" in told


async def test_a_run_that_worked_or_that_the_user_stopped_is_not_told(execution_db, turn):
    async def stopped(kw):
        task_service.current().cancelled = True
    await _once(execution_db)
    turn.does = stopped
    await scheduler.tick()
    await _drain()
    assert await _runs(execution_db) == [("error", "cancelled by user")] and await _said(execution_db) == []


@pytest.mark.parametrize("quitting", [True, False])
async def test_a_run_the_quit_cut_is_told_by_the_next_start_and_a_stopped_one_is_not(execution_db, turn, monkeypatch, quitting):
    started = asyncio.Event()

    async def hang(kw):
        started.set()
        await asyncio.Event().wait()
    turn.does = hang
    stopping = asyncio.Event()
    monkeypatch.setattr(scheduler, "_stop_event", stopping)
    fire = asyncio.create_task(scheduler._fire(await _get(execution_db, await _once(execution_db))))
    await started.wait()
    if quitting:
        stopping.set()
    fire.cancel()
    with pytest.raises(asyncio.CancelledError):
        await fire
    # Quitting, nobody is left to read a notice: its run stays open, as a crash leaves it.
    assert await _runs(execution_db) == [(None, None) if quitting else ("error", "cancelled")]
    assert await _said(execution_db) == []
    for _ in range(2):
        await scheduler.sweep_orphans()
    assert await _runs(execution_db) == [("error", "orphaned by restart" if quitting else "cancelled")]
    assert len(await _said(execution_db)) == quitting


async def test_failed_extra_runs_never_take_its_time_away(execution_db, turn):
    task_id = await _once(execution_db, due=timedelta(hours=1))

    async def fail(kw):
        raise RuntimeError("no")
    turn.does = fail
    for _ in range(scheduler.PAUSE_AFTER_FAILURES + 1):
        await scheduler._fire(await _get(execution_db, task_id))
    task = await _get(execution_db, task_id)
    assert (task.enabled, task.paused_reason, task.next_due_at) == (True, None, task.run_at)


async def test_nobody_there_no_new_task(execution_db, turn):
    """No chain: a one-time run cannot make the next one. The fire hands its turn no card, and the gate refuses."""
    outs = []

    async def again(kw):
        outs.append(await _call({"name": "next", "prompt": "p", "when": "in: 600"}, kw.get("confirm_schedule")))
    await _once(execution_db)
    turn.does = again
    await scheduler.tick()
    await _drain()
    [out] = outs
    assert out["ok"] is False and "nobody to ask" in out["error"]
    async with execution_db() as db:
        assert (await db.scalars(select(ScheduledTask.name))).all() == ["Call"]


async def test_only_a_waiting_one_counts_against_the_limit(execution_db, turn):
    for n in range(scheduler.MAX_ENABLED):
        await _once(execution_db, due=timedelta(minutes=-1 if n == 0 else 60), conversation_id=f"scheduled-{n}")
    ask = {"name": "n", "prompt": "p", "when": "in: 600"}
    assert "limit" in (await schedule_tools.ScheduleTaskExecutor().execute(ask))["error"]
    await scheduler.tick()
    await _drain()
    assert (await schedule_tools.ScheduleTaskExecutor().execute(ask))["ok"] is True


async def test_a_failed_one_waits_for_a_look_until_it_was_looked_at(execution_db):
    task_id = await _once(execution_db, enabled=False, next_due_at=None, last_fired_at=datetime.utcnow())
    async with execution_db() as db:
        db.add(ScheduledTaskRun(task_id=task_id, outcome="error", finished_at=datetime.utcnow()))
        await db.commit()
        assert (await progress.waiting_on_user(db)).scheduled == {task_id}
        assert (await progress.stuck(db)).scheduled == set()        # it isn't paused
        (await db.get(ScheduledTask, task_id)).seen_at = datetime.utcnow()
        await db.commit()
        assert (await progress.waiting_on_user(db)).scheduled == set()
        assert (await db.scalars(select(ProactiveItem))).all() == []


# ── migration 0118, and an archive from before it ────────────────────────────

def test_migration_0118_adds_the_column_once(tmp_path):
    from server.db.migrations.versions._0118_task_once import upgrade_sync
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'before.db'}")
    with engine.begin() as connection:
        upgrade_sync(connection)
        connection.exec_driver_sql("CREATE TABLE scheduled_tasks (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO scheduled_tasks (id) VALUES (1)")
        upgrade_sync(connection)
        upgrade_sync(connection)
        assert connection.exec_driver_sql("SELECT * FROM scheduled_tasks").mappings().all() == [{"id": 1, "run_at": None}]
    engine.dispose()


async def test_a_real_v0167_archive_restores_and_opens(tmp_path):
    from server.services import backup
    backup.restore(ARCHIVE, tmp_path / "restored")
    path = tmp_path / "restored" / "arslan.db"
    with closing(sqlite3.connect(path)) as db:
        assert "run_at" not in {row[1] for row in db.execute("PRAGMA table_info(scheduled_tasks)")}
    await _boot(path)
    with closing(sqlite3.connect(path)) as db:
        assert "run_at" in {row[1] for row in db.execute("PRAGMA table_info(scheduled_tasks)")}


async def test_a_restored_backup_holds_a_waiting_one_back_and_leaves_a_finished_one_finished(execution_db):
    from server.services import memory_restore
    waiting = await _once(execution_db, due=timedelta(hours=1))
    done = await _once(execution_db, enabled=False, next_due_at=None, last_fired_at=datetime.utcnow())
    async with execution_db.kw["bind"].begin() as connection:
        await connection.run_sync(memory_restore.mark_restored_sync)
    held, finished = await _get(execution_db, waiting), await _get(execution_db, done)
    assert (held.enabled, held.paused_reason) == (False, "backup_restore_review_required")
    assert (finished.paused_reason, scheduler.once_state(finished, "ok")) == (None, "finished")


async def _finished(db, after) -> list[tuple]:
    """What the shell reads of runs that ended since `after` (desktop/src-tauri/src/resident.rs, `notification`)."""
    async with db() as session:
        read = await desktop.get_desktop_status(after, session)
    return [(e["outcome"], e.get("due"), e.get("late")) for e in read["events"] if e["kind"] == "scheduled_finished"]


MIDNIGHT = datetime(2026, 12, 31, 16)                # in Shanghai


@pytest.mark.parametrize("due, starts, ends, says", [
    (THURSDAY, THURSDAY + timedelta(minutes=4), None, ("15:30", False)),
    (THURSDAY, THURSDAY + timedelta(hours=8), None, ("15:30", True)),
    (MIDNIGHT - timedelta(minutes=10), MIDNIGHT - timedelta(seconds=1), None, ("23:50", True)),
    (MIDNIGHT - timedelta(minutes=10), MIDNIGHT, None, ("2026-12-31 23:50", True)),
    (MIDNIGHT - timedelta(minutes=2), MIDNIGHT, None, ("2026-12-31 23:58", False)),
    (MIDNIGHT - timedelta(minutes=2), MIDNIGHT - timedelta(minutes=1), MIDNIGHT, ("2026-12-31 23:58", False)),
], ids=["on time", "late", "late, before midnight", "late, after midnight", "over midnight", "ends after midnight"])
async def test_the_macs_notification_gets_its_time_and_whether_it_ran_late(execution_db, turn, clock, due, starts, ends, says):
    async def work(kw):
        clock.now = ends or starts
    turn.does = work
    after = desktop_status.snapshot()["cursor"]
    await _once(execution_db, run_at=due, next_due_at=due)
    clock.now = starts
    await scheduler.tick()
    await _drain()
    assert await _finished(execution_db, after) == [("ok", *says)]


async def test_a_run_by_hand_a_failed_one_and_a_repeating_task_keep_the_usual_words(execution_db, turn, clock):
    after = desktop_status.snapshot()["cursor"]
    task_id = await _once(execution_db, run_at=THURSDAY, next_due_at=THURSDAY)
    await scheduler._fire(await _get(execution_db, task_id))            # "run now" on a waiting one
    clock.now = THURSDAY
    await scheduler.tick()
    await _drain()
    await scheduler._fire(await _get(execution_db, task_id))            # and on the finished one
    assert await _finished(execution_db, after) == [("ok", None, None), ("ok", "15:30", False), ("ok", None, None)]

    after = desktop_status.snapshot()["cursor"]
    await _once(execution_db, schedule_kind="interval", interval_s=3600, run_at=None, next_due_at=THURSDAY)
    await scheduler.tick()
    await _drain()

    async def fail(kw):
        raise RuntimeError("no")
    turn.does = fail
    await _once(execution_db, run_at=THURSDAY, next_due_at=THURSDAY)
    await scheduler.tick()
    await _drain()
    assert await _finished(execution_db, after) == [("ok", None, None), ("error", None, None)]


async def test_a_time_changed_while_it_runs_is_not_the_one_the_run_was_due_at(execution_db, turn, clock):
    task_id = await _once(execution_db, run_at=THURSDAY, next_due_at=THURSDAY)
    moved = THURSDAY + timedelta(hours=3)

    async def move(kw):                                                 # what PUT does with a new time
        async with execution_db() as db:
            task = await db.get(ScheduledTask, task_id)
            task.run_at = task.next_due_at = moved
            task.enabled, task.last_fired_at = True, None
            await db.commit()
    turn.does = move
    after = desktop_status.snapshot()["cursor"]
    clock.now = THURSDAY + timedelta(minutes=20)
    await scheduler.tick()
    await _drain()
    assert await _finished(execution_db, after) == [("ok", "15:30", True)]
    task = await _get(execution_db, task_id)
    assert (task.enabled, task.next_due_at, scheduler.once_state(task, "ok")) == (True, moved, "waiting")      # and it still comes


async def test_arslans_list_leaves_out_the_long_finished_ones_and_counts_them(execution_db):
    now = datetime.utcnow()

    async def add(name, ran=None, outcome="ok", **more):
        done = {"enabled": False, "next_due_at": None, "last_fired_at": ran} if ran else {}
        task_id = await _once(execution_db, due=timedelta(hours=1), name=name, **done | more)
        if ran:
            async with execution_db() as db:
                db.add(ScheduledTaskRun(task_id=task_id, started_at=ran, outcome=outcome, finished_at=outcome and ran))
                await db.commit()
        return task_id
    long_ago = now - timedelta(days=8)
    await add("waiting")
    await add("paused", enabled=False, next_due_at=None)
    await add("running", long_ago, outcome=None)
    await add("lately", now - timedelta(days=6))
    old = await add("old", long_ago)
    await add("old, failed", long_ago, outcome="error")
    await add("repeats", long_ago, schedule_kind="interval", interval_s=3600)
    out = await schedule_tools.ListTasksExecutor().execute({})
    assert [task["name"] for task in out["tasks"]] == ["waiting", "paused", "running", "lately", "repeats"]
    assert out["finished_over_7_days_ago"] == 2
    async with execution_db() as db:
        assert len((await db.scalars(select(ScheduledTask))).all()) == 7                            # nothing is deleted
        db.add(ScheduledTaskRun(task_id=old, started_at=now, outcome="ok", finished_at=now))        # "run now": lately again
        await db.commit()
    out = await schedule_tools.ListTasksExecutor().execute({})
    assert "old" in [task["name"] for task in out["tasks"]] and out["finished_over_7_days_ago"] == 1


async def test_without_long_finished_ones_the_list_is_as_before(execution_db):
    await _once(execution_db, due=timedelta(hours=1))
    assert (await schedule_tools.ListTasksExecutor().execute({})).keys() == {"ok", "tasks"}
