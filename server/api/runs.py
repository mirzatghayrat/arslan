"""Read-only Run replay endpoints."""
from __future__ import annotations

import asyncio
import bisect
import math
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth import require_auth
from server.db.session import get_session
from server.db.models import Run, RunStep
from server.run_kinds import USER_RUN_KINDS
from server.services import run_registry
from server.schemas import (
    RunDetailOut,
    RunOut,
    RunStepOut,
    VitalsBucketOut,
    VitalsOut,
)

router = APIRouter(dependencies=[Depends(require_auth)])

def _window_start(rng: str) -> datetime | None:
    if rng == "1h":
        return datetime.utcnow() - timedelta(hours=1)
    if rng == "24h":
        return datetime.utcnow() - timedelta(hours=24)
    return None


# Duration heatmap bins (ms). Fixed thresholds — observational, not tied to scoring.
DURATION_EDGES = [0, 100, 500, 1000, 3000, 10000, math.inf]
DURATION_LABELS = ["<0.1s", "0.1–0.5s", "0.5–1s", "1–3s", "3–10s", ">10s"]


def _bucket_bounds(start: datetime | None, runs: list, n: int) -> list[datetime]:
    """n+1 evenly-spaced edges over [start (or earliest run), now]. range='all'
    (start is None) falls back to the earliest run's timestamp."""
    end = datetime.utcnow()
    if start is None:
        stamps = [r.created_at for r in runs if r.created_at]
        start = min(stamps) if stamps else end - timedelta(hours=1)
    if end <= start:
        end = start + timedelta(seconds=1)
    step = (end - start) / n
    return [start + step * i for i in range(n + 1)]


def _bucket_index(ts: datetime, edges: list[datetime]) -> int:
    """Bucket ts falls in, clamped to [0, len(edges)-2]."""
    for i in range(len(edges) - 1):
        if ts < edges[i + 1]:
            return i
    return len(edges) - 2


def _p95(values: list[int]) -> int | None:
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return None
    idx = max(0, math.ceil(0.95 * len(xs)) - 1)
    return int(xs[idx])


#: Browser previews ran through host_run under this name until v0.1.69; old runs keep it.
_BROWSER_RUN_NAME = "Browser preview"


async def run_origins(db: AsyncSession, runs: list[Run]) -> dict[int, str]:
    """Where each run came from, read from records that already exist (0.1.58 §7):
    a scheduled fire (Run.kind, or since C1 a host turn its scheduled_task_runs row names), a browser preview (its run name),
    a background job (its result message carries job_outcome), a message sent from the paired iPhone
    (the user message that started the turn has source="phone"); otherwise chat."""
    from server.db.models import ArslanMessage, ScheduledTaskRun
    out: dict[int, str] = {}
    pending: list[Run] = []
    fired = set((await db.execute(select(ScheduledTaskRun.run_id).where(
        ScheduledTaskRun.run_id.in_([r.id for r in runs])))).scalars()) if runs else set()
    for r in runs:
        if r.kind == "scheduled" or r.id in fired:
            out[r.id] = "scheduled"
        elif r.spawn_name == _BROWSER_RUN_NAME:
            out[r.id] = "browser"
        else:
            out[r.id] = "chat"
            pending.append(r)
    if not pending:
        return out
    ids = [r.id for r in pending]
    answers = (await db.execute(
        select(ArslanMessage.run_id, ArslanMessage.id, ArslanMessage.conversation_id, ArslanMessage.job_outcome)
        .where(ArslanMessage.run_id.in_(ids), ArslanMessage.role != "user"))).all()
    first_answer: dict[int, tuple[int, str]] = {}
    for run_id, msg_id, conv, job_outcome in answers:
        if job_outcome is not None:
            out[run_id] = "job"
        elif run_id not in first_answer or msg_id < first_answer[run_id][0]:
            first_answer[run_id] = (msg_id, conv)
    convs = {conv for _, conv in first_answer.values()}
    phoned = set((await db.execute(
        select(ArslanMessage.conversation_id).where(
            ArslanMessage.conversation_id.in_(convs), ArslanMessage.source == "phone").distinct())).scalars())
    asked = [(run_id, msg_id, conv) for run_id, (msg_id, conv) in first_answer.items()
             if out[run_id] == "chat" and conv in phoned]
    if not asked:
        return out
    # The user message that started each turn: the last one before its answer that was not read
    # mid-turn (K9b tags those with their run). Read once for all of them, not once per run: Progress
    # asks about many runs at once (INB7-b; ⓪Plan's review of PR 622).
    rows = (await db.execute(
        select(ArslanMessage.conversation_id, ArslanMessage.id, ArslanMessage.source).where(
            ArslanMessage.conversation_id.in_({conv for _, _, conv in asked}), ArslanMessage.role == "user",
            ArslanMessage.run_id.is_(None), ArslanMessage.id < max(msg_id for _, msg_id, _ in asked))
        .order_by(ArslanMessage.id))).all()
    asks: dict[str, tuple[list[int], list[str | None]]] = {}
    for conv, msg_id, source in rows:
        ids, sources = asks.setdefault(conv, ([], []))
        ids.append(msg_id)
        sources.append(source)
    for run_id, msg_id, conv in asked:
        ids, sources = asks.get(conv, ([], []))
        last = bisect.bisect_left(ids, msg_id) - 1
        if last >= 0 and sources[last] == "phone":
            out[run_id] = "phone"
    return out


