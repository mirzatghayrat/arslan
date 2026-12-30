"""A call whose voice is made on this Mac (docs/specs/2026-12-23-voice.md, section 3): which voice a call has, that it keeps
it, and what becomes of a sentence this voice cannot say. The voice is a stand-in; test_kokoro.py has the real one's side."""
import asyncio
import json
import logging
import sqlite3

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from server.db.models import ConversationEvent, Setting
from server.services import runtime_messages, voice
from server.services.voice import call as calls
from server.services.voice import google, kokoro
from server.services.voice.gate import ON_SCREEN, Gate
from tests.server.voice.test_voice_call import CHAT, PCM, Phone, at_google, choose, hung_up, own_secret  # noqa: F401


class Mouth:
    """Knows every word but "Zorblax", and cannot look up "Qwyjibo". `faults`: how the next sentences go wrong, one entry each:
    before or behind the first sound, only after its time is up, or in a way nobody thought of."""
    def __init__(self, voice=""):
        self.voice = voice
        self.said, self.faults, self.closed, self.warmed = [], [], False, 0

    def can_say(self, text):
        if "Qwyjibo" in text:
            raise ValueError("no such number")
        return "Zorblax" not in text

    async def warm(self):
        self.warmed += 1

    async def speak(self, text):
        self.said.append(text)
        fault = self.faults.pop(0) if self.faults else None
        if fault in ("before", "slow"):
            raise kokoro.Failed("fell", slow=fault == "slow")
        if fault == "odd":
            raise RuntimeError(text)
        yield PCM
        if fault == "behind":
            raise kokoro.Failed("fell")

    def close(self):
        self.closed = True


@pytest.fixture
async def phone(wdb, monkeypatch):
    monkeypatch.setattr(kokoro, "usable", lambda lang: lang[:2] in kokoro.LANGUAGES)
    monkeypatch.setattr(kokoro, "Mouth", Mouth)
    call = await calls.begin(CHAT, "call-1")
    yield Phone(call)
    await hung_up(call)


SCREEN = {lang: runtime_messages.render("voice_on_screen", lang) for lang in ("zh", "en")}
CHANGED = runtime_messages.render("voice_changed", "en")


def test_a_sentence_the_voice_cannot_say_is_on_the_screen_and_the_others_are_spoken():
    gate = Gate(lambda words: "Zorblax" not in words)
    said = gate.feed("The first one. Ask Zorblax about that. The third one. Zorblax again. And the last. ") + gate.finish()
    assert said == ["The first one.", ON_SCREEN, "The third one.", "And the last."]                   # he is told once


@pytest.mark.parametrize("text", ["The password for Zorblax is Xk9#mQ2$vL7p. The other one is Tr4%nB8&wK1z. That is all.",
                                  "Zorblax gave you these recovery codes: 8347-2291. Then 5518-9023. Then 7741-3306."])
def test_a_secret_in_a_sentence_the_voice_cannot_say_still_holds_what_follows(text):
    assert Gate(lambda words: "Zorblax" not in words).feed(text + "\n\n") == Gate().feed(text + "\n\n") == [ON_SCREEN]


async def test_a_call_has_the_voice_he_picked_and_keeps_it(phone, wdb):
    assert phone.call.mouth.voice == kokoro.FIRST == "am_fenrir"
    async with wdb() as db:
        db.add(Setting(key="voice_english", value="bm_daniel"))
        await db.commit()
    assert phone.call.mouth.voice == "am_fenrir"
    second = await calls.begin(CHAT, "call-2")
    assert second.mouth.voice == "bm_daniel"
    async with wdb() as db:
        await db.merge(Setting(key="voice_english", value="nobody"))
        await db.commit()
    assert await kokoro.picked() is None
    await hung_up(second)


async def test_it_speaks_every_sentence_and_the_system_voice_none(phone):
    phone.turn()
    phone.text("Hello there. This is ready.")
    phone.call.app_line("voice_waiting")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), (1, 2, "♪"), ("end", 1), (2, 1, "♪"), ("end", 2)]
    assert phone.call.mouth.said[:2] == ["Hello there.", "This is ready."] and phone.call.mouth.warmed


