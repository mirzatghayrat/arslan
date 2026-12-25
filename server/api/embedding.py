"""Embedding ops of the local model: its status, backfill trigger, download."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy import text as sa_text

from server.auth import require_auth
from server.db import session as db_session
from server.services import embedding_service, local_embedding

router = APIRouter(dependencies=[Depends(require_auth)])

# Hold strong refs to fire-and-forget tasks: asyncio keeps only a weak ref to a
# running Task, so a bare create_task(...) whose return value is discarded can be
# garbage-collected mid-flight, silently killing the backfill/download. The
# done-callback discards the ref once the task settles, so the set never grows.
_bg_tasks: set[asyncio.Task] = set()


def _fire(coro) -> None:
    t = asyncio.create_task(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)


@router.get("/embedding/status")
async def embedding_status() -> dict:
    """`pending` is what embed_missing() would still do; with no local model that is nothing: every material's words are
    searched as they are. `total` is every chunk."""
    provider = local_embedding.provider_if_ready()
    async with db_session.AsyncSessionLocal() as db:
        total = (await db.execute(sa_text("SELECT COUNT(*) FROM knowledge_chunks"))).scalar_one()
    pending = await embedding_service.pending_count(provider.model_id) if provider else 0
    return {
        "model": provider.model_id if provider else None,
        "embedded": total - pending if provider else 0,
        "pending": pending,
        "total": total,
        "reindex": embedding_service.reindex_status(),
        "local_model": local_embedding.download_status(),
    }


@router.post("/embedding/reindex")
async def trigger_reindex() -> dict:
    if local_embedding.provider_if_ready() is None:
        return {"started": False, "reason": "no local embedding model installed"}
    _fire(embedding_service.embed_missing())
    return {"started": True}


async def _download_and_index() -> None:
    """The materials already there are indexed as soon as the model is."""
    await local_embedding.download_local_model()
    await embedding_service.embed_missing()


@router.post("/embedding/download-model")
async def trigger_download() -> dict:
    _fire(_download_and_index())
    return {"started": True, "status": local_embedding.download_status()}
