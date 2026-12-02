import pytest
from sqlalchemy import insert, text

from arslan.companion.memory import MemoryActor, MemoryScope, MemoryWrite
from server.db.migrations.versions._0104_drop_v1_memory import upgrade_sync as drop_v1
from server.db.models import Base
from server.services.memory_activation import activate_sync
from server.services.memory_migration import migrate_legacy_sync
from server.services.memory_repository import is_active, repository
from tests.server.v1_memory_tables import UserFact

# Activation is what this file tests, so its databases start as an install from before 0104 with memory on v1.
# Permanent: kept while activation exists (marker memory_v1 in pyproject.toml).
pytestmark = pytest.mark.memory_v1

V1_OBJECTS = "('user_facts','learnings','legacy_user_facts','legacy_learnings','memory_legacy_map')"


async def activate(maker):
    async with maker.kw["bind"].begin() as db:
        await db.run_sync(migrate_legacy_sync)
        await db.run_sync(activate_sync)


async def upgrade(maker):
    async with maker.kw["bind"].begin() as db:
        await db.run_sync(drop_v1)


async def v2_contents(db) -> list[str]:
    return list((await db.execute(text(
        "SELECT r.content FROM memory_entries e JOIN memory_revisions r ON r.id=e.current_revision_id "
        "ORDER BY r.content"))).scalars())


async def test_activation_copies_v1_rows_and_0104_drops_v1(execution_db):
    async with execution_db() as db:
        await db.execute(insert(UserFact).values(id=7, content="Old preference", source="manual",
                                                provenance={"source_kind": "manual"}, sensitive=False))
        await db.commit()
    await activate(execution_db)
    assert await is_active()
    async with execution_db() as db:
        assert await v2_contents(db) == ["Old preference"]
    await upgrade(execution_db)
    async with execution_db() as db:
        assert (await db.execute(text(f"SELECT name FROM sqlite_master WHERE name IN {V1_OBJECTS}"))).all() == []
        entry_id = await db.scalar(text("SELECT id FROM memory_entries"))
    async with repository() as repo:
        row = await repo.get(entry_id)
        await repo.revise(row.id, row.version, MemoryWrite(content="New preference",
                         scope=MemoryScope(kind="global")), MemoryActor(origin="user"))
    async with execution_db() as db:
        assert await v2_contents(db) == ["New preference"]


async def test_a_new_entry_is_erased_from_the_index_on_delete(execution_db):
    await activate(execution_db)
    await upgrade(execution_db)
    async with repository() as repo:
        row = await repo.create(MemoryWrite(content="Distinctive preference",
                                scope=MemoryScope(kind="global")), MemoryActor(origin="user"))
    async with execution_db() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM memory_entries_fts")) == 1
    async with repository() as repo:
        await repo.delete_entry(row["id"], 1, MemoryActor(origin="user"))
    async with execution_db() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM memory_entries_fts")) == 0


async def test_a_second_boot_brings_no_v1_back(execution_db):
    await activate(execution_db)
    await upgrade(execution_db)
    async with execution_db.kw["bind"].begin() as db:
        await db.run_sync(Base.metadata.create_all)
        await db.run_sync(activate_sync)
        await db.run_sync(drop_v1)
        assert (await db.execute(text(f"SELECT name FROM sqlite_master WHERE name IN {V1_OBJECTS}"))).all() == []


async def test_real_startup_activates_memory_before_seeders_or_background_work(execution_db, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from server import auth, config, main, token_bootstrap
    from server.registry import seeder
    from server.services import crypto_boot, native_locale

    class BeforeBackgroundWork(Exception):
        pass

    async def stop_after_database():
        raise BeforeBackgroundWork

    async def no_locale_work(_session):
        pass

    monkeypatch.setattr(main, "engine", execution_db.kw["bind"])
    monkeypatch.setattr(config, "settings", SimpleNamespace(db_path=tmp_path / "unused.db", spawns_dir=tmp_path / "spawns"))
    monkeypatch.setattr(token_bootstrap, "bootstrap_api_token", lambda _: None)
    monkeypatch.setattr(auth, "active_token", lambda: "synthetic-only")
    monkeypatch.setattr(main, "_validate_settings", lambda *a, **k: None)
    monkeypatch.setattr(main, "_log_data_location", lambda _: None)
    monkeypatch.setattr(crypto_boot, "resolve_and_adopt_salt", lambda _: None)
    monkeypatch.setattr(crypto_boot, "migrate_legacy_ciphertext", lambda _: None)
    monkeypatch.setattr(native_locale, "sync", no_locale_work)
    monkeypatch.setattr(seeder, "seed_registry", stop_after_database)
    async with execution_db() as db:
        await db.execute(insert(UserFact).values(id=700, content="Startup legacy preference", source="manual",
                                                sensitive=False, provenance={"source_kind": "manual"}))
        await db.commit()
    application = FastAPI()
    for _ in range(2):
        application.state.shutdown_complete = True
        with pytest.raises(BeforeBackgroundWork):
            async with main.lifespan(application):
                pytest.fail("must stop before background services")
        assert application.state.shutdown_complete is False
        assert await is_active()
        async with execution_db() as db:
            from server.services import memory_deletion_ledger
            assert (await memory_deletion_ledger.status(db))["status"] == "current"
            assert await v2_contents(db) == ["Startup legacy preference"]
            assert (await db.execute(text(f"SELECT name FROM sqlite_master WHERE name IN {V1_OBJECTS}"))).all() == []


async def test_activation_transaction_failure_retains_prepared_legacy_tables(execution_db):
    async with execution_db() as db:
        await db.execute(insert(UserFact).values(id=701, content="Rollback recovery preference", source="manual",
                                                sensitive=False, provenance={"source_kind": "manual"}))
        await db.commit()
    async with execution_db.kw["bind"].begin() as connection:
        await connection.run_sync(migrate_legacy_sync)
    with pytest.raises(RuntimeError, match="synthetic startup failure"):
        async with execution_db.kw["bind"].begin() as connection:
            await connection.run_sync(activate_sync)
            raise RuntimeError("synthetic startup failure")
    async with execution_db() as db:
        assert await db.scalar(text("SELECT phase FROM memory_store_state WHERE id=1")) == "prepared"
        assert await db.scalar(text("SELECT type FROM sqlite_master WHERE name='user_facts'")) == "table"
        assert await db.scalar(text("SELECT content FROM user_facts WHERE id=701")) == "Rollback recovery preference"
    await activate(execution_db)
    assert await is_active()
