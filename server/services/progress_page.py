"""The progress page's one read path: the tasks of the last 7 or 30 local days, and one task's detail, from records that
exist (runs, steps, the approval ledger, artifacts, checkpoints, memory).

A task is one run the user's app started, with what works for it folded in: the first run of each sub-session it started
(theirs too), the summary turn that sums those up, and the helper calls the usage ledger ties to any of them. Each run
is counted and costed once, so the totals equal the rows.

- Days are the owner's local days, in the Mac's system time zone (`phone_stats._utc`): the server runs on that Mac.
- An unknown cost is None, never 0. What no task holds is `not_in_tasks`, so that everything adds up to the usage page.
- A run writes its steps when it ends, so a running and a crashed run have none. A crashed run's `ended_at` is the next
  start's time (run_reaper), not the crash's: its end reads None here.
- Texts are data on one line. One that looks like it holds a secret is left out, and so is a card's or a command's once
  the run's details were erased, or can have been (`_withheld`); a memory's only shows what the Memory page would.
- The event loop only reads the rows; what is made of them is made in a thread, so an answer being streamed isn't held up.
"""
from __future__ import annotations

import asyncio
import os
import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, func, or_, select

from arslan.companion.content_policy import contains_secret_data
from server.api.runs import run_origins
from server.api.usage import item_usd
from server.db.companion_models import ConversationContext, MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ApprovalEvent, ArslanMessage, Run, RunStep, UsageLedger
from server.db.task_models import CompanionTask, TaskAttempt, TaskEvent
from server.orchestrator.answer_salvage import _blocked_kind
from server.orchestrator.memory import OPENING
from server.orchestrator.run_trace import COMMAND_TOOLS
from server.run_kinds import USER_RUN_KINDS
from server.services import (approvals, artifact_store, background_jobs, checkpoints, move_to_trash, phone_ids, run_process,
                             sub_sessions)
from server.services.card_purpose import shown_words
from server.services.phone_reads import one_line
from server.services.phone_stats import ASKED, _local_day, _utc, clean_text
from server.services.progress import ANSWER_REASONS

RANGES = (7, 30)
#: The longest lists one answer carries; `rows_total`, `count`, `total` and `moments_total` say how many there are.
ROWS_MAX, LIST_MAX = 1000, 200
#: LEDGER_CUT: how much of a command the approval ledger keeps (permissions._record_in), and so how much is shown.
#: CODE_CUT: how much of a script's code, as the replay's step list (run_process._kv).
TITLE_MAX, TEXT_MAX, LEDGER_CUT, CODE_CUT = 120, 300, 500, 200
#: How long after a sub-session's run ended a summary can still cover it.
SUMMED_WITHIN = timedelta(days=7)

_RUN = (Run.id, Run.conversation_id, Run.kind, Run.spawn_name, func.substr(Run.user_message, 1, 400).label("asked"),
        Run.created_at, Run.started_at, Run.ended_at, Run.total_ms, Run.status, Run.model, Run.provider, Run.tokens_in,
        Run.task_tokens.label("tokens"), Run.input_total, Run.tokens_out, Run.tokens_estimated, Run.usd, Run.priced, Run.error_kind,
        func.substr(Run.error_text, 1, 400).label("error_text"),
        Run.execution_budget["stop_reason"].as_string().label("stop_reason"))


def _line(text: str | None, limit: int) -> str:
    return one_line(clean_text(text), limit)


def _shown(text: str | None, withheld: str | None = None, limit: int = LEDGER_CUT) -> tuple[str | None, str | None]:
    """A text on one line, or None and why: `withheld` with the run's details, or `secret`, for one that looks like it
    holds one (what the tool loop refuses to run or record)."""
    if withheld:
        return None, withheld
    if not text:
        return None, None
    if contains_secret_data(text):
        return None, "secret"
    return _line(shown_words(text), limit), None


def _whole_words(text: str, cut: bool) -> str:
    """A stored text that was `cut` can end in the first part of a key, which no longer looks like one: its last unbroken
    word isn't given."""
    return re.sub(r"\S+\Z", "", text) if cut else text


def _ledger(text: str) -> str:
    return _whole_words(text, len(text) >= LEDGER_CUT)


def _title(text: str | None) -> str | None:
    return _shown(text, limit=TITLE_MAX)[0]


# -- money --------------------------------------------------------------------------------------------------------

@dataclass
class Money:
    """Calls or runs added up: what is known of them, and how many have no known price."""
    usd: float = 0.0
    calls: int = 0
    unknown: int = 0

    def add(self, usd: float | None) -> None:
        self.calls += 1
        self.usd += usd or 0.0
        self.unknown += usd is None

    def out(self) -> dict:
        return {"usd": round(self.usd, 6), "calls": self.calls, "unknown": self.unknown}


def _usd(row) -> float | None:
    """One run's or one ledger row's price, as the usage page has it. A run still going, or cut by a restart, has none yet."""
    if getattr(row, "status", None) in ("recording", "interrupted") and row.usd is None:
        return None
    return item_usd(row.model, row.tokens_in, row.tokens_out, bool(row.tokens_estimated), row.provider,
                    stored=row.usd, priced=row.priced)


_CALL = (UsageLedger.run_id, UsageLedger.conversation_id, UsageLedger.model, UsageLedger.provider, UsageLedger.tokens_in,
         UsageLedger.tokens_out, UsageLedger.tokens_total.label("tokens"), UsageLedger.tokens_estimated, UsageLedger.usd,
         UsageLedger.priced)


def _by_model(used: list) -> list[dict]:
    """What each model cost, the largest first: these runs and calls, each counted once. A run that used several models is
    stored with the one that read and wrote the most and its whole cost, so all of it stands there. `model` None: not
    recorded, as in a run a restart cut."""
    money, tokens, estimated = defaultdict(Money), defaultdict(int), defaultdict(bool)
    for row in used:
        key = row.provider, row.model
        money[key].add(_usd(row))
        tokens[key] += row.tokens
        estimated[key] |= bool(row.tokens_estimated)
    order = sorted(money, key=lambda key: (-round(money[key].usd, 6), -tokens[key], key[0] or "", key[1] or ""))
    return [{"provider": key[0], "model": key[1], "tokens": tokens[key], "estimated": estimated[key],
             "usd": round(money[key].usd, 6), "unknown": money[key].unknown} for key in order]


