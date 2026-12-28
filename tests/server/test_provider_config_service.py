import pytest
from server.db import session as db_session
from server.db.models import Base
from server.services import provider_config_service as svc


@pytest.fixture
async def db(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    eng = create_async_engine("sqlite+aiosqlite://")
    async with eng.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", async_sessionmaker(eng, expire_on_commit=False))
    async with db_session.AsyncSessionLocal() as s:
        yield s
    await eng.dispose()


async def test_add_lists_masked_and_first_is_primary(db):
    await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                         base_url="", api_key="sk-aaaa1111bbbb")
    rows = await svc.list_configs(db)
    assert len(rows) == 1
    assert rows[0]["is_primary"] is True
    assert rows[0]["api_key"].endswith("bbbb") and "..." in rows[0]["api_key"]


async def test_key_status_distinguishes_set_unset_undecryptable(db):
    # Honest key state: a real key -> 'set'; an empty key -> 'unset'; a STORED-but-undecryptable
    # ciphertext (encrypted under a now-changed ARSLAN_SECRET_KEY) -> 'undecryptable'. The UI needs
    # this to show a truthful reason instead of a misleading "requires API key".
    from server.db.models import ProviderConfig
    await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                         base_url="", api_key="sk-aaaa1111bbbb")           # decryptable
    await svc.add_config(db, label="B", provider="qwen", model="qwen-max",
                         base_url="", api_key="")                          # no key
    db.add(ProviderConfig(label="C", provider="deepseek", model="deepseek-chat",
                          api_key="gAAAAAB-not-valid-under-this-secret", is_primary=False))  # secret changed
    await db.commit()
    rows = {r["label"]: r for r in await svc.list_configs(db)}
    assert rows["A"]["key_status"] == "set"
    assert rows["B"]["key_status"] == "unset"
    assert rows["C"]["key_status"] == "undecryptable"
    assert rows["C"]["api_key"] == ""    # still masks to empty (unchanged display behavior)


async def test_count_undecryptable_keys(db):
    from server.db.models import ProviderConfig
    await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                         base_url="", api_key="sk-aaaa1111bbbb")           # decryptable
    db.add(ProviderConfig(label="C", provider="deepseek", model="m", api_key="garbage-cipher"))
    db.add(ProviderConfig(label="D", provider="qwen", model="m2", api_key="also-garbage"))
    await db.commit()
    assert await svc.count_undecryptable_keys(db) == 2


async def test_set_primary_is_exclusive(db):
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="", api_key="sk-aaaa1111bbbb")
    b = await svc.add_config(db, label="B", provider="qwen", model="qwen-max",
                             base_url="", api_key="sk-bbbb2222cccc")
    await svc.set_primary(db, b["id"])
    rows = {r["id"]: r["is_primary"] for r in await svc.list_configs(db)}
    assert rows[b["id"]] is True and rows[a["id"]] is False


async def test_update_skips_masked_key_echo(db):
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="", api_key="sk-aaaa1111bbbb")
    masked = (await svc.list_configs(db))[0]["api_key"]
    await svc.update_config(db, a["id"], label="A2", api_key=masked)
    assert await svc.get_decrypted_key(db, a["id"]) == "sk-aaaa1111bbbb"


@pytest.mark.parametrize("sent", ["sk-...WXYZ", " sk-...WXYZ\n", "***"])
async def test_a_masked_key_that_is_not_the_rows_own_changes_nothing(db, sent):
    """Copied from a provider's own list. Skipped in silence, the old key would stand beside the address sent with it."""
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="https://old.example/v1", api_key="sk-aaaa1111bbbb")
    before = (await svc.list_configs(db))[0]
    with pytest.raises(ValueError):
        await svc.update_config(db, a["id"], label="B", model="other", base_url="https://new.example/v1", api_key=sent)
    db.expire_all()
    assert (await svc.list_configs(db))[0] == before
    assert await svc.get_decrypted_key(db, a["id"]) == "sk-aaaa1111bbbb"


async def test_a_masked_key_is_refused_for_a_row_without_a_key_and_for_a_new_model(db):
    a = await svc.add_config(db, label="A", provider="ollama", model="llama3.3", base_url="", api_key="")
    with pytest.raises(ValueError):
        await svc.update_config(db, a["id"], api_key="sk-...WXYZ")
    with pytest.raises(ValueError):
        await svc.add_config(db, label="B", provider="deepseek", model="deepseek-chat", base_url="", api_key="sk-...WXYZ")
    assert [r["key_status"] for r in await svc.list_configs(db)] == ["unset"]


async def test_a_key_that_can_no_longer_be_read_stays_as_it_is(db):
    """Encrypted under another secret. The page is given no mask for it, sends that back, and saves the rest; a mask from
    anywhere else is not a new key, and changes nothing."""
    from server.db.models import ProviderConfig
    row = ProviderConfig(label="C", provider="deepseek", model="m", api_key="gAAAAAB-not-valid-under-this-secret", is_primary=True)
    db.add(row)
    await db.commit()
    shown = (await svc.list_configs(db))[0]
    after = await svc.update_config(db, row.id, label="D", model="other", api_key=shown["api_key"])
    assert (after["label"], after["model"], after["key_status"]) == ("D", "other", "undecryptable")
    for mask in ("sk-...WXYZ", "***"):
        with pytest.raises(ValueError):
            await svc.update_config(db, row.id, model="third", api_key=mask)
    await db.refresh(row)
    assert (row.model, row.api_key) == ("other", "gAAAAAB-not-valid-under-this-secret")


@pytest.mark.parametrize("sent", [" {masked}", "{masked} ", "   ", "\t\n"])
async def test_update_strips_before_it_decides_the_key_changed(db, sent):
    """A masked value with stray space must not store the mask, and a blank one must not wipe the key."""
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="", api_key="sk-aaaa1111bbbb")
    masked = (await svc.list_configs(db))[0]["api_key"]
    await svc.update_config(db, a["id"], api_key=sent.format(masked=masked))
    assert await svc.get_decrypted_key(db, a["id"]) == "sk-aaaa1111bbbb"


async def test_update_stores_a_new_key_without_its_stray_space(db):
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="", api_key="sk-aaaa1111bbbb")
    await svc.update_config(db, a["id"], api_key="  sk-new-key-22223333\n")
    assert await svc.get_decrypted_key(db, a["id"]) == "sk-new-key-22223333"


async def test_delete_primary_promotes_survivor(db):
    a = await svc.add_config(db, label="A", provider="deepseek", model="deepseek-chat",
                             base_url="", api_key="sk-aaaa1111bbbb")
    b = await svc.add_config(db, label="B", provider="qwen", model="qwen-max",
                             base_url="", api_key="sk-bbbb2222cccc")
    await svc.delete_config(db, a["id"])           # a was primary
    rows = await svc.list_configs(db)
    assert len(rows) == 1 and rows[0]["id"] == b["id"] and rows[0]["is_primary"] is True
