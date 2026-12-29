"""What the Arslan Bridge reads for a paired iPhone beyond the plain lists (mobile bridge §5.3):
a run's steps for quick review, each conversation's kind and state, today's activity, and
starting or stopping a task from the phone. Pure shaping over the database, the run recorder
and the job registry; the HTTP routes are in server/api/phone.py.
"""
from __future__ import annotations

import difflib
import json
import time
from datetime import UTC, datetime
from pathlib import PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from server.db.models import ArslanMessage, Run, RunStep, ScheduledTask
from server.services import artifact_store, background_jobs, conversation_seen, desktop_status, run_registry, turn_failures, turn_journal

#: A file travels to the phone inside one CloudKit record (protocol §4.6).
PHONE_FILE_MAX = 20 * 1024 * 1024
STEPS_SHOWN = 40                # the newest steps of a run; `total` says how many there were
DIFF_LINES = 160                # lines of one change sent to the phone
CONTEXT = 2                     # unchanged lines kept around a change
PREVIEW = 80
#: The history body the phone gets in one envelope, as compact UTF-8 JSON. The design asked for
#: 700 KB, but the Bridge seals the whole envelope (ChaCha20-Poly1305, then base64 inside the
#: packet JSON: about 4/3 of it) into one CloudKit record capped at 800,000 bytes
#: (Wire.maxSealedBytes), so a 700 KB body could never be sent. 560 KB leaves room for the
#: envelope, the headers and JSONSerialization's escaped slashes.
HISTORY_BUDGET = 560_000


def iso(moment) -> str:
    """The protocol's timestamps: UTC, whole seconds, "Z" (rows are stored as naive UTC)."""
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment)
    if moment is None:
        return "1970-01-01T00:00:00Z"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def one_line(text: str | None, limit: int = PREVIEW) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


# ------------------------------------------------------------------ files

def file_reference(item: dict) -> dict | None:
    """One run artifact as the phone's file reference (`file.offer` body); None when it is too
    big to travel. The id is the artifact's own filename (`run_<id>_<uuid>_<name>`)."""
    size = item.get("bytes")
    if not isinstance(size, int) or size > PHONE_FILE_MAX:
        return None
    filename = item["filename"]
    return {"id": filename, "name": PurePosixPath(item.get("title") or filename).name or filename,
            "size": size, "mime_type": item.get("media_type") or "application/octet-stream",
            "sha256": item["sha256"]}


def artifact_counts() -> dict[int, int]:
    """Files per run, from one pass over the artifact folder: what `run_files` offers (BR2, ①iOS
    review of #463), so one file written three times counts once and a file too big to travel
    is not counted."""
    return {run_id: sum(1 for item in items if file_reference(item))
            for run_id, items in artifact_store.artifacts_by_run(None, per_run=None).items()}


def run_files(run_id: int | None) -> list[dict]:
    if not run_id:
        return []
    # BR2: one offer per file, its last version (a file written three times was offered three times).
    # A picture a connected server's tool returned is not offered: the phone would show it as a file Arslan made.
    made = artifact_store.final_versions(artifact_store.deliverables(artifact_store.list_artifacts(run_id)))
    return [ref for ref in map(file_reference, made) if ref]


# ------------------------------------------------------------------ history in one envelope

