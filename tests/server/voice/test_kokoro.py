"""The voice that is made on this Mac: the server's side against a stand-in for the program, and the sandbox it runs in."""
import asyncio
import base64
import os
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from server.services.voice import kokoro

ROOT = Path(__file__).resolve().parents[3]
MOUTH = ROOT / "packaging" / "listen" / "mouth"
macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="the macOS sandbox is macOS only")

#: Speaks the program's protocol: one sample for each sound. The first sound says what goes wrong, by the pack below.
STAND_IN = """#!{python}
import struct, sys, time, os
log = open({log!r}, "a"); log.write("start " + " ".join(sys.argv[1:]) + "\\n"); log.flush()
while head := sys.stdin.buffer.read(12):
    number, count, speed = struct.unpack("<IIf", head)
    ids = struct.unpack("<%di" % count, sys.stdin.buffer.read(4 * count))
    log.write("said %d %.2f\\n" % (count, speed)); log.flush()
    if 1 in ids: os._exit(3)
    if 2 in ids: time.sleep(60)
    if 3 in ids: ids = ()
    while 4 in ids and not os.path.exists(log.name + ".go"): time.sleep(0.01)
    if 5 in ids: sys.stdout.buffer.write(struct.pack("<II", number, 2**32 - 1)); sys.stdout.buffer.flush(); time.sleep(60)
    if 6 in ids: sys.stdout.buffer.write(struct.pack("<IIh", number + 7, 1, 0))
    if 11 in ids: sys.stdout.buffer.write(struct.pack("<II", number + 7, 1) + bytes(4000000))
    sys.stdout.buffer.write(struct.pack("<II%dh" % len(ids), number, len(ids), *ids)); sys.stdout.buffer.flush()
"""


@pytest.fixture
async def mouth(monkeypatch, tmp_path):
    """Its pack knows some words by one sound each: 1 falls, 2 hangs, 3 cannot be made, 4 waits for `go`, 5 says that more is to come
    than speech can be, 6 answers something else first, 11 the same and goes on without end."""
    pack, program = tmp_path / "voice", tmp_path / "program"
    pack.mkdir()
    program.mkdir()
    signs = ["x", "y", "z", "w", "u", "v", "a", "b", ".", " ", "c"]
    (pack / "tokens.txt").write_text("".join(f"{c} {i}\n" for i, c in enumerate(signs, 1)))
    (pack / "lexicon-us-en.txt").write_text("falls x\nhangs y\nfails z\nslow w\nfloods u\nstrays v\npours c\ngood a\nword b\n")
    file = program / "arslan-mouth"
    file.write_text(STAND_IN.format(python=sys.executable, log=str(tmp_path / "log")))
    file.chmod(0o755)
    (program / "mouth.sb").write_text("(version 1)(allow default)")
    monkeypatch.setenv("ARSLAN_MOUTH", str(program))
    monkeypatch.setattr(type(kokoro.MODEL), "folder", property(lambda _self: pack))
    monkeypatch.setattr(kokoro.MODEL, "files", ())
    if sys.platform != "darwin":
        pytest.skip("sandbox-exec is macOS only")
    monkeypatch.setattr(kokoro, "_SENTENCE_S", 60)                   # no limit is met on a slow machine: a test that means one says so
    monkeypatch.setattr(kokoro, "_START_S", 60)
    made = kokoro.Mouth()
    made.log = lambda: (tmp_path / "log").read_text().splitlines() if (tmp_path / "log").exists() else []
    made.go = (tmp_path / "log.go").touch
    yield made
    made.close()
    if made.reader:
        await asyncio.wait({made.reader}, timeout=5)


async def reached(mouth, sentences: int) -> None:
    """Until the program has read that many."""
    while sum(line.startswith("said") for line in mouth.log()) < sentences:
        await asyncio.sleep(0.01)


def clock(monkeypatch) -> list:
    """What is put into it is added to the loop's time: a limit is met without waiting for it."""
    loop, later = asyncio.get_running_loop(), []
    real = loop.time
    monkeypatch.setattr(loop, "time", lambda: real() + sum(later))
    return later


async def heard(mouth, text: str) -> tuple:
    sound = b"".join([base64.b64decode(piece) async for piece in mouth.speak(text)])
    return struct.unpack(f"<{len(sound) // 2}h", sound)


