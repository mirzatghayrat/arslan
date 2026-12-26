"""Arslan schedules its own work (spec P2 §1.2).

These write into the SAME `scheduled_tasks` table the user's own UI manages, so
what Arslan creates is visible and cancellable in the place the user already
looks. The gates are the scheduler's own — MIN_INTERVAL_S, MAX_ENABLED,
parse_cron — read from that module rather than copied, because a second copy of
a threshold is a second thing to drift.

spawn_id is always None: a task Arslan schedules runs as Arslan (P2 §1.1),
which also means it runs with no confirm callbacks and nobody to ask: it writes
files only in Arslan's own folder, runs only commands that need no OK, inside
the sandbox (ASK1-b; offline when the turn that wrote its prompt had read
outside content, `outside_seen`), and any step that needs an OK is refused
and listed under the task (S1, U14 b–c) —
scheduling cannot be used to escape the interactive gates.
"""
from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from server.db import session as db_session
from server.db.models import ScheduledTask
from server.orchestrator import untrusted

# NOTE: `server.services.scheduler` is imported inside the functions below, not
# here. When this was written, scheduler reached tool_loop → registry.executors →
# this module (through the expert dispatcher, deleted in C7b-4), so a module-level
# import was a cycle: importing this module directly raised ImportError while
# importing it THROUGH executors happened to work. The lazy import stays; it keeps
# this module importable from either side whatever scheduler imports next.

logger = logging.getLogger(__name__)

MAX_NAME = 80
_WHEN_RE = re.compile(r"^\s*(every|cron|at|in)\s*:\s*(.+?)\s*$", re.I)
_AT_RE = re.compile(r"(\d{4}-\d{1,2}-\d{1,2})(?:T|\s+)(\d{1,2}:\d{1,2})(?::(\d{2}))?")
MIN_IN_S = 60                      # the scheduler looks once a minute
LISTED_FINISHED = timedelta(days=7)     # how long a finished one-time task is in Arslan's list; the page keeps it
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class Schedule:
    """What a `when` means, in the row's own names, so `describe` reads either."""
    schedule_kind: str
    interval_s: int | None = None
    cron: str | None = None
    run_at: datetime | None = None          # utc-naive


def parse_when(when: str, now: datetime) -> Schedule:
    """`when` as the model wrote it, at `now` (utc-naive); ValueError with the reason, for the model, when it can't be."""
    from server.services import scheduler

    m = _WHEN_RE.match(when or "")
    if not m:
        raise ValueError("when must look like 'at: 2026-12-31 15:30' (once, this Mac's time), 'in: 1200' (once, that many "
                         "seconds from now), 'every: 3600' (seconds) or 'cron: 0 9 * * *'")
    kind, rest = m.group(1).lower(), m.group(2)
    if kind == "at":
        return Schedule(scheduler.ONCE, run_at=_at(rest, now))
    if kind == "cron":
        try:
            scheduler.parse_cron(rest)
        except ValueError as exc:
            raise ValueError(f"invalid cron expression: {exc}") from exc
        try:
            scheduler.cron_next(rest, now)
        except ValueError as exc:
            raise ValueError(f"that schedule never comes due: {exc}") from exc
        return Schedule("cron", cron=rest)
    try:
        seconds = int(rest)
    except ValueError:
        raise ValueError(f"'{rest}' is not a number of seconds") from None
    if kind == "every":
        if seconds < scheduler.MIN_INTERVAL_S:
            raise ValueError(f"the shortest allowed interval is {scheduler.MIN_INTERVAL_S} seconds")
        if seconds > scheduler.MAX_AHEAD.total_seconds():
            raise ValueError("the longest allowed interval is 366 days")
        return Schedule("interval", interval_s=seconds)
    if seconds < MIN_IN_S:
        raise ValueError(f"'in:' takes at least {MIN_IN_S} seconds")
    if seconds > scheduler.MAX_AHEAD.total_seconds():
        raise ValueError(_refusal("too_far", now))
    # To the next full minute: what is said (a time without seconds) is what is stored.
    run_at = now + timedelta(seconds=seconds)
    return Schedule(scheduler.ONCE, run_at=run_at + timedelta(microseconds=-(run_at.second * 1_000_000 + run_at.microsecond)
                                                              % 60_000_000))


