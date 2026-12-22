"""The progress page's one read path: the tasks of the last 7 or 30 local days, and one task's detail, from records that
exist (runs, steps, the approval ledger, artifacts, checkpoints, memory).

A task is one run the user's app started, with what works for it folded in: the first run of each sub-session it started
(theirs too), the summary turn that sums those up, and the helper calls the usage ledger ties to any of them. Each run
is counted and costed once, so the totals equal the rows.

- Days are the owner's local days, in the Mac's system time zone (`phone_stats._utc`): the server runs on that Mac.
- An unknown cost is None, never 0. What no task holds is `not_in_tasks`, so that everything adds up to the usage page.
- A run writes its steps when it ends, so a running and a crashed run have none. A crashed run's `ended_at` is the next
  start's time (run_reaper), not the crash's: its end reads None here.
- Texts are data on one line. A card's or a command's text is left out, and says why, when it looks like it holds a
  secret or when the run's details were erased (`_shown`); a memory's only shows what the Memory page would.
"""
from __future__ import annotations

import asyncio
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import and_, func, or_, select

from arslan.companion.content_policy import contains_secret_data
from server.api.runs import _SAVING_TOOLS, _started, run_origins
from server.api.usage import item_usd
from server.db.companion_models import ConversationContext, MemoryEntry, MemoryRevision, MemorySource
from server.db.models import ApprovalEvent, ArslanMessage, Run, RunStep, UsageLedger
from server.db.task_models import CompanionTask, TaskAttempt
from server.orchestrator.answer_salvage import _blocked_kind
from server.orchestrator.run_trace import COMMAND_TOOLS
from server.run_kinds import USER_RUN_KINDS
from server.services import approvals, artifact_store, background_jobs, checkpoints, phone_ids, run_process, sub_sessions
from server.services.card_purpose import shown_words
from server.services.phone_reads import one_line
from server.services.phone_stats import ASKED, _local_day, _utc, clean_text
from server.services.progress import ANSWER_REASONS

RANGES = (7, 30)
#: The longest lists one answer carries; `rows_total`, `count`, `total` and `moments_total` say how many there are.
ROWS_MAX, LIST_MAX = 1000, 200
#: LEDGER_CUT: how much of a command the approval ledger keeps (permissions._record_in), and so how much is shown.
TITLE_MAX, TEXT_MAX, LEDGER_CUT = 120, 300, 500

_RUN = (Run.id, Run.conversation_id, Run.kind, Run.spawn_name, func.substr(Run.user_message, 1, 400).label("asked"),
        Run.created_at, Run.started_at, Run.ended_at, Run.total_ms, Run.status, Run.model, Run.provider, Run.tokens_in,
        Run.input_total, Run.tokens_out, Run.tokens_estimated, Run.usd, Run.priced, Run.error_kind,
        func.substr(Run.error_text, 1, 400).label("error_text"),
        Run.execution_budget["stop_reason"].as_string().label("stop_reason"))


def _line(text: str | None, limit: int) -> str:
    return one_line(clean_text(text), limit)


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
         UsageLedger.tokens_out, UsageLedger.tokens_estimated, UsageLedger.usd, UsageLedger.priced)


# -- which runs are one task --------------------------------------------------------------------------------------

@dataclass
class Task:
    """A run with everything folded into it, and the cards open for any of it."""
    run: object
    subs: list = field(default_factory=list)
    summaries: list = field(default_factory=list)
    closing: object = None                                  # the last summary of its own sub-sessions: how it ended
    cards: list[dict] = field(default_factory=list)
    helpers: Money = field(default_factory=Money)

    @property
    def parts(self) -> list:
        return [self.run, *self.subs, *self.summaries]

    def add(self, run, links: dict[int, int], summaries: set[int]) -> None:
        if run.id not in summaries:
            self.subs.append(run)
            return
        self.summaries.append(run)
        if links[run.id] == self.run.id:
            self.closing = run


def _is_sub(conversation_id: str, context) -> bool:
    """A sub-session's conversation, deleted ones too (their row says `deleted`, their id still says what they were)."""
    return conversation_id.startswith(sub_sessions.CHILD_PREFIX) or (
        context is not None and context.kind == sub_sessions.SUB)


def _is_side(conversation_id: str, context) -> bool:
    return phone_ids.kind_of(conversation_id, context.kind if context else None) == sub_sessions.SIDE


