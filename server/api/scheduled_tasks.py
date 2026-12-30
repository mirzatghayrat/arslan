"""S3-M4 Task 3: scheduled-tasks API — CRUD + pause/resume/fire-now + history.

Validation delegates to server/services/scheduler.py's primitives (parse_cron,
MIN_INTERVAL_S, MAX_ENABLED, compute_next_due) — the API never re-implements a
scheduling rule, so the loop and the API can't drift apart.

Semantics (documented decisions):
- MANUAL pause: enabled=False + next_due_at=None, paused_reason is NEVER written
  (a non-null paused_reason always means the 3-fail auto-pause). An existing
  auto-pause reason is left in place — it is still true information.
- resume: enabled=True, paused_reason=None, consecutive_failures=0, next_due_at
  recomputed FORWARD from now. For an interval task whose last fire is stale this
  fires on the next tick — DELIBERATE (review S7): the user just fixed the cause,
  an instant retry is the honest behavior. Resume counts against MAX_ENABLED.
- ONCE (v0.1.69): a finished one-time task isn't paused, so resume refuses it; a new `run_at` through PUT makes it wait
  again. fire-now runs it an extra time and leaves its time as it is. PUT never turns it into a repeating one or back.
- fire-now: single-flight respected (in-flight row → 409 "already running"),
  otherwise the EXACT same supervised _fire path the loop uses; 202 accepted.
- DELETE: the task row only — scheduled_task_runs rows go with it via the FK's
  ON DELETE CASCADE (build_engine sets PRAGMA foreign_keys=ON per connection).
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth import require_auth
from server.db import session as db_session
from server.db.models import ConversationContext, ScheduledTask, ScheduledTaskRun
from server.schemas import (
    ScheduledTaskCreateIn,
    ScheduledTaskOut,
    ScheduledTaskRunOut,
    ScheduledTaskUpdateIn,
)
from server.services import scheduler, sub_sessions

router = APIRouter(dependencies=[Depends(require_auth)])

RUNS_LIMIT = 50


def _task_out(task: ScheduledTask, latest: ScheduledTaskRun | None, *, gone: bool = False) -> ScheduledTaskOut:
    """`latest`: its newest run. `gone`: its conversation was deleted."""
    outcome = latest.outcome if latest else None
    days, at = (task.cron and scheduler.simple_cron(task.cron)) or (None, None)
    state = scheduler.once_state(task, outcome)
    # spawn_name stays on the wire, always None: there is no expert left to name (C7c-5b, v0.1.64).
    return ScheduledTaskOut(
        id=task.id, name=task.name, prompt=task.prompt, spawn_id=task.spawn_id,
        spawn_name=None, conversation_id=task.conversation_id,
        schedule_kind=task.schedule_kind, interval_s=task.interval_s, cron=task.cron,
        cron_days=days, cron_time=at, run_at=task.run_at, once_state=state,
        finished_at=latest.finished_at if state == "finished" else None, ran_late=scheduler.ran_late(task),
        enabled=task.enabled, last_fired_at=task.last_fired_at,
        next_due_at=task.next_due_at,
        consecutive_failures=task.consecutive_failures or 0,
        paused_reason=task.paused_reason, created_at=task.created_at,
        conversation_deleted=gone, last_outcome=outcome,
    )


async def _load_task(db: AsyncSession, task_id: int) -> ScheduledTask:
    task = await db.get(ScheduledTask, task_id)
    if task is None:
        raise _err(404, "scheduled.task_not_found", task_id=task_id)
    return task


def _refuse_spawn(spawn_id: int) -> None:
    """No expert exists any more (C7c-5b, v0.1.64), so a task naming one gets the same answer an unknown
    expert always got. The wire contract stays: 422 scheduled.spawn_not_found."""
    raise _err(422, "scheduled.spawn_not_found", spawn_id=spawn_id)


def _utc_naive(at: datetime | None) -> datetime | None:
    try:
        return at.astimezone(timezone.utc).replace(tzinfo=None) if at is not None and at.tzinfo is not None else at
    except OverflowError:                       # the calendar's first and last hours have no UTC
        raise _run_at_error("past" if at.year == 1 else "too_far", datetime.utcnow()) from None


def _validate_schedule(kind: str, interval_s: int | None, cron: str | None, run_at: datetime | None) -> None:
    """Schedule fields against the scheduler's own rules (single source of truth)."""
    if kind == "interval":
        if interval_s is None or interval_s < scheduler.MIN_INTERVAL_S:
            raise _err(422, "scheduled.interval_too_small",
                       min_seconds=scheduler.MIN_INTERVAL_S)
    elif kind == scheduler.ONCE:
        if run_at is None:
            raise _err(422, "scheduled.run_at_required")
        now = datetime.utcnow()
        if problem := scheduler.run_at_problem(run_at, now):
            raise _run_at_error(problem, now)
    else:  # "cron" — kinds are Literal-constrained by the schema
        if not cron:
            raise _err(422, "scheduled.cron_required")
        try:
            scheduler.parse_cron(cron)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _check_enabled_quota(db: AsyncSession) -> None:
    count = (await db.execute(
        select(func.count()).select_from(ScheduledTask)
        .where(ScheduledTask.enabled.is_(True))
    )).scalar() or 0
    if count >= scheduler.MAX_ENABLED:
        raise _err(409, "scheduled.enabled_limit_reached",
                   max_enabled=scheduler.MAX_ENABLED)


