"""Clearing what a run's details say, at two strengths. Neither deletes a run, and both can be repeated.

- The retention sweep (`sweep`): the prompt and the knowledge put into it, each step's full input and output (the
  phone's excerpt of them too), the answer's copies kept for later turns, the texts of the cards the run asked, and its long outputs' saved copies. The run stays
  readable: its steps keep their short summaries.
- The user's "erase details" (`redact_run`, `redact_all`): that, and every other text of the run's tools and cards.
  `_every_text` is the whole difference. What is left says which tool ran, when, how long and whether it worked, a code for
  what went wrong, the usage, and what was answered to each card. The user's message, the answer in the chat and the record
  an undo needs stay; so does the history of commands on other machines (ssh_audit).

T1/T1b: an answer's copies kept for later turns (arslan_messages.tool_results: what its calls returned;
native_turn: its turn as the model got it, turn context included) are run detail too: the sweep and
"redact all" clear them as they clear a run's steps, and redacting one run clears its answer's (the
answer row carries the run's id, run_recorder sets it at finalize). The history then replays those turns by their
outcome lines (arslan_messages.content), as before T1.

An erase also holds for a run that is still going: its steps are written when it ends, and `RunRecorder.finalize` then
erases them in the same commit (`erased_going`); its files go right after (`ended`)."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta

from sqlalchemy import String, and_, cast, exists, func, literal, null, or_, select, update

from server.db import session as db_session
from server.db.models import ApprovalEvent, ArslanMessage, Run, RunStep
from server.services import permission_store

logger = logging.getLogger(__name__)

_KEPT_FOR_LATER = {"tool_results": None, "native_turn": None, "native_receipt": None}

_BULKY_STEP_KEYS = ("args_full", "result_raw")
_REVIEW_KEEPS = ("kind", "path", "file_id", "url", "query")      # of tool_review.capture's texts, what the target says too

#: What a step still says once every text is erased, besides its numbers and marks: names and codes the program writes.
_STEP_CODES = ("tool", "spawn_name", "kind", "denial", "offline", "refused", "ran_in", "blocked")
_CODE = re.compile(r"(?=.{1,40}$)(?:[a-z]+(?:[._][a-z]+)*|[A-Z]+(?:_[A-Z]+)*)")

#: The runs erased while they were going. In memory: no run outlives this process, and one a crash cut writes no steps.
_going: set[int] = set()

_PRUNE_EVERY_S = 3600
_last_prune = {"at": 0.0}


def erased_going(run_id: int) -> bool:
    """Whether this run was erased and has not ended since."""
    return run_id in _going


async def ended(run_id: int) -> None:
    """The run ended, and what it wrote is committed: one erased meanwhile loses its files too."""
    if run_id not in _going:
        return
    _going.discard(run_id)
    _erase_files({run_id}, every_text=True)
    async with db_session.AsyncSessionLocal() as db:
        await db_session.drop_old_pages(db)


def _without_bulk(step: RunStep) -> None:
    # reassign a new dict so SQLAlchemy detects the JSON change
    kept = {k: v for k, v in (step.detail or {}).items() if k not in _BULKY_STEP_KEYS}
    if isinstance(review := kept.get("review"), dict):      # the phone's: its file, counts and exit code stay
        kept["review"] = {k: v for k, v in review.items() if k in _REVIEW_KEEPS or isinstance(v, int)} | {"left_out": "erased"}
    step.detail = kept


async def _erase(db, runs, messages, cards, *, clear=_without_bulk) -> set[int]:
    """Clear these runs, these messages' kept copies and these cards (one condition each), and return the runs' ids.
    Nothing is committed. A run that ends meanwhile has written its steps before the first UPDATE here gets the write lock,
    and they are read after it, or it gets that lock after our commit and finds itself in `_going`."""
    await db.execute(update(Run).where(runs).values(system_prompt=None, injected_kb=None, injected_kb_sources=null()))
    ids = set((await db.execute(select(Run.id).where(runs))).scalars())
    for step in (await db.execute(select(RunStep).join(Run, Run.id == RunStep.run_id).where(runs))).scalars():
        clear(step)
    await db.execute(update(ArslanMessage).where(messages).values(**_KEPT_FOR_LATER))
    await permission_store.erase_texts(db, cards)
    return ids


async def _every_text(db, runs, messages, cards, notices) -> set[int]:
    """The user's erase: the sweep's, and every other text, in the same transaction. `notices`: which messages about a
    background command's end go with these runs. `user_message` stays: it is what the user asked, and a failed turn's
    notice finds its run by it."""
    ids = await _erase(db, runs, messages, cards, clear=_without_texts)
    _going.update((await db.execute(select(Run.id).where(runs, Run.status == "recording"))).scalars())
    await db.execute(update(Run).where(runs).values(error_text=None))
    # The run's own copy of its answer stays only where the chat shows the same text.
    in_chat = exists(select(ArslanMessage.id).where(
        ArslanMessage.conversation_id == Run.conversation_id,
        func.instr(func.coalesce(ArslanMessage.display_content, ArslanMessage.content),
                   func.trim(Run.final_output, " \n\t")) > 0))
    await db.execute(update(Run).where(runs, Run.final_output.is_not(None), ~in_chat).values(final_output=None)
                     .execution_options(synchronize_session=False))
    from server.services import background_tasks
    for notice in (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None), notices))).scalars():
        record = json.loads(notice.background_end)
        notice.content = notice.display_content = f"Background command {record.get('id')} ended. {background_tasks.ERASED}"
        notice.background_end = json.dumps({**record, "command": "", "log": None})
    return ids


def _without_texts(step: RunStep) -> None:
    from server.services import run_process
    step.ref, step.detail = _codes(step.ref), _codes({**(step.detail or {}), **run_process.outcome(step.detail or {})})


def _codes(stored: dict | None) -> dict:
    """What is no text: numbers, marks, the program's own names and codes, and a command's window (`ran`). A field this
    doesn't know is a text."""
    kept = {k: v for k, v in (stored or {}).items() if isinstance(v, (bool, int, float)) or k in _STEP_CODES}
    if "refused" in kept and not _CODE.fullmatch(str(kept["refused"])):
        kept["refused"] = "refused"                 # a tool's own answer can bring this one
    if isinstance(ran := (stored or {}).get("ran"), dict):
        kept["ran"] = {k: v for k, v in ran.items() if isinstance(v, (int, float))}
    return kept


