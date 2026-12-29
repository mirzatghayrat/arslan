"""What the voice on this Mac is given to say. The word lists are the publisher's and come with the voice; here a small one
made up for the tests stands in for them, in the same form."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from server.services.voice import sounds
from server.services.voice.sounds import Sounds, words

EN = {
    "the": "ði", "a": "A", "photo": "fˈOTO", "photos": "fˈOTOz", "take": "tˈAk", "ten": "tˈɛn", "minute": "mˈɪnət",
    "email": "ˈimˌAl", "delete": "dəlˈit", "wash": "wˈɑʃ", "carry": "kˈæɹi", "stop": "stˈɑp", "meeting": "mˈiTɪŋ",
    "move": "mˈuv", "handle": "hˈændᵊl", "phone": "fˈOn", "storage": "stˈɔɹɪʤ", "is": "ɪz", "ready": "ɹˈɛdi", "to": "tu",
    "three": "θɹˈi", "thirty": "θˈɜɹTi", "fifteen": "fˌɪftˈin", "p": "pˈi", "r": "ˈɑɹ", "follow": "fˈɑlO", "up": "ˈʌp",
    "example": "ɪɡzˈæmpᵊl", "dot": "dˈɑt", "com": "kˈɑm", "hour": "ˈWəɹ", "percent": "pəɹsˈɛnt", "five": "fˈIv"}


@pytest.fixture
def said(tmp_path: Path):
    signs = sorted({c for entry in EN.values() for c in entry} | set(" ,.!?;:—…\"()sztdᵻɪŋɾləðɐˈɹɑn"))
    (tmp_path / "tokens.txt").write_text("".join(f"{c} {i}\n" for i, c in enumerate(signs, 1)), encoding="utf-8")
    (tmp_path / "lexicon-us-en.txt").write_text("".join(f"{w} {' '.join(p)}\n" for w, p in EN.items()), encoding="utf-8")
    pack, back = Sounds(tmp_path), dict(enumerate(signs, 1))

    def say(text: str) -> str | None:
        parts = pack.ids(text)
        return None if parts is None else "|".join("".join(back[i] for i in part) for part in parts)
    say.pack = pack
    return say


@pytest.mark.parametrize("text, should", [
    ("It starts at 3:30.", "It starts at three thirty."),
    ("It starts at 03:30.", "It starts at three thirty."),
    ("It starts at 15:30.", "It starts at fifteen thirty."),
    ("It starts at 3:05 PM.", "It starts at three oh five PM."),
    ("It starts at 9:00.", "It starts at nine o'clock."),
    ("It starts at 9:00 AM.", "It starts at nine AM."),
    ("On 2026-12-27 it is done.", "On December twenty seventh, twenty twenty six it is done."),
    ("In 1999, 2005 and 2026.", "In nineteen ninety nine, two thousand five and twenty twenty six."),
    ("The 1st, 2nd and 30th.", "The first, second and thirtieth."),
    ("It costs $5.99, or 1,250 a year.", "It costs five dollars and ninety nine cents, or one thousand two hundred fifty a year."),
    ("Version 0.1.69 is 3.5% faster.", "Version zero point one point six nine is three point five percent faster."),
    ("Call 5550142077.", "Call five five five zero one four two zero seven seven."),
    ("Wait 3-5 days.", "Wait three to five days."),
    ("It is 5°C, or -2°.", "It is five degrees, or minus two degrees."),
    ("At 25:99 it breaks.", "At 25:99 it breaks."),
])
def test_figures_are_written_out(text, should):
    assert words(text) == should


def test_no_figure_is_left_in_what_is_said():
    text = "At 7:45 on 2026-01-03, 12 of 1,000,000 cost $3 or 4.25%."
    assert not any(c.isdigit() for c in words(text)), words(text)


def test_an_ending_takes_the_sound_the_word_before_it_asks_for(said):
    assert said("The photos take ten minutes") == "ðə fˈOTOz tˈAk tˈɛn mˈɪnəts"
    assert said("washes") == "wˈɑʃᵻz" and said("emails") == "ˈimˌAlz" and said("carries") == "kˈæɹiz"
    assert said("deleted") == "dəlˈiɾᵻd" and said("washed") == "wˈɑʃt" and said("emailed") == "ˈimˌAld"
    assert said("carried") == "kˈæɹid" and said("stopped") == "stˈɑpt" and said("moving") == "mˈuvɪŋ"
    assert said("stopping") == "stˈɑpɪŋ" and said("handling") == "hˈændlɪŋ" and said("deleting") == "dəlˈiɾɪŋ"
    assert said("the phone’s storage") == "ðə fˈOnz stˈɔɹɪʤ"


def test_the_small_words_are_said_as_in_a_sentence_and_not_as_letters(said):
    assert said("A photo is ready") == "ɐ fˈOTO ɪz ɹˈɛdi"
    assert said("the hour") == "ði ˈWəɹ" and said("the photo") == "ðə fˈOTO"
    assert said("take A") == "tˈAk A"


def test_a_word_with_no_sound_leaves_the_whole_sentence_unsaid(said):
    """The engine would skip it, and he would hear a sentence with a hole."""
    for text in ("The photos take Zorblax minutes", "ten kilophotos", "take ф", "take 25:99", "take 16:9",
                 "take 1/2", "ten = ten", "photo@example", "take #five"):
        assert said(text) is None, text


def test_a_sentence_in_another_language_is_on_the_screen(said):
    for text in ("会议改到三点。", "改email到会", "The photo is 好。", "写真は三枚です。", "사진", "Фото"):
        assert said(text) is None, text


def test_letters_and_parts_that_are_written_apart_are_said_apart(said):
    assert said("the PR is ready") == "ðə pˈi ˈɑɹ ɪz ɹˈɛdi"
    assert said("follow-up") == "fˈɑlO ˈʌp" and said("example.com") == "ɪɡzˈæmpᵊl dˈɑt kˈɑm"
    assert said("pr is ready") is None                              # small letters: nobody knows that they are letters


def test_his_name_is_said(said):
    assert said("Arslan is ready.") == "ˈɑɹslɑn ɪz ɹˈɛdi."
    assert said("Arslan’s photo") == "ˈɑɹslɑnz fˈOTO"


def test_marks_without_a_sound_cost_nothing(said):
    assert said("[The photos] take {ten}!") == "ðə fˈOTOz tˈAk tˈɛn!"
    assert said("…") is None                                        # nothing in it to say


def test_a_very_long_sentence_is_made_in_parts_and_none_is_too_long(said):
    text = ", ".join(["The photos take ten minutes"] * 40) + "."
    parts = said.pack.ids(text)
    assert len(parts) > 2 and max(map(len, parts)) <= sounds.LONGEST
    whole = ", ".join(["ðə fˈOTOz tˈAk tˈɛn mˈɪnəts"] * 40) + "."
    assert said(text).replace("|", "") == whole
    assert said("ten " * 400) and max(map(len, said.pack.ids("ten " * 400))) <= sounds.LONGEST      # and without a comma


@pytest.mark.parametrize("text", ["Take " + "1" * 3900 + ":1.", "Take " + "9" * 3900 + ".", "Take 1" + ".1" * 1900 + ":1.", "\u2473" * 2200,
                                  "\u0661" * 1900 + ":\u0661", "Take " + "1" * 3900 + "th."], ids=["ratio", "long", "points", "circled", "arabic", "nth"])
def test_a_figure_nobody_would_read_out_is_on_the_screen_and_takes_no_time(said, text):
    """The gate looks at up to 4,000 characters at once, on the loop that everything of Arslan runs on."""
    began = time.perf_counter()
    assert said(text) is None and time.perf_counter() - began < 1


def test_every_id_is_one_the_voice_has(said):
    known = set(said.pack.signs.values())
    assert {i for part in said.pack.ids("The photos take ten minutes, 3:30!") for i in part} <= known
