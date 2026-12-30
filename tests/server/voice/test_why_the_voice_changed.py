"""A call that had to change from Google's voice to the Mac's says why, and Settings shows it afterwards (section 5 of the
spec): the word for it is of the last call only, and there is nothing of what was said in it."""
import asyncio

import httpx
import pytest
from sqlalchemy import select

from server.api import voice as routes
from server.db.models import Setting
from server.services import runtime_messages
from server.services.voice import call as calls
from server.services.voice import google
from tests.server.voice.test_voice_call import CHAT, Phone, at_google, choose, hung_up, own_secret, phone  # noqa: F401


async def shown(wdb) -> str | None:
    async with wdb() as db:
        return (await routes.options(db))["changed"]


async def talk(wdb, call_id: str) -> calls.Call:
    """A call with one sentence in it, over."""
    other = Phone(await calls.begin(CHAT, call_id, "zh-CN"))
    other.turn()
    other.text("一。")
    other.frame("stream_end")
    await other.got()
    await hung_up(other.call)
    await asyncio.sleep(0.1)                                         # what a call leaves is written after it
    return other.call


@pytest.mark.parametrize(("reply", "why"), [(httpx.Response(429), "limit"), (httpx.Response(500), "failed"),
                                           (httpx.ReadTimeout(""), "failed")])
async def test_settings_show_why_the_last_call_changed_its_voice(phone, wdb, at_google, reply, why):  # noqa: F811
    def answer(_request):
        if isinstance(reply, Exception):
            raise reply
        return reply
    await choose(wdb)
    await hung_up(phone.call)
    assert await shown(wdb) is None
    at_google.answer = answer
    await talk(wdb, "call-2")
    assert await shown(wdb) == why
    async with wdb() as db:
        assert "一" not in str([(row.key, row.value) for row in (await db.scalars(select(Setting))).all()])


async def test_it_is_gone_once_a_later_call_kept_its_voice(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    await hung_up(phone.call)
    whole = at_google.answer
    at_google.answer = lambda _request: httpx.Response(429)
    await talk(wdb, "call-2")
    assert await shown(wdb) == "limit"
    at_google.answer = whole
    await talk(wdb, "call-3")
    assert await shown(wdb) is None


async def test_a_voice_that_failed_but_was_never_followed_by_the_macs_is_no_change(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    await hung_up(phone.call)
    call = await calls.begin(CHAT, "call-2", "zh-CN")
    call.failed, call.notice = True, "google_limit"                  # he hung up before the next sentence
    await hung_up(call)
    await asyncio.sleep(0.1)
    assert await shown(wdb) is None


async def test_a_change_from_another_voice_is_not_put_down_to_google(phone, wdb):  # noqa: F811
    phone.call.changed, phone.call.notice = True, "server_failed"
    await hung_up(phone.call)
    await asyncio.sleep(0.1)
    assert await shown(wdb) is None


async def test_a_database_that_refuses_costs_only_the_line(phone, monkeypatch, caplog):  # noqa: F811
    def refuse():
        raise RuntimeError("the text of the fault")
    monkeypatch.setattr(google.db_session, "AsyncSessionLocal", refuse)
    await google.note_change("limit")
    assert "RuntimeError" in caplog.text and "the text of the fault" not in caplog.text


@pytest.mark.parametrize("lang", ["en", "zh", "ja", "es", "de", "fr"])
def test_the_line_names_google_and_the_mac_in_every_language(lang):
    said = runtime_messages.render("voice_limit", lang)
    assert "Google" in said and said != runtime_messages.render("voice_changed", lang)
    assert (said == runtime_messages.render("voice_limit", "en")) == (lang == "en")
