"""PC-4: per-skill sandbox-compatibility classification + the one-time anti-fabrication
preamble at the top of the injected techniques section.

skill_compatibility(key, body) is deterministic and HONEST — "full" only when every
bundled script is runnable in the sandbox exactly as shipped."""
import pytest

from server.db.models import SkillPack
from server.registry import service


@pytest.fixture(autouse=True)
def _files_at(tmp_path, monkeypatch):
    """These tests are about how a skill's bundled files are classified, not where they live: its scripts are read
    from tmp_path/skill_scripts/<key>/ and its references from references/ there. Where they really live (the
    skill's folder in ~/.agents/skills, and nothing for a skill without one) is test_skill_old_location_gone.py's."""
    from server.services import agent_skills
    monkeypatch.setattr(agent_skills, "scripts_dir", lambda key: tmp_path / "skill_scripts" / key)
    monkeypatch.setattr(agent_skills, "references_dir", lambda key: tmp_path / "skill_scripts" / key / "references")


def _pack(key: str, body: str = "## X\nuse it") -> SkillPack:
    return SkillPack(key=key, name=key.title(), category="x", description="d",
                     tier="safe", status="registered", body=body)


# ── Part A: compatibility classification ─────────────────────────────────────────────

def test_text_only_skill_is_text(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    # no skill_scripts dir at all
    assert service.skill_compatibility("plain", "## Method\njust prose") == "text"
    # empty scripts dir is also text
    (tmp_path / "skill_scripts" / "emptydir").mkdir(parents=True)
    assert service.skill_compatibility("emptydir", "body") == "text"


def test_references_only_is_partial(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    refs = tmp_path / "skill_scripts" / "docskill" / "references"
    refs.mkdir(parents=True)
    (refs / "guide.md").write_text("# guide", encoding="utf-8")
    assert service.skill_has_references("docskill") is True
    assert service.skill_has_scripts("docskill") is False   # references/ ≠ scripts
    assert service.skill_compatibility("docskill", "body") == "partial"


def test_clean_py_scripts_are_full(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "runner"
    d.mkdir(parents=True)
    (d / "entry.py").write_text("print('hi')", encoding="utf-8")
    (d / "helper.py").write_text("X = 1", encoding="utf-8")
    assert service.skill_compatibility("runner", "body") == "full"


def test_clean_py_scripts_with_references_still_full(tmp_path, monkeypatch):
    """Bundled references are mounted read-only by the sandbox (PC-3 ②), so runnable
    scripts + refs = everything works = full."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "both"
    d.mkdir(parents=True)
    (d / "entry.py").write_text("print('ok')", encoding="utf-8")
    refs = d / "references"
    refs.mkdir()
    (refs / "notes.md").write_text("# notes", encoding="utf-8")
    assert service.skill_compatibility("both", "body") == "full"


def test_non_py_script_is_partial(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "mixed"
    d.mkdir(parents=True)
    (d / "entry.py").write_text("print('hi')", encoding="utf-8")
    (d / "run.sh").write_text("echo hi", encoding="utf-8")   # non-.py → constrained
    assert service.skill_compatibility("mixed", "body") == "partial"


def test_requires_marker_is_partial(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    for marker in ("# requires: network", "# requires: cli"):
        key = "needs" + marker.split()[-1]
        d = tmp_path / "skill_scripts" / key
        d.mkdir(parents=True)
        (d / "entry.py").write_text(marker + "\nprint('x')", encoding="utf-8")
        assert service.skill_compatibility(key, "body") == "partial", marker


def test_unreadable_script_downgrades_to_partial(tmp_path, monkeypatch):
    """A non-UTF-8 .py entry can't be verified → we refuse to promise full."""
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "binary"
    d.mkdir(parents=True)
    (d / "entry.py").write_bytes(b"\xff\xfe\x00bad")
    assert service.skill_compatibility("binary", "body") == "partial"


def test_skill_dict_carries_compatibility(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    d = tmp_path / "skill_scripts" / "runner"
    d.mkdir(parents=True)
    (d / "entry.py").write_text("print('hi')", encoding="utf-8")
    assert service._skill_dict(_pack("runner"))["compatibility"] == "full"
    assert service._skill_dict(_pack("plain"))["compatibility"] == "text"


# ── Part B: one-time anti-fabrication preamble ───────────────────────────────────────
