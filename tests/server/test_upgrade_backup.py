import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import zipfile

import pytest
import sqlalchemy as sa

from server import profile_paths
from server.db.migrations import runner
from server.db.models import Setting
from server.services import backup, upgrade_backup
from tests.server.test_task_grants_end_with_their_task import _boot_until_the_seeders


@pytest.fixture
def old_database(tmp_path, monkeypatch):
    path = tmp_path / "arslan.db"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE schema_version(version TEXT PRIMARY KEY, applied_at TEXT);"
                         "INSERT INTO schema_version VALUES ('0006','old');"
                         "CREATE TABLE retained(value TEXT); INSERT INTO retained VALUES ('canary');")
    def migrate(conn):
        conn.execute(sa.text("CREATE TABLE added(value TEXT)"))
    monkeypatch.setattr(runner, "MIGRATIONS", [("0006", lambda conn: None), ("0007", migrate)])
    return path


def apply(path):
    engine = sa.create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as conn:
            return runner.apply_pending(conn)
    finally:
        engine.dispose()


def test_backup_before_migration_and_no_backup_when_current(old_database):
    assert apply(old_database) == ["0007"]
    archives = list((old_database.parent / "backups").glob("*.zip"))
    assert len(archives) == 1
    with zipfile.ZipFile(archives[0]) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name, entry in manifest["files"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == entry["sha256"]
        restored = old_database.parent / "snapshot.db"
        restored.write_bytes(archive.read("arslan.db"))
    with sqlite3.connect(restored) as db:
        assert db.execute("SELECT version FROM schema_version").fetchall() == [("0006",)]
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='added'").fetchall()
    assert apply(old_database) == []
    assert list((old_database.parent / "backups").glob("*.zip")) == archives


def test_backup_failure_prevents_migration_byte_for_byte(old_database, monkeypatch):
    before = old_database.read_bytes()
    def fail(*args, **kwargs):
        raise OSError("private path must not escape")
    monkeypatch.setattr(backup, "create", fail)
    with pytest.raises(RuntimeError, match="^database_upgrade_backup_failed$"):
        apply(old_database)
    assert old_database.read_bytes() == before
    with sqlite3.connect(old_database) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='added'").fetchall()


def test_low_disk_refuses_before_backup(old_database, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(upgrade_backup.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    monkeypatch.setattr(backup, "create", lambda *a, **k: pytest.fail("not enough disk"))
    before = old_database.read_bytes()
    with pytest.raises(RuntimeError, match="^database_upgrade_backup_failed$"):
        apply(old_database)
    assert old_database.read_bytes() == before


def test_retains_three_automatic_archives_not_manual(old_database):
    directory = old_database.parent / "backups"
    directory.mkdir()
    manual = directory / "manual.zip"
    manual.write_bytes(b"retain")
    for index in range(5):
        upgrade_backup.create(old_database, f"000{index}", "0007")
    assert len(list(directory.glob("upgrade-*.zip"))) == 3
    assert manual.read_bytes() == b"retain"


@pytest.mark.parametrize("noted, runs, named", [
    ("0.1.68", "0.1.69-beta.2", "0006-version-0.1.68-to-0.1.69-beta.2-schema-0007"),
    (None, "0.1.69", "0006-to-0.1.69-schema-0007"),                      # last run by a version that didn't note itself
    ("../0.1.68\n", "0.1 /69", "0006-version-..0.1.68-to-0.169-schema-0007"),
    ("", "é", "0006-to-unknown-schema-0007"),
], ids=["both", "from unknown", "made fit for a name", "nothing left of it"])
def test_the_archive_names_the_version_it_is_from_and_the_one_it_is_for(old_database, monkeypatch, noted, runs, named):
    if noted is not None:
        with sqlite3.connect(old_database) as db:
            db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
            db.execute("INSERT INTO settings VALUES (?, ?)", (upgrade_backup.VERSION_KEY, noted))
    monkeypatch.setenv("ARSLAN_APP_VERSION", runs)
    assert apply(old_database) == ["0007"]
    [archive] = (old_database.parent / "backups").iterdir()
    assert re.fullmatch(rf"upgrade-from-schema-{re.escape(named)}-\d{{8}}T\d{{12}}Z-[0-9a-f]{{8}}\.zip", archive.name), archive.name


@pytest.mark.parametrize("conf, settings, named", [
    ("[]", None, "0006-to-unknown-schema-0007"), ("{not json", None, "0006-to-unknown-schema-0007"),
    ('{"version": "0.1.69"}', "CREATE TABLE settings(key TEXT PRIMARY KEY, other TEXT)", "0006-to-0.1.69-dev-schema-0007"),
    ('{"version": "0.1.69"}', "CREATE TABLE settings(key TEXT PRIMARY KEY, value BLOB);"
                              "INSERT INTO settings VALUES ('last_app_version', x'FF00')", "0006-version-bxffx00-to-0.1.69-dev-schema-0007"),
], ids=["the app's file is a list", "it is no JSON", "settings without the column", "bytes for a version"])
def test_a_name_that_cannot_be_known_never_stops_the_backup_or_the_start(old_database, tmp_path, monkeypatch, conf, settings,
                                                                         named):
    monkeypatch.delenv("ARSLAN_APP_VERSION", raising=False)
    (tmp_path / "desktop/src-tauri").mkdir(parents=True)
    (tmp_path / "desktop/src-tauri/tauri.conf.json").write_text(conf)
    monkeypatch.setattr(upgrade_backup, "app_version", lambda: profile_paths.app_version(tmp_path))
    with sqlite3.connect(old_database) as db:
        db.executescript(settings or "")
    assert apply(old_database) == ["0007"]
    [archive] = (old_database.parent / "backups").iterdir()
    assert archive.name.startswith(f"upgrade-from-schema-{named}-"), archive.name


def test_archives_named_before_and_now_are_pruned_together_by_age(old_database):
    directory = old_database.parent / "backups"
    directory.mkdir()
    made = [directory / f"upgrade-from-schema-000{n}-to-0.1.40-schema-0007-2026010{n}T000000000000Z-0000000{n}.zip" for n in range(4)]
    for age, archive in zip((10, 20, 30, 40), made):
        archive.write_bytes(b"old")
        os.utime(archive, (1_700_000_000 - age, 1_700_000_000 - age))
    first = upgrade_backup.create(old_database, "0004", "0007", "0.1.68")
    assert set(directory.iterdir()) == {*made[:2], first}
    second = upgrade_backup.create(old_database, "0005", "0007")
    assert set(directory.iterdir()) == {made[0], first, second}


def test_the_archive_is_made_before_the_config_and_the_key_are_loaded(old_database):
    made = subprocess.run([sys.executable, "-c", "import pathlib, sys\nfrom server.services import upgrade_backup\n"
                           "print(upgrade_backup.create(pathlib.Path(sys.argv[1]), '0006', '0007', '0.1.68').name)\n"
                           "assert 'server.config' not in sys.modules", str(old_database)], capture_output=True, text=True)
    assert made.returncode == 0 and "0006-version-0.1.68-to-" in made.stdout, made.stderr


async def test_each_start_notes_its_version_for_the_next_upgrade(execution_db, tmp_path, monkeypatch):
    boot = _boot_until_the_seeders(monkeypatch, tmp_path, execution_db)

    async def noted():
        async with execution_db() as db:
            return getattr(await db.get(Setting, upgrade_backup.VERSION_KEY), "value", None)
    assert await noted() is None
    for version in ("0.1.69", "0.1.69", "0.1.70"):
        monkeypatch.setenv("ARSLAN_APP_VERSION", version)
        await boot()
        assert await noted() == version


async def test_a_version_that_cannot_be_noted_does_not_stop_the_start(execution_db, tmp_path, monkeypatch, caplog):
    async def locked(_session):
        raise RuntimeError("database is locked")
    boot = _boot_until_the_seeders(monkeypatch, tmp_path, execution_db)
    monkeypatch.setattr(upgrade_backup, "note_version", locked)
    await boot()
    assert "version was not noted" in caplog.text
