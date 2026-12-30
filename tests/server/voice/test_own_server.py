"""A speech server of the owner's own: a real one on this machine, and what it may and may not do."""
import asyncio
import base64
import json
import logging
import os
import shutil
import socket
import struct
import tempfile
import types
from pathlib import Path

import pytest

from server.services import settings_service
from server.services.voice import asked, kokoro, own_server
from server.services.voice import call as calls
from tests.server.voice.test_a_call_with_its_own_voice import kept
from tests.server.voice.test_voice_call import CHAT, Phone, at_google, choose, hung_up, label, own_secret  # noqa: F401

NAME = "Made Up"
SOUND = bytes(range(250)) * 40                                      # 10,000 bytes: about a fifth of a second


def fmt(tag=1, channels=1, rate=24000, bits=16) -> bytes:
    return b"fmt " + struct.pack("<IHHIIHH", 16, tag, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)


def wav(sound=SOUND, *, form=None, says=None, before=b"", behind=b"") -> bytes:
    says = len(sound) if says is None else says
    return b"RIFF" + struct.pack("<I", 0) + b"WAVE" + before + (fmt() if form is None else form) + b"data" + struct.pack("<I", says) + sound + behind


def reply(body: bytes, status="200 OK", more="") -> bytes:
    return f"HTTP/1.1 {status}\r\ncontent-length: {len(body)}\r\n{more}\r\n".encode() + body


@pytest.fixture
async def his(monkeypatch):
    """`came`: every request, as (path, headers, body). `does`: what is done with each, the last one for all that follow:
    bytes are sent and the connection closed; a function does it itself. `asked`: how often its name was, and `says` is
    what it answers. Its socket is in a short folder of its own: a path of more than about 100 bytes has none."""
    class His:
        asked, at_once, most = 0, 0, 0

        async def stops(self):
            self.server.close()
            await asyncio.sleep(0)
    his = His()
    his.came, his.does, his.says = [], [reply(wav())], reply(json.dumps({"name": NAME}).encode())
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="v")))
    his.folder = base / "speech"
    his.folder.mkdir(mode=0o700)

    async def serve(reader, writer):
        his.at_once += 1
        his.most = max(his.most, his.at_once)
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            if head.startswith("GET /v1/audio/voices "):
                his.asked += 1
                does = his.says
            else:
                headers = {k.lower(): v for k, v in (x.split(": ", 1) for x in head.split("\r\n")[1:] if x)}
                his.came.append((head.split()[1], headers, json.loads(await reader.readexactly(int(headers["content-length"])))))
                does = his.does.pop(0) if len(his.does) > 1 else his.does[0]
            if callable(does):
                await does(writer)
            else:
                writer.write(does)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            his.at_once -= 1
            writer.close()
    his.server = await asyncio.start_unix_server(serve, str(his.folder / "s"))
    monkeypatch.setattr(own_server, "config", types.SimpleNamespace(data_dir=lambda: base))
    monkeypatch.setattr(own_server, "_approved", "")
    monkeypatch.setattr(own_server, "ignored", 0)
    own_server.use(NAME)
    yield his
    his.server.close()
    shutil.rmtree(base)


async def all_of(phone, many=99) -> list:
    """Until the text has ended, or `many` came. `Phone.got` looks for a third of a second; a slow machine takes longer."""
    out = await phone.got()
    for _ in range(100):
        if len(out) >= many or out and out[-1][0] == "end":
            break
        out += await phone.got()
    return out


async def talk(lang="zh-CN") -> Phone:
    return Phone(await calls.begin(CHAT, "call-1", lang))


async def said(text="一。") -> bytes:
    return b"".join([base64.b64decode(x) async for x in own_server.speak(text)])


async def numbers(phone, wdb) -> dict:
    await hung_up(phone.call)
    found = await kept(wdb)
    return {k for k in ("server_retried", "server_slow", "server_refused", "server_fell", "voice_changed") if f"'{k}': 1" in found}


# ── what is asked, and what a call does with it ──────────────────────────────

