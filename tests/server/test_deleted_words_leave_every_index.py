"""The search indexes over memories, notes and documents: what is deleted or changed there leaves the database's files at
once. (The one over conversations is merged by the minute instead: test_erase_every_text.py.)"""
import sqlite3

import pytest
from sqlalchemy import text

from server.db import session as db_session
from server.services import storage_boot

GONE = ("zqalpha", "wxbravo", "kjcharlie")
API = "/api/v1"
ON = "SELECT v FROM {}_config WHERE k = 'secure-delete'"


@pytest.fixture
async def booted(client, tmp_path):
    await storage_boot.initialize(client.db_maker.kw["bind"])
    return client


def _left(folder) -> list[str]:
    files = [path.read_bytes() for path in folder.rglob("*") if path.is_file() and ".db" in path.name]
    assert files
    # a word stands in an index without the letters it shares with the one before it: its end is enough
    return [word for word in GONE if any(word[2:].encode() in data for data in files)]


async def _wal_into_the_file(client):
    async with client.db_maker() as db:
        await db_session.drop_old_pages(db)


async def _tables(client) -> list[str]:
    async with client.db_maker() as db:
        return list((await db.execute(text("SELECT name FROM sqlite_master WHERE sql LIKE 'CREATE VIRTUAL TABLE%fts5%'"))).scalars())


async def _memory(client, words):
    made = await client.post(f"{API}/memory/entries", json={"content": words, "kind": "preference", "scope": {"kind": "global"}})
    assert made.status_code == 201, made.text
    entry = made.json()

    async def delete():
        gone = await client.delete(f"{API}/memory/entries/{entry['id']}", params={"expected_version": entry["version"]})
        assert gone.status_code == 200, gone.text
    return delete


async def _note(client, words):
    made = await client.post(f"{API}/brain/notes", json={"title": "A note", "content": words})
    assert made.status_code == 200, made.text

    async def delete():
        assert (await client.delete(f"{API}/brain/notes/{made.json()['id']}")).status_code == 200
    return delete


async def _document(client, words):
    async with client.db_maker() as db:
        await db.execute(text("INSERT INTO collections (id, name) VALUES (7, 'Papers')"))
        await db.execute(text("INSERT INTO knowledge_chunks (id, collection_id, source, chunk_index, text) VALUES (70, 7, 'a.txt', 0, :t)"), {"t": words})
        await db.execute(text("INSERT INTO knowledge_chunks_fts (rowid, text) VALUES (70, :t)"), {"t": words})
        await db.commit()

    async def delete():
        assert (await client.delete(f"{API}/collections/7")).status_code == 200
    return delete


@pytest.mark.parametrize("make", [_memory, _note, _document])
async def test_what_is_deleted_leaves_the_files_at_once(booted, tmp_path, make):
    delete = await make(booted, "Remember " + " ".join(GONE))
    await _wal_into_the_file(booted)
    assert _left(tmp_path) == list(GONE)
    await delete()
    await _wal_into_the_file(booted)
    assert _left(tmp_path) == []


async def test_what_an_earlier_version_left_goes_at_the_next_start(client, tmp_path):
    engine = client.db_maker.kw["bind"]
    await storage_boot.initialize(engine)
    tables = [name for name in await _tables(client) if name != "arslan_messages_fts"]
    assert {"memory_entries_fts", "notes_fts", "knowledge_chunks_fts"} <= set(tables)
    async with client.db_maker() as db:
        for name in tables:
            column = "content" if name == "memory_entries_fts" else "text"
            await db.execute(text(f"INSERT INTO {name}({name}, rank) VALUES ('secure-delete', 0)"))
            await db.execute(text(f"INSERT INTO {name}(rowid, {column}) VALUES (900, 'the garden')"))
            await db.execute(text(f"INSERT INTO {name}(rowid, {column}) VALUES (901, :t)"), {"t": " ".join(GONE)})
            await db.commit()
            await db.execute(text(f"DELETE FROM {name} WHERE rowid = 901"))
            await db.commit()
    await _wal_into_the_file(client)
    assert _left(tmp_path) != []
    await storage_boot.initialize(engine)
    await _wal_into_the_file(client)
    assert _left(tmp_path) == []
    async with client.db_maker() as db:
        for name in tables:
            assert (await db.execute(text(f"SELECT rowid FROM {name} WHERE {name} MATCH 'garden'"))).scalars().all() == [900]
            assert await db.scalar(text(ON.format(name))) == 1


async def test_the_index_over_conversations_stays_as_it_is(booted):
    """Its deletes would take 10 to 40 ms each; it is merged by the minute."""
    async with booted.db_maker() as db:
        if "arslan_messages_fts" in await _tables(booted):
            assert await db.scalar(text(ON.format("arslan_messages_fts"))) in (None, 0)


async def test_an_sqlite_that_does_not_know_the_setting_still_starts_and_clears_at_each_start(client, tmp_path, monkeypatch):
    """A run from source can have one (Debian 12: 3.40); there the setting is an error, and it would stop the start."""
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 41, 2))
    engine = client.db_maker.kw["bind"]
    await storage_boot.initialize(engine)
    delete = await _note(client, "Remember " + " ".join(GONE))
    await delete()
    async with client.db_maker() as db:
        assert await db.scalar(text(ON.format("notes_fts"))) is None
    await storage_boot.initialize(engine)
    await _wal_into_the_file(client)
    assert _left(tmp_path) == []


async def test_a_table_beside_an_index_does_not_stop_the_start(booted):
    async with booted.db_maker() as db:
        await db.execute(text("CREATE VIRTUAL TABLE notes_words USING fts5vocab(notes_fts, row)"))
        await db.commit()
    await storage_boot.initialize(booted.db_maker.kw["bind"])
