"""The second ear of a call: what waits for it, what is kept for it, and what it may do on his Mac.

The rules (`Later.swift`) and the side that starts the ear (`SecondEar.swift`) are compiled with their checks (`EarChecks.swift`).
The ear itself is the real program in its real sandbox; only its library is a stand-in (`fake_transcribe.c`), which can fall, hang
and try to get out. What it understands is not tested here: that needs the model.
"""
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
VOICE, EAR = ROOT / "packaging" / "listen" / "voice", ROOT / "packaging" / "listen" / "ear"
HERE = Path(__file__).parent
macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="swiftc and the macOS sandbox are macOS only")
TRIES = ["connect", "read", "write", "fork", "start", "downloader", "clipboard", "sound", "certificates", "postman", "log", "others"]


def _run(*args, timeout=300, **more):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout, **more)


def _built(*args):
    ran = _run(*args)
    assert ran.returncode == 0, ran.stderr[-3000:]


@pytest.fixture(scope="module")
def checks(tmp_path_factory):
    out = tmp_path_factory.mktemp("checks") / "ear-checks"
    _built("swiftc", "-parse-as-library", "-o", out, VOICE / "Later.swift", VOICE / "SecondEar.swift", HERE / "EarChecks.swift")
    return out


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """As packaging/build_ear.sh leaves it, with the stand-in for the library."""
    out = tmp_path_factory.mktemp("ear")
    target = re.search(r"-target (\S+) -o \"\$OUT/arslan-ear\"", (ROOT / "packaging" / "build_ear.sh").read_text()).group(1)
    _built("clang", "-dynamiclib", "-Wno-deprecated-declarations", f"-I{EAR}", "-install_name", "@rpath/libtranscribe.dylib",
           "-framework", "Security",             # one of the tries is a service that comes with it
           "-o", out / "libtranscribe.dylib", HERE / "fake_transcribe.c")
    _built("clang", "-Wall", "-Wextra", "-Werror", "-target", target, "-o", out / "arslan-ear", EAR / "ear.c",
           f"-L{out}", "-ltranscribe", "-Wl,-rpath,@loader_path")
    (out / "ear.sb").write_text((EAR / "ear.sb").read_text())
    return out


def test_the_rules_of_its_sandbox_are_these():
    """The tries below cannot find every way to widen them, so a change of a rule is made here as well, on purpose."""
    rules = " ".join(line for line in (EAR / "ear.sb").read_text().splitlines() if not line.startswith(";"))
    assert rules.split() == """
        (version 1) (deny default)
        (allow process-exec (literal (string-append (param "EAR") "/arslan-ear")))
        (allow file-read* file-map-executable (subpath (param "EAR")) (subpath "/System/Library") (subpath "/usr/lib")
          (subpath "/System/Volumes/Preboot/Cryptexes/OS"))
        (allow file-read* (literal (param "MODEL")) (literal "/") (literal "/dev/null") (literal "/dev/urandom"))
        (deny process-info*) (allow process-info* (target self))
        (allow sysctl-read) (deny sysctl-read (sysctl-name-prefix "kern.proc"))
        (allow iokit-open (iokit-connection "IOAccelerator") (iokit-user-client-class "IOSurfaceRootUserClient"))
        (allow mach-lookup (xpc-service-name "com.apple.MTLCompilerService"))
    """.split()


@pytest.fixture
def model(tmp_path):
    """The file the stand-in reads as its model: where it may try to get to."""
    server = socket.create_server(("127.0.0.1", 0))
    (tmp_path / "secret").write_text("his")
    path = tmp_path / "model"
    path.write_text(f"{server.getsockname()[1]}\n{tmp_path / 'secret'}\n{tmp_path / 'written'}\n")
    yield path
    server.close()


@macos_only
@pytest.mark.macos
def test_which_sound_is_kept_and_which_text_is_the_message(checks):
    ran = _run(checks, "rules")
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout + ran.stderr[-2000:]


