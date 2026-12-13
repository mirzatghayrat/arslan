"""Learned practices in Brain (0.1.52 S5): list them, accept or undo, pin, delete.
Only the user changes a lesson's status here; Arslan's own capture is lessons.py."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, select

from server.auth import require_auth
from server.db import session as db_session
from server.db.models import Judgment, Lesson
from server.services import lessons

router = APIRouter(dependencies=[Depends(require_auth)])


class LessonStatus(BaseModel):
    status: Literal["active", "archived"]
    # F4 (#460 review): the `updated_at` of the row Memory's sheet showed. A row that changed since (a
    # merge counted it up or rewrote it, or a deleted id was reused by a new lesson) is refused, not
    # switched on. Switching on requires it, so no way in skips the check (#466 review); retiring does
    # not (the chat's Undo).
    expected_updated_at: str | None = None


class LessonPin(BaseModel):
    pinned: bool


@router.get("/lessons")
async def list_lessons(status: Literal["active", "proposed", "stale", "archived"] | None = Query(None),
                       limit: int = Query(200, ge=1, le=500)):
    async with db_session.AsyncSessionLocal() as db:
        q = select(Lesson).order_by(Lesson.updated_at.desc(), Lesson.id.desc()).limit(limit)
        if status:
            q = q.where(Lesson.status == status)
        return [lessons.present(row) for row in (await db.scalars(q)).all()]


async def _change(lesson_id: int, *, edit=None, expected_updated_at: str | None = None, **values) -> dict:
    from datetime import datetime
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(Lesson, lesson_id)
        if row is None:
            raise HTTPException(404, "lesson_not_found")
        if expected_updated_at is not None and lessons.present(row)["updated_at"] != expected_updated_at:
            raise HTTPException(409, "lesson_version_conflict")
        for key, value in values.items():
            setattr(row, key, value)
        if edit is not None:
            edit(row)
        row.updated_at = datetime.utcnow()
        await db.commit()
        return lessons.present(row)


@router.post("/lessons/{lesson_id}/status")
async def lesson_status(lesson_id: int, body: LessonStatus):
    """Switch on one that is not in effect, or restore (active); undo or retire (archived, restorable).
    INB1: switching one on drops why it was not in effect (the reason, the rival, the failure count);
    Memory shows the full text and that reason before the user switches it on, and sends the
    `updated_at` it showed (F4)."""
    if body.status == "active" and body.expected_updated_at is None:
        raise HTTPException(422, "lesson_version_required")
    return await _change(lesson_id, status=body.status, edit=lessons.switched_on if body.status == "active" else None,
                         expected_updated_at=body.expected_updated_at)


@router.post("/lessons/{lesson_id}/pin")
async def lesson_pin(lesson_id: int, body: LessonPin):
    return await _change(lesson_id, pinned=body.pinned)


@router.get("/conversations/{conversation_id}/folder-rules")
async def conversation_folder_rules(conversation_id: str):
    """K10-1 / L11-0: the rules files this conversation follows, for Overview (each with its text), and whether the
    switch is on. Read only; the same exact-name, no-link reads as the turn's block."""
    from server.services import folder_rules
    return await folder_rules.listing(conversation_id)


@router.delete("/lessons/{lesson_id}")
async def delete_lesson(lesson_id: int):
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(Lesson, lesson_id)
        if row is None:
            raise HTTPException(404, "lesson_not_found")
        await db.delete(row)
        # JUDGE1: the judgments ledger's rows keyed to it (merge, conflict, applied) go too. The candidate side of a
        # question is never kept as text (judgment's `redact`), so no row elsewhere still holds this lesson's words.
        await db.execute(delete(Judgment).where(Judgment.ref == f"lesson:{lesson_id}"))
        # T1b: and every turn kept for native replay whose status block carried it (its receipt names it)
        from server.orchestrator import turn_replay
        await turn_replay.forget(db, lessons=[lesson_id])
        await db.commit()
    return {"id": lesson_id, "deleted": True}
