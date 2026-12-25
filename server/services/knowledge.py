"""The ONLY knowledge-retrieval gate. Scope filtering is written INTO the SQL
(never post-filtered): a turn sees the materials its project holds
(`usable_materials`) and no others. Hybrid FTS5 + vector routes merged by Reciprocal Rank Fusion; the
vector route silently drops out when no embedding provider / no vectors —
leaving exactly today's FTS5 behavior."""
from __future__ import annotations

import contextvars

import logging
import os
import re

from sqlalchemy import bindparam, select, text as sa_text

from server.db import session as db_session

logger = logging.getLogger(__name__)

# Word tokens: CJK *runs* or alphanumeric runs. Used to build a safe FTS5 query.
# CJK is matched as a run (not per-char) so a query like "猫粮" produces the token
# "猫粮" — which is exactly how FTS5's default (unicode61) tokenizer indexes a CJK
# run. Per-char tokens (["猫","粮"]) never match that single index token, so CJK
# retrieval would silently return nothing. ASCII behavior is unchanged.
_TOKEN_RE = re.compile(r"[0-9A-Za-z]+|[一-鿿]+")

RRF_K = 60          # standard reciprocal-rank-fusion constant
CANDIDATES = 20     # per-route candidate pool before fusion

# Recall-biased default, from when several providers' models with different
# similarity scales were in use (#1378: only the local one is). Better to let a
# low-quality neighbor through (rerank backstops it) than silently kill a real
# one. env-tunable, not precision-tuned.
_MIN_COSINE = float(os.environ.get("ARSLAN_MIN_COSINE", "0.15"))


