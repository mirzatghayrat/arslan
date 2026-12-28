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
ZH = {
    "会": "ㄏㄨㄟ4", "会议": "ㄏㄨㄟ4ㄧ4", "改": "ㄍㄞ3", "到": "ㄉㄠ4", "下": "ㄒㄧㄚ4", "午": "ㄨ3", "阿": "ㄚ1", "斯": "ㄙㄭ1",
    "兰": "ㄌㄢ2", "好": "ㄏㄠ3", "三": "ㄙㄢ1", "十": "ㄕ十2", "点": "ㄉ言3", "分": "ㄈㄣ1", "五": "ㄨ3", "了": "ㄌㄜ5", "坏": "❓"}


@pytest.fixture
def said(tmp_path: Path):
    signs = sorted({c for entry in [*EN.values(), *ZH.values()] for c in entry if c != "❓"} | set(" ,.!?;:—…\"()sztdᵻɪŋɾləðɐˈɹɑn"))
    (tmp_path / "tokens.txt").write_text("".join(f"{c} {i}\n" for i, c in enumerate(signs, 1)), encoding="utf-8")
    for name, table in (("lexicon-us-en.txt", EN), ("lexicon-zh.txt", ZH)):
        (tmp_path / name).write_text("".join(f"{w} {' '.join(p)}\n" for w, p in table.items()), encoding="utf-8")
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
def test_figures_are_written_out_in_english(text, should):
    assert words(text) == should


@pytest.mark.parametrize("text, should", [
    ("会议改到3:30。", "会议改到三点三十分."),
    ("会议改到03:30。", "会议改到三点三十分."),
    ("会议改到15:30。", "会议改到十五点三十分."),
    ("会议改到 9:05，不是 9:00。", "会议改到 九点零五分,不是 九点."),
    ("定在2026-12-27。", "定在二零二六年十二月二十七日."),
    ("2026年2月2日，第2次。", "二零二六年二月二日,第二次."),
    ("还有2个，2点前弄完，共12个。", "还有两个,两点前弄完,共十二个."),
    ("一共 10,250 元，$5.99 一个。", "一共 一万零二百五十 元,五点九九美元 一个."),
    ("快了3.5%。", "快了百分之三点五."),
    ("等3-5天。", "等三到五天."),
    ("版本0.1.69。", "版本零点一点六九."),
    ("电话是5550142077。", "电话是五五五零一四二零七七."),
    ("现在零下，-2°C。", "现在零下,零下二度."),
    ("二〇二六年。", "二零二六年."),
    ("有100005个。", "有十万零五个."),
])
def test_figures_are_written_out_in_chinese(text, should):
    assert words(text) == should


def test_no_figure_is_left_in_what_is_said():
    for text in ("At 7:45 on 2026-01-03, 12 of 1,000,000 cost $3 or 4.25%.", "7:45，12个，1,000,000，$3，4.25%，2026-01-03。"):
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
    for text in ("The photos take Zorblax minutes", "ten kilophotos", "会议改到Zorblax", "会议改到ф", "take 25:99", "take 16:9", "坏了",
                 "take 1/2", "ten = ten", "photo@example", "take #five"):
        assert said(text) is None, text


def test_letters_and_parts_that_are_written_apart_are_said_apart(said):
    assert said("the PR is ready") == "ðə pˈi ˈɑɹ ɪz ɹˈɛdi"
    assert said("follow-up") == "fˈɑlO ˈʌp" and said("example.com") == "ɪɡzˈæmpᵊl dˈɑt kˈɑm"
    assert said("pr is ready") is None                              # small letters: nobody knows that they are letters


def test_his_name_is_said_in_both_languages(said):
    assert said("Arslan is ready.") == "ˈɑɹslɑn ɪz ɹˈɛdi."
    assert said("Arslan’s photo") == "ˈɑɹslɑnz fˈOTO"
    assert said("Arslan好了。") == said("阿斯兰好了。") == "ㄚ1ㄙㄭ1ㄌㄢ2ㄏㄠ3ㄌㄜ5."


def test_chinese_takes_the_longest_entry_and_english_stands_in_it_by_itself(said):
    assert said("会议改到 03:30。") == "ㄏㄨㄟ4ㄧ4ㄍㄞ3ㄉㄠ4ㄙㄢ1ㄉ言3ㄙㄢ1ㄕ十2ㄈㄣ1."
    assert said("改email到会") == "ㄍㄞ3 ˈimˌAl ㄉㄠ4ㄏㄨㄟ4"


def test_marks_without_a_sound_cost_nothing(said):
    assert said("《会议》“改”到【下午】！") == 'ㄏㄨㄟ4ㄧ4"ㄍㄞ3"ㄉㄠ4ㄒㄧㄚ4ㄨ3!'
    assert said("photos、ten") == "fˈOTOz, tˈɛn"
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
    for text in ("The photos take ten minutes, 3:30!", "会议改到 03:30。"):
        assert {i for part in said.pack.ids(text) for i in part} <= known
