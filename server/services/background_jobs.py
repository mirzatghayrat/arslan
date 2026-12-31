"""Background work: the conversation stays free while a job runs (0.1.42).

The host starts a job with `start_background_work`: the same work, continued in
another place (0.1.63 K4b), while its turn goes on as usual. The job runs in a CLEAN context (no inherited turn, budget or memory
binding) as a durable task with driver `background` and acceptance criteria
drafted by the host, through the same native tool loop, validation and repair
as a turn. Its progress is a card, not a stream: nothing it produces is typed
into the chat while the user keeps talking. When it ends, its result is posted
to the conversation as one message, the desktop shell is told (notification /
menu bar) and a short spoken line is offered to voice mode.

Outcomes the user sees are exactly four: done, partial, blocked, stopped.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from arslan.aio import uncut
from server.services import app_events, desktop_status, run_registry

logger = logging.getLogger(__name__)

MAX_CONCURRENT = 3
MAX_CRITERIA = 5
#: A second stop this soon does nothing more: a cancel in the clean-up of the first one can hang the job for good (the
#: database driver never answers), or be lost, and the job works on. A later one counts, should the first have been lost.
STOP_AGAIN_S = 1.0
FORGET_WAIT_S = 1.0             # how long the end of a job that never began waits for its row to go
_inside_job: contextvars.ContextVar[str | None] = contextvars.ContextVar("background_job", default=None)
_slots: asyncio.Semaphore | None = None
_line: asyncio.Lock | None = None               # jobs are written down, and wait for a slot, in the order they were started
#: The id of a job a run started names that run: `start_placed` writes it, `started_by` reads it. Nothing else does.
BY_RUN = "job-by-run"
_BY_RUN = re.compile(BY_RUN + r"([0-9]+)-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
#: The tools that start one (`run_redact.started` counts their calls).
START_TOOLS = ("start_background_work", "start_sub_session")


def started_by(job_id: str) -> int | None:
    match = _BY_RUN.fullmatch(job_id)
    return match and int(match[1])


def with_its_sub_sessions(run_id: int, conversation_id: str) -> set[int]:
    """This run of this conversation, and the runs that are over of the sub-sessions it started, theirs included. One
    still going is stopped by itself (`sub_sessions.stop_tree`), with what it started."""
    runs = {run_id}
    for job in _jobs.values():          # in the order they were started
        if job.parent_id and job.conversation_id != conversation_id and started_by(job.job_id) in runs:
            runs |= {run for run in job.runs if run_registry.get(run) is None}
    return runs


def inside_job() -> bool:
    return _inside_job.get() is not None


def was_stopped() -> bool:
    """Whether the job this code runs in was stopped (`stop`), and not cut by its time limit or the process ending."""
    job = _jobs.get(_inside_job.get() or "")
    return job is not None and job.stopped_at is not None


def current_goal() -> str | None:
    """The goal of the job this code runs in, as the user's turn gave it (not the instruction its turn is sent with,
    which carries the host's context), or None."""
    job = _jobs.get(_inside_job.get() or "")
    return job.goal if job is not None else None


def note_wall_closing(text: str) -> None:
    """The closing of the job's turn its wall clock cut off (`tool_loop.run_native`): that stop arrives as the
    timeout's cancellation, which carries nothing, so it is kept on the job this code runs in for its report."""
    job = _jobs.get(_inside_job.get() or "")
    if job is not None:
        job.wall_closing = text


@dataclass
class Job:
    job_id: str
    conversation_id: str
    goal: str
    acceptance: list[dict]
    phase: str = "queued"             # queued | running | finished
    step: str | None = None
    outcome: str | None = None        # done | partial | blocked | stopped | out_of_budget
    detail: str | None = None
    # 0.1.43: which limit ended the job, e.g. {"reason": "tool_calls", "used": 80, "limit": 80}.
    budget_stop: dict | None = None
    tool_calls_seen: int = 0
    # A turn the limit ended with no text: what its records show it did, what was blocked and what is left
    # (`BudgetExceeded.closing`). Its report carries it after the budget note.
    closing: str = field(default="", repr=False)
    # The closing of a turn the wall clock cut off (`note_wall_closing`); `closing` takes it when that stop ends the job.
    wall_closing: str = field(default="", repr=False)
    run_id: int | None = None        # its recorded run: the phone reviews the steps by it
    origin: str = "mac"               # "phone": started from the paired iPhone
    # S64-0: whether the goal may carry outside content. A fixed answer (True: nobody knows), or the
    # starting turn's mark, asked again when the job gets its slot (start).
    outside_seen: bool | Callable[[], bool] = field(default=True, repr=False)
    # SUB3: a sub-session's job: the conversation that started it, where its cards are asked.
    parent_id: str | None = None
    # SUB5b: for a job in a sub-session, the top of its chain: whole-app summaries count it as that conversation's.
    commander: str | None = None
    # SUB4: once it ended, whether any of its turns read outside content; None until then, or when it did not end on
    # its own (stopped, failed outside a turn): not known, so it counts as yes. And the files it wrote.
    external_seen: bool | None = None
    files: list[str] = field(default_factory=list)
    # SUB4: a summary turn's reports, each framed as outside content: given to the model after the goal, never stored
    # as the goal (the card and the task show the goal).
    reports: str | None = field(default=None, repr=False)
    # What only the model is told (how a background command ended), after the goal like `reports`: never stored.
    aside: str | None = field(default=None, repr=False)
    wait_told: bool = field(default=True, repr=False)     # a restart while it waits is told of (`_write_down`)
    runs: set[int] = field(default_factory=set, repr=False)       # every run it made, the first to the one at work
    results: dict = field(default_factory=dict)   # check_id -> status
    # INB9-a: its last validation report (codes, the file a check found), for the acceptance sheet.
    report: dict | None = field(default=None, repr=False)
    started_at: float = field(default_factory=time.time)
    task: asyncio.Task | None = field(default=None, repr=False)
    stopped_at: float | None = field(default=None, repr=False)     # by `stop`: any other cancel is the process ending
    begins: bool = field(default=False, repr=False)      # `_run` waits for its first step: a cancel now would leave no end
    erased: bool = field(default=False, repr=False)       # "Erase all" came: a run it begins after that is erased when it ends
    # L7-3: a goal job's spec (`goal_mode.GoalSpec`); None for every other job. Only `start_goal` sets it, from the
    # user's Start: `start_background_work`'s goal string never does.
    goal_spec: object = field(default=None, repr=False)
    # L7-4: the goal row's version when the user resumed it; None for a Start (and every other job).
    goal_resume: int | None = field(default=None, repr=False)
    # L7-6: a goal job's card state: its last verdict, that verdict's receipts, the spend, its status once
    # it ended, and a `/goal pause` waiting for the stop.
    goal_progress: object = field(default=None, repr=False)
    goal_items: dict = field(default_factory=dict, repr=False)
    goal_spend: float | None = field(default=None, repr=False)
    goal_status: str | None = field(default=None, repr=False)
    # L7-5h: a newer goal took over from this one before it ran again (its card never edits; buttons name its id).
    goal_left: bool = field(default=False, repr=False)
    pausing: bool = field(default=False, repr=False)
    # L7-5f: what the user said when they declined one of this job's cards ("don't delete, move them to trash"), last
    # USER_NOTES_MAX. The "was the goal reached" judge reads them: the user changed the goal on the way (L7-7 T11 r2).
    user_notes: list[str] = field(default_factory=list, repr=False)

    def frame(self) -> dict:
        frame = self._frame()
        if self.goal_spec is not None:      # L7-6: only a goal's frame has the key; every other job's is unchanged
            from server.services import goal_mode
            frame["goal_state"] = goal_mode.goal_state(
                self.goal_spec, self.goal_progress, status=self.goal_status or "active", items=self.goal_items,
                finished=self.phase == "finished", spend_usd=self.goal_spend)
            frame["goal_state"]["left"] = self.goal_left
        return frame

    def _frame(self) -> dict:
        return {"type": "job_update", "job_id": self.job_id, "conversation_id": self.conversation_id,
                "goal": self.goal, "phase": self.phase, "step": self.step, "outcome": self.outcome,
                "detail": self.detail, "budget": self.budget_stop, "run_id": self.run_id, "origin": self.origin,
                # A finished job never shows "not checked yet": a check it never reached says so.
                "criteria": [{"id": c["id"], "description": c["description"],
                              "status": self.results.get(c["id"], "not_reached" if self.phase == "finished" else "pending")}
                             for c in self.acceptance if c["id"] != "answer-delivered"]}


