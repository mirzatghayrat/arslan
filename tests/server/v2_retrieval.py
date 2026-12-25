"""A retrieval scope for tests: a project that holds materials, and a turn context bound to it.

knowledge.retrieve_scoped reads only the materials the turn's project holds (0115, #1378).
"""
from sqlalchemy import select, update

from server.db.models import KnowledgeChunk, Material, Project, ProjectMaterial
from server.services import personal_context as pc


def context(project_id: str = "p-test", **overrides) -> pc.TaskMemoryContext:
    fields = dict(task_id="t", run_id="r", project_id=project_id, model_is_local=True, cloud_memory_default=True)
    fields.update(overrides)
    return pc.TaskMemoryContext(**fields)


async def hold(db, *collection_ids, project_id: str = "p-test") -> list[int]:
    """The project (made when it isn't there) holds what these collections have now, as 0115 links them. Chunks a test
    wrote without a material get one here. Returns the materials' ids; the caller commits."""
    await db.flush()
    loose = (await db.execute(select(KnowledgeChunk.collection_id, KnowledgeChunk.source).where(
        KnowledgeChunk.collection_id.is_not(None), KnowledgeChunk.material_id.is_(None)).distinct())).all()
    for collection_id, source in loose:
        row = Material(collection_id=collection_id, name=source)
        db.add(row)
        await db.flush()
        await db.execute(update(KnowledgeChunk).where(
            KnowledgeChunk.collection_id == collection_id, KnowledgeChunk.source == source).values(material_id=row.id))
    if await db.get(Project, project_id) is None:
        db.add(Project(id=project_id, name=project_id))
        await db.flush()
    ids = (await db.scalars(select(Material.id).where(Material.collection_id.in_(collection_ids)))).all()
    db.add_all(ProjectMaterial(project_id=project_id, material_id=i) for i in ids)
    await db.flush()
    return list(ids)
