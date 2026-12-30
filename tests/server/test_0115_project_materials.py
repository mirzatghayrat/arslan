"""0115 (#1378): the two per-conversation switches are gone, columns and readers, and a store that had them set opens and
restores with everything else in it. A project that held whole types holds the materials those types had at the update, and
says so once."""
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from server.api.companion import ProjectEdit, ProjectInput, _project, edit_project
from server.api.projects import materials_notice_shown
from server.db.companion_models import ConversationContext, Project
from server.db.migrations import runner
from server.db.migrations.versions import _0117_material_words
from server.db.migrations.versions._0115_project_materials_permission import upgrade_sync
from server.services import backup
from server.services.memory_repository import repository

ROOT = Path(__file__).resolve().parents[2]
GONE = "cloud_memory_allowed"
OLD = "allow_sensitive"
#: Where `allow_sensitive` still stands: a turn's own field, read from the one switch in Settings (task_context), and the
#: ceiling a task keeps of it. No file here reads it off a conversation's row.
FIELD = {"server/orchestrator/arslan.py", "server/orchestrator/memory.py", "server/services/goal_command.py", "server/services/memory_tools_v2.py",
         "server/services/personal_context.py", "server/services/task_context.py", "server/services/task_repository.py",
         "server/services/task_restore.py", "server/services/task_service.py"}


def _sources():
    for top in ("server", "arslan", "web/src", "web/acceptance", "evals", "scripts", "desktop", "packaging"):
        for path in (ROOT / top).rglob("*"):
            if path.suffix in {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".rs", ".swift"} and path.is_file() and not (
                    {"node_modules", "target", ".build", "versions", "dist"} & set(path.relative_to(ROOT).parts)):
                yield path


def test_nothing_reads_the_two_switches_any_more():
    """A reader left behind would fail on the missing column, or quietly keep an old rule alive."""
    seen = {GONE: set(), OLD: set()}
    counted = 0
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        counted += 1
        for name, files in seen.items():
            if re.search(rf"\b{name}\b", text):
                files.add(str(path.relative_to(ROOT)))
    assert counted > 500                                   # the scan did look
    assert seen[GONE] == set()
    assert seen[OLD] == FIELD
    for path in FIELD:                                     # and none of those takes it from a stored row
        assert not re.search(rf"\b(?:row|settings|conversation|parent|effective|chain)\.{OLD}\b", (ROOT / path).read_text())


def test_the_models_have_neither_column():
    assert not {GONE, OLD} & set(ConversationContext.__table__.columns.keys())


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


#: The two tables as v0.1.67 and v0.1.68 made them (their own `sqlite_master`), before materials had rows.
OLD_CHUNKS = """CREATE TABLE knowledge_chunks (id INTEGER NOT NULL, spawn_id INTEGER, collection_id INTEGER,
    source VARCHAR(200) NOT NULL, chunk_index INTEGER NOT NULL, text TEXT NOT NULL, embedding BLOB, embedding_model VARCHAR(80),
    created_at DATETIME, origin_label VARCHAR(100), PRIMARY KEY (id),
    CONSTRAINT ck_chunk_exactly_one_scope CHECK ((spawn_id IS NULL) != (collection_id IS NULL)),
    FOREIGN KEY(collection_id) REFERENCES collections (id) ON DELETE CASCADE)"""
OLD_PROJECTS = """CREATE TABLE projects (id VARCHAR(36) NOT NULL, owner_id VARCHAR(100) NOT NULL, name VARCHAR(200) NOT NULL,
    kind VARCHAR(30) NOT NULL, summary TEXT NOT NULL, workspace_ref VARCHAR(200), collection_ids JSON NOT NULL, app_binding JSON,
    status VARCHAR(20) NOT NULL, version INTEGER NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL,
    template VARCHAR(30), finish_line TEXT, stage VARCHAR(20), paused BOOLEAN, done_at DATETIME, plan_version INTEGER,
    PRIMARY KEY (id), CONSTRAINT ck_project_version CHECK (version > 0),
    CONSTRAINT ck_project_status CHECK (status IN ('active','archived')))"""
#: What each project's collection list said, and what it holds after: names of (type, file).
PROJECTS = {"held": ("[7, 9]", {("PDF", "tide.pdf"), ("PDF", "pier.pdf"), ("Word", "tide.pdf")}), "empty": ("[]", set()),
            "none": ("null", set()), "twice": ("[9, 9]", {("Word", "tide.pdf")}), "dangling": ("[42, 3]", set()),
            "half": ("[42, 9]", {("Word", "tide.pdf")}), "odd": ('["7", true, null, {"id": 7}]', set()), "broken": ("[7", set())}


