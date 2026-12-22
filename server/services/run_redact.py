"""Clearing what a run's details say, at two strengths. Neither deletes a run, and both can be repeated.

- The retention sweep (`sweep`): the prompt and the knowledge put into it, each step's full input and output (the
  phone's excerpt of them too), the answer's copies kept for later turns, the texts of the cards the run asked, and its long outputs' saved copies. The run stays
  readable: its steps keep their short summaries.
- The user's "erase details" (`redact_run`, `redact_all`): that, and every other text of the run's tools and cards.
  `_every_text` is the whole difference. What is left says which tool ran, when, how long and whether it worked, a code for
  what went wrong, the usage, and what was answered to each card. What the user typed, the answers in the chat and the
  record an undo needs stay; so does the history of commands on other machines (ssh_audit).

T1/T1b: an answer's copies kept for later turns (arslan_messages.tool_results: what its calls returned;
native_turn: its turn as the model got it, turn context included) are run detail too: the sweep and
"redact all" clear them as they clear a run's steps, and redacting one run clears its answer's (the
answer row carries the run's id, run_recorder sets it at finalize). The history then replays those turns by their
outcome lines (arslan_messages.content), as before T1.

The runs it started (`started`: background jobs, sub-sessions, the turn a command's end woke) are erased with it once they
have ended; one still going is left.

An erase also holds for a run that is still going: its steps are written when it ends, and `RunRecorder.finalize` then
erases them in the same commit (`erased_going`); the rest goes right after (`ended`). What has to wait is marked on disk
(`tool_outputs.wait`) and finished by `resume`, also after a crash."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import String, and_, cast, func, literal, null, or_, select, update

from server.db import session as db_session
from server.db.models import (ApprovalEvent, ArslanMessage, CompanionTask, Judgment, Run, RunStep, ScheduledTaskRun,
                              TaskAttempt, TaskRevision)
from server.services import permission_store

logger = logging.getLogger(__name__)

_KEPT_FOR_LATER = {"tool_results": None, "native_turn": None, "native_receipt": None}

_PROMPT = {"system_prompt": None, "injected_kb": None, "injected_kb_sources": null()}
#: "Erase all" goes in transactions of so many runs, with a pause between them in which other writers get their turn (one
#: that waits asks again every 0.1 s, for 5 s).
_BATCH, _PAUSE_S = 200, 0.12

_BULKY_STEP_KEYS = ("args_full", "result_raw")
_REVIEW_KEEPS = ("kind", "path", "file_id", "url", "query")      # of tool_review.capture's texts, what the target says too

#: What a step still says once every text is erased, besides its numbers and marks: names and codes the program writes.
_STEP_CODES = ("tool", "spawn_name", "kind", "denial", "offline", "refused", "ran_in", "blocked")
_CODE = re.compile(r"(?=.{1,40}$)(?:[a-z]+(?:[._][a-z]+)*|[A-Z]+(?:_[A-Z]+)*)")

#: The runs erased while they were going. In memory: no run outlives this process, and one a crash cut writes no steps.
_going: set[int] = set()

#: In place of a goal, a criterion or a brief that no person typed.
ERASED = "Erased with the run's details."


def erased_going(run_id: int) -> bool:
    """Whether this run was erased and has not ended since."""
    return run_id in _going


async def ended(run_id: int) -> None:
    """The run ended, and what it wrote is committed: one erased meanwhile loses the rest too."""
    if run_id in _going:
        _going.discard(run_id)
        await resume({run_id})


def _without_bulk(step: RunStep) -> None:
    # reassign a new dict so SQLAlchemy detects the JSON change
    kept = {k: v for k, v in (step.detail or {}).items() if k not in _BULKY_STEP_KEYS}
    if isinstance(review := kept.get("review"), dict):      # the phone's: its file, counts and exit code stay
        kept["review"] = {k: v for k, v in review.items() if k in _REVIEW_KEEPS or isinstance(v, int)} | {"left_out": "erased"}
    step.detail = kept


def _any(table, columns):
    """The rows where one of these still holds something: one erased before isn't written again."""
    return or_(*(cast(getattr(table, name), String).is_not(None) for name in columns))