# -- which runs are one task --------------------------------------------------------------------------------------

@dataclass
class Task:
    """A run with everything folded into it, and the cards open for any of it."""
    run: object
    subs: list = field(default_factory=list)
    summaries: list = field(default_factory=list)
    closing: object = None                                  # the last summary in its own conversation: how it ended
    cards: list[dict] = field(default_factory=list)
    helpers: Money = field(default_factory=Money)

    @property
    def parts(self) -> list:
        return [self.run, *self.subs, *self.summaries]

    def add(self, run, summaries: set[int]) -> None:
        if run.id not in summaries:
            self.subs.append(run)
            return
        self.summaries.append(run)
        if run.conversation_id == self.run.conversation_id:
            self.closing = run


async def _sub_sessions(db, since: datetime) -> dict:
    """The sub-sessions whose work a task from `since` on can hold: id -> its row. By the id, which stays when one is
    deleted, or kept as a conversation of its own after its parent was deleted. The list and a task's detail both ask
    here, so they tie the same runs."""
    at_work = select(Run.conversation_id).where(Run.conversation_id.startswith(sub_sessions.CHILD_PREFIX),
                                                or_(Run.ended_at.is_(None), Run.ended_at >= since - SUMMED_WITHIN))
    return {row.id: row for row in (await db.execute(
        select(ConversationContext.id, ConversationContext.parent_id, ConversationContext.created_at).where(
            ConversationContext.id.in_(at_work)))).all()}


def _going_then(rows: list):
    """The runs that were going when one of these sub-sessions began."""
    began = [row.created_at for row in rows]
    return and_(Run.started_at <= max(began), or_(Run.ended_at.is_(None), Run.ended_at >= min(began)))


async def _named(db, subs: dict) -> dict[str, tuple[int, str]]:
    """The sub-sessions the steps of runs name as started: sub-session -> (run, its conversation). The step's result has
    it; that text goes with the run's details (run_redact), and then the times decide (`_tie`)."""
    under = [row for row in subs.values() if row.parent_id]
    alone = [row for row in subs.values() if not row.parent_id]       # deleted or kept: only a step names its parent
    where = [and_(Run.conversation_id.in_({row.parent_id for row in under}), _going_then(under))] if under else []
    where += [_going_then(alone)] if alone else []
    found = {}
    for run_id, conversation_id, detail in (await db.execute(
            select(RunStep.run_id, Run.conversation_id, RunStep.detail).join(Run, Run.id == RunStep.run_id).where(
                or_(*where), RunStep.kind == "tool_call", RunStep.ref["tool"].as_string() == "start_sub_session"))).all():
        started = run_process._result(detail or {}).get("sub_session_id")
        if isinstance(started, str):
            found[started] = (run_id, conversation_id)
    return found


async def _links(db, subs: dict, summaries: set[int]) -> dict[int, int]:
    """Each run that is part of another task -> the run it is part of (`_tie`)."""
    if not subs:
        return {}
    named = await _named(db, subs)
    parents = {row.parent_id for row in subs.values() if row.parent_id} | {conversation for _, conversation in named.values()}
    runs = (await db.execute(select(Run.id, Run.conversation_id, Run.started_at, Run.ended_at, Run.status).where(
        or_(Run.conversation_id.in_(subs), and_(Run.conversation_id.in_(parents), or_(
            Run.ended_at.is_(None), Run.ended_at >= min(row.created_at for row in subs.values())))),
        Run.kind.in_(USER_RUN_KINDS)).order_by(Run.id))).all()
    return await asyncio.to_thread(_tie, subs, named, runs, summaries)


def _tie(subs: dict, named: dict, runs: list, summaries: set[int]) -> dict[int, int]:
    """A sub-session's first run, the one it was started for, belongs to the run whose step started it, or, with no such
    record, to the run of its parent conversation that was going at the time, when only one was. A summary turn belongs
    to the task whose sub-sessions it surely sums up. What it covers isn't stored, but it follows: it takes every report
    there is when it starts (sub_sessions._summarise), so it covers the runs that ended in its conversation's
    sub-sessions since the summary before it. A restart loses the reports, so a run it cut has none. Only when all of
    those are one task's is it tied. A run that can't be tied stays out, and is a task of its own."""
    by_conversation, below = defaultdict(list), defaultdict(list)
    for run in runs:
        by_conversation[run.conversation_id].append(run)
    links: dict[int, int] = {}
    for cid, row in subs.items():
        starter, parent = named.get(cid, (None, row.parent_id))
        below[parent].append(cid)
        if starter is None and parent is not None:
            going = [run.id for run in by_conversation[parent] if run.started_at <= row.created_at
                     and (run.ended_at is None or run.ended_at >= row.created_at)]
            starter = going[0] if len(going) == 1 else None
        if starter is not None and by_conversation[cid]:
            links[by_conversation[cid][0].id] = starter
    before: dict[str, datetime] = {}
    for run in runs:                         # in id order: what a summary covers is tied before it
        if run.id not in summaries:
            continue
        since = max(before.get(run.conversation_id, datetime.min), run.started_at - SUMMED_WITHIN)
        covered = {_above(done.id, links)[-1] for cid in below[run.conversation_id] for done in by_conversation[cid]
                   if done.ended_at is not None and since < done.ended_at <= run.started_at and done.status != "interrupted"}
        if len(covered) == 1:
            links[run.id] = covered.pop()
        before[run.conversation_id] = run.started_at
    return links


async def _summary_runs(db) -> set[int]:
    return {run_id for (run_ids,) in (await db.execute(
        select(TaskAttempt.run_ids).join(CompanionTask, CompanionTask.id == TaskAttempt.task_id).where(
            CompanionTask.id.startswith(sub_sessions.SUMMARY_JOB, autoescape=True)))).all() for run_id in run_ids or ()}


def _is_side(conversation_id: str) -> bool:
    return conversation_id.startswith(phone_ids.SIDE_PREFIX)


def _above(run_id: int, links: dict[int, int]) -> list[int]:
    """The run and those it is part of, the task's own last."""
    chain = [run_id]
    while (above := links.get(chain[-1])) is not None and above not in chain:
        chain.append(above)
    return chain


