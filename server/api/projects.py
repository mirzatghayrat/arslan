"""Projects in two layers (0.1.56): the board, a project's plan, and how it moves.

The project row itself (name, type, summary, folder) keeps its routes in
companion.py; everything here writes the plan's own tables and `plan_version`, never
`projects.version` (which pins running tasks).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from arslan.companion.memory import MemoryError
from server.api.companion import USER, _repository
from server.api.permissions import _titles
from server.auth import require_auth
from server.db.models import ArslanMessage, ConversationContext, Project, ProjectEvent
from server.orchestrator.memory import OPENING
from server.services import materials, project_plan, project_templates, sub_sessions
from server.services.project_plan import PlanError

router = APIRouter(dependencies=[Depends(require_auth)])

FILES_LIMIT = 200


def _error(exc: PlanError) -> HTTPException:
    status = 404 if exc.code.endswith("not_found") else 409 if "conflict" in exc.code or exc.code in {
        "proposal_decided", "only_latest_advance", "no_current_level", "no_levels", "not_done",
        "open_checkpoints", "no_next_level"} else 422
    return HTTPException(status, detail={"code": exc.code, **exc.detail})


async def _project(repo, project_id: str) -> Project:
    row = await repo.db.get(Project, project_id)
    if row is None or row.owner_id != USER.owner_id:
        raise MemoryError("project_not_available")
    return row


@router.get("/project-templates")
async def templates(lang: str | None = None) -> list[dict]:
    language = project_templates.lang_of(lang)
    return [{"key": key, "levels": [{"name": names[language], "band": band} for band, names in levels]}
            for key, levels in project_templates.TEMPLATES.items()]


class DraftIn(BaseModel):
    template: Annotated[str, Field(max_length=30)]
    finish_line: Annotated[str, Field(max_length=400)] = ""
    lang: Annotated[str, Field(max_length=10)] | None = None
    #: §3.2 one model call, only when the user asks; `levels` = what the editor shows now.
    refine: bool = False
    levels: list[dict[str, Any]] | None = None


@router.post("/projects/draft")
async def draft(body: DraftIn) -> dict:
    """§3.1 the template draft, always without a model; with `refine`, the model adapts the
    given levels (or the template draft) to the finish line. A failed refine says so and
    returns the levels it was given, unchanged."""
    base = body.levels or project_templates.draft(body.template, body.finish_line, body.lang)
    if not body.refine:
        return {"levels": base, "source": "template"}
    from server.services import project_drafter
    refined = await project_drafter.refine(body.template, body.finish_line, body.lang, base)
    if refined is None:
        return {"levels": base, "source": "template", "refine_failed": True}
    return {"levels": refined, "source": "model"}


@router.get("/projects/board")
async def board(repo=Depends(_repository, scope="function")) -> dict:
    return await project_plan.board(repo.db, USER.owner_id)


@router.get("/projects/{project_id}/plan")
async def get_plan(project_id: str, repo=Depends(_repository, scope="function")) -> dict:
    return await project_plan.plan_of(repo.db, await _project(repo, project_id))


class PlanIn(BaseModel):
    expected_version: Annotated[int, Field(ge=0)]
    levels: list[dict[str, Any]]


@router.put("/projects/{project_id}/plan")
async def put_plan(project_id: str, body: PlanIn, repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        return await project_plan.put_plan(repo.db, project, body.expected_version, body.levels)
    except PlanError as exc:
        raise _error(exc) from exc


@router.post("/projects/{project_id}/checkpoints/{checkpoint_id}/{action}")
async def checkpoint(project_id: str, checkpoint_id: str, action: Literal["tick", "untick"],
                     repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        if action == "tick":
            await project_plan.tick(repo.db, project, checkpoint_id, actor="user")
        else:
            await project_plan.untick(repo.db, project, checkpoint_id, actor="user")
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


class HandoffIn(BaseModel):
    checkpoint_id: Annotated[str, Field(min_length=1, max_length=40)]
    conversation_id: Annotated[str, Field(min_length=1, max_length=50)]


@router.post("/projects/{project_id}/handoff")
async def handoff(project_id: str, body: HandoffIn, repo=Depends(_repository, scope="function")) -> dict:
    """§4.4 "交给 Arslan 起头": a background job in this conversation that ends done ticks
    the checkpoint. The conversation must already be set to this project."""
    from server.services import project_evidence
    project = await _project(repo, project_id)
    owner = (await repo.db.execute(select(ConversationContext.project_id).where(
        ConversationContext.id == body.conversation_id, ConversationContext.owner_id == USER.owner_id))).scalar()
    if owner != project.id:
        raise HTTPException(409, detail={"code": "conversation_not_in_project"})
    try:
        event = await project_evidence.record_handoff(repo.db, project, body.checkpoint_id, body.conversation_id)
    except PlanError as exc:
        raise _error(exc) from exc
    return {"id": event.id}


class AdvanceIn(BaseModel):
    #: 0.1.58 §5: what happens to unfinished checkpoints — required when there are any.
    leftover: Literal["move", "drop"] | None = None
    #: "为什么现在过关", kept with the advance as its evidence.
    note: Annotated[str, Field(max_length=200)] | None = None


@router.post("/projects/{project_id}/advance")
async def advance(project_id: str, body: AdvanceIn | None = None, repo=Depends(_repository, scope="function")) -> dict:
    """The user clears the current level by hand. With checkpoints still open and no
    `leftover`, 409 open_checkpoints + the list (the client asks, then sends it again)."""
    project = await _project(repo, project_id)
    try:
        await project_plan.advance(repo.db, project, actor="user",
                                   leftover=body.leftover if body else None, note=body.note if body else None)
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


class DecideIn(BaseModel):
    #: §5 the optional line on a decline ("还想再试一版"); the retro lists it (decline_notes).
    note: Annotated[str, Field(max_length=200)] | None = None
    #: 0.1.58 §5: accepting with checkpoints still open says what happens to them.
    leftover: Literal["move", "drop"] | None = None


@router.post("/projects/{project_id}/proposals/{event_id}/{decision}")
async def decide(project_id: str, event_id: str, decision: Literal["accept", "decline"],
                 body: DecideIn | None = None, repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        await project_plan.decide(repo.db, project, event_id, decision == "accept",
                                  note=body.note if body else None,   # decide() reads it on a decline only
                                  leftover=body.leftover if body else None)
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


@router.post("/projects/{project_id}/plan-proposals/{event_id}/{decision}")
async def decide_plan(project_id: str, event_id: str, decision: Literal["accept", "decline"],
                      repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        await project_plan.decide_plan(repo.db, project, event_id, decision == "accept")
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


@router.post("/projects/{project_id}/events/{event_id}/undo")
async def undo(project_id: str, event_id: str, repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        await project_plan.undo(repo.db, project, event_id)
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


class StageIn(BaseModel):
    stage: Literal["active", "done", "dropped"] | None = None
    paused: bool | None = None


@router.put("/projects/{project_id}/stage")
async def stage(project_id: str, body: StageIn, repo=Depends(_repository, scope="function")) -> dict:
    project = await _project(repo, project_id)
    try:
        await project_plan.set_stage(repo.db, project, stage=body.stage, paused=body.paused)
    except PlanError as exc:
        raise _error(exc) from exc
    return await project_plan.plan_of(repo.db, project)


@router.post("/projects/{project_id}/materials-notice-shown", status_code=204)
async def materials_notice_shown(project_id: str, repo=Depends(_repository, scope="function")) -> None:
    """#1378: the page said once that this project's conversations use its materials with any model (0115)."""
    (await _project(repo, project_id)).materials_notice = None


