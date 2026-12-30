"""Shared transactional local boot; no seeders, workers or provider calls."""
import sqlite3

from sqlalchemy import text


async def initialize(engine):
    from server.db.models import Base
    from server.db.migrations import runner
    from server.services import crypto_boot
    from server.services.memory_activation import activate_sync

    async with engine.begin() as connection:
        await connection.run_sync(runner.assert_supported_schema)
        await connection.run_sync(runner.prepare_upgrade_backup)
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(runner.apply_pending)
        # Salt adoption precedes decryption; verified legacy writes and memory
        # activation share this transaction, before any background/request work.
        await connection.run_sync(crypto_boot.resolve_and_adopt_salt)
        await connection.run_sync(crypto_boot.migrate_legacy_ciphertext)
        await connection.run_sync(activate_sync)
        await connection.run_sync(_deletes_take_the_words)


def _deletes_take_the_words(connection) -> None:
    """The search indexes over memories, notes and documents: a delete takes the words out at once, where SQLite would
    only note that they are gone and keep them until it merges the index, maybe never. Set once per index, together with
    one merge for what earlier deletes left. An SQLite before 3.42 doesn't know the setting (a run from source can have
    one; the app ships a newer one): there the merge at each start is what clears them. Not the index over conversations:
    there each delete would take 10 to 40 ms, so the minute's pass merges it (`run_redact.messages_go`)."""
    known = sqlite3.sqlite_version_info >= (3, 42)
    for name in connection.execute(text("SELECT name FROM sqlite_master WHERE sql LIKE 'CREATE VIRTUAL TABLE%fts5%' "
                                        "AND name || '_config' IN (SELECT name FROM sqlite_master)")).scalars().all():
        if name == "arslan_messages_fts" or connection.execute(
                text(f"SELECT v FROM {name}_config WHERE k = 'secure-delete'")).scalar():
            continue
        if known:
            connection.exec_driver_sql(f"INSERT INTO {name}({name}, rank) VALUES ('secure-delete', 1)")
        connection.exec_driver_sql(f"INSERT INTO {name}({name}) VALUES ('optimize')")