_jobs: dict[str, Job] = {}
USER_NOTES_MAX = 5


def note_user_said(note: str) -> None:
    """L7-5f: keep a declined card's note on the job this runs in (`permissions._done`); outside a job, nothing."""
    job = _jobs.get(_inside_job.get() or "")
    if job is not None and note.strip():
        job.user_notes = [*job.user_notes, note.strip()[:500]][-USER_NOTES_MAX:]


def criteria_to_acceptance(criteria: list[dict]) -> list[dict]:
    """Host-drafted criteria → AcceptanceCheck dicts.

    Checkable kinds become deterministic rules; anything else is a non-critical
    model check. `answer-delivered` is always first, so every job has at least
    one non-model check and an empty result can never pass. INB9-a: a `glance` is a
    non-critical human check (👀 on the job's acceptance sheet), at most two; a third and
    later stay model checks the sheet marks as "more than two to look at".
    """
    from server.services.acceptance_sheet import GLANCE, MAX_GLANCES
    from server.services.task_service import ANSWER_DELIVERED
    checks = [dict(ANSWER_DELIVERED)]
    glances = 0
    for index, item in enumerate(criteria[:MAX_CRITERIA], start=1):
        description = " ".join(str(item.get("description") or "").split())[:300]
        if not description:
            continue
        kind, target = item.get("kind"), item.get("target")
        target = target.strip()[:240] if isinstance(target, str) and target.strip() else None
        minimum = item.get("minimum")
        minimum = minimum if isinstance(minimum, int) and not isinstance(minimum, bool) and 1 <= minimum <= 20 else 1
        check = {"id": f"criterion-{index}", "description": description, "evaluator": "model"}
        # 0.1.59: file_saved looks at the disk (a folder the user named, not only files Arslan
        # produced), and sources_read counts local files read as well as web pages.
        if kind == "file_saved" and target:
            check.update(evaluator="deterministic", rule={"kind": "file_saved", "target": target, "minimum": minimum})
        elif kind == "sources_read":
            check.update(evaluator="deterministic", rule={"kind": "sources_read", "minimum": minimum,
                                                          **({"target": target} if target else {})})
        elif kind == "mentions" and isinstance(target, str) and target.strip():
            check.update(evaluator="deterministic", rule={"kind": "text", "contains": [target.strip()[:200]]})
        elif kind == "glance":
            glances += 1
            check.update(id=f"{GLANCE}{index}", **({"evaluator": "human"} if glances <= MAX_GLANCES else {}))
        checks.append(check)
    return checks


def criteria_from_acceptance(acceptance: list[dict]) -> list[dict]:
    """The inverse of criteria_to_acceptance: a finished job's checks back into the
    criteria a follow-up job is started with, so continuing keeps the same standard.
    `answer-delivered` is dropped (every job gets it again)."""
    out = []
    for check in acceptance or []:
        if not isinstance(check, dict) or check.get("id") == "answer-delivered":
            continue
        entry = {"description": str(check.get("description") or "")[:300], "kind": "judgement"}
        rule = check.get("rule") or {}
        if rule.get("kind") in {"artifact", "file_saved"} and rule.get("target"):
            entry.update(kind="file_saved", target=rule["target"])
            if rule.get("kind") == "file_saved" and rule.get("minimum", 1) != 1:
                entry["minimum"] = rule["minimum"]
        elif rule.get("kind") in {"research_sources", "sources_read"}:
            entry.update(kind="sources_read", minimum=rule.get("minimum", 1))
            if rule.get("kind") == "sources_read" and rule.get("target"):
                entry["target"] = rule["target"]
        elif rule.get("kind") == "text" and rule.get("contains"):
            entry.update(kind="mentions", target=rule["contains"][0])
        elif str(check.get("id") or "").startswith("glance-"):     # INB9-a: a glance, also one past the cap
            entry["kind"] = "glance"
        if entry["description"]:
            out.append(entry)
    return out[:MAX_CRITERIA]