def _recompute_next_due(task: ScheduledTask, now: datetime) -> None:
    """compute_next_due, surfacing 'cron never matches' as a 422 (e.g. 0 0 31 2 *
    parses fine but has no future slot within the search bound)."""
    try:
        task.next_due_at = scheduler.compute_next_due(task, now)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _run_at_error(problem: str, now: datetime) -> HTTPException:
    if problem == "past":
        return _err(422, "scheduled.run_at_past", now=f"{scheduler._to_local(now):%Y-%m-%d %H:%M}")
    return _err(422, "scheduled.run_at_too_far", max_days=scheduler.MAX_AHEAD.days)


async def _latest_run(db: AsyncSession, task_id: int) -> ScheduledTaskRun | None:
    return await db.scalar(select(ScheduledTaskRun).where(ScheduledTaskRun.task_id == task_id)
                           .order_by(ScheduledTaskRun.id.desc()).limit(1))


# ── list ─────────────────────────────────────────────────────────────────────────────


def _err(status: int, code: str, **params) -> HTTPException:
    """A structured, translatable API error.

    These reach the user through HTTPException detail, and NOTHING translates a
    detail string — so a Chinese sentence here was shown verbatim to an English
    interface. FastAPI allows a dict, and the client already parses structured
    details that carry a `code` (web/src/api/client.ts, the evolve spend-gate
    precedent), so this shape needs no client plumbing beyond the lookup table.
    """
    return HTTPException(status_code=status,
                         detail={"code": code, "params": params})


@router.get("/scheduled-tasks", response_model=list[ScheduledTaskOut])
async def list_scheduled_tasks() -> list[ScheduledTaskOut]:
    async with db_session.AsyncSessionLocal() as db:
        tasks = (await db.scalars(select(ScheduledTask).order_by(ScheduledTask.id))).all()
        latest = await scheduler.latest_runs(db)
        ids = {task.id: task.conversation_id or f"scheduled-{task.id}" for task in tasks}
        gone = set(await db.scalars(sub_sessions.tombstones().where(ConversationContext.id.in_(ids.values()))))
    return [_task_out(task, latest.get(task.id), gone=ids[task.id] in gone or sub_sessions.deleted(ids[task.id]))
            for task in tasks]


# ── create / update / delete ─────────────────────────────────────────────────────────