async def _named(db, where) -> dict[str, tuple[int, str]]:
    """The sub-sessions the steps of these runs started: sub-session -> (run, its conversation). The step's result names
    it; that text goes with the run's details (run_redact), and then the times decide (`_starters`)."""
    found = {}
    for run_id, conversation_id, detail in (await db.execute(
            select(RunStep.run_id, Run.conversation_id, RunStep.detail).join(Run, Run.id == RunStep.run_id).where(
                where, RunStep.kind == "tool_call", RunStep.ref["tool"].as_string() == "start_sub_session"))).all():
        started = run_process._result(detail or {}).get("sub_session_id")
        if isinstance(started, str):
            found[started] = (run_id, conversation_id)
    return found


async def _links(db, contexts: dict, summaries: set[int]) -> dict[int, int]:
    """For these sub-sessions' conversations (id -> its ConversationContext or None): each run that is part of another
    task -> the run it is part of. A sub-session's first run, the one it was started for, belongs to the run whose step
    started it, or, with no such record, to the run of its parent conversation that was going at the time. A summary
    turn: `_sums_up`. A run that can't be tied stays out, and is a task of its own."""
    subs = {cid: context for cid, context in contexts.items() if _is_sub(cid, context)}
    if not subs:
        return {}
    parents = {context.parent_id for context in subs.values() if context is not None and context.parent_id}
    looked = Run.conversation_id.in_(parents)
    orphans = [context.created_at for context in subs.values() if context is not None and not context.parent_id]
    if orphans:        # a deleted sub-session's row no longer names its parent: only a step can
        looked = or_(looked, and_(Run.created_at >= min(orphans) - timedelta(days=1), Run.created_at <= max(orphans)))
    named = await _named(db, looked)
    runs = (await db.execute(select(Run.id, Run.conversation_id, Run.started_at, Run.ended_at, Run.status).where(
        Run.conversation_id.in_(parents | set(subs)), Run.kind.in_(USER_RUN_KINDS)).order_by(Run.id))).all()
    by_conversation = defaultdict(list)
    for run in runs:
        by_conversation[run.conversation_id].append(run)
    links, starter, parent_of = {}, {}, {}
    for cid, context in subs.items():
        if cid in named:
            starter[cid], parent_of[cid] = named[cid]
        elif context is not None and context.parent_id:
            going = [run for run in by_conversation[context.parent_id] if run.started_at <= context.created_at
                     and (run.ended_at is None or run.ended_at >= context.created_at)]
            if going:
                starter[cid], parent_of[cid] = going[-1].id, context.parent_id
        if cid in starter and by_conversation[cid]:
            links[by_conversation[cid][0].id] = starter[cid]
    return links | _sums_up(summaries, by_conversation, starter, parent_of)


def _sums_up(summaries: set[int], by_conversation, starter: dict[str, int], parent_of: dict[str, str]) -> dict[int, int]:
    """Each summary turn that surely sums up one run's sub-sessions -> that run. What a summary covers isn't stored, but
    it follows: it takes every report there is when it starts (sub_sessions._summarise), so it covers the sub-sessions of
    its conversation that ended since the summary before it. Only when one run started all of those is it tied."""
    links = {}
    for parent in set(parent_of.values()):
        since = datetime.min
        for run in by_conversation[parent]:
            if run.id not in summaries:
                continue
            covered = {starter[cid] for cid, above in parent_of.items() if above == parent and any(
                r.ended_at is not None and since < r.ended_at <= run.started_at for r in by_conversation[cid])}
            if len(covered) == 1:
                links[run.id] = covered.pop()
            since = run.started_at
    return links


async def _summary_runs(db) -> set[int]:
    return {run_id for (run_ids,) in (await db.execute(
        select(TaskAttempt.run_ids).join(CompanionTask, CompanionTask.id == TaskAttempt.task_id).where(
            CompanionTask.id.startswith(sub_sessions.SUMMARY_JOB, autoescape=True)))).all() for run_id in run_ids or ()}


def _above(run_id: int, links: dict[int, int]) -> list[int]:
    """The run and those it is part of, the task's own last."""
    chain = [run_id]
    while (above := links.get(chain[-1])) is not None and above not in chain:
        chain.append(above)
    return chain