def _json_size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def fit_history(conversation_id: str, messages: list[dict], details: dict | None = None,
                extra: dict | None = None) -> tuple[list[dict], bool]:
    """The newest messages whose `chat.history.result` body fits HISTORY_BUDGET, oldest first,
    and whether any were left out (§5.7). The oldest go first; a single message bigger than
    the whole budget keeps its start, cut with "…", rather than vanishing. `details` (IPB, §5.10)
    is counted first, whole, and the messages fit into what is left. `extra`: the body's other fields (SUB5f's
    sub-session transcript names the sub-session and says it is view-only), counted first too."""
    budget = HISTORY_BUDGET
    shell = {"conversation_id": conversation_id, "messages": [], **({"details": details} if details is not None else {}),
             **(extra or {})}
    sizes = [_json_size(m) for m in messages]
    total = _json_size(shell) + sum(sizes) + max(len(sizes) - 1, 0)
    if total <= budget:
        return messages, False
    start = 0
    while start < len(messages) - 1 and total > budget:
        total -= sizes[start] + 1                     # the message and the comma after it
        start += 1
    kept = list(messages[start:])
    if total > budget and kept:
        last, text = kept[-1], kept[-1].get("text") or ""
        low, high = 0, len(text)
        while low < high:                              # the longest start of the text that fits
            middle = (low + high + 1) // 2
            trial = kept[:-1] + [{**last, "text": text[:middle] + "…"}]
            if _json_size({**shell, "messages": trial}) <= budget:
                low = middle
            else:
                high = middle - 1
        kept[-1] = {**last, "text": text[:low] + "…"}
    return kept, True


# ------------------------------------------------------------------ sub-sessions, view-only (SUB5f)

#: SUB5f (the user, 2026-11-15): a sub-session's `state` on the phone, the window's status icon's words
#: (web/src/lib/subTree.ts `SubStatus`) with "reporting" read as running: the phone has no icon of its own for it.
SUB_STATES = ("running", "waiting", "done", "stopped", "failed", "interrupted", "ended")


def sub_status(state: str | None, outcome: str | None) -> str:
    """A sub-session's row in the window's list (`conversation_list(sub=True)`: its state and how it ended) in
    SUB_STATES, as `subTree.subStatus` reads it:
    - working (its job runs, or it has finished with its report not delivered yet, "reporting") -> running;
    - waiting (a card of its own waits for the user) -> waiting;
    - done, done_unseen -> done;
    - outcome stopped (state failed) -> stopped; outcome interrupted (a restart, state unfinished) -> interrupted;
    - failed, unfinished (partial, blocked, out of budget) -> failed;
    - anything else (idle: a chat-like turn that ended with no job outcome) -> ended."""
    if state == "working":
        return "running"
    if state == "waiting":
        return "waiting"
    if state in ("done", "done_unseen"):
        return "done"
    if outcome == "stopped":
        return "stopped"
    if outcome == "interrupted":
        return "interrupted"
    if state in ("failed", "unfinished"):
        return "failed"
    return "ended"


def sub_counts(tree: list[dict]) -> dict:
    """`sub` on a phone list item: how many sub-sessions are under it at every level, and of those how many run and
    how many wait for the user."""
    return {"total": len(tree), "running": sum(1 for s in tree if s["state"] == "running"),
            "waiting": sum(1 for s in tree if s["state"] == "waiting")}


# ------------------------------------------------------------------ a run, for review

STEP_KINDS = {"run_command": "command", "edit_file": "edit", "write_file": "write", "web_search": "search",
              "web_extract": "web", "browser_open": "web", "read_file": "read", "list_dir": "read",
              "update_plan": "plan"}


def change_lines(old: str, new: str) -> tuple[list[list], int, int]:
    """A line diff of one edit for a phone screen: [op, old_no, new_no, text] rows with two lines
    of context, long unchanged stretches folded to ["fold", None, None, "<n>"], capped."""
    a, b = old.splitlines(), new.splitlines()
    rows: list[list] = []
    added = removed = 0
    ops = difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()
    for index, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            span = i2 - i1
            head = 0 if index == 0 else CONTEXT              # after the change before it
            tail = 0 if index == len(ops) - 1 else CONTEXT   # before the change after it
            if span <= head + tail + 1:
                rows += [[" ", i1 + k + 1, j1 + k + 1, a[i1 + k]] for k in range(span)]
            else:
                rows += [[" ", i1 + k + 1, j1 + k + 1, a[i1 + k]] for k in range(head)]
                if tail:
                    rows.append(["fold", None, None, str(span - head - tail)])
                rows += [[" ", i2 - tail + k + 1, j2 - tail + k + 1, a[i2 - tail + k]] for k in range(tail)]
            continue
        rows += [["-", i1 + k + 1, None, a[i1 + k]] for k in range(i2 - i1)]
        rows += [["+", None, j1 + k + 1, b[j1 + k]] for k in range(j2 - j1)]
        removed += i2 - i1
        added += j2 - j1
    if rows and rows[-1][0] == "fold":
        rows.pop()
    if len(rows) > DIFF_LINES:
        rows = rows[:DIFF_LINES] + [["fold", None, None, "…"]]
    return rows, added, removed