async def test_it_gets_the_sentence_and_nothing_else(his, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert await said("好的。") == SOUND
    (path, headers, body), = his.came
    assert path == "/v1/audio/speech"
    assert body == {"model": "default", "voice": "default", "input": "好的。", "response_format": "wav"}
    assert set(headers) == {"host", "accept", "accept-encoding", "connection", "user-agent", "content-length", "content-type"}


@pytest.mark.parametrize("lang", ["zh-CN", "en-US", "ja-JP"])
async def test_it_is_the_voice_of_the_whole_call_in_every_language(wdb, his, at_google, monkeypatch, lang):  # noqa: F811
    monkeypatch.setattr(kokoro, "usable", lambda _lang: True)
    phone = await talk(lang)
    assert phone.call.mouth is None
    for run in (1, 2):
        phone.turn(run)
        phone.step(run)
        phone.text("One. ")
        phone.frame("stream_end")
        assert await all_of(phone) == [(run, 1, "♪"), ("end", run)]
    assert [body["input"] for _, _, body in his.came] == ["One."] * 2 and not at_google.asked and not at_google.opened
    assert await numbers(phone, wdb) == set()


async def test_while_he_has_picked_google_it_is_not_asked(wdb, his, at_google):  # noqa: F811
    await choose(wdb)
    phone = await talk()
    assert phone.call.asked.name == "google" and his.asked == 0
    await hung_up(phone.call)


async def test_it_makes_one_sentence_at_a_time_and_what_one_waits_is_not_its_own_time(wdb, his, monkeypatch):
    loop, later = asyncio.get_running_loop(), 0
    real = loop.time
    monkeypatch.setattr(loop, "time", lambda: real() + later)        # the test moves the clock; no real time is waited
    monkeypatch.setattr(calls, "_SILENT_S", 100)
    monkeypatch.setattr(own_server, "_TIMEOUT", None)

    async def takes_a_while(writer):                                 # two of them take longer than one may
        nonlocal later
        later += 60
        writer.write(reply(wav()))
        await writer.drain()
    his.does = [takes_a_while]
    phone = await talk()
    phone.turn()
    phone.text("一。二。三。四。")
    phone.frame("stream_end")
    assert await all_of(phone) == [(1, 1, "♪"), (1, 2, "♪"), (1, 3, "♪"), (1, 4, "♪"), ("end", 1)]
    assert his.most == 1 and [body["input"] for _, _, body in his.came] == ["一。", "二。", "三。", "四。"]
    await hung_up(phone.call)


async def test_a_sentence_he_stops_is_no_longer_asked_for_and_the_next_one_is_not_held_up(wdb, his):
    gone = asyncio.Event()

    async def never(writer):
        try:
            while not writer.is_closing():
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await writer.drain()
                await asyncio.sleep(0.02)
        finally:
            gone.set()
    his.does = [never, reply(wav())]
    phone = await talk()
    phone.turn(1)
    phone.text("一。")
    while not his.came:
        await asyncio.sleep(0.01)
    phone.stopped(1, 0, 1)
    phone.turn(2)
    phone.text("二。")
    phone.frame("stream_end", run_id=2)
    await asyncio.wait_for(gone.wait(), 30)
    assert (2, 1, "♪") in await all_of(phone) and not phone.call.failed
    await hung_up(phone.call)


# ── how it fails ─────────────────────────────────────────────────────────────

async def closes(writer):
    writer.transport.abort()


async def breaks_off(writer):
    writer.write(b"HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n%x\r\n" % len(wav()) + wav())
    await writer.drain()
    await asyncio.sleep(0.05)


async def is_silent(writer):
    await asyncio.sleep(600)                                         # it ends with the test


async def is_silent_after_its_head(writer):
    writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 9000\r\n\r\n")
    await asyncio.sleep(600)


async def sends_a_head_without_end(writer):
    writer.write(b"HTTP/1.1 200 OK\r\n\r\nRIFF0000WAVE")
    while True:
        writer.write(b"junk\x08\0\0\0--------" * 100)
        await writer.drain()
        await asyncio.sleep(0)


async def sends_sound_without_end(writer):
    writer.write(b"HTTP/1.1 200 OK\r\n\r\n" + wav(b"", says=0xFFFFFFFF))
    while True:
        writer.write(b"\0" * 48000)
        await writer.drain()


ELSEWHERE = "location: http://localhost/other\r\n"
FAULTS = [
    ("closes twice", [closes, closes], "fell", 2), ("breaks off", [breaks_off], "fell", 1),
    ("silent", [is_silent], "slow", 1), ("silent after its head", [is_silent_after_its_head], "slow", 1),
    ("a head without end", [sends_a_head_without_end], "refused", 1), ("sound without end", [sends_sound_without_end], "refused", 1),
    ("sound with a refusal", [reply(wav(), "500 Broken")], "refused", 1), ("busy", [reply(b"", "429 Too Many")], "refused", 1), ("sends him elsewhere", [ELSEWHERE], "refused", 1),
    ("it ends before the length it stated", [reply(wav(says=len(SOUND) + 2))], "refused", 1),
    ("no sound", [reply(wav(b""))], "refused", 1), ("nothing", [reply(b"")], "refused", 1), ("not a WAV", [reply(b"ID3" + b"\0" * 9000)], "refused", 1),
    ("packed", [reply(b"\x1f\x8b" + b"\0" * 9000, more="content-encoding: gzip\r\n")], "refused", 1),
]


@pytest.mark.parametrize(("does", "how", "times"), [x[1:] for x in FAULTS], ids=[x[0] for x in FAULTS])
async def test_after_a_failure_the_macs_voice_says_so_and_the_rest(wdb, his, monkeypatch, does, how, times):
    monkeypatch.setattr(calls, "_SILENT_S", 0.5 if how == "slow" else 60)       # only what is silent meets the limit, however slow the machine
    monkeypatch.setattr(own_server, "_TIMEOUT", None)
    his.does = [reply(b"", "307 Temporary Redirect", ELSEWHERE) if x is ELSEWHERE else x for x in does]
    phone = await talk()
    phone.turn()
    phone.text("一。二。")
    phone.frame("stream_end")
    got = [x for x in await all_of(phone) if x[-1] != "♪"]
    assert [x[-1] for x in got] == [label("voice_changed"), "一。", "二。", 1]
    assert len(his.came) == times and phone.call.notice == "server_failed"
    his.does = [reply(wav())]
    phone.turn(2)
    phone.text("三。")
    phone.frame("stream_end")
    assert [x[-1] for x in await all_of(phone)] == ["三。", 2] and len(his.came) == times       # it is not asked again
    assert await numbers(phone, wdb) == {f"server_{how}", "voice_changed"}


async def test_one_that_goes_down_in_a_call_is_noticed_at_once(wdb, his, monkeypatch):
    monkeypatch.setattr(calls, "_SILENT_S", 600)                     # noticed by the refusal: no limit is waited for
    phone = await talk()
    await his.stops()
    phone.call.app_line("voice_hello")
    assert [x[-1] for x in await all_of(phone)] == [label("voice_changed"), label("voice_hello"), 1]
    assert await numbers(phone, wdb) == {"server_fell", "voice_changed"}


async def test_a_connection_dropped_before_the_answer_is_tried_once_more(wdb, his):
    his.does = [closes, reply(wav())]
    phone = await talk()
    phone.turn()
    phone.text("一。")
    phone.frame("stream_end")
    assert await all_of(phone) == [(1, 1, "♪"), ("end", 1)] and len(his.came) == 2
    assert his.came[0] == his.came[1] and await numbers(phone, wdb) == {"server_retried"}


@pytest.mark.parametrize("now", ["", "Another"])
async def test_taken_back_during_a_call_nothing_more_goes_there(wdb, his, now):
    phone = await talk()
    phone.turn()
    phone.text("一。")
    assert await all_of(phone, 1) == [(1, 1, "♪")]
    own_server.use(now)
    phone.text("二。")
    phone.frame("stream_end")
    assert await all_of(phone) == [(1, 2, "二。"), ("end", 1)] and len(his.came) == 1
    assert not phone.call.notice and await numbers(phone, wdb) == set()                       # he knows, and it is no fault


async def test_turned_off_while_sentences_wait_for_their_turn_the_macs_voice_says_them(wdb, his):
    turned_off = asyncio.Event()

    async def takes_a_while(writer):
        await turned_off.wait()
        writer.write(reply(wav()))
        await writer.drain()
    his.does = [takes_a_while]
    phone = await talk()
    phone.turn()
    phone.text("一。二。三。")
    phone.frame("stream_end")
    while not his.came:
        await asyncio.sleep(0.01)
    own_server.use("")
    turned_off.set()
    assert await all_of(phone) == [(1, 1, "♪"), (1, 2, "二。"), (1, 3, "三。"), ("end", 1)] and len(his.came) == 1
    await hung_up(phone.call)


async def test_one_that_says_nothing_costs_him_the_wait_once(wdb, his, monkeypatch):
    assert calls._SILENT_S == 6
    monkeypatch.setattr(calls, "_SILENT_S", 0.3)
    monkeypatch.setattr(own_server, "_TIMEOUT", None)                # so nothing but the call's own limit can end it
    his.does = [is_silent]
    phone = await talk()
    phone.call.app_line("voice_hello")
    phone.turn()
    phone.text("一。二。")
    phone.frame("stream_end")
    got = await all_of(phone) + await phone.got()
    assert [x[-1] for x in got] == [label("voice_changed"), label("voice_hello"), 1, "一。", "二。", 2] and len(his.came) == 1
    assert await numbers(phone, wdb) == {"server_slow", "voice_changed"}


# ── the sound ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [
    wav(), wav(says=0), wav(says=0xFFFFFFFF), wav(says=0x7FFFFFFF), wav(before=b"LIST\x03\0\0\0abc\0"), wav(behind=b"LIST\x04\0\0\0abcd"),
    wav(SOUND + b"x", says=0), wav(form=b"fmt " + struct.pack("<IHHIIHHH", 18, 1, 1, 24000, 48000, 2, 16, 0))])
