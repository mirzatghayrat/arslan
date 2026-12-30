"""Clearing what a run's details say, at two strengths. Neither deletes a run, and both can be repeated.

- The retention sweep (`sweep`): the prompt and the knowledge put into it, each step's full input and output (the
  phone's excerpt of them too), the answer's copies kept for later turns, the texts of the cards the run asked, and its
  long outputs' saved copies. The run stays readable: its steps keep their short summaries.
- The user's "erase details" (`redact_run`, `redact_all`): that, and every other text of the run's tools and cards.
  `erase` is the whole difference. What is left says which tool ran, when, how long and whether it worked, a code for
  what went wrong, the usage, and what was answered to each card. What the user typed, the answers in the chat and the
  record an undo needs stay; so does the history of commands on other machines (ssh_audit).

T1/T1b: an answer's copies kept for later turns (arslan_messages.tool_results: what its calls returned;
native_turn: its turn as the model got it, turn context included) are run detail too: the sweep and
"redact all" clear them as they clear a run's steps, and redacting one run clears its answer's (the
answer row carries the run's id, run_recorder sets it at finalize). The history then replays those turns by their
outcome lines (arslan_messages.content), as before T1.

One rule for everything a run started (`started`: background jobs, sub-sessions, the turn a command's end woke): it is
erased with the run, and what is still going when it ends. An erase never stops anything.

What has to wait is marked on disk (`tool_outputs.wait`) by its run, which stays marked while it, or anything it started, is
going (`_busy`), and is finished by `resume`, also after a crash. `resume` erases as the click did, down the chain again, so
it doesn't matter in which order things end, nor what they started after the click.

What the delete tool moved to the Trash (`trashed_items`: the user's own paths) is run detail too: its rows go."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import String, and_, cast, delete, func, literal, null, or_, select, update

from server.db import session as db_session
from server.db.companion_models import ConversationContext
from server.db.models import (AppEvent, ApprovalEvent, ArslanMessage, CompanionTask, Judgment, Run, RunStep, ScheduledTask,
                              ScheduledTaskRun, TaskAttempt, TaskRevision, TrashedItem)
from server.services import opened_pages, permission_store

logger = logging.getLogger(__name__)

_KEPT_FOR_LATER = {"tool_results": None, "native_turn": None, "native_receipt": None}

_PROMPT = {"system_prompt": None, "injected_kb": None, "injected_kb_sources": null()}
#: "Erase all" goes in transactions of so many runs, with a pause between them in which other writers get their turn (one
#: that waits asks again every 0.1 s, for 5 s).
_BATCH, _PAUSE_S = 200, 0.12

_BULKY_STEP_KEYS = ("args_full", "result_raw", "net_reached")
_REVIEW_KEEPS = ("kind", "path", "file_id", "url", "query")      # of tool_review.capture's texts, what the target says too

#: What a step still says once every text is erased, besides its numbers and marks: names and codes the program writes.
_STEP_CODES = ("tool", "spawn_name", "kind", "denial", "offline", "refused", "ran_in", "blocked", "sub_session_id")
_CODE = re.compile(r"(?=.{1,40}$)(?:[a-z]+(?:[._][a-z]+)*|[A-Z]+(?:_[A-Z]+)*)")

#: The runs erased while they were going. In memory: no run outlives this process, and one a crash cut writes no steps.
_going: set[int] = set()
_erased: set[int] = set()                       # and every run erased since the start

#: No run has this number: its mark says that the search index still has to be merged, after "all" or after messages were
#: deleted (`messages_go`).
_INDEX = 0
_deletes = 0                                    # how often messages were deleted since the start

#: In place of a goal, a criterion or a brief that no person typed.
ERASED = "Erased with the run's details."


def erased_going(run_id: int) -> bool:
    """Whether this run was erased and has not ended since."""
    return run_id in _going


def was_erased(run_id: int | None) -> bool:
    """For who writes about a run after it: its text must not come back."""
    return run_id in _erased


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


async def _erase(db, runs, messages, cards, moved, *, clear=_without_bulk) -> set[int]:
    """Clear these runs, these messages' kept copies and these cards, delete the rows of what these runs moved to the Trash
    (one condition each), and return the runs' ids.
    Nothing is committed. A run that ends meanwhile has written its steps before the first UPDATE here gets the write lock,
    and they are read after it, or it gets that lock after our commit and finds itself in `_going` (`ended`)."""
    await db.execute(update(Run).where(runs, _any(Run, _PROMPT)).values(**_PROMPT))
    ids = set((await db.execute(select(Run.id).where(runs))).scalars())
    for step in (await db.execute(select(RunStep).join(Run, Run.id == RunStep.run_id).where(runs))).scalars():
        clear(step)
    await db.execute(update(ArslanMessage).where(messages, _any(ArslanMessage, _KEPT_FOR_LATER)).values(**_KEPT_FOR_LATER))
    await permission_store.erase_texts(db, cards)
    await db.execute(delete(TrashedItem).where(moved))
    return ids


async def erase(db, runs: set[int] | None) -> set[int]:
    """The user's erase of these runs (None: of what names no run there is), in the caller's transaction: the sweep's, and
    every other text. Returns the runs there are."""
    def of(column, name=lambda run_id: run_id, there=select(Run.id)):
        return or_(column.is_(None), column.not_in(there)) if runs is None else column.in_([name(one) for one in runs])
    messages = of(ArslanMessage.run_id)
    cards = of(ApprovalEvent.run_id, "run:{}".format, select(literal("run:") + cast(Run.id, String)))
    ids = await _erase(db, of(Run.id), messages, cards, of(TrashedItem.run_id), clear=_without_texts)
    _erased.update(ids)
    _going.update((await db.execute(select(Run.id).where(of(Run.id), Run.status == "recording"))).scalars())
    await db.execute(update(Run).where(of(Run.id)).values(error_text=None))
    # The run's own copy of its answer stays only where the chat shows the same text. One pass over the answers; what the
    # user wrote is none, though a message the turn read as it ran carries its run too.
    shown = select(ArslanMessage.run_id).join(Run, Run.id == ArslanMessage.run_id).where(
        messages, ArslanMessage.role == "arslan", func.instr(
            func.coalesce(ArslanMessage.display_content, ArslanMessage.content), func.trim(Run.final_output, " \n\t")) > 0)
    await db.execute(update(Run).where(of(Run.id), Run.final_output.is_not(None), Run.id.not_in(shown.correlate(None)))
                     .values(final_output=None).execution_options(synchronize_session=False))
    await db.execute(update(Judgment).where(of(Judgment.run_id)).values(state={}, state_hash=""))
    await _erase_reasons(db, and_(ScheduledTaskRun.run_id.is_not(None), of(ScheduledTaskRun.run_id)))
    from server.orchestrator import turn_tools
    for answer in (await db.execute(select(ArslanMessage).where(
            messages, ArslanMessage.role == "arslan", ArslanMessage.display_content.is_not(None),
            ArslanMessage.content.contains(turn_tools.OPEN)))).scalars():
        answer.content = turn_tools.without_texts(answer.content)
    for notice in (await db.execute(select(ArslanMessage).where(ArslanMessage.background_end.is_not(None), of(
            func.json_extract(ArslanMessage.background_end, "$.run_id"))))).scalars():
        erase_notice(notice)
    await _erase_told(db, None if runs is None else ids)
    return ids


def _without_texts(step: RunStep) -> None:
    from server.services import run_process
    detail = step.detail or {}
    if (step.ref or {}).get("tool") == "start_sub_session" and (child := run_process._result(detail).get("sub_session_id")):
        detail = {**detail, "sub_session_id": child}        # by which its brief is found, also after this erase
    step.ref, step.detail = _codes(step.ref), _codes({**detail, **run_process.outcome(detail)})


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
    if not record.get("command") and not record.get("log"):     # erased before, or stored without it
        return
    how = "went on after a stop" if record.get("left") == "listens" else "ended"         # `background_tasks._post_left`
    notice.display_content = f"Background command {record.get('id')} {how}. {background_tasks.ERASED}"
    notice.content = _framed(notice.content, notice.display_content)
    record.pop("capability", None)
    notice.background_end = json.dumps({**record, "command": "", "log": None})


def _framed(before: str, text: str) -> str:
    """`text` under the header that marked `before` as outside content: later turns still start as having read some."""
    from server.orchestrator import untrusted
    header = next((one for one in (untrusted.JOB_RESULT_FROM_OUTSIDE, *untrusted.USER_FRAMES) if before.startswith(one)), None)
    return f"{header}\n{text}" if header else text


async def _erase_reasons(db, fires) -> None:
    """The error text of these fires of a schedule: also in why it paused itself, and in the chat's notice of that
    (`scheduler.record_outcome`)."""
    for fire, task in (await db.execute(select(ScheduledTaskRun, ScheduledTask).join(
            ScheduledTask, ScheduledTask.id == ScheduledTaskRun.task_id).where(fires, ScheduledTaskRun.reason != ""))).all():
        if (task.paused_reason or "").endswith(f":{fire.reason[:500]}"):
            task.paused_reason = task.paused_reason.removesuffix(fire.reason[:500]) + ERASED
        for notice in (await db.execute(select(ArslanMessage).where(
                ArslanMessage.conversation_id == (task.conversation_id or f"scheduled-{task.id}"), ArslanMessage.role == "arslan",
                ArslanMessage.run_id.is_(None), func.instr(ArslanMessage.content, f"已自动暂停:{fire.reason}") > 0))).scalars():
            notice.content = notice.content.split("已自动暂停:")[0] + "已自动暂停:" + ERASED
        fire.reason = None


async def _erase_told(db, ids: set[int] | None) -> None:
    """What the background jobs among these runs, or started by one (None: those of no run there is), were told to do: a goal,
    criteria or a sub-session's brief that a tool wrote is a tool's text, in the note of a job that was cut or out of budget
    too. What the user typed stays: a goal one of his messages there holds, with the criteria he gave from the phone
    (`phone_reads.start_task`), and a `/goal`. A job at work still needs its own; it goes when that ends."""
    from server.orchestrator import untrusted
    from server.orchestrator.arslan import typed_text
    from server.services import (background_jobs, desktop_status, net_policy, phone_reads, runtime_messages, side_chats,
                                 sub_sessions)
    live = background_jobs.live()
    there = set((await db.execute(select(Run.id))).scalars()) if ids is None else ids
    around = [texts[note].split("{what}")[0].split("{goal}") for texts in runtime_messages.MESSAGES.values()
              for note in ("job_interrupted", "job_not_begun", "job_out_of_budget")]
    chats: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))       # each chat is read once
    driver = CompanionTask.privacy["driver"]
    for task_id, conversation, runs, phase in await db.execute(select(      # also one a restart cut before it began: no attempt
            CompanionTask.id, CompanionTask.conversation_id, TaskAttempt.run_ids, CompanionTask.phase).outerjoin(
            TaskAttempt, TaskAttempt.task_id == CompanionTask.id).where(
            driver["kind"].as_string() == "background", driver["goal"].as_boolean().is_(None))):
        # With None also one that waits, started by no run whose end would erase it: it holds what it was told itself.
        if (task_id not in live or ids is None and phase == "queued") and there.isdisjoint(
                {*(runs or ()), background_jobs.started_by(task_id)}) == (ids is None):
            chats[conversation][task_id].update(runs or ())
    for conversation, jobs in chats.items():
        desktop_status.forget_jobs(conversation)            # also where none had a run (`_commit_erase`)
        rows = (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == conversation, or_(
            ArslanMessage.role == "user", ArslanMessage.job_outcome.in_(("interrupted", "out_of_budget")))))).scalars().all()
        mine, notes = [row for row in rows if row.role == "user"], [row for row in rows if row.role != "user"]
        first = net_policy._brief_id(conversation, [message.id for message in mine])
        briefs = [message for message in mine if message.id == first or message.source == sub_sessions.BRIEF_SOURCE]
        said = [" ".join(typed_text(message.display_content or message.content).split()) for message in mine
                if message not in briefs and message.source != side_chats.BACK_SOURCE]
        for task_id, runs in jobs.items():
            for run in (await db.execute(select(Run).where(Run.id.in_(runs)))).scalars():
                if not any(" ".join(run.user_message.split()) in one for one in said):
                    run.user_message = ERASED
            for revision in (await db.execute(select(TaskRevision).where(TaskRevision.task_id == task_id))).scalars():
                spec, goal = revision.spec, " ".join(revision.spec["instruction"].split())
                his = any(goal in one for one in said)
                revision.spec = {**spec, "instruction": spec["instruction"] if his else ERASED,
                                 "acceptance": spec["acceptance"] if his and conversation.startswith(phone_reads.TASK_PREFIX)
                                 else [_check(one) for one in spec["acceptance"]]}
                for brief in briefs:
                    if not his and _line(brief)[:4000] == goal:         # not when another job there was erased
                        _erase_brief(brief)
                for note in notes if not his else ():
                    for start, end in around:               # with its end: another job's goal can begin with this one's
                        told, erased = f"{start}{goal[:200]}{end}", f"{start}{ERASED}{end}"
                        if told in (note.display_content or ""):        # and framed again: a marker in it was stored altered
                            note.display_content = note.display_content.replace(told, erased)
                            note.content = untrusted.job_result(note.display_content)
                        note.content = note.content.replace(told, erased)
    # A sub-session that never began has no job on record: the call that started it names it. With None each goes that isn't
    # being started now.
    going = {job.conversation_id for job in background_jobs.unreported()}
    parents = select(ConversationContext.id).join(Run, Run.conversation_id == ConversationContext.parent_id).where(
        Run.status == "recording")
    called = select(RunStep.detail["sub_session_id"].as_string()).where(
        RunStep.ref["tool"].as_string() == "start_sub_session", RunStep.run_id.in_(ids or ()))
    for brief in (await db.execute(select(ArslanMessage).where(
            ArslanMessage.source == sub_sessions.BRIEF_SOURCE, ArslanMessage.conversation_id.not_in(going),
            ArslanMessage.conversation_id.not_in(parents) if ids is None else ArslanMessage.conversation_id.in_(called)))).scalars():
        _erase_brief(brief)


def _line(message: ArslanMessage) -> str:
    return " ".join((message.display_content or message.content).split())


def _erase_brief(brief: ArslanMessage) -> None:
    brief.content, brief.display_content = _framed(brief.content, ERASED), ERASED


def _check(check: dict) -> dict:
    """An acceptance check without its words: its result still says which one it is of, and how it was judged."""
    from server.services.task_service import ANSWER_DELIVERED
    if check.get("id") == ANSWER_DELIVERED["id"]:
        return check
    rule = check.get("rule") and {key: value for key, value in check["rule"].items()
                                  if key in ("kind", "when", "locale") or isinstance(value, int)}
    return {**check, "description": ERASED, "rule": rule or None}


async def started(db, runs: set[int]) -> tuple[set[int], dict]:
    """The runs of the work these runs started, as far down as that goes, and in numbers: `ended`; `going`, which is erased
    when it ends; `older_unknown` when they started some that can't be told, since their ids name no run
    (`background_jobs.started_by`: work from before v0.1.68, or stopped before it began)."""
    from server.services import background_jobs
    live = background_jobs.live()
    jobs: dict[str, set[int]] = {job.job_id: set(job.runs) for job in background_jobs.unreported()}
    for job_id, made in await db.execute(select(CompanionTask.id, TaskAttempt.run_ids).outerjoin(
            TaskAttempt, TaskAttempt.task_id == CompanionTask.id).where(CompanionTask.id.startswith(background_jobs.BY_RUN))):
        jobs.setdefault(job_id, set()).update(made or ())
    by: dict[int | None, list[str]] = defaultdict(list)
    for job_id in jobs:
        by[background_jobs.started_by(job_id)].append(job_id)
    below: set[str] = set()
    queue = list(runs)
    while queue:
        for job_id in by.pop(queue.pop(), ()):                   # each once: a circle ends
            below.add(job_id)
            queue += jobs[job_id]
    known = sum(background_jobs.started_by(job_id) in runs for job_id in below)
    calls = await db.scalar(select(func.count()).select_from(RunStep).where(
        RunStep.run_id.in_(runs), RunStep.ref["tool"].as_string().in_(background_jobs.START_TOOLS), RunStep.ref["ok"].as_boolean()))
    # a command's end from before then doesn't say whose it was, nor whether it woke a turn
    untold = await db.scalar(select(ArslanMessage.id).join(Run, Run.conversation_id == ArslanMessage.conversation_id).where(
        Run.id.in_(runs), ArslanMessage.timestamp >= Run.started_at, ArslanMessage.background_end.is_not(None),
        func.json_type(ArslanMessage.background_end, "$.run_id").is_(None)).limit(1))
    return set().union(*(jobs[job_id] for job_id in below)), {
        "ended": len(below - live), "going": len(below & live), "older_unknown": calls > known or untold is not None}


async def redact_run(run_id: int) -> dict:
    """The user's "erase details" for one run, and for what it started. No-op if the run doesn't exist.
    `outputs`: how the files stand (`_erase_files`); `started`: `started`'s numbers."""
    outputs, numbers = await _redact({run_id})
    return {"outputs": outputs, "started": numbers}