def _cards(runs, contexts: dict) -> tuple[dict[int, list[dict]], list[dict]]:
    """The open cards by the run that waits on each, and those no single run can be named for. A card names only the
    conversation it is shown in: a sub-session's is its parent's, marked with the sub-session; a job's is marked
    `background`; any other is the conversation's own turn, one at a time."""
    recording = defaultdict(list)
    for run in runs:
        if run.status == "recording":
            recording[run.conversation_id].append(run.id)
    jobs = {job.run_id for job in background_jobs.active() if job.run_id is not None}
    held, loose = defaultdict(list), []
    for card in approvals.all_pending():
        frame, conversation = card.get("frame") or {}, card.get("conversation_id")
        sub = _asking_sub(frame, conversation, contexts) if frame.get("sub_session") else None
        going = recording[sub or conversation]
        if len(going) > 1:
            going = [run_id for run_id in going if (run_id in jobs) == bool(frame.get("background"))]
        card = {**card, "sub_session_id": sub}
        if len(going) == 1 and (sub or not frame.get("sub_session")):
            held[going[0]].append(card)
        else:
            loose.append(card)
    return held, loose


def _asking_sub(frame: dict, conversation: str, contexts: dict) -> str | None:
    """The sub-session a card shown in its parent is for: `approvals.SubSessionAsker` puts it in `dedupe`; a card without
    that key is the one sub-session there that waits, if only one does."""
    kind, _, rest = str(frame.get("dedupe") or "").partition(":")
    if kind == "sub" and rest:
        return rest.partition(":")[0]
    waiting = [cid for cid in sub_sessions._waiting if (context := contexts.get(cid)) and context.parent_id == conversation]
    return waiting[0] if len(waiting) == 1 else None


# -- how a task ended --------------------------------------------------------------------------------------------

def _reason(code: str, detail: str | None = None, text: str | None = None) -> dict:
    return {"code": code, "detail": detail, "text": _line(text, TEXT_MAX) or None}


def _ended(run, blocked: dict[int, str]) -> tuple[str, dict | None]:
    """An ended run's state and why. A crash reads `stopped`, as on the usage page; so does a run a limit cut short,
    though its status says completed."""
    if run.status == "cancelled":
        return "stopped", _reason("user")
    if run.status == "interrupted":
        return "stopped", _reason("interrupted")
    if run.status == "failed" or run.error_kind:
        if run.error_kind == "model_error_after_text":
            return "failed", _reason("broke_off", None, run.error_text)
        provider = _provider_problem(run.error_text)
        return "failed", _reason("provider" if provider else "error", provider, run.error_text)
    if run.stop_reason:
        return "stopped", _reason("limit", run.stop_reason)
    if (why := blocked.get(run.id)) is not None:
        return "stopped", _reason("limit") if why == "task_budget_exhausted" else _reason("blocked", why)
    return "done", None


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


async def _blocked(db, since: datetime) -> dict[int, str]:
    """The last run of each job or goal that stopped short of its end -> its stored reason. One that waits for the user's
    answer or look has done its part."""
    out = {}
    for reason, run_ids in (await db.execute(
            select(CompanionTask.pause_reason, TaskAttempt.run_ids).join(TaskAttempt, TaskAttempt.task_id == CompanionTask.id)
            .where(CompanionTask.phase == "waiting_user", CompanionTask.pause_reason.is_not(None),
                   CompanionTask.updated_at >= since).order_by(TaskAttempt.task_id, TaskAttempt.number))).all():
        if run_ids and reason not in ANSWER_REASONS:
            out[max(run_ids)] = reason
    return out


def _state(task: Task, blocked: dict[int, str]) -> tuple[str, dict | None]:
    if task.cards:
        return "waiting", None
    if any(part.status == "recording" for part in task.parts):
        return "running", None
    state, reason = _ended(task.run, blocked)
    if state == "done" and task.closing is not None:
        return _ended(task.closing, blocked)
    if state == "done" and any(sub.status == "interrupted" for sub in task.subs):
        return "stopped", _reason("interrupted")          # Arslan ended while a sub-session worked on it
    return state, reason


def _row(task: Task, origin: str, blocked: dict[int, str]) -> dict:
    run, money = task.run, Money()
    state, reason = _state(task, blocked)
    for part in task.parts:
        if part.status != "recording":
            money.add(_usd(part))
    active = state in ("waiting", "running")
    crashed = reason is not None and reason["code"] == "interrupted"
    known = not (active or money.unknown or task.helpers.unknown)
    end = None if active or crashed else _end(task.parts)
    usd = round(money.usd + task.helpers.usd, 6)
    return {"run_id": run.id, "conversation_id": run.conversation_id, "title": _line(run.asked, TITLE_MAX), "state": state,
            "crashed": crashed, "reason": reason, "origin": origin, "day": _local_day(run.created_at).isoformat(),
            "started_at": run_process.utc(run.started_at), "ended_at": run_process.utc(end),
            "duration_ms": _ms(run.started_at, end) if end else None,
            "usd": usd if known else None, "usd_known": usd,
            "cost": "running" if active else "known" if known else "unknown", "sub_sessions": len(task.subs)}


