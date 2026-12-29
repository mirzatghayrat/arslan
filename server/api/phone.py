"""Settings › Connections › Use on iPhone (docs/specs/mobile-bridge-protocol.md §6.1): the connected Bridge, paired
phones, a new pairing code, accepting or declining a request, revoking a phone. Behind the
API token like every setting; accepting is the user's click in Arslan's window.

And what the Bridge reads for a paired phone (§5.3): the status the phone's home screen shows
(the island's state), the conversation list, a conversation's history, and the files Arslan made — a run's artifacts, immutable snapshots with their size and
SHA-256, so the reference the phone holds always matches the bytes it later fetches.

And, the other way (§5.7, 2026-10-13): a file the phone sent, saved into the workspace's
Inbox/iPhone folder; the conversations the Bridge keeps a live socket on.

And (SUB5f, the user, 2026-11-15) a conversation's sub-sessions, view-only: how many there are on its list item, the
whole tree in its history's details, and one sub-session's transcript read through the conversation at its top."""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arslan.companion import source_links
from server.auth import require_auth
from server.db.companion_models import ConversationContext
from server.db.models import ArslanMessage, Run
from server.db.session import get_session
from server.orchestrator import turn_tools
from server.services import (artifact_store, background_jobs, desktop_status, opened_pages, phone_details, phone_ids,
                             phone_reads, phone_stats, settings_service)
from server.services import sub_sessions
from server.services.phone_bridge import BridgeUnavailable, hub
from server.services.phone_reads import PHONE_FILE_MAX, file_reference, iso as _iso, run_files  # noqa: F401

router = APIRouter(dependencies=[Depends(require_auth)])
logger = logging.getLogger(__name__)

#: The island's search tools (`SEARCH_TOOLS` in web/src/island/islandMachine.ts, plus any
#: browser_* tool). A test reads that file, so the two cannot drift apart.
SEARCH_TOOLS = frozenset({"web_search", "web_extract", "recall"})
#: How long a finished or stopped piece of work stays on the phone's mascot.
RESULT_SECONDS = 60


def phone_mascot(feed: dict, now: float) -> str:
    """The island's mood in the phone's words (§5.3 `mascot`), in the island's order: a card
    waiting, then work in flight (searching or working, by the newest run's latest step), then
    what finished in the last minute (done, or stopped when it failed or a schedule paused;
    nothing when you cancelled it), else idle."""
    if feed.get("awaiting"):
        return "approval"
    if feed.get("active"):
        newest = max(feed["active"], key=lambda a: a.get("started_at") or 0)
        tool = (newest.get("step") or {}).get("tool") or ""
        return "searching" if tool in SEARCH_TOOLS or tool.startswith("browser_") else "working"
    for event in reversed(feed.get("events") or []):
        if now - (event.get("at") or 0) > RESULT_SECONDS:
            break
        if event.get("kind") == "scheduled_paused":
            return "stopped"
        if event.get("kind") in ("turn_finished", "scheduled_finished"):
            outcome = event.get("outcome")
            if outcome == "ok":
                return "done"
            return "stopped" if outcome in ("error", "needs_review") else "idle"
    return "idle"


class Decision(BaseModel):
    accept: bool


@router.get("/phone")
async def phone_status():
    return hub.status()


@router.post("/phone/pairing")
async def new_pairing_code():
    try:
        return await hub.request_code()
    except BridgeUnavailable:
        raise HTTPException(503, "bridge_unavailable") from None


@router.post("/phone/requests/{request_id}")
async def decide(request_id: str, body: Decision):
    try:
        if not await hub.decide(request_id, body.accept):
            raise HTTPException(404, "request_not_found")
    except BridgeUnavailable:
        raise HTTPException(503, "bridge_unavailable") from None
    return {"request_id": request_id, "accepted": body.accept}


@router.delete("/phone/devices/{device_id}")
async def revoke(device_id: str):
    try:
        if not await hub.revoke(device_id):
            raise HTTPException(404, "device_not_found")
    except BridgeUnavailable:
        raise HTTPException(503, "bridge_unavailable") from None
    return {"device_id": device_id, "revoked": True}