@pytest.mark.parametrize("size", [1, 7, 4800, 10 ** 6])
def test_the_sound_is_taken_out_whole_however_it_comes(body, size):
    reader, out = own_server.Wav(), []
    for i in range(0, len(body), size):
        out.append(reader.feed(body[i:i + size]))
        assert len(out[-1]) % 2 == 0
        if reader.whole:
            break
    assert b"".join(out) == SOUND


@pytest.mark.parametrize("body", [
    wav(form=fmt(tag=3)), wav(form=fmt(tag=0xFFFE)), wav(form=fmt(channels=2)), wav(form=fmt(rate=22050)), wav(form=fmt(rate=48000)),
    wav(form=fmt(bits=8)), wav(form=fmt(bits=24)), wav(form=b""), wav(before=b"LIST" + struct.pack("<I", 5000) + b"\0" * 5000),
    wav(before=b"LIST\xff\xff\xff\xff"), b"RIFX" + wav()[4:], b"RIFF\0\0\0\0AVI " + b"\0" * 5000, b"fLaC" + b"\0" * 100])
@pytest.mark.parametrize("size", [1, 4800])
def test_a_wav_of_another_form_is_not_taken(body, size):
    reader = own_server.Wav()
    with pytest.raises(asked.Failed) as failed:
        for i in range(0, len(body), size):
            assert reader.feed(body[i:i + size]) == b""
        raise AssertionError("it was taken")
    assert failed.value.how == "refused"


