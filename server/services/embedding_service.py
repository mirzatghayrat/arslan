"""Vectors of the materials' chunks, made by the installed local model (local_embedding) and by nothing else (#1378):
what is asked is only ever embedded on this Mac, so a vector from a provider's API could never be found again, and
making one would send the whole material out for nothing. No local model: callers skip the vector route (FTS5 only)."""
from __future__ import annotations

import logging
import struct

from sqlalchemy import text as sa_text

from server.db import session as db_session
from server.services import local_embedding

logger = logging.getLogger(__name__)


def vec_to_blob(vec: list[float]) -> bytes:
    """float32 little-endian bytes for the knowledge_chunks.embedding BLOB."""
    return struct.pack(f"<{len(vec)}f", *vec)


def blob_to_vec(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


# Single-process assumption: this progress state lives in this worker's memory
# only. Under a multi-worker deployment each worker holds its own _reindex_state,
# so status and single-flight are per-worker; horizontal scaling needs this moved
# to the DB (or another shared store).
_reindex_state: dict = {"running": False, "done": 0, "total": 0, "error": None}

# NULL-safe predicate: a row needs (re-)embedding if the vector is missing OR
# the model tag is missing OR the model tag isn't the local model's (an API's, from before #1378).
# `embedding_model IS NULL` is listed explicitly even though today's writers
# always pair embedding with embedding_model — defense in depth against any
# future writer that sets one without the other. COUNT and SELECT below MUST
# stay identical or the progress total will drift from the actual work done.
_MISSING_OR_STALE = (
    "embedding IS NULL OR embedding_model IS NULL OR embedding_model != :m"
)


def reindex_status() -> dict:
    return dict(_reindex_state)


async def pending_count(model_id: str) -> int:
    """Rows embed_missing() would still process for `model_id` (NULL embedding
    OR missing/stale model tag). Shares _MISSING_OR_STALE with the backfill so
    the status endpoint's 'pending' matches the real reindex backlog."""
    async with db_session.AsyncSessionLocal() as db:
        return (await db.execute(sa_text(
            f"SELECT COUNT(*) FROM knowledge_chunks WHERE {_MISSING_OR_STALE}"),
            {"m": model_id})).scalar_one()


async def embed_missing(batch_size: int = 64) -> int:
    """Backfill vectors for chunks with NULL or stale-model embeddings.
    Single-flight (concurrent call returns 0 immediately); progress readable
    via reindex_status(). Serves: the backfill when the local model was just
    installed (server/api/embedding.py) and the retry of a failed ingest."""
    if _reindex_state["running"]:
        return 0
    # Claim the single-flight slot BEFORE any await: one between check and set
    # lets two concurrent callers both pass the check (TOCTOU). finally below
    # always resets it, including the provider-is-None early return.
    _reindex_state.update(running=True, done=0, total=0, error=None)
    done = 0
    try:
        provider = local_embedding.provider_if_ready()
        if provider is None:
            return 0
        async with db_session.AsyncSessionLocal() as db:
            _reindex_state["total"] = (await db.execute(sa_text(
                f"SELECT COUNT(*) FROM knowledge_chunks WHERE {_MISSING_OR_STALE}"),
                {"m": provider.model_id})).scalar_one()
        while True:
            async with db_session.AsyncSessionLocal() as db:
                rows = (await db.execute(sa_text(
                    f"SELECT id, text FROM knowledge_chunks WHERE {_MISSING_OR_STALE} "
                    "LIMIT :n"),
                    {"m": provider.model_id, "n": batch_size})).all()
                if not rows:
                    break
                vecs = await provider.embed([r[1] for r in rows])
                if len(vecs) != len(rows):
                    # A short response would leave the missing rows matching
                    # the predicate forever → infinite loop, done inflating.
                    raise RuntimeError(
                        f"provider returned {len(vecs)} vectors for {len(rows)} texts")
                for r, vec in zip(rows, vecs):
                    await db.execute(sa_text(
                        "UPDATE knowledge_chunks SET embedding = :b, embedding_model = :m "
                        "WHERE id = :id"),
                        {"b": vec_to_blob(vec), "m": provider.model_id, "id": r[0]})
                await db.commit()
                done += len(rows)
                _reindex_state["done"] = done
    except Exception as exc:  # noqa: BLE001 — backfill is never fatal
        logger.warning("embed_missing failed (non-fatal): %s", exc)
        _reindex_state["error"] = str(exc)
    finally:
        _reindex_state["running"] = False
    return done