@router.get("/phone/conversations")
async def phone_conversations(limit: int = Query(20, ge=1, le=100), kind: str | None = None,
                              before: str | None = None, db: AsyncSession = Depends(get_session)):
    """`conversations.result`: most recently active first, the same list as the window's sidebar. Q1:
    `kind=quick` lists the quick questions instead (they are never in the other list); `before` pages back
    to conversations strictly older than that `updated_at`, and `has_more` says whether any remain; the phone
    stops on `has_more: false`. Times are whole seconds, so a page never splits one: a page the limit would
    end inside a second ends before it, and a second that alone holds more than `limit` comes whole, the one
    page longer than `limit` (⓪Plan's review of #479: an inclusive `before` dead-ends in such a second)."""
    from server.api.conversations import conversation_list
    if kind not in (None, "quick"):
        raise HTTPException(400, "bad_request")
    try:
        older = _iso(before) if before else None
    except (ValueError, OverflowError):        # OverflowError: a valid time with no UTC, like year 1 at +05:00
        raise HTTPException(400, "bad_request") from None
    rows = [r for r in await conversation_list(db, quick=kind == "quick")
            if r.conversation_id != phone_ids.POCKET and (older is None or _iso(r.last_at) < older)]
    page = rows[:limit]
    if len(rows) > limit and _iso(rows[limit].last_at) == _iso(page[-1].last_at):
        edge = _iso(page[-1].last_at)
        page = [r for r in page if _iso(r.last_at) != edge] or [r for r in rows if _iso(r.last_at) == edge]
    trees = await sub_trees(db, [r.conversation_id for r in page])
    return {"conversations": [{"id": r.conversation_id, "title": r.title, "updated_at": _iso(r.last_at),
                               "kind": r.kind,
                               # INB4: phones keep the state without "done, not seen" until the Bridge frame lets a phone say it
                               # knows done_unseen (INB4's phone half, the user's nod). DELETE-BY: INB4's phone half.
                               "state": r.phone_state or r.state, "origin": r.origin, "preview": r.preview,
                               "files": r.files, **({"job": r.job} if r.job else {}),
                               # SUB5f: the whole tree under it; left out when it has none.
                               **({"sub": phone_reads.sub_counts(trees[r.conversation_id])}
                                  if trees.get(r.conversation_id) else {})}
                              for r in page],
            "has_more": len(rows) > len(page)}


@router.post("/phone/conversations/{conversation_id}/quick")
async def phone_new_quick(conversation_id: str, db: AsyncSession = Depends(get_session)):
    """Q1: store a new conversation as a quick question before its first message runs, so that turn
    already gets only the quick tools (arslan.QUICK_TOOLS) and learns nothing. Only a phone-made id with
    no messages yet: one that has messages ran with every tool and stays what it is. A retry is fine.
    `no_memory` is left as it is."""
    if not phone_ids.made_on_the_phone(conversation_id):
        raise HTTPException(400, "bad_request")
    if await db.scalar(select(ArslanMessage.id).where(ArslanMessage.conversation_id == conversation_id).limit(1)):
        raise HTTPException(409, "conversation_exists")
    row = await db.get(ConversationContext, conversation_id) or ConversationContext(id=conversation_id)
    if row.kind not in (None, "chat", "quick"):      # SUB3: a sub-session (or a side chat) stays what it is
        raise HTTPException(409, "conversation_exists")
    row.kind, row.no_learning = "quick", True
    db.add(row)
    await db.commit()
    return {"conversation_id": conversation_id, "kind": "quick"}