@router.post("/scheduled-tasks", response_model=ScheduledTaskOut, status_code=201)
async def create_scheduled_task(body: ScheduledTaskCreateIn) -> ScheduledTaskOut:
    async with db_session.AsyncSessionLocal() as db:
        # 0.1.44 one Arslan: a task is run by Arslan itself.
        if body.spawn_id is not None:
            _refuse_spawn(body.spawn_id)
        once, run_at = body.schedule_kind == scheduler.ONCE, _utc_naive(body.run_at)
        _validate_schedule(body.schedule_kind, body.interval_s, body.cron, run_at)
        await _check_enabled_quota(db)
        task = ScheduledTask(
            name=body.name, prompt=body.prompt, spawn_id=None, target="arslan",
            conversation_id=body.conversation_id or scheduler.own_conversation(), schedule_kind=body.schedule_kind,
            interval_s=None if once else body.interval_s, cron=None if once else body.cron,
            run_at=run_at if once else None,
            enabled=True, consecutive_failures=0)
        _recompute_next_due(task, datetime.utcnow())
        db.add(task)
        await db.flush()
        await scheduler.forget_reused_id(db, task.id)     # SUB5a: "make it again" gets the deleted task's id
        await db.commit()
        await db.refresh(task)
        return _task_out(task, None)


@router.put("/scheduled-tasks/{task_id}", response_model=ScheduledTaskOut)
async def update_scheduled_task(task_id: int,
                                body: ScheduledTaskUpdateIn) -> ScheduledTaskOut:
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        data = body.model_dump(exclude_unset=True)
        if "spawn_id" in data:
            # M4 final review I-2: an explicit spawn_id: null would silently
            # orphan the task (the loop can't dispatch without a spawn) — reject.
            if data["spawn_id"] is None:
                raise _err(422, "scheduled.spawn_id_required")
            _refuse_spawn(data["spawn_id"])
        # Validate the EFFECTIVE schedule (current row + patch), then recompute
        # next_due_at only when the schedule actually changed.
        kind = data.get("schedule_kind") or task.schedule_kind
        if (kind == scheduler.ONCE) != (task.schedule_kind == scheduler.ONCE):
            # A form that doesn't know "once" sends the task back as an hourly one when only its name was edited.
            raise _err(422, "scheduled.once_kind_fixed")
        interval_s = data.get("interval_s", task.interval_s)
        cron = data.get("cron", task.cron)
        run_at = _utc_naive(data.get("run_at", task.run_at)) if kind == scheduler.ONCE else None
        if kind == scheduler.ONCE:
            interval_s = cron = None
        changed = (kind, interval_s, cron, run_at) != (task.schedule_kind, task.interval_s,
                                                       task.cron, task.run_at)
        if changed:
            _validate_schedule(kind, interval_s, cron, run_at)
            if kind == scheduler.ONCE:            # a new time: it waits again, finished or paused before
                if not task.enabled:
                    await _check_enabled_quota(db)
                task.enabled, task.paused_reason = True, None
                task.last_fired_at, task.consecutive_failures = None, 0
        if "conversation_id" in data and not data["conversation_id"]:
            # SUB5a: none chosen means the task's own conversation. One it has stays; a task that wrote into one the
            # user chose gets a new one of its own, never `scheduled-<id>` (scheduler.own_conversation).
            data["conversation_id"] = (task.conversation_id if scheduler.is_own_conversation(task)
                                       else scheduler.own_conversation())
        for key, value in data.items():
            setattr(task, key, value)
        task.run_at = run_at
        if kind == scheduler.ONCE:
            task.interval_s = task.cron = None
        if changed:
            _recompute_next_due(task, datetime.utcnow())
        await db.commit()
        await db.refresh(task)
        return _task_out(task, await _latest_run(db, task_id))


@router.delete("/scheduled-tasks/{task_id}")
async def delete_scheduled_task(task_id: int) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        await db.delete(task)   # runs rows CASCADE via FK (PRAGMA foreign_keys=ON)
        await db.commit()
    return {"ok": True}


