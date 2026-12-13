"""designed-html-report seed skill: real body seeds from the SKILL.md file and the skill
is assignable through the registry choke point."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import server.registry.seeder as seeder
from server.db.models import Base, SkillPack
from server.registry.service import skill_is_assignable


async def _seeded_row(tmp_path) -> SkillPack:
    """Seed the real catalog (real seeds dir, no monkeypatch) into a scratch DB."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'s.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with m() as db:
        await seeder.seed_registry_with(db)
    async with m() as db:
        return (await db.execute(
            select(SkillPack).where(SkillPack.key == "designed-html-report"))).scalar_one()


async def test_seeds_with_real_body_and_is_assignable(tmp_path):
    row = await _seeded_row(tmp_path)
    # Non-empty body carrying the raw-document output rule (the frontend HTML card only
    # triggers when the whole message starts with <!DOCTYPE html> — no fences).
    assert row.body and "<!DOCTYPE html>" in row.body
    assert "design.md" in row.body            # rule 1: project design spec overrides
    assert skill_is_assignable(row.tier, row.status, row.body)



# beta.4 (the user's decision T2, 2026-12-12): the report skill runs only when the user asks for a report, a page or a
# document. Which skill applies is the model's choice, from the skill list in read_skill's description (one line per
# skill, `arslan._skill_index`) and then the skill's Trigger section; there is no keyword router. These pin the words it
# chooses from. Runs 754 ("explain this screenshot") and 878 ("explain what this says, in detail") read this skill and
# wrote an HTML report the user never asked for.
# #1144 (the user's decision, 12-04) makes html-report the skill a plain report ask reads, so T2's words move to it;
# designed-html-report is read only when the user asks for the designed style (tests/server/test_html_report_1144.py).
EXPLICIT = "only when the user asks for a report, page or document"


async def test_the_skill_list_line_says_it_is_for_an_explicit_report_request(tmp_path, monkeypatch):
    import server.db.session as db_session
    from server.orchestrator import arslan
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'i.db'}")
    m = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with m() as db:
        await seeder.seed_registry_with(db)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", m)
    lines = (await arslan._skill_index()).splitlines()
    [line] = [x for x in lines if x.startswith("- html-report")]
    assert EXPLICIT in line                       # inside the 100 characters the list shows
    assert "analys" not in line.lower()
    [designed] = [x for x in lines if x.startswith("- designed-html-report")]
    assert "only when the user asks for a designed or styled page" in designed and "analys" not in designed.lower()


def test_the_trigger_names_explicit_requests_and_keeps_analysis_in_the_chat():
    body = seeder._skill_body("html-report")
    trigger = body.split("## Trigger", 1)[1].split("\n## ", 1)[0]
    activate = trigger.strip().split("\n\n", 1)[0]
    assert "Activate only when the user explicitly asks for" in activate
    assert "make me an HTML report" in activate                   # selected
    assert "analysis" not in activate.split("asks for", 1)[1].split(".", 1)[0]
    assert '"analyze this log"' in trigger and "answer in the chat" in trigger   # not selected
