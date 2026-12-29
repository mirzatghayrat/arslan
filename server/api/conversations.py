"""Conversation-scoped recap — runs + growth events merged into one timeline."""
from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, func, select

from server.auth import require_auth
from server.db.session import get_session
from server.db.models import (
    AppEvent,
    ApprovalEvent,
    ArslanMessage,
    ArslanSummary,
    ConversationEvent,
    DistilledSession,
    MemoryRead,
    MemorySuppression,
    PermissionGrant,
    Run,
)
from server.schemas import (
    ConversationListItem,
    ConversationUsageOut,
    RecapOut,
    ScopeUsageOut,
)
from server.services import conversation_titles

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/conversations", response_model=list[ConversationListItem])
async def list_conversations(
    db: AsyncSession = Depends(get_session),
) -> list[ConversationListItem]:
    """Every conversation that has messages, most recently active first; quick questions (Q1) are left
    out: they have a list of their own on the phone and never reach the sidebar. SUB5d: sub-sessions are in it, each
    with its `parent_id`, so the window's sidebar builds the tree; every phone route still leaves them out (SUB2)."""
    return await conversation_list(db, sub=True)


async def conversation_list(db: AsyncSession, *, quick: bool = False, sub: bool = False) -> list[ConversationListItem]:
    """Every conversation that has messages, most recently active first: the ordinary ones, or with
    `quick` only the stored quick questions (Q1, migration 0071). With `sub` (the window's list only, SUB5d) the
    sub-sessions too.

    🔴 The point of this endpoint is DISCOVERY. Every sibling here takes the id
    as a path parameter, which silently made the frontend's localStorage the
    only record of what existed — and in the packaged app that record does not
    survive a restart. The rows were never lost; they were unreachable.

    Auth-gated by the router dependency, and that matters more here than for the
    by-id endpoints: this one hands back the user's own opening sentences
    without needing an id to be guessed first.
    """
    # 🔴 Injected session, unlike this file's older endpoints which open
    # `AsyncSessionLocal()` directly. That difference is deliberate:
    # the shared test client overrides `get_session` but NOT the module global,
    # so an endpoint built the old way silently reads the REAL user database in
    # tests. This one was caught doing exactly that — it came back with the
    # user's own conversations — and `get_session` is the codebase's normal
    # dependency anyway (spawns.py, registry.py, create.py).
    agg = (await db.execute(
        select(ArslanMessage.conversation_id,
               func.count(ArslanMessage.id),
               func.max(ArslanMessage.timestamp))
        .group_by(ArslanMessage.conversation_id)
    )).all()
    if not agg:
        return []
    ids = [cid for cid, _, _ in agg]
    given = await conversation_titles.stored(db, ids)
    titles = {cid: conversation_titles.beginning(text) for cid, (_, text) in (
        await conversation_titles.openings(db)).items()} | {cid: title for cid, (title, _) in given.items()}
    # A scheduled task's own conversation is named after the task: its runs put no message of the user's there, and one
    # typed there later isn't what it is about. One the user chose for a task keeps its own name, and so does one he named.
    if any(cid.startswith("scheduled-") for cid in ids):
        from server.db.models import ScheduledTask
        for task_id, cid, name in (await db.execute(
                select(ScheduledTask.id, ScheduledTask.conversation_id, ScheduledTask.name))).all():
            cid = cid or f"scheduled-{task_id}"
            if cid.startswith("scheduled-") and given.get(cid, ("", ""))[1] != conversation_titles.USER:
                titles[cid] = conversation_titles.beginning(name)

    out = [
        ConversationListItem(
            conversation_id=cid,
            title=titles.get(cid, ""),
            title_by=given.get(cid, (None, None))[1],
            message_count=int(n),
            last_at=last.isoformat() if last else None,
        )
        for cid, n, last in agg
    ]
    # Most recently active first. `last_at` can be None on rows predating the
    # default, so those sort last rather than blowing up the comparison.
    out.sort(key=lambda c: (c.last_at is not None, c.last_at or ""), reverse=True)
    from server.db.companion_models import ConversationContext
    from server.services import phone_ids
    kinds = dict((await db.execute(select(ConversationContext.id, ConversationContext.kind).where(
        ConversationContext.id.in_([c.conversation_id for c in out])))).all())
    # Q1b (#486 review, G1): one the phone made with no kind stored is read as quick (phone_ids.kind_of).
    out = [c for c in out if phone_ids.in_list(c.conversation_id, kinds.get(c.conversation_id), quick=quick)
           or (sub and not quick and kinds.get(c.conversation_id) == "sub")]
    # What each one is and how it stands — the sidebar's glyphs, the phone's task list. The retired pocket
    # (Q1 card, #4) is an ordinary conversation here, named after its first message; the Bridge keeps it from phones.
    from server.services import phone_reads
    extra = await phone_reads.describe(db, [c.conversation_id for c in out])
    projects = dict((await db.execute(
        select(ConversationContext.id, ConversationContext.project_id).where(
            ConversationContext.id.in_([c.conversation_id for c in out]),
            ConversationContext.project_id.isnot(None)))).all())
    pinned = set((await db.execute(select(ConversationContext.id).where(       # SB1-2
        ConversationContext.id.in_([c.conversation_id for c in out]), ConversationContext.pinned.is_(True)))).scalars())
    sub_rows = (await db.execute(select(ConversationContext.id, ConversationContext.parent_id,
                                        ConversationContext.sub_state).where(ConversationContext.id.in_(
        [c.conversation_id for c in out if kinds.get(c.conversation_id) == "sub"])))).all() if sub else []
    parents = {cid: parent for cid, parent, _ in sub_rows}
    from server.services import background_jobs, sub_sessions
    # SUB5c (#819's list): one whose job a restart found with no task row has nothing else to say so; its row says interrupted.
    cut_short = {cid for cid, _, state in sub_rows if state == sub_sessions.INTERRUPTED}
    # SUB5d: a sub-session whose job has finished but whose report isn't delivered yet still counts as at work (the
    # delete refuses it with 409 `sub_sessions_running`), so its row reads working, marked `reporting`.
    reporting = {job.conversation_id for job in background_jobs.unreported()} if sub else set()
    for item in out:
        for key, value in extra.get(item.conversation_id, {}).items():
            setattr(item, key, value)
        if quick:
            item.kind = "quick"                 # Q1: the stored kind wins; describe works out the rest as before
        item.project_id = projects.get(item.conversation_id)
        item.pinned = item.conversation_id in pinned
        item.parent_id = parents.get(item.conversation_id)
        # SUB5d: a sub-session's card is asked in its parent's conversation, so the island lists the parent; the
        # sub-session's own row reads waiting while one of its cards waits (sub_sessions.waiting_on_user).
        if item.parent_id and sub_sessions._waiting.get(item.conversation_id):
            item.state, item.waiting_on = "waiting", "card"
        elif item.parent_id and item.state not in ("working", "waiting") and item.conversation_id in reporting:
            item.state, item.reporting = "working", True
        elif item.conversation_id in cut_short and item.state == "idle" and item.outcome is None:
            item.state, item.outcome = "unfinished", "interrupted"     # as phone_reads.describe reads a restart's cut
    return out