async def redact_all() -> tuple[int, str]:
    """The same for every run, in batches, each finished with its files and marks, and for what names no run there is. One
    that begins after the last batch loses nothing, but for a job's that waited for its slot at the click: it is erased when
    it ends. Returns how many, and how their files stand."""
    from server.services import background_jobs, tool_outputs
    last, count, failed = 0, 0, False
    for job in background_jobs.unreported():
        job.erased = True
    while True:                                 # by id, so one that began meanwhile is reached too
        async with db_session.AsyncSessionLocal() as db:
            batch = set((await db.execute(select(Run.id).where(Run.id > last).order_by(Run.id).limit(_BATCH))).scalars())
            if not batch:
                break
            waits = _busy()
            await _commit_erase(db, batch)
            failed |= _erase_files(batch, waits) == "failed"
        last, count = max(batch), count + len(batch)
        await asyncio.sleep(_PAUSE_S)
    async with db_session.AsyncSessionLocal() as db:
        await _commit_erase(db, None)
        there = set((await db.execute(select(Run.id))).scalars())
        failed |= _erase_files(set(), set(), there=there) == "failed"
    tool_outputs.wait({_INDEX})                 # before the merge: one that is cut or fails is finished by `tidy`
    failed |= _INDEX not in tool_outputs.waiting()
    await resume()
    waits = tool_outputs.waiting() or any(job.erased for job in background_jobs.unreported())
    return count, "failed" if failed else "later" if waits else "erased"


