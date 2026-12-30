"""Google's voice: one more try of a sentence whose connection closed before anything of the answer came, and what is counted."""
import asyncio
import json

import httpx
import pytest

from server.db.models import Setting
from server.services.voice import call as calls
from server.services.voice import google
from tests.server.voice.test_a_call_with_its_own_voice import kept
from tests.server.voice.test_voice_call import CHAT, PCM, Phone, at_google, choose, hung_up, label, own_secret, phone  # noqa: F401

GONE = httpx.RemoteProtocolError("Server disconnected without sending a response.")
RESET = httpx.ReadError("")
SOUND = f'data: {json.dumps({"event_type": "step.delta", "delta": {"type": "audio", "data": PCM}})}\n\n'
WHOLE = httpx.Response(200, text=SOUND + "data: [DONE]\n\n")


class BreaksOff(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield SOUND.encode()
        raise httpx.ReadError("")


def answers(at_google, *replies) -> None:  # noqa: F811
    left = list(replies)

    def answer(_request):
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    at_google.answer = answer


async def numbers(phone, wdb) -> dict:  # noqa: F811
    await hung_up(phone.call)
    found = await kept(wdb)
    return {k: 1 for k in ("google_retried", "google_slow", "google_refused", "google_fell", "google_limit", "voice_changed") if f"'{k}': 1" in found}


@pytest.mark.parametrize("broken", [GONE, RESET, httpx.WriteError("")])
async def test_a_connection_that_was_gone_costs_nothing(phone, wdb, at_google, broken):  # noqa: F811
    await choose(wdb)
    answers(at_google, broken, WHOLE, WHOLE)
    phone.turn()
    phone.text("一。")
    assert await phone.got() == [(1, 1, "♪")]
    phone.text("二。")                                               # at the first try, so it is not counted
    phone.frame("stream_end")
    assert await phone.got() == [(1, 2, "♪"), ("end", 1)]
    first, second, _ = at_google.asked
    assert (first.url, first.content) == (second.url, second.content)
    assert first.headers["x-goog-api-key"] == second.headers["x-goog-api-key"] == "test-key"
    assert not phone.call.notice and await numbers(phone, wdb) == {"google_retried": 1}


@pytest.mark.parametrize(("replies", "how"), [
    ([GONE, RESET], "fell"), ([RESET, httpx.Response(429)], "limit"), ([RESET, httpx.ReadTimeout("")], "slow"),
    ([httpx.Response(429)], "limit"), ([httpx.Response(500)], "refused"), ([httpx.Response(200, text="data: [DONE]\n\n")], "refused"),
    ([httpx.Response(200, text='data: {"event_type": "error"}\n\n')], "refused"),
    ([httpx.ReadTimeout("")], "slow"), ([httpx.ConnectTimeout("")], "slow"), ([httpx.ConnectError("")], "fell"),
    ([httpx.RemoteProtocolError("illegal status line")], "fell"), ([httpx.Response(200, stream=BreaksOff())], "fell")])
async def test_every_other_fault_is_the_failure_and_counted_as_what_it_was(phone, wdb, at_google, replies, how):  # noqa: F811
    await choose(wdb)
    first = 2 if isinstance(getattr(replies[0], "stream", None), BreaksOff) else 1               # he has heard some of it
    answers(at_google, *replies)
    phone.turn()
    phone.text("一。")
    phone.frame("stream_end")
    assert (await phone.got())[first - 1:] == [(1, first, label("voice_limit" if how == "limit" else "voice_changed")),
                                               (1, first + 1, "一。"), ("end", 1)]
    assert len(at_google.asked) == len(replies) and phone.call.notice == ("google_limit" if how == "limit" else "google_failed")
    assert await numbers(phone, wdb) == {f"google_{how}": 1, "voice_changed": 1}


@pytest.mark.parametrize("second", ["never begins", "hangs"])
async def test_the_second_try_has_only_what_is_left_of_the_first_ones_time(phone, wdb, at_google, monkeypatch, second):  # noqa: F811
    monkeypatch.setattr(calls, "_SILENT_S", 300)
    monkeypatch.setattr(calls, "_LONGEST_S", 3000)
    loop, later = asyncio.get_running_loop(), 0
    real = loop.time
    monkeypatch.setattr(loop, "time", lambda: real() + later)        # the test moves the clock; no real time is waited
    await choose(wdb)

    async def answer(_request):
        nonlocal later
        if len(at_google.asked) == 1 and second == "hangs":
            later += 200                                             # within its time
            raise RESET
        later += 200 if second == "hangs" else 400                   # more than is left, less than a time of its own
        await asyncio.sleep(1)
        return WHOLE                                                 # nobody waits for it any more
    at_google.answer = answer
    phone.turn()
    phone.text("一。")
    assert await phone.got(2) == [(1, 1, label("voice_changed")), (1, 2, "一。")]
    assert len(at_google.asked) == (2 if second == "hangs" else 1)
    assert await numbers(phone, wdb) == {"google_slow": 1, "voice_changed": 1}


@pytest.mark.parametrize("meanwhile", ["he switched it off", "another sentence failed"])
async def test_there_is_no_second_try_once_google_is_over_in_this_call(phone, wdb, at_google, meanwhile):  # noqa: F811
    await choose(wdb)

    async def answer(_request):
        if meanwhile == "he switched it off":
            async with wdb() as db:
                await db.merge(Setting(key="voice_google_config_id", value=""))
                await db.commit()
        else:
            phone.call.failed = True
        raise RESET
    at_google.answer = answer
    phone.turn()
    phone.text("一。")
    phone.frame("stream_end")
    assert (await phone.got())[-2][-1] == "一。" and len(at_google.asked) == 1
    assert bool(phone.call.notice) is False


async def test_a_fault_of_our_own_is_not_counted_as_googles(phone, wdb, at_google, monkeypatch):  # noqa: F811
    await choose(wdb)

    async def broken(_begun):
        raise RuntimeError
    monkeypatch.setattr(google, "holds", broken)
    phone.turn()
    phone.text("一。")
    await phone.got()
    assert await numbers(phone, wdb) == {"voice_changed": 1}


# ── on real connections: what the stand-in above only claims ─────────────────

@pytest.fixture
async def door(monkeypatch):
    """A server on this machine. `does`: what it does with the next requests: answers and keeps the connection, closes it without
    a word, says what is no answer, or closes it behind the head of one."""
    class Door:
        does, came, connections = [], [], 0

    door = Door()
    door.does, door.came = [], []

    async def serve(reader, writer):
        door.connections += 1
        mine = door.connections
        try:
            while head := await reader.readuntil(b"\r\n\r\n"):
                size = next((int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length")), 0)
                door.came.append((mine, await reader.readexactly(size)))
                what = door.does.pop(0)
                body = (SOUND + "data: [DONE]\n\n").encode()
                if what == "answers":
                    writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(body) + body)
                    await writer.drain()
                    continue
                if what == "nonsense":
                    writer.write(b"nonsense\r\n\r\n")
                if what == "head":
                    writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(body))
                await writer.drain()
                return
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setattr(google, "_URL", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/interactions")
    yield door
    from arslan.llm import http_pool
    await http_pool.aclose_all()
    server.close()


CHOICE = google.Choice("test-key", "Kore", 1)


async def said(fresh: bool = False) -> list:
    return [piece async for piece in google.speak(CHOICE, "一。", fresh=fresh)]


async def test_a_kept_connection_the_far_end_drops_is_told_from_every_other_fault(door):
    door.does = ["answers", "closes", "nonsense", "head"]
    assert await said() == [PCM]
    with pytest.raises(google.Failed) as gone:
        await said()
    assert gone.value.unanswered and [c for c, _ in door.came] == [1, 1]            # it was the kept one
    for _ in range(2):
        with pytest.raises(google.Failed) as other:
            await said()
        assert not other.value.unanswered and other.value.how == "fell"
    assert len(door.came) == 4                                       # and nothing below asks again by itself


async def test_the_second_try_has_a_connection_of_its_own_though_others_are_kept(door):
    door.does = ["answers"] * 5
    await asyncio.gather(said(), said(), said())
    before = door.connections
    assert await said(fresh=True) == [PCM] and door.came[-1][0] == before + 1
    assert await said() == [PCM] and door.came[-1][0] <= before      # and it is not kept: nobody counts on it


async def test_in_a_call_a_kept_connection_that_was_gone_is_not_heard(phone, wdb, door, monkeypatch):  # noqa: F811
    monkeypatch.setattr(google, "_used", None)
    await choose(wdb)
    door.does = ["answers", "answers"]
    await asyncio.gather(said(), said())                             # two are kept, and either may be gone
    door.does = ["closes", "answers"]
    phone.turn()
    phone.text("一。")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), ("end", 1)]
    (kept_one, first), (new_one, second) = door.came[-2:]
    assert (kept_one, new_one) in ((1, 3), (2, 3)) and first == second
    assert google._used is None                                      # the new one is closed: the next step opens one early
    assert await numbers(phone, wdb) == {"google_retried": 1}