async def kept(wdb) -> str:
    """What is stored with the conversation when the call is over."""
    if calls._keeping:
        await asyncio.wait(set(calls._keeping))
    async with wdb() as db:
        return str([vars(row) for row in (await db.scalars(select(ConversationEvent))).all()]).replace('"', "'")


async def test_a_sentence_with_an_unknown_word_never_reaches_it_and_is_counted(phone, wdb):
    phone.turn()
    phone.text("This is ready. Ask Zorblax about that. That is all. Zorblax knows.")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.mouth.said == ["This is ready.", SCREEN["en"], "That is all."]
    phone.call.close()
    numbers = await kept(wdb)
    assert "'not_said': 2" in numbers and "voice_" not in numbers and "Zorblax" not in numbers


async def test_how_often_a_reply_was_longer_than_is_read_aloud_is_counted(phone, wdb):
    for run in (1, 2, 3):                                       # the second one is of an ordinary length
        phone.turn(run)
        phone.text("This is ready. " * (20 if run == 2 else 400))
        phone.frame("tool_call")
        phone.text("That is all.")
        phone.frame("stream_end")
        await voice.caught_up(CHAT)
    phone.call.close()
    assert "'too_long': 2" in await kept(wdb)


async def test_nothing_of_a_call_with_it_goes_to_google_not_even_when_he_picks_a_key_meanwhile(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    phone.turn()
    phone.text("Hello there.")
    phone.step()
    phone.text("This is ready.")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.mouth.said == ["Hello there.", "This is ready."] and at_google.asked == at_google.opened == []


async def test_when_it_has_failed_google_is_not_asked_either(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    phone.call.mouth.faults = ["before", "before"]
    phone.turn()
    phone.text("Hello there. This is ready.")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.failed and at_google.asked == at_google.opened == []


async def test_neither_the_log_nor_what_is_kept_of_a_call_has_a_word_of_it(phone, wdb, caplog):
    caplog.set_level(logging.DEBUG)
    phone.call.mouth.faults = [None, "before", "odd"]
    phone.turn()
    phone.text("Hello there. This is ready. Ask Zorblax. And Qwyjibo.")
    phone.frame("stream_end")
    await phone.got()
    phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    phone.call.close()
    found = (await kept(wdb) + caplog.text).lower()
    assert "voice_fell" in found and not [word for word in ("hello", "ready", "zorblax", "qwyjibo") if word in found]


async def test_a_sentence_that_cannot_be_looked_up_is_on_the_screen_and_the_call_goes_on(phone):
    phone.turn()
    phone.text("Hello there. The word is Qwyjibo. This is ready.")
    phone.frame("stream_end")
    phone.turn(2)
    phone.text("And that.")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.mouth.said == ["Hello there.", SCREEN["en"], "This is ready.", "And that."] and phone.call.run == 2


async def test_a_call_that_begins_with_googles_voice_has_googles(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    second = await calls.begin(CHAT, "call-2")
    assert second.mouth is None and await google.chosen()
    await hung_up(second)


@pytest.mark.parametrize("fault", ["before", "behind"])
async def test_a_fault_is_made_good_by_the_same_voice(phone, fault):
    phone.call.mouth.faults = [fault]
    phone.turn()
    phone.text("Hello there. This is ready.")
    phone.frame("stream_end")
    pieces = [c["pcm"] for c in await sent(phone) if c["c"] == "sound"]
    assert pieces == [PCM, "", PCM, ""]                              # each once: he hears no beginning twice
    assert phone.call.mouth.said.count("Hello there.") == 2 and not phone.call.notice


async def sent(phone) -> list[dict]:
    await phone.settled()
    return [phone.call.out.get_nowait() for _ in range(phone.call.out.qsize())]


async def test_after_it_failed_the_call_is_still_in_its_one_language(phone):
    phone.call.mouth.faults = ["slow"]
    phone.turn()
    phone.text("Hello there. 这句是中文。 That is all.")
    phone.frame("stream_end")
    said = []
    while not said or said[-1]["c"] != "end":
        said.append(await asyncio.wait_for(phone.call.out.get(), 10))
    assert [c["text"] for c in said if c["c"] == "say"] == [CHANGED, "Hello there.", SCREEN["en"], "That is all."]
    assert {c["lang"] for c in said if c["c"] == "say"} == {"en-US"}


@pytest.mark.parametrize(("faults", "asked"), [(["before", "before"], 2), (["slow"], 1), (["behind", "behind"], 2), (["odd", "odd"], 2)])
async def test_when_it_fails_for_good_he_hears_so_and_the_rest_from_the_systems_voice(phone, wdb, faults, asked):
    phone.call.mouth.faults = [None, *faults]
    phone.turn()
    phone.text("Hello there. This is ready. And the third.")
    phone.frame("stream_end")
    first = await phone.got()
    phone.turn(2)
    phone.text("Zorblax has the next reply.")                        # the system's voice knows every word
    phone.frame("stream_end")
    begun = [(1, 2, "♪")] if faults[0] == "behind" else []
    at = 2 + len(begun)
    assert first == [(1, 1, "♪"), *begun, (1, at, CHANGED), (1, at + 1, "This is ready."), (1, at + 2, "And the third."),
                     ("end", 1)]
    assert await phone.got() == [(2, 1, "Zorblax has the next reply."), ("end", 2)] and not phone.call.not_said
    assert phone.call.mouth.said.count("This is ready.") == asked and phone.call.mouth.closed
    lines = phone.call.commands()
    assert json.loads(await anext(lines)) == {"t": "notice", "code": "voice_gone"}
    await lines.aclose()                                             # which ends the call
    assert f"'voice_{'slow' if faults == ['slow'] else 'fell'}': 1" in await kept(wdb)


@pytest.mark.parametrize("handed_over", [True, False])
async def test_that_google_failed_and_that_the_voice_changed_are_kept_as_numbers(phone, wdb, at_google, handed_over):  # noqa: F811
    await choose(wdb)
    call = await calls.begin(CHAT, "call-2")
    at_google.answer = lambda _request: httpx.Response(500)
    second = Phone(call)
    second.turn()
    second.text("Hello there.")
    if handed_over:
        await second.got()
    else:
        call.speaker.cancel()                                        # the call ends before the sentence was his
        await second.settled()
    await hung_up(call)
    found = await kept(wdb)
    assert "'google_refused': 1" in found and ("'voice_changed': 1" in found) == handed_over and "Hello" not in found


async def test_what_the_voice_that_failed_told_him_is_not_told_again(phone):
    """It said that something is on the screen, then failed; the next thing for the screen is in the same speech."""
    phone.call.mouth.faults = [None, None, "slow"]
    phone.turn()
    phone.text("Hello there. Zorblax has this. This one fails. 这句是中文。 That is all.")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), (1, 2, "♪"), (1, 3, CHANGED), (1, 4, "This one fails."), (1, 5, "That is all."), ("end", 1)]


async def test_it_never_comes_back_after_the_change_not_even_with_a_sentence_it_had_made(phone):
    async def speak(text):
        if text.startswith("Hello"):
            while len(phone.call.tasks) > 1:                         # the ones behind it are made between its two tries
                await asyncio.sleep(0.005)
            raise kokoro.Failed("fell")
        yield PCM
    phone.call.mouth.speak = speak
    phone.turn()
    phone.text("Hello there. This is ready. And that.")
    phone.frame("stream_end")
    spoken = [c for c in await sent(phone) if c["c"] != "end"]
    first = next(i for i, c in enumerate(spoken) if c["c"] == "say")
    assert spoken[first]["text"] == CHANGED and all(c["c"] == "say" for c in spoken[first:])


@pytest.mark.parametrize("heard", [True, False])
async def test_the_line_that_the_voice_changed_is_said_again_until_he_began_to_hear_it(phone, heard):
    phone.call.mouth.faults = ["slow"]
    phone.turn()
    phone.text("Hello there.")
    assert await phone.got() == [(1, 1, CHANGED), (1, 2, "Hello there.")]
    if heard:
        phone.call.heard({"t": "speaking", "n": 1, "s": 1})
    phone.stopped(1, 1 if heard else None, 1)
    phone.turn(2)
    phone.text("The next one.")
    phone.frame("stream_end")
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert said == ([] if heard else [CHANGED]) + ["The next one."]


@pytest.mark.parametrize("whose", ["the Mac's", "Google's"])
@pytest.mark.parametrize("heard", ["nothing", "that the voice changed", "the line"])
async def test_an_app_line_the_voice_failed_in_is_said_again_until_he_began_to_hear_it(phone, wdb, at_google, whose, heard):  # noqa: F811
    if whose == "Google's":
        await choose(wdb)
        phone = Phone(await calls.begin(CHAT, "call-2"))
        at_google.answer = lambda _request: httpx.Response(500)
    else:
        phone.call.mouth.faults = ["slow"]
    line = runtime_messages.render("voice_waiting", "en")
    phone.call.app_line("voice_waiting")
    assert await phone.got() == [(1, 1, CHANGED), (1, 2, line), ("end", 1)]
    s = {"nothing": None, "that the voice changed": 1, "the line": 2}[heard]
    for k in range(1, (s or 0) + 1):
        phone.call.heard({"t": "speaking", "n": 1, "s": k})
    phone.stopped(1, s, 1)
    said = [x[2] for x in await phone.got() if len(x) == 3]
    assert said == {"nothing": [CHANGED, line], "that the voice changed": [line], "the line": []}[heard]
    await hung_up(phone.call)


async def test_after_the_change_the_first_half_is_dropped_as_before(phone):
    phone.call.mouth.faults = ["slow"]
    phone.turn()
    phone.text("Hello there.")
    await phone.got()
    phone.call.heard({"t": "waited", "ms": 0, "took": None})
    assert "stop" in await phone.got()


async def test_in_a_talk_in_a_third_language_the_apps_own_lines_stay_in_one_it_speaks(phone):
    phone.turn()
    phone.text("Das ist jetzt ein ganzer Satz auf Deutsch, damit man die Sprache erkennt.")
    phone.call.app_line("voice_waiting")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.mouth.said[-1] in {runtime_messages.render("voice_waiting", lang) for lang in ("en", "zh")}


async def test_the_program_ends_with_the_call(phone):
    phone.call.close()
    assert phone.call.mouth.closed


@pytest.mark.parametrize(("where", "fault"), [("Mouth", ValueError("a line that is none")), ("Mouth", IndexError("half a line")),
                                              ("chosen", OperationalError("select", {}, sqlite3.OperationalError("database is locked")))])
async def test_a_fault_as_the_call_begins_leaves_the_macs_own_voice(phone, monkeypatch, where, fault):
    def broken():
        raise fault
    monkeypatch.setattr(*{"Mouth": (kokoro, "Mouth"), "chosen": (google, "chosen")}[where], broken)
    second = await calls.begin(CHAT, "call-2")
    assert second.mouth is None
    await hung_up(second)


async def test_of_two_calls_that_begin_at_the_same_moment_one_is_left(phone, monkeypatch):
    chosen = google.chosen

    async def slow():
        await asyncio.sleep(0.02)
        return await chosen()
    monkeypatch.setattr(google, "chosen", slow)
    both = await asyncio.gather(calls.begin(CHAT, "call-2"), calls.begin(CHAT, "call-3"))
    assert [call.over for call in both].count(False) == 1 and calls.find(both[both[0].over].id) and phone.call.over
    for call in both:
        await hung_up(call)