#: The longest query the search takes, counted after its whitespace is collapsed; `conversation_search.search` cuts
#: there too.
SEARCH_QUERY_CHARS = 200
#: The longest raw `q` read at all, padding included (#831 review: the limit above is counted after the trim, so 200
#: characters with spaces around them still fit; this only bounds the input).
SEARCH_QUERY_RAW_CHARS = 2000


@router.get("/conversations/search")
async def search_conversations(q: str = Query(min_length=1, max_length=SEARCH_QUERY_RAW_CHARS),
                               db: AsyncSession = Depends(get_session)) -> list[dict]:
    """The sidebar's search, its "In messages" part: the words around each match, newest first, at most
    `conversation_search.MAX_LIMIT`. Auth-gated by the router dependency, like GET /conversations.

    Only conversations the window lists (`conversation_list`'s rule, `phone_ids.in_list`), so a quick question
    never shows here; `conversation_search.search` already leaves out temporary and no-memory conversations and every
    sub-session (a sub-session is found by its title only, in the window). The snippet is plain text: the window shows
    it as text, with the match marked."""
    from server.db.companion_models import ConversationContext
    from server.services import conversation_search, phone_ids
    query = " ".join(q.split())
    if not query:
        raise HTTPException(422, detail={"code": "empty_query"})
    if len(query) > SEARCH_QUERY_CHARS:
        raise HTTPException(422, detail={"code": "query_too_long"})
    # The user's own chats, which keep displaying a deleted memory's sources: not skipped here (privacy fix B is for
    # what reaches a model).
    found = await conversation_search.search(query, limit=conversation_search.MAX_LIMIT, for_model=False)
    ids = {r["conversation_id"] for r in found}
    kinds = dict((await db.execute(select(ConversationContext.id, ConversationContext.kind).where(
        ConversationContext.id.in_(ids)))).all()) if ids else {}
    return [{"conversation_id": r["conversation_id"], "message_id": r["message_id"], "who": r["who"],
             "when": r["when"], "snippet": r["snippet"]}
            for r in found if phone_ids.in_list(r["conversation_id"], kinds.get(r["conversation_id"]))]