def outcome_of(phase: str, results: dict, reason: str | None, *, glances: set | frozenset = frozenset()) -> str:
    """The one word the user sees. Only a task the validator marked succeeded is done, or (INB9-a) one whose only gap
    is a 👀: the task is waiting for nothing but the user's review, its answer was delivered, and the model's own
    criteria hold at least one check that is not a glance, every one of them passed. `answer-delivered` is not one of
    them: a job whose criteria are all glances (the model turned every check into "look at it yourself") stays partial."""
    if phase == "succeeded":
        return "done"
    if phase == "cancelled":
        return "stopped"
    if reason == "task_budget_exhausted":
        return "out_of_budget"
    if (phase == "waiting_user" and reason == "acceptance_review_required" and glances & results.keys()
            and results.get("answer-delivered") == "passed"):
        own = [status for check_id, status in results.items() if check_id != "answer-delivered" and check_id not in glances]
        return "done" if own and all(status == "passed" for status in own) else "partial"
    user_checks = {k: v for k, v in results.items() if k != "answer-delivered"}
    if any(v == "passed" for v in user_checks.values()) and results.get("answer-delivered") == "passed":
        return "partial"
    return "blocked"


def job_glances(job) -> set[str]:
    """A job's checks the user confirms: its human ones and (L7-5e) a goal's checks the judge gave no verdict on."""
    unjudged = set(job.goal_progress.unjudged) if job.goal_progress is not None else set()
    return glances_of(job.acceptance) | unjudged


def glances_of(acceptance) -> set[str]:
    """The ids of a job's 👀 checks: its human ones."""
    return {check.get("id") for check in acceptance or () if isinstance(check, dict) and check.get("evaluator") == "human"}


def jobs_for(conversation_id: str) -> list[Job]:
    return [job for job in _jobs.values() if job.conversation_id == conversation_id]


def active_count() -> int:
    return sum(job.phase != "finished" for job in _jobs.values())


def active() -> list[Job]:
    """Jobs not finished yet, oldest first."""
    return sorted((job for job in _jobs.values() if job.phase != "finished"), key=lambda job: job.started_at)


def unreported() -> list[Job]:
    """SUB4: jobs whose run has not returned yet: running, or finished and still reporting."""
    return [job for job in _jobs.values() if job.task is not None and not job.task.done()]


def live() -> set[str]:
    return {job.job_id for job in unreported()}


def live_runs() -> set[int]:
    """The runs of these jobs, and the runs that started them."""
    return {run for job in unreported() for run in (*job.runs, started_by(job.job_id)) if run is not None}


def forget(runs: set[int]) -> None:
    """These runs' details were erased: their finished jobs, whose goal can be a tool's text (a `/goal`'s is typed), leave
    the list."""
    over = _jobs.keys() - live()
    for job_id in [job_id for job_id in over if _jobs[job_id].goal_spec is None
                   and {*_jobs[job_id].runs, started_by(job_id)} & runs]:         # it may never have begun
        del _jobs[job_id]


def sub_session_turns(conversation_id: str) -> set[asyncio.Task]:
    """SUB5b (card, rule 3): a sub-session's background turns not over yet. A message typed in its window waits for
    them (`ws.arslan`), as one typed during a chat turn does; an ordinary conversation's jobs never hold it up."""
    return {job.task for job in unreported() if job.conversation_id == conversation_id and job.parent_id}


async def start(conversation_id: str, goal: str, criteria: list[dict], *,
                outside_seen: bool | Callable[[], bool], origin: str = "mac", parent_id: str | None = None,
                reports: str | None = None, aside: str | None = None, by_run: int | None = None,
                wait_told: bool = True) -> Job:
    """S64-0: the job runs in a clean context, but its goal is someone's words, and every caller
    says whether they may carry outside content. A turn passes `untrusted.turn_so_far()`, asked
    when the job gets its slot: a queued job reads the history after that turn may have read more.
    The phone passes False (the user's own words), an accepted Inbox proposal True (text Arslan
    put together). SUB3: `parent_id` makes it a sub-session's job (`sub_sessions.start`). SUB4: `reports` makes it a
    summary turn (`sub_sessions`), its id marked so its spend counts in its tree after a restart too. SUB5b: any job
    in a sub-session is the sub-session's, whoever starts it (an accepted Inbox follow-up): its parent is read from
    the stored kind (`sub_sessions.placement`). `by_run`: the run this is started for, None when a person or the app
    starts it; from `execution_context` or that run's own record, never from a text. `goal` is shown to the user as it
    is, so what only the model is to read goes in `aside`."""
    _goal(goal)                     # refused before the placement read writes anything
    from server.services import sub_sessions
    placed = await sub_sessions.placement(conversation_id)
    return start_placed(conversation_id, goal, criteria, placed, outside_seen=outside_seen, origin=origin,
                        parent_id=parent_id, reports=reports, aside=aside, by_run=by_run, wait_told=wait_told)


def _goal(goal: str) -> str:
    goal = " ".join(goal.split())[:4000]
    if not goal:
        raise ValueError("background_goal_required")
    return goal


def start_placed(conversation_id: str, goal: str, criteria: list[dict], placed: tuple[str | None, str | None], *,
                 outside_seen: bool | Callable[[], bool], origin: str = "mac", parent_id: str | None = None,
                 reports: str | None = None, aside: str | None = None, by_run: int | None = None,
                 wait_told: bool = True) -> Job:
    """`start` once its `sub_sessions.placement` is read. Not async, so nothing can come between a caller's last
    check and the job's registration: SUB5a's `sub_sessions.start` reads the placement, checks the stop, then calls
    this, so a stop either refuses it or finds its job (`stop_tree`)."""
    from server.services import sub_sessions
    goal = _goal(goal)
    if sub_sessions.taken_back(by_run):         # also the turn that a command's end wakes
        raise sub_sessions.SubSessionError("sub_session_stopped")
    stored_parent, commander = placed
    kind = sub_sessions.SUMMARY_JOB if reports is not None else "job-" if by_run is None else f"{BY_RUN}{by_run}-"
    job = Job(job_id=f"{kind}{uuid.uuid4()}",
              conversation_id=conversation_id, goal=goal, acceptance=criteria_to_acceptance(criteria),
              origin="phone" if origin == "phone" else "mac",
              outside_seen=True if outside_seen is None else outside_seen,   # None: nobody knows
              parent_id=parent_id or stored_parent, commander=commander, reports=reports, aside=aside,
              wait_told=wait_told)
    return _begin(job)


