"""A changed address is tried with the saved key before it is saved, and a slow answer never vouches for a changed row."""
import asyncio
import logging

import pytest

from server import crypto
from server.services import provider_error_messages

KEY = "synthetic-key-0000"
OLD, NEW = "https://old.example/v1", "https://user:hidden@new.example/v1?token=hidden"
ROWS = "/api/v1/settings/provider-configs"


@pytest.fixture
def asked(monkeypatch):
    """Every request that would have left: (provider, model, address, key)."""
    seen = []

    async def chat(self, *args, **kwargs):
        seen.append((self.provider_name, self.model, self.base_url, self.api_key))
    monkeypatch.setattr("arslan.llm.adapter.LLMAdapter.chat", chat)
    return seen


async def _row(client, **changes):
    made = await client.post(ROWS, json={"label": "Fixture", "provider": "custom", "model": "saved", "base_url": OLD,
                                         "api_key": KEY, **changes})
    assert made.status_code == 200
    return made.json()["id"]


async def _saved(client, cid):
    return next(r for r in (await client.get(ROWS)).json() if r["id"] == cid)


async def test_the_saved_key_is_tried_at_the_new_address_and_nothing_is_saved(client, asked, caplog):
    cid = await _row(client)
    before = await _saved(client, cid)
    with caplog.at_level(logging.INFO):
        answer = await client.post(f"{ROWS}/{cid}/try", json={"base_url": f" {NEW} ", "model": "typed"})
    assert answer.json()["ok"] is True and "code" in answer.json()
    assert [(m, a, k) for _, m, a, k in asked] == [("typed", NEW, KEY)]
    assert await _saved(client, cid) == before and before["last_health"] is None
    assert "new.example" in caplog.text
    assert "hidden" not in caplog.text and KEY not in caplog.text


async def test_without_a_model_the_saved_one_is_asked(client, asked):
    cid = await _row(client)
    await client.post(f"{ROWS}/{cid}/try", json={"base_url": NEW})
    assert asked[0][1] == "saved"


async def test_the_body_names_no_other_provider_and_no_other_key(client, asked):
    cid = await _row(client, provider="anthropic", base_url="")
    await client.post(f"{ROWS}/{cid}/try", json={"base_url": NEW, "provider": "openai", "api_key": "other"})
    assert [(p, k) for p, _, _, k in asked] == [("anthropic", KEY)]


async def test_what_cannot_be_tried_sends_nothing(client, asked, monkeypatch):
    assert (await client.post(f"{ROWS}/99999/try", json={"base_url": NEW})).status_code == 404
    # A name Arslan doesn't know, without an address, would fall back on OpenAI's.
    unknown = await _row(client, provider="nobody-knows", base_url="")
    assert (await client.post(f"{ROWS}/{unknown}/try", json={"base_url": ""})).status_code == 422
    cid = await _row(client)
    assert (await client.post(f"{ROWS}/{cid}/try", json={"base_url": "  "})).status_code == 422
    assert (await client.post(f"{ROWS}/{cid}/try", json={"base_url": "https://" + "a" * 2050})).status_code == 422
    monkeypatch.setattr(crypto, "encrypt", lambda key: "stored under another secret")
    cid = await _row(client)
    assert (await _saved(client, cid))["key_status"] == "undecryptable"
    answer = (await client.post(f"{ROWS}/{cid}/try", json={"base_url": NEW})).json()
    assert (answer["ok"], answer["code"]) == (False, "key_unusable")
    assert answer["error"] == provider_error_messages.render("key_unreadable", "en")
    assert asked == []


@pytest.mark.parametrize("change", [
    {"base_url": "https://later.example/v1"}, {"model": "later"}, {"api_key": "synthetic-key-1111"}, None])
async def test_a_late_verdict_is_kept_only_for_the_row_it_was_about(client, monkeypatch, change):
    cid = await _row(client)
    sent, go = asyncio.Event(), asyncio.Event()

    async def chat(self, *args, **kwargs):
        sent.set()
        await go.wait()
    monkeypatch.setattr("arslan.llm.adapter.LLMAdapter.chat", chat)
    test = asyncio.create_task(client.post(f"{ROWS}/{cid}/test"))
    await sent.wait()
    if change:
        assert (await client.put(f"{ROWS}/{cid}", json=change)).status_code == 200
    go.set()
    assert (await test).json()["ok"] is True
    assert (await _saved(client, cid))["last_health"] == (None if change else "ok")


async def test_a_late_verdict_does_not_land_on_a_new_model_with_the_old_id(client, monkeypatch):
    await _row(client)      # the last one can't be deleted
    cid = await _row(client)
    sent, go = asyncio.Event(), asyncio.Event()

    async def chat(self, *args, **kwargs):
        sent.set()
        await go.wait()
    monkeypatch.setattr("arslan.llm.adapter.LLMAdapter.chat", chat)
    test = asyncio.create_task(client.post(f"{ROWS}/{cid}/test"))
    await sent.wait()
    await client.delete(f"{ROWS}/{cid}")
    assert await _row(client, model="another") == cid
    go.set()
    await test
    assert (await _saved(client, cid))["last_health"] is None


async def test_a_failed_write_does_not_quote_what_it_wrote(tmp_path):
    from sqlalchemy import text

    from server.db.session import build_engine
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path}/fixture.db")
    try:
        async with engine.connect() as db:
            with pytest.raises(Exception, match="no such table") as failed:
                await db.execute(text("insert into nowhere values (:address)"), {"address": NEW})
    finally:
        await engine.dispose()
    assert "hidden@" not in str(failed.value)


async def test_the_saved_models_list_does_not_quote_the_key(client, monkeypatch):
    cid = await _row(client)

    async def refused(*args, **kwargs):
        raise RuntimeError(f"Illegal header value b'Bearer {KEY}'")
    monkeypatch.setattr("server.services.model_catalog.fetch_models", refused)
    answer = (await client.get(f"{ROWS}/{cid}/models?refresh=true")).json()
    assert answer["error"] and KEY not in answer["error"]
