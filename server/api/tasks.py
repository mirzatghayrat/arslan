"""Authenticated task inspection and revision."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from arslan.companion.contracts import Contract, TaskSpec
from server.auth import require_auth
from server.db.models import CompanionTask, TaskAction, TaskAttempt
from server.services.task_repository import TaskError, repository

router = APIRouter(dependencies=[Depends(require_auth)])


def api_error(exc: TaskError):
    status = 404 if exc.code == "task_not_found" else 422 if exc.code.startswith("invalid_") else 409
    return HTTPException(status, detail={"code": exc.code})


async def task_repository():
    try:
        async with repository() as repo:
            yield repo
    except TaskError as exc:
        raise api_error(exc) from exc


class Version(Contract):
    expected_version: Annotated[int, Field(ge=1, strict=True)]


class Revision(Version):
    spec: TaskSpec


@router.put("/tasks/{task_id}")
async def revise_task(task_id: str, body: Revision, repo=Depends(task_repository)):
    return await repo.revise(task_id, body.expected_version, body.spec)


@router.get("/tasks")
async def list_tasks(conversation_id: str | None = None, limit: int = Query(20, ge=1, le=100),
                     offset: int = Query(0, ge=0), active_only: bool = False,
                     driver: str | None = Query(None, pattern="^(host|expert|recipe|background)$"),
                     repo=Depends(task_repository)):
    query = select(CompanionTask).where(CompanionTask.owner_id == "local")
    if driver is not None:
        # Every task records its driver (checked_driver defaults to host).
        query = query.where(CompanionTask.privacy["driver"]["kind"].as_string() == driver)
    if conversation_id is not None:
        query = query.where(CompanionTask.conversation_id == conversation_id)
    else:       # SUB5b: across the whole app, a sub-session's tasks are left out; its own conversation lists them
        from server.services import sub_sessions
        query = query.where(sub_sessions.not_sub(CompanionTask.conversation_id))
    if active_only:
        query = query.where(CompanionTask.phase.in_(("queued", "running", "waiting_user", "verifying")))
    rows = (await repo.db.execute(query.order_by(CompanionTask.created_at.desc(), CompanionTask.id)
                                  .limit(limit).offset(offset))).scalars().all()
    return [await repo.present(row) for row in rows]


@router.get("/tasks/{task_id}")
async def task_detail(task_id: str, repo=Depends(task_repository)):
    row = await repo.get(task_id)
    attempts = (await repo.db.execute(select(TaskAttempt).where(TaskAttempt.task_id == row.id)
                                     .order_by(TaskAttempt.number))).scalars().all()
    actions = (await repo.db.execute(select(TaskAction).where(TaskAction.task_id == row.id)
                                    .order_by(TaskAction.created_at, TaskAction.id))).scalars().all()
    from server.services.task_validation import latest_report
    return {**await repo.present(row), "checkpoint": await repo.latest_checkpoint(row.id),
            "validation": await latest_report(repo, row),
            "attempts": [{"id": attempt.id, "number": attempt.number, "status": attempt.status,
                          "run_ids": attempt.run_ids} for attempt in attempts],
            "actions": [{"id": action.id, "version": action.version, "tool_key": action.tool_key,
                         "effect": action.effect, "status": action.status, "evidence": action.evidence,
                         "error_code": action.error_code} for action in actions]}


@router.get("/tasks/{task_id}/events")
async def task_events(task_id: str, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
                      repo=Depends(task_repository)):
    return await repo.events(task_id, after, limit)