async def _origins(db, tasks: list[Task], summaries: set[int]) -> dict[int, str]:
    out = await run_origins(db, [task.run for task in tasks])
    working = {job.run_id for job in background_jobs.active()}      # a job says it is one when its result is posted
    return {run_id: "summary" if run_id in summaries else "job" if origin == "chat" and run_id in working else origin
            for run_id, origin in out.items()}


def _end(parts) -> datetime | None:
    """When the last part ended; one a restart cut has no known end."""
    return max((part.ended_at for part in parts if part.ended_at and part.status != "interrupted"), default=None)


def _ms(start: datetime, moment: datetime) -> int:
    return max(0, int((moment - start).total_seconds() * 1000))


# -- the list -----------------------------------------------------------------------------------------------------

_STATES = ("done", "stopped", "failed", "running", "waiting")


async def _under(db) -> dict:
    """Every conversation that lies under another, or did: id -> its row."""
    return {row.id: row for row in (await db.execute(
        select(ConversationContext.id, ConversationContext.kind, ConversationContext.parent_id,
               ConversationContext.created_at).where(ConversationContext.kind.in_((*sub_sessions.UNDER, sub_sessions.DELETED)))
    )).all()}


async def _first_words(db, conversations: set[str]) -> dict[str, str]:
    """What a conversation opens with, as the sidebar names it."""
    first = select(func.min(ArslanMessage.id)).where(ArslanMessage.role == "user", ArslanMessage.conversation_id.in_(
        conversations)).group_by(ArslanMessage.conversation_id)
    return {cid: _line(text, TITLE_MAX) for cid, text in (await db.execute(select(
        ArslanMessage.conversation_id, ArslanMessage.content).where(ArslanMessage.id.in_(first)))).all()} if conversations else {}


def _waiting(card: dict, *, run_id: int | None, title: str | None, more: int, day: str | None) -> dict:
    frame = card.get("frame") or {}
    ask, _ = _shown(frame.get("title"))
    return {"call_id": card["call_id"], "run_id": run_id, "conversation_id": card.get("conversation_id"),
            "sub_session_id": card["sub_session_id"], "title": title, "ask": ask, "ask_kind": frame.get("perm_kind"),
            "since": _at(card["opened_at"]), "expires_at": _at(card["expires_at"]), "more": more, "day": day}


def _at(seconds: float | None) -> str | None:
    return None if seconds is None else run_process.utc(datetime.fromtimestamp(seconds, UTC).replace(tzinfo=None))