# ── pause / resume / fire-now ────────────────────────────────────────────────────────

@router.post("/scheduled-tasks/{task_id}/pause", response_model=ScheduledTaskOut)
async def pause_scheduled_task(task_id: int) -> ScheduledTaskOut:
    """Manual pause: enabled=False, next_due cleared. paused_reason is NOT written —
    None reason + disabled = the user's own pause; non-null = auto-pause."""
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        task.enabled = False
        task.next_due_at = None
        await db.commit()
        await db.refresh(task)
        return _task_out(task, await _latest_run(db, task_id))


@router.post("/scheduled-tasks/{task_id}/resume", response_model=ScheduledTaskOut)
async def resume_scheduled_task(task_id: int) -> ScheduledTaskOut:
    """Resume: clear the pause bookkeeping and recompute next_due FORWARD from now.
    After an auto-pause of a stale interval task this fires on the next tick —
    DELIBERATE (review S7). Counts against the MAX_ENABLED quota. A one-time task that has run, or whose time passed
    while it was paused, needs a new time instead: a resume would run it at once."""
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        if task.schedule_kind == scheduler.ONCE and not task.enabled:
            now = datetime.utcnow()
            if task.last_fired_at is not None:
                raise _err(409, "scheduled.once_finished")
            if task.run_at <= now:
                raise _run_at_error("past", now)
        if not task.enabled:
            await _check_enabled_quota(db)
        task.enabled = True
        task.paused_reason = None
        task.consecutive_failures = 0
        _recompute_next_due(task, datetime.utcnow())
        await db.commit()
        await db.refresh(task)
        return _task_out(task, await _latest_run(db, task_id))


@router.post("/scheduled-tasks/{task_id}/seen")
async def mark_scheduled_task_seen(task_id: int) -> dict:
    """INB5: you opened this task, so the runs that could not ask you something up to now stop waiting on you
    (progress.waiting_on_user). They stay listed on the Scheduled page until they expire."""
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        task.seen_at = datetime.utcnow()
        await db.commit()
        return {"seen_at": task.seen_at.isoformat()}


@router.post("/scheduled-tasks/{task_id}/fire-now", status_code=202)
async def fire_scheduled_task_now(task_id: int) -> dict:
    """Fire immediately, bypassing next_due — the same supervised _fire the loop
    uses (in-flight row first, S6 outcome bookkeeping, 3-fail auto-pause all apply).
    Single-flight is respected: an in-flight run → 409. `after_run`: the task's newest run before this one (0: none), so
    the page knows this one in GET .../runs, which may not have it yet, or have it finished already."""
    async with db_session.AsyncSessionLocal() as db:
        task = await _load_task(db, task_id)
        latest = await _latest_run(db, task_id)
    if await scheduler.has_inflight(task_id):
        raise HTTPException(status_code=409, detail="already running")
    scheduler._supervise(scheduler._fire(task))
    return {"status": "accepted", "task_id": task_id, "after_run": latest.id if latest else 0}


# ── history ──────────────────────────────────────────────────────────────────────────

@router.get("/scheduled-tasks/{task_id}/runs",
            response_model=list[ScheduledTaskRunOut])
async def scheduled_task_runs(task_id: int) -> list[ScheduledTaskRunOut]:
    async with db_session.AsyncSessionLocal() as db:
        await _load_task(db, task_id)
        rows = (await db.execute(
            select(ScheduledTaskRun)
            .where(ScheduledTaskRun.task_id == task_id)
            .order_by(ScheduledTaskRun.id.desc()).limit(RUNS_LIMIT)
        )).scalars().all()
    return [ScheduledTaskRunOut(id=r.id, started_at=r.started_at,
                                finished_at=r.finished_at, outcome=r.outcome,
                                run_id=r.run_id, reason=r.reason) for r in rows]