def _begin(job: Job) -> Job:
    _forget_old_finished()
    _jobs[job.job_id] = job
    app_events.note("job_queued", ref=job.job_id, conversation_id=job.conversation_id)
    # A clean context: the job must not inherit the starting turn's task,
    # budget, memory lease or save authority.
    job.begins, job.task = True, asyncio.get_running_loop().create_task(_run(job), context=contextvars.Context())
    _emit(job)
    return job


def start_goal(conversation_id: str, task_id: str, spec, *, origin: str = "mac", resume: int | None = None,
               left: bool = False) -> Job:
    """L7-3: the user pressed Start goal (or sent `/goal start`): the goal's not-started row runs as a job, its id
    the row's, its acceptance the goal's checks. The objective is the user's own words (S64-0: False). L7-4:
    `resume` (the row's version) re-queues a goal the user resumed: the same row, a fresh budget of its tier,
    its saved progress carried; that progress is earlier output, so the job starts as having read outside content."""
    from server.services import goal_mode
    job = Job(job_id=task_id, conversation_id=conversation_id, goal=_goal(spec.objective),
              acceptance=goal_mode.acceptance(spec), origin="phone" if origin == "phone" else "mac",
              outside_seen=resume is not None, goal_spec=spec, goal_resume=resume, goal_left=left)
    return _begin(job)


def goal_round(record, items: dict, budget) -> None:
    """L7-6: a goal round's verdict, recorded, reaches the card of the goal job this code runs in."""
    job = _jobs.get(_inside_job.get() or "")
    if job is None or job.goal_spec is None:
        return
    job.goal_progress, job.goal_items = record, dict(items)
    job.goal_spend = round(budget.usd, 4) if budget.usd else None
    _emit(job)


def goal_job(task_id: str) -> Job | None:
    """L7-3: the goal's job while it is queued or running, else None."""
    job = _jobs.get(task_id)
    return job if job is not None and job.goal_spec is not None and job.phase != "finished" else None


KEEP_FINISHED = 50


def _forget_old_finished() -> None:
    """Finished jobs stay answerable by `background_status` for a while; the
    record of what they did is their task row and result message, not this map."""
    finished = [job_id for job_id, job in _jobs.items() if job.phase == "finished"]
    for job_id in finished[:max(0, len(finished) - KEEP_FINISHED + 1)]:
        del _jobs[job_id]


def stop(conversation_id: str, job_id: str) -> bool:
    job = _jobs.get(job_id)
    if job is None or job.conversation_id != conversation_id or job.phase == "finished" or job.task is None:
        return False
    now = time.monotonic()
    if job.stopped_at is None or now - job.stopped_at > STOP_AGAIN_S:
        job.stopped_at = now
        if not job.begins:                      # `_run` sees it as it begins
            job.task.cancel()
    return True


def _emit(job: Job) -> None:
    run_registry.make_emit(job.conversation_id)(job.frame())


def _job_sink(job: Job, downstream, *, counts_steps: bool = True):
    """`counts_steps=False` for the task's outer sink: each event of the turn also passes the turn's own sink
    first, so counting in both made "144 steps" of 72 calls."""
    def sink(event: dict) -> None:
        kind = event.get("type")
        if kind in {"stream_start", "stream_chunk", "stream_restart", "stream_end", "run_cancelled", "task_state"}:
            # Never typed into the chat while the user talks, and never mistaken
            # for the conversation's own turn state: the job_update card says it.
            return
        if job.run_id is None:
            from server.services import execution_context
            job.run_id = execution_context.current_run_id()
        if kind == "tool_call" and counts_steps:
            job.tool_calls_seen += 1
        if kind == "tool_call" and event.get("tool"):
            # "run_command npm test", not just "run_command": the phone shows this line.
            step = " ".join(part for part in (event["tool"], event.get("target")) if part)
            if job.step != step:
                job.step = step
                _emit(job)
        downstream(event)
    return sink


async def _write_down(job: Job) -> None:
    """Before the job waits for a slot: its task row, by which the next start tells of it if this process goes first
    (`report_interrupted`). A goal has its row already, which says it is not started, or where it stopped."""
    from server.services import task_service
    try:
        await task_service.record_waiting(job.job_id, job.conversation_id, job.goal, job.acceptance)
    except Exception as exc:  # noqa: BLE001 — the job runs all the same
        logger.warning("background job %s waits unrecorded: %s", job.job_id, getattr(exc, "code", type(exc).__name__))


async def _never_began(job: Job) -> None:
    from server.services import task_service
    try:
        await asyncio.wait({task_service.forget_waiting(job.job_id)}, timeout=FORGET_WAIT_S)
    except asyncio.CancelledError:              # it goes on by itself, and logs a failure
        pass