def _age(path):
    """The store as v0.1.68 left it: both columns, one row with both on, whole collections on the projects, 0115 and 0117 not run."""
    with closing(sqlite3.connect(path)) as db:
        for name in (GONE, OLD):
            db.execute(f"ALTER TABLE conversation_contexts ADD COLUMN {name} BOOLEAN NOT NULL DEFAULT 0")
        for table in ("project_materials", "materials", "knowledge_chunks", "knowledge_words", "projects"):
            db.execute(f"DROP TABLE {table}")
        db.execute(OLD_CHUNKS)
        for column in ("spawn_id", "collection_id"):
            db.execute(f"CREATE INDEX ix_knowledge_chunks_{column} ON knowledge_chunks ({column})")
        db.execute(OLD_PROJECTS)
        db.execute("CREATE VIRTUAL TABLE knowledge_chunks_fts USING fts5(text)")
        db.execute("DELETE FROM schema_version WHERE version IN ('0115', '0117')")
        db.executemany("INSERT INTO collections (id, name) VALUES (?, ?)", [(3, "Web"), (7, "PDF"), (9, "Word"), (11, "Text")])
        db.executemany("INSERT INTO knowledge_chunks (id, spawn_id, collection_id, source, chunk_index, text, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", [
                           (1, None, 7, "tide.pdf", 0, "harbour tide one", "2026-11-02"), (2, None, 7, "pier.pdf", 0, "harbour pier", "2026-11-03"),
                           (3, None, 7, "tide.pdf", 1, "harbour tide two", "2026-11-04"), (4, None, 9, "tide.pdf", 0, "harbour letter", "2026-11-05"),
                           (5, None, 11, "loose.txt", 0, "harbour loose", "2026-11-06"), (6, 2, None, "well.txt", 0, "harbour well", "2026-11-07"),
                           (7, None, 42, "gone.txt", 0, "harbour of a type that is gone", "2026-11-08")])
        db.execute("INSERT INTO knowledge_chunks_fts (rowid, text) SELECT id, text FROM knowledge_chunks")
        for name, (collections, _) in PROJECTS.items():
            db.execute("INSERT INTO projects (id, owner_id, name, kind, summary, collection_ids, status, version, created_at, "
                       "updated_at) VALUES (?, 'local', ?, 'general', 'kept', ?, 'active', 4, '2026-12-01', '2026-12-02')",
                       (name, name, collections))
        db.execute(f"INSERT INTO conversation_contexts (id, owner_id, project_id, no_memory, no_learning, temporary, kind, "
                   f"pinned, permission_mode, version, created_at, updated_at, {GONE}, {OLD}) VALUES ('was-on', 'local', "
                   "'held', 0, 1, 0, 'chat', 1, 'plan', 6, '2026-12-01', '2026-12-02', 1, 1)")
        db.commit()


def _held(path) -> dict:
    found = {name: set() for name in PROJECTS}
    for row in _rows(path, "SELECT p.project_id, c.name AS type, m.name FROM project_materials p "
                           "JOIN materials m ON m.id = p.material_id JOIN collections c ON c.id = m.collection_id"):
        found[row["project_id"]].add((row["type"], row["name"]))
    return found


def _open(path):
    """What a launch does to a store."""
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            runner.prepare_upgrade_backup(connection)
            Project.metadata.create_all(connection)
            return runner.apply_pending(connection)
    finally:
        engine.dispose()


def _rows(path, sql):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql)]