async def test_a_sentence_comes_back_as_sound_and_the_program_stays(mouth):
    assert await heard(mouth, "Good word.") == (7, 10, 8, 9)
    assert not mouth.can_say("\u597d\u3002")                         # another language is on the screen
    assert await heard(mouth, "Word.") == (8, 9)
    assert [line.split()[0] for line in mouth.log()] == ["start", "said", "said"]
    assert mouth.log()[0].split()[-1] == "14"


def test_the_window_offers_the_same_voices_in_the_same_order():
    """A name the server does not know would be the first voice again, without a word."""
    offered = re.findall(r"\{ id: '(\w+)', accent: '(\w+)' \}", (ROOT / "web" / "src" / "lib" / "callModels.ts").read_text())
    assert [name for name, _ in offered] == list(kokoro.VOICES)
    assert [accent for _, accent in offered] == ["american" if name[0] == "a" else "british" for name in kokoro.VOICES]


async def test_each_voice_has_its_own_place_and_pace(mouth):
    for name, (speaker, speed) in kokoro.VOICES.items():
        one = kokoro.Mouth(name)
        assert await heard(one, "good") == (7,)
        assert mouth.log()[-2].split()[-1] == str(speaker) and mouth.log()[-1] == f"said 1 {speed:.2f}"
        one.close()
        await asyncio.wait({one.reader}, timeout=5)


async def test_a_sample_is_one_sentence_of_that_voice_and_its_program_ends(mouth, monkeypatch):
    real, made = kokoro.Mouth, []
    monkeypatch.setattr(kokoro, "SAMPLE", "Good word.")
    monkeypatch.setattr(kokoro, "Mouth", lambda voice: made.append(real(voice)) or made[0])
    assert struct.unpack("<4h", await kokoro.sample("bm_george")) == (7, 10, 8, 9)
    assert mouth.log()[0].split()[-1] == "26" and kokoro._sample is None
    ended, _ = await asyncio.wait({made[0].reader}, timeout=5)
    assert ended and made[0].process is None


async def test_the_next_sample_and_a_call_that_begins_end_the_one_before(mouth, monkeypatch, wdb):
    from server.services.voice import call as calls
    monkeypatch.setattr(kokoro, "SAMPLE", "hangs")
    first = asyncio.create_task(kokoro.sample("am_fenrir"))
    while not mouth.log():
        await asyncio.sleep(0.01)
    second = asyncio.create_task(kokoro.sample("am_michael"))
    with pytest.raises(kokoro.Failed):
        await asyncio.wait_for(first, 3)
    while sum(line.startswith("said") for line in mouth.log()) < 2:
        await asyncio.sleep(0.01)
    assert not second.done()
    call = await calls.begin("c-1", "call-1", "zh-CN")
    with pytest.raises(kokoro.Failed):
        await asyncio.wait_for(second, 3)
    call.close()


async def test_settings_gets_a_sample_but_never_during_a_call_or_without_the_voice(mouth, monkeypatch, client):
    from server.services.voice import call as calls
    here = [False]
    monkeypatch.setattr(kokoro, "SAMPLE", "Good word.")
    monkeypatch.setattr(kokoro, "usable", lambda _lang: here[0])

    async def ask(voice):
        return await client.post("/api/v1/voice/mouth/sample", json={"voice": voice})
    assert (await ask("bm_daniel")).status_code == 409
    here[0] = True
    assert base64.b64decode((await ask("bm_daniel")).json()["pcm"]) == struct.pack("<4h", 7, 10, 8, 9)
    assert (await ask("nobody")).status_code == 422
    monkeypatch.setattr(kokoro, "SAMPLE", "falls")
    assert (await ask("bm_daniel")).status_code == 503
    (kokoro.MODEL.folder / "tokens.txt").write_text("no number\n")
    assert (await ask("bm_daniel")).status_code == 503
    (kokoro.MODEL.folder / "tokens.txt").unlink()
    assert (await ask("bm_daniel")).status_code == 503
    monkeypatch.setattr(calls, "_call", object())
    assert (await ask("bm_daniel")).status_code == 409