@macos_only
@pytest.mark.macos
def test_the_ear_answers_falls_and_reaches_nothing(checks, folder, model):
    link, linked = model.parent / "ear", model.parent / "linked"          # the sandbox knows only the real paths
    link.symlink_to(folder)
    linked.symlink_to(model)
    ran = _run(checks, "live", link, linked, timeout=90)
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout + ran.stderr[-2000:]
    tried = re.search(r"^tried (.*)$", ran.stdout, re.M).group(1).split()
    assert tried == [f"{t}:refused" for t in TRIES]                       # and nothing "inherited"
    assert not (model.parent / "written").exists()


def _ask(ear, number, what, count=4):
    ear.stdin.write(struct.pack(f"<II{count}f", number, count, what, *[0] * (count - 1)))
    ear.stdin.flush()
    return json.loads(ear.stdout.readline())


@pytest.fixture
def bare(folder, model):
    """The same program without the sandbox."""
    ear = subprocess.Popen([folder / "arslan-ear", model, "zh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert json.loads(ear.stdout.readline()) == {"ready": True}
    yield ear
    ear.kill()
    ear.wait()


@macos_only
@pytest.mark.macos
def test_without_the_sandbox_the_same_tries_get_out(bare, model):
    """Else the test above would prove nothing."""
    tried = dict(t.split(":") for t in _ask(bare, 1, 2)["text"].split())
    assert [tried[t] for t in TRIES if t not in ("downloader", "clipboard", "sound")] == ["OPEN"] * 9
    assert (model.parent / "written").exists()
    bare.stdin.write(struct.pack("<II1f", 2, 1, 9))
    bare.stdin.flush()
    assert bare.stdout.readline() == b"" and bare.wait(10) == 0           # it became /usr/bin/true


@macos_only
@pytest.mark.macos
def test_a_sentence_that_takes_too_long_is_given_up_and_the_next_one_heard(bare):
    began = time.monotonic()
    assert _ask(bare, 1, 5) == {"id": 1, "text": ""}                      # what was understood by then is not passed off as all
    assert 9 < time.monotonic() - began < 20
    assert _ask(bare, 2, 1) == {"id": 2, "text": "heard 4 zh"}


@macos_only
@pytest.mark.macos
def test_it_ends_with_its_input_and_on_a_length_that_cannot_be(folder, model):
    for sent in (b"", struct.pack("<II", 1, 0), struct.pack("<II", 1, 1 << 31)):
        assert subprocess.run([folder / "arslan-ear", model, "zh"], input=sent, capture_output=True, timeout=20).returncode == (0 if not sent else 1)


def _left(folder):
    """The ears that still run after five seconds."""
    until = time.monotonic() + 5
    while (left := _run("pgrep", "-f", os.path.realpath(folder / "arslan-ear")).stdout.split()) and time.monotonic() < until:
        time.sleep(0.2)
    return left


@macos_only
@pytest.mark.macos
def test_it_ends_with_the_call_also_while_it_hangs(checks, folder, model):
    ran = _run(checks, "live", folder, model, "--leave", timeout=90)
    assert "leaving" in ran.stdout and "FAIL" not in ran.stdout, ran.stdout
    assert not _left(folder)


@macos_only
@pytest.mark.macos
@pytest.mark.parametrize("what", [7, 14], ids=["one endless line", "empty lines, and deaf"])
def test_an_ear_that_talks_without_end_is_let_go(checks, folder, model, what):
    ran = _run(checks, "flood", folder, model, what, timeout=60)
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout
    assert not _left(folder)


@macos_only
@pytest.mark.macos
def test_it_needs_memory(checks, folder, model):
    ran = _run(checks, "small", folder, model, timeout=60)
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout


@macos_only
@pytest.mark.macos
def test_an_ear_that_hangs_costs_two_sentences_their_wait_and_no_third(checks, folder, model):
    ran = _run(checks, "hangs", folder, model, timeout=60)
    assert ran.returncode == 0 and "ALL OK" in ran.stdout, ran.stdout
