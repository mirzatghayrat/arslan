"""What happened to the app itself (spec 2026-12-23-butler, 3.1): the server's starts and stops, the Mac's sleep,
notifications, background jobs, commands a restart cut and updates. Records only: nothing reads them to decide or show
anything, `scripts/butler_counts.py` counts them, and they stay on this Mac.

No text is stored: a row is a kind, a word from the lists below, a time and the ids of the things (`AppEvent`). A row
goes with its conversation (its deletion, the retention limit), and after `KEEP_DAYS` in any case.

Recording never delays or fails what it records. `note` puts a row in line and returns; one task writes what is in line,
in order, in its own transactions, and a write that fails is logged. The card's row from its opening goes the same way
(`submit`, `permissions._card_row`). Nothing is recorded while no server runs (`start`, `stop`).
"""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select

from arslan.aio import within
from server.db import session as db_session
from server.db.models import AppEvent

logger = logging.getLogger(__name__)

#: Every kind, and the words it may carry; none means the kind says it all.
KINDS: dict[str, tuple[str, ...]] = {
    "server_started": ("first", "own_stop", "no_stop"),         # how the run before it ended
    "server_stopping": ("quit", "update", "asked"),             # asked: a stop signal, or a restore's own stop
    "mac_slept": (),
    # raised by the server; the shell says what became of it. The word is the notification's own kind.
    "note_raised": ("turn_finished", "approval_needed", "scheduled_finished", "scheduled_paused"),
    "note_shown": (),
    "note_held": ("quiet_hours", "in_front", "off"),
    "note_clicked": (),
    "job_queued": (), "job_started": (),
    "job_ended": ("done", "partial", "blocked", "stopped", "out_of_budget", "cut"),     # cut: the server ended first
    "command_left": ("stopped", "gone"),            # of the last run: stopped at this start, or no longer there
    "update_looked": ("none", "found", "failed"),
    "update_installed": (),
}
KEEP_DAYS = 90
#: What may wait to be written. Far more than ever does; past it (the database held for minutes) a row is dropped.
WAITING_MAX = 1000
#: The last writes at a stop get this long.
STOP_S = 3.0

_NOTE, _VERSION = r"[0-9]{1,20}", r"[0-9]{1,4}(\.[0-9]{1,4}){2}(-(alpha|beta|rc)\.[0-9]{1,4})?"
#: The shell's way in: each kind and word it may say, and what its id must look like.
FROM_SHELL = {
    ("note_shown", ""): _NOTE, ("note_clicked", ""): _NOTE,
    **{("note_held", word): _NOTE for word in KINDS["note_held"]},
    ("update_looked", "none"): "", ("update_looked", "failed"): "", ("update_looked", "found"): _VERSION,
    ("update_installed", ""): _VERSION, ("server_stopping", "quit"): "",
}
#: A looping shell can write no more than this many rows about updates in a day. Of its other kinds: one per
#: notification that was raised, and one stop per start.
UPDATES_A_DAY = 60

Op = Callable[[object], Awaitable[object]]
_line: asyncio.Queue | None = None          # what waits to be written; None while nothing is recorded
_loop: asyncio.AbstractEventLoop | None = None
_tasks: list[asyncio.Task] = []


def submit(op: Op) -> asyncio.Future | None:
    """Put a write in line: `op(db)`, which commits itself. The future gives what it returned, None when it failed; it
    never raises. None instead of a future: nothing is recorded now."""
    try:
        if _line is None or asyncio.get_running_loop() is not _loop:
            return None
        done = _loop.create_future()
        _line.put_nowait((op, done))
        return done
    except (RuntimeError, asyncio.QueueFull):
        logger.warning("a record was dropped: too many wait, or no event loop runs")
        return None