def _busy() -> set[int]:
    """The runs whose erase has to wait: going, or with a command or a job of theirs still going."""
    from server.services import background_jobs, background_tasks
    return _going | background_tasks.running_runs() | background_jobs.live_runs()


@contextlib.contextmanager
def messages_go():
    """Around the commit that deletes messages: the search index keeps pieces of their words until it is merged, which
    `tidy` does within the next minutes. The delete waits for nothing."""
    from server.services import tool_outputs
    global _deletes
    tool_outputs.wait({_INDEX})                 # before it: a quit right after the commit leaves the mark
    yield
    _deletes += 1                               # a merge that is going on may have begun without it (`_redact`)
    tool_outputs.wait({_INDEX})                 # and one that has just ended took the mark


async def resume(runs: set[int] | None = None) -> None:
    """Finish the erases that had to wait: these runs', or every one marked that waits for nothing any more. One that fails
    stays marked."""
    from server.services import tool_outputs
    try:
        if runs is None:
            runs = tool_outputs.waiting() - _busy()
        if runs:
            await _redact(runs)
    except Exception as exc:  # noqa: BLE001 — whoever ends meanwhile goes on; `tidy` tries it again
        logger.warning("a waiting erase wasn't finished: %s", type(exc).__name__)


async def _redact(runs: set[int]) -> tuple[str, dict]:
    deletes = _deletes
    waits = _busy()                             # what goes now and ends before this is through keeps its mark: its texts may stay
    async with db_session.AsyncSessionLocal() as db:
        below, numbers = await started(db, runs)
        await _commit_erase(db, runs | below)
        if not await db_session.drop_index_pieces(db):          # first: a quit in it leaves the mark
            waits = runs | below
        if deletes != _deletes:                 # messages went meanwhile: merged once more
            waits = waits | {_INDEX}
        outputs = _erase_files(runs | below, waits)
        await db_session.drop_old_pages(db)
    return outputs, numbers