def _cards(runs) -> tuple[dict[int, list[dict]], list[dict]]:
    """The open cards by the run that waits on each, and those no single run can be named for. A card names only the
    conversation it is shown in: a sub-session's is its parent's, with the sub-session in `dedupe`
    (`approvals.SubSessionAsker`); a job's is marked `background`; any other is the conversation's own turn, one at a
    time."""
    recording = defaultdict(list)
    for run in runs:
        if run.status == "recording":
            recording[run.conversation_id].append(run.id)
    jobs = {job.run_id for job in background_jobs.active() if job.run_id is not None}
    held, loose = defaultdict(list), []
    for card in approvals.all_pending():
        frame = card.get("frame") or {}
        key = str(frame.get("dedupe") or "")
        sub = key.split(":")[1] if frame.get("sub_session") and key.startswith("sub:") else None
        # A sub-session's card with no such key doesn't say whose it is.
        going = [] if frame.get("sub_session") and sub is None else recording[sub or card.get("conversation_id")]
        if len(going) > 1:
            going = [run_id for run_id in going if (run_id in jobs) == bool(frame.get("background"))]
        (held[going[0]] if len(going) == 1 else loose).append({**card, "sub_session_id": sub})
    return held, loose


# -- how a task ended --------------------------------------------------------------------------------------------

def _reason(code: str, detail: str | None = None, text: str | None = None) -> dict:
    return {"code": code, "detail": detail, "text": _shown(text, limit=TEXT_MAX)[0]}


def _ended(run, attempts: dict[int, tuple[str, dict | None]]) -> tuple[str, dict | None]:
    """A run's state and why. How its own record says it broke off stands, unless its attempt says that a limit or a block
    ended it: those reach the run as a cancel or an error. One that got to its end is as its attempt is (`_attempts`). A
    crash reads `stopped`, as on the usage page; so does a run a limit cut short, though its status says completed, unless
    its result passed the check or the user accepted it."""
    if run.status == "recording":
        return "running", None
    state, reason = attempts.get(run.id, (None, None))
    if run.status in ("cancelled", "failed"):
        code = reason and reason["code"]
        if code == "limit" or state in (None, "ended") and run.stop_reason:
            return "stopped", _reason("limit", run.stop_reason)
        if code == "blocked":
            return state, reason
    if run.status == "cancelled":
        return "stopped", _reason("user")
    if run.status == "interrupted":
        return "stopped", _reason("interrupted")
    if run.status == "failed" or run.error_kind:
        if run.error_kind == "model_error_after_text":
            return "failed", _reason("broke_off", None, run.error_text)
        provider = _provider_problem(run.error_text)
        return "failed", _reason("provider" if provider else "error", provider, run.error_text)
    if run.stop_reason and (state in (None, "ended") or reason is not None and reason["code"] in ("limit", "blocked")):
        return "stopped", _reason("limit", run.stop_reason)
    return state or "done", reason


def _provider_problem(text: str | None) -> str | None:
    """Which of the window's own sentences a stored error is (provider_error_messages, in any of its languages), else
    None. A provider's raw text is never read for one, but for OpenAI's own code for an empty account."""
    from server.orchestrator.turn_context_facts import _OUT_OF_QUOTA
    from server.services.provider_error_messages import MESSAGES
    stored = (text or "").strip()
    for messages in MESSAGES.values():
        for category, sentence in messages.items():
            if stored and stored.startswith(sentence.partition("{")[0]):
                return category
    return "payment" if _OUT_OF_QUOTA.search(stored) else None


async def _attempts(db, since: datetime) -> dict[int, tuple[str, dict | None]]:
    """How each attempt at a task ended, by its last run; one that waits for the user's answer or look has done its part and
    isn't in it. The run ends first: then the answer is checked, which can fail, be stopped or be cut.

    Read from the attempt's own events, written with every change of its status (task_repository): the first that ended it
    says how. What came after (resumed, revised, cancelled, a restart's or a backup's pass) changes the task's row and the
    attempt's status, never this. `ended`: nothing says how. That is an attempt a backup caught at work, or one from before
    v0.1.68, whose event had no reason: the row still has the last attempt's while nothing was done since.
    test_progress_page.ATTEMPTS has every case."""
    ends, accepted = {}, set()
    for attempt, kind, payload in (await db.execute(
            select(TaskEvent.attempt_id, TaskEvent.kind, TaskEvent.payload)
            .join(CompanionTask, CompanionTask.id == TaskEvent.task_id).where(CompanionTask.updated_at >= since, TaskEvent.kind.in_(
                ("state_changed", "process_interrupted", "cancel_requested", "backup_restored", "human_acceptance"))).order_by(TaskEvent.sequence))).all():
        if kind == "human_acceptance":
            accepted.add(attempt)
        else:
            ends.setdefault(attempt, (kind, payload))
    out = {}
    for attempt, last, phase, reason, status, run_ids in (await db.execute(
            select(TaskAttempt.id, CompanionTask.attempt_id == TaskAttempt.id, CompanionTask.phase, CompanionTask.pause_reason,
                   TaskAttempt.status, TaskAttempt.run_ids).join(TaskAttempt, TaskAttempt.task_id == CompanionTask.id)
            .where(CompanionTask.updated_at >= since))).all():
        kind, end = ends.get(attempt, (None, {}))
        if not run_ids:
            continue
        if attempt in accepted or end.get("phase") == "succeeded":
            out[max(run_ids)] = "done", None
            continue
        if kind is None:
            told = ("running" if status == "running" else "ended", None)
        elif kind == "backup_restored" and end["phase"] != "cancelled":
            told = "ended", None
        elif kind != "state_changed":
            told = "stopped", _reason("interrupted" if kind == "process_interrupted" else "user")
        elif end["phase"] == "failed":
            told = "failed", _reason("error")
        else:
            untouched = last and phase == status == "waiting_user" and reason not in ("goal_changed", "goal_not_started")
            why = end["reason"] if "reason" in end else reason if untouched else None
            if why in ANSWER_REASONS:
                continue
            told = ("ended", None) if why is None else (
                "stopped", _reason("limit") if why == "task_budget_exhausted" else _reason("blocked", why))
        out[max(run_ids)] = told
    return out