def phone_step(tool: str, ok: bool, ms: int | None, detail: dict) -> dict:
    review = detail.get("review") if isinstance(detail.get("review"), dict) else {}
    kind = review.get("kind") or STEP_KINDS.get(tool, "other")
    rest = [["fold", None, None, "…"]]                   # the phone draws it as "later changes weren't sent"
    step: dict = {"kind": kind, "tool": tool, "ok": bool(ok), "ms": ms if isinstance(ms, int) else None,
                  "target": one_line(detail.get("target") or review.get("path") or review.get("url")
                                     or review.get("query") or review.get("command") or "", 120),
                  "summary": one_line(detail.get("summary"), 160)}
    if review.get("left_out") == "erased":       # run_redact's sweep: a box would say nothing was printed or changed
        return step | ({"file_id": review["file_id"]} if review.get("file_id") else {})
    if kind == "command" and review:
        step["terminal"] = {"command": review.get("command") or "", "exit": review.get("exit"),
                            "lines": list(review.get("lines") or [])}
    elif kind == "edit" and review:
        rows, added, removed = ((rest, review.get("added") or 0, review.get("removed") or 0) if review.get("left_out")
                                else change_lines(review.get("old") or "", review.get("new") or ""))
        step["diff"] = {"path": review.get("path") or "", "added": added, "removed": removed, "lines": rows,
                        "new_file": False}
    elif kind == "write" and review:
        head = (review.get("head") or "").splitlines()
        shown = head[:40]
        cut = review.get("left_out") or len(head) > len(shown) or (review.get("head") or "").endswith("…")
        step["diff"] = {"path": review.get("path") or "", "removed": 0, "new_file": True,
                        "added": review.get("lines") or 0 if review.get("left_out") else len(head),
                        "lines": [["+", None, k + 1, line] for k, line in enumerate(shown)]
                        + (rest if cut else [])}
        if review.get("file_id"):
            step["file_id"] = review["file_id"]
    return step


def live_steps(events: list, calls: dict[int, int] | None = None) -> list[dict]:
    """Steps of a run still in flight, from its recorder's events (tool_call/tool_result pairs). RL1: with the call
    serials the recorder noted (`RunRecorder._event_calls`), a result whose call was refused before it ran (no
    `tool_call`) is a failed step here too, as it is once the run is recorded, so the total doesn't grow then."""
    steps, pending = [], None
    calls = calls or {}
    for index, (ts, event) in enumerate(events):
        kind = event.get("type")
        if kind == "tool_call":
            pending = (ts, event, index)
        elif kind == "tool_result" and index in calls and (
                pending is None or calls.get(pending[2], calls[index]) != calls[index]):
            # As the recorded step has it (`RunRecorder._derive_steps`): no review, since nothing ran to show.
            steps.append(phone_step(event.get("tool") or "", False, 0, {"summary": event.get("summary")}))
        elif kind == "tool_result" and pending is not None:
            call_ts, call, _ = pending
            ms = int((ts - call_ts).total_seconds() * 1000) if ts and call_ts else None
            detail = {"target": call.get("target"), "summary": event.get("summary"), "review": event.get("review")}
            steps.append(phone_step(event.get("tool") or call.get("tool") or "", bool(event.get("ok")), ms, detail))
            pending = None
    if pending is not None:
        _, call, _ = pending
        steps.append(phone_step(call.get("tool") or "", True, None, {"target": call.get("target")}) | {"running": True})
    return steps