@router.post("/phone/conversations/{conversation_id}/chat")
async def phone_new_chat(conversation_id: str, db: AsyncSession = Depends(get_session)):
    """Q1b (#486 review, G1; the user, 2026-10-29): store an ordinary new conversation the phone started as `chat`
    before its first message runs, in the same call that checks it is still empty, as `quick` above. A phone-made
    id with no kind stored gets only the quick tools and learns nothing (arslan, task_context), so a quick question
    whose store failed never runs as an ordinary chat. A quick question (or any other kind) stays what it is: only
    `conversation.update` turns one into a chat. A retry is fine. `no_memory` and `no_learning` are left as they are."""
    if not phone_ids.made_on_the_phone(conversation_id):
        raise HTTPException(400, "bad_request")
    if await db.scalar(select(ArslanMessage.id).where(ArslanMessage.conversation_id == conversation_id).limit(1)):
        raise HTTPException(409, "conversation_exists")
    row = await db.get(ConversationContext, conversation_id) or ConversationContext(id=conversation_id)
    if row.kind not in (None, "chat"):
        raise HTTPException(409, "conversation_exists")
    row.kind = "chat"
    db.add(row)
    await db.commit()
    return {"conversation_id": conversation_id, "kind": "chat"}


class ConversationUpdate(BaseModel):
    kind: str


@router.post("/phone/conversations/{conversation_id}/update")
async def phone_update_conversation(conversation_id: str, body: ConversationUpdate,
                                    db: AsyncSession = Depends(get_session)):
    """Q1's `conversation.update`: a quick question becomes an ordinary chat, with every tool from its next
    turn. Only a quick question, or one already turned (a retry after a lost reply): an ordinary conversation,
    or SUB's `sub`, is `not_found` here and left as it is. From then on it learns like an ordinary conversation
    (the user, 2026-10-29; card, #3): the turn clears `no_learning` and stores its last message, after which the
    facts extractor reads (`learns_after_message_id`, migration 0078). One the phone made with no kind stored is
    read as quick (below) and turned the same way, its row made here. A retry changes neither: the user may
    have switched learning off in the window since.

    Not covered here (the other half of "its quick turns never teach"): remember and memory_note in later turns
    may still draw on the quick turns, which stay in the model's history. With INB2 (#475), a quick turn that
    called any of its tools is recorded as having read outside content, so an "about you" entry written in
    the turned conversation waits for the user. A quick turn with no tool is not recorded so: what the user said
    in it may still be saved as an "about you" entry directly.

    Refused while anything runs in the conversation (#490 review, 1; the Bridge answers `mac_busy`): a chat turn
    holds the conversation's lock from before it loads the quick context and stores its message, and registers
    its run only later; a job or a task may run on after a turn. The lock is held while it is turned, so a
    message queued behind it runs afterwards, as an ordinary turn."""
    from server.services import conversation_busy
    from server.ws import arslan as ws_arslan
    if body.kind != "chat":
        raise HTTPException(400, "bad_request")
    row = await db.get(ConversationContext, conversation_id)
    stored = row.kind if row else None
    # Q1b (#486 review, G1): one the phone made with no kind stored is read as quick (phone_ids.kind_of), once it
    # has messages; with none it was never started.
    kind = phone_ids.kind_of(conversation_id, stored)
    if kind not in ("quick", "chat") or (stored is None and not await db.scalar(
            select(ArslanMessage.id).where(ArslanMessage.conversation_id == conversation_id).limit(1))):
        raise HTTPException(404, "not_found")
    lock = ws_arslan._turn_lock(conversation_id)
    if lock.locked():
        raise HTTPException(409, "mac_busy")
    async with lock:
        if await conversation_busy.busy(db, conversation_id, holding_lock=True):
            raise HTTPException(409, "mac_busy")
        row = row or ConversationContext(id=conversation_id)
        if kind == "quick":
            row.no_learning = False
            row.learns_after_message_id = await db.scalar(select(func.max(ArslanMessage.id)).where(
                ArslanMessage.conversation_id == conversation_id)) or 0
        row.kind = "chat"
        db.add(row)
        await db.commit()
    return {"conversation_id": conversation_id, "kind": "chat"}


