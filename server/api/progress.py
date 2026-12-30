"""The progress page: the tasks of some days, and one task. Read only."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth import require_auth
from server.db.session import get_session
from server.services import progress_page

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/progress/runs")
async def progress_runs(days: int = Query(7), db: AsyncSession = Depends(get_session)) -> dict:
    """The tasks of the last 7 or 30 local days: what waits, the totals, each day's, each model's, and the rows
    (progress_page.listing)."""
    if days not in progress_page.RANGES:
        raise HTTPException(422, detail={"code": "days_not_offered"})
    return await progress_page.listing(db, days)


@router.get("/progress/runs/{run_id}")
async def progress_run(run_id: int, db: AsyncSession = Depends(get_session)) -> dict:
    """One task with what is folded into it (progress_page.detail)."""
    found = await progress_page.detail(db, run_id)
    if found is None:
        raise HTTPException(404, detail={"code": "run_not_found"})
    return found