def test_a_sound_longer_than_any_sentence_is_not_taken():
    reader = own_server.Wav()
    reader.feed(wav(b"\0" * own_server._LONGEST, says=0))
    with pytest.raises(asked.Failed):
        reader.feed(b"\0\0")


# ── who it is ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["x" * 41, "a\nb", "a\u202eb", "a\u200bb", "\x1b[1m", "\udcff", "a\tb"])
async def test_what_is_no_name_is_not_taken_from_the_shell(his, name):
    own_server.use(name)
    assert own_server.name() == NAME and own_server.ignored == 1
    own_server.use("")
    own_server.use(name)
    assert own_server.name() is None and own_server.ignored == 2 and await own_server.chosen() is None


@pytest.mark.parametrize("answer", [
    reply(b'{"name": "Another"}'), reply(b'{"name": "made up"}'), reply(b'{"name": ["Made Up"]}'), reply(b'["Made Up"]'), reply(b"Made Up"), reply(b""),
    reply(b"[" * 4000), reply(b"\xff\xfe"), reply(json.dumps({"name": NAME, "more": "x" * 4096}).encode()), reply(json.dumps({"name": NAME}).encode(), "404 Not Found"),
    reply(json.dumps({"name": NAME}).encode(), "302 Found", "location: http://localhost/other\r\n"), b"nonsense\r\n\r\n", b""])
async def test_another_name_or_no_proper_answer_is_not_the_one_he_said_yes_to_and_the_macs_voice_speaks(wdb, his, answer):
    his.says = answer
    phone = await talk()
    phone.turn()
    phone.text("一。")
    phone.frame("stream_end")
    assert [x[-1] for x in await all_of(phone)] == ["一。", 1]             # silently: no line says that anything changed
    assert his.asked == 1 and not his.came and not phone.call.notice
    assert await numbers(phone, wdb) == set()


async def never_done(writer):
    writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
    while not writer.is_closing():                                   # each piece in good time, and never an end
        writer.write(b" ")
        await writer.drain()
        await asyncio.sleep(0.1)


