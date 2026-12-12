from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

from server.db.models import Base
from server.db.migrations.versions._0021_run_detail import upgrade_sync


async def test_0021_adds_run_detail_columns(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'m.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(upgrade_sync)
        cols = await conn.run_sync(lambda c: {col["name"] for col in inspect(c).get_columns("runs")})
    await engine.dispose()
    for c in ["model", "provider", "tokens_in", "tokens_out", "tokens_estimated",
              "error_kind", "error_text", "system_prompt", "injected_kb"]:
        assert c in cols


def test_0107_adds_the_whole_input_and_price_columns_once_and_leaves_a_database_without_them_alone(tmp_path):
    """beta.4 (item 11, #1299): `runs.input_total`, `runs.usd` and `usage_ledger.usd`, added to a database from before
    (its rows keep none, and are priced as before)."""
    import sqlite3

    import sqlalchemy as sa

    from server.db.migrations import runner
    from server.db.migrations.versions import _0107_run_input_and_price as m0107
    assert ("0107", m0107.upgrade_sync) in runner.MIGRATIONS
    path = tmp_path / "db.sqlite"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, tokens_in INTEGER)")
        raw.execute("INSERT INTO runs (tokens_in) VALUES (232)")
        raw.execute("CREATE TABLE usage_ledger (id INTEGER PRIMARY KEY, tokens_in INTEGER)")
        raw.execute("INSERT INTO usage_ledger (tokens_in) VALUES (7)")
    engine = sa.create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        m0107.upgrade_sync(connection)
        m0107.upgrade_sync(connection)                     # idempotent
        runs = connection.exec_driver_sql("SELECT tokens_in, input_total, usd, priced FROM runs").all()
        ledger = connection.exec_driver_sql("SELECT tokens_in, usd, priced FROM usage_ledger").all()
    assert [tuple(r) for r in runs] == [(232, None, None, None)] and [tuple(r) for r in ledger] == [(7, None, None)]
    with sa.create_engine(f"sqlite:///{tmp_path / 'empty.sqlite'}").begin() as connection:
        m0107.upgrade_sync(connection)
