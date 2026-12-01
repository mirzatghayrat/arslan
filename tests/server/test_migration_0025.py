import pytest
from sqlalchemy.ext.asyncio import create_async_engine


async def _run_0025(*, v1: bool) -> tuple[set[str], set[str], set[str]]:
    """create_all first, then the migration twice (real boot order; the second run must not raise). With `v1`, the
    install still has memory v1's user_facts (tests/server/v1_memory_tables.py), as one from before 0104 does."""
    from server.db.migrations.versions._0025_second_brain_rebuild import upgrade_sync
    from server.db.models import Base
    from tests.server.v1_memory_tables import UserFact

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            if v1:
                await conn.run_sync(UserFact.__table__.create)
            await conn.run_sync(upgrade_sync)
            await conn.run_sync(upgrade_sync)
            cols = {r[1] for r in (await conn.exec_driver_sql("PRAGMA table_info(user_facts)"))}
            tables = {r[0] for r in (await conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'"))}
            idx = {r[1] for r in (await conn.exec_driver_sql("PRAGMA index_list(brain_usage)"))}
            return cols, tables, idx
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_0025_creates_tables_and_column():
    cols, tables, idx = await _run_0025(v1=True)
    assert "confidence" in cols
    assert {"learnings", "learnings_fts", "brain_usage"} <= tables
    assert any("brain_usage" in name for name in idx)


@pytest.mark.asyncio
async def test_0025_on_a_new_install_makes_no_memory_v1():
    """Since 0104 (v0.1.66) the models make no user_facts: 0025 leaves v1 alone and still makes brain_usage."""
    cols, tables, idx = await _run_0025(v1=False)
    assert cols == set()
    assert not tables & {"user_facts", "learnings", "learnings_fts"}
    assert "brain_usage" in tables and any("brain_usage" in name for name in idx)