def _cut_short(state: tuple[str, dict | None]) -> bool:
    return state[1] is not None and state[1]["code"] == "interrupted"


def _state(task: Task, attempts: dict[int, tuple[str, dict | None]]) -> tuple[str, dict | None]:
    if task.cards:
        return "waiting", None
    each = {part.id: _ended(part, attempts) for part in task.parts}
    if any(state == "running" for state, _ in each.values()):
        return "running", None
    own = each[task.run.id]
    if own[0] not in ("done", "ended"):
        return own
    if any(_cut_short(each[sub.id]) for sub in task.subs):
        return "stopped", _reason("interrupted")          # Arslan ended while a sub-session worked on it: no summary has it
    if task.closing is not None and (own[0] == "done" or each[task.closing.id][0] != "done"):
        return each[task.closing.id]
    return own


def _row(task: Task, origin: str, attempts: dict[int, tuple[str, dict | None]]) -> dict:
    """A task's row. Its title is still the text as asked: `_title` is slow, and only what is shown needs it."""
    run, money = task.run, Money()
    state, reason = _state(task, attempts)
    for part in task.parts:
        if part.status != "recording":
            money.add(_usd(part))
    active = state in ("waiting", "running")
    crashed = _cut_short((state, reason))
    known = not (active or money.unknown or task.helpers.unknown)
    end = None if active or crashed else _end(task.parts)
    usd = round(money.usd + task.helpers.usd, 6)
    return {"run_id": run.id, "conversation_id": run.conversation_id, "title": run.asked, "state": state,
            "crashed": crashed, "reason": reason, "origin": origin, "day": _local_day(run.created_at).isoformat(),
            "started_at": run_process.utc(run.started_at), "ended_at": run_process.utc(end),
            "duration_ms": _ms(run.started_at, end) if end else None,
            "usd": usd if known else None, "usd_known": usd,
            "cost": "running" if active else "known" if known else "unknown", "sub_sessions": len(task.subs)}


async def _origins(db, runs: list, summaries: set[int]) -> dict[int, str]:
    out = await run_origins(db, runs)
    working = {job.run_id for job in background_jobs.active()}      # a job says it is one when its result is posted
    return {run_id: "summary" if run_id in summaries else "job" if origin == "chat" and run_id in working else origin
            for run_id, origin in out.items()}


def _end(parts) -> datetime | None:
    """When the last part ended; one a restart cut has no known end."""
    return max((part.ended_at for part in parts if part.ended_at and part.status != "interrupted"), default=None)


def _ms(start: datetime, moment: datetime) -> int:
    return max(0, int((moment - start).total_seconds() * 1000))


# -- the list -----------------------------------------------------------------------------------------------------

_STATES = ("done", "stopped", "failed", "ended", "running", "waiting")


async def _first_words(db, conversations: set[str]) -> dict[str, str]:
    """What each conversation opens with, as the sidebar names it."""
    first = select(func.min(ArslanMessage.id)).where(ArslanMessage.role == "user", ArslanMessage.conversation_id.in_(
        conversations)).group_by(ArslanMessage.conversation_id)
    return {cid: _title(text) for cid, text in (await db.execute(select(
        ArslanMessage.conversation_id, OPENING).where(ArslanMessage.id.in_(first)))).all()} if conversations else {}


def _waiting(card: dict, *, run_id: int | None, title: str | None, more: int, day: str | None) -> dict:
    frame = card.get("frame") or {}
    ask, _ = _shown(frame.get("title"))
    return {"call_id": card["call_id"], "run_id": run_id, "conversation_id": card.get("conversation_id"),
            "sub_session_id": card["sub_session_id"], "title": title, "ask": ask, "ask_kind": frame.get("perm_kind"),
            "since": _at(card["opened_at"]), "expires_at": _at(card["expires_at"]), "more": more, "day": day}


def _at(seconds: float | None) -> str | None:
    return None if seconds is None else run_process.utc(datetime.fromtimestamp(seconds, UTC).replace(tzinfo=None))


async def listing(db, days: int, now: datetime | None = None) -> dict:
    """The last `days` local days: what waits, the totals, each day's, each model's, and the tasks, newest first."""
    today = _local_day(now or datetime.utcnow())
    first = today - timedelta(days=days - 1)
    since = _utc(first)
    runs = (await db.execute(select(*_RUN).where(Run.kind.in_(USER_RUN_KINDS), or_(
        Run.created_at >= since, Run.status == "recording")).order_by(Run.id))).all()
    summaries = await _summary_runs(db)
    links = await _links(db, await _sub_sessions(db, since), summaries)
    calls = (await db.execute(select(*_CALL).where(UsageLedger.ts >= since))).all()
    origins = await _origins(db, [run for run in runs if run.id not in links], summaries)
    attempts = await _attempts(db, since)
    held, loose = _cards(runs)
    names = await _first_words(db, {card.get("conversation_id") for cards in (loose, *held.values()) for card in cards})
    return await asyncio.to_thread(_list, today, first, since, runs, links, summaries, calls, origins, attempts, held, loose, names)