@router.get("/phone/conversations/{conversation_id}/history")
async def phone_history(conversation_id: str, limit: int = Query(50, ge=1, le=200),
                        db: AsyncSession = Depends(get_session)):
    """`chat.history.result`: the latest `limit` messages, oldest first. Ids are the message ids
    the Mac's final `chat.event` uses too, so the phone can merge the two. Arslan's replies carry
    the files their run made. A sub-session is `not_found` (`_off_the_phone`); the Bridge links a conversation
    only after this read answers, so the refusal keeps it unlinked too."""
    if await _off_the_phone(db, conversation_id):
        raise HTTPException(404, "not_found")
    rows = (await db.execute(
        select(ArslanMessage).where(ArslanMessage.conversation_id == conversation_id)
        .order_by(ArslanMessage.id.desc()).limit(limit))).scalars().all()
    under = await _links(db, rows)
    messages = [_phone_message(m, under.get(m.id, "")) for m in reversed(rows)]
    # §5.7: one envelope holds it all; the oldest go first, and the phone is told. §5.10: `details` first.
    details = await phone_details.details(db, conversation_id)
    if tree := (await sub_trees(db, [conversation_id])).get(conversation_id):
        details["sub_sessions"] = tree                    # SUB5f: a commander's whole tree, as the Mac's panel lists it
    messages, truncated = phone_reads.fit_history(conversation_id, messages, details)
    return {"conversation_id": conversation_id, "messages": messages, "details": details,
            **({"truncated": True} if truncated else {})}


async def _links(db: AsyncSession, rows: list[ArslanMessage]) -> dict[int, str]:
    """By message, the links that stand under a reply on the phone, as its `stream_end` gave them (`links_text`). For a
    turn's reply alone: not a job's result, a command's end or a choice card, and not one that holds them in its text."""
    replies = {m.id: m.run_id for m in rows if m.role == "arslan" and m.run_id and not (m.job_outcome or m.background_end)
               and m.content and not m.content.endswith(turn_tools.MARK_ALONE)
               and not source_links.has_footer(m.display_content or m.content)}
    found = await opened_pages.links(db, await opened_pages.of_runs(db, list(replies.values())))
    return {message: found.get(run, "") for message, run in replies.items()}


def _phone_message(m: ArslanMessage, links: str = "", *, view_only: bool = False) -> dict:
    """One message as `chat.history.result` has it, `links` (`_links`) after its text. `view_only` (SUB5f, a sub-session's
    transcript): text only, with no files and no run (a sub-session's runs and files stay `not_found` on the phone, SUB3),
    and its brief, the commander's words in the user's role, says so (`source: "commander"`)."""
    out = {"id": str(m.id), "role": "user" if m.role == "user" else "assistant",
           "text": (m.display_content or m.content) + links, "ts": _iso(m.timestamp),
           "attachments": [] if view_only else run_files(m.run_id),
           **({"run_id": m.run_id} if m.run_id and not view_only else {})}
    if m.role == "user":
        # §5.7: who typed it — the phone ("from iPhone") or a Mac window.
        out["source"] = ("commander" if view_only and m.source == sub_sessions.BRIEF_SOURCE
                         else "phone" if m.source == "phone" else "mac")
    return out