async def listing(db, days: int, now: datetime | None = None) -> dict:
    """The last `days` local days: what waits, the totals, each day's, and the tasks, newest first."""
    today = _local_day(now or datetime.utcnow())
    first = today - timedelta(days=days - 1)
    since = _utc(first)
    runs = (await db.execute(select(*_RUN).where(Run.kind.in_(USER_RUN_KINDS), or_(
        Run.created_at >= since, Run.status == "recording")).order_by(Run.id))).all()
    under, summaries = await _under(db), await _summary_runs(db)
    seen = {run.conversation_id for run in runs} | {
        cid for cid, row in under.items() if row.created_at >= since - timedelta(days=1)}
    links = await _links(db, {cid: under.get(cid) for cid in seen}, summaries)
    held, loose = _cards(runs, under)

    tasks: dict[int, Task] = {}
    holder: dict[int, int] = {}              # each run -> the task it is counted in
    side, rest, side_runs = Money(), Money(), set()
    for run in runs:                         # in id order: a task's own run comes before what works for it
        root = _above(run.id, links)[-1]
        if _is_side(run.conversation_id, under.get(run.conversation_id)):
            side_runs.add(run.id)
            side.add(_usd(run))
        elif root == run.id and (run.created_at >= since or run.id in held):
            tasks[run.id] = Task(run)
        elif root in tasks:
            tasks[root].add(run, links, summaries)
        else:                                # its task is from before these days
            if run.created_at >= since:
                rest.add(_usd(run))
            loose += held.pop(run.id, [])
            continue
        if run.id not in side_runs:
            holder[run.id] = root
            tasks[root].cards += held.get(run.id, [])
    for call in (await db.execute(select(*_CALL).where(UsageLedger.ts >= since))).all():
        of_side = call.run_id in side_runs or call.run_id is None and _is_side(call.conversation_id or "", None)
        (tasks[holder[call.run_id]].helpers if call.run_id in holder else side if of_side else rest).add(_usd(call))

    origins, blocked = await _origins(db, list(tasks.values()), summaries), await _blocked(db, since)
    by_day = {(first + timedelta(days=n)).isoformat(): {"tasks": 0, **dict.fromkeys(_STATES, 0), "usd": 0.0, "cost_unknown": 0}
              for n in range(days)}
    waiting, rows, partial = [], [], 0.0
    for task in tasks.values():
        row = _row(task, origins[task.run.id], blocked)
        day = by_day.get(row["day"])
        if day is not None:
            day["tasks"] += 1
            day[row["state"]] += 1
            day["usd"] += row["usd"] or 0.0
            day["cost_unknown"] += row["cost"] == "unknown"
            partial += row["usd_known"] if row["usd"] is None else 0.0
        if task.cards:
            cards = sorted(task.cards, key=lambda card: card["opened_at"])
            waiting.append((cards[0], {"run_id": row["run_id"], "title": row["title"], "more": len(cards) - 1,
                                       "day": row["day"] if day is not None else None}))
        else:
            rows.append(row)
    names = await _first_words(db, {card["conversation_id"] for card in loose if card.get("conversation_id")})
    waiting += [(card, {"run_id": None, "title": names.get(card.get("conversation_id")), "more": 0, "day": None})
                for card in loose]
    totals = {key: sum(day[key] for day in by_day.values()) for key in ("tasks", *_STATES, "usd", "cost_unknown")}
    return {"days": days, "from": first.isoformat(), "today": today.isoformat(),
            "waiting": [_waiting(card, **what) for card, what in sorted(waiting, key=lambda one: one[0]["opened_at"])],
            "totals": {**totals, "usd": round(totals["usd"], 6), "usd_partial": round(partial, 6), "not_in_tasks": rest.out()},
            "by_day": [{"day": day, **one, "usd": round(one["usd"], 6)} for day, one in by_day.items()],
            "rows": rows[::-1][:ROWS_MAX], "rows_total": len(rows),
            "left_out": {"side_chats": {"runs": len(side_runs), **side.out()}}}


# -- one task -----------------------------------------------------------------------------------------------------

def _shown(text: str | None, erased: bool = False) -> tuple[str | None, str | None]:
    """A card's or a command's text on one line, or None and why: `erased` with the run's details, or `secret`, for one
    that looks like it holds one (what the tool loop refuses to run or record)."""
    if erased:
        return None, "erased"
    if not text:
        return None, None
    if contains_secret_data(text):
        return None, "secret"
    return _line(shown_words(text), LEDGER_CUT), None


def _capped(items: list, count: int | None = None) -> dict:
    return {"count": len(items) if count is None else count, "items": items[:LIST_MAX]}


