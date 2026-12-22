"""Privacy retention for run debug detail. Clears ONLY the SENSITIVE + BULKY fields
(system_prompt, injected_kb, injected_kb_sources, per-step args_full/result_raw) while
keeping stats (scores, timings, summaries). Never deletes a run row. Shared by the boot
sweep and the manual redact endpoints. Idempotent.

T1/T1b: an answer's copies kept for later turns (arslan_messages.tool_results: what its calls returned;
native_turn: its turn as the model got it, turn context included) are run detail too: the sweep and
"redact all" clear them as they clear a run's steps, and redacting one run clears its answer's (the
answer row carries the run's id, run_recorder sets it at finalize). The history then replays those turns by their
outcome lines (arslan_messages.content), as before T1.

v0.1.68: so are the texts of the cards a run asked (`permission_store.erase_texts`); what was decided, and when, stays. An
erase also holds for a run that is still going: its steps are written when it ends, and `RunRecorder.finalize` then
erases them in the same commit (`erased_going`)."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import String, cast, literal, null, or_, select, update

from server.db import session as db_session
from server.db.models import ApprovalEvent, ArslanMessage, Run, RunStep
from server.services import permission_store

_KEPT_FOR_LATER = {"tool_results": None, "native_turn": None, "native_receipt": None}

_BULKY_STEP_KEYS = ("args_full", "result_raw")

#: The runs erased while they were going. In memory: no run outlives this process, and one a crash cut writes no steps.
_going: set[int] = set()


def erased_going(run_id: int) -> bool:
    """Whether this run was erased and has not ended since."""
    return run_id in _going


def ended(run_id: int) -> None:
    _going.discard(run_id)


def _scrub_steps(steps: list[RunStep]) -> None:
    for step in steps:
        if step.detail and any(k in step.detail for k in _BULKY_STEP_KEYS):
            # reassign a new dict so SQLAlchemy detects the JSON change
            step.detail = {k: v for k, v in step.detail.items() if k not in _BULKY_STEP_KEYS}


async def _erase(db, runs, messages, cards) -> int:
    """Clear these runs, these messages' kept copies and these cards (one condition each), and return how many runs.
    Nothing is committed. The order matters: a run that ends meanwhile either finds itself in `_going`, or has written
    its steps before the first UPDATE here gets the write lock, and they are read after it."""
    _going.update((await db.execute(select(Run.id).where(runs, Run.status == "recording"))).scalars())
    count = (await db.execute(update(Run).where(runs).values(
        system_prompt=None, injected_kb=None, injected_kb_sources=null()))).rowcount
    _scrub_steps(list((await db.execute(select(RunStep).join(Run, Run.id == RunStep.run_id).where(runs))).scalars()))
    await db.execute(update(ArslanMessage).where(messages).values(**_KEPT_FOR_LATER))
    await permission_store.erase_texts(db, cards)
    return count


async def erase_run(db, run_id: int) -> None:
    """`redact_run` in the caller's transaction."""
    await _erase(db, Run.id == run_id, ArslanMessage.run_id == run_id, ApprovalEvent.run_id == f"run:{run_id}")


async def redact_run(run_id: int) -> None:
    """Clear sensitive/bulky fields for a single run. No-op if the run doesn't exist. Idempotent."""
    async with db_session.AsyncSessionLocal() as db:
        await erase_run(db, run_id)
        await db.commit()


async def redact_all() -> int:
    """Clear sensitive/bulky fields for every run. Returns the number of runs touched."""
    async with db_session.AsyncSessionLocal() as db:
        count = await _erase(db, Run.id.is_not(None), ArslanMessage.id.is_not(None), ApprovalEvent.id.is_not(None))
        await db.commit()
        return count


async def sweep(retention_days: int) -> int:
    """Redact runs older than *retention_days*. retention_days <= 0 disables the sweep
    (returns 0 without touching anything). Returns the number of runs redacted."""
    if not retention_days or retention_days <= 0:
        return 0
    cutoff = datetime.utcnow() - timedelta(days=retention_days)
    # C7c-5a: no run is exempt any more. The E2 exemption kept replay runs cited by an
    # evolution proposal; nothing has written one since the evolution loop went.
    old = Run.created_at < cutoff
    async with db_session.AsyncSessionLocal() as db:
        # A card goes with its run; one of no run by its own age.
        count = await _erase(db, old, ArslanMessage.timestamp < cutoff, or_(
            ApprovalEvent.created_at < cutoff,
            ApprovalEvent.run_id.in_(select(literal("run:") + cast(Run.id, String)).where(old))))
        await db.commit()
        return count