@router.get("/phone/conversations/{conversation_id}/sub-sessions/{sub_session_id}/history")
async def phone_sub_session_history(conversation_id: str, sub_session_id: str, limit: int = Query(50, ge=1, le=200),
                                    db: AsyncSession = Depends(get_session)):
    """SUB5f (the user, 2026-11-15): one sub-session's transcript for the phone, view-only. The latest `limit`
    messages, oldest first, in the phone history's shape, limit and envelope budget (`phone_history`), text only
    (`_phone_message`). Read only through the conversation at the top of its tree, itself one the phone may read:
    anything else is `not_found` (another conversation's sub-session, an unknown id, a deleted one's tombstone, a side
    chat, the commander itself, or a commander that is itself a sub-session).

    It never links. The Bridge links a conversation for a phone only after `phone_history` answers for that id (its
    `linkNamed` probe), and that still refuses a sub-session; this read writes nothing, so the phone can't write to
    what it read: a message the phone marks on the sub-session's socket is refused there too
    (`ws.arslan.phone_view_only`)."""
    if conversation_id == phone_ids.POCKET or await _off_the_phone(db, conversation_id) \
            or sub_session_id not in (await sub_sessions.tree(db, conversation_id))[1:]:
        raise HTTPException(404, "not_found")
    rows = (await db.execute(
        select(ArslanMessage).where(ArslanMessage.conversation_id == sub_session_id)
        .order_by(ArslanMessage.id.desc()).limit(limit))).scalars().all()
    under = await _links(db, rows)
    messages = [_phone_message(m, under.get(m.id, ""), view_only=True) for m in reversed(rows)]
    named = {"sub_session_id": sub_session_id, "view_only": True}
    messages, truncated = phone_reads.fit_history(conversation_id, messages, extra=named)
    return {"conversation_id": conversation_id, **named, "messages": messages,
            **({"truncated": True} if truncated else {})}


async def sub_trees(db: AsyncSession, roots: list[str]) -> dict[str, list[dict]]:
    """SUB5f: the sub-sessions under each of these conversations, at every level, as `details.sub_sessions` lists
    them: `{id, title, state, depth, parent_id}`, depth 1 a child of the root. In the Mac panel's order
    (`SubSessionBar`): each one followed by its own, siblings most recently active first. A root with none is left
    out. Only sub-sessions (`sub_sessions.tree`'s rule, kind `sub`): never a side chat or a deleted one's tombstone.

    `state` is the window's (`phone_reads.sub_status` over `conversation_list(sub=True)`'s row). One with no message
    yet (between its row's commit and its brief's) has no row there; its stored `sub_state` says: working or summing
    is running, interrupted is interrupted, else ended. `title` is its first user message (its brief), as the list
    names a conversation, in the words shown (a framed brief's own)."""
    from server.api.conversations import _TITLE_CHARS, conversation_list
    edges = (await db.execute(select(ConversationContext.id, ConversationContext.parent_id,
                                     ConversationContext.sub_state).where(
        ConversationContext.kind == sub_sessions.SUB, ConversationContext.parent_id.isnot(None)))).all()
    below: dict[str, list[str]] = {}
    for cid, parent, _ in edges:
        below.setdefault(parent, []).append(cid)
    if not any(root in below for root in roots):
        return {}
    stored = {cid: state for cid, _, state in edges}
    listed = {r.conversation_id: (n, r) for n, r in enumerate(await conversation_list(db, sub=True))}
    trees: dict[str, list[tuple[str, int, str]]] = {}
    for root in roots:
        found: list[tuple[str, int, str]] = []
        seen = {root}

        def walk(parent: str, depth: int) -> None:
            for cid in sorted(below.get(parent, ()), key=lambda c: (c not in listed, listed.get(c, (0,))[0], c)):
                if cid in seen:
                    continue
                seen.add(cid)
                found.append((cid, depth, parent))
                walk(cid, depth + 1)
        walk(root, 1)
        if found:
            trees[root] = found
    ids = [cid for tree in trees.values() for cid, _, _ in tree]
    first = dict((await db.execute(select(ArslanMessage.conversation_id, func.min(ArslanMessage.id)).where(
        ArslanMessage.conversation_id.in_(ids), ArslanMessage.role == "user")
        .group_by(ArslanMessage.conversation_id))).all())
    words = {m.conversation_id: m.display_content or m.content for m in (await db.execute(
        select(ArslanMessage).where(ArslanMessage.id.in_(list(first.values()))))).scalars()}

    def state(cid: str) -> str:
        if cid in listed:
            row = listed[cid][1]
            return phone_reads.sub_status(row.state, row.outcome)
        return {sub_sessions.WORKING: "running", sub_sessions.SUMMING: "running",
                sub_sessions.INTERRUPTED: "interrupted"}.get(stored.get(cid) or "", "ended")
    return {root: [{"id": cid, "title": " ".join((words.get(cid) or "").split())[:_TITLE_CHARS], "state": state(cid),
                    "depth": depth, "parent_id": parent} for cid, depth, parent in tree]
            for root, tree in trees.items()}


