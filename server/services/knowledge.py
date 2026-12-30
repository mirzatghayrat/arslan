"""The ONLY knowledge-retrieval gate. The scope (the materials the turn's project holds, `usable_materials`) is written INTO the SQL, never
filtered afterwards; the passages are found by their words (material_index)."""
from __future__ import annotations

import contextvars

from sqlalchemy import select

from server.db import session as db_session
from server.services import material_index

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


async def has_materials() -> bool:
    """Whether this conversation has materials to look in."""
    from server.services.personal_context import current
    async with db_session.AsyncSessionLocal() as db:
        return bool(await usable_materials(db, current()))


async def retrieve_scoped(query: str, *, spawn_id: int | None, k: int = 5,
                          used_ref: str | None = None,
                          record_usage: bool = True, asked_for: bool = False) -> list[tuple[str, str]]:
    """Return up to k (source, text) chunks for the query within the caller's
    partition. This is the single retrieval entry point for dispatch (live +
    eval) and Arslan direct chat alike. Records material usage on each hit
    (best-effort — usage never affects what's returned).

    `asked_for`: the model looks for a material in words of its own (`recall`), so any word they share will do. A turn's
    own message is only talk until it shares a fair part of its words with a passage: one that doesn't answer it costs
    tokens and marks the turn as holding outside content.

    record_usage=False (S2 E3 hermetic replay): retrieve identically but write NO
    brain_usage rows — a replay must not mutate the Second Brain's usage counters."""
    async with db_session.AsyncSessionLocal() as db:
        from server.services.personal_context import current
        ctx = current()
        material_ids = await usable_materials(db, ctx)
        if not material_ids or (spawn_id is not None and str(spawn_id) != ctx.expert_id):
            return []
    found = await material_index.find(query, "kc.material_id IN :mids", {"mids": material_ids}, limit=k,
                                      near_best=material_index.NEAR_BEST, share=0.0 if asked_for else material_index.SHARE)
    from server.services import brain_usage
    # Count usage once per source per retrieval — "用过几次" means "retrieved in N
    # turns", not "how many chunks were injected" (a multi-chunk doc must not inflate).
    seen_refs: set[str] = set()
    for _id, src, _txt, cid, sid in found:
        ref_key = (f"material:coll:{cid}:{src}" if cid is not None
                   else f"material:spawn:{sid}:{src}")
        if ref_key in seen_refs:
            continue
        seen_refs.add(ref_key)
        if record_usage:
            await brain_usage.record("material", ref_key, used_ref=used_ref)
    # 0.1.63 C2a-2: the v1 心得 / 笔记 routes are gone; under memory v2 experiences and notes come in only
    # through personal_context, so those routes always returned nothing.
    # T1b (turn_replay): the chunks returned, by id, so a turn replayed natively later is checked against them
    RETURNED.set([row[:3] for row in found])
    return [row[1:3] for row in found]


def knowledge_block(chunks: list[tuple[str, str]]) -> str:
    """Retrieved (source, text) chunks as a section of the turn's reference block, with provenance tags, or '' if none.
    A material may be a page or a file someone else wrote, so it is framed as data, as `recall` hands it over."""
    if not chunks:
        return ""
    body = "\n- ".join(f"[{src}] {txt}" for src, txt in chunks)
    from server.orchestrator.untrusted import wrap_tool_output
    return ("\n\nYour knowledge base (use when relevant; do not fabricate beyond it):\n"
            + wrap_tool_output(f"- {body}"))