async def _erase(db, runs, messages, cards, *, clear=_without_bulk) -> set[int]:
    """Clear these runs, these messages' kept copies and these cards (one condition each), and return the runs' ids.
    Nothing is committed. A run that ends meanwhile has written its steps before the first UPDATE here gets the write lock,
    and they are read after it, or it gets that lock after our commit and finds itself in `_going`."""
    await db.execute(update(Run).where(runs, _any(Run, _PROMPT)).values(**_PROMPT))
    ids = set((await db.execute(select(Run.id).where(runs))).scalars())
    for step in (await db.execute(select(RunStep).join(Run, Run.id == RunStep.run_id).where(runs))).scalars():
        clear(step)
    await db.execute(update(ArslanMessage).where(messages, _any(ArslanMessage, _KEPT_FOR_LATER)).values(**_KEPT_FOR_LATER))
    await permission_store.erase_texts(db, cards)
    return ids


async def erase(db, runs: set[int] | None) -> set[int]:
    """The user's erase of these runs (None: of what names no run there is), in the caller's transaction: the sweep's, and
    every other text. Returns the runs there are."""
    def of(column, name=lambda run_id: run_id, there=select(Run.id)):
        return or_(column.is_(None), column.not_in(there)) if runs is None else column.in_([name(one) for one in runs])
    messages = of(ArslanMessage.run_id)
    cards = of(ApprovalEvent.run_id, "run:{}".format, select(literal("run:") + cast(Run.id, String)))
    ids = await _erase(db, of(Run.id), messages, cards, clear=_without_texts)
    _going.update((await db.execute(select(Run.id).where(of(Run.id), Run.status == "recording"))).scalars())
    await db.execute(update(Run).where(of(Run.id)).values(error_text=None))
    # The run's own copy of its answer stays only where the chat shows the same text. One pass over the answers.
    shown = select(ArslanMessage.run_id).join(Run, Run.id == ArslanMessage.run_id).where(messages, func.instr(
        func.coalesce(ArslanMessage.display_content, ArslanMessage.content), func.trim(Run.final_output, " \n\t")) > 0)
    await db.execute(update(Run).where(of(Run.id), Run.final_output.is_not(None), Run.id.not_in(shown.correlate(None)))
                     .values(final_output=None).execution_options(synchronize_session=False))
    await db.execute(update(Judgment).where(of(Judgment.run_id)).values(state={}, state_hash=""))
    await db.execute(update(ScheduledTaskRun).where(ScheduledTaskRun.run_id.is_not(None), of(ScheduledTaskRun.run_id))
                     .values(reason=None))                  # the run's error text
    from server.orchestrator import turn_tools
    for answer in (await db.execute(select(ArslanMessage).where(
            messages, ArslanMessage.role == "arslan", ArslanMessage.display_content.is_not(None),
            ArslanMessage.content.contains(turn_tools.OPEN)))).scalars():
        answer.content = turn_tools.without_texts(answer.content)
    for notice in (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None), of(
            func.json_extract(ArslanMessage.background_end, "$.run_id"))))).scalars():
        erase_notice(notice)
    await _erase_told(db, ids)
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


def erase_notice(notice: ArslanMessage) -> None:
    """The message about a background command's end keeps that it ended, and how."""
    from server.services import background_tasks
    record = json.loads(notice.background_end)
    notice.display_content = f"Background command {record.get('id')} ended. {background_tasks.ERASED}"
    notice.content = _framed(notice.content, notice.display_content)
    notice.background_end = json.dumps({**record, "command": "", "log": None})


def _framed(before: str, text: str) -> str:
    """`text` under the header that marked `before` as outside content: later turns still start as having read some."""
    from server.orchestrator import untrusted
    header = next((one for one in (untrusted.JOB_RESULT_FROM_OUTSIDE, *untrusted.USER_FRAMES) if before.startswith(one)), None)
    return f"{header}\n{text}" if header else text