def note(kind: str, *, word: str | None = None, conversation_id: str | None = None, ref: str | None = None,
         at: datetime | None = None, until: datetime | None = None) -> None:
    """Record one event, soon. Never raises."""
    if kind not in KINDS or word not in (KINDS[kind] or (None,)):
        logger.warning("no such event: %r", kind)
        return
    row = {"kind": kind, "word": word, "conversation_id": conversation_id, "ref": ref, "at": at or datetime.utcnow(),
           "until": until}
    submit(lambda db: _add(db, **row))


async def _add(db, **row) -> bool:
    db.add(AppEvent(**row))
    await db.commit()
    # Its conversation's delete takes its rows; one written while or after that goes too.
    from server.services import sub_sessions
    if row.get("conversation_id") and sub_sessions.deleted(row["conversation_id"]):
        await db.execute(delete(AppEvent).where(AppEvent.conversation_id == row["conversation_id"]))
        await db.commit()
    return True


async def _write(line: asyncio.Queue) -> None:
    while (waiting := await line.get()) is not None:
        op, done = waiting
        result = None
        try:
            async with db_session.AsyncSessionLocal() as db:
                result = await op(db)
        except Exception as exc:  # noqa: BLE001 — what it records goes on. Its type only: SQL errors quote the values
            logger.warning("a record was not written: %s", type(exc).__name__)
        finally:
            if not done.done():
                done.set_result(result)


# ── the server's start and stop ───────────────────────────────────────────────

async def start() -> None:
    """At a server start, before anything asks or works: what the last run left open is closed, this start is recorded,
    and recording begins."""
    global _line, _loop
    from server.services import permission_store
    for op in (permission_store.close_open_cards, _begin):
        try:
            async with db_session.AsyncSessionLocal() as db:
                await op(db)
                await db.commit()
        except Exception as exc:  # noqa: BLE001 — must never block the start
            logger.warning("start not recorded: %s", type(exc).__name__)
    _line, _loop = asyncio.Queue(WAITING_MAX), asyncio.get_running_loop()
    _tasks[:] = [_loop.create_task(_write(_line)), _loop.create_task(_watch_sleep())]


async def _begin(db) -> None:
    from server.config import settings
    now, boot = datetime.utcnow(), boot_id()
    last = await _last_start(db)
    stopped = last is not None and await db.scalar(select(AppEvent.id).where(
        AppEvent.kind == "server_stopping", AppEvent.id > last.id).limit(1)) is not None
    db.add(AppEvent(at=now, kind="server_started", ref=boot, version=settings.app_version,
                    word="first" if last is None else "own_stop" if stopped else "no_stop",
                    version_before=last.version if last is not None else None,
                    mac_started=last.ref != boot if last is not None and last.ref and boot else None))
    # A job whose last row isn't its end: no job outlives its server.
    latest = select(func.max(AppEvent.id)).where(AppEvent.kind.like("job|_%", escape="|")).group_by(AppEvent.ref)
    for job in (await db.scalars(select(AppEvent).where(AppEvent.id.in_(latest), AppEvent.kind != "job_ended"))).all():
        db.add(AppEvent(at=now, kind="job_ended", word="cut", ref=job.ref, conversation_id=job.conversation_id))
    await db.flush()
    await db.execute(delete(AppEvent).where(AppEvent.at < now - timedelta(days=KEEP_DAYS)))


async def _last_start(db) -> AppEvent | None:
    return await db.scalar(select(AppEvent).where(AppEvent.kind == "server_started").order_by(AppEvent.id.desc()).limit(1))


async def stop() -> None:
    """At a graceful stop, first: its row, and what is still in line. What ends after this is closed by the next start."""
    global _line
    line = _line
    if line is None:
        return
    submit(lambda db: _stopping(db, "asked"))
    _line = None                            # nothing more gets in line
    writer, watch = _tasks
    watch.cancel()
    try:
        await within(_drained(line, writer), timeout=STOP_S)
    except TimeoutError:
        writer.cancel()
        while not line.empty():             # not written any more: who waits for one of these goes on
            if (waiting := line.get_nowait()) is not None and not waiting[1].done():
                waiting[1].set_result(None)
    _tasks.clear()


