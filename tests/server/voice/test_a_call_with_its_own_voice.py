"""A call whose voice is made on this Mac (docs/specs/2026-12-23-voice.md, section 3): which voice a call has, that it keeps
it, and what becomes of a sentence this voice cannot say. The voice is a stand-in; test_kokoro.py has the real one's side."""
import asyncio
import json

import pytest
from sqlalchemy import select

from server.db.models import ConversationEvent
from server.services import runtime_messages
from server.services.voice import call as calls
from server.services.voice import google, kokoro
from server.services.voice.gate import ON_SCREEN, Gate
from tests.server.voice.test_voice_call import CHAT, PCM, Phone, at_google, choose, hung_up, own_secret  # noqa: F401


class Mouth:
    """Knows every word but "Zorblax". `faults`: how the next sentences go wrong, one entry each: before or behind the first
    sound, or only after its time is up."""
    def __init__(self):
        self.said, self.faults, self.closed, self.warmed = [], [], False, 0

    def can_say(self, text):
        return "Zorblax" not in text

    async def warm(self):
        self.warmed += 1

    async def speak(self, text):
        self.said.append(text)
        fault = self.faults.pop(0) if self.faults else None
        if fault in ("before", "slow"):
            raise kokoro.Failed("fell", slow=fault == "slow")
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


async def test_it_speaks_every_sentence_and_the_system_voice_none(phone):
    phone.turn()
    phone.text("Hello there. This is ready.")
    phone.call.app_line("voice_waiting")
    phone.frame("stream_end")
    assert await phone.got() == [(1, 1, "♪"), (1, 2, "♪"), ("end", 1), (2, 1, "♪"), ("end", 2)]
    assert phone.call.mouth.said[:2] == ["Hello there.", "This is ready."] and phone.call.mouth.warmed


async def kept(wdb) -> str:
    """What is stored with the conversation when the call is over."""
    await asyncio.sleep(0.1)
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


async def test_nothing_of_a_call_with_it_goes_to_google_not_even_when_he_picks_a_key_meanwhile(phone, wdb, at_google):  # noqa: F811
    await choose(wdb)
    phone.turn()
    phone.text("Hello there.")
    phone.step()
    phone.text("This is ready.")
    phone.frame("stream_end")
    await phone.got()
    assert phone.call.mouth.said == ["Hello there.", "This is ready."] and at_google.asked == at_google.opened == []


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
    await asyncio.sleep(0.3)
    return [phone.call.out.get_nowait() for _ in range(phone.call.out.qsize())]


@pytest.mark.parametrize(("faults", "asked"), [(["before", "before"], 2), (["slow"], 1), (["behind", "behind"], 2)])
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


async def test_it_never_comes_back_after_the_change_not_even_with_a_sentence_it_had_made(phone):
    async def speak(text):
        if text.startswith("Hello"):
            await asyncio.sleep(0.05)                                # the ones behind it are made between its two tries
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


async def test_a_fault_in_its_lists_leaves_the_macs_own_voice(phone, monkeypatch):
    def broken():
        raise ValueError("a line that is none")
    monkeypatch.setattr(kokoro, "Mouth", broken)
    second = await calls.begin(CHAT, "call-2")
    assert second.mouth is None
    await hung_up(second)