async def erase_run(db, run_id: int) -> set[int]:
    """The user's erase of one run, in the caller's transaction."""
    return await _every_text(
        db, Run.id == run_id, ArslanMessage.run_id == run_id, ApprovalEvent.run_id == f"run:{run_id}",
        func.json_extract(ArslanMessage.background_end, "$.run_id") == run_id)


async def redact_run(run_id: int) -> str:
    """The user's "erase details" for one run. No-op if the run doesn't exist. How its files stand is returned
    (`_erase_files`)."""
    async with db_session.AsyncSessionLocal() as db:
        ids = await erase_run(db, run_id)
        await db.commit()
        outputs = _erase_files(ids, every_text=True)
        await db_session.drop_old_pages(db)
    return outputs


async def redact_all() -> tuple[int, str]:
    """The same for every run. Returns how many, and how their files stand."""
    began = time.time()
    async with db_session.AsyncSessionLocal() as db:
        ids = await _every_text(db, Run.id.is_not(None), ArslanMessage.id.is_not(None), ApprovalEvent.id.is_not(None),
                                ArslanMessage.id.is_not(None))
        await db.commit()
        outputs = _erase_files(ids, every_text=True, untied_before=began)
        await db_session.drop_old_pages(db)
    return len(ids), outputs


async def sweep(retention_days: int) -> int:
    """Clear runs older than *retention_days*, less strictly than the user's erase (`_every_text` is not for it).
    retention_days <= 0 clears no run. Returns the number of runs cleared. Saved outputs past their own days go in any case."""
    tidy_outputs(now=True)
    if not retention_days or retention_days <= 0:
        return 0
    cutoff = datetime.utcnow() - timedelta(days=retention_days)
    # C7c-5a: no run is exempt any more. The E2 exemption kept replay runs cited by an
    # evolution proposal; nothing has written one since the evolution loop went.
    old = and_(Run.created_at < cutoff, Run.status != "recording")
    async with db_session.AsyncSessionLocal() as db:
        # A card goes with its run; one of no run by its own age.
        ids = await _erase(db, old, ArslanMessage.timestamp < cutoff, or_(
            ApprovalEvent.created_at < cutoff,
            ApprovalEvent.run_id.in_(select(literal("run:") + cast(Run.id, String)).where(old))))
        await db.commit()
        _erase_files(ids, every_text=False, untied_before=time.time() - retention_days * 86400)
        await db_session.drop_old_pages(db)
    return len(ids)


# -- files ---------------------------------------------------------------------------------------------------------------

def _erase_files(runs: set[int], *, every_text: bool, untied_before: float | None = None) -> str:
    """After the commit: these runs' saved long outputs (`tool_outputs`), and for the user's erase what else their calls left
    outside the database. `erased`; `later` when a run or a background command of one is still going (they go when it
    ends, a restart included); `failed` when a file stayed. Runs on the event loop without a pause, so no run and no command
    ends in between."""
    from server.services import background_tasks, hands_service, tool_outputs
    try:
        busy = _going | background_tasks.running_runs()
        waits = runs & busy
        tool_outputs.wait(waits | (runs & {run for _, run in tool_outputs.copies() if run is not None}))
        left = settle(untied_before=untied_before)
        if every_text:
            background_tasks.forget(runs - _going)
            hands_service.erase_trace(runs - _going)
        return "failed" if left else "later" if waits else "erased"
    except OSError as exc:
        logger.warning("a run's files couldn't be erased: %s", type(exc).__name__)
        return "failed"


def settle(*, untied_before: float | None = None) -> set[int | None]:
    """Delete the saved outputs of every run that waits for it (`tool_outputs.wait`) and is no longer going, but for a log
    a background command still writes."""
    from server.services import background_tasks, tool_outputs
    return tool_outputs.erase(tool_outputs.waiting() - _going, keep=background_tasks.open_logs(),
                              keep_runs=background_tasks.running_runs(), untied_before=untied_before)


def tidy_outputs(*, now: bool = False) -> None:
    """At start, and hourly from the scheduler's loop: saved outputs older than their days go, and what an erase left
    waiting."""
    from server.services import background_tasks, tool_outputs
    if not now and _last_prune["at"] and time.monotonic() - _last_prune["at"] < _PRUNE_EVERY_S:
        return
    _last_prune["at"] = time.monotonic()
    try:
        settle()
        tool_outputs.prune(background_tasks.open_logs())
    except OSError as exc:
        logger.warning("saved outputs not pruned (non-fatal): %s", type(exc).__name__)