async def test_a_sample_he_asked_for_while_a_call_was_beginning_ends_too(mouth, monkeypatch, wdb):
    from server.services.voice import call as calls
    monkeypatch.setattr(kokoro, "SAMPLE", "hangs")
    samples = []

    async def slowly(_lang):
        samples.append(asyncio.create_task(kokoro.sample("am_michael")))
        while not mouth.log():
            await asyncio.sleep(0.01)
        return None, None
    monkeypatch.setattr(calls, "_voice", slowly)
    call = await calls.begin("c-1", "call-1", "zh-CN")
    with pytest.raises(kokoro.Failed):
        await asyncio.wait_for(samples[0], 3)
    call.close()


async def test_no_word_of_it_reaches_the_program(mouth):
    await heard(mouth, "Good word.")
    assert "ood" not in " ".join(mouth.log())


@pytest.mark.parametrize("text", ["It falls", "Zorblax"])
async def test_a_word_without_a_sound_is_never_passed_on(mouth, text):
    assert not mouth.can_say(text) and mouth.can_say("Good word.")
    with pytest.raises(kokoro.Failed):
        await heard(mouth, text)
    assert mouth.log() == []


@pytest.mark.parametrize("bad", ["falls", "hangs", "fails", "floods", "strays", "pours"])
async def test_after_a_fault_the_next_sentence_is_spoken_all_the_same(mouth, monkeypatch, bad):
    later = clock(monkeypatch)
    sentence = asyncio.create_task(heard(mouth, bad))
    if bad == "hangs":
        await reached(mouth, 1)
        later.append(1000)
    with pytest.raises(kokoro.Failed) as failed:
        await sentence
    assert failed.value.slow == (bad == "hangs")                     # only then he has waited its time already
    assert await heard(mouth, "good") == (7,)
    assert sum(line.startswith("start") for line in mouth.log()) == (1 if bad == "fails" else 2)


@pytest.mark.parametrize("bad", ["falls", "strays", "pours"])
async def test_a_program_that_fell_leaves_nothing_behind(mouth, bad):
    """Neither its reader nor the open end of its output, whatever it still had to say."""
    await mouth.warm()
    fallen, reader = mouth.process, mouth.reader
    with pytest.raises(kokoro.Failed):
        await heard(mouth, bad)
    done, _ = await asyncio.wait({reader}, timeout=5)
    assert done and fallen.returncode is not None and fallen.stdout.at_eof()


async def test_a_long_sentence_he_stopped_does_not_make_him_wait_for_a_program_that_hangs(mouth, monkeypatch):
    monkeypatch.setattr(kokoro, "_OWED", 3)
    await heard(mouth, "good")
    stopped = asyncio.create_task(heard(mouth, "hangs word word"))
    await reached(mouth, 2)
    stopped.cancel()
    assert await asyncio.wait_for(heard(mouth, "good"), 30) == (7,)  # well before its limit
    assert sum(line.startswith("start") for line in mouth.log()) == 2


async def test_one_he_stopped_while_it_was_made_leaves_nothing_in_the_next(mouth):
    await heard(mouth, "good")
    stopped = asyncio.create_task(heard(mouth, "slow slow slow"))
    await reached(mouth, 2)
    stopped.cancel()
    mouth.go()
    assert await heard(mouth, "good word") == (7, 10, 8)


async def test_the_program_goes_with_the_call(mouth):
    await mouth.warm()
    process = mouth.process
    mouth.close()
    assert await asyncio.wait_for(process.wait(), 5) != 0
    with pytest.raises(kokoro.Failed):
        await heard(mouth, "good")


async def test_hung_up_while_it_starts_it_does_not_stay(mouth, monkeypatch):
    real, begun = asyncio.create_subprocess_exec, []

    async def start(*args, **options):
        begun.append(await real(*args, **options))
        mouth.close()
        return begun[0]
    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    with pytest.raises(kokoro.Failed):
        await mouth.warm()
    assert await asyncio.wait_for(begun[0].wait(), 5) != 0


async def test_it_always_runs_under_the_rules_beside_it_and_gets_nothing_of_the_servers_environment(mouth, monkeypatch, tmp_path):
    monkeypatch.setenv("ARSLAN_HIS_KEY", "his")
    his, folder = Path(os.path.realpath(tmp_path)) / "his", kokoro.program()
    his.write_text("his")
    (folder / "mouth.sb").write_text(f'(version 1)(allow default)(deny file-read-data (literal "{his}"))')
    program = folder / "arslan-mouth"
    program.write_text(program.read_text().replace("while head", f"""try:
    open({str(his)!r})
    log.write("reads it\\n")
except OSError:
    log.write("refused\\n")
log.write("a key of the server's: %s\\n" % ("ARSLAN_HIS_KEY" in os.environ))
while head""", 1))
    await heard(mouth, "good")
    assert mouth.log()[1:3] == ["refused", "a key of the server's: False"]


