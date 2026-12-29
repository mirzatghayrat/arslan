"""Google's voice speaks only with the key he picked for it (docs/specs/2026-12-23-voice.md, section 3): a key that is
deleted, or no longer goes to Google, or comes back from a backup, takes the choice with it."""
import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import create_engine, insert

from server.db.models import Base, ProviderConfig, Setting
from server.services import backup, provider_config_service, settings_service
from server.services.voice import google

GEMINI = {"provider": "gemini", "model": "m", "base_url": "", "api_key": "test-key"}


@pytest.fixture(autouse=True)
def own_secret(monkeypatch):
    monkeypatch.setenv("ARSLAN_ALLOW_INSECURE_SECRETS", "1")


@pytest.fixture
async def db(wdb):
    async with wdb() as session:
        await provider_config_service.add_config(session, label="Other", **{**GEMINI, "provider": "deepseek"})
        yield session


async def pick(db) -> int:
    row = await provider_config_service.add_config(db, label="Mine", **GEMINI)
    await settings_service.update_settings(db, {"voice_google_config_id": str(row["id"])})
    assert await google.chosen()
    return row["id"]


async def test_a_new_key_with_the_number_of_the_deleted_one_is_not_used(db):
    old = await pick(db)
    assert await provider_config_service.delete_config(db, old)
    assert await settings_service.voice_google_config_id(db) is None
    assert (await provider_config_service.add_config(db, label="New", **GEMINI))["id"] == old       # SQLite gives it again
    assert await google.chosen() is None


async def test_deleting_another_key_or_changing_this_one_at_google_keeps_the_choice(db):
    mine = await pick(db)
    assert await provider_config_service.delete_config(db, 1)
    for change in ({"label": "Renamed"}, {"model": "other"}, {"api_key": "new-key"}):
        await provider_config_service.update_config(db, mine, **change)
    assert (await google.chosen()).key == "new-key"


@pytest.mark.parametrize("away,back", [({"base_url": "https://proxy.example/v1beta"}, {"base_url": ""}),
                                       ({"provider": "openai"}, {"provider": "gemini"})])
async def test_a_key_that_went_elsewhere_and_came_back_is_not_used_unasked(db, away, back):
    mine = await pick(db)
    await provider_config_service.update_config(db, mine, **away)
    assert await google.chosen() is None
    await provider_config_service.update_config(db, mine, **back)
    assert await google.chosen() is None


async def test_a_choice_whose_key_is_long_gone_is_not_passed_to_the_next_one(db):
    await settings_service.update_settings(db, {"voice_google_config_id": "2"})
    assert (await provider_config_service.add_config(db, label="New", **GEMINI))["id"] == 2
    assert await google.chosen() is None


def test_a_restored_backup_does_not_bring_the_choice_back(tmp_path):
    source, archive, target = tmp_path / "source", tmp_path / "backup.zip", tmp_path / "target"
    source.mkdir()
    engine = create_engine(f"sqlite:///{source / 'arslan.db'}")
    with engine.begin() as connection:
        Base.metadata.create_all(connection)
        connection.execute(insert(ProviderConfig).values(id=1, label="Mine", provider="gemini", model="m", api_key="x"))
        connection.execute(insert(Setting), [{"key": "voice_google_config_id", "value": "1"},
                                             {"key": "voice_google_voice", "value": "Puck"}])
    engine.dispose()
    backup.create(source, archive)
    backup.restore(archive, target)

    def kept(folder):
        with closing(sqlite3.connect(folder / "arslan.db")) as connection:
            return dict(connection.execute("SELECT key,value FROM settings WHERE key LIKE 'voice_google%'"))
    assert kept(source) == {"voice_google_config_id": "1", "voice_google_voice": "Puck"}
    assert kept(target) == {"voice_google_voice": "Puck"}