def run_state(run: Run, live: bool) -> str:
    if live or run.status == "recording":
        return "working"
    if run.status == "cancelled":
        return "stopped"
    if run.error_kind or run.status == "interrupted":
        return "failed"
    return "done"


async def run_detail(db: AsyncSession, run_id: int) -> dict | None:
    run = await db.get(Run, run_id)
    if run is None:
        return None
    recorder = run_registry._recorders.get(run_id)
    live = recorder is not None and not getattr(recorder, "_finalized", False)
    if live:
        steps = live_steps(list(recorder._events), dict(getattr(recorder, "_event_calls", {})))
        started = run.started_at
        duration = int((datetime.now(UTC).replace(tzinfo=None) - started).total_seconds() * 1000) if started else None
    else:
        rows = (await db.execute(select(RunStep).where(RunStep.run_id == run_id, RunStep.kind == "tool_call")
                                 .order_by(RunStep.seq))).scalars().all()
        steps = [phone_step((row.ref or {}).get("tool") or "", bool((row.ref or {}).get("ok")), row.duration_ms,
                            row.detail or {}) for row in rows]
        duration = run.total_ms
    total = len(steps)
    return {"run_id": run_id, "conversation_id": run.conversation_id, "title": one_line(run.user_message, 200),
            "state": run_state(run, live), "started_at": iso(run.started_at), "duration_ms": duration,
            "total": total, "steps": steps[-STEPS_SHOWN:], "files": run_files(run_id)}


# ------------------------------------------------------------------ conversations, with kind and state

