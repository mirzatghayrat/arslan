"""The voice helper's three rule books: what is played (order, stopping, his words over Arslan's, a change of the audio
device), what is heard (nothing while he is muted, never Arslan's own sound), and when the engine is opened again.

The helper itself opens a microphone, so no test runs it. What decides is in `Mouth.swift`, `Hearing.swift` and
`Openings.swift`, which know nothing of the microphone: they are compiled here with their checks (`MouthChecks.swift`)
and run in memory. The helper as a whole is type-checked against the oldest macOS its build line names, which no other
check does.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "packaging" / "listen" / "voice"
RULES = [HELPER / n for n in ("Mouth.swift", "Hearing.swift", "Openings.swift")]
macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="AVFoundation and swiftc are macOS only")


def _run(*args, timeout=300):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)


@pytest.fixture(scope="module")
def checks(tmp_path_factory):
    out = tmp_path_factory.mktemp("mouth") / "mouth-checks"
    built = _run("swiftc", "-parse-as-library", "-o", out, *RULES, Path(__file__).with_name("MouthChecks.swift"))
    assert built.returncode == 0, built.stderr[-3000:]
    return out


@pytest.mark.macos
@macos_only
def test_what_is_played_and_what_is_heard(checks):
    ran = _run(checks, timeout=120)
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout + ran.stderr[-2000:]


@pytest.mark.macos
@macos_only
def test_the_macs_own_voice_is_made_into_memory(checks):
    ran = _run(checks, "--system-voice", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr[-2000:]


@pytest.mark.macos
@macos_only
def test_a_fault_the_audio_system_raises_ends_the_helper_in_words(checks):
    ran = _run(checks, "--raise", timeout=60)
    assert ran.returncode == 7 and "in words: " in ran.stdout, ran.stdout + ran.stderr[-2000:]
    assert "endInWords {" in (HELPER / "main.swift").read_text()


def test_the_helper_and_the_shell_agree_on_what_counts_as_his_voice():
    here = re.search(r"static let voice: Float = ([\d.]+)", (HELPER / "Hearing.swift").read_text())
    there = re.search(r"VOICE_PEAK_THRESHOLD: f32 = ([\d.]+)", (ROOT / "desktop/src-tauri/src/endpoint.rs").read_text())
    assert here and there and here.group(1) == there.group(1)


@pytest.mark.macos
@macos_only
def test_the_helper_compiles_for_the_oldest_macos_its_build_line_names():
    line = re.search(r"swiftc -O -target (\S+) -o \"\$TAURI/binaries/listen/arslan-voice\" (.*)",
                     (ROOT / "packaging" / "build_dmg.sh").read_text())
    assert line, "build_dmg.sh does not build arslan-voice with a -target"
    named = sorted(Path(p).name for p in re.findall(r'"\$HERE/listen/voice/([^"]+)"', line.group(2)))
    assert named == sorted(p.name for p in HELPER.glob("*.swift")), "the build line and the folder differ"
    checked = _run("swiftc", "-typecheck", "-target", line.group(1), *(HELPER / n for n in named))
    assert checked.returncode == 0, checked.stderr[-3000:]