async def _run(job: Job) -> None:
    from server.orchestrator import untrusted
    global _slots, _line
    job.begins = False
    if _slots is None:
        _slots = asyncio.Semaphore(MAX_CONCURRENT)
    if _line is None:
        _line = asyncio.Lock()
    token = _inside_job.set(job.job_id)
    from server.services import terminal_exec
    terminal_exec.PYCACHE_APART.set(job.goal_spec is not None)    # L7-5: this job's task only (its own context)
    final_text, phase, reason, cut = "", "failed", "task_execution_failed", False
    try:
        if job.stopped_at is not None:
            raise asyncio.CancelledError
        if job.goal_spec is None:
            async with _line:
                if job.wait_told:
                    await _write_down(job)
            if job.stopped_at is not None:      # a second stop can end that write with the database's own error
                raise asyncio.CancelledError
        async with _slots:
            job.phase = "running"
            app_events.note("job_started", ref=job.job_id, conversation_id=job.conversation_id)
            if job.goal_spec is not None:   # L7-6: a resumed goal's card shows its round and receipts so far
                from server.services import goal_command
                try:
                    job.goal_progress, job.goal_items, _ = await goal_command.saved(job.job_id)
                except Exception as exc:  # noqa: BLE001 — the card shows round 0 until the first verdict
                    logger.warning("goal %s progress not read: %s", job.job_id, type(exc).__name__)
            _emit(job)
            if callable(job.outside_seen):                # S64-0: ask the starting turn, now
                job.outside_seen = bool(job.outside_seen())
            # each of its turns starts from it; NET-a: with the sites its goal, its criteria (the model reads them too)
            # and a summary turn's reports name, which else would be unknown at the proxy here, and pass. A site the
            # user typed here, in a `/goal` too, stays allowed (`net_policy._named`)
            brought = (job.goal, json.dumps(job.acceptance, ensure_ascii=False, default=str), job.reports, job.aside)
            with untrusted.carried(job.outside_seen, text="\n\n".join(filter(None, brought))) as run:
                final_text, phase, reason = await _execute(job)
            job.outside_seen = run["seen"]          # S64-0b: or one of its turns read outside content
            job.external_seen = bool(run["seen"])   # SUB4: only a job that ended on its own is believed
    except asyncio.CancelledError:
        phase, reason, cut = "cancelled", None, job.stopped_at is None      # by nobody: the server is ending
    except Exception as exc:  # noqa: BLE001 — a job failure is reported, never raised into the loop
        logger.warning("background job %s failed: %s %s", job.job_id, type(exc).__name__,
                       getattr(exc, "code", ""))
    finally:
        _inside_job.reset(token)
        from server.registry import hands_tools
        hands_tools.forget_job(job.job_id)      # approvals never outlive their job
        if job.goal_spec is None and not job.runs and (job.stopped_at is not None or phase != "cancelled"):
            await _never_began(job)
        outcome = outcome_of(phase, job.results, reason, glances=job_glances(job))
        # Judged before the job reads as finished, so nothing shows "done" in between.
        if outcome == "done" and job.stopped_at is None and await _goal_not_reached(job, final_text):
            outcome, reason = "blocked", "goal_not_reached"
        if job.stopped_at is not None:          # wherever the stop landed: after the work too, whose answer is still posted
            phase, reason, outcome = "cancelled", None, "stopped"
        if job.goal_spec is not None:
            phase, reason = await _goal_ended(job, phase, reason)
            from server.services import goal_mode
            job.goal_status = goal_mode.status_of(phase, reason)
        job.phase = "finished"
        job.outcome = outcome
        app_events.note("job_ended", word="cut" if cut else outcome, ref=job.job_id, conversation_id=job.conversation_id)
        job.detail = reason or job.detail
        try:
            _emit(job)
            # A sub-session's result is posted in its own conversation only; its parent hears of it framed, in one
            # summary turn (SUB4).
            posted = await _report(job, final_text)
            if job.goal_spec is not None:
                await _goal_posted(job.job_id)
            if job.reports is None:         # SUB4: a summary's done is not the commander accepting the work
                await _report_to_project(job)
            if job.parent_id:
                await _sub_session_ended(job, posted)
        finally:
            # Last: bookkeeping nobody waits on (CI 38293278888 — a job stopped mid-write left its
            # interrupted transaction holding SQLite's write lock until the garbage collector freed
            # it, and this delete waited the 5 s busy timeout for it before the job read finished;
            # since PR 2c the cancel rolls it back, server/db/session.py). And never skipped,
            # whatever the reporting raised: a job id never comes back, so the rows would only wait
            # for the next boot or the store's 24-hour prune.
            await _forget_task_grants(job)


async def _goal_ended(job: Job, phase: str, reason: str | None) -> tuple[str, str | None]:
    """L7-6: a goal `/goal pause` stopped waits as paused, which Resume re-queues; any other end stays as it was."""
    if not job.pausing or phase != "cancelled":
        return phase, reason
    from server.services.task_repository import repository

    async def pause():
        async with repository() as repo:
            await repo.pause_goal(job.job_id)
    try:
        await uncut(pause())                    # a second stop doesn't leave it between the two
        return "waiting_user", "goal_paused"
    except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 — not paused: it stays stopped, as Stop leaves it
        logger.warning("goal %s not paused: %s", job.job_id, type(exc).__name__)
        return phase, reason


async def _goal_posted(task_id: str) -> None:
    """L7-4: recorded after the post, so a quit between a goal's "complete" and its post is posted on boot."""
    from server.services.task_repository import repository
    try:
        async with repository() as repo:
            await repo.mark_goal_posted(task_id)
    except Exception as exc:  # noqa: BLE001 — a missing mark only means the boot pass posts it again
        logger.warning("goal %s post not recorded: %s", task_id, type(exc).__name__)


async def _forget_task_grants(job: Job) -> None:
    """0.1.61: what the user allowed "for this task" ends with the job, however it ended (done,
    failed, stopped, cancelled) — after it reads finished and is reported, and also when the
    reporting raised. The conversation's grants stay. A job given none touches no database here
    (`permissions.forget_task`); one that cannot be written now leaves its rows to the next boot
    (`permissions.forget_every_task_grant`) or the store's 24-hour prune."""
    from server.services import permissions
    try:
        await permissions.forget_task(job.job_id)
    except Exception as exc:  # noqa: BLE001 — the job's own result is still reported
        logger.warning("background job %s task grants not forgotten: %s", job.job_id, type(exc).__name__)


async def _report_to_project(job: Job) -> None:
    """0.1.56 §4.4: a job in a conversation handed a project checkpoint ticks it when done."""
    try:
        from server.services import project_evidence
        await project_evidence.job_finished(job.conversation_id, job.job_id, job.goal, job.outcome or "")
    except Exception as exc:  # noqa: BLE001 — bookkeeping; the job's own result is already posted
        logger.warning("background job %s not reported to its project: %s", job.job_id, type(exc).__name__)


async def _sub_session_ended(job: Job, text: str) -> None:
    try:
        from server.services import sub_sessions
        sub_sessions.ended(job, text)
    except Exception as exc:  # noqa: BLE001 — bookkeeping; the job's own result is already posted
        logger.warning("background job %s not reported to its parent: %s", job.job_id, type(exc).__name__)