def _list(today: date, first: date, since: datetime, runs: list, links: dict[int, int], summaries: set[int], calls: list,
          origins: dict[int, str], attempts: dict[int, tuple[str, dict | None]], held: dict[int, list[dict]], loose: list[dict],
          names: dict[str, str | None]) -> dict:
    tasks: dict[int, Task] = {}
    holder: dict[int, Money] = {}            # each run -> where its helper calls count
    side, rest, side_runs, used = Money(), Money(), 0, []
    for run in runs:                         # in id order: a task's own run comes before what works for it
        root, here = _above(run.id, links)[-1], run.created_at >= since
        if _is_side(run.conversation_id):
            side_runs += 1
            side.add(_usd(run))
            holder[run.id] = side
            continue
        if run.status != "recording":        # one still going has no model, tokens or cost yet
            used.append(run)
        if root == run.id and (_local_day(run.created_at) >= first or run.id in held):
            tasks[root] = Task(run)
        elif root in tasks:
            tasks[root].add(run, summaries)
        else:                                # its task is from before these days
            loose += held.pop(run.id, [])
            root = None
        if root is not None:
            tasks[root].cards += held.get(run.id, [])
        # A task from before these days that still waits is shown, but only counted on its own day.
        counted = root is not None and _local_day(tasks[root].run.created_at) >= first
        holder[run.id] = tasks[root].helpers if counted else rest
        if here and not counted:
            rest.add(_usd(run))
    for call in calls:
        of_side = call.run_id is None and _is_side(call.conversation_id or "")
        where = holder.get(call.run_id, side if of_side else rest)
        where.add(_usd(call))
        if where is not side:
            used.append(call)

    by_day = {(first + timedelta(days=n)).isoformat(): {"tasks": 0, **dict.fromkeys(_STATES, 0), "usd": 0.0, "cost_unknown": 0}
              for n in range((today - first).days + 1)}
    waiting, rows, partial = [], [], 0.0
    for task in tasks.values():
        row = _row(task, origins[task.run.id], attempts)
        day = by_day.get(row["day"])
        if day is not None:
            day["tasks"] += 1
            day[row["state"]] += 1
            day["usd"] += row["usd"] or 0.0
            day["cost_unknown"] += row["cost"] == "unknown"
            partial += row["usd_known"] if row["usd"] is None else 0.0
        if task.cards:
            cards = sorted(task.cards, key=lambda card: card["opened_at"])
            waiting.append((cards[0], {"run_id": row["run_id"], "title": _title(row["title"]), "more": len(cards) - 1,
                                       "day": row["day"] if day is not None else None}))
        else:
            rows.append(row)
    waiting += [(card, {"run_id": None, "title": names.get(card.get("conversation_id")), "more": 0, "day": None})
                for card in loose]
    totals = {key: sum(day[key] for day in by_day.values()) for key in ("tasks", *_STATES, "usd", "cost_unknown")}
    return {"days": len(by_day), "from": first.isoformat(), "today": today.isoformat(),
            "waiting": [_waiting(card, **what) for card, what in sorted(waiting, key=lambda one: one[0]["opened_at"])],
            "totals": {**totals, "usd": round(totals["usd"], 6), "usd_partial": round(partial, 6), "not_in_tasks": rest.out()},
            "by_model": _by_model(used),
            "by_day": [{"day": day, **one, "usd": round(one["usd"], 6)} for day, one in by_day.items()],
            "rows": [{**row, "title": _title(row["title"])} for row in rows[::-1][:ROWS_MAX]], "rows_total": len(rows),
            "left_out": {"side_chats": {"runs": side_runs, **side.out()}}}


# -- one task -----------------------------------------------------------------------------------------------------

def _capped(items: list, count: int | None = None) -> dict:
    return {"count": len(items) if count is None else count, "items": items[:LIST_MAX]}


async def detail(db, run_id: int) -> dict | None:
    """One task with everything folded into it, or None: no such run of the user's."""
    run = (await db.execute(select(*_RUN).where(Run.id == run_id, Run.kind.in_(USER_RUN_KINDS)))).first()
    if run is None:
        return None
    summaries = await _summary_runs(db)
    links = await _links(db, await _sub_sessions(db, run.started_at), summaries)
    folded = {other for other in links if other != run_id and run_id in _above(other, links)}
    others = (await db.execute(select(*_RUN).where(or_(Run.id.in_(folded), Run.status == "recording"),
                                                   Run.kind.in_(USER_RUN_KINDS)).order_by(Run.id))).all()
    task, held = Task(run), _cards([run, *(other for other in others if other.id != run_id)])[0]
    for other in others:
        if other.id in folded:
            task.add(other, summaries)
    parts = {part.id: part for part in task.parts}
    task.cards = [card for part in parts for card in held.get(part, [])]
    calls = (await db.execute(select(*_CALL).where(UsageLedger.run_id.in_(parts)))).all()
    origin = (await _origins(db, [run], summaries))[run_id]
    attempts = await _attempts(db, run.created_at)
    steps = await _steps(db, parts)
    events = (await db.execute(select(
        ApprovalEvent.run_id, ApprovalEvent.created_at, ApprovalEvent.kind, ApprovalEvent.target, ApprovalEvent.detail,
        ApprovalEvent.decided_by, ApprovalEvent.decision, ApprovalEvent.scope, ApprovalEvent.wait_ms).where(
        # The conversation too, for its index. No card of a run lacks it: a card's row takes the run and the conversation from
        # one context (permissions._filled), so one with neither (a call to a server outside any task) is no run's.
        ApprovalEvent.conversation_id.in_({part.conversation_id for part in parts.values()}),
        ApprovalEvent.run_id.in_([f"run:{part}" for part in parts]))
        .order_by(ApprovalEvent.created_at, ApprovalEvent.id))).all()
    # Of the steps' stored texts only the failed ones' are read: a long run holds thousands of results.
    failed = {step.id: step for step in (await db.execute(select(RunStep).where(RunStep.id.in_(
        [step.id for part in (run, *task.summaries) for step in steps[part.id] if not step.ok])))).scalars()}
    memories = await _memories(db, parts)
    trashed = await move_to_trash.rows(db, parts, copy_kept=True)
    return await asyncio.to_thread(_detail, task, origin, attempts, held, calls, steps, events, failed, memories, trashed)


