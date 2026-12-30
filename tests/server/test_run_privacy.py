async def test_restore_privacy_migration_is_idempotent_for_old_archives():
    from sqlalchemy import create_engine
    from server.db.migrations.versions._0050_run_privacy import upgrade_sync
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.exec_driver_sql("CREATE TABLE runs (id INTEGER PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO runs VALUES (1),(2)")
        db.exec_driver_sql("CREATE TABLE memory_restore_sources(source_kind TEXT,source_id TEXT)")
        db.exec_driver_sql("INSERT INTO memory_restore_sources VALUES ('run_id','1')")
        upgrade_sync(db)
        upgrade_sync(db)
        assert db.exec_driver_sql("SELECT no_learning FROM runs ORDER BY id").scalars().all() == [1, 0]
    engine.dispose()
