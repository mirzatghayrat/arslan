"""Shared knowledge collections (layer A): CRUD, ingest, sources.
Ingest mirrors the per-spawn knowledge endpoint (JSON text/url or multipart)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

from server.api.media_type import is_multipart_form
from server.auth import require_auth
from server.db import session as db_session
from server.db.models import Collection, Project
from server.schemas import CollectionIn, CollectionOut, CollectionPatch, IngestOut, KnowledgeIn, KnowledgeSourceOut
from server.services import ingest, materials

router = APIRouter(dependencies=[Depends(require_auth)])


async def _get_or_404(db, collection_id: int) -> Collection:
    row = await db.get(Collection, collection_id)
    if row is None:
        raise HTTPException(status_code=404, detail="collection not found")
    return row


async def _project_or_404(project_id: str | None) -> str | None:
    """The project a new material goes into, looked up before anything is read or sent to be read."""
    if not project_id:
        return None
    async with db_session.AsyncSessionLocal() as db:
        row = await db.get(Project, project_id)
    if row is None or row.owner_id != "local":
        raise HTTPException(status_code=404, detail={"code": "project_not_available"})
    return row.id


async def _fed(feeding) -> int:
    """What `feeding` stored. The collection or the project may have been deleted since the look above: then nothing was."""
    try:
        return await feeding
    except IntegrityError as exc:
        raise HTTPException(status_code=404, detail="the collection or the project is gone") from exc


@router.post("/collections", response_model=CollectionOut)
async def create_collection(body: CollectionIn) -> CollectionOut:
    async with db_session.AsyncSessionLocal() as db:
        row = Collection(name=body.name, description=body.description)
        db.add(row)
        await db.commit()
        return CollectionOut(id=row.id, name=row.name, description=row.description)


@router.get("/collections", response_model=list[CollectionOut])
async def list_collections() -> list[CollectionOut]:
    async with db_session.AsyncSessionLocal() as db:
        colls = (await db.execute(sa_text(
            "SELECT c.id, c.name, c.description FROM collections c ORDER BY c.id"))).all()
        stats = {r[0]: (r[1], r[2]) for r in (await db.execute(sa_text(
            "SELECT collection_id, COUNT(*), COUNT(DISTINCT source) FROM knowledge_chunks "
            "WHERE collection_id IS NOT NULL GROUP BY collection_id"))).all()}
        # `spawn_ids` stays in the response, always empty: 0103 (C7c-5c) dropped the expert bindings table.
        return [CollectionOut(id=c[0], name=c[1], description=c[2],
                              chunks=stats.get(c[0], (0, 0))[0],
                              sources=stats.get(c[0], (0, 0))[1],
                              spawn_ids=[])
                for c in colls]


@router.patch("/collections/{collection_id}", response_model=CollectionOut)
async def patch_collection(collection_id: int, body: CollectionPatch) -> CollectionOut:
    async with db_session.AsyncSessionLocal() as db:
        row = await _get_or_404(db, collection_id)
        if body.name is not None:
            row.name = body.name
        if body.description is not None:
            row.description = body.description
        await db.commit()
        return CollectionOut(id=row.id, name=row.name, description=row.description)


@router.delete("/collections/{collection_id}")
async def delete_collection(collection_id: int) -> dict:
    async with db_session.AsyncSessionLocal() as db:
        row = await _get_or_404(db, collection_id)
        removed = await materials.remove(db, collection_id)
        await db.delete(row)
        await db.commit()
    return {"deleted": True, "chunks_removed": removed}


@router.post("/collections/{collection_id}/ingest", response_model=IngestOut)
async def ingest_collection(collection_id: int, request: Request) -> IngestOut:
    """Mirror of the per-spawn knowledge ingest: JSON {text}|{url} or multipart file. With `project_id` the new material
    goes into that project too (#1378). What can't be read stores nothing: 400 with the reason, or `chunks_added` 0 where
    there was no text in it."""
    async with db_session.AsyncSessionLocal() as db:
        await _get_or_404(db, collection_id)
    # Ask the question the way Starlette's form parser answers it — a substring test
    # on the raw header disagrees with it (see server/api/media_type.py).
    if is_multipart_form(request.headers.get("content-type", "")):
        form = await request.form()
        file: UploadFile | None = form.get("file")  # type: ignore[assignment]
        if file is None:
            raise HTTPException(status_code=400, detail="provide a 'file' field in the form")
        data = await file.read()
        compress = str(form.get("compress", "")).lower() in ("1", "true", "yes")
        project_id = await _project_or_404(form.get("project_id"))
        try:
            n = await _fed(ingest.ingest_file(None, file.filename or "upload", data, collection_id=collection_id,
                                              compress=compress, project_id=project_id))
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"could not parse file: {exc}") from exc
        return IngestOut(source=file.filename or "upload", chunks_added=n)
    try:
        payload = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="provide JSON {source, text} or a file upload") from exc
    try:
        body = KnowledgeIn(**payload)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    project_id = await _project_or_404(body.project_id)
    if body.url:
        try:
            n = await _fed(ingest.ingest_url(None, body.url, collection_id=collection_id, compress=body.compress,
                                             project_id=project_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return IngestOut(source=body.url, chunks_added=n)
    if body.text:
        n = await _fed(ingest.ingest_text(None, body.source or "text", body.text, collection_id=collection_id,
                                          compress=body.compress, project_id=project_id))
        return IngestOut(source=body.source or "text", chunks_added=n)
    raise HTTPException(status_code=400, detail="provide url, text, or a file")


@router.get("/collections/{collection_id}/knowledge", response_model=list[KnowledgeSourceOut])
async def list_collection_knowledge(collection_id: int) -> list[KnowledgeSourceOut]:
    async with db_session.AsyncSessionLocal() as db:
        rows = await db.execute(sa_text(
            "SELECT source, COUNT(*) FROM knowledge_chunks "
            "WHERE collection_id = :cid GROUP BY source"), {"cid": collection_id})
        return [KnowledgeSourceOut(source=r[0], chunks=r[1]) for r in rows.all()]


@router.delete("/collections/{collection_id}/knowledge")
async def delete_collection_source(collection_id: int, source: str) -> dict:
    """The line of the Materials page: everything of that name in the collection, two files of one name both."""
    async with db_session.AsyncSessionLocal() as db:
        removed = await materials.remove(db, collection_id, source)
        await db.commit()
    return {"deleted": removed}