def _detail(task: Task, origin: str, attempts: dict[int, tuple[str, dict | None]], held: dict[int, list[dict]], calls: list,
            steps: dict[int, list[Step]], events: list, failed: dict[int, RunStep], memories: list[dict], trashed: list[dict]) -> dict:
    run, parts = task.run, {part.id: part for part in task.parts}
    helpers = defaultdict(Money)
    for call in calls:
        helpers[call.run_id].add(_usd(call))
        task.helpers.add(_usd(call))
    row = _row(task, origin, attempts)
    asked: dict[int, list] = defaultdict(list)
    for event in events:
        asked[int(event.run_id.removeprefix("run:"))].append(event)
    counts = {part: run_process.counts([(step.tool, step.ok) for step in rows]) for part, rows in steps.items()}
    fails = [group for part in (run, *task.summaries) for group in _failures(steps[part.id], failed, _withheld(part, steps[part.id]))]
    made = artifact_store.artifacts_by_run(list(parts), per_run=None)
    undo, changed = _changed(task, {part.id: _files(part) for part in parts.values()}, steps)

    moments = [_card(event, parts[part], withheld=_withheld(parts[part], steps[part])) for part, rows in asked.items() for event in rows
               if event.decided_by in ASKED]
    moments += [_failure(group) for group in fails]
    for sub in task.subs:
        moments.append({"kind": "sub_session", "sub_session_id": sub.conversation_id, "title": _title(sub.asked),
                        **_part(sub, held, helpers[sub.id], attempts),
                        **dict(zip(("steps", "failed_steps"), counts[sub.id] if _recorded(sub) else (None, None)))})
    moments += [{"kind": "summary", **_part(part, held, helpers[part.id], attempts)} for part in task.summaries]
    moments += memories
    if row["ended_at"]:
        moments.append({"kind": "end", "at": row["ended_at"], "state": row["state"]})
    # Without the Z a whole second sorts before its fractions.
    moments = [{"kind": "start", "at": run_process.utc(run.started_at)},
               *sorted(moments, key=lambda one: one["at"].removesuffix("Z"))]
    items = [item for part in parts for item in made.get(part, [])]
    recorded = _recorded(run)
    return {**row, "title": _title(run.asked), "time": _time(row, run, asked, steps, fails),
            "made": {"total": len(items), "items": items[:LIST_MAX]},
            "changed": {**changed, "trashed": _trashed(trashed, steps), "outside": _outside(parts, steps, asked)}, "undo": undo,
            "moments": _first_moments(moments), "moments_total": len(moments),
            "steps": {"recorded": recorded, "total": counts[run.id][0] if recorded else None,
                      "failed": counts[run.id][1] if recorded else None},
            "usage": [{"run_id": part.id, "sub_session_id": _sub_of(part), "model": part.model, "provider": part.provider,
                       "input_tokens": part.input_total, "output_tokens": part.tokens_out,
                       "estimated": bool(part.tokens_estimated), "usd": _usd(part)}
                      for part in parts.values()][:LIST_MAX],
            "usd_helpers": task.helpers.out()}


def _first_moments(moments: list[dict]) -> list[dict]:
    """The first LIST_MAX, the end among them."""
    left_out = [moment for moment in moments[LIST_MAX:] if moment["kind"] == "end"]
    return moments[:LIST_MAX - len(left_out)] + left_out


def _recorded(run) -> bool:
    return run.status not in ("recording", "interrupted")


def _sub_of(part) -> str | None:
    return part.conversation_id if part.conversation_id.startswith(sub_sessions.CHILD_PREFIX) else None


def _part(part, held: dict, helpers: Money, attempts: dict[int, tuple[str, dict | None]]) -> dict:
    """A folded run as its moment shows it: its own end and cost, its helper calls included."""
    row = _row(Task(part, cards=held.get(part.id, []), helpers=helpers), "", attempts)
    return {"at": row["started_at"], "run_id": part.id, **{key: row[key] for key in (
        "state", "reason", "duration_ms", "usd", "cost")}}


def _time(row: dict, run, asked: dict[int, list], steps: dict[int, list[Step]], fails: list[list[dict]]) -> dict | None:
    """The bar: where the task waited for the user (each card's measured wait, two at once counted once) and where a step
    didn't work, from its start. None without an end. Where the ledger has no row of a part any more (its conversation was
    deleted, or 90 days passed), the wait its steps kept, put at the step's start, which is just before its card."""
    if row["duration_ms"] is None:
        return None
    total, waits = row["duration_ms"], []
    spans = [(_ms(run.started_at, event.created_at) - event.wait_ms, _ms(run.started_at, event.created_at))
             for events in asked.values() for event in events if event.decided_by in ASKED and event.wait_ms]
    spans += [(_ms(run.started_at, step.started_at), _ms(run.started_at, step.started_at) + step.wait_ms)
              for part, rows in steps.items() if not asked.get(part) for step in rows if step.wait_ms and step.started_at]
    for start, end in sorted(spans):
        start, end = max(0, start), min(total, end)
        if waits and start <= waits[-1]["to_ms"]:
            waits[-1]["to_ms"] = max(end, waits[-1]["to_ms"])
        elif end > start:
            waits.append({"from_ms": start, "to_ms": end})
    waiting = sum(wait["to_ms"] - wait["from_ms"] for wait in waits)
    return {"total_ms": total, "working_ms": total - waiting, "waiting_ms": waiting, "waits": waits[:LIST_MAX],
            "failures": [{"at_ms": min(total, _ms(run.started_at, step["when"]))} for group in fails for step in group
                         ][:LIST_MAX]}


# -- its steps ----------------------------------------------------------------------------------------------------

@dataclass
class Step:
    """What this page reads of a recorded call, of its text only the arguments."""
    id: int
    tool: str
    ok: bool
    ref: dict
    started_at: datetime | None
    ended_at: datetime | None
    args_full: str | None
    args_summary: str | None
    not_started: bool | None
    wait_ms: int | None                                    # run_trace.note_card_wait
    error_type: str | None                                 # None: it has no `error` field, so no result was recorded for it

    @property
    def erased(self) -> bool:
        """The user's erase leaves neither; a recorded call has one of them, though empty."""
        return self.args_full is None and self.args_summary is None


async def _steps(db, parts) -> dict[int, list[Step]]:
    out = {part: [] for part in parts}
    for run_id, step_id, ref, *rest in (await db.execute(select(
            RunStep.run_id, RunStep.id, RunStep.ref, RunStep.started_at, RunStep.ended_at,
            RunStep.detail["args_full"].as_string(), RunStep.detail["args_summary"].as_string(),
            RunStep.detail["not_started"].as_boolean(), RunStep.detail["card_wait_ms"].as_integer(),
            func.json_type(RunStep.detail, "$.error")).where(RunStep.run_id.in_(parts), RunStep.kind == "tool_call")
            .order_by(RunStep.run_id, RunStep.seq))).all():
        ref = ref or {}
        out[run_id].append(Step(step_id, ref.get("tool") or "", bool(ref.get("ok")), ref, *rest))
    return out


