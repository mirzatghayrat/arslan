"""A material is one thing he fed: a row, its chunks, and the projects he put it in (0115, #1378;
docs/specs/2026-12-24-project-files.md). Which of them a conversation may use is `knowledge.usable_materials`, nowhere else.

Whatever takes a material away from a project raises that project's `version`: a turn that is running there may carry its
passages, and it stops (task_repository, `task_project_changed`): before its next request, or at its end when it is on its
last one, and that reply isn't kept. Adding one stops nothing."""
from __future__ import annotations

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.sqlite import insert

from server.db.models import Collection, KnowledgeChunk, Material, Project, ProjectMaterial
from server.db.task_models import CompanionTask


async def listed(db, project_id: str | None = None) -> list[dict]:
    """Every material, or a project's, newest first. Two of one name are two. `type`: the collection it is filed in."""
    query = select(Material, Collection.name).join(Collection, Collection.id == Material.collection_id)
    if project_id is not None:
        query = query.join(ProjectMaterial, ProjectMaterial.material_id == Material.id).where(
            ProjectMaterial.project_id == project_id)
    rows = (await db.execute(query.order_by(Material.id.desc()))).all()
    return [{"id": row.id, "name": row.name, "type": filed_in,
             "added_at": row.created_at.isoformat() + "Z" if row.created_at else None} for row, filed_in in rows]


async def put_in(db, project_id: str, material_id: int) -> bool:
    """Into this project, once however often it is asked; False when there is no such material."""
    if await db.get(Material, material_id) is None:
        return False
    await db.execute(insert(ProjectMaterial).values(project_id=project_id, material_id=material_id).on_conflict_do_nothing())
    return True


async def _unlink(db, *where) -> bool:
    held = (await db.scalars(select(ProjectMaterial.project_id).where(*where).distinct())).all()
    await db.execute(delete(ProjectMaterial).where(*where))
    await db.execute(update(Project).where(Project.id.in_(held)).values(version=Project.version + 1)
                     .execution_options(synchronize_session=False))
    return bool(held)


async def take_out(db, project_id: str, material_id: int) -> list[str]:
    """Out of this project only; the material stays. One that isn't in it changes nothing. Returns the conversations whose
    turn is running in the project: each of them stops, one on its last request too.

    A turn's task is written before it looks a material up, and it is what the stop is read from (task_repository). It is
    read after the change, in its transaction, which nothing else can write into: a turn that starts later has the new
    version and doesn't hold the material."""
    if not await _unlink(db, ProjectMaterial.project_id == project_id, ProjectMaterial.material_id == material_id):
        return []
    return list((await db.scalars(select(CompanionTask.conversation_id).where(
        CompanionTask.project_id == project_id, CompanionTask.phase.in_(("running", "verifying")))
        .order_by(CompanionTask.created_at))).all())


async def remove(db, collection_id: int, name: str | None = None) -> int:
    """Deletes a collection's materials, or those of one name: chunks, search rows, links and rows. The caller commits,
    so all of it goes or none. Returns how many chunks went."""
    chunks, rows = [KnowledgeChunk.collection_id == collection_id], [Material.collection_id == collection_id]
    if name is not None:
        chunks.append(KnowledgeChunk.source == name)
        rows.append(Material.name == name)
    ids = (await db.scalars(select(KnowledgeChunk.id).where(*chunks))).all()
    for chunk_id in ids:
        await db.execute(text("DELETE FROM knowledge_chunks_fts WHERE rowid = :rid"), {"rid": chunk_id})
    await _unlink(db, ProjectMaterial.material_id.in_(select(Material.id).where(*rows)))
    await db.execute(delete(KnowledgeChunk).where(*chunks))
    await db.execute(delete(Material).where(*rows))
    return len(ids)