async def _goal_not_reached(job: Job, text: str) -> bool:
    """A job with no checks of its own is "done" as soon as it answers, also when the answer says
    it could not do it (seen 2026-10-04: "复制没做成" under a green check). The judge reads the goal
    and the answer (with what the user said on the job's cards, L7-5f: then as `job.accomplished.noted`); only a
    confident "no" changes the word, and no answer leaves it as it was. A stop ends the judging, not the job (`_run`).
    A job with its own checks was judged by them already."""
    if any(check.get("id") != "answer-delivered" for check in job.acceptance) or not text.strip():
        return False
    from server.services import judgment
    point, facts = (("job.accomplished.noted", {"goal": job.goal, "answer": text, "user_notes": list(job.user_notes)})
                    if job.user_notes else ("job.accomplished", {"goal": job.goal, "answer": text}))
    try:
        verdict = await judgment.judge(point, facts,
                                       ref=job.job_id, conversation_id=job.conversation_id, run_id=job.run_id)
    except asyncio.CancelledError:
        return False
    return verdict is not None and goal_missed(verdict.answer, verdict.probability)


def goal_missed(answer: bool | None, probability: float | None) -> bool:
    """Whether the judge's answer on "was the goal reached" turns a done into blocked. Also read from
    its recorded row (the phone's task results, phone_stats), so the two can't disagree.

    The judge is asked for p = P(yes), but the same model also answers "false, 0.99" meaning
    "sure it is no" (the ledger has both; the device run of 2026-10-05 was the latter and left a
    failed copy "done"). A "no" counts when it is decisive either way; near 0.5 it is unsure."""
    if answer is None or answer or probability is None:
        return False
    from server.services import judgment
    threshold = judgment.REGISTRY["job.accomplished"].threshold
    return probability <= 1 - threshold or probability >= threshold


async def _execute(job: Job) -> tuple[str, str, str | None]:
    from server.orchestrator import arslan, untrusted
    from arslan.execution_budget import BudgetExceeded, run_budget
    from server.db import session as db_session
    from server.services import (approvals, execution_context, host_run, permissions, personal_context, settings_service,
                                 steering, sub_sessions, task_context, task_service, tool_outputs)
    from server.services.task_repository import repository
    async with db_session.AsyncSessionLocal() as db:
        tier = await settings_service.background_job_budget(db)
    ctx = await task_context.load(job.conversation_id, user_message=job.goal)
    ctx = replace(ctx, task_id=job.job_id, run_id=f"job-{job.job_id}")    # SUB5c: `sub_folder` kept from the load
    # SUB3: a sub-session's cards are asked in its parent's conversation, and answered for the sub-session.
    confirmations = approvals.JobConfirmations(job.conversation_id, job_id=job.job_id,
                                               **({"ask_in": job.parent_id} if job.parent_id else {}))
    downstream = run_registry.make_emit(job.conversation_id)
    output, cut = None, False

    async def function(conversation_id, instruction, emit):
        nonlocal output

        async def body(sink):
            job.run_id = job.run_id or execution_context.current_run_id()       # also of one that calls no tool
            job.runs.add(execution_context.current_run_id())
            if job.erased:
                tool_outputs.wait(job.runs)
            if job.reports is not None:                  # SUB5a: also here, when it waited unrecorded
                await sub_sessions.summing(job.job_id)
            goal = instruction
            if job.parent_id and job.outside_seen is not False:
                goal = untrusted.wrap_external(goal)     # SUB3: a brief that may carry outside content, framed
            if job.reports is not None:
                goal = f"{goal}\n\n{job.reports}"       # SUB4: a summary turn's reports, framed each
            if job.aside:
                goal = f"{goal}\n\n{job.aside}"
            runtime = task_service.current()
            try:
                return await arslan.background_body(conversation_id, goal, _job_sink(job, sink), confirmations,
                                                    **({"sub_session": True} if job.parent_id else {}),
                                                    **({"goal_spec": job.goal_spec, "steer_key": job.job_id}
                                                       if job.goal_spec is not None else {}))
            finally:
                if runtime is not None:                  # SUB4: what it wrote, for its report
                    job.files = list(dict.fromkeys((*job.files, *sub_sessions.files_written(runtime.trace))))
                    if runtime.limit_reason == "output_cut":     # file saved, last reply cut: the card says so
                        job.detail = "output_cut"
        output = await host_run.execute(conversation_id, instruction, emit, body, announce=False)
        return output

    # 0.1.61: everything the job asks (permissions.decide, Hands too) asks on its own card surface.
    with personal_context.bind(ctx), desktop_status.working(job.conversation_id, title=job.goal, kind="job",
                                                                     job_id=job.job_id), \
            permissions.asking_with(confirmations.asker):
        goal_row = {"_goal_row": job.job_id} if job.goal_spec is not None else {}
        if goal_row:
            steering.open_box(job.job_id)       # L7-3: `/goal note` steers it under its own key (K9b)
        try:
            output = await task_service.run_turn(function, job.conversation_id, job.goal,
                                                 _job_sink(job, downstream, counts_steps=False),
                                                 _driver={"kind": "background", **({"goal": True} if goal_row else {})},
                                                 _acceptance=job.acceptance, _budget=run_budget(tier),
                                                 **goal_row, **({"_goal_resume": (job.goal_resume,
                                                                                 job.goal_spec.objective)}
                                                                if job.goal_resume is not None else {}))
        except asyncio.CancelledError:
            cut = True                          # the task's row knows whether its work had ended by then
        except Exception as exc:  # noqa: BLE001 — the task row records the failure; read it below
            logger.exception("background job %s execution raised %s %s", job.job_id, type(exc).__name__,
                             getattr(exc, "code", ""))
            output = None
            # Only the stop that ends the job brings its closing: a budget stop on itself, a wall-clock stop (a
            # TimeoutError) by the turn it cut off. Anything else, or one with none, never keeps an older one.
            job.closing = (exc.closing if isinstance(exc, BudgetExceeded)
                           else job.wall_closing if isinstance(exc, TimeoutError) else "")
        finally:
            if goal_row:
                steering.close_box(job.job_id)  # a note it never read goes back to the job's own queue

    async def ended():
        async with repository() as repo:
            row = await repo.get(job.job_id)
            if cut and (output is None or row.phase in {"running", "verifying", "cancelled"}):
                raise asyncio.CancelledError
            if row.phase == "queued":           # its start was refused: this is still the row it waited under
                return "", "failed", "task_execution_failed"
            for result in row.results or ():
                job.results[result.get("check_id")] = result.get("status")
            if row.results:
                from server.services import task_validation
                job.report = await task_validation.latest_report(repo, row)
            job.budget_stop = budget_stop_of(row.budget or {}, pause_reason=row.pause_reason, tier=tier) or job.budget_stop
            text = output if isinstance(output, str) else (output or {}).get("final") if isinstance(output, dict) else ""
            return text or "", row.phase, row.pause_reason
    return (await uncut(ended()))[0]            # a stop from here on doesn't lose the answer (`_run`)


