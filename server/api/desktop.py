"""The desktop shell's one window into the backend while its window is hidden (0.1.41).

Loopback + the existing API token (router-level `require_auth`). Returns counts,
the two desktop settings, and notification events newer than `after`. Events
never carry message text: a conversation's "title" is the start of its first
user message, so only a scheduled task's user-chosen name is included.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from server.auth import require_auth
from server.db.models import ArslanMessage, ScheduledTask
from server.db.session import get_session
from server.services import app_events, desktop_status, proactive_service, settings_service

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/desktop/status")
async def get_desktop_status(after: int = Query(0, ge=0),
                             db: AsyncSession = Depends(get_session)) -> dict:
    read = desktop_status.snapshot(after)
    desktop_status.polled()
    snapshot = await _under_commanders(db, read, named=False)
    task_ids ={e["task_id"] for e in snapshot["events"] if e.get("task_id") is not None}
    names: dict[int, str] = {}
    if task_ids:
        rows = await db.execute(select(ScheduledTask.id, ScheduledTask.name)
                                .where(ScheduledTask.id.in_(task_ids)))
        names = {task_id: (name or "")[:80] for task_id, name in rows.all()}
    for event in snapshot["events"]:
        event["task_name"] = names.get(event.get("task_id"), "") if event.get("task_id") else ""
    snapshot["keep_awake"] = await settings_service.keep_awake_enabled(db)
    snapshot["notifications"] = await settings_service.desktop_notifications_enabled(db)
    snapshot["quiet_hours"] = await proactive_service.in_quiet_hours_now()
    # Mobile bridge §6.1: the shell starts the Arslan Bridge only while this is on.
    snapshot["phone_bridge"] = await settings_service.phone_bridge_enabled(db)
    return snapshot


class ShellEvent(BaseModel):
    """What only the shell knows: a notification shown, held back or clicked, an update looked for or installed, and
    that the user quits. A kind, an id (the notification's, or a version) and a word, each from `app_events.FROM_SHELL`."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: str
    id: str = ""
    word: str = ""


@router.post("/desktop/event")
async def post_desktop_event(body: ShellEvent) -> dict:
    """The shell's one way into the butler's records. `recorded` false: known already, or nothing to record it for."""
    try:
        return {"recorded": await app_events.report(body.kind, body.id, body.word)}
    except ValueError:
        raise HTTPException(status_code=422, detail="not an event of the shell's") from None


@router.get("/island/feed")
async def get_island_feed(after: int = Query(0, ge=0),
                          db: AsyncSession = Depends(get_session)) -> dict:
    """The on-screen island (0.1.51 I1): work in flight with its latest step and
    plan, cards waiting, recent events with a title and summary. Unlike the status
    endpoint (read for notifications that can show on a locked screen), this one is
    read only by the island, which macOS keeps out of screenshots and shares."""
    feed = await _under_commanders(db, desktop_status.island_feed(after), named=True)
    task_ids ={e["task_id"] for e in feed["events"] if e.get("task_id") is not None}
    if task_ids:
        rows = await db.execute(select(ScheduledTask.id, ScheduledTask.name)
                                .where(ScheduledTask.id.in_(task_ids)))
        names = {task_id: (name or "")[:80] for task_id, name in rows.all()}
        for event in feed["events"]:
            if event.get("task_id") is not None and not event.get("title"):
                event["title"] = names.get(event["task_id"]) or None
    feed["enabled"] = await settings_service.island_enabled(db)
    feed["hands"] = await _hands_activity()
    return feed


async def _under_commanders(db: AsyncSession, feed: dict, *, named: bool) -> dict:
    """SUB5b: these sum up the whole app, and on the Mac a sub-session is listed under its commander, so its work
    counts as the commander's (`desktop_status.under_commanders`). The island names the commander as the window's list
    does, by its first message from the user; the status endpoint carries no text."""
    from server.services import sub_sessions
    tops = await sub_sessions.commanders(db, desktop_status.conversations_in_view(feed))
    names: dict[str, str] = {}
    if tops and named:
        first = select(ArslanMessage.conversation_id, func.min(ArslanMessage.id).label("mid")).where(
            ArslanMessage.role == "user", ArslanMessage.conversation_id.in_(set(tops.values()))
        ).group_by(ArslanMessage.conversation_id).subquery()
        rows = await db.execute(select(first.c.conversation_id, ArslanMessage.display_content, ArslanMessage.content)
                                .join(ArslanMessage, ArslanMessage.id == first.c.mid))
        names = {cid: shown or content or "" for cid, shown, content in rows.all()}
    return desktop_status.under_commanders(feed, tops, names)


async def _hands_activity() -> dict | None:
    """Hands v2 §6.6: what a borrow or takeover is doing now (waiting for the user's pause,
    borrowing, taken over, paused), for the island's lines and buttons. None when Hands is not
    running or says nothing - the island then shows what it always did."""
    from server.services import hands_client
    if not hands_client.running():
        return None
    try:
        reply = await hands_client.call("activity_status", {}, timeout=1, start=False)
    except hands_client.HandsUnavailable:
        return None
    takeover = reply.get("takeover") if isinstance(reply.get("takeover"), dict) else {}
    borrow = reply.get("borrow") if reply.get("borrow") in ("waiting", "borrowing") else None
    if not borrow and not takeover.get("active"):
        return None
    # §15 A18: the borrow is a visit to another desktop (or about to be one): the app it is for.
    visit = reply.get("visit") if isinstance(reply.get("visit"), dict) else {}
    desk = visit.get("app") if visit.get("active") else visit.get("going")
    return {"borrow": borrow, "desk": str(desk)[:80] if desk else None,
            "takeover": {"active": True, "paused": bool(takeover.get("paused")),
                         "remaining_s": int(takeover.get("remaining_s") or 0)} if takeover.get("active") else None}


@router.get("/about")
async def get_about() -> dict:
    """D2 (0.1.55): the running version and the latest release notes — for
    the last line of Settings and the fresh-install check."""
    from server.services import release_notes
    return release_notes.about()