async def detail(db, run_id: int) -> dict | None:
    """One task with everything folded into it, or None: no such run of the user's."""
    run = (await db.execute(select(*_RUN).where(Run.id == run_id, Run.kind.in_(USER_RUN_KINDS)))).first()
    if run is None:
        return None
    under, summaries = await _under(db), await _summary_runs(db)
    family = {run.conversation_id}
    for _ in range(sub_sessions.MAX_DEPTH - 1):
        family |= {cid for cid, row in under.items() if row.parent_id in family}
    # A deleted one names no parent any more: those of the week after the run started, and only a step ties them.
    family |= {cid for cid, row in under.items() if row.parent_id is None and _is_sub(cid, row)
               and run.started_at <= row.created_at <= run.started_at + timedelta(days=7)}
    links = await _links(db, {cid: under.get(cid) for cid in family}, summaries)
    folded = [other for other in links if other != run_id and run_id in _above(other, links)]
    others = (await db.execute(select(*_RUN).where(or_(Run.id.in_(folded), Run.status == "recording"),
                                                   Run.kind.in_(USER_RUN_KINDS)).order_by(Run.id))).all()
    task, held = Task(run), _cards([run, *(other for other in others if other.id != run_id)], under)[0]
    for other in others:
        if other.id in folded:
            task.add(other, links, summaries)
    parts = {part.id: part for part in task.parts}
    task.cards = [card for part in parts for card in held.get(part, [])]
    calls = defaultdict(Money)
    for call in (await db.execute(select(*_CALL).where(UsageLedger.run_id.in_(parts)))).all():
        calls[call.run_id].add(_usd(call))
        task.helpers.add(_usd(call))
    blocked = await _blocked(db, run.created_at)
    row = _row(task, (await _origins(db, [task], summaries))[run_id], blocked)

    steps = await _steps(db, parts)
    events = (await db.execute(select(ApprovalEvent).where(
        ApprovalEvent.conversation_id.in_({part.conversation_id for part in parts.values()}),
        ApprovalEvent.run_id.in_([f"run:{part}" for part in parts])).order_by(ApprovalEvent.id))).scalars().all()
    asked: dict[int, list] = defaultdict(list)
    for event in events:
        asked[int(event.run_id.removeprefix("run:"))].append(event)
    counts = {part: run_process.counts([(step.tool, step.ok) for step in rows]) for part, rows in steps.items()}
    fails = await _failures(db, [run_id, *(part.id for part in task.summaries)])
    made = await asyncio.to_thread(artifact_store.artifacts_by_run, list(parts), per_run=None)
    files = await asyncio.to_thread(lambda: {part.id: _files(part) for part in parts.values()})
    undo, changed = _changed(task, files, steps)

    moments = [_card(event, parts[part], erased=_erased(steps[part])) for part, rows in asked.items() for event in rows
               if event.decided_by in ASKED]
    moments += [_failure(group) for group in fails]
    for sub in task.subs:
        moments.append({"kind": "sub_session", "sub_session_id": sub.conversation_id, "title": _line(sub.asked, TITLE_MAX),
                        **_part(sub, held, calls[sub.id], blocked),
                        **dict(zip(("steps", "failed_steps"), counts[sub.id] if _recorded(sub) else (None, None)))})
    moments += [{"kind": "summary", **_part(part, held, calls[part.id], blocked)} for part in task.summaries]
    moments += await _memories(db, parts)
    moments = [{"kind": "start", "at": run_process.utc(run.started_at)}, *sorted(moments, key=lambda one: one["at"])]
    if row["ended_at"]:
        moments.append({"kind": "end", "at": row["ended_at"], "state": row["state"]})
    items = [item for part in parts for item in made.get(part, [])]
    recorded = _recorded(run)
    return {**row, "time": _time(row, run, asked, fails),
            "made": {"total": len(items), "items": items[:LIST_MAX]},
            "changed": {**changed, "outside": _outside(parts, steps, asked)}, "undo": undo,
            "moments": moments if len(moments) <= LIST_MAX else [*moments[:LIST_MAX - 1], moments[-1]],
            "moments_total": len(moments),
            "steps": {"recorded": recorded, "total": counts[run_id][0] if recorded else None,
                      "failed": counts[run_id][1] if recorded else None},
            "usage": [{"run_id": part.id, "sub_session_id": _sub_of(part), "model": part.model, "provider": part.provider,
                       "input_tokens": part.input_total, "output_tokens": part.tokens_out,
                       "estimated": bool(part.tokens_estimated), "usd": _usd(part)}
                      for part in parts.values()][:LIST_MAX],
            "usd_helpers": task.helpers.out()}


def _recorded(run) -> bool:
    return run.status not in ("recording", "interrupted")


def _sub_of(part) -> str | None:
    return part.conversation_id if part.conversation_id.startswith(sub_sessions.CHILD_PREFIX) else None


def _part(part, held: dict, helpers: Money, blocked: dict[int, str]) -> dict:
    """A folded run as its moment shows it: its own end and cost, its helper calls included."""
    row = _row(Task(part, cards=held.get(part.id, []), helpers=helpers), "", blocked)
    return {"at": row["started_at"], "run_id": part.id, **{key: row[key] for key in (
        "state", "reason", "duration_ms", "usd", "cost")}}


def _time(row: dict, run, asked: dict[int, list], fails: list[list[dict]]) -> dict | None:
    """The bar: where the task waited for the user (each card's measured wait, two at once counted once) and where a step
    didn't work, from its start. None without an end."""
    if row["duration_ms"] is None:
        return None
    total, waits = row["duration_ms"], []
    for start, end in sorted((_ms(run.started_at, event.created_at) - event.wait_ms, _ms(run.started_at, event.created_at))
                             for events in asked.values() for event in events
                             if event.decided_by in ASKED and event.wait_ms):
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
    tool: str
    ok: bool
    ref: dict
    started_at: datetime | None
    ended_at: datetime | None
    args_full: str | None
    args_summary: str | None
    call: int | None
    not_started: bool | None

    @property
    def cut(self) -> bool:
        """Stopped before it had a result: its arguments were never kept (run_recorder._cut_step)."""
        return self.call is None and (self.not_started is not None or "ran_in" in self.ref)


