"""The owner's decision, 2026-12-14: Arslan's old skill location (`<data>/skill_scripts/<key>/`, where skills imported
before CAP6a kept their scripts and references) is no longer read, and the one-time export that moved them out of it
is gone. A skill with no folder in ~/.agents/skills has no scripts or references: run_python and read_skill refuse
with a plain reason, the health checks find nothing, and the start goes on. Nothing in the old location is read,
moved or deleted, and a manifest's old `export` record is kept as it is."""
import json
import logging
from pathlib import Path

import pytest

from server import config, main
from server.db import session as db_session
from server.db.models import SkillPack
from server.registry import service
from server.registry.executors import ReadSkillExecutor, RunPythonExecutor
from server.services import agent_skills, code_sandbox
from tests.server import folder_skill

pytestmark = pytest.mark.asyncio

OLD = "old-notes"                     # imported before CAP6a: a row, no folder, its files in the old location
EXPORT = {"state": "done", "exported": [], "kept": {OLD: "clash"}, "backup": None, "copies_left": [],
          "at": "2026-11-20T10:00:00+00:00"}


@pytest.fixture
async def env(execution_db, monkeypatch, tmp_path):
    from server.registry import executors
    monkeypatch.setattr(executors, "AsyncSessionLocal", execution_db)      # imported by name there
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    old = tmp_path / "data" / "skill_scripts" / OLD
    (old / "references").mkdir(parents=True)
    (old / "main.py").write_text("print('OLD-LOCATION-RAN')\n")
    (old / "references" / "notes.md").write_text("old notes\n")
    (tmp_path / "data" / agent_skills.MANIFEST).write_text(json.dumps({"version": 1, "skills": {}, "export": EXPORT}))
    async with execution_db() as db:
        db.add_all([SkillPack(key=OLD, name="Old notes", category="imported", description="d", tier="safe",
                              status="registered", body="## Trigger\nx"),
                    SkillPack(key="from-card", name="From card", category="writing", source_id="src-1",
                              description="d", tier="safe", status="registered", body="## Trigger\nx")])
        await db.commit()
    handed: list = []

    async def sandbox(code, **kwargs):
        handed.append(code)
        return {"ok": True, "stdout": "RAN", "files": [], "sandboxed": True, "network_isolated": True}

    monkeypatch.setattr(code_sandbox, "run_python", sandbox)
    return {"old": old, "handed": handed}


def _untouched(old: Path) -> None:
    assert sorted(str(p.relative_to(old)) for p in old.rglob("*")) == ["main.py", "references", "references/notes.md"]
    assert (old / "main.py").read_text() == "print('OLD-LOCATION-RAN')\n"


async def test_a_script_in_the_old_location_is_not_run(env):
    out = await RunPythonExecutor().execute({"skill_script": f"{OLD}/main.py"})
    assert out == {"ok": False, "external": False, "error": f"skill {OLD} has no folder in ~/.agents/skills, so its "
                   "scripts don't run. Skills left in Arslan's old skill location are no longer loaded."}
    assert env["handed"] == []
    _untouched(env["old"])


async def test_a_reference_in_the_old_location_is_not_read(env):
    out = await ReadSkillExecutor().execute({"key": OLD, "section": "references/notes.md"})
    assert out["ok"] is False and "no longer loaded" in out["error"] and "old notes" not in str(out)
    body = await ReadSkillExecutor().execute({"key": OLD})          # its text, kept in the library, still reads
    assert body["ok"] is True
    _untouched(env["old"])


async def test_the_health_checks_find_nothing_there(env):
    assert agent_skills.scripts_dir(OLD) is None and agent_skills.references_dir(OLD) is None
    assert service.skill_has_scripts(OLD) is False and service.skill_has_references(OLD) is False
    assert service.skill_compatibility(OLD, "## Trigger\nx") == "text"


async def test_a_folder_skill_still_runs_from_its_folder(env):
    (folder_skill.scripts(OLD) / "main.py").write_text("print('FOLDER-RAN')\n")
    folder_skill.approve(OLD)
    out = await RunPythonExecutor().execute({"skill_script": f"{OLD}/main.py"})
    assert out["ok"] is True and env["handed"] == ["print('FOLDER-RAN')\n"]
    assert service.skill_has_scripts(OLD) is True


async def test_the_start_goes_on_and_leaves_everything_as_it_was(env, caplog):
    manifest = config.data_dir() / agent_skills.MANIFEST
    with caplog.at_level(logging.WARNING):
        await main._boot_skills()
    assert not [r for r in caplog.records if "non-fatal" in r.getMessage()], caplog.text
    async with db_session.AsyncSessionLocal() as db:
        rows = {p.key: (p.enabled, p.category) for p in (await db.get(SkillPack, OLD), await db.get(SkillPack, "from-card"))}
    assert rows == {OLD: (True, "imported"), "from-card": (True, "writing")}
    assert json.loads(manifest.read_text())["export"] == EXPORT
    assert not (config.data_dir() / "backups").exists()
    assert not agent_skills.folder(OLD).exists()
    _untouched(env["old"])


async def test_a_manifest_write_keeps_the_old_export_record_as_it_is(env):
    agent_skills.record("another", by=agent_skills.ARSLAN, files=None)
    data = json.loads((config.data_dir() / agent_skills.MANIFEST).read_text())
    assert data["export"] == EXPORT and list(data["skills"]) == ["another"]


@pytest.mark.parametrize("ref", [f"{OLD}/", f"{OLD}/../x.py", f"{OLD}/sub/main.py", f"{OLD}"])
async def test_a_ref_that_is_not_key_slash_file_is_invalid_not_old_location(env, ref):
    out = await RunPythonExecutor().execute({"skill_script": ref})
    assert out == {"ok": False, "external": False, "error": "invalid 'skill_script' — expected '<skill-key>/<file>.py'"}
    assert env["handed"] == []


async def test_nothing_touches_the_old_location_when_the_skill_is_deleted(env, monkeypatch, tmp_path):
    """#1362: deleting a skill with no folder sends a copy of its text to the Trash, made in a folder of Arslan's
    own; whatever is in the old location under its key stays where it is."""
    from server.services import capability_list
    async with db_session.AsyncSessionLocal() as db:
        pack = await db.get(SkillPack, OLD)
    capability_list.skill_to_trash(pack)
    trashed = tmp_path / "home" / ".Trash" / f"Arslan capability {OLD}"
    assert sorted(p.name for p in trashed.iterdir()) == ["SKILL.md"]
    assert not list(config.data_dir().glob(".skill-text-*"))         # the staging folder went
    _untouched(env["old"])