async def describe(db: AsyncSession, ids: list[str]) -> dict[str, dict]:
    """kind / state / origin / preview / files for each conversation id."""
    if not ids:
        return {}
    last_ids = dict((await db.execute(select(ArslanMessage.conversation_id, func.max(ArslanMessage.id))
                                      .where(ArslanMessage.conversation_id.in_(ids))
                                      .group_by(ArslanMessage.conversation_id))).all())
    first_user = dict((await db.execute(select(ArslanMessage.conversation_id, func.min(ArslanMessage.id))
                                        .where(ArslanMessage.conversation_id.in_(ids), ArslanMessage.role == "user")
                                        .group_by(ArslanMessage.conversation_id))).all())
    wanted = set(last_ids.values()) | set(first_user.values())
    messages = {m.id: m for m in (await db.execute(select(ArslanMessage).where(ArslanMessage.id.in_(wanted)))).scalars()}
    results = {cid: (at, outcome) for cid, at, outcome in (await db.execute(
        select(ArslanMessage.conversation_id, ArslanMessage.id, ArslanMessage.job_outcome)
        .where(ArslanMessage.conversation_id.in_(ids), ArslanMessage.job_outcome.is_not(None)).order_by(ArslanMessage.id))).all()}
    runs: dict[str, list[int]] = {}
    for cid, run_id in (await db.execute(select(ArslanMessage.conversation_id, ArslanMessage.run_id)
                                         .where(ArslanMessage.conversation_id.in_(ids), ArslanMessage.run_id.is_not(None)))).all():
        runs.setdefault(cid, []).append(run_id)
    scheduled = {cid for (cid,) in (await db.execute(select(ScheduledTask.conversation_id)
                                                     .where(ScheduledTask.conversation_id.is_not(None)))).all()}
    waiting = set(desktop_status.island_feed()["awaiting_conversations"])
    per_run = artifact_counts()
    # INB4: what the window has shown, and the replies whose run failed (no finished turn).
    seen = await conversation_seen.marks(db, ids)
    from server.services import progress
    asking = await progress.waiting_reasons(db)                # INB5: the same rule as the badge's count, with its reason
    reply_runs = [m.run_id for m in messages.values() if m.role == "arslan" and m.run_id is not None]
    failed = set((await db.execute(select(Run.id).where(              # its time limit after its reply doesn't spoil that one
        Run.id.in_(reply_runs), Run.error_kind.is_not(None), Run.error_text.is_distinct_from("task_budget_exhausted")))).scalars())
    ends = await turn_failures.last(db, ids)
    out = {}
    for cid in ids:
        jobs = background_jobs.jobs_for(cid)
        running_job = next((j for j in jobs if j.phase != "finished"), None)
        latest_job = max(jobs, key=lambda j: j.started_at) if jobs else None
        if jobs or cid in results or cid.startswith("task-"):
            kind = "task"
        elif cid.startswith("scheduled-") or (cid in scheduled and cid not in first_user):
            kind = "scheduled"
        else:
            kind = "chat"
        outcome = None
        if cid in waiting:
            state = "waiting"
        elif running_job or run_registry.active_for(cid) or turn_journal.active(cid):
            state = "working"
        else:
            outcome = (latest_job.outcome if latest_job and latest_job.phase == "finished" else None) or results.get(cid, (0, None))[1]
            # Done only when it got done; not getting there (partly, stuck, out of budget, or saying
            # so itself) reads "unfinished" (the phone's yellow 没做成), a stop reads "failed".
            state = {"done": "done", "partial": "unfinished", "blocked": "unfinished", "out_of_budget": "unfinished",
                     "stopped": "failed"}.get(outcome or "", "idle")
        first = messages.get(first_user.get(cid))
        last = messages.get(last_ids.get(cid))
        # INB4: a chat's last reply that came without an error, or a job done, newer than what the window showed: done,
        # not seen. Once seen, a chat reads idle again (it looks as it does today) and a job done.
        phone_state = state                  # what phones are sent until INB4's phone half (api/phone.py)
        clean_reply = kind == "chat" and state == "idle" and last is not None and last.role == "arslan" and last.run_id not in failed
        if (clean_reply or state == "done") and last_ids.get(cid, 0) > seen.get(cid, 0):
            state = "done_unseen"
        # INB7: a restart cut the job short (`outcome` is set only when nothing runs or waits there). Phones keep idle (phone_state).
        if outcome == "interrupted":
            state = "unfinished"
        # The last turn failed, or a restart cut it short: that wins over a job's result from before it, not over a later
        # one. Phones keep what they had (phone_state), as for INB7.
        if state not in ("waiting", "working") and cid in ends and ends[cid][0] > results.get(cid, (0, None))[0]:
            outcome = ends[cid][1]
            state = {"failed": "failed", "interrupted": "unfinished"}[outcome]
        if cid in asking:                    # INB5: the badge counts it, so its row says so (#590 review F3a)
            state = "waiting"
        # INB5b-3: what a waiting row waits on, a card, an away entry or a stopped job's reminder (which hides the job's own outcome),
        # for the window's list only: phones build their list field by field and are not sent it (api/phone.py). The island's open
        # card wins, as a card does in waiting_reasons.
        waiting_on = ("card" if cid in waiting else asking.get(cid)) if state == "waiting" else None
        files = sum(per_run.get(run_id, 0) for run_id in set(runs.get(cid, [])))
        # SUB5d: how an ended job ended (`done`, `stopped`, `interrupted`, `partial`…), for the window's sub-session icons:
        # "unfinished" alone can't tell a restart from a job that didn't get there. The window's list only, as waiting_on.
        item = {"kind": kind, "state": state, "phone_state": phone_state, "waiting_on": waiting_on, "outcome": outcome,
                "origin": "phone" if (first is not None and first.source == "phone") else "mac",
                "preview": one_line(last.display_content or last.content) if last is not None else "", "files": files}
        if running_job is not None:
            # The job's own checks, as its job.event counts them ("answer-delivered" is every job's).
            checks = [c["id"] for c in running_job.acceptance if c["id"] != "answer-delivered"]
            item["job"] = {"id": running_job.job_id, "step": running_job.step or "",
                           "done": sum(1 for check in checks if running_job.results.get(check) == "passed"),
                           "total": len(checks)}
        out[cid] = item
    return out