def _at(text: str, now: datetime) -> datetime:
    """A date and time on this Mac's clock, utc-naive."""
    from server.services import scheduler

    m = _AT_RE.fullmatch(text)
    if not m:
        raise ValueError(f"'{text}' can't be read: write it as 'at: YYYY-MM-DD HH:MM'")
    if int(m[3] or 0):
        raise ValueError(f"'{text}' has seconds, and a task starts on a full minute: write it as 'at: YYYY-MM-DD HH:MM'")
    try:
        local = datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(f"'{text}' is not a date and time that exists: write 'at: YYYY-MM-DD HH:MM'") from None
    ahead = local - scheduler._to_local(now)
    if abs(ahead) > scheduler.MAX_AHEAD + timedelta(days=2):      # before the zone: the first and last years have no UTC
        raise ValueError(_refusal("past" if ahead < timedelta(0) else "too_far", now))
    # The hour a clock change repeats has two instants: the first one still to come.
    instants = sorted({scheduler._to_utc(local), scheduler._to_utc(local.replace(fold=1))})
    if scheduler._to_local(instants[0]) != local and scheduler._to_local(instants[-1]) != local:
        raise ValueError(f"this Mac's clock skips '{text}' (it changes to summer time then): choose another time")
    run_at = next((instant for instant in instants if instant > now), instants[-1])
    if problem := scheduler.run_at_problem(run_at, now):
        raise ValueError(_refusal(problem, now))
    return run_at


def _refusal(problem: str, now: datetime) -> str:
    if problem == "past":
        return f"that time has passed: it is now {local_words(now)} (this Mac's time). Nothing was scheduled"
    return "a one-time task can be at most 366 days ahead"


def local_words(instant: datetime) -> str:
    """A stored instant on this Mac's clock: "Thursday 2026-12-31 at 15:30"."""
    from server.services import scheduler
    at = scheduler._to_local(instant)
    return f"{_DAYS[at.weekday()]} {at:%Y-%m-%d} at {at:%H:%M}"


def describe(schedule: Schedule | ScheduledTask, now: datetime) -> str:
    """The one English wording of a schedule, from its values, for the tool's answer, the list and the phone's card.
    (The window words the same values in its own language: web/src/lib/scheduleWords.ts.)"""
    from server.services import scheduler

    if schedule.schedule_kind == scheduler.ONCE:
        return f"once, on {local_words(schedule.run_at)} (this Mac's time)"
    if schedule.schedule_kind == "interval":
        seconds = schedule.interval_s
        if seconds >= 7200 and seconds % 3600 == 0:
            return f"every {seconds // 3600} hours"
        return f"every {seconds // 60} minutes" if seconds % 60 == 0 else f"every {seconds} seconds"
    if simple := scheduler.simple_cron(schedule.cron):
        days, at = simple
        names = [_DAYS[day - 1] for day in days]             # cron's Sunday, 0, is the last one here
        said = "day" if len(names) == 7 else " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))
        return f"every {said} at {at}"
    line = f"cron: {schedule.cron}"
    if not getattr(schedule, "enabled", True):
        return line
    try:
        return f"{line}, next on {local_words(scheduler.cron_next(schedule.cron, now))} (this Mac's time)"
    except ValueError:
        return line


#: What the gate read from this call's `when`. The tool uses the same: 'in:' counts from the call, not from the answer
#: to the card, and what the card said is what is stored.
_SETTLED: ContextVar[tuple[str, Schedule] | None] = ContextVar("schedule_settled", default=None)


def settle(when: str) -> Schedule:
    """Read this call's `when` once, before its card. ValueError: refused, no card."""
    schedule = parse_when(when, datetime.utcnow())
    _SETTLED.set((when, schedule))
    return schedule


def _settled(when: str) -> Schedule:
    found = _SETTLED.get()
    return found[1] if found is not None and found[0] == when else parse_when(when, datetime.utcnow())


def for_card(when: str) -> tuple[str, dict | None]:
    """What the card says: the English words, and the values the window words in the user's language."""
    from server.services import scheduler

    try:
        schedule = _settled(when)
    except ValueError:                      # asked for with no gate before it: shown as it was written
        return when, None
    now = datetime.utcnow()
    days, at = (schedule.cron and scheduler.simple_cron(schedule.cron)) or (None, None)
    due = scheduler.cron_next(schedule.cron, now) if schedule.cron else schedule.run_at
    return describe(schedule, now), {
        "schedule_kind": schedule.schedule_kind, "interval_s": schedule.interval_s, "cron": schedule.cron,
        "run_at": schedule.run_at and schedule.run_at.isoformat(), "cron_days": days, "cron_time": at,
        "next_due_at": due and due.isoformat()}


def _with_zone(instant: datetime | None) -> str | None:
    """A stored instant in this Mac's time with its offset, so the model can't take UTC for the user's clock."""
    return instant and instant.replace(tzinfo=timezone.utc).astimezone().isoformat(timespec="minutes")


