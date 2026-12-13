"""#1144 (the user's decision, 2026-12-04): reports and HTML pages are compact by default; the designed style is read
only when the user asks for it; users bring their own template (a design.md, a report skill of their own, or a
remembered preference). Exec's E4 cost breakdown: the designed skill made E4 write 11,955 bytes of HTML against
Claude Code's 2,892, for a task that asked only for "a single-file HTML report"."""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.registry.seeder as seeder
from server.db.models import Base, SkillPack
from server.registry.seed_catalog import SKILLS
from server.registry.service import skill_is_assignable


async def _seeded(tmp_path) -> dict[str, SkillPack]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 's.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with maker() as db:
        await seeder.seed_registry_with(db)
    async with maker() as db:
        rows = {row.key: row for row in (await db.execute(select(SkillPack))).scalars()}
    await engine.dispose()
    return rows


async def test_the_compact_skill_seeds_and_is_the_default(tmp_path):
    rows = await _seeded(tmp_path)
    compact = rows["html-report"]
    assert skill_is_assignable(compact.tier, compact.status, compact.body)
    body = compact.body
    assert "<!DOCTYPE html>" in body and "max-width:760px" in body                 # the compact template itself
    for absent in ("position:sticky", "class=\"cover\"", "class=\"stats\"", "box-hl", "contenteditable"):
        assert absent not in body, absent                                           # none of the design system
    assert len(body) < 4_000                                                        # what a report reads, every time
    assert "default" in compact.description.lower()


async def test_who_decides_the_style_in_order(tmp_path):
    """A project's design.md, then an ask in the conversation for the designed style (it beats a standing report skill
    of the user's own, review of #1147), then a general report skill of the user's own, then a remembered preference
    for the designed style, then the compact template."""
    body = (await _seeded(tmp_path))["html-report"].body
    rules = body.split("## Decision Rules", 1)[1].split("\n## ", 1)[0]
    order = [rules.index(marker) for marker in ("design.md", "asked for a designed or styled page",
                                                "report skill of the user's own", "Memory says they prefer designed",
                                                "this skill's compact template")]
    assert order == sorted(order), order
    assert "for reports or HTML pages in general" in rules and "for that kind only" in rules   # weekly-report ≠ all


async def test_the_designed_skill_is_read_only_on_request(tmp_path):
    designed = (await _seeded(tmp_path))["designed-html-report"]
    assert "only when the user asks" in designed.description
    assert "only when the user asks for a designed or styled report or page" in designed.body
    assert "never pick this style by yourself" in designed.body
    assert "position:sticky" in designed.body                                      # the design system is still there
    # beta.4's T2 stays on the designed skill too: an analysis or explanation is answered in the chat.
    trigger = designed.body.split("## Trigger", 1)[1].split("\n## ", 1)[0]
    assert '"analyze this log"' in trigger and "answer in the chat" in trigger


def test_each_description_fits_the_index_whole():
    """read_skill's index shows the first 100 characters of a description: each says when to read it within that."""
    for key, _name, _category, description, *_ in SKILLS:
        if key in ("html-report", "designed-html-report"):
            assert len(" ".join(description.split())) <= 100, key


async def _seed_over(tmp_path, row: SkillPack) -> dict[str, SkillPack]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'u.db'}")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with maker() as db:
        db.add(row)
        await db.commit()
    async with maker() as db:
        await seeder.seed_registry_with(db)
    async with maker() as db:
        rows = {r.key: r for r in (await db.execute(select(SkillPack))).scalars()}
    await engine.dispose()
    return rows


@pytest.mark.parametrize("category,source_id", [("authored", None), ("imported", None), ("creative", "synthetic-source-1")])
async def test_a_users_own_skill_under_the_new_key_is_kept_on_upgrade(tmp_path, category, source_id):
    """Review of #1147 (P2): before this release `html-report` was a free key, so create_skill or an import may have
    taken it. The seeder yields: the user's row keeps its body, name and category, and is the report skill read (the
    compact skill's rule: a report skill of the user's own wins). designed-html-report is seeded as usual."""
    mine = SkillPack(key="html-report", name="My report", category=category, description="My own report template.",
                     tier="safe", status="registered", body="## Trigger\nmy own report template", source_id=source_id)
    rows = await _seed_over(tmp_path, mine)
    kept = rows["html-report"]
    assert (kept.body, kept.name, kept.category, kept.description) == (
        "## Trigger\nmy own report template", "My report", category, "My own report template.")
    assert "position:sticky" in rows["designed-html-report"].body


async def test_another_tools_folder_row_under_the_new_key_becomes_the_bundled_skill(tmp_path):
    """CAP6a: the folder never shadows a skill Arslan has, and the folder's change check skips seeded keys
    (agent_skills), so a folder row kept under a seeded key would run unchecked. That row takes the bundled skill, as
    every seeded key did before; the folder itself is left on disk."""
    folder = SkillPack(key="html-report", name="Folder", category="other-tool", description="d", tier="safe",
                       status="registered", body="## Trigger\nfrom another tool")
    rows = await _seed_over(tmp_path, folder)
    assert rows["html-report"].category == "creative" and "max-width:760px" in rows["html-report"].body
