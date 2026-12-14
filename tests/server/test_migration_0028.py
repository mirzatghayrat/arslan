"""E2: _0028 evolution-real migration + recorder epoch/kind + kind='live' filters.

- upgrade_sync is idempotent and lands runs.kind/epoch/continuation/final_output,
  synthetic_tasks, evolution_attempts, evolution_proposals.base_prompt_sha.
- a legacy run (row present before the migration) backfills to epoch=0 / kind='live'.
- a recorder-created run gets epoch=1 / kind='live'.
- a kind='replay' run never surfaces in the diagnosis catalog nor as a replay_set candidate.
"""
import datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server.db import session as db_session
from server.db.migrations.versions._0008_evolution_proposals import upgrade_sync as upgrade_0008
from server.db.migrations.versions._0028_evolution_real import upgrade_sync
from server.db.models import Base, Run


@pytest.fixture
async def memdb(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", Session)
    yield Session


# --- migration shape + idempotency ------------------------------------------

@pytest.mark.asyncio
async def test_0028_idempotent_columns_and_tables():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # An install from before C7c-5b (v0.1.64): it has `spawns`, and 0008's evolution_proposals.
            await conn.exec_driver_sql("CREATE TABLE spawns (id INTEGER PRIMARY KEY)")
            await conn.run_sync(upgrade_0008)
            await conn.run_sync(upgrade_sync)
            await conn.run_sync(upgrade_sync)  # second run must be a no-op, not raise

            run_cols = {r[1] for r in await conn.exec_driver_sql("PRAGMA table_info(runs)")}
            assert {"kind", "epoch", "continuation", "final_output"} <= run_cols

            tables = {r[0] for r in await conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            assert "synthetic_tasks" in tables
            assert "evolution_attempts" in tables

            evo_cols = {r[1] for r in await conn.exec_driver_sql(
                "PRAGMA table_info(evolution_proposals)")}
            assert "base_prompt_sha" in evo_cols
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_0028_on_a_new_install_without_spawns_makes_no_expert_table():
    """C7c-5b: both tables name `spawns` in a foreign key, and a new install has no `spawns`."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(upgrade_sync)
            tables = {r[0] for r in await conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            assert not {"synthetic_tasks", "evolution_attempts"} & tables
            run_cols = {r[1] for r in await conn.exec_driver_sql("PRAGMA table_info(runs)")}
            assert {"kind", "epoch", "continuation", "final_output"} <= run_cols
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_0028_legacy_run_backfills_epoch_zero():
    """A row that existed BEFORE the migration must backfill to epoch=0 / kind='live'
    (the ADD COLUMN ... DEFAULT clause fills existing rows)."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            # legacy runs table (pre-0028 shape — no kind/epoch/continuation/final_output)
            await conn.exec_driver_sql(
                "CREATE TABLE runs (id INTEGER PRIMARY KEY, conversation_id VARCHAR(50) NOT NULL, "
                "user_message TEXT NOT NULL DEFAULT '', status VARCHAR(20), task_tokens INTEGER, "
                "created_at DATETIME)")
            await conn.exec_driver_sql(
                "INSERT INTO runs (conversation_id, status, task_tokens) VALUES ('c1','scored',0)")

            await conn.run_sync(upgrade_sync)

            row = (await conn.exec_driver_sql("SELECT kind, epoch, continuation FROM runs")).fetchone()
            assert row[0] == "live"      # kind DEFAULT 'live'
            assert row[1] == 0           # epoch DEFAULT 0 — pre-baseline quarantine
            assert row[2] == 0           # continuation DEFAULT 0
    finally:
        await engine.dispose()


# --- recorder writes epoch=1 / kind='live' ----------------------------------

@pytest.mark.asyncio
async def test_recorder_start_marks_epoch1_live(memdb, monkeypatch):
    from server.services import run_recorder

    rec = await run_recorder.RunRecorder.start(
        conversation_id="c1", spawn_name="Mermer", user_message="hi")
    async with memdb() as db:
        run = await db.get(Run, rec.run_id)
        assert run.kind == "live"
        assert run.epoch == 1
        assert run.continuation is False


@pytest.mark.asyncio
async def test_recorder_finalize_keeps_epoch1_and_continuation(memdb, monkeypatch):
    from server.services import run_recorder

    rec = await run_recorder.RunRecorder.start(
        conversation_id="c1", spawn_name="Mermer",
        user_message="继续", continuation=True)
    await rec.finalize(summary_message_id=None, full_output="done")
    async with memdb() as db:
        run = await db.get(Run, rec.run_id)
        assert run.kind == "live"
        assert run.epoch == 1
        assert run.continuation is True
        assert run.status == "recorded"


# --- kind='live' filters -----------------------------------------------------

@pytest.mark.asyncio
async def test_replay_run_absent_from_vitals(client):
    async with client.db_maker() as db:
        for kind, name in (("live", "LiveBot"), ("replay", "ReplayBot")):
            db.add(Run(conversation_id="c1",
                       spawn_name=name, user_message="t", status="recorded",
                       task_tokens=1, kind=kind, epoch=1,
                       created_at=datetime.datetime.utcnow()))
        await db.commit()

    resp = await client.get("/api/v1/runs/vitals?range=1h")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