@router.get("/phone/runs/{run_id}/files")
async def phone_run_files(run_id: int, db: AsyncSession = Depends(get_session)):
    """The files one turn made, offered to the phone when the turn ends (its stream_end names the run). A run in the
    retired pocket is not there for a phone (Q1 #4), nor one in a sub-session (SUB3)."""
    run = await db.get(Run, run_id)
    if run is None or run.conversation_id == phone_ids.POCKET or await _off_the_phone(db, run.conversation_id):
        raise HTTPException(404, "run_not_found")
    return {"files": run_files(run_id)}


async def _off_the_phone(db: AsyncSession, conversation_id: str | None) -> bool:
    """SUB3 (⓪Plan's review of #750): a sub-session is reached through the conversation that started it, never by a
    phone holding its id. Its history, its runs and their files answer as for something that isn't there, as the
    retired pocket's runs do; no frame changes."""
    return bool(conversation_id) and bool(await sub_sessions.sub_ids(db, [conversation_id]))


@router.get("/phone/files/{file_id}")
async def phone_file(file_id: str, db: AsyncSession = Depends(get_session)):
    """`file.get`: the bytes of one artifact, checked against its manifest (size and SHA-256)
    before they leave. Only an artifact of a run that exists, as with the window's download, and never one of a run in
    the retired pocket (Q1 #4): `file.get` names no conversation, so the Bridge's door check can't see it, and older
    phones still have these ids cached (#525 review)."""
    match = re.fullmatch(r"run_(\d+)_.+", file_id)
    run = await db.get(Run, int(match.group(1))) if match is not None else None
    if run is None or run.conversation_id == phone_ids.POCKET or await _off_the_phone(db, run.conversation_id):
        raise HTTPException(404, "file_unavailable")
    try:
        metadata, data = artifact_store.read_owned(int(match.group(1)), file_id)
    except (OSError, ValueError):
        raise HTTPException(404, "file_unavailable") from None
    if metadata.get("from_tool"):              # never offered to the phone (phone_reads.run_files)
        raise HTTPException(404, "file_unavailable")
    reference = file_reference(metadata)
    if reference is None:
        raise HTTPException(413, "too_large")
    return {"file": reference, "data": base64.b64encode(data).decode()}


@router.get("/phone/status")
async def phone_snapshot(db: AsyncSession = Depends(get_session)):
    """`status.snapshot` (§5.3) without what only the Bridge knows (its device name, the time):
    the island's state as the mascot, the jobs still running (as job_update frames, which the
    Bridge maps to job.event bodies like every other job update) and the cards waiting.
    Presence is "online" because this answered; the phone marks a Mac silent for 90 s offline.
    `high_risk_mac_only` stays false until that switch exists (§6.1)."""
    # Q1 #4 (#525): a card waiting in the retired pocket is answered on the Mac only, so the phone neither counts it
    # nor sees the mascot turn to "approval" for it.
    feed = desktop_status.island_feed()
    feed["awaiting"] = desktop_status.awaiting_count(excluding=phone_ids.POCKET)
    running = background_jobs.active()
    subs = await sub_sessions.sub_ids(db, [job.conversation_id for job in running])     # SUB2
    return {"presence": "online", "mascot": phone_mascot(feed, time.time()),
            "jobs": [_clean_job(job.frame()) for job in running if job.conversation_id not in subs],
            "waiting_approvals": feed["awaiting"], "high_risk_mac_only": False,
            "activity": await phone_reads.activity(db), **await _stats(db),
            # IPB (§5.11): the one part of `mac` only Arslan knows; the Bridge adds the Mac's own readings.
            "mac": {"sleep": {"kept_awake": await kept_awake(db)}}}