# ── its materials (#1378, docs/specs/2026-12-24-project-files.md) ─────────────

@router.get("/materials")
async def all_materials(repo=Depends(_repository, scope="function")) -> list[dict]:
    """Every material by its id, for choosing some for a project: two files of one name are two, told apart by the day."""
    return await materials.listed(repo.db)


@router.get("/projects/{project_id}/materials")
async def project_materials(project_id: str, repo=Depends(_repository, scope="function")) -> list[dict]:
    return await materials.listed(repo.db, (await _project(repo, project_id)).id)


@router.put("/projects/{project_id}/materials/{material_id}", status_code=204)
async def put_material(project_id: str, material_id: int, repo=Depends(_repository, scope="function")) -> None:
    """The permission: this project's conversations may use it from their next look-up on. Asking twice is one link."""
    if not await materials.put_in(repo.db, (await _project(repo, project_id)).id, material_id):
        raise HTTPException(404, detail={"code": "material_not_found"})


@router.delete("/projects/{project_id}/materials/{material_id}")
async def take_material_out(project_id: str, material_id: int, repo=Depends(_repository, scope="function")) -> dict:
    """Out of this project, nothing deleted. One that isn't in it is a success and stops nothing. `stopped`: the
    conversations with work running here, which stops; for a sub-session or a side chat the one it is under, which he can
    open."""
    running = await materials.take_out(repo.db, (await _project(repo, project_id)).id, material_id)
    shown = list(dict.fromkeys([await sub_sessions.root_of(repo.db, cid) for cid in running]))
    titles = await _titles(repo.db, set(shown))
    return {"stopped": [{"conversation_id": cid, "title": titles.get(cid, "")} for cid in shown]}