async def _how_the_user_learns(db) -> str:
    """True whatever the task does: where its answer is written, and the Mac's notification while that is switched on."""
    from server.services import settings_service

    said = "It runs in a conversation of its own, which the user finds under Scheduled, not in this one."
    if await settings_service.desktop_notifications_enabled(db):
        said += " When it has run, a notification on this Mac says the task's name, unless Arslan's window is in front."
    return said


class ScheduleTaskExecutor:
    """Create a task that runs as Arslan, once or again and again."""
    key = "schedule_task"

    async def execute(self, args: dict) -> dict:
        name = str(args.get("name") or "").strip()[:MAX_NAME]
        prompt = str(args.get("prompt") or "").strip()
        if not name or not prompt:
            return {"ok": False, "error": "name and prompt are required"}
        from server.services import scheduler
        try:
            schedule = _settled(str(args.get("when") or ""))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        now = datetime.utcnow()
        if schedule.run_at and scheduler.run_at_problem(schedule.run_at, now) == "past":     # while the card waited
            return {"ok": False, "error": _refusal("past", now)}

        async with db_session.AsyncSessionLocal() as db:
            enabled = (await db.execute(
                select(func.count()).select_from(ScheduledTask)
                .where(ScheduledTask.enabled.is_(True)))).scalar() or 0
            if enabled >= scheduler.MAX_ENABLED:
                return {"ok": False,
                        "error": f"there are already {enabled} enabled scheduled tasks "
                                 f"(the limit is {scheduler.MAX_ENABLED}) — cancel one first"}
            task = ScheduledTask(
                name=name, prompt=prompt, spawn_id=None, target="arslan",
                # SUB5a: every task gets a conversation of its own (`scheduled-<uuid>`). C7c-3b review 1: a
                # conversation_id in the arguments is ignored, never stored: use_tool passes on fields the tool's
                # table doesn't list, the card shows no conversation, and a fire runs in whatever the row says.
                conversation_id=scheduler.own_conversation(),
                schedule_kind=schedule.schedule_kind, interval_s=schedule.interval_s, cron=schedule.cron,
                run_at=schedule.run_at,
                enabled=True, consecutive_failures=0,
                # ASK1-b: whether the turn writing this prompt had read outside content; its fires start from it.
                outside_seen=untrusted.turn_so_far()())
            task.next_due_at = scheduler.compute_next_due(task, now)
            db.add(task)
            await db.flush()
            await scheduler.forget_reused_id(db, task.id)     # SUB5a: a reused id's reminders are the old task's
            await db.commit()
            await db.refresh(task)
            return {"ok": True, "task_id": task.id, "name": task.name,
                    "when": describe(task, now), "next_due_at": _with_zone(task.next_due_at),
                    "note": await _how_the_user_learns(db)}


class ListTasksExecutor:
    """List the scheduled tasks (Arslan's and the user's alike). A one-time task that finished more than LISTED_FINISHED
    ago is only counted: they stay in the table for good, and each would be in every list from then on."""
    key = "list_my_tasks"

    async def execute(self, args: dict) -> dict:
        from server.services import scheduler

        now = datetime.utcnow()
        async with db_session.AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(ScheduledTask).order_by(ScheduledTask.id))).scalars().all()
            runs = await scheduler.latest_runs(db)

        def long_finished(task: ScheduledTask) -> bool:
            run = runs.get(task.id)
            return (scheduler.once_state(task, run.outcome if run else None) == "finished"
                    and (run.finished_at or task.last_fired_at) < now - LISTED_FINISHED)
        listed = [task for task in rows if not long_finished(task)]
        older = len(rows) - len(listed)

        def once(task: ScheduledTask) -> dict:
            if task.schedule_kind != scheduler.ONCE:
                return {}
            outcome = runs[task.id].outcome if task.id in runs else None
            return {"state": scheduler.once_state(task, outcome), "outcome": outcome, "late": scheduler.ran_late(task)}
        return {"ok": True, "tasks": [
            {"id": t.id, "name": t.name, "when": describe(t, now),
             "enabled": bool(t.enabled), "mine": (t.target or "spawn") == "arslan",
             "next_due_at": _with_zone(t.next_due_at), **once(t)}
            for t in listed], **({"finished_over_7_days_ago": older} if older else {})}


class CancelTaskExecutor:
    """Delete a scheduled task by id."""
    key = "cancel_task"

    async def execute(self, args: dict) -> dict:
        try:
            task_id = int(args.get("task_id"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "task_id must be a number"}
        async with db_session.AsyncSessionLocal() as db:
            task = await db.get(ScheduledTask, task_id)
            if task is None:
                return {"ok": False, "error": f"no scheduled task with id {task_id}"}
            name = task.name
            await db.delete(task)
            await db.commit()
        return {"ok": True, "task_id": task_id, "name": name}