def _naive_utc(ts: datetime) -> datetime:
    from datetime import timezone
    return ts.astimezone(timezone.utc).replace(tzinfo=None) if ts.tzinfo else ts


N_VITALS_BUCKETS = 30


# NOTE: must stay registered BEFORE /runs/{run_id} (path-param collision).
@router.get("/runs/vitals", response_model=VitalsOut)
async def runs_vitals(rng: str = Query("1h", alias="range"),
                      db: AsyncSession = Depends(get_session)) -> VitalsOut:
    start = _window_start(rng)
    q = select(Run).where(Run.kind.in_(USER_RUN_KINDS))  # E2: replay runs never surface in diagnosis
    if start is not None:
        q = q.where(Run.created_at >= start)
    runs = (await db.execute(q.order_by(Run.created_at))).scalars().all()
    edges = _bucket_bounds(start, runs, N_VITALS_BUCKETS)
    counts = [0] * N_VITALS_BUCKETS
    errors = [0] * N_VITALS_BUCKETS
    matrix = [[0] * N_VITALS_BUCKETS for _ in DURATION_LABELS]
    for r in runs:
        if not r.created_at:
            continue
        b = _bucket_index(r.created_at, edges)
        counts[b] += 1
        if r.error_kind:
            errors[b] += 1
        ms = r.total_ms or 0
        for di in range(len(DURATION_LABELS)):
            if DURATION_EDGES[di] <= ms < DURATION_EDGES[di + 1]:
                matrix[di][b] += 1
                break
    total = len(runs)
    step_ms = int((edges[1] - edges[0]).total_seconds() * 1000) if len(edges) > 1 else 0
    return VitalsOut(
        range=rng, bucket_ms=step_ms, total=total,
        error_ratio=round(sum(errors) / total, 4) if total else 0.0,
        p95_ms=_p95([r.total_ms for r in runs]),
        buckets=[VitalsBucketOut(t=edges[i].isoformat(), count=counts[i], errors=errors[i])
                 for i in range(N_VITALS_BUCKETS)],
        duration_bins=list(DURATION_LABELS),
        duration_matrix=matrix,
    )


# Registered BEFORE /runs/{run_id} (codebase convention for the catch-all gotcha).
@router.get("/runs/{run_id}/artifacts")
async def list_run_artifacts(run_id: int, db: AsyncSession = Depends(get_session)) -> list[dict]:
    from server.services import artifact_store
    if await db.get(Run, run_id) is None:
        raise HTTPException(status_code=404, detail="run not found")
    return artifact_store.list_artifacts(run_id)