def test_a_store_with_the_switches_on_opens_and_loses_nothing_else(execution_db, tmp_path):
    path = tmp_path / "execution.db"
    _age(path)
    [before] = _rows(path, "SELECT * FROM conversation_contexts")
    projects = _rows(path, "SELECT * FROM projects ORDER BY id")
    chunks = _rows(path, "SELECT * FROM knowledge_chunks ORDER BY id")
    assert before[GONE] == before[OLD] == 1
    assert _open(path) == ["0115", "0117"]
    [after] = _rows(path, "SELECT * FROM conversation_contexts")
    assert after == {name: value for name, value in before.items() if name not in (GONE, OLD)}
    now = _rows(path, "SELECT * FROM projects ORDER BY id")
    assert {row["id"] for row in now if row.pop("materials_notice")} == {name for name, (_, holds) in PROJECTS.items() if holds}
    assert now == [{name: value for name, value in row.items() if name != "collection_ids"} for row in projects]
    assert _held(path) == {name: holds for name, (_, holds) in PROJECTS.items()}
    assert _rows(path, "SELECT m.name, c.name AS type, m.created_at FROM materials m JOIN collections c ON c.id = m.collection_id "
                       "ORDER BY m.id") == [
        {"name": "tide.pdf", "type": "PDF", "created_at": "2026-11-02"}, {"name": "pier.pdf", "type": "PDF", "created_at": "2026-11-03"},
        {"name": "tide.pdf", "type": "Word", "created_at": "2026-11-05"}, {"name": "loose.txt", "type": "Text", "created_at": "2026-11-06"}]
    kept = _rows(path, "SELECT * FROM knowledge_chunks ORDER BY id")
    assert [row.pop("material_id") for row in kept] == [1, 2, 1, 3, 4, None, None]        # a private one, and one whose type is gone
    assert kept == [{name: value for name, value in row.items() if not name.startswith("embedding")} for row in chunks]     # 0117
    assert _rows(path, "PRAGMA integrity_check") == [{"integrity_check": "ok"}]
    assert [row["rowid"] for row in _rows(path, "PRAGMA foreign_key_check")] == [7]       # as it was: its type was gone before


def test_a_second_run_brings_no_notice_back(execution_db, tmp_path):
    path = tmp_path / "execution.db"
    _age(path)
    _open(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE projects SET materials_notice = NULL")
        db.commit()
    engine = create_engine(f"sqlite:///{path}")
    before = [_rows(path, f"SELECT * FROM {table}") for table in ("materials", "project_materials", "knowledge_chunks")]
    with engine.begin() as connection:
        upgrade_sync(connection)
    engine.dispose()
    assert before == [_rows(path, f"SELECT * FROM {table}") for table in ("materials", "project_materials", "knowledge_chunks")]
    assert {row["materials_notice"] for row in _rows(path, "SELECT * FROM projects")} == {None}


def test_a_new_store_marks_nothing(execution_db, tmp_path):
    with closing(sqlite3.connect(tmp_path / "execution.db")) as db:
        assert "materials_notice" in _columns(db, "projects")
        assert not {GONE, OLD} & _columns(db, "conversation_contexts")
        assert "collection_ids" not in _columns(db, "projects")


@pytest.mark.parametrize("made_first", [True, False], ids=["create_all first", "the migration alone"])
def test_an_old_store_ends_in_the_shape_of_a_new_one(execution_db, tmp_path, made_first):
    """The new tables come from the models at a start and from the migration's own text without one: they must agree."""
    def shape(db):
        out = {}
        for table in ("materials", "project_materials", "knowledge_chunks", "projects"):
            out[table] = (sorted(row[1:4] + row[5:] for row in db.execute(f"PRAGMA table_info({table})")),
                          sorted(row[2:] for row in db.execute(f"PRAGMA foreign_key_list({table})")),
                          sorted(tuple(c[2] for c in db.execute(f"PRAGMA index_info('{row[1]}')")) + row[1:4]
                                 for row in db.execute(f"PRAGMA index_list({table})")),
                          "AUTOINCREMENT" in db.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0])
        return out
    path = tmp_path / "execution.db"
    with closing(sqlite3.connect(path)) as db:
        new = shape(db)
    _age(path)
    if made_first:
        _open(path)
    else:
        engine = create_engine(f"sqlite:///{path}")
        with engine.begin() as connection:
            upgrade_sync(connection)
            _0117_material_words.upgrade_sync(connection)
        engine.dispose()
    with closing(sqlite3.connect(path)) as db:
        assert shape(db) == new
    assert new["materials"][3]


async def test_the_project_returns_what_it_returned_and_nothing_fed_after(execution_db, tmp_path):
    from server.services import ingest, knowledge
    from server.services import personal_context as pc
    from tests.server.v2_retrieval import context
    await execution_db.kw["bind"].dispose()
    _age(tmp_path / "execution.db")
    _open(tmp_path / "execution.db")

    async def finds(project_id):
        with pc.bind(context(project_id=project_id)):
            return sorted(text for _, text in await knowledge.retrieve_scoped("harbour", spawn_id=None, k=20))
    before = ["harbour letter", "harbour pier", "harbour tide one", "harbour tide two"]       # all of PDF and of Word
    assert await finds("held") == before
    for collection_id, name in ((7, "tide.pdf"), (9, "new.docx"), (3, "page")):
        assert await ingest.ingest_text(None, name, "harbour later", collection_id=collection_id) == 1
    assert await finds("held") == before and await finds("dangling") == []


