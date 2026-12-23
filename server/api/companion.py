"""Authenticated project and personal-memory controls; all text errors are codes."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, model_validator
from sqlalchemy import and_, or_, select, update

from arslan.companion.contracts import Contract
from arslan.companion.memory import MemoryActor, MemoryError, MemoryScope, MemoryWrite
from server.auth import require_auth
from server.db.models import Collection, ConversationContext, MemoryEntry, MemoryProposal, Project
from server.services.memory_repository import repository

router = APIRouter(dependencies=[Depends(require_auth)])
USER = MemoryActor(origin="user")


def _error(exc: MemoryError):
    status = 409
    if exc.code in {"memory_not_found", "proposal_not_found", "project_not_available"}:
        status = 404
    elif exc.code in {"memory_scope_denied", "user_confirmation_required", "learning_disabled"}:
        status = 403
    elif exc.code in {"credentials_not_memory", "sensitive_confirmation_required"}:
        status = 422
    elif exc.code == "memory_deleted":
        status = 410
    return HTTPException(status, detail={"code": exc.code})


async def _repository():
    # All consumers use function scope: commit/rollback must finish BEFORE
    # HTTP success is sent, not in request cleanup after the response body.
    try:
        async with repository() as repo:
            yield repo
    except MemoryError as exc:
        raise _error(exc) from exc


class AppBinding(Contract):
    app_id: Annotated[str, Field(pattern=r"^[0-9]{1,30}$")] | None = None
    bundle_id: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    connection_id: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    version_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,100}$")] | None = None
    platform: Literal["IOS", "MAC_OS", "TV_OS", "VISION_OS"] | None = None
    # Only metadata and opaque connection reference; no private key or token.


class ProjectInput(Contract):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Literal["general", "software", "research", "design"] = "general"
    summary: Annotated[str, Field(max_length=10000)] = ""
    workspace_ref: Annotated[str, Field(max_length=200)] | None = None
    collection_ids: tuple[Annotated[int, Field(gt=0, strict=True)], ...] = ()
    app_binding: AppBinding | None = None
    # 0.1.56: the project's type (its level template) and what "done" means, in one sentence.
    template: Literal["game", "app", "website", "research", "writing", "video", "skill", "trip", "job",
                      "other"] | None = None
    finish_line: Annotated[str, Field(max_length=400)] | None = None

    @model_validator(mode="after")
    def no_credentials(self):
        from arslan.companion.content_policy import contains_credential_data
        if contains_credential_data(self.model_dump(mode="json")):          # raw values (D6)
            raise ValueError("credentials_not_project_metadata")
        return self


class ProjectEdit(Contract):
    expected_version: Annotated[int, Field(gt=0, strict=True)]
    project: ProjectInput
    status: Literal["active", "archived"] = "active"


def _project(row):
    return {"id": row.id, "name": row.name, "kind": row.kind, "summary": row.summary,
            "workspace_ref": row.workspace_ref, "collection_ids": row.collection_ids,
            "app_binding": row.app_binding, "status": row.status, "version": row.version,
            "template": row.template, "finish_line": row.finish_line, "stage": row.stage or "idea",
            "paused": bool(row.paused),
            "created_at": row.created_at.isoformat() + "Z", "updated_at": row.updated_at.isoformat() + "Z"}


def _project_values(body):
    data = body.model_dump(mode="json", exclude={"schema_version"})
    if not data["name"].strip():
        raise HTTPException(422, detail={"code": "project_name_required"})
    data["name"] = data["name"].strip()
    return data


async def _validate_collections(repo, identifiers):
    if identifiers:
        existing = set((await repo.db.execute(select(Collection.id).where(Collection.id.in_(identifiers)))).scalars())
        if existing != set(identifiers):
            raise HTTPException(422, detail={"code": "project_collection_not_found"})


@router.get("/connections/app-store-connect/capabilities")
async def asc_capabilities():
    from server.connectors.app_store_connect.contracts import capabilities
    return capabilities()


@router.get("/connections/local-media/capabilities")
async def media_capabilities():
    # Metadata only: no device scan, runtime launch, model load or execution API.
    from server.media.comfyui import capabilities
    return capabilities()


@router.get("/projects")
async def list_projects(include_archived: bool = False, repo=Depends(_repository, scope="function")):
    query = select(Project).where(Project.owner_id == USER.owner_id)
    if not include_archived:
        query = query.where(Project.status == "active")
    rows = (await repo.db.execute(query.order_by(Project.updated_at.desc(), Project.id))).scalars().all()
    return [_project(row) for row in rows]


@router.post("/projects", status_code=201)
async def create_project(body: ProjectInput, repo=Depends(_repository, scope="function")):
    await _validate_collections(repo, body.collection_ids)
    row = Project(id=str(uuid4()), owner_id=USER.owner_id, **_project_values(body))
    repo.db.add(row)
    await repo.db.flush()
    return {**_project(row), "folder_note": await _record_folder(repo, row, typed=True)}


async def _record_folder(repo, row, *, typed: bool) -> str | None:
    """#1193: the folder the user chose, recorded under the rule (`project_folders.record`). A path they typed now that
    the rule refuses is refused with its real path (the save rolls back); otherwise a note says it isn't reopened."""
    from server.services import project_folders
    try:
        return await project_folders.record(repo.db, row, typed=typed)
    except project_folders.Refused as exc:
        raise HTTPException(422, detail={"code": exc.code, "real": str(exc.real), "message": exc.why}) from None