def _withheld(run, steps: list[Step]) -> str | None:
    """Why the texts of a run's commands and cards aren't given, or None: they are. `erased`: its details are gone
    (run_redact, by the user or after the retention time), no step has its arguments. `not_kept`: it ended without a step,
    in a crash say. An erase leaves no trace on such a run, so the ledger's text is never given. `not_available`: its only
    steps were cut before their result, which kept a summary alone before v0.1.68: whether it was erased can't be told."""
    if not steps:
        return None if run.status == "recording" else "not_kept"
    if any(step.args_full for step in steps):
        return None
    return "not_available" if all(step.args_summary is not None and step.error_type is None for step in steps) else "erased"


def _outside(parts: dict, steps: dict[int, list[Step]], asked: dict[int, list]) -> dict:
    """The commands that ran outside the sandbox, by the runner's own mark on each step (run_trace.note_ran): `allowed`
    with a permission, or with the sandbox off. A call that ran nothing isn't one, whatever its card said. Where a
    command left no mark (a run from before it) or a run left no steps, how many isn't known: `count` is None."""
    items, unknown = [], False
    for part in parts.values():
        unknown = unknown or not _recorded(part)
        withheld, before = _withheld(part, steps[part.id]), datetime.min
        yes = [event for event in asked[part.id] if event.decision == "allow"
               and event.kind in ("outside", "command", "shortcut", "app_risky")]
        when = [event.created_at for event in yes]
        for step in steps[part.id]:
            after, before = before, step.ended_at or before
            if step.tool not in COMMAND_TOOLS or step.not_started or step.ref.get("refused"):
                continue
            where = step.ref.get("ran_in")
            unknown = unknown or where is None
            if where not in ("allowed", "sandbox_off"):
                continue
            command, limit, cut = _command(step)
            # Its own yes is the last one between the call before it and its end: a run's commands go one at a time.
            last = bisect_right(when, step.ended_at) - 1 if where == "allowed" and step.ended_at is not None else -1
            grant = yes[last] if last >= 0 and when[last] > after else None
            if command is None and grant is not None:
                command, cut = _ledger(grant.detail), len(grant.detail) >= LEDGER_CUT
            text, hidden = _shown(command, withheld, limit)
            if not text and hidden is None and not cut:
                text, hidden = None, "erased" if step.erased else "not_available"
            items.append({"run_id": part.id, "at": run_process.utc(step.started_at), "tool": step.tool, "how": where,
                          "command": text, "cut": cut and hidden is None, "hidden": hidden,
                          "permission": {"by": grant.decided_by, "scope": grant.scope,
                                         "at": run_process.utc(grant.created_at)} if grant is not None else None})
    off = any(item["how"] == "sandbox_off" for item in items)
    return {**_capped(items), "count": None if unknown else len(items), "sandbox_off": off or (None if unknown else False)}


def _command(step: Step) -> tuple[str | None, int, bool]:
    """What a step ran, how much of it is shown, and whether that is only its start. Arguments cut in the middle are never
    read."""
    for stored in (step.args_full, step.args_summary):
        args = run_process._load(stored)
        if isinstance(args, dict):
            command = run_process._shell(args)
            limit = LEDGER_CUT if command else CODE_CUT
            text = command or next((args[key] for key in ("script", "skill_script", "code", "name")
                                    if isinstance(args.get(key), str)), "")
            return text or None, limit, len(text) > limit
    return None, LEDGER_CUT, not step.erased


def _failures(steps: list[Step], stored: dict[int, RunStep], withheld: str | None) -> list[list[dict]]:
    """A run's steps that didn't work, the same tool failing for the same reason in a row as one group. One the user said
    no to, or never answered, is its card's moment only. `stored`: the failed steps as recorded. A text that isn't given
    always says why; `not_available` where the tool gave none. The step's view marks one it cut with "…"."""
    counted = [step for step in steps if not (step.ok and step.tool in run_process.JOB_TOOLS)]
    groups, last = [], None
    for step, after in zip(counted, [*counted[1:], None]):
        entry = None if step.ok else run_process.entries([stored[step.id]], raw=False)[-1]
        error = entry["detail"].get("error") or "" if entry else ""
        # An erased step has no error text; what it was is a code of its own then (run_process.outcome, with that change in).
        kind = entry.get("blocked") or _blocked_kind({"ok": step.ok, "error": error}) if entry else None
        if entry is None or kind in ("declined", "unanswered") or step.started_at is None:
            last = None
            continue
        why = ("sandbox" if entry["detail"].get("sandbox_denied") else "time_limit" if entry["detail"].get("time_limit")
               else "refused" if entry.get("refused") or kind == "refused" else "error")
        said = entry["detail"].get("said") or error
        text, hidden = _shown(_whole_words(said, said.endswith("…")), withheld, TEXT_MAX)
        one = {"when": step.started_at, "tool": step.tool, "why": why, "text": text or None,
               "hidden": hidden or (None if text else "erased" if step.erased else "not_available"), "next": after and {"tool": after.tool, "ok": after.ok}}
        if last is not None and (last["tool"], last["why"]) == (step.tool, why):
            groups[-1].append(one)
        else:
            groups.append([one])
        last = one
    return groups


def _failure(group: list[dict]) -> dict:
    first, last = group[0], group[-1]
    return {"kind": "failure", "at": run_process.utc(first["when"]), "tool": first["tool"], "why": first["why"],
            "count": len(group), "text": last["text"], "hidden": last["hidden"], "next": last["next"]}


def _card(event, part, *, withheld: str | None) -> dict:
    """An answered card. Its sentence isn't kept: what it was about is the ledger's text, or its target where that names a
    thing and not a rule. A file that something runs or reads later is named only: its text can be a credential file's."""
    named = not event.target.startswith(("rules:", "text:", "unsandboxed:", "*"))
    said = event.detail if event.kind != "run_later" else ""
    about, hidden = _shown(_ledger(said if said.strip() else event.target if named else ""), withheld)
    if not about and hidden is None:
        about, hidden = None, "not_available" if event.target else "erased"      # a card always had a target; an erase takes it
    return {"kind": "card", "at": run_process.utc(event.created_at - timedelta(milliseconds=event.wait_ms or 0)),
            "answered_at": run_process.utc(event.created_at), "wait_ms": event.wait_ms, "card_kind": event.kind,
            "about": about, "hidden": hidden, "answer": event.decision, "scope": event.scope, "sub_session_id": _sub_of(part)}