async def _erase_told(db, ids: set[int]) -> None:
    """What the background jobs among these runs were told to do: a goal, criteria or a sub-session's brief that a tool
    wrote is a tool's text. What the user typed stays: a goal one of his messages there holds, with the criteria he gave
    from the phone (`phone_reads.start_task`), and a `/goal`. A job at work still needs its own; it goes when that ends."""
    from server.services import background_jobs, net_policy, phone_reads, side_chats, sub_sessions
    jobs: dict[tuple[str, str], set[int]] = defaultdict(set)
    driver = CompanionTask.privacy["driver"]
    for task_id, conversation, runs in await db.execute(select(
            CompanionTask.id, CompanionTask.conversation_id, TaskAttempt.run_ids).join(
            TaskAttempt, TaskAttempt.task_id == CompanionTask.id).where(
            driver["kind"].as_string() == "background", driver["goal"].as_boolean().is_(None))):
        jobs[task_id, conversation].update(runs or ())
    for (task_id, conversation), runs in jobs.items():
        if not runs & ids or task_id in background_jobs.live():
            continue
        mine = (await db.execute(select(ArslanMessage).where(
            ArslanMessage.conversation_id == conversation, ArslanMessage.role == "user"))).scalars().all()
        first = net_policy._brief_id(conversation, [message.id for message in mine])
        briefs = [message for message in mine if message.id == first or message.source == sub_sessions.BRIEF_SOURCE]
        said = [" ".join((message.display_content or message.content).split()) for message in mine
                if message not in briefs and message.source != side_chats.BACK_SOURCE]

        def typed(text: str) -> bool:
            return any(" ".join(text.split()) in one for one in said)
        for run in (await db.execute(select(Run).where(Run.id.in_(runs)))).scalars():
            run.user_message = run.user_message if typed(run.user_message) else ERASED
        for revision in (await db.execute(select(TaskRevision).where(TaskRevision.task_id == task_id))).scalars():
            spec, his = revision.spec, typed(revision.spec["instruction"])
            revision.spec = {**spec, "instruction": spec["instruction"] if his else ERASED,
                             "acceptance": spec["acceptance"] if his and conversation.startswith(phone_reads.TASK_PREFIX)
                             else [_check(one) for one in spec["acceptance"]]}
        for brief in briefs:
            brief.content, brief.display_content = _framed(brief.content, ERASED), ERASED


def _check(check: dict) -> dict:
    """An acceptance check without its words: its result still says which one it is of, and how it was judged."""
    from server.services.task_service import ANSWER_DELIVERED
    if check.get("id") == ANSWER_DELIVERED["id"]:
        return check
    rule = check.get("rule") and {key: value for key, value in check["rule"].items()
                                  if key in ("kind", "when", "locale") or isinstance(value, int)}
    return {**check, "description": ERASED, "rule": rule or None}


async def started(db, run_id: int) -> tuple[set[int], dict]:
    """The runs of the work this run started that has ended, as far down as that goes, and in numbers: `ended`; `going`,
    which an erase leaves; `older_unknown` when it started some that can't be told, since their ids name no run
    (`background_jobs.started_by`: work from before v0.1.68, or stopped before it began)."""
    from server.services import background_jobs
    live = background_jobs.live()
    jobs: dict[str, set[int]] = {job_id: set() for job_id in live}
    for job_id, runs in await db.execute(select(TaskAttempt.task_id, TaskAttempt.run_ids).where(
            TaskAttempt.task_id.startswith(background_jobs.BY_RUN))):
        jobs.setdefault(job_id, set()).update(runs or ())
    below: dict[str, set[int]] = {}
    queue = [run_id]
    while queue:
        run = queue.pop()
        for job_id, runs in jobs.items():
            if job_id not in below and background_jobs.started_by(job_id) == run:     # each once: a circle ends
                below[job_id] = runs
                queue += runs
    ended = [job_id for job_id in below if job_id not in live]
    known = sum(background_jobs.started_by(job_id) == run_id for job_id in below)
    calls = await db.scalar(select(func.count()).select_from(RunStep).where(
        RunStep.run_id == run_id, RunStep.ref["tool"].as_string().in_(background_jobs.START_TOOLS), RunStep.ref["ok"].as_boolean()))
    # a command's end from before then doesn't say whose it was, nor whether it woke a turn
    untold = await db.scalar(select(ArslanMessage.id).join(Run, Run.conversation_id == ArslanMessage.conversation_id).where(
        Run.id == run_id, ArslanMessage.timestamp >= Run.started_at, ArslanMessage.background_end.is_not(None),
        func.json_type(ArslanMessage.background_end, "$.run_id").is_(None)).limit(1))
    return set().union(*(below[job_id] for job_id in ended)), {
        "ended": len(ended), "going": len(below) - len(ended), "older_unknown": calls > known or untold is not None}


async def redact_run(run_id: int) -> dict:
    """The user's "erase details" for one run, and for what it started that has ended. No-op if the run doesn't exist.
    `outputs`: how the files stand (`_erase_files`); `started`: `started`'s numbers."""
    async with db_session.AsyncSessionLocal() as db:
        below, numbers = await started(db, run_id)
    return {"outputs": await _redact({run_id} | below), "started": numbers}