# ------------------------------------------------------------------ today's activity

def _local_hour(moment: datetime) -> int:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone().hour


async def activity(db: AsyncSession, now: float | None = None) -> dict:
    """Today on this Mac, for the phone's chart: per local hour [chat turns, tasks, approvals],
    plus finished runs, files made and cards waiting."""
    now = time.time() if now is None else now
    local = datetime.fromtimestamp(now).astimezone()
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    since = midnight.astimezone(UTC).replace(tzinfo=None)
    rows = (await db.execute(select(Run.id, Run.started_at, Run.status, Run.error_kind)
                             .where(Run.started_at >= since, Run.kind != "replay"))).all()
    job_runs = {job.run_id for job in background_jobs._jobs.values() if job.run_id}
    hours = [[0, 0, 0] for _ in range(24)]
    done = 0
    for run_id, started, status, error in rows:
        hours[_local_hour(started)][1 if run_id in job_runs else 0] += 1
        done += status in ("recorded", "scored", "replayed") and not error
    for event in desktop_status.snapshot()["events"]:
        if event["kind"] == "approval_needed" and event["at"] >= midnight.timestamp():
            hours[datetime.fromtimestamp(event["at"]).hour][2] += 1
    files = 0
    directory = artifact_store.root()
    if directory.exists():
        for path in directory.glob("run_*.manifest.json"):
            try:
                today = path.stat().st_mtime >= midnight.timestamp()
            except OSError:                     # deleted since it was listed
                continue
            if today and (item := artifact_store.read_manifest(path)):
                files += len(artifact_store.deliverables([item]))
    # The cards waiting now, for the phone: the retired pocket's are answered on the Mac only (Q1 #4).
    from server.services import phone_ids
    waiting = desktop_status.awaiting_count(excluding=phone_ids.POCKET)
    return {"hours": hours, "done": done, "files": files, "waiting": waiting}


# ------------------------------------------------------------------ tasks from the phone

TASK_PREFIX = "task-"
MAX_CRITERIA = 3


async def start_task(goal: str, criteria: list[str], sent_at: str | None = None) -> dict:
    """A task the phone hands over: its own conversation (so it has a title, a history and a
    place in both sidebars), the goal as the phone's message, sent at `sent_at`, and a background job."""
    import uuid
    from server.orchestrator import memory
    from server.services import conversation_titles, presence
    goal = " ".join((goal or "").split())
    if not goal:
        raise ValueError("task_goal_required")
    conversation_id = TASK_PREFIX + uuid.uuid4().hex[:12]
    await memory.add_message(conversation_id, "user", goal, source="phone",
                             said_at=presence.said_at({"source": "phone", "sent_at": sent_at}))
    wanted = [{"description": " ".join(str(c).split())[:300]} for c in criteria if str(c).strip()][:MAX_CRITERIA]
    # S64-0: the goal is the user's own words, as a chat turn's message is: the job starts clean.
    job = await background_jobs.start(conversation_id, goal, wanted, origin="phone", outside_seen=False)
    conversation_titles.name_later(conversation_id)        # no turn of its own ends here
    return {"conversation_id": conversation_id, "job_id": job.job_id}


def stop_task(job_id: str) -> bool:
    """Stop a running job for the phone; one in the retired pocket is not the phone's to stop (Q1 #4), nor a
    sub-session's (SUB3: the phone stops its parent's work only)."""
    from server.services import phone_ids
    job = background_jobs._jobs.get(job_id)
    return (job is not None and job.conversation_id != phone_ids.POCKET and job.parent_id is None
            and background_jobs.stop(job.conversation_id, job_id))