@pytest.mark.parametrize("says", [is_silent, never_done])
async def test_one_that_does_not_say_its_name_in_time_is_not_waited_for(wdb, his, monkeypatch, says):
    assert own_server._NAME_S == 1
    monkeypatch.setattr(own_server, "_NAME_S", 0.2)
    his.says = says
    phone = await asyncio.wait_for(talk(), 30)
    assert phone.call.asked is None and not phone.call.notice
    await hung_up(phone.call)


async def test_without_his_yes_it_is_not_even_asked(wdb, his):
    own_server.use("")
    phone = await talk()
    assert his.asked == 0 and phone.call.asked is None
    await hung_up(phone.call)


async def one_reply(phone, run) -> list:
    phone.turn(run)
    phone.text("一。")
    phone.frame("stream_end")
    return [x[-1] for x in await all_of(phone)]


async def test_until_he_said_yes_a_call_goes_on_in_the_macs_voice_and_the_program_gets_nothing(wdb, his):
    own_server.use("")
    phone = await talk()
    assert await one_reply(phone, 1) == ["一。", 1]
    own_server.use(NAME)                                             # his yes, in the middle of a call
    assert await one_reply(phone, 2) == ["一。", 2]
    assert (his.asked, his.came, phone.call.notice) == (0, [], "")
    assert await numbers(phone, wdb) == set()
    phone = await talk()
    assert await one_reply(phone, 1) == ["♪", 1] and len(his.came) == 1
    await hung_up(phone.call)


async def test_another_name_in_the_middle_of_a_call_counts_from_the_next_one(wdb, his):
    """The name is asked for as a call begins and not again in it. It would hold nobody off: a program can give any name."""
    phone = await talk()
    assert await one_reply(phone, 1) == ["♪", 1]
    his.says = reply(b'{"name": "Another"}')
    assert await one_reply(phone, 2) == ["♪", 2]
    assert (his.asked, len(his.came)) == (1, 2)
    await hung_up(phone.call)
    phone = await talk()
    assert await one_reply(phone, 1) == ["一。", 1]
    assert (his.asked, len(his.came), phone.call.notice) == (2, 2, "")
    await hung_up(phone.call)


async def test_what_is_taken_back_as_a_call_begins_does_not_speak(his):
    async def takes_it_back(writer):
        own_server.use("")
        writer.write(reply(json.dumps({"name": NAME}).encode()))
        await writer.drain()
    his.says = takes_it_back
    begun = await own_server.chosen()
    assert begun is None or not await begun.holds()


# ── where it is ──────────────────────────────────────────────────────────────

def _file(folder):
    (folder / "s").unlink()
    (folder / "s").write_text("x")


def _link(folder):
    (folder / "s").rename(folder / "other")
    (folder / "s").symlink_to(folder / "other")


def _linked_folder(folder):
    folder.rename(folder.parent / "other")
    folder.symlink_to(folder.parent / "other")


def _of_another(monkeypatch):
    import os
    monkeypatch.setattr(own_server.os, "geteuid", lambda me=os.geteuid(): me + 1)


@pytest.mark.parametrize("wrong", [
    lambda f, m: (f / "s").unlink(), lambda f, m: _file(f), lambda f, m: _link(f), lambda f, m: _linked_folder(f),
    lambda f, m: f.chmod(0o755), lambda f, m: f.chmod(0o770), lambda f, m: _of_another(m), lambda f, m: m.setattr(own_server, "_PATH", 10)],
    ids=["none", "a file", "a link", "a link to the folder", "open to read", "open to a group", "another user's", "too long a path"])
async def test_what_is_there_is_looked_at_before_each_use(his, monkeypatch, wrong):
    assert await own_server.chosen() and his.asked == 1
    wrong(his.folder, monkeypatch)
    assert await own_server.chosen() is None and his.asked == 1
    with pytest.raises(asked.Failed) as failed:
        await said()
    assert failed.value.how == "fell" and not his.came


async def test_a_socket_left_behind_is_no_server(his):
    await his.stops()
    assert (his.folder / "s").is_socket() and await own_server.chosen() is None


async def test_no_setting_and_no_route_says_yes(wdb, his):
    from server.api import voice as route
    from server.schemas import SettingsIn
    assert not [k for k in SettingsIn.model_fields if "server" in k and "voice" in k]
    async with wdb() as db:
        await settings_service.update_settings(db, {"voice_server": "Another", "voice_own_server": "Another", "server": "Another"})
        assert (await route.options(db))["server"] == NAME
        assert not [k for k in await settings_service.get_settings(db) if "own_server" in k or "voice_server" in k]
        own_server.use("")
        assert (await route.options(db))["server"] is None
    assert not [r.path for r in route.router.routes if "server" in r.path]