async def _steps(db, parts) -> dict[int, list[Step]]:
    out = {part: [] for part in parts}
    for run_id, ref, *rest in (await db.execute(select(
            RunStep.run_id, RunStep.ref, RunStep.started_at, RunStep.ended_at, RunStep.detail["args_full"].as_string(),
            RunStep.detail["args_summary"].as_string(), RunStep.detail["call"].as_integer(),
            RunStep.detail["not_started"].as_boolean()).where(RunStep.run_id.in_(parts), RunStep.kind == "tool_call")
            .order_by(RunStep.run_id, RunStep.seq))).all():
        ref = ref or {}
        out[run_id].append(Step(ref.get("tool") or "", bool(ref.get("ok")), ref, *rest))
    return out


def _erased(steps: list[Step]) -> bool:
    """The run's details are gone (run_redact, by the user or after the retention time): no call has its arguments."""
    kept = [step for step in steps if not step.cut]
    return bool(kept) and not any(step.args_full for step in kept)


def _outside(parts: dict, steps: dict[int, list[Step]], asked: dict[int, list]) -> dict:
    """The commands that ran outside the sandbox, by the runner's own mark on each step (run_trace.note_ran): `allowed`
    with a permission, or with the sandbox off. A call that ran nothing isn't one, whatever its card said. Where a
    command left no mark (a run from before it) or a run left no steps, how many isn't known: `count` is None."""
    items, unknown = [], False
    for part in parts.values():
        unknown = unknown or not _recorded(part)
        erased, before = _erased(steps[part.id]), datetime.min
        for step in steps[part.id]:
            after, before = before, step.ended_at or before
            if step.tool not in COMMAND_TOOLS or step.not_started or step.ref.get("refused"):
                continue
            where = step.ref.get("ran_in")
            unknown = unknown or where is None
            if where not in ("allowed", "sandbox_off"):
                continue
            command, cut = _command(step)
            # Its own yes is the last one between the call before it and its end: a run's commands go one at a time.
            grant = next((event for event in reversed(asked[part.id]) if where == "allowed" and step.ended_at is not None
                          and event.decision == "allow" and after < event.created_at <= step.ended_at
                          and event.kind in ("outside", "command", "shortcut", "app_risky")), None)
            if command is None and grant is not None:
                command, cut = grant.detail, len(grant.detail) >= LEDGER_CUT
            text, hidden = _shown(command, erased)
            items.append({"run_id": part.id, "at": run_process.utc(step.started_at), "tool": step.tool, "how": where,
                          "command": text, "cut": cut and hidden is None, "hidden": hidden,
                          "permission": {"by": grant.decided_by, "scope": grant.scope,
                                         "at": run_process.utc(grant.created_at)} if grant is not None else None})
    off = any(item["how"] == "sandbox_off" for item in items)
    return {**_capped(items), "count": None if unknown else len(items), "sandbox_off": off or (None if unknown else False)}


def _command(step: Step) -> tuple[str | None, bool]:
    """What a step ran, and whether that is only its start. Arguments cut in the middle are never read."""
    for stored in (step.args_full, step.args_summary):
        args = run_process._load(stored)
        if isinstance(args, dict):
            text = run_process._shell(args) or next((args[key] for key in ("script", "skill_script", "code", "name")
                                                     if isinstance(args.get(key), str)), "")
            return text or None, len(text) > LEDGER_CUT
    return None, True


async def _failures(db, run_ids: list[int]) -> list[list[dict]]:
    """The steps that didn't work, the same tool failing for the same reason in a row as one group. One the user said no
    to, or never answered, is its card's moment only."""
    steps = defaultdict(list)
    for step in (await db.execute(select(RunStep).where(RunStep.run_id.in_(run_ids), RunStep.kind == "tool_call")
                                  .order_by(RunStep.run_id, RunStep.seq))).scalars():
        steps[step.run_id].append(step)
    groups = []
    for rows in steps.values():
        last = None
        for step in rows:
            for entry in run_process.entries([step], raw=False):
                if entry["kind"] != "tool":
                    continue
                if groups and groups[-1][-1]["next"] is None and last is groups[-1][-1]:
                    last["next"] = {"tool": entry["tool"], "ok": entry["ok"]}
                error = entry["detail"].get("error") or ""
                kind = _blocked_kind({"ok": entry["ok"], "error": error})
                if entry["ok"] or kind in ("declined", "unanswered") or step.started_at is None:
                    last = None
                    continue
                why = ("sandbox" if entry["detail"].get("sandbox_denied") else "time_limit" if entry["detail"].get("time_limit")
                       else "refused" if entry.get("refused") or kind == "refused" else "error")
                one = {"when": step.started_at, "tool": entry["tool"], "why": why, "next": None,
                       "text": _shown(entry["detail"].get("said") or error)[0]}
                if last is not None and (last["tool"], last["why"]) == (one["tool"], why):
                    groups[-1].append(one)
                else:
                    groups.append([one])
                last = one
    return groups