def _safe_match_query(query: str) -> str:
    """Build an FTS5 MATCH string from query tokens (each quoted, OR-joined) so
    arbitrary user text never triggers FTS5 syntax errors. Empty → ''."""
    tokens = _TOKEN_RE.findall(query or "")
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def rrf_merge(rankings: list[list[int]], *, k: int) -> list[int]:
    """Fuse per-route id rankings: score(id) = Σ 1/(RRF_K + rank). Ties break by
    id for determinism. Returns top-k ids."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return [cid for cid, _ in ordered[:k]]


def rerank(query: str, candidates: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """轻量确定性重排:按 query 词元(_TOKEN_RE,CJK-run aware)与候选文本的
    重叠数降序;稳定排序 → 同分保持上游 RRF 顺序。非语义精排(cross-encoder/LLM
    是未来);纯 CJK 无共享分隔 run 时安全退回 RRF 原序。零依赖、零网络。"""
    qtokens = {t.lower() for t in _TOKEN_RE.findall(query or "")}
    if not qtokens or not candidates:
        return candidates

    def _overlap(item: tuple[str, str]) -> int:
        return len(qtokens & {t.lower() for t in _TOKEN_RE.findall(item[1] or "")})

    return sorted(candidates, key=lambda c: -_overlap(c))


def _bind(stmt, params: dict):
    if "mids" in params:
        stmt = stmt.bindparams(bindparam("mids", expanding=True))
    return stmt


async def _fts_route(db, query: str, where: str, params: dict, cap: int = CANDIDATES) -> tuple[list[int], dict]:
    match = _safe_match_query(query)
    if not match:
        return [], {}
    stmt = _bind(sa_text(
        "SELECT kc.id, kc.source, kc.text, kc.collection_id, kc.spawn_id FROM knowledge_chunks_fts f "
        "JOIN knowledge_chunks kc ON kc.id = f.rowid "
        f"WHERE f.text MATCH :q AND {where} ORDER BY rank LIMIT :lim"), params)
    rows = (await db.execute(stmt, {**params, "q": match, "lim": cap})).all()
    return [r[0] for r in rows], {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}


async def _vector_route(db, query: str, where: str, params: dict, cap: int = CANDIDATES) -> tuple[list[int], dict]:
    """Cosine top-`cap` (CANDIDATES for retrieval) over the scope's vectors (active model only).
    Any failure or absence of a local model/vectors → empty route (non-fatal)."""
    if not (query or "").strip():
        return [], {}
    # Only an installed local embedding model: what is asked goes to the conversation's model and to no one else, so
    # never to an embeddings API, whatever that model is (#1378).
    from server.services import local_embedding
    provider = local_embedding.provider_if_ready()
    if provider is None:
        return [], {}
    try:
        # Fetch the scope's vector rows BEFORE embedding the query: an empty
        # vector scope (fresh collection / backfill pending) must not pay an
        # embedding on every dispatch.
        from server.services.vector_scan import BATCH_SIZE, CosineTopK
        stmt = _bind(sa_text(
            "SELECT kc.id, kc.embedding FROM knowledge_chunks kc "
            f"WHERE {where} AND kc.embedding IS NOT NULL AND kc.embedding_model = :em "
            "ORDER BY kc.id"), params)
        stream = await db.stream(stmt, {**params, "em": provider.model_id})
        try:
            rows = await stream.fetchmany(BATCH_SIZE)
            if not rows:
                return [], {}  # no embedding bill for an empty scope
            qvec = (await provider.embed([query]))[0]
            top = CosineTopK(qvec, k=cap, minimum=_MIN_COSINE)
            while rows:
                top.add(rows)
                rows = await stream.fetchmany(BATCH_SIZE)
            if top.filtered or top.skipped:
                logger.debug("_MIN_COSINE=%s dropped %d vectors; skipped %d invalid vectors",
                             _MIN_COSINE, top.filtered, top.skipped)
            ids = top.ids()
        finally:
            await stream.close()
        if not ids:
            return [], {}
        # Fetch text only for the winners, and reapply the permission scope.
        details = _bind(sa_text(
            "SELECT kc.id, kc.source, kc.text, kc.collection_id, kc.spawn_id FROM knowledge_chunks kc "
            f"WHERE kc.id IN :ids AND {where} AND kc.embedding_model = :em"
        ).bindparams(bindparam("ids", expanding=True)), params)
        found = (await db.execute(details, {**params, "ids": ids, "em": provider.model_id})).all()
        meta = {row[0]: (row[1], row[2], row[3], row[4]) for row in found}
        return [cid for cid in ids if cid in meta], meta
    except Exception as exc:  # noqa: BLE001 — vector route is never fatal
        logger.warning("vector route failed (non-fatal): %s", exc)
        return [], {}


#: T1b: what the last retrieve_scoped of this context returned, as (chunk id, source, text); None where it returned
#: nothing it could name (arslan._answer_context resets it before its call).
RETURNED: contextvars.ContextVar[list | None] = contextvars.ContextVar("knowledge_returned", default=None)


async def usable_materials(db, ctx) -> list[int]:
    """The one rule on who may see which material (#1378, the user's decision of 2026-12-24): putting a material into a
    project is the permission for that project's conversations to use it with the model they run on, cloud models
    included. So: the materials the turn's project holds now, by id, whichever model runs it. None for a conversation in
    no project, in one that isn't active, or with its memory off, nor for a temporary one. Read again at each retrieval
    and each replay (turn_replay), so taking one out counts from the next request. Personal memory has rules of its own
    (personal_context); no switch of it opens or closes this."""
    from server.db.models import Project, ProjectMaterial
    if ctx is None or ctx.no_memory or ctx.temporary or not ctx.project_id:
        return []
    project = await db.get(Project, ctx.project_id)
    if project is None or project.owner_id != ctx.owner_id or project.status != "active":
        return []
    return list((await db.scalars(select(ProjectMaterial.material_id).where(
        ProjectMaterial.project_id == project.id))).all())


async def retrieve_scoped(query: str, *, spawn_id: int | None, k: int = 5,
                          used_ref: str | None = None,
                          record_usage: bool = True) -> list[tuple[str, str]]:
    """Return up to k (source, text) chunks for the query within the caller's
    partition. This is the single retrieval entry point for dispatch (live +
    eval) and Arslan direct chat alike. Records material usage on each hit
    (best-effort — usage never affects what's returned).

    record_usage=False (S2 E3 hermetic replay): retrieve identically but write NO
    brain_usage rows — a replay must not mutate the Second Brain's usage counters."""
    async with db_session.AsyncSessionLocal() as db:
        from server.services.personal_context import current
        ctx = current()
        material_ids = await usable_materials(db, ctx)
        if not material_ids or (spawn_id is not None and str(spawn_id) != ctx.expert_id):
            return []
        where, params = "kc.material_id IN :mids", {"mids": material_ids}
        fts_ids, meta = await _fts_route(db, query, where, params)
        vec_ids, vmeta = await _vector_route(db, query, where, params)
    meta.update(vmeta)
    merged = rrf_merge([r for r in (fts_ids, vec_ids) if r], k=k)
    hits = [meta[cid] for cid in merged]           # (source, text, coll_id, spawn_id)
    from server.services import brain_usage
    # Count usage once per source per retrieval — "用过几次" means "retrieved in N
    # turns", not "how many chunks were injected" (a multi-chunk doc must not inflate).
    seen_refs: set[str] = set()
    for src, _txt, cid, sid in hits:
        ref_key = (f"material:coll:{cid}:{src}" if cid is not None
                   else f"material:spawn:{sid}:{src}")
        if ref_key in seen_refs:
            continue
        seen_refs.add(ref_key)
        if record_usage:
            await brain_usage.record("material", ref_key, used_ref=used_ref)
    # 0.1.63 C2a-2: the v1 心得 / 笔记 routes are gone; under memory v2 experiences and notes come in only
    # through personal_context, so those routes always returned nothing.
    ranked = rerank(query, [(src, txt) for src, txt, _c, _s in hits])
    # T1b (turn_replay): the chunks returned, by id, so a turn replayed natively later is checked against them
    ids = {(src, txt): cid for cid, (src, txt, _c, _s) in zip(merged, hits)}
    RETURNED.set([(ids[(src, txt)], src, txt) for src, txt in ranked if (src, txt) in ids])
    return ranked


def knowledge_block(chunks: list[tuple[str, str]]) -> str:
    """Retrieved (source, text) chunks as a section of the turn's reference block, with provenance tags, or '' if none.
    A material may be a page or a file someone else wrote, so it is framed as data, as `recall` hands it over."""
    if not chunks:
        return ""
    body = "\n- ".join(f"[{src}] {txt}" for src, txt in chunks)
    from server.orchestrator.untrusted import wrap_tool_output
    return ("\n\nYour knowledge base (use when relevant; do not fabricate beyond it):\n"
            + wrap_tool_output(f"- {body}"))
