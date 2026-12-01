"""Materials and notes: the tree Materials lists, its content search, and a material's detail.

v0.1.66 (memory merge, PR2: one API): memory entries are read and edited only through /memory/* (server/api/companion.py).
The graph, its usage-event log, the v1 curation proposals (list, accept, dismiss) and undo-supersede are gone with the
graph view (#1055); the tree and the detail no longer read the v1 `user_facts` / `learnings` views, so they list
materials and notes only. Notes are read and edited through /brain/notes (server/api/notes.py).
"""
from __future__ import annotations

import json as _json
import re as _re

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy import text as sa_text

from server.auth import require_auth
from server.db import session as db_session
from server.db.models import Note
from server.services import brain_usage

router = APIRouter(tags=["brain"], dependencies=[Depends(require_auth)])

#: an ISO offset at the very end, e.g. "+08:00" / "-05:00" — NOT a date's hyphens
_HAS_OFFSET = _re.compile(r"[+-]\d{2}:?\d{2}$")


def _iso(ts):
    # usage_map reads via raw SQL, so SQLite hands back last_used_at as a str
    # already; only call isoformat() when it's a real datetime.
    #
    # D5: that passthrough string is SQLite's storage form,
    # "YYYY-MM-DD HH:MM:SS.ffffff" — a SPACE where ISO-8601 wants a T. `new Date(...)`
    # on it is implementation-defined: Chrome accepts it, Safari returns Invalid Date.
    # Survivable while these timestamps were only rendered as text; the activity
    # timeline PLOTS them, so normalize here instead of making every caller remember.
    # ...and it must carry a UTC designator. Every datetime the brain stores is written
    # with datetime.utcnow() — naive UTC — so a bare "2026-07-19T10:19:03" is parsed by
    # `new Date()` as LOCAL time and shifts the whole activity timeline by the viewer's
    # offset. Emitting "Z" costs one character and is the difference between a plotted
    # timeline being right and being off by hours for everyone outside UTC.
    if ts is None:
        return None
    text = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
    text = text.replace(" ", "T", 1) if " " in text else text
    # already carries an offset (a tz-aware value somewhere upstream) — leave it alone
    if text.endswith("Z") or _HAS_OFFSET.search(text):
        return text
    return text + "Z"


def _leaf(kind, ref_key, label, provenance, umap, weight=1, tags=None):
    """weight = content richness (material: chunk count; note: 1), plus its usage."""
    u = umap.get((kind, ref_key), {})
    out = {
        "kind": kind, "ref": ref_key, "label": label, "provenance": provenance, "confidence": None,
        "usage_count": u.get("usage_count", 0),
        "last_used_at": _iso(u.get("last_used_at")),
        "last_used_ref": u.get("last_used_ref"),
        "value": weight + u.get("usage_count", 0),
    }
    if tags is not None:
        out["tags"] = tags
    return out


def _mat_ref(collection_id, spawn_id, source) -> str:
    return (f"material:coll:{collection_id}:{source}" if collection_id is not None
            else f"material:spawn:{spawn_id}:{source}")


def _note_tags(raw):
    try:
        return raw if isinstance(raw, list) else _json.loads(raw or "[]")
    except Exception:  # noqa: BLE001 — tags that do not parse are no tags; the note still shows
        return []


@router.get("/brain/tree")
async def brain_tree() -> dict:
    """Materials' list: every material (fed collections, and an older install's per-spawn chunks) and every note.
    Rows are read by name (`.mappings()`), never by position."""
    async with db_session.AsyncSessionLocal() as db:
        mats = (await db.execute(sa_text(
            "SELECT collection_id, spawn_id, source, COUNT(*) n FROM knowledge_chunks "
            "GROUP BY collection_id, spawn_id, source"))).mappings().all()
        notes = (await db.execute(sa_text(
            "SELECT id, title, tags FROM notes ORDER BY updated_at DESC"))).mappings().all()
    keys = [("material", _mat_ref(m["collection_id"], m["spawn_id"], m["source"])) for m in mats]
    keys += [("note", f"note:{r['id']}") for r in notes]
    umap = await brain_usage.usage_map(keys)
    material_leaves = [
        _leaf("material", _mat_ref(m["collection_id"], m["spawn_id"], m["source"]), m["source"],
              "fed" if m["collection_id"] is not None else "spawn", umap, weight=m["n"])
        for m in mats]
    note_leaves = [_leaf("note", f"note:{r['id']}", r["title"], "handwritten", umap, tags=_note_tags(r["tags"]))
                   for r in notes]
    # STABLE KEYS, never display text: the UI translates from `kind`.
    return {"branches": [
        {"kind": "material", "label": "material", "children": material_leaves},
        {"kind": "note", "label": "note", "children": note_leaves},
    ]}