@router.get("/projects/{project_id}/events")
async def events(project_id: str, limit: int = Query(20, ge=1, le=100),
                 repo=Depends(_repository, scope="function")) -> list[dict]:
    """What happened, newest first — the page's "Arslan 最近做的" filters actor arslan."""
    project = await _project(repo, project_id)
    rows = (await repo.db.execute(select(ProjectEvent).where(
        ProjectEvent.project_id == project.id, ProjectEvent.kind != "activity",
    ).order_by(ProjectEvent.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": r.id, "kind": r.kind, "actor": r.actor, "payload": r.payload, "outcome": r.outcome,
             "created_at": r.created_at.isoformat() + "Z"} for r in rows]


@router.get("/projects/{project_id}/conversations")
async def conversations(project_id: str, repo=Depends(_repository, scope="function")) -> list[dict]:
    """Every conversation set to this project, most recently active first. SUB5d: a sub-session is listed with its
    `parent_id` (it takes its commander's project), and the window shows it under the conversation that started it."""
    project = await _project(repo, project_id)
    rows = (await repo.db.execute(select(ConversationContext.id, ConversationContext.kind, ConversationContext.parent_id)
                                  .where(ConversationContext.project_id == project.id,
                                         ConversationContext.owner_id == USER.owner_id))).all()
    parents = {cid: parent if kind == "sub" else None for cid, kind, parent in rows}
    ids = list(parents)
    if not ids:
        return []
    agg = {cid: (count, last) for cid, count, last in (await repo.db.execute(
        select(ArslanMessage.conversation_id, func.count(ArslanMessage.id), func.max(ArslanMessage.timestamp))
        .where(ArslanMessage.conversation_id.in_(ids)).group_by(ArslanMessage.conversation_id))).all()}
    first = dict((await repo.db.execute(
        select(ArslanMessage.conversation_id, func.min(ArslanMessage.id))
        .where(ArslanMessage.conversation_id.in_(ids), ArslanMessage.role == "user")
        .group_by(ArslanMessage.conversation_id))).all())
    openings = dict((await repo.db.execute(select(ArslanMessage.id, OPENING).where(
        ArslanMessage.id.in_(list(first.values()))))).all()) if first else {}
    out = []
    for cid in ids:
        count, last = agg.get(cid, (0, None))
        text = " ".join(str(openings.get(first.get(cid), "") or "").split())
        out.append({"conversation_id": cid, "messages": count,
                    "last_at": last.isoformat() + "Z" if last else None, "opening": text[:60] or None,
                    "parent_id": parents.get(cid)})
    return sorted(out, key=lambda r: r["last_at"] or "", reverse=True)


async def project_folder(db, project: Project) -> Path | None:
    """The project's folder (0.1.56: `workspace_ref` is it), as the user chose it (#1193: `project_folders.folder`, its
    recorded real path, never the path resolved again); None when it isn't there or isn't reopened."""
    from server.services import project_folders
    if not (project.workspace_ref or "").strip():
        return None
    return await project_folders.folder(db, project)


@router.get("/projects/{project_id}/files")
async def files(project_id: str, repo=Depends(_repository, scope="function")) -> dict:
    """The folder's top level: names only, folders first, secrets-named files left out."""
    from server.services.workspace_paths import is_secret_name
    project = await _project(repo, project_id)
    folder = await project_folder(repo.db, project)
    if folder is None:
        raw = (project.workspace_ref or "").strip()
        # #1193: there, but not reopened (replaced, a link, not confirmed): the page says so and how to choose it again
        changed = bool(raw) and os.path.isdir(os.path.expanduser(raw))
        return {"folder": project.workspace_ref or None, "exists": False, "changed": changed, "entries": [],
                "truncated": False}
    entries = []
    truncated = False
    for child in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name.startswith(".") or is_secret_name(child.name):
            continue
        if len(entries) >= FILES_LIMIT:
            truncated = True
            break
        entries.append({"name": child.name, "dir": child.is_dir()})
    return {"folder": str(folder), "exists": True, "entries": entries, "truncated": truncated}


# ── the retro at Done (§10) ──────────────────────────────────────────────────

@router.get("/projects/{project_id}/retro")
async def get_retro(project_id: str, repo=Depends(_repository, scope="function")) -> dict | None:
    from server.services import project_retro
    project = await _project(repo, project_id)
    return project_retro.view(await project_retro.latest(repo.db, project.id))


class RetroIn(BaseModel):
    lang: Annotated[str, Field(max_length=10)] | None = None


@router.post("/projects/{project_id}/retro")
async def write_retro(project_id: str, body: RetroIn, repo=Depends(_repository, scope="function")) -> dict:
    """Only when the user asks (one model call on their model); skippable."""
    from server.services import project_retro
    project = await _project(repo, project_id)
    try:
        return project_retro.view(await project_retro.write(repo.db, project, body.lang))
    except PlanError as exc:
        raise _error(exc) from exc