async def redact_all() -> tuple[int, str]:
    """The same for every run, in batches, and for what names no run. Returns how many, and how their files stand."""
    ids: set[int] = set()
    while True:                                 # by id, so one that began meanwhile is reached too
        async with db_session.AsyncSessionLocal() as db:
            batch = set((await db.execute(select(Run.id).where(Run.id > max(ids, default=0)).order_by(Run.id).limit(_BATCH))).scalars())
            if not batch:
                break
            await _commit_erase(db, batch)
        ids |= batch
        await asyncio.sleep(_PAUSE_S)
    async with db_session.AsyncSessionLocal() as db:
        await _commit_erase(db, None)
        outputs = _erase_files(ids, everything=True)
        await db_session.drop_old_pages(db)
    return len(ids), outputs


async def resume(runs: set[int] | None = None) -> None:
    """Finish the erases that had to wait: these runs', or every one marked whose run, job and commands are over. One that
    fails stays marked."""
    from server.services import background_jobs, background_tasks, tool_outputs
    try:
        if runs is None:
            runs = tool_outputs.waiting() - _going - background_tasks.running_runs() - background_jobs.live_runs()
        if runs:
            await _redact(runs)
    except Exception as exc:  # noqa: BLE001 — whoever ends meanwhile goes on; `tidy` tries it again
        logger.warning("a waiting erase wasn't finished: %s", type(exc).__name__)


async def _redact(runs: set[int]) -> str:
    async with db_session.AsyncSessionLocal() as db:
        await _commit_erase(db, runs)
        outputs = _erase_files(runs)
        await db_session.drop_old_pages(db)
    return outputs


async def _commit_erase(db, runs: set[int] | None) -> None:
    """`erase`, and what memory holds of these runs' conversations: the last look at each window, what worked in the last
    turn."""
    from server.services import desktop_status, lessons, look_diff
    ids = await erase(db, runs)
    conversations = (await db.execute(select(Run.conversation_id).where(Run.id.in_(ids)).distinct())).scalars().all()
    await db.commit()
    for conversation in conversations:
        look_diff.forget(conversation)
        lessons.forget_turn(conversation)
        desktop_status.forget_jobs(conversation)


async def sweep(retention_days: int) -> int:
    """Clear runs older than *retention_days*, less strictly than the user's erase (`erase` is not for it), at start.
    retention_days <= 0 is a no-op. Returns the number of runs cleared."""
    from server.services import background_tasks, tool_outputs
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
        tool_outputs.erase(ids.__contains__, keep=background_tasks.open_logs())
        await db_session.drop_old_pages(db)
    return len(ids)


# -- files ---------------------------------------------------------------------------------------------------------------

def _erase_files(runs: set[int], *, everything: bool = False) -> str:
    """After the commit: what these runs' calls left outside the database (ended commands, finished jobs, the list of Hands
    calls, saved long outputs); with `everything`, also what names no run. `erased`; `later` when a run, its job or a
    background command of one is still going (it goes when that ends, a restart included); `failed` when something stayed:
    what is marked is tried again (`resume`). Runs on the event loop without a pause, so none of them ends in between."""
    from server.services import background_jobs, background_tasks, hands_service, tool_outputs
    over = runs - _going
    busy = runs & (_going | background_tasks.running_runs() | background_jobs.live_runs())

    def gone(run: int | None) -> bool:
        return run in over or everything and run not in _going
    background_tasks.forget(gone)
    background_jobs.forget(over)
    left = hands_service.erase_trace(gone)
    if None in left and not everything:         # it couldn't be read: whether it names one of these is unknown
        left |= over
    try:
        marked = tool_outputs.wait(busy | {run for _, run in tool_outputs.copies() if run in over})
        left |= tool_outputs.erase(gone, keep=background_tasks.open_logs())
        marked &= tool_outputs.wait(left - {None})
        tool_outputs.end_wait(over - busy - left)
    except OSError as exc:                      # their folder can't be read or written
        logger.warning("saved outputs couldn't be erased: %s", type(exc).__name__)
        return "failed"
    return "failed" if left or not marked else "later" if busy else "erased"


async def tidy() -> None:
    """At start, before the sweep, and every minute from the scheduler's loop: the erases that waited, and saved outputs
    past their days."""
    from server.services import background_tasks, tool_outputs
    await resume()
    tool_outputs.prune(background_tasks.open_logs())