async def _commit_erase(db, runs: set[int] | None) -> None:
    """`erase`, and what memory holds of these runs' conversations: the last look at each window, what worked in the last
    turn. Marked before the commit, so a crash between it and `_erase_files` is made good at start."""
    from server.services import desktop_status, lessons, look_diff, run_registry, tool_outputs
    ids = await erase(db, runs)
    conversations = defaultdict(list)
    for conversation, run_id in await db.execute(select(Run.conversation_id, Run.id).where(Run.id.in_(ids))):
        conversations[conversation].append(run_id)
    tool_outputs.wait(ids)
    await db.commit()
    for conversation, erased in conversations.items():
        run_registry.make_emit(conversation)({"type": "run_erased", "run_ids": erased})     # an open window shows it no more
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
            ApprovalEvent.run_id.in_(select(literal("run:") + cast(Run.id, String)).where(old))),
            TrashedItem.run_id.in_(select(Run.id).where(old)))
        # Its pages stay with its reply. Here, not as the run ends: a job's result is posted after that.
        await opened_pages.forget(db, select(Run.id).where(old, Run.id.not_in(select(ArslanMessage.run_id).where(
            ArslanMessage.run_id.is_not(None), ArslanMessage.role != "user"))))
        await db.execute(delete(AppEvent).where(AppEvent.conversation_id.is_not(None), AppEvent.at < cutoff))
        await db.commit()
        tool_outputs.erase(ids.__contains__, keep=background_tasks.open_logs())
        await db_session.drop_old_pages(db)
    return len(ids)