_COUNTED = ("model_requests", "tool_calls", "tokens")
_CLOCK_LAG_S = 60.0      # a wall-clock stop's saved count may lag the clock by this much (its last checkpoint)


def _reached(budget: dict) -> dict | None:
    """L7-5i: the limit the budget's own counts reached, a hard one always before a soft one: a counted hard limit;
    the hard wall clock (time used within `_CLOCK_LAG_S` of it: None here, the caller's wall-clock stop); then a
    counted soft limit, the soft wall time. None when none was reached."""
    used, hard, soft = budget.get("used") or {}, budget.get("limits") or {}, budget.get("soft_limits") or {}

    def counted(limits: dict) -> dict | None:
        for key in _COUNTED:
            limit, count = limits.get(key), used.get(key)
            if isinstance(limit, (int, float)) and isinstance(count, (int, float)) and count >= limit:
                return {"reason": key, "used": count, "limit": limit}
        return None
    if (stop := counted(hard)) is not None:
        return stop
    wall, soft_wall, hard_wall = used.get("wall_seconds"), soft.get("wall_seconds"), hard.get("wall_seconds")
    timed = all(isinstance(v, (int, float)) for v in (wall, hard_wall))
    if timed and wall >= hard_wall - _CLOCK_LAG_S:
        return None                     # the hard clock fired, whatever soft count came before it
    if (stop := counted(soft)) is not None:
        return {**stop, "soft": True}
    if timed and isinstance(soft_wall, (int, float)) and wall >= soft_wall:
        return {"reason": "wall_seconds", "used": round(wall), "limit": round(soft_wall), "soft": True}
    return None


def budget_stop_of(budget: dict, *, pause_reason: str | None, tier: str) -> dict | None:
    """What a job card says about the limit that stopped it, or None."""
    from arslan.execution_budget import STOP_REASONS
    reason = budget.get("stop_reason")
    if not reason and pause_reason == "task_budget_exhausted":
        # L7-5i (L7-7 r3, T20): a goal that wrapped up at a soft limit records no stop reason either; it said
        # "wall_seconds 2700/2700" for a run of 335 s that stopped at 81 of 80 tool calls. Name the limit the snapshot
        # reached, with its real count; a clock stop whose saved count lags is still the wall clock.
        reached = _reached(budget)
        if reached is not None:
            return {**reached, "tier": tier}
        reason = "wall_seconds"   # asyncio.timeout ends the turn without recording a stop reason
    if reason not in STOP_REASONS:      # none, or a stored one that names no limit: the card says it without counts
        return None
    # A stop reason means that limit was reached; the last saved checkpoint
    # can lag the final count, so never show less than the limit.
    limit = (budget.get("limits") or {}).get(reason)
    used = (budget.get("used") or {}).get(reason) or 0
    if isinstance(limit, (int, float)):
        used = max(used, limit)
        if reason == "wall_seconds":
            used, limit = round(used), round(limit)
    return {"reason": reason, "used": used, "limit": limit, "tier": tier}


async def _report(job: Job, text: str) -> str:
    """Post the result, tell the shell, offer voice mode one line. Best-effort. Returns what was posted."""
    from server.orchestrator import memory, untrusted
    from server.ws import protocol
    body = text.strip()
    glances = 0
    try:
        if not body and job.outcome == "out_of_budget":
            body = await _budget_note(job)
            if job.closing:             # never empty of what the run did: the host's closing from its records
                body = f"{body}\n\n{job.closing}"
        if body:   # a stopped or empty job is shown by its card alone, never by a filler message
            # INB9-a: the acceptance sheet ends the same one message; a summary turn's has none (its commander's
            # sub-sessions each posted their own). What the commander hears of a sub-session stays its answer.
            shown, glances = (body, 0) if job.reports is not None else await _sheet_or_answer(job, body)
            # S64-0b: what may carry outside content (the result, or the budget note naming the goal)
            # reaches later turns framed; the user sees it as written. Only a job known clean is not.
            framed = untrusted.job_result(shown) if job.outside_seen is not False else None
            message_id = await memory.add_message(job.conversation_id, "arslan", framed or shown,
                                                  display_content=shown if framed else None, job_outcome=job.outcome,
                                                  run_id=job.run_id)
            run_registry.make_emit(job.conversation_id)(protocol.message(message_id, shown, "arslan") | {
                "job_id": job.job_id, "outcome": job.outcome, "run_id": job.run_id, **await _made(job)})
    except Exception as exc:  # noqa: BLE001
        logger.warning("background job %s result not posted: %s", job.job_id, type(exc).__name__)
    if not job.parent_id:     # SUB5b: a sub-session's end is told once, by its commander's summary turn
        desktop_status.push("turn_finished", conversation_id=job.conversation_id,
                            outcome={"done": "ok", "stopped": "cancelled"}.get(job.outcome, "needs_review"),
                            title=job.goal, summary=body or None, work="job", glance=glances or None)
    run_registry.make_emit(job.conversation_id)({"type": "job_spoken", "job_id": job.job_id,
                                                 "outcome": job.outcome, "goal": job.goal[:200]})
    return body


async def _made(job: Job) -> dict:
    """The files, pictures and footer of a job's result, as a reload shows them (`reply_extras`). Without them when they
    can't be read: the result is posted either way."""
    from server.db import session as db_session
    from server.ws import arslan as ws_arslan
    if job.run_id is None:
        return {}
    try:
        async with db_session.AsyncSessionLocal() as db:
            return (await ws_arslan.reply_extras(db, [job.run_id])).get(job.run_id, {})
    except Exception as exc:  # noqa: BLE001
        logger.warning("what background job %s made is not shown live: %s", job.job_id, type(exc).__name__)
        return {}


async def _sheet_or_answer(job: Job, body: str) -> tuple[str, int]:
    """INB9-a (#900 review): the sheet never drops the answer. A sheet that cannot be made (a render or locale
    error) is logged and the answer is posted alone, with no 👀 counted."""
    try:
        return await _with_sheet(job, body)
    except Exception as exc:  # noqa: BLE001 — the answer is posted either way
        logger.warning("background job %s acceptance sheet not added: %s", job.job_id, type(exc).__name__)
        return body, 0