@router.get("/runs/{run_id}/artifacts/{filename}")
async def download_run_artifact(run_id: int, filename: str) -> FileResponse:
    """Serve an HTML deliverable stored by the spawn-output artifact channel (HX-2).

    Acceptance #3: after display_content is summarized, the full document stays
    retrievable from here. The filename is strictly validated: it must belong to THIS
    run (run_{id}_ prefix) and contain no separators or dot-dot — traversal rejected.
    """
    from server.services import artifact_store

    if not artifact_store.safe_filename(run_id, filename):
        raise HTTPException(status_code=400, detail="invalid artifact filename")
    path = artifact_store.root() / filename
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return FileResponse(path, media_type="application/octet-stream", filename=filename,
                        headers={"X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "no-store",     # a deleted file leaves no copy in WebKit's cache
                                 "Content-Security-Policy": "sandbox"})


@router.get("/runs/{run_id}/process")
async def run_process(run_id: int, db: AsyncSession = Depends(get_session)) -> dict:
    """0.1.58 §1: what a reply did, in order and in plain data — the list under its footer.
    Raw input/output only with 设置 › 通用 › 显示技术细节 on."""
    from server.services import run_process as rp, settings_service
    run = await db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, detail={"code": "run_not_found"})
    steps = (await db.execute(select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq))).scalars().all()
    raw = (await settings_service._get_raw(db, "show_technical_details")) == "true"
    summary = (await rp.summaries(db, [run_id])).get(run_id, {})
    # INB7-b: when the run ran, so Progress's replay can place each step (entries carry `at`) on its own span. INB7-c3: its
    # conversation, whose changes (GET /conversations/{id}/changes) the inspector's 「改动」 reads.
    # v0.1.66 plan card: how the run ended (done / stopped / failed, as the phone reads it), so a turn stopped early
    # shows its unfinished items as not done, never spinning.
    from server.services.phone_reads import run_state
    return {"run_id": run_id, "status": run.status, "conversation_id": run.conversation_id, **summary,
            "ended": run_state(run, False),
            "started_at": rp.utc(run.started_at),
            "ended_at": rp.utc(run.ended_at), "entries": rp.entries(list(steps), raw=raw)}


class PickedPath(BaseModel):
    folder: str = Field(max_length=4096)
    path: str = Field(max_length=4096)


class CheckpointRestoreIn(BaseModel):
    what: Literal["files", "conversation", "both"]
    #: S3b: the newest message the box showed; the conversation is taken back only if it hasn't moved on.
    last_message_id: int | None = None
    #: D1 (2026-12-12): what goes back is what the turn certainly wrote (checkpoints.CERTAIN), minus `keep` (those the
    #: user unticked) plus `add` (other paths the user ticked: `.git`, or `dir/` for a large new folder's row); a move
    #: or `.git` goes whole. Neither sent (an older client, the iPhone, a script): the certain paths only.
    keep: list[PickedPath] = Field(default_factory=list, max_length=5000)
    add: list[PickedPath] = Field(default_factory=list, max_length=5000)
    #: v0.1.69 (slow commands, rule 7): the commands the box named as still running, by handle: stopped first.
    stop_commands: list[str] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def _shown_range(self):
        if self.what != "files" and self.last_message_id is None:
            raise ValueError("last_message_id is required to take a conversation back")
        return self


class _FilesFailed(Exception):
    """S3b "both": some files could not be put back; the conversation stays, so the files can be tried again."""

    def __init__(self, files: dict) -> None:
        super().__init__("files_failed")
        self.files = files


@router.get("/runs/{run_id}/checkpoint")
async def run_checkpoint(run_id: int, full: bool = Query(False), db: AsyncSession = Depends(get_session)) -> dict:
    """0.1.63 S3: whether this run's file changes can be undone, and what an undo covers and does not;
    S3b: whether its conversation can (`conversation`, or `reason` why not), how many messages and later
    turns that removes, and how many facts."""
    from server.services import checkpoints, move_to_trash, turn_undo
    run = await db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, detail={"code": "run_not_found"})
    # v0.1.66: `full`, every path the undo puts back named (the box's "and N more").
    saved = checkpoints.summary(run_id, checkpoints.not_before(run), full)
    # The later runs' too: undoing this one undoes them first.
    moved = await move_to_trash.rows(db, (run_id, *saved.get("later", ())), copy_kept=bool(saved.get("saved")))
    commands = _named(await _still_running(run_id, files=bool(saved.get("saved")), conversation=True))
    return {**saved, "to_trash": moved, **await turn_undo.preview(run_id),
            **({"commands": commands} if commands else {})}