# -- files ---------------------------------------------------------------------------------------------------------------

def _erase_files(runs: set[int], waits: set[int], *, there: set[int] | None = None) -> str:
    """After the commit: what these runs' calls left outside the database (ended commands, finished jobs, the list of Hands
    calls, saved long outputs); with `there`, the runs there are, also what names none of them. `erased`; `later` when a run,
    or a command or job it started, is still going, or was as the erase began (`waits`); `failed` when something stayed: what
    is marked is tried again (`resume`).
    Runs on the event loop without a pause, so none of them ends in between."""
    from server.services import background_jobs, background_tasks, hands_service, tool_outputs
    over, busy = runs - _going, runs & (waits | _busy())

    def gone(run: int | None) -> bool:
        return run in over or there is not None and run not in there
    background_tasks.forget(gone)
    background_jobs.forget(over)
    left = hands_service.erase_trace(gone)
    if None in left and there is None:          # it couldn't be read: whether it names one of these is unknown
        left |= over
    try:
        left |= tool_outputs.erase(gone, keep=background_tasks.open_logs())
        tool_outputs.wait(left - {None} | busy)     # again: who ended meanwhile may have taken its mark
        tool_outputs.end_wait(runs - busy - left)
        left |= busy - tool_outputs.waiting()   # it couldn't be marked: nothing will come back to it
    except OSError as exc:                      # their folder can't be read or written
        logger.warning("saved outputs couldn't be erased: %s", type(exc).__name__)
        return "failed"
    return "failed" if left else "later" if busy else "erased"


async def tidy() -> None:
    """At start, before the sweep, and every minute from the scheduler's loop: the erases that waited, and saved outputs
    past their days."""
    from server.services import background_tasks, tool_outputs
    await resume()
    tool_outputs.prune(background_tasks.open_logs())