async def test_the_time_for_a_sentence_counts_what_is_still_made_of_the_one_he_stopped(mouth, monkeypatch):
    """The program finishes what it began. Else one long sentence he stops costs him the voice for the rest of the call."""
    later = clock(monkeypatch)
    monkeypatch.setattr(kokoro, "_SOUND_S", 100)
    await heard(mouth, "good")
    stopped = asyncio.create_task(heard(mouth, "slow good word good word"))
    await reached(mouth, 2)
    stopped.cancel()
    monkeypatch.setattr(kokoro, "_SENTENCE_S", 0)
    behind = asyncio.create_task(heard(mouth, "good"))               # 100 s of its own, and more for what is still made
    while len(mouth.asked) < 2:
        await asyncio.sleep(0)
    later.append(300)
    await asyncio.sleep(0.01)
    mouth.go()
    assert await behind == (7,) and sum(line.startswith("start") for line in mouth.log()) == 1


def test_it_is_used_only_when_it_is_here_and_for_its_language(monkeypatch, tmp_path):
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path / "data"))
    fits = [True]
    monkeypatch.setattr(kokoro.MODEL, "fits", lambda: fits[0])
    assert not kokoro.usable("en-US")                                # nothing downloaded
    monkeypatch.setattr(kokoro.MODEL, "files", ())
    assert kokoro.usable("en-US") and kokoro.usable("en-GB") and not kokoro.usable("zh-CN")
    fits[0] = False                                                  # his data came from another Mac
    assert not kokoro.usable("en-US")


@pytest.mark.parametrize(("needs", "fits"), [("11.0", True), ("14.0", True), ("14.4", True), ("14.10", False), ("15.0", False),
                                             (None, False)])
