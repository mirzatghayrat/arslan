"""Test helper: a skill's files in its folder in ~/.agents/skills (on the test's scratch HOME), the one place its
scripts and references are read from since Arslan's old data-folder location (`<data>/skill_scripts/<key>/`) was
removed (the owner's decision, 2026-12-14)."""
from __future__ import annotations

from pathlib import Path

from server.services import agent_skills

SKILL_MD = "---\nname: {key}\ndescription: Test skill {key}.\n---\n\n## Trigger\nWhen testing, run its script.\n"


def scripts(key: str) -> Path:
    """The skill's folder made (with a SKILL.md) under the patched home; returns its `scripts/`. Its references go in
    `scripts.parent / "references"`."""
    folder = agent_skills.folder(key)
    (folder / "scripts").mkdir(parents=True, exist_ok=True)
    if not (folder / "SKILL.md").exists():
        (folder / "SKILL.md").write_text(SKILL_MD.format(key=key))
    return folder / "scripts"


def approve(key: str) -> None:
    """What the card's yes leaves: the folder recorded as Arslan's, with the hashes of its files as they are now."""
    agent_skills.record(key, by=agent_skills.ARSLAN, files=agent_skills.read_folder(key)["files"])


def approve_on_read(monkeypatch) -> None:
    """For tests about what a script or reference does once it runs, not about approval: every folder skill is
    approved as it stands right before it is read."""
    real = agent_skills.checked

    async def checked(key: str):
        if agent_skills.folder(key).is_dir():
            approve(key)
        return await real(key)

    monkeypatch.setattr(agent_skills, "checked", checked)