def _failure(group: list[dict]) -> dict:
    first, last = group[0], group[-1]
    return {"kind": "failure", "at": run_process.utc(first["when"]), "tool": first["tool"], "why": first["why"],
            "count": len(group), "text": last["text"] and _line(last["text"], TEXT_MAX), "next": last["next"]}


def _card(event, part, *, erased: bool) -> dict:
    """An answered card. Its sentence isn't kept: what it was about is the ledger's text, or its target where that names a
    thing and not a rule."""
    named = not event.target.startswith(("rules:", "text:", "unsandboxed:", "*"))
    about, hidden = _shown(event.detail or (event.target if named else ""), erased)
    return {"kind": "card", "at": run_process.utc(event.created_at - timedelta(milliseconds=event.wait_ms or 0)),
            "answered_at": run_process.utc(event.created_at), "wait_ms": event.wait_ms, "card_kind": event.kind,
            "about": about, "hidden": hidden, "answer": event.decision, "scope": event.scope, "sub_session_id": _sub_of(part)}


async def _memories(db, parts) -> list[dict]:
    """What these runs wrote to memory, with the note's first line where the Memory page shows it: not a deleted one's,
    nor a credential's. One only seen again isn't a write."""
    ref = MemorySource.source_ref
    out = {}
    for source, entry, content in (await db.execute(
            select(MemorySource, MemoryEntry, MemoryRevision.content).join(MemoryEntry, MemoryEntry.id == MemorySource.entry_id)
            .join(MemoryRevision, MemoryRevision.id == MemoryEntry.current_revision_id)
            .where(ref["run_id"].as_integer().in_(parts), MemoryEntry.owner_id == "local")
            .order_by(MemorySource.created_at, MemorySource.id))).all():
        if source.source_ref.get("merged") or entry.id in out:
            continue
        hidden = ("deleted" if entry.status == "deleted" else
                  "secret" if entry.sensitivity == "secret" or content is None or contains_secret_data(content) else None)
        note = None if hidden else next((line for line in content.splitlines() if line.strip()), "")
        out[entry.id] = {"kind": "memory", "at": run_process.utc(source.created_at), "entry_id": entry.id,
                         "note": note and _line(note, 200), "hidden": hidden, "sensitive": entry.sensitivity != "normal",
                         "local_only": entry.use_policy != "cloud_allowed"}
    return list(out.values())


# -- its files ----------------------------------------------------------------------------------------------------

def _files(part) -> dict:
    """What a run's own checkpoint says (file reads: off the event loop)."""
    if part.status == "recording":
        return {"state": "running", "paths": [], "undone": False, "no_copy": [], "summary": {}}
    not_before = _started(part)
    state, found = checkpoints.state(part.id, not_before)
    out = {"state": state, "paths": [], "undone": found.get("undone", False), "no_copy": [],
           "summary": checkpoints.summary(part.id, not_before)}
    if state in ("kept", "none"):
        out["no_copy"] = [{"run_id": part.id, "folder": entry["path"], "path": rel}
                          for entry in (checkpoints.manifest(part.id) or {}).get("roots") or ()
                          for rel in entry.get("not_saved") or ()]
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


def _changed(task: Task, files: dict[int, dict], steps: dict[int, list[Step]]) -> tuple[list[dict], dict]:
    """What the undo sheet needs for each run that saved a folder, the task's own first, and the task's changes by kind."""
    undo, paths, no_copy, complete = [], defaultdict(list), [], True
    for part in task.parts:
        one = files[part.id]
        saved = [step.started_at for step in steps[part.id] if step.tool in _SAVING_TOOLS and step.ok and step.started_at]
        if one["state"] == "missing":        # as GET /runs/{id}/changes: only a call that ran saves the folder
            one["state"] = "interrupted" if part.status == "interrupted" else "expired" if saved else "none"
        summary = one["summary"]
        complete = complete and one["state"] in ("kept", "none") and not summary.get("skipped")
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
        "deleted": listed(paths["deleted"]), "no_copy": listed(no_copy),
        # The delete tool's place: what it moved to the Trash. Nothing does yet, so none.
        "trashed": _capped([])}