async def _drained(line: asyncio.Queue, writer: asyncio.Task) -> None:
    await line.put(None)
    await asyncio.wait({writer})


async def _stopping(db, word: str) -> bool:
    """One stop per start, the first that is told of."""
    last = await _last_start(db)
    since = set((await db.scalars(select(AppEvent.kind).where(
        AppEvent.id > (last.id if last is not None else 0),
        AppEvent.kind.in_(("server_stopping", "update_installed"))))).all())
    if "server_stopping" in since:
        return False
    return await _add(db, at=datetime.utcnow(), kind="server_stopping",
                      word="update" if "update_installed" in since else word)


# ── the shell's way in (POST /desktop/event) ──────────────────────────────────

async def report(kind: str, ref: str, word: str) -> bool:
    """What the shell says happened, once it is written. False: nothing was written (not a notification that was raised,
    said before, too many today). ValueError: not something the shell may say."""
    pattern = FROM_SHELL.get((kind, word))
    if pattern is None or not re.fullmatch(pattern, ref):
        raise ValueError("not an event of the shell's")
    done = submit(lambda db: _reported(db, kind, ref, word or None))
    return bool(done is not None and await done)


async def _reported(db, kind: str, ref: str, word: str | None) -> bool:
    now = datetime.utcnow()
    if kind == "server_stopping":
        return await _stopping(db, word)
    if kind.startswith("update_"):
        today = await db.scalar(select(func.count()).select_from(AppEvent).where(
            AppEvent.kind.in_(("update_looked", "update_installed")), AppEvent.at > now - timedelta(days=1)))
        return today < UPDATES_A_DAY and await _add(db, at=now, kind=kind, word=word, version=ref or None)
    rows = (await db.scalars(select(AppEvent).where(
        AppEvent.ref == ref, or_(AppEvent.kind == "note_raised", AppEvent.kind == kind)))).all()
    raised = next((row for row in rows if row.kind == "note_raised"), None)
    if raised is None or len(rows) > 1:
        return False
    return await _add(db, at=now, kind=kind, word=word, ref=ref, conversation_id=raised.conversation_id)


# ── the Mac's start and sleep ─────────────────────────────────────────────────

def boot_id() -> str | None:
    """The id the system gives each start of this computer. Not the time it was started: that moves when the system time
    is set, and would read as a start."""
    try:
        if sys.platform != "darwin":
            with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as file:
                return file.read().strip()
        import ctypes
        found, size = ctypes.create_string_buffer(64), ctypes.c_size_t(64)
        failed = ctypes.CDLL(None).sysctlbyname(b"kern.bootsessionuuid", found, ctypes.byref(size), None, 0)
        return None if failed else found.value.decode("ascii") or None
    except (OSError, AttributeError, UnicodeDecodeError):
        return None


#: How often the clocks are looked at, and the shortest sleep that is recorded.
LOOK_S, SLEPT_S = 5.0, 10.0


def _asleep_so_far() -> float | None:
    """How long this Mac has slept since it was started: a clock that runs on in sleep, less one that stands still. Both
    are raw ticks: a busy server moves both alike, and setting the system time (or the network time's nudges) moves
    neither. None when the two weren't read at one moment."""
    before = time.clock_gettime(time.CLOCK_UPTIME_RAW)
    runs_on = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    return runs_on - before if time.clock_gettime(time.CLOCK_UPTIME_RAW) - before < 0.5 else None


async def _watch_sleep() -> None:
    if sys.platform != "darwin":
        return
    known = _asleep_so_far()
    while True:
        await asyncio.sleep(LOOK_S)
        now = _asleep_so_far()
        if now is None:
            continue
        if known is not None and now - known >= SLEPT_S:
            woke = datetime.utcnow()        # at most LOOK_S ago
            note("mac_slept", at=woke - timedelta(seconds=now - known), until=woke)
        known = now


async def _reset_for_tests() -> None:
    global _line
    _line = None
    for task in _tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    _tasks.clear()