@pytest.mark.parametrize("made, linked", [
    (None, True), ("2026-11-30 10:00:00.000000", True), ("2026-12-02 10:00:00.000000", True),
    ("2026-12-02 10:00:00.000001", False)], ids=["day unknown", "before the save", "with the save", "after the save"])
def test_a_deleted_types_number_given_to_another_type_links_nothing(execution_db, tmp_path, made, linked):
    """Old versions left a deleted type's number in the project, and SQLite gave it to the next type. Only his own save
    of the project sets `updated_at` there, so a type made after that is one he never chose for it."""
    path = tmp_path / "execution.db"
    _age(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE projects SET updated_at = '2026-12-02 10:00:00.000000'")
        db.execute("UPDATE collections SET created_at = ? WHERE id = 9", (made,))
        db.commit()
    _open(path)
    held = _held(path)
    assert held["held"] == PROJECTS["held"][1] - (set() if linked else {("Word", "tide.pdf")})
    assert held["twice"] == (PROJECTS["twice"][1] if linked else set())
    [marked] = _rows(path, "SELECT materials_notice FROM projects WHERE id = 'twice'")
    assert bool(marked["materials_notice"]) is linked


@pytest.mark.parametrize("with_current", [True, False])
def test_an_older_archive_restores(execution_db, tmp_path, with_current):
    """The archive still has both columns, set. The restore reads it before its migrations; then a launch opens it: the
    switches are gone, and its projects are archived, so their materials wait until he takes them out."""
    old, archive, current = tmp_path / "old.db", tmp_path / "old.zip", tmp_path / "execution.db"
    with closing(sqlite3.connect(current)) as db, closing(sqlite3.connect(old)) as copy:
        db.backup(copy)
        db.execute("INSERT INTO collections (id, name) VALUES (42, 'Fed since')")
        db.execute("INSERT INTO materials (id, collection_id, name) VALUES (1, 42, 'since.pdf')")
        db.execute("INSERT INTO knowledge_chunks (id, collection_id, material_id, source, chunk_index, text) "
                   "VALUES (1, 42, 1, 'since.pdf', 0, 'harbour since')")
        db.commit()
    _age(old)
    backup.create(tmp_path, archive, db_path=old)
    backup.restore(archive, tmp_path / "restored", **({"current_db_path": current} if with_current else {}))
    path = tmp_path / "restored" / "arslan.db"
    assert _open(path) == ["0115", "0117"]
    [row] = _rows(path, "SELECT * FROM conversation_contexts")
    assert (row["id"], row["project_id"], row["pinned"], row["permission_mode"]) == ("was-on", "held", 1, "plan")
    assert not {GONE, OLD} & set(row)
    assert {(p["id"], p["status"], p["materials_notice"]) for p in _rows(path, "SELECT * FROM projects")} == {
        (name, "archived", 1 if holds else None) for name, (_, holds) in PROJECTS.items()}
    # the archive's own collections, not those of the store that made way for it (its 42 is no 42 of the archive)
    assert _held(path) == {name: holds for name, (_, holds) in PROJECTS.items()}


async def test_the_page_says_it_once_and_saying_it_touches_no_running_task(execution_db):
    async with execution_db() as db:
        db.add(Project(id="held", name="Held", materials_notice=True))
        await db.commit()

    async def shown():
        async with execution_db() as db:
            row = await db.get(Project, "held")
            return _project(row)["materials_notice"], row.version
    assert await shown() == (True, 1)
    async with repository() as repo:                       # an edit is not the page having said it
        await edit_project("held", ProjectEdit(expected_version=1, project=ProjectInput(name="Held")), repo=repo)
    assert await shown() == (True, 2)
    async with repository() as repo:
        await materials_notice_shown("held", repo=repo)
    assert await shown() == (False, 2)                     # the version pins running tasks: it doesn't move


async def test_the_context_route_refuses_the_old_switch(execution_db):
    from pydantic import ValidationError

    from server.api.companion import ConversationSettings
    with pytest.raises(ValidationError):
        ConversationSettings(expected_version=0, **{GONE: True})