#: Chunks each search route may return before they are grouped into one row per material (Materials' search). Many
#: chunks of one large material can fill it; `truncated` then says so.
SEARCH_CHUNKS = 200


@router.get("/brain/search")
async def brain_search(q: str = Query(..., min_length=1, max_length=500),
                       limit: int = Query(20, ge=1, le=50)) -> dict:
    """Materials' content search (v0.1.66, memory merge: the user kept "search notes and materials" when the graph
    went). The user's own page searching their own materials and notes, no model involved: every collection's
    chunks through knowledge's FTS route (and its vector route, which uses only an installed local embedding model
    without a task context, so the query never leaves the machine), and every note's title and text. Each result
    carries the ref Materials lists it under (`material:coll:…`, `note:<id>`), so a hit opens that item.

    Before v0.1.66 this ran `knowledge.retrieve_scoped`, which returns nothing without a bound task context (the
    route binds none) and searches only a project's collections, never notes: it found nothing at all.

    🔴 `ranking` IS A HONESTY FIELD, not metadata: "hybrid" only when the vector route returned rows, else
    "lexical" (FTS word match). No relevance score is returned. `truncated` says a capped list is capped: more
    rows than `limit`, or a route that filled its SEARCH_CHUNKS pool (chunks are grouped into one row per material
    only after the pool, so a full pool may have left a material out).
    record_usage stays off: browsing your own materials is not the agent using them."""
    from sqlalchemy import or_

    from server.services import knowledge

    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    async with db_session.AsyncSessionLocal() as db:
        fts_ids, meta = await knowledge._fts_route(db, q, "1=1", {}, cap=SEARCH_CHUNKS)
        vec_ids, vector_meta = await knowledge._vector_route(db, q, "1=1", {}, cap=SEARCH_CHUNKS)
        meta.update(vector_meta)
        notes = (await db.execute(select(Note.id, Note.title, Note.content).where(or_(
            Note.title.ilike(f"%{escaped}%", escape="\\"), Note.content.ilike(f"%{escaped}%", escape="\\"),
        )).order_by(Note.updated_at.desc()).limit(limit + 1))).all()
    results = [{"kind": "note", "ref": f"note:{note_id}", "title": title, "snippet": (content or "").strip()[:400]}
               for note_id, title, content in notes]
    seen = set()
    for chunk_id in knowledge.rrf_merge([ids for ids in (fts_ids, vec_ids) if ids], k=SEARCH_CHUNKS):
        source, text, collection_id, spawn_id = meta[chunk_id]
        ref = _mat_ref(collection_id, spawn_id, source)
        if ref not in seen:                       # one row per material, its best chunk
            seen.add(ref)
            results.append({"kind": "material", "ref": ref, "title": (source or "").strip(),
                             "snippet": (text or "").strip()[:400]})
    full = len(fts_ids) >= SEARCH_CHUNKS or len(vec_ids) >= SEARCH_CHUNKS
    return {"query": q, "ranking": "hybrid" if vec_ids else "lexical", "truncated": len(results) > limit or full,
            "results": results[:limit]}


@router.get("/brain/entry/{kind}/{ref:path}")
async def brain_entry(kind: str, ref: str) -> dict:
    """A material's detail: its first chunks, where it came from, and its usage. A note opens in NoteEditor
    (/brain/notes/{id}); anything else is not here (v0.1.66: memory entries are read through /memory/*)."""
    if kind != "material":
        raise HTTPException(404)
    # ref = material:coll:<id>:<source>  OR  material:spawn:<id>:<source>
    parts = ref.split(":", 3)
    if len(parts) < 4 or parts[1] not in ("coll", "spawn") or not parts[2].isdigit():
        raise HTTPException(404)
    scope_col, scope_id, source = parts[1], parts[2], parts[3]
    col = "collection_id" if scope_col == "coll" else "spawn_id"
    async with db_session.AsyncSessionLocal() as db:
        rows = (await db.execute(sa_text(
            f"SELECT text FROM knowledge_chunks WHERE {col} = :i AND source = :s "
            "ORDER BY chunk_index LIMIT 3"), {"i": int(scope_id), "s": source})).all()
    if not rows:
        raise HTTPException(404)
    u = (await brain_usage.usage_map([(kind, ref)])).get((kind, ref), {})
    return {
        "kind": kind, "ref": ref, "label": source, "provenance": "fed" if scope_col == "coll" else "spawn",
        "confidence": None, "excerpt": "\n\n".join(r[0] for r in rows),
        "usage_count": u.get("usage_count", 0),
        "last_used_at": _iso(u.get("last_used_at")),
        "last_used_ref": u.get("last_used_ref"),
    }