def test_no_mac_below_what_its_library_needs_is_offered_it(monkeypatch, tmp_path, needs, fits):
    from server.services.voice import pinned
    monkeypatch.setattr(pinned.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(pinned.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(pinned.platform, "mac_ver", lambda: ("14.4.1", ("", "", ""), "arm64"))
    monkeypatch.setattr(pinned.os, "sysconf", lambda name: 1 << 20)
    monkeypatch.setenv("ARSLAN_MOUTH", str(tmp_path))
    (tmp_path / "arslan-mouth").touch(0o755)
    if needs:
        (tmp_path / "macos").write_text(needs + "\n")
    assert kokoro.MODEL.fits() is fits
    (tmp_path / "arslan-mouth").unlink()
    assert not kokoro.MODEL.fits()                                   # nor one without the program


def test_every_file_is_pinned_at_one_revision():
    assert re.search(r"/resolve/[0-9a-f]{40}/$", kokoro.MODEL.base) and kokoro.MODEL.base.startswith("https://")
    assert all(re.fullmatch(r"[0-9a-f]{64}", file.sha256) and file.bytes for file in kokoro.MODEL.files)
    assert not any("espeak" in file.name for file in kokoro.MODEL.files)


PROBE = r"""
#include <arpa/inet.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <servers/bootstrap.h>
#include <sys/socket.h>
#include <sys/sysctl.h>
#include <sys/un.h>
#include <unistd.h>
int main(int c, char **v) {
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(atoi(v[1])), .sin_addr.s_addr = htonl(0x7f000001)};
    int s = socket(AF_INET, SOCK_STREAM, 0);
    printf("pack %d\n", open(v[2], O_RDONLY) >= 0);
    printf("connect %d\n", s >= 0 && !connect(s, (void *)&to, sizeof to));
    struct sockaddr_un log = {.sun_family = AF_UNIX, .sun_path = "/private/var/run/syslog"};
    mach_port_t service = 0;
    printf("system log %d\n", !connect(socket(AF_UNIX, SOCK_DGRAM, 0), (void *)&log, sizeof log));
    printf("trustd %d\n", !bootstrap_look_up(bootstrap_port, "com.apple.trustd.agent", &service));
    static char args_of[1 << 20];
    size_t size = sizeof args_of;
    printf("others %d\n", !sysctl((int[]){CTL_KERN, KERN_PROCARGS2, getppid()}, 3, args_of, &size, NULL, 0));
    printf("read %d\n", open(v[3], O_RDONLY) >= 0);
    printf("write %d\n", open(v[4], O_WRONLY | O_CREAT, 0600) >= 0);
    printf("write in pack %d\n", open(v[2], O_WRONLY) >= 0);
    fflush(stdout);
    pid_t p = fork();
    if (p == 0) _exit(0);
    printf("fork %d\n", p > 0);
    fflush(stdout);
    execl("/bin/echo", "echo", "start 1", (char *)0);
    printf("start 0\n");
    return c * 0;
}
"""


def test_the_rules_of_its_sandbox_are_these():
    """The tries below cannot find every way to widen them, so a change of a rule is made here as well, on purpose."""
    rules = " ".join(line for line in (MOUTH / "mouth.sb").read_text().splitlines() if not line.startswith(";"))
    assert rules.split() == """
        (version 1) (deny default)
        (allow process-exec (literal (string-append (param "MOUTH") "/arslan-mouth")))
        (allow file-read* file-map-executable (subpath (param "MOUTH")) (subpath "/System/Library") (subpath "/usr/lib")
          (subpath "/System/Volumes/Preboot/Cryptexes/OS"))
        (allow file-read* (subpath (param "PACK")) (literal "/") (literal "/dev/null") (literal "/dev/urandom"))
        (deny process-info*) (allow process-info* (target self))
        (allow sysctl-read) (deny sysctl-read (sysctl-name-prefix "kern.proc"))
    """.split()


@macos_only
@pytest.mark.macos
def test_its_sandbox_lets_it_read_the_voice_and_nothing_else(tmp_path):
    tmp_path = Path(os.path.realpath(tmp_path))
    program, pack = tmp_path / "program", tmp_path / "voice"
    program.mkdir()
    pack.mkdir()
    (pack / "model.onnx").write_text("m")
    (tmp_path / "secret").write_text("his")
    (tmp_path / "probe.c").write_text(PROBE)
    subprocess.run(["clang", "-o", program / "arslan-mouth", tmp_path / "probe.c"], check=True)
    with socket.create_server(("127.0.0.1", 0)) as server:
        args = [program / "arslan-mouth", str(server.getsockname()[1]), pack / "model.onnx", tmp_path / "secret", tmp_path / "written"]
        free = subprocess.run(args, capture_output=True, text=True).stdout.split("\n")
        assert {"connect 1", "system log 1", "trustd 1", "others 1", "read 1", "write 1", "fork 1", "start 1"} <= set(free)       # the probe itself can
        (tmp_path / "written").unlink()
        ran = subprocess.run(["/usr/bin/sandbox-exec", "-D", f"MOUTH={program}", "-D", f"PACK={pack}", "-f", MOUTH / "mouth.sb", *args],
                             capture_output=True, text=True)
    assert ran.stdout.split("\n")[:-1] == ["pack 1", "connect 0", "system log 0", "trustd 0", "others 0", "read 0", "write 0",
                                           "write in pack 0", "fork 0", "start 0"], ran.stderr


async def test_the_window_asks_for_it_and_nothing_is_fetched_before_his_press(client, monkeypatch, tmp_path):
    import httpx

    from server.services.voice import pinned
    asked = []

    def host(request):
        asked.append(str(request.url))
        return httpx.Response(404)
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pinned, "_transport", httpx.MockTransport(host))
    monkeypatch.setattr(pinned, "_WAITS_S", ())
    monkeypatch.setattr(kokoro.MODEL, "fits", lambda: True)
    monkeypatch.setattr(kokoro.MODEL, "task", None)
    monkeypatch.setattr(kokoro.MODEL, "why", None)
    said = (await client.get("/api/v1/voice/mouth")).json()
    assert said == {"state": "absent", "done": 0, "total": 359_719_088, "why": None} and asked == []
    assert (await client.post("/api/v1/voice/mouth")).json()["state"] == "downloading"
    await asyncio.wait_for(asyncio.wait({kokoro.MODEL.task}), 10)
    assert asked == [kokoro.MODEL.base + "tokens.txt"]
    assert (await client.delete("/api/v1/voice/mouth")).json() == said