async def _memories(db, parts) -> list[dict]:
    """What these runs wrote to memory, each note once, at the last write, with its first line where the Memory page
    shows it: not a deleted one's, nor a credential's, nor one changed since, whose words the run didn't write. One only
    seen again isn't a write."""
    ref = MemorySource.source_ref
    out = {}
    for source, entry, content in (await db.execute(
            select(MemorySource, MemoryEntry, MemoryRevision.content).join(MemoryEntry, MemoryEntry.id == MemorySource.entry_id)
            .join(MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id)
            .where(ref["run_id"].as_integer().in_(parts), MemoryEntry.owner_id == "local")
            .order_by(MemorySource.created_at, MemorySource.id))).all():
        if source.source_ref.get("merged"):
            continue
        hidden = ("deleted" if entry.status == "deleted" else
                  "secret" if entry.sensitivity == "secret" or content is None or contains_secret_data(content) else
                  "changed" if source.revision_id != entry.current_revision_id else None)
        note = None if hidden else next((line for line in content.splitlines() if line.strip()), "")
        out[entry.id] = {"kind": "memory", "at": run_process.utc(source.created_at), "entry_id": entry.id,
                         "note": note and _line(note, 200), "hidden": hidden, "sensitive": entry.sensitivity != "normal",
                         "local_only": entry.use_policy != "cloud_allowed"}
    return list(out.values())


# -- its files ----------------------------------------------------------------------------------------------------

def _files(part) -> dict:
    """What a run's own checkpoint says (file reads: off the event loop). `sure`: no file without a copy can have been
    deleted without being listed."""
    if part.status == "recording":
        return {"state": "running", "paths": [], "undone": False, "no_copy": [], "sure": True, "summary": {}}
    not_before = checkpoints.not_before(part)
    state, found = checkpoints.state(part.id, not_before)
    out = {"state": state, "paths": [], "undone": found.get("undone", False), "no_copy": [], "sure": True,
           "summary": checkpoints.summary(part.id, not_before)}
    if state not in ("kept", "none"):
        return out
    for entry in (checkpoints.manifest(part.id) or {}).get("roots") or ():
        here, gone = {"run_id": part.id, "folder": entry["path"]}, entry.get("gone") or []
        out["no_copy"] += [{**here, "path": rel} for rel in entry.get("not_saved") or () if rel not in gone]
        out["paths"] += [{**here, "path": rel, "kind": "deleted", "copy": False} for rel in gone]
        # Files with no copy that only have another name now.
        out["paths"] += [{**here, "path": one["path"], "kind": "made", "from": one["from"], "renamed": one["renamed"]}
                         for one in entry.get("held") or ()]
        out["sure"] = out["sure"] and not (entry.get("unsure") if "gone" in entry else _may_have_lost(entry))
    copies: dict[str, Path | None] = {}
    for path in found.get("paths") or ():
        item = {"run_id": part.id, **path}
        if path["kind"] == "deleted":
            if path["folder"] not in copies:
                copies[path["folder"]] = checkpoints.clone_of(part.id, Path(path["folder"]))
            clone = copies[path["folder"]]
            item["copy"] = None if clone is None else os.path.lexists(clone / path["path"])
        out["paths"].append(item)
    return out


def _may_have_lost(entry: dict) -> bool:
    """A record from before `gone` never looked for deleted files that have no copy. One that isn't on the disk now as it
    was may have been the turn's to delete, or someone else's later: it can't be told."""
    for rel in set(entry.get("unsaved") or ()) - set(entry.get("not_saved") or ()):
        try:
            now = os.lstat(Path(entry["path"]) / rel)
        except OSError:
            return True
        if [now.st_size, now.st_mtime_ns] != entry["unsaved"][rel]:
            return True
    return False


def _changed(task: Task, files: dict[int, dict], steps: dict[int, list[Step]]) -> tuple[list[dict], dict]:
    """What the undo sheet needs for each run that saved a folder, the task's own first, and the task's changes by kind."""
    undo, paths, no_copy, complete = [], defaultdict(list), [], True
    for part in task.parts:
        one = files[part.id]
        saved = [step.started_at for step in steps[part.id] if step.tool in checkpoints.SAVING_TOOLS and step.ok and step.started_at]
        if one["state"] == "missing":        # only a call that ran saves the folder: a failed or refused one never does
            one["state"] = "interrupted" if part.status == "interrupted" else "expired" if saved else "none"
        summary = one["summary"]
        complete = complete and one["state"] in ("kept", "none") and one["sure"] and not summary.get("skipped")
        for path in one["paths"]:
            paths[path["kind"]].append(path)
        no_copy += one["no_copy"]
        if part is not task.run and one["state"] == "none":
            continue
        until = saved[0] + timedelta(seconds=checkpoints.KEEP_S) if one["state"] == "expired" and saved else None
        undo.append({"run_id": part.id, "sub_session_id": _sub_of(part), "state": one["state"], "undone": one["undone"],
                     "kept_until": summary["expires_at"] + "Z" if summary.get("exists") else None,
                     "expired_since": run_process.utc(until) if until and until <= datetime.utcnow() else None,
                     "excluded": summary.get("excluded", []), "skipped": summary.get("skipped", [])})

    def listed(items: list) -> dict:
        return {**_capped(items), **({} if items or complete else {"count": None})}
    return undo[:LIST_MAX], {
        "complete": complete, "created": listed(paths["made"]), "edited": listed(paths["edited"]),
        "deleted": listed(paths["deleted"]), "no_copy": listed(no_copy)}


def _trashed(rows: list[dict], steps: dict[int, list[Step]]) -> dict:
    """What the delete tool moved to the Trash, by its own rows. `count` is None where a run has none though it moved some, or
    may have: they went with its details, or with its conversation."""
    known = {row["run_id"] for row in rows}
    unknown = any(step.tool == "move_to_trash" and (step.ok or step.erased)
                  for part, found in steps.items() if part not in known for step in found)
    items = [{"run_id": row["run_id"], "path": row["path"] + "/" * row["is_folder"], "in_trash": row["in_trash"]} for row in rows]
    return {**_capped(items), **({"count": None} if unknown else {})}
