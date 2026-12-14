"""PC1-c Part B: the equipment skill dict carries has_scripts, computed from the
data_dir/skill_scripts/<key>/ dir that RunPythonExecutor._load_skill_script resolves
against. So _equipment_block_from emits the run-hint line for script-bearing skills
and omits it for scriptless ones."""
import pytest

from server.registry import service


@pytest.fixture(autouse=True)
def _files_at(tmp_path, monkeypatch):
    """These tests are about how a skill's bundled files are classified, not where they live: its scripts are read
    from tmp_path/skill_scripts/<key>/ and its references from references/ there. Where they really live (the
    skill's folder in ~/.agents/skills, and nothing for a skill without one) is test_skill_old_location_gone.py's."""
    from server.services import agent_skills
    monkeypatch.setattr(agent_skills, "scripts_dir", lambda key: tmp_path / "skill_scripts" / key)
    monkeypatch.setattr(agent_skills, "references_dir", lambda key: tmp_path / "skill_scripts" / key / "references")


def test_skill_has_scripts_detects_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "withscripts"
    d.mkdir(parents=True)
    (d / "entry.py").write_text("x = 1", encoding="utf-8")
    assert service.skill_has_scripts("withscripts") is True
    assert service.skill_has_scripts("noscripts") is False


def test_skill_has_scripts_empty_dir_is_false(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    (tmp_path / "skill_scripts" / "emptydir").mkdir(parents=True)
    assert service.skill_has_scripts("emptydir") is False
    assert service.skill_has_scripts("") is False