def _clean_job(frame: dict) -> dict:
    """A running job's free text as `outcomes` titles have it (`phone_stats.clean_text`): a lone surrogate in a
    goal failed the whole snapshot (#651 review). L7-6: a goal's `goal_state` is dropped whole: its descriptions and
    step are free text too, and the Bridge drops the key anyway."""
    frame.pop("goal_state", None)
    frame["goal"] = phone_stats.clean_text(frame.get("goal"))
    if frame.get("step"):
        frame["step"] = phone_stats.clean_text(frame["step"])
    for criterion in frame.get("criteria") or ():
        criterion["description"] = phone_stats.clean_text(criterion.get("description"))
    return frame


async def _stats(db: AsyncSession) -> dict:
    """`week` and `outcomes` (§5.9), or neither: they are optional, and a failure in them must not fail the
    snapshot, which the phone would read as the Mac being offline (#647 review F2)."""
    try:
        return await phone_stats.blocks(db)
    except Exception as exc:  # noqa: BLE001 — logged, and the snapshot goes out without them
        logger.warning("phone snapshot: week and outcomes left out: %s", type(exc).__name__)
        return {}


async def kept_awake(db: AsyncSession) -> bool:
    """Whether Arslan holds the Mac awake right now: the desktop shell's rule (`want_sleep_assertion`,
    desktop/src-tauri/src/resident.rs), from the same two inputs it reads (/desktop/status). A test pins them."""
    return await settings_service.keep_awake_enabled(db) and desktop_status.snapshot()["working"] > 0


@router.get("/phone/runs/{run_id}")
async def phone_run(run_id: int, db: AsyncSession = Depends(get_session)):
    """`run.result`: one turn or task, for quick review — its steps (a command's exit code and
    last lines, an edit's line diff, a new file's first lines), and the files it made. A run in a sub-session is
    one that isn't there (SUB3): its answer would name the sub-session."""
    detail = await phone_reads.run_detail(db, run_id)
    if detail is None or await _off_the_phone(db, detail["conversation_id"]):
        raise HTTPException(404, "run_not_found")
    return detail


class TaskStart(BaseModel):
    goal: str
    criteria: list[str] = []
    sent_at: str | None = None      # the envelope's `ts`: when the phone sent it (presence.said_at)


@router.post("/phone/tasks")
async def phone_start_task(body: TaskStart):
    """`task.start`: a task handed over from the phone becomes its own conversation and a
    background job, exactly as if it had been started on the Mac."""
    try:
        return await phone_reads.start_task(body.goal, body.criteria, body.sent_at)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/phone/tasks/{job_id}/stop")
async def phone_stop_task(job_id: str):
    if not phone_reads.stop_task(job_id):
        raise HTTPException(404, "task_not_running")
    return {"job_id": job_id, "stopped": True}


# ------------------------------------------------------------------ files from the phone (§5.7)

#: A saved name's length in characters, and in UTF-8 bytes (APFS allows 255; " (12)" must fit).
INBOX_NAME_MAX = 120
INBOX_NAME_BYTES = 200
_UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f:]")


def inbox_name(name: str) -> str:
    """One plain file name from whatever the phone called it: the last path component, no
    leading dots or spaces (never hidden, never "..") and no control characters or colons,
    capped with its extension kept; "file" when nothing is left."""
    last = re.split(r"[/\\]", name or "")[-1]
    clean = _UNSAFE_NAME.sub("_", last).strip().lstrip(".").strip()
    if not clean:
        return "file"
    stem, dot, ext = clean.rpartition(".")
    if not (dot and stem and len(ext) <= 16):
        stem, ext = clean, ""
    suffix = "." + ext if ext else ""
    cut = False
    while stem and (len(stem) + len(suffix) > INBOX_NAME_MAX or len((stem + suffix).encode()) > INBOX_NAME_BYTES):
        stem, cut = stem[:-1], True
    return ((stem.rstrip() if cut else stem) or "file") + suffix