@router.put("/projects/{project_id}")
async def edit_project(project_id: str, body: ProjectEdit, repo=Depends(_repository, scope="function")):
    row = await repo.db.get(Project, project_id)
    if row is None or row.owner_id != USER.owner_id:
        raise MemoryError("project_not_available")
    await _validate_collections(repo, body.project.collection_ids)
    typed = (body.project.workspace_ref or "").strip() != (row.workspace_ref or "").strip()
    result = await repo.db.execute(update(Project).where(
        Project.id == project_id, Project.owner_id == USER.owner_id, Project.version == body.expected_version,
    ).values(**_project_values(body.project), status=body.status, version=body.expected_version + 1,
             updated_at=datetime.utcnow()).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise MemoryError("project_version_conflict")
    await repo.db.refresh(row)
    # #1193: every save records the folder again under the rule (an un-archive, another field edited: never from the
    # old record), and an archive removes the record
    return {**_project(row), "folder_note": await _record_folder(repo, row, typed=typed)}


class ConversationSettings(Contract):
    expected_version: Annotated[int, Field(ge=0, strict=True)]
    project_id: str | None = None
    no_memory: bool = False
    no_learning: bool = False
    temporary: bool = False
    cloud_memory_allowed: bool = False


def _conversation(row, conversation_id, memory_by_default: bool = False):
    return {"conversation_id": conversation_id, "version": row.version if row else 0,
            "project_id": row.project_id if row else None,
            **{key: bool(getattr(row, key, False)) for key in (
                "no_memory", "no_learning", "temporary", "cloud_memory_allowed")},
            # 0.1.52 (D1): read-only — "Remember me and use it in conversations" is on, so
            # normal memory is used here without the per-conversation cloud switch.
            "memory_by_default": memory_by_default}


async def _memory_by_default(db) -> bool:
    from server.services import settings_service
    return await settings_service.memory_in_conversations(db)


@router.get("/conversations/{conversation_id}/context")
async def conversation_context(conversation_id: str, repo=Depends(_repository, scope="function")):
    row = await repo.db.get(ConversationContext, conversation_id)
    if row and row.owner_id != USER.owner_id:
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    return _conversation(row, conversation_id, await _memory_by_default(repo.db))


# DELETE-BY: v0.1.68 — this and `receipt_memory` below: their window (what a turn's memory was) went in v0.1.67, nothing
# calls them.
@router.get("/conversations/{conversation_id}/context/receipts")
async def context_receipts(conversation_id: str, limit: int = Query(20, ge=1, le=100),
                           task_id: str | None = Query(None, min_length=1, max_length=200),
                           before_id: str | None = Query(None, min_length=1, max_length=200),
                           repo=Depends(_repository, scope="function")):
    from server.db.models import ContextReceiptRecord
    statement = select(ContextReceiptRecord).where(
        ContextReceiptRecord.owner_id == USER.owner_id, ContextReceiptRecord.conversation_id == conversation_id,
    )
    if task_id is not None:
        statement = statement.where(ContextReceiptRecord.task_id == task_id)
    if before_id is not None:
        cursor = await repo.db.scalar(statement.where(ContextReceiptRecord.id == before_id))
        if cursor is None:
            raise HTTPException(404, detail={"code": "context_receipt_not_found"})
        statement = statement.where(or_(ContextReceiptRecord.created_at < cursor.created_at,
            and_(ContextReceiptRecord.created_at == cursor.created_at, ContextReceiptRecord.id < cursor.id)))
    rows = (await repo.db.execute(statement.order_by(
        ContextReceiptRecord.created_at.desc(), ContextReceiptRecord.id.desc()).limit(limit))).scalars().all()
    result = []
    for row in rows:
        receipt = dict(row.receipt) if isinstance(row.receipt, dict) else {}
        receipt.pop("requests", None)       # the host's own record of the turn's model requests: never served
        receipt.pop("stopped", None)        # nor which repeat ended it
        # Old/foreign producers may have attached titles to memory references.
        # Resolve text only via the deletion-aware, version-bound review route.
        if isinstance(receipt.get("used"), list):
            receipt["used"] = [
                {key: item[key] for key in ("id", "kind", "revision") if key in item}
                if isinstance(item, dict) and item.get("kind") == "memory" else item
                for item in receipt["used"]]
        result.append({"id": row.id, "receipt": receipt, "created_at": row.created_at.isoformat() + "Z"})
    return result


@router.get("/conversations/{conversation_id}/context/receipts/{receipt_id}/memories/{entry_id}")
async def receipt_memory(conversation_id: str, receipt_id: str, entry_id: str, repo=Depends(_repository, scope="function")):
    """Resolve the recorded version on explicit review, never from a cached title.

    The receipt stays metadata-only. Deletion or a missing/cross-owner revision
    wins over any historical reference; no content is reconstructed from it.
    """
    from server.db.models import ContextReceiptRecord, MemoryRevision
    row = await repo.db.scalar(select(ContextReceiptRecord).where(
        ContextReceiptRecord.id == receipt_id, ContextReceiptRecord.owner_id == USER.owner_id,
        ContextReceiptRecord.conversation_id == conversation_id))
    if row is None:
        raise HTTPException(404, detail={"code": "context_receipt_not_found"})
    refs = row.receipt.get("used", []) if isinstance(row.receipt, dict) else []
    refs = refs if isinstance(refs, list) else []
    ref = next((item for item in refs if isinstance(item, dict)
                and item.get("kind") == "memory" and item.get("id") == entry_id), None)
    if ref is None or type(ref.get("revision")) is not int or ref["revision"] < 1:
        raise HTTPException(404, detail={"code": "context_memory_not_found"})
    entry = await repo.db.scalar(select(MemoryEntry).where(
        MemoryEntry.id == entry_id, MemoryEntry.owner_id == USER.owner_id))
    result = {"id": entry_id, "recorded_version": ref["revision"], "current_version": None,
              "entry_status": None, "status": "unavailable", "content": None}
    if entry is None:
        return result
    result.update(current_version=entry.version, entry_status=entry.status)
    if entry.status == "deleted":
        return {**result, "status": "deleted"}
    revision = await repo.db.scalar(select(MemoryRevision).where(
        MemoryRevision.entry_id == entry_id, MemoryRevision.version == ref["revision"]))
    if revision is None or revision.content is None:
        return result
    return {**result, "status": "available", "content": revision.content}


async def _conversation_lock(conversation_id: str):
    """#490 recheck, follow-up: the context PUT holds the conversation's turn lock from its check until its write is
    committed, so a turn that arrives meanwhile waits and loads the switches as written. A turn holds it from before
    it loads them (turn_journal.active, the old check here, is never set). Declared before `repo`: FastAPI ends
    dependencies in reverse order, so the commit comes first."""
    if len(conversation_id) > 100 or not conversation_id.strip():
        raise HTTPException(422, detail={"code": "invalid_conversation_id"})
    from server.ws import arslan as ws_arslan
    lock = ws_arslan._turn_lock(conversation_id)
    if lock.locked():
        raise HTTPException(409, detail={"code": "conversation_running"})
    async with lock:
        yield


class ConversationPin(Contract):
    pinned: Annotated[bool, Field(strict=True)]


@router.put("/conversations/{conversation_id}/pin")
async def pin_conversation(conversation_id: str, body: ConversationPin, repo=Depends(_repository, scope="function")):
    """SB1-2: pin or unpin a conversation in the sidebar. Its own route, not a field of the context PUT (⑥Helper's
    review of #484): that one is refused while the conversation runs, replaces every field (a caller that left the
    pin out would clear it) and bumps `version` (a pin would race a settings edit). This one upserts the row (many
    conversations have none), is allowed while the conversation runs, and touches nothing but `pinned`."""
    if len(conversation_id) > 100 or not conversation_id.strip():
        raise HTTPException(422, detail={"code": "invalid_conversation_id"})
    row = await repo.db.get(ConversationContext, conversation_id)
    from server.services import phone_ids, sub_sessions
    if row and (row.owner_id != USER.owner_id or row.kind == sub_sessions.DELETED):  # SUB5a: a tombstone stays one
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    if phone_ids.kind_of(conversation_id, row.kind if row else None) == sub_sessions.SIDE:
        raise HTTPException(404, detail={"code": "conversation_not_found"})    # SIDE-1: in no sidebar, so never pinned
    from sqlalchemy.dialects.sqlite import insert
    statement = insert(ConversationContext).values(id=conversation_id, owner_id=USER.owner_id, version=1,
                                                   pinned=body.pinned)
    await repo.db.execute(statement.on_conflict_do_update(index_elements=[ConversationContext.id],
                                                          set_={"pinned": body.pinned}))
    return {"conversation_id": conversation_id, "pinned": body.pinned}


@router.put("/conversations/{conversation_id}/context")
async def update_conversation_context(conversation_id: str, body: ConversationSettings,
                                      _lock=Depends(_conversation_lock, scope="function"),
                                      repo=Depends(_repository, scope="function")):
    from server.services import conversation_busy, phone_ids
    # A job or task may run on after a turn (#490 recheck).
    if await conversation_busy.busy(repo.db, conversation_id, holding_lock=True):
        raise HTTPException(409, detail={"code": "conversation_running"})
    if body.project_id:
        project = await repo.db.get(Project, body.project_id)
        if project is None or project.owner_id != USER.owner_id or project.status != "active":
            raise MemoryError("project_not_available")
    row = await repo.db.get(ConversationContext, conversation_id)
    from server.services import sub_sessions
    if row and (row.owner_id != USER.owner_id or row.kind == sub_sessions.DELETED):  # SUB5a: a tombstone stays one
        raise HTTPException(404, detail={"code": "conversation_not_found"})
    if phone_ids.kind_of(conversation_id, row.kind if row else None) == sub_sessions.SIDE:
        # SIDE-1: a side chat's settings are its parent's, read through it each turn; it reads memory, never learns.
        raise HTTPException(422, detail={"code": "side_chat_inherits"})
    if phone_ids.kind_of(conversation_id, row.kind if row else None) == "quick" and not body.no_learning:
        # #490 review, 5: a quick question learns nothing until the user turns it into a chat (phone.py, Q1 #3).
        # Read as every turn reads it (#486 review, G1): one the phone made with no kind stored counts as one.
        raise HTTPException(409, detail={"code": "quick_question_learns_nothing"})
    if row and row.kind == "sub":
        from server.services import sub_sessions
        # SUB2: a sub-session can be stricter than the conversation that started it, never looser.
        if await sub_sessions.looser_than_chain(repo.db, row, body.model_dump()):
            raise HTTPException(422, detail={"code": "sub_session_inherits"})
    if body.temporary:
        from server.db.models import ArslanMessage
        if await repo.db.scalar(select(ArslanMessage.id).where(
                ArslanMessage.conversation_id == conversation_id).limit(1)):
            raise HTTPException(409, detail={"code": "temporary_requires_new_conversation"})
    values = body.model_dump(exclude={"schema_version", "expected_version"})
    if row is None:
        if body.expected_version != 0:
            raise HTTPException(409, detail={"code": "conversation_version_conflict"})
        from sqlalchemy.dialects.sqlite import insert
        result = await repo.db.execute(insert(ConversationContext).values(
            id=conversation_id, owner_id=USER.owner_id, version=1, **values,
        ).on_conflict_do_nothing())
    else:
        # Temporary conversations never become persistable after their first turn.
        if row.temporary and not body.temporary:
            raise HTTPException(409, detail={"code": "temporary_mode_immutable"})
        result = await repo.db.execute(update(ConversationContext).where(
            ConversationContext.id == conversation_id, ConversationContext.version == body.expected_version,
        ).values(**values, version=body.expected_version + 1, updated_at=datetime.utcnow())
          .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, detail={"code": "conversation_version_conflict"})
    if body.no_learning or body.temporary or not body.cloud_memory_allowed:
        from server.db.models import Run
        await repo.db.execute(update(Run).where(Run.conversation_id == conversation_id)
                              .values(no_learning=True))
    if row and (row.no_learning or row.no_memory) and not (body.no_learning or body.no_memory):
        from server.services import memory_history
        await memory_history.pass_over(repo.db, conversation_id)      # what was said while it was off stays unread
    if row and row.project_id != body.project_id:
        # SUB2: a sub-session follows the conversation that started it into a project.
        from server.services import sub_sessions
        below = [cid for cid in await sub_sessions.tree(repo.db, conversation_id) if cid != conversation_id]
        if below:
            await repo.db.execute(update(ConversationContext).where(ConversationContext.id.in_(below))
                                  .values(project_id=body.project_id).execution_options(synchronize_session=False))
    await repo.db.flush()
    if row:
        await repo.db.refresh(row)
    else:
        row = await repo.db.get(ConversationContext, conversation_id)
    return _conversation(row, conversation_id, await _memory_by_default(repo.db))


@router.get("/memory/entries")
async def list_memory(scope_kind: str | None = None, scope_id: str | None = None,
                      include_deleted: bool = False, brought_back: bool = False, limit: int = Query(200, ge=1, le=500),
                      offset: int = Query(0, ge=0), repo=Depends(_repository, scope="function")):
    """`brought_back`: only the notes the v0.1.68 upgrade put back in use (0112) and nothing has changed since."""
    try:
        scope = MemoryScope(kind=scope_kind, id=scope_id) if scope_kind else None
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_memory_scope"}) from exc
    return await repo.list_entries(scope=scope, include_deleted=include_deleted, limit=limit, offset=offset,
                                   brought_back=brought_back)


@router.post("/memory/brought-back/keep")
async def keep_brought_back(repo=Depends(_repository, scope="function")):
    """"Keep all": the page no longer sets them apart. The notes stay as they are."""
    return await repo.keep_brought_back()


@router.get("/memory/stats")
async def memory_stats(days: int = Query(7, ge=1, le=90), repo=Depends(_repository, scope="function")):
    """0.1.55 §13: the Memory page's right rail — usage this week, core budgets, materials."""
    from server.services import memory_stats as stats_service
    return await stats_service.stats(repo.db, owner_id=USER.owner_id, days=days)


@router.get("/memory/deletion-record-status")
async def deletion_record_status(response: Response, repo=Depends(_repository, scope="function")):
    from server.services.memory_deletion_ledger import status
    response.headers["Cache-Control"] = "no-store"
    return await status(repo.db)


@router.get("/memory/deletion-manifest")
async def export_deletion_manifest(repo=Depends(_repository, scope="function")):
    from server.services.memory_deletion_manifest import export_sync
    try:
        payload = await repo.db.run_sync(lambda session: export_sync(session.connection()))
    except ValueError as exc:
        code = "deletion_store_not_initialized" if str(exc) == "deletion_store_not_initialized" else "deletion_manifest_export_failed"
        raise HTTPException(409, detail={"code": code}) from exc
    return Response(content=payload, media_type="application/json", headers={
        "Content-Disposition": 'attachment; filename="arslan-deletion-manifest.json"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post("/memory/entries", status_code=201)
async def create_memory(body: MemoryWrite, repo=Depends(_repository, scope="function")):
    # Duplicates (v0.1.66): one that says the same as, or contradicts, an active entry waits in "To sort" against it
    # (status "proposed", reason same_as_existing / contradicts); never merged. The judge runs before any write here.
    from server.services import memory_merge
    match = await memory_merge.for_user_write(body)
    return (await repo.place(match, body, USER) if match else None) or await repo.create(body, USER)


@router.get("/memory/entries/{entry_id}")
async def get_memory(entry_id: str, repo=Depends(_repository, scope="function")):
    return await repo.present(await repo.get(entry_id))


class MemoryEdit(Contract):
    expected_version: Annotated[int, Field(gt=0, strict=True)]
    memory: MemoryWrite
    confirm_scope_change: bool = False


@router.put("/memory/entries/{entry_id}")
async def edit_memory(entry_id: str, body: MemoryEdit, repo=Depends(_repository, scope="function")):
    return await repo.revise(entry_id, body.expected_version, body.memory, USER,
                             confirm_scope_change=body.confirm_scope_change)


class MemoryStatus(Contract):
    expected_version: Annotated[int, Field(gt=0, strict=True)]
    status: Literal["active", "paused"]


@router.post("/memory/entries/{entry_id}/status")
async def memory_status(entry_id: str, body: MemoryStatus, repo=Depends(_repository, scope="function")):
    return await repo.set_status(entry_id, body.expected_version, body.status, USER)


@router.delete("/memory/entries/{entry_id}")
async def delete_memory(entry_id: str, expected_version: int = Query(..., ge=1),
                        expected_copies: int = Query(1, ge=1), repo=Depends(_repository, scope="function")):
    # I5: how many entries the user was told go (the Memory row's `copies`); a caller naming none deletes one entry
    # only, or is refused, so the chat line's Undo never takes a copy it didn't make.
    return await repo.delete_entry(entry_id, expected_version, USER, expected_copies=expected_copies)


class ShownMemory(Contract):
    """A row of the Memory page as the user saw it."""
    id: Annotated[str, Field(min_length=1, max_length=100)]
    expected_version: Annotated[int, Field(gt=0, strict=True)]
    expected_copies: Annotated[int, Field(gt=0, strict=True)] = 1


class ShownMemories(Contract):
    entries: Annotated[list[ShownMemory], Field(min_length=1, max_length=500)]


@router.post("/memory/entries/delete")
async def delete_memories(body: ShownMemories, repo=Depends(_repository, scope="function")):
    """Each as DELETE takes one. Answers the ids that are gone and those `left`: changed or kept since the page showed them, or unknown."""
    return await repo.delete_entries([(row.id, row.expected_version, row.expected_copies) for row in body.entries], USER)


@router.get("/memory/entries/{entry_id}/history")
async def memory_history(entry_id: str, repo=Depends(_repository, scope="function")):
    return await repo.history(entry_id)


@router.get("/memory/proposals")
async def memory_proposals(limit: int = Query(200, ge=1, le=500),
                           offset: int = Query(0, ge=0), repo=Depends(_repository, scope="function")):
    rows = (await repo.db.execute(select(MemoryProposal, MemoryEntry).join(
        MemoryEntry, MemoryEntry.id == MemoryProposal.target_entry_id,
    ).where(MemoryProposal.kind == "memory_v2", MemoryProposal.status == "pending",
            MemoryEntry.owner_id == USER.owner_id, MemoryEntry.status != "deleted")
        .order_by(MemoryProposal.created_at.desc(), MemoryProposal.id.desc()).limit(limit).offset(offset))).all()
    return [{"id": proposal.id, "target_id": entry.id, "target_version": proposal.target_version,
             "candidate": proposal.candidate, "entry": await repo.present(entry),
             "reason": proposal.reason,
             # #1058 review: INB2's own reason beside a duplicate's or contradiction's, when it would have waited anyway.
             "waits_because": (proposal.provenance or {}).get("waits_because")} for proposal, entry in rows]


def _noticed_earlier():
    """Pending proposals for NORMAL facts the extractor noticed before 0.1.52, when
    every noticed fact waited for review. Listed once for the user (D1 migration);
    nothing changes until they choose — never a faked human review (0.1.42 rule)."""
    from sqlalchemy import exists
    from server.db.companion_models import MemorySource
    return select(MemoryProposal, MemoryEntry).join(
        MemoryEntry, MemoryEntry.id == MemoryProposal.target_entry_id,
    ).where(MemoryProposal.kind == "memory_v2", MemoryProposal.status == "pending",
            MemoryEntry.owner_id == USER.owner_id,
            MemoryEntry.status == "proposed", MemoryEntry.sensitivity == "normal",
            exists().where(MemorySource.entry_id == MemoryEntry.id, MemorySource.source_kind == "extractor"),
            # C7c-5c: an entry 0103 moved out of the retired expert scope keeps its old sources (an extractor's
            # among them) and waits for the user one by one, never in this bulk "Use all".
            ~exists().where(MemorySource.entry_id == MemoryEntry.id, MemorySource.source_kind == "migration"))


@router.get("/memory/noticed-earlier")
async def noticed_earlier(repo=Depends(_repository, scope="function")):
    rows = (await repo.db.execute(_noticed_earlier().limit(500))).all()
    return {"count": len(rows)}


@router.post("/memory/noticed-earlier/accept")
async def accept_noticed_earlier(repo=Depends(_repository, scope="function")):
    """The user's "Use all": each is accepted as the user, usable with the chosen model."""
    accepted = 0
    for proposal, _entry in (await repo.db.execute(_noticed_earlier().limit(500))).all():
        try:
            await repo.resolve_proposal(proposal.id, accept=True, actor=USER, use_policy="cloud_allowed")
            accepted += 1
        except MemoryError:
            continue        # changed or removed meanwhile: left as it is
    return {"accepted": accepted}


class ProposalDecision(Contract):
    accept: bool
    sensitive_acknowledged: bool = False
    use_policy: Literal["local_only", "cloud_allowed"] = "local_only"
    # INB2 (#475 review): the chat line's two buttons name the version they showed; Memory's rows don't.
    expected_version: int | None = None


@router.post("/memory/proposals/{proposal_id}/resolve")
async def resolve_memory_proposal(proposal_id: int, body: ProposalDecision, repo=Depends(_repository, scope="function")):
    return await repo.resolve_proposal(proposal_id, actor=USER, **body.model_dump(exclude={"schema_version"}))
