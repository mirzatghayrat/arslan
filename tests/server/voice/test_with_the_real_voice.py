"""What the real word lists of the voice can say: run where the voice is, with ARSLAN_VOICE_PACK=<its folder>; CI has none of it.
spoken_en.txt is the fixed set the counts in docs/specs/2026-12-23-voice.md were made with."""
import os
from pathlib import Path

import pytest

from server.services import runtime_messages
from server.services.voice import kokoro
from server.services.voice.sounds import Sounds

PACK = os.environ.get("ARSLAN_VOICE_PACK", "")
pytestmark = pytest.mark.skipif(not PACK, reason="the voice is a download of 360 MB")


@pytest.fixture(scope="module")
def sounds():
    return Sounds(Path(PACK))


def test_ordinary_english_sentences_have_a_sound(sounds):
    lines = (Path(__file__).parent / "spoken_en.txt").read_text().splitlines()
    assert len([line for line in lines if sounds.ids(line) is None]) <= 1


def test_what_a_voice_says_when_he_picks_it_has_a_sound(sounds):
    assert sounds.ids(kokoro.SAMPLE) is not None


def test_every_line_of_the_app_itself_has_a_sound(sounds):
    keys = [key for key in runtime_messages.MESSAGES["en"] if key.startswith("voice_")]
    assert len(keys) >= 4
    assert not [key for key in keys if sounds.ids(runtime_messages.render(key, "en", goal="the report")) is None]