@router.get("/conversations/{conversation_id}/sub-sessions/spend")
async def sub_session_spend(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """SUB5d: what the tree this conversation is in has spent (`sub_sessions.tree_spend`): every sub-session
    under the commander and its summary turns, not the commander's own turns."""
    from server.db.companion_models import ConversationContext
    from server.services import sub_sessions
    row = await db.get(ConversationContext, conversation_id)
    if row is None or row.kind == "deleted":      # one in no tree has no row (a commander gets one); SUB5a's tombstone
        raise HTTPException(404, detail="not_found")
    root = await sub_sessions.root_of(db, conversation_id)
    spent = await sub_sessions.tree_spend(db, (await sub_sessions.tree(db, root))[1:], summaries_in=root)
    return {"spent_usd": round(spent, 4)}


@router.get("/conversations/{conversation_id}/usage", response_model=ConversationUsageOut)
async def conversation_usage(conversation_id: str) -> ConversationUsageOut:
    """S3-M3: cumulative token/USD usage for ONE conversation — live spawn runs
    (scope "spawn") + usage_ledger rows (answer/router/judge/…). Honesty: usd_total
    sums only priceable items (known-price model, non-estimated tokens) and is None
    when nothing was priceable; usd_partial says some tokens carry no USD figure."""
    from server.api.usage import fetch_usage_items, item_cost

    items = await fetch_usage_items(conversation_id=conversation_id)

    tokens_total = 0
    usd_total: float | None = None
    usd_partial = False
    estimated_any = False
    by_scope: dict[str, dict] = {}
    for item in items:
        scope, provider, model, tin, tout, est, total, _ts = item
        tokens_total += total
        estimated_any = estimated_any or est
        usd = item_cost(item)          # #1299: the row's own price by cache tier first
        s = by_scope.setdefault(scope, {"tokens_total": 0, "usd": None})
        s["tokens_total"] += total
        if usd is None:
            usd_partial = True
        else:
            usd_total = (usd_total or 0.0) + usd
            s["usd"] = (s["usd"] or 0.0) + usd
    return ConversationUsageOut(
        tokens_total=tokens_total, usd_total=usd_total,
        usd_partial=usd_partial, estimated_any=estimated_any,
        by_scope=[ScopeUsageOut(scope=scope, **agg) for scope, agg in sorted(
            by_scope.items(), key=lambda kv: kv[1]["tokens_total"], reverse=True)],
    )


@router.get("/conversations/{conversation_id}/recap", response_model=RecapOut)
async def conversation_recap(conversation_id: str) -> RecapOut:
    from server.services import recap_service

    return RecapOut(**await recap_service.get_recap(conversation_id))


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    sub_sessions: Literal["delete", "keep"] | None = None,
    sub_session: bool = False,
    side_chat: bool = False,
    db: AsyncSession = Depends(get_session),
) -> dict:
    """Purge a conversation's OWN rows across the FK-less `conversation_id` tables.
    Deliberately KEEPS `runs` + `usage_ledger` (audit/diagnosis
    and cost-accounting data must survive conversation deletion, mirroring how audit
    rows survive spawn deletion). The conversation's permission grants go with it: they were
    only ever for this conversation. So do its rows of the permission ledger (the owner's decision,
    2026-12-24); one written later goes too (`permission_store.record`). "Always" rules stay.
    Auth-gated (inherited from the router-level require_auth dependency).

    SUB5a: its context row is left a tombstone in the same commit, with nothing of its settings (a child read them
    through it), and the id is refused from then on, also after a restart (`sub_sessions.tombstone`, `is_deleted`).
    Before that, its own jobs are stopped and it is marked deleted in this process (`sub_sessions.before_delete`,
    `sub_sessions.deleted`). A conversation
    with sub-sessions needs `sub_sessions`: "delete" takes its whole tree, "keep" makes its own sub-sessions
    top-level chats (`sub_sessions.before_delete`); 409 while one is at work. A sub-session is deleted only when
    named as one (`sub_session=true`), and so is a side chat (`side_chat=true`, SIDE-1): the phone's
    `conversation.delete` names none, and gets its not-found. A conversation's side chats go with it."""
    from server.db.companion_models import ConversationContext
    from server.services import sub_sessions as subs
    try:
        ids, kept = await subs.before_delete(db, conversation_id, choice=sub_sessions, as_sub_session=sub_session,
                                             as_side_chat=side_chat)
    except subs.SubSessionError as exc:
        if exc.code == "not_found":
            raise HTTPException(404, detail="not_found") from None
        raise HTTPException(409 if exc.code == "sub_sessions_running" else 422,
                            detail={"code": exc.code, **exc.extra}) from None
    from server.services import background_tasks
    for gone in ids:                # L6 (#1266): its background commands stop with it (Claude Code: the session ends)
        await background_tasks.stop_conversation(gone)
    deleted: dict[str, int] = {}
    # Injected session — see list_conversations for why. With this endpoint on
    # the module global and the listing on the injection, the two talked to
    # DIFFERENT databases under the shared test client: the delete landed in the
    # user's real one and the listing read a temp one. `get_session` reads the
    # module global at call time, so fixtures that patch AsyncSessionLocal keep
    # working exactly as before.
    for model in (ArslanMessage, ArslanSummary, ConversationEvent):
        res = await db.execute(
            delete(model).where(model.conversation_id.in_(ids)))
        deleted[model.__tablename__] = res.rowcount or 0
    for model in (DistilledSession, PermissionGrant):
        res = await db.execute(
            delete(model).where(model.conversation_id.in_(ids)))
        deleted[model.__tablename__] = res.rowcount or 0
    for model in (MemoryRead, AppEvent, ApprovalEvent):
        await db.execute(delete(model).where(model.conversation_id.in_(ids)))
    await db.execute(delete(MemorySuppression).where(       # the digests of its undone words (turn_undo._keep_digests)
        MemorySuppression.source_kind == "undone_words", MemorySuppression.entry_id.in_(ids)))
    await conversation_titles.forget(db, ids)
    # Its runs stay (above), but not the paths of what they moved to the Trash (`trashed_items`), nor the pages they opened.
    from server.services import move_to_trash, opened_pages
    runs = select(Run.id).where(Run.conversation_id.in_(ids))
    await move_to_trash.forget(db, runs)
    await opened_pages.forget(db, runs)
    # Not removed: left a tombstone, which refuses the id from then on, also after a restart (`subs.tombstone`).
    deleted[ConversationContext.__tablename__] = await subs.tombstone(db, ids)
    from server.services import run_redact
    with run_redact.messages_go():
        await db.commit()
    # D4: the pictures pasted into it, saved with it (server/services/pasted_images.py), go with its messages.
    from server.services import net_policy, pasted_images
    for gone in ids:
        net_policy.forget_replayed(gone)
        await asyncio.to_thread(pasted_images.delete, gone)
    # So do the pictures connected servers' tools returned in it; its runs' other files stay.
    from server.mcp import pictures
    await pictures.forget(db, ids)
    # And the text of the documents it read, kept in memory.
    from server.services import last_read
    last_read.forget(ids)
    return {"ok": True, "deleted": deleted, **({"kept": kept} if kept else {})}