async def _still_running(run_id: int, *, files: bool, conversation: bool, last: int | None = None,
                         check: bool = False) -> list:
    """v0.1.69: the commands that still run of the runs an undo of `run_id` takes back. `check`: a Refused of either
    half is raised, as the undo itself would."""
    from server.services import background_tasks, checkpoints, turn_undo
    runs = {run_id}
    if files:
        if check:
            await checkpoints.check_restore(run_id, commands=False)
        runs.update(await asyncio.to_thread(checkpoints.undone_with, run_id))
    if conversation:
        try:
            runs |= await turn_undo.check(run_id, last)
        except turn_undo.Refused:
            if check:
                raise
    return background_tasks.of_runs(runs)


def _named(tasks: list) -> list[dict]:
    return [{"id": task.id, "command": task.summary} for task in tasks]


@router.get("/conversations/{conversation_id}/changes")
async def conversation_changes(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """WB1-3: what each turn of this conversation changed in the user's folders, newest turn first, path by
    path (made, edited, deleted), for Overview's Changes. Only turns whose checkpoint is still kept, which is
    the set an undo can take back (checkpoints.changes); a turn that changed nothing is left out. Read only.
    The runs are this conversation's own, as the runs list filters them (live, host, scheduled)."""
    from server.db.models import ArslanMessage
    from server.services import checkpoints
    runs = (await db.execute(select(Run).where(Run.conversation_id == conversation_id,
                                               Run.kind.in_(USER_RUN_KINDS))
                             .order_by(Run.id.desc()).limit(200))).scalars().all()
    if not runs and (await db.execute(select(ArslanMessage.id).where(
            ArslanMessage.conversation_id == conversation_id).limit(1))).first() is None:
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    wanted = [(run.id, checkpoints.not_before(run), run.started_at) for run in runs]

    def read() -> list[dict]:                 # file reads, one manifest per run: off the event loop (②Main)
        turns = []
        for run_id, not_before, started in wanted:
            found = checkpoints.changes(run_id, not_before)
            if not found or not found["paths"]:
                continue
            turns.append({"run_id": run_id,
                          "at": started.replace(tzinfo=timezone.utc).isoformat() if started else None,
                          "undone": found["undone"], "paths": found["paths"]})
        return turns
    return {"turns": await asyncio.to_thread(read)}


@router.get("/conversations/{conversation_id}/changes/{run_id}/diff")
async def conversation_change_diff(conversation_id: str, run_id: int, folder: str = Query(..., max_length=4096),
                                   path: str = Query(..., max_length=4096),
                                   db: AsyncSession = Depends(get_session)) -> dict:
    """DIFF1: one changed path of one turn as a line diff, the saved copy against the file now, for the
    reader opened from Overview's Changes. The run must be this conversation's (as `changes` lists them)
    and the path one `changes` lists for it; the folder must be one the reader may read
    (file_reader.roots). 404 `not_listed` otherwise, or once the checkpoint is gone; 403 `hidden` for a
    dot-path or a secret-shaped name; 200 with `reason` (`too_big`, `not_text`, `copy_changed`) and no
    lines when there is no diff to show. Read only."""
    from server.services import checkpoints, file_reader
    run = await db.get(Run, run_id)
    if run is None or run.conversation_id != conversation_id or run.kind not in ("live", "host", "scheduled"):
        raise HTTPException(404, detail={"code": "not_listed"})
    readable = await file_reader.roots()
    try:
        return {"reason": None, **await asyncio.to_thread(checkpoints.diff, run_id, checkpoints.not_before(run), folder, path,
                                                          readable)}
    except checkpoints.NoDiff as exc:
        if exc.code == "not_listed":
            raise HTTPException(404, detail={"code": "not_listed"}) from None
        if exc.code == "hidden":
            raise HTTPException(403, detail={"code": "hidden"}) from None
        return {"reason": exc.code, "kind": None, "added": 0, "removed": 0, "since": False, "lines": []}


async def _repo_of(db: AsyncSession, conversation_id: str):
    """DIFF2: the conversation's folder (its project's, else the workspace, as /files/home) and the repo it is in."""
    from pathlib import Path
    from server.db.companion_models import ConversationContext, Project
    from server.services import git_changes, settings_service
    folder = None
    ctx = await db.get(ConversationContext, conversation_id)
    if ctx is not None and ctx.project_id:
        project = await db.get(Project, ctx.project_id)
        if project is not None and (project.workspace_ref or "").strip():
            from server.services import project_folders
            folder = await project_folders.folder(db, project)      # #1193: as the user chose it
    if folder is None:
        ws = await settings_service.workspace_dir(db)
        folder = ws.resolve() if ws else None
    root = git_changes.repo_root(folder, Path.home().resolve()) if folder else None
    return root, folder


@router.get("/conversations/{conversation_id}/repo-changes")
async def conversation_repo_changes(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """DIFF2-1: when the conversation's folder is in a git repo, the branch against its base, its commits, the files
    changed since the branch left the base (committed or not) and the branch's PRs (`signed_in` False without a
    signed-in `gh`); `{"repo": None}` otherwise, and Overview keeps DIFF1's per-turn list. Read only."""
    from server.services import git_changes
    root, folder = await _repo_of(db, conversation_id)
    if root is None:
        return {"repo": None}
    try:
        data = await asyncio.to_thread(git_changes.summary, root, folder)
        slug = await asyncio.to_thread(git_changes.github_repo, root)
    except git_changes.GitError as exc:   # no git (or macOS's shim), or a repo git refuses (safe.directory)
        return {"repo": {"error": "no_git" if str(exc) == "no git" else "unreadable"}}
    if slug is None:
        pulls = {"signed_in": None, "prs": [], "github": None}
    elif data["branch"] is None:
        pulls = {"signed_in": None, "prs": [], "github": slug}
    else:
        found = await asyncio.to_thread(git_changes.prs, slug, data["branch"])
        # gh's own error is `prs_error`, apart from `error` (git missing or refusing the repo).
        pulls = {"signed_in": found["signed_in"], "prs": found["prs"], "github": slug,
                 **({"prs_error": found["error"]} if "error" in found else {})}
    return {"repo": {**data, **pulls}}


@router.get("/conversations/{conversation_id}/repo-changes/diff")
async def conversation_repo_diff(conversation_id: str, path: str = Query(..., max_length=4096),
                                 db: AsyncSession = Depends(get_session)) -> dict:
    """DIFF2-1: one changed path of the repo as DIFF1's lines (the merge base's blob against the file now). 404
    `not_listed` for a path not among the changed ones; 403 `hidden` for a secret-shaped name; 200 with `reason`
    (`too_big`, `not_text`, `lfs`) and no lines when there is no diff to show. Read only."""
    from server.services import checkpoints, git_changes
    root, folder = await _repo_of(db, conversation_id)
    if root is None:
        raise HTTPException(404, detail={"code": "not_listed"})
    try:
        return {"reason": None, **await asyncio.to_thread(git_changes.file_diff, root, folder, path)}
    except git_changes.GitError:
        raise HTTPException(404, detail={"code": "not_listed"}) from None
    except checkpoints.NoDiff as exc:
        if exc.code == "not_listed":
            raise HTTPException(404, detail={"code": "not_listed"}) from None
        if exc.code == "hidden":
            raise HTTPException(403, detail={"code": "hidden"}) from None
        return {"reason": exc.code, "kind": None, "added": 0, "removed": 0, "since": False, "lines": []}


async def _with_history(undone: dict) -> dict:
    """The conversation as it is now, in the rows the window's socket sends, so the window shows it at once."""
    from server.ws.arslan import _history
    return {**undone, "history": await _history(undone["conversation_id"])}


def _refused(exc) -> HTTPException:
    return HTTPException(404 if exc.code == "none" else 400 if exc.code == "not_listed" else 409,
                         detail={"code": exc.code, "runs": getattr(exc, "runs", [])})


@router.post("/runs/{run_id}/checkpoint/restore")
async def restore_run_checkpoint(run_id: int, body: CheckpointRestoreIn,
                                 db: AsyncSession = Depends(get_session)) -> dict:
    """0.1.63 S3: put the run's files back ("files"), take its conversation back ("conversation", S3b),
    or both: every check of both first, so a refusal of either changes nothing; then the files, then the
    conversation, under the conversation's turn lock. A file that could not be put back keeps the
    conversation (409 files_failed with what was done; ⓪Plan's review 🟠4); a conversation that fails after
    the files went back is reported with them (409 conversation_failed, 🟡13).

    v0.1.69: a command of what goes back that still runs is stopped first when `stop_commands` names it, after every
    check of both, so what it changed is in the record; one that isn't named refuses it all (409 `commands`)."""
    from server.services import background_tasks, checkpoints, move_to_trash, turn_undo
    run = await db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, detail={"code": "run_not_found"})
    files = body.what in ("files", "both")
    if files and not checkpoints.summary(run_id, checkpoints.not_before(run))["exists"]:
        raise HTTPException(404, detail={"code": "none"})
    try:
        keep = [(one.folder, one.path) for one in body.keep]
        add = [(one.folder, one.path) for one in body.add]

        async def put_back() -> dict:
            out = await checkpoints.restore_files(run_id, keep, add)
            for one in out["runs"]:       # what the delete tool moved: what came back, and where the rest is
                one["to_trash"] = await move_to_trash.rows(db, (one["run_id"],), copy_kept=True)
            return out
        running = await _still_running(run_id, files=files, conversation=body.what != "files",
                                       last=body.last_message_id, check=True)
        if unasked := [task for task in running if task.id not in body.stop_commands]:
            raise HTTPException(409, detail={"code": "commands", "commands": _named(unasked)})
        await background_tasks.stop_for_undo(
            running, taken_back=None if body.what == "files" else run.conversation_id)
        if body.what == "files":
            return await put_back()
        if body.what == "conversation":
            return {"conversation": await _with_history(await turn_undo.undo(run_id, last=body.last_message_id))}

        async def files_first() -> dict:
            out = await put_back()
            if any(r["failed"] or r.get("git") == "failed" for r in out["runs"]):
                raise _FilesFailed(out)
            return out
        await checkpoints.check_restore(run_id)          # the files' checks first, then the conversation's
        both = await turn_undo.undo(run_id, last=body.last_message_id, first=files_first)
    except (checkpoints.Refused, turn_undo.Refused) as exc:
        raise _refused(exc) from None
    except _FilesFailed as exc:
        raise HTTPException(409, detail={"code": "files_failed", "files": exc.files}) from None
    except turn_undo.PartlyDone as exc:
        raise HTTPException(409, detail={"code": "conversation_failed", "reason": exc.code,
                                         "files": exc.files}) from None
    files_out = both.pop("files")
    return {"files": files_out, "conversation": await _with_history(both)}


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def get_run(run_id: int, db: AsyncSession = Depends(get_session)) -> RunDetailOut:
    from server.services import artifact_store, voice
    run = await db.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    spoken = voice.beginning(run_id)
    steps = (await db.execute(
        select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
    )).scalars().all()
    return RunDetailOut(
        artifacts=artifact_store.list_artifacts(run_id),
        run=RunOut(
            execution_budget=run.execution_budget,
            id=run.id, conversation_id=run.conversation_id,
            spawn_name=run.spawn_name, user_message=run.user_message, total_ms=run.total_ms,
            task_tokens=run.task_tokens, status=run.status,
            model=run.model, provider=run.provider,
            # beta.4 (item 11): the whole input, cache included, where the run kept it (`Run.input_total`)
            tokens_in=run.input_total if run.input_total is not None else run.tokens_in, tokens_out=run.tokens_out,
            tokens_estimated=run.tokens_estimated,
            error_kind=run.error_kind, error_text=run.error_text,
            system_prompt=run.system_prompt, injected_kb=run.injected_kb,
            injected_kb_sources=run.injected_kb_sources,
            final_output=run.final_output, sentence=spoken.number if spoken else None,
        ),
        steps=[RunStepOut(seq=s.seq, kind=s.kind, ref=s.ref or {}, detail=s.detail or {},
                          duration_ms=s.duration_ms) for s in steps],
    )


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(run_id: int, db: AsyncSession = Depends(get_session), *, only_own: bool = False,
                     said: Annotated[int | None, Body(embed=True)] = None) -> dict:
    """Cancel an in-flight run (S3-M1). 202 on cancel; 409 terminal; 404 unknown.

    The registry is process-local: a live run is only cancellable in the process
    executing it. When the registry misses, the DB row disambiguates 404 vs 409.

    SUB5a: the sub-sessions under the run's conversation stop with it, and so does one the stopped turn
    would start afterwards (`sub_sessions.stopping`, `stop_with`). SUB5: also when the run has already ended, while
    anything under its conversation is at work (`sub_sessions.stop_commander`); 409 only when nothing is.

    `only_own` (a call's "Misheard, stop"): this run if it still works, and what it started that still does, whether
    the run is over or not; nothing else of the conversation (`voice.take_back`). 409 when none of it works. `said`: the
    number of the call's sentence that the window shows beside the button. It is no longer his, also with 409: he says that
    he never said it. The run it became part of is the one that stops, whichever the window named (each, when the window
    had sent it twice); when that is only just happening, it stops then. While it still waits, or has not even come, it is dropped and nothing is stopped (`dropped`).
    """
    from server.services import sub_sessions, task_service
    if only_own:
        from server.services import voice
        its = await voice.misheard(said) if said is not None else None
        if its is not None and not its.runs:
            await voice.unsaid(its)                             # stored, and no run came of it yet
            return {"ok": True} if its.begins else {"ok": True, "dropped": True}
        if not await (voice.taken_back(its) if its is not None else voice.take_back(db, run_id)):
            raise HTTPException(status_code=409, detail={"code": "run_over"})
        return {"ok": True}
    sub_sessions.stopping(run_id)
    task_id = task_service.task_for_run(run_id)
    if task_id is not None:
        await task_service.cancel(task_id)
    elif not run_registry.cancel(run_id):
        run = await db.get(Run, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        if not await sub_sessions.stop_commander(db, run.conversation_id):
            raise HTTPException(status_code=409, detail=f"run is not cancellable (status={run.status})")
        return {"ok": True}
    await sub_sessions.stop_with(db, run_id, task_id)
    return {"ok": True}


@router.get("/runs/{run_id}/redact")
async def before_redact(run_id: int, db: AsyncSession = Depends(get_session)) -> dict:
    """What the question before "erase details" needs. `started`: the work this run started, as far down as that goes:
    `ended` would be erased with it, `going` when it ends; `older_unknown`: some can't be told, so the numbers aren't all.
    `ssh_history`: the history of commands on other machines, which an erase leaves whole, has some of its."""
    from server.services import run_redact, ssh_nodes
    return {"started": (await run_redact.started(db, {run_id}))[1], "ssh_history": await ssh_nodes.has_commands_of(db, run_id)}


@router.post("/runs/{run_id}/redact")
async def redact_run_endpoint(run_id: int) -> dict:
    """The user's "erase details" for one run (`run_redact`), and for the work it started. No-op if it doesn't exist.
    `outputs` says how its files stand: `erased`; `later`, when the run, its job or a background command of it is still
    going; `failed`. `started`: as before the click (`before_redact`), now `ended` were erased."""
    from server.services import run_redact

    return {"redacted": True, **await run_redact.redact_run(run_id)}


@router.post("/runs/redact-all")
async def redact_all_endpoint() -> dict:
    """The same for every run. Returns the count touched."""
    from server.services import run_redact

    n, outputs = await run_redact.redact_all()
    return {"redacted": n, "outputs": outputs}
