"""#1144 (the user's decision, 2026-12-04): reports and HTML pages are compact by default; the designed style is read
only when the user asks for it; users bring their own template (a design.md, a report skill of their own, or a
remembered preference). Exec's E4 cost breakdown: the designed skill made E4 write 11,955 bytes of HTML against
Claude Code's 2,892, for a task that asked only for "a single-file HTML report"."""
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
    """A project's design.md, then a report skill of the user's own, then an ask (or a remembered preference) for the
    designed style, then the compact template."""
    body = (await _seeded(tmp_path))["html-report"].body
    order = [body.index(marker) for marker in ("design.md", "report skill of the user's own", "designed-html-report",
                                               "this skill's compact template")]
    assert order == sorted(order), order
    assert "Memory" in body                                                         # a remembered preference counts


async def test_the_designed_skill_is_read_only_on_request(tmp_path):
    designed = (await _seeded(tmp_path))["designed-html-report"]
    assert "only when the user asks" in designed.description
    assert "only when the user asks for a designed or styled report or page" in designed.body
    assert "never pick this style by yourself" in designed.body
    assert "position:sticky" in designed.body                                      # the design system is still there


def test_each_description_fits_the_index_whole():
    """read_skill's index shows the first 100 characters of a description: each says when to read it within that."""
    for key, _name, _category, description, *_ in SKILLS:
        if key in ("html-report", "designed-html-report"):
            assert len(" ".join(description.split())) <= 100, key
