"""0115 (v0.1.69, #1378): putting a material in a project is the permission to use it there.

The user, 2026-12-24: a project's materials may be used by its conversations with whatever model they run on, cloud models
included. The two switches a conversation row still carried go: `cloud_memory_allowed`, which used to open them, and
`allow_sensitive`, which decided nothing since v0.1.67 (one switch in Settings does).

A project holds files, not types (docs/specs/2026-12-24-project-files.md). A material gets a row of its own, one per
collection and name as they are listed today, and its chunks carry its id. A project that held a collection holds from
now on the materials that collection has at this moment, and `projects.collection_ids` goes. A collection id that names
none links to nothing, and so does one whose collection was made after the project was last saved: deleting a collection
left its id in the projects, and SQLite gave that id to the next one, which he never chose for them. (In v0.1.67 and
v0.1.68 only his own save sets `projects.updated_at`.) A chunk that is in no collection gets no row.

A project that comes to hold materials this way is marked (`materials_notice`), and its page says so once (api/projects).

An older backup is restored by the same rule: this runs on the backup's own store. The caller's one transaction holds all
of it; each step also looks at what is there, so a second run changes nothing.
"""
from __future__ import annotations

import json


def _columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}


def _collections(raw) -> list[int]:
    try:
        ids = json.loads(raw or "[]")
    except ValueError:
        return []
    return [i for i in ids if type(i) is int] if isinstance(ids, list) else []


def _give_rows(connection) -> None:
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS materials (id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, "
        "collection_id INTEGER NOT NULL, name VARCHAR(200) NOT NULL, created_at DATETIME, "
        "FOREIGN KEY(collection_id) REFERENCES collections (id) ON DELETE CASCADE)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_materials_collection_id ON materials (collection_id)")
    if "material_id" not in _columns(connection, "knowledge_chunks"):
        connection.exec_driver_sql("ALTER TABLE knowledge_chunks ADD COLUMN material_id INTEGER "
                                   "REFERENCES materials (id) ON DELETE CASCADE")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_knowledge_chunks_material_id ON knowledge_chunks (material_id)")
    found = connection.exec_driver_sql(
        "SELECT k.collection_id, k.source, MIN(k.created_at) FROM knowledge_chunks k "
        "JOIN collections c ON c.id = k.collection_id WHERE k.material_id IS NULL "
        "GROUP BY k.collection_id, k.source ORDER BY MIN(k.id)").all()
    for collection_id, name, created_at in found:
        made = connection.exec_driver_sql("INSERT INTO materials (collection_id, name, created_at) VALUES (?, ?, ?)",
                                          (collection_id, name, created_at)).lastrowid
        connection.exec_driver_sql("UPDATE knowledge_chunks SET material_id = ? "
                                   "WHERE collection_id = ? AND source = ? AND material_id IS NULL",
                                   (made, collection_id, name))


def _link(connection) -> None:
    connection.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS project_materials (project_id VARCHAR(36) NOT NULL, material_id INTEGER NOT NULL, "
        "PRIMARY KEY (project_id, material_id), "
        "FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, "
        "FOREIGN KEY(material_id) REFERENCES materials (id) ON DELETE CASCADE)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_project_materials_material_id ON project_materials (material_id)")
    columns = _columns(connection, "projects")
    if "materials_notice" not in columns:
        connection.exec_driver_sql("ALTER TABLE projects ADD COLUMN materials_notice BOOLEAN")
    if "collection_ids" not in columns:
        return
    for project_id, raw in connection.exec_driver_sql("SELECT id, collection_ids FROM projects").all():
        for collection_id in _collections(raw):
            connection.exec_driver_sql(
                "INSERT OR IGNORE INTO project_materials (project_id, material_id) SELECT p.id, m.id FROM materials m "
                "JOIN collections c ON c.id = m.collection_id JOIN projects p ON p.id = ? "
                "WHERE c.id = ? AND (c.created_at IS NULL OR c.created_at <= p.updated_at)", (project_id, collection_id))
    connection.exec_driver_sql("UPDATE projects SET materials_notice = 1 WHERE id IN (SELECT project_id FROM project_materials)")
    connection.exec_driver_sql("ALTER TABLE projects DROP COLUMN collection_ids")


def upgrade_sync(connection) -> None:
    if _columns(connection, "knowledge_chunks") and _columns(connection, "collections"):
        _give_rows(connection)
        if _columns(connection, "projects"):
            _link(connection)
    for name in ("cloud_memory_allowed", "allow_sensitive"):
        if name in _columns(connection, "conversation_contexts"):
            connection.exec_driver_sql(f"ALTER TABLE conversation_contexts DROP COLUMN {name}")


def downgrade_sync(connection) -> None:
    """Nothing is undone here (see 0108): an older build refuses a migrated database."""
