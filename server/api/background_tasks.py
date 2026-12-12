"""L6 (#1266): the window's list of background commands, and its Stop (`server/services/background_tasks.py`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from server.auth import require_auth
from server.services import background_tasks

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/background-tasks")
async def list_background_tasks(conversation_id: str | None = None) -> dict:
    """This conversation's tasks (running first, then the last ended ones), and what runs in other conversations."""
    return background_tasks.listed(conversation_id)


@router.post("/background-tasks/{task_id}/stop")
async def stop_background_task(task_id: str) -> dict:
    """The user's Stop: the task's process group ends, and the model is told in its conversation that the user
    stopped it."""
    task = background_tasks.get(task_id)
    if task is None:
        raise HTTPException(404, detail="not_found")
    stopped = await background_tasks.stop(task, by="user")
    return {"stopped": stopped, "task": task.row()}