async def test_nothing_is_ever_looked_up(his, monkeypatch):
    def looked_up(*a, **_k):
        raise AssertionError("a name was looked up")
    monkeypatch.setattr(socket, "getaddrinfo", looked_up)
    monkeypatch.setattr(socket, "gethostbyname", looked_up)
    assert await own_server.chosen() and await said() == SOUND


@pytest.mark.parametrize(("lang", "picked", "speaks"), [
    ("zh-CN", "bm_daniel", "server"), ("en-US", "", "server"), ("en-US", "bm_daniel", "bm_daniel"), ("en-US", "nobody", "server")])
async def test_a_voice_he_picked_for_english_calls_is_kept_and_everything_else_is_the_default(wdb, his, monkeypatch, lang, picked, speaks):
    monkeypatch.setattr(kokoro, "usable", lambda lang: lang[:2] == "en")
    monkeypatch.setattr(kokoro, "Mouth", lambda voice: types.SimpleNamespace(voice=voice, close=lambda: None))
    async with wdb() as db:
        await settings_service.update_settings(db, {"voice_english": picked})
    call = await calls.begin(CHAT, "call-1", lang)
    assert (call.asked.name if call.asked else call.mouth.voice) == speaks
    await his.stops()
    call = await calls.begin(CHAT, "call-2", lang)
    assert (call.mouth and call.mouth.voice) == {"zh-CN": None}.get(lang, "bm_daniel" if picked == "bm_daniel" else "am_fenrir")
    await hung_up(call)


@pytest.mark.parametrize(("lang", "ready", "picked", "could"), [
    ("zh-CN", True, "bm_daniel", True), ("en-US", True, "bm_daniel", False), ("en-US", False, "bm_daniel", True),
    ("en-US", True, "", True), ("en-US", True, "gone", True)])
async def test_only_where_it_could_speak_is_he_asked_about_it(wdb, his, at_google, monkeypatch, lang, ready, picked, could):  # noqa: F811
    from server.api import voice as route
    monkeypatch.setattr(kokoro, "usable", lambda of: ready and of[:2] == "en")
    async with wdb() as db:
        await settings_service.update_settings(db, {"voice_english": picked})
    assert await route.default(lang) == {"speaks": could}
    assert (await calls._voice(lang))[0] == (own_server.Choice(NAME) if could else None)
    await choose(wdb)
    assert await route.default(lang) == {"speaks": False}


@pytest.mark.parametrize("says", [0, 0x7FFFFFFF, 0xFFFFFFFF])
async def test_a_sentence_that_states_no_length_is_whole_when_it_ends(his, says):
    his.does = [reply(wav(says=says))]
    assert b"".join([base64.b64decode(x) async for x in own_server.speak("One.")]) == SOUND


async def test_no_line_of_the_log_holds_its_name_its_place_or_a_sentence(wdb, his, caplog, capfd):
    import server.main  # noqa: F401 (it sets what the app's own log shows)
    caplog.set_level(logging.INFO)
    phone = await talk()
    phone.turn()
    phone.text("一只白猫。")
    assert await all_of(phone, 1) == [(1, 1, "♪")]
    his.does = [reply(wav(), "500 Broken 一只白猫".encode().decode("latin-1"))]
    phone.text("一只黑狗。")
    phone.frame("stream_end")
    await all_of(phone)
    own_server.use("evil\u202e")
    await hung_up(phone.call)
    out, err = capfd.readouterr()
    text = caplog.text + out + err
    assert "did not speak a sentence" in text and "is no name" in text
    for never in (NAME, str(his.folder), "evil", "白猫", "黑狗", "Broken"):
        assert never not in text, never


def test_nothing_but_the_shells_pipe_sets_it():
    """By name, over the whole code: a second place that sets it has to be looked at."""
    from pathlib import Path
    root = Path(own_server.__file__).parents[3]
    found = [str(f.relative_to(root)) for part in ("server", "arslan", "packaging") for f in (root / part).rglob("*.py")
             if "own_server.use" in (text := f.read_text(encoding="utf-8")) or "own_server._approved" in text or "own_server import use" in text]
    assert found == ["packaging/server_entry.py"]