# ── 0.1.58 §6: the model one conversation runs on ─────────────────────────────

from datetime import datetime as _dt  # noqa: E402

from pydantic import BaseModel, ConfigDict, Field  # noqa: E402


class ConversationModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    config_id: int = Field(ge=1)
    model: str = Field(min_length=1, max_length=200)


@router.get("/conversations/{conversation_id}/model")
async def get_conversation_model(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """The model chosen for this conversation (null = the default), and `effective`: what its next text turn
    really runs on (llm_factory.effective_choice), which the chip shows."""
    from server.db.models import ConversationModel
    from server.services import llm_factory
    row = await db.get(ConversationModel, conversation_id)
    return {"choice": {"config_id": row.config_id, "model": row.model} if row else None,
            "effective": await llm_factory.effective_choice(db, conversation_id)}


@router.put("/conversations/{conversation_id}/model")
async def set_conversation_model(conversation_id: str, body: ConversationModelIn,
                                 db: AsyncSession = Depends(get_session)) -> dict:
    """From the next turn on, this conversation runs on that model. Nothing else changes."""
    from server.db.models import ConversationModel, ProviderConfig
    if len(conversation_id) > 100 or not conversation_id.strip():
        raise HTTPException(422, detail={"code": "invalid_conversation_id"})
    await _no_model_of_its_own(db, conversation_id)
    if await db.get(ProviderConfig, body.config_id) is None:
        raise HTTPException(404, detail={"code": "provider_config_not_found"})
    model = body.model.strip()
    if not model:          # "  " passes min_length before the strip (#691 review)
        raise HTTPException(422, detail={"code": "invalid_model"})
    row = await db.get(ConversationModel, conversation_id)
    if row is None:
        db.add(ConversationModel(conversation_id=conversation_id, config_id=body.config_id, model=model, updated_at=_dt.utcnow()))
    else:
        row.config_id, row.model, row.updated_at = body.config_id, model, _dt.utcnow()
    await db.commit()
    from server.services import llm_factory
    return {"choice": {"config_id": body.config_id, "model": model},
            "effective": await llm_factory.effective_choice(db, conversation_id)}


@router.delete("/conversations/{conversation_id}/model")
async def clear_conversation_model(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    from server.db.models import ConversationModel
    from server.services import llm_factory
    await _no_model_of_its_own(db, conversation_id)
    row = await db.get(ConversationModel, conversation_id)
    if row is not None:
        await db.delete(row)
        await db.commit()
    return {"choice": None, "effective": await llm_factory.effective_choice(db, conversation_id)}


class ConversationTitleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=2000)          # as sent; what is left of it is held to MAX_CHARS


@router.put("/conversations/{conversation_id}/title")
async def rename_conversation(conversation_id: str, body: ConversationTitleIn, db: AsyncSession = Depends(get_session)) -> dict:
    """The user's name for a conversation, also one with no message yet; Arslan never replaces it."""
    _checked_id(conversation_id)
    title = conversation_titles.cleaned(body.title)
    if not title or len(title) > conversation_titles.MAX_CHARS:
        raise HTTPException(422, detail={"code": "invalid_title"})
    if not await conversation_titles.rename(db, conversation_id, title):
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    return {"conversation_id": conversation_id, "title": title}


class HeldTitle(BaseModel):
    conversation_id: str
    title: str
    by: Literal["arslan", "user"]


class HeldTitlesIn(BaseModel):
    titles: list[HeldTitle] = Field(max_length=10_000)


# DELETE-BY: v0.1.75, with `conversation_titles.hand_over`: by then every window has handed its names over.
@router.post("/conversations/titles")
async def hand_over_titles(body: HeldTitlesIn, db: AsyncSession = Depends(get_session)) -> dict:
    await conversation_titles.hand_over(db, [(held.conversation_id, held.title, held.by) for held in body.titles])
    return {"ok": True}


class PermissionModeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["plan", "ask", "ask_risky", "full_access"]


async def _permission_mode_out(db: AsyncSession, conversation_id: str) -> dict:
    """S5a: `own` (null = the default), `chosen` (own, or the default, narrowed by a parent for a sub-session), `mode`
    (what applies now), `fallback` (why "ask_risky" runs as "ask": sandbox_off | home_folder), `ask_reason` (why it is
    "ask" though nobody chose that: default_unread | chain_unread; shown only), `undo_off` (#1266 row 3: undo can't
    save this folder, so its changes can't be undone; nothing asks more for it) and `no_sandbox` (the sandbox can't start
    on this Mac, whatever the switch in Settings says).
    SIDE-1 (#910 review): a side chat has no `own` or `previous`, whatever its row stores; `chosen` is its parent's."""
    from server.db.companion_models import ConversationContext
    from server.services import command_sandbox, permissions, phone_ids, sub_sessions
    row = await db.get(ConversationContext, conversation_id)
    state = await permissions.mode_for(conversation_id)
    mine = row is not None and phone_ids.kind_of(conversation_id, row.kind) != sub_sessions.SIDE
    reason = await permissions.ask_reason(conversation_id) if state.chosen == "ask" else ""
    return {"own": row.permission_mode if mine else None, "chosen": state.chosen, "mode": state.mode,
            "fallback": state.fallback, "ask_reason": reason, "undo_off": state.undo_off,
            "no_sandbox": not command_sandbox.available(), "previous": row.previous_mode if mine else None}


def _checked_id(conversation_id: str) -> None:
    if len(conversation_id) > 100 or not conversation_id.strip():
        raise HTTPException(422, detail={"code": "invalid_conversation_id"})


# S5a: set from Arslan's desktop window only. The phone reaches the backend through the Bridge's fixed calls (none sets
# a mode) and the Island has no such request; a test reads both.
@router.get("/conversations/{conversation_id}/permission-mode")
async def get_permission_mode(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    return await _permission_mode_out(db, conversation_id)


@router.put("/conversations/{conversation_id}/permission-mode")
async def set_permission_mode(conversation_id: str, body: PermissionModeIn,
                              db: AsyncSession = Depends(get_session)) -> dict:
    """From the next step on. Entering plan keeps the mode it left (`previous_mode`, null = the default) for Start."""
    from server.db.companion_models import ConversationContext
    _checked_id(conversation_id)
    await _no_model_of_its_own(db, conversation_id)     # SIDE-1: a side chat's permissions are its parent's, never its own
    row = await db.get(ConversationContext, conversation_id) or ConversationContext(id=conversation_id)
    if body.mode == "plan" and row.permission_mode != "plan":
        row.previous_mode = row.permission_mode
    row.permission_mode = body.mode
    db.add(row)
    await db.commit()
    return await _permission_mode_out(db, conversation_id)


@router.post("/conversations/{conversation_id}/permission-mode/start")
async def start_from_plan(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """Plan's "Start": back to the mode before plan (null = the default), never wider than it was."""
    from server.db.companion_models import ConversationContext
    await _no_model_of_its_own(db, conversation_id)
    row = await db.get(ConversationContext, conversation_id)
    if row is None or row.permission_mode != "plan":
        raise HTTPException(409, detail={"code": "not_in_plan"})
    row.permission_mode, row.previous_mode = row.previous_mode, None
    await db.commit()
    return await _permission_mode_out(db, conversation_id)


async def _no_model_of_its_own(db: AsyncSession, conversation_id: str) -> None:
    """SIDE-1: a side chat runs on its parent's model (`llm_factory`) and permission mode; none of its own is set or
    cleared."""
    from server.db.companion_models import ConversationContext
    from server.services import phone_ids, sub_sessions
    row = await db.get(ConversationContext, conversation_id)
    if phone_ids.kind_of(conversation_id, row.kind if row else None) == sub_sessions.SIDE:
        raise HTTPException(422, detail={"code": "side_chat_inherits"})


@router.post("/conversations/{conversation_id}/seen")
async def mark_conversation_seen(conversation_id: str, db: AsyncSession = Depends(get_session)) -> dict:
    """INB4: the window shows this conversation, so its newest message is seen: a reply or a job done there stops reading
    "done, not seen" (phone_reads.describe)."""
    from server.services import conversation_seen
    if await db.scalar(select(ArslanMessage.id).where(ArslanMessage.conversation_id == conversation_id).limit(1)) is None:
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    return {"seen_message_id": await conversation_seen.mark(db, conversation_id)}


# ── SIDE-1 (v0.1.64): side chats (`server/services/side_chats.py`) ─────────────

class SideChatIn(BaseModel):
    """Where it branches; none: at the parent's newest message. The quote the user selected is no field here: it is the
    side chat's first message (⓪Plan, 2026-11-14)."""
    model_config = ConfigDict(extra="forbid")
    branch_message_id: int | None = Field(default=None, ge=1)


@router.get("/conversations/{conversation_id}/side-chats")
async def list_side_chats(conversation_id: str, db: AsyncSession = Depends(get_session)) -> list[dict]:
    """This conversation's side chats, oldest first (`side_chats.listing`)."""
    from server.services import side_chats
    try:
        return await side_chats.listing(db, conversation_id)
    except side_chats.SideChatError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from None


@router.post("/conversations/{conversation_id}/side-chats", status_code=201)
async def start_side_chat(conversation_id: str, body: SideChatIn, db: AsyncSession = Depends(get_session)) -> dict:
    """A new side chat of this conversation (`side_chats.create`). Its messages go over the window's socket, as any
    conversation's; DELETE /conversations/{id}?side_chat=true deletes it, and deleting its parent does too."""
    from server.services import side_chats
    try:
        return await side_chats.create(db, conversation_id, body.branch_message_id)
    except side_chats.SideChatError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code}) from None