async def _with_sheet(job: Job, body: str) -> tuple[str, int]:
    """The result with its acceptance sheet after it, and how many 👀 it holds. A sub-session's job has no criteria
    of its own: its sheet is its answer and the files it wrote."""
    from server.services import acceptance_sheet, runtime_messages
    files = job.files if job.parent_id else ()
    if not files and job.acceptance and all(
            check.get("id") == acceptance_sheet.ANSWER and job.results.get(check.get("id")) == "passed"
            for check in job.acceptance):
        return body, 0          # only "an answer was delivered", and it was: the answer itself says so, no sheet
    sheet = acceptance_sheet.render(job.acceptance, job.results, job.report, await runtime_messages.selected_locale(),
                                    files=files)
    glances = len(acceptance_sheet.columns(job.acceptance, job.results, job.report)[1])
    return (f"{body}\n\n{sheet}" if sheet else body), glances


async def _budget_note(job: Job) -> str:
    """Plain words for a job the budget ended. Counts only, no tool output is quoted. It names the
    goal, which may carry outside content (S64-0), so _report frames it like a result."""
    from server.services import runtime_messages
    locale = await runtime_messages.selected_locale()
    stop = job.budget_stop or {}
    what = runtime_messages.render(f"budget_{stop.get('reason', 'tokens')}", locale)
    return runtime_messages.render("job_out_of_budget", locale, goal=job.goal[:200], what=what,
                                   used=stop.get("used", "?"), limit=stop.get("limit", "?"),
                                   steps=job.tool_calls_seen)


async def report_interrupted() -> int:
    """Boot pass, after `task_service.recover_interrupted`: jobs never survive a
    restart (they live in this process). Each one the restart cut short is
    closed as cancelled and its conversation is told, once, in plain words —
    a job that silently vanished would look like it was still coming. One that still
    waited for its slot (`_write_down`) is told that it had not begun. None is started
    again. SUB5a: then each sub-session's parent that was still waiting is told
    (`sub_sessions.report_restart`)."""
    from server.services import sub_sessions
    try:
        return await _report_interrupted_jobs()
    finally:
        try:
            await _post_completed_goals()
        finally:
            await sub_sessions.report_restart()


async def _report_interrupted_jobs() -> int:
    from sqlalchemy import select

    from arslan.companion.memory import MemoryError
    from server.db import session as db_session
    from server.db.models import CompanionTask, TaskAttempt
    from server.orchestrator import memory, untrusted
    from server.services import runtime_messages
    from server.services.task_repository import repository
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(select(CompanionTask).where(
            CompanionTask.phase == "waiting_user", CompanionTask.pause_reason == "process_interrupted"))).scalars().all()
        # L7-4: never a goal row: it stays interrupted, nothing cancels it, and the user resumes it (Q5).
        targets = [(row.id, row.owner_id, row.conversation_id) for row in rows
                   if ((row.privacy or {}).get("driver") or {}).get("kind") == "background"
                   and (row.privacy or {}).get("driver", {}).get("goal") is not True]
    if not targets:
        return 0
    locale = await runtime_messages.selected_locale()
    for task_id, owner_id, conversation_id in targets:
        async with repository() as repo:
            row = await repo.get(task_id, owner_id=owner_id)
            goal = (await repo.spec(row)).instruction[:200]
            began = await repo.db.get(TaskAttempt, row.attempt_id) is not None
            await repo.cancel(task_id, owner_id=owner_id, reason="process_interrupted")   # INB7: not the user's cancel
        # S64-0b: the note names the goal, and nothing here knows whether it carries outside content.
        note = runtime_messages.render("job_interrupted" if began else "job_not_begun", locale, goal=goal)
        try:
            await memory.add_message(conversation_id, "arslan", untrusted.job_result(note), display_content=note,
                                     job_outcome="interrupted")
        except MemoryError:     # #910 review: its conversation was deleted while the job ran on; nobody to tell
            continue
        desktop_status.push("turn_finished", conversation_id=conversation_id, outcome="needs_review", title=goal,
                            summary=note, work="job")
    return len(targets)


async def _post_completed_goals() -> int:
    """L7-4, boot: a goal that succeeded but whose result this attempt never posted (a quit in between) is posted
    now, once: its last answer, or a host line, with its acceptance sheet, from the row and never the transcript."""
    from sqlalchemy import select
    from server.db import session as db_session
    from server.db.models import CompanionTask, Run, TaskAttempt
    from server.services import goal_mode, runtime_messages, task_validation
    from server.services.task_repository import repository
    async with db_session.AsyncSessionLocal() as db:
        rows = [row for row in (await db.scalars(select(CompanionTask).where(CompanionTask.phase == "succeeded"))).all()
                if (row.privacy or {}).get("driver") == {"kind": "background", "goal": True}
                and row.privacy.get("goal_posted") != row.attempt_id]
    for row in rows:
        try:
            spec = goal_mode.GoalSpec.model_validate(row.privacy["goal_spec"])
            job = Job(job_id=row.id, conversation_id=row.conversation_id, goal=_goal(spec.objective),
                      acceptance=goal_mode.acceptance(spec), phase="finished", outcome="done", goal_spec=spec,
                      results={item.get("check_id"): item.get("status") for item in row.results or ()})
            async with repository() as repo:
                job.report = await task_validation.latest_report(repo, row)
                attempt = await repo.db.get(TaskAttempt, row.attempt_id)
                text = await repo.db.scalar(select(Run.final_output).where(
                    Run.id.in_(attempt.run_ids if attempt else []), Run.kind != "worker").order_by(Run.id.desc()))
            await _report(job, text or runtime_messages.render(
                "goal_complete", await runtime_messages.selected_locale(), objective=spec.objective[:200]))
            await _goal_posted(row.id)
        except Exception as exc:  # noqa: BLE001 — one goal's post never keeps the others or the boot back
            logger.warning("goal %s result not posted on boot: %s", row.id, type(exc).__name__)
    return len(rows)


def _reset_for_tests() -> None:
    global _slots, _line
    for job in _jobs.values():
        if job.task is not None and not job.task.done():
            job.task.cancel()
    _jobs.clear()
    _slots = _line = None