def save_inbox_file(workspace: Path, name: str, data: bytes) -> Path:
    """<workspace>/Inbox/iPhone/<local date>/<name>; a name already there becomes "name (2).ext".
    Created exclusively, so two files of the same name never overwrite each other.

    #1226: through descriptors held on the work folder, never by path (`workspace_paths.open_inside`: mkdirat, then
    openat O_NOFOLLOW from the pinned folder; the file openat O_CREAT|O_EXCL|O_NOFOLLOW in the last one). A sandboxed
    command can write the work folder, and what it left running can swap a folder on the way for a link after a check
    by path; a link on the way is refused (OSError), never followed."""
    from server.services import root_pin
    from server.services.workspace_paths import PathEscape, open_inside, pin_root
    parts = ("Inbox", "iPhone", datetime.now().astimezone().strftime("%Y-%m-%d"))
    try:
        pinned = pin_root(workspace)
    except PathEscape:
        raise OSError("inbox_workspace_changed") from None
    try:
        try:
            folder_fd = open_inside(pinned, parts, make=True)
        except PathEscape:
            raise OSError("inbox_outside_workspace") from None
        try:
            plain = Path(name)
            for n in range(1, 1000):
                file_name = name if n == 1 else f"{plain.stem} ({n}){plain.suffix}"
                try:
                    fd = os.open(file_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 0o666, dir_fd=folder_fd)
                except FileExistsError:
                    continue
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                return pinned.path.joinpath(*parts, file_name)
            raise OSError("inbox_name_taken")
        finally:
            os.close(folder_fd)
    finally:
        root_pin.release([pinned])


class InboxFile(BaseModel):
    name: str
    mime_type: str = "application/octet-stream"
    data: str                      # standard base64 of the bytes
    sha256: str                    # hex of the bytes, as the phone's FileReference says


@router.post("/phone/inbox")
async def phone_inbox(body: InboxFile, db: AsyncSession = Depends(get_session)):
    """A file the phone sent (`file.offer` with its asset, already decrypted and checked by the
    Bridge): saved in the workspace so the agent can open the original with its own tools."""
    if len(body.data) > (PHONE_FILE_MAX + 2) // 3 * 4 + 4:
        raise HTTPException(413, "too_large")
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "malformed") from None
    if len(data) > PHONE_FILE_MAX:
        raise HTTPException(413, "too_large")
    if hashlib.sha256(data).hexdigest() != body.sha256.strip().lower():
        raise HTTPException(422, "sha256_mismatch")
    workspace = await settings_service.workspace_dir(db)
    if workspace is None:                      # a chosen folder that is gone: never somewhere else
        raise HTTPException(503, "workspace_unavailable")
    try:
        path = await asyncio.to_thread(save_inbox_file, Path(workspace), inbox_name(body.name), data)
    except OSError:
        raise HTTPException(503, "inbox_unavailable") from None
    return {"path": str(path), "name": path.name, "mime_type": body.mime_type or "application/octet-stream",
            "size": len(data)}


# ------------------------------------------------------------------ live conversations (§5.7)

@router.get("/phone/live")
async def phone_live(limit: int = Query(20, ge=1, le=50), db: AsyncSession = Depends(get_session)):
    """The conversations the Bridge keeps a socket open on, so their answers, progress and
    shared cards reach the phone live: the newest `limit`, then every one with a running job.
    Never a temporary conversation: closing a socket on one clears its unsaved turn."""
    from server.api.conversations import conversation_list
    newest = [r.conversation_id for r in await conversation_list(db)]     # SUB5d: the list without sub-sessions
    jobs = [job.conversation_id for job in background_jobs.active()]
    subs = await sub_sessions.sub_ids(db, jobs)           # SUB2: a running sub-session stays off the phone too
    jobs = [cid for cid in jobs if cid not in subs]
    temporary = set((await db.execute(
        select(ConversationContext.id).where(ConversationContext.id.in_(newest + jobs),
                                             ConversationContext.temporary.is_(True)))).scalars())
    newest = [cid for cid in newest if cid not in temporary][:limit]
    return {"conversation_ids": list(dict.fromkeys(newest + [cid for cid in jobs if cid not in temporary]))}
