"""The download of the second ear's model, against a stand-in for the server that has it: nothing without his press, nothing
under its name that is not the pinned file, and nothing fetched twice."""
import asyncio
import errno
import hashlib
import re
from collections import namedtuple
from pathlib import Path

import httpx
import pytest

from server.services.voice import ear_model, pinned
from server.services.voice.pinned import File

FILE = bytes(range(256)) * 40
MODEL = ear_model.MODEL
NAME = MODEL.files[0].name
URL = MODEL.base + NAME
PART = f"{NAME}.{hashlib.sha256(FILE).hexdigest()[:8]}.part"
ROOT = Path(__file__).resolve().parents[3]


class Host:
    """Sends the file, whole or from where it is asked. `breaks`: after so many bytes of an answer, one entry an answer.
    `says`: headers in the place of the right ones (None: left out). `moves`: where it sends him on to first."""
    def __init__(self):
        self.file, self.asked, self.breaks, self.ranges, self.waits, self.sent, self.off = FILE, [], [], True, None, 0, 0
        self.says, self.moves = {}, None

    def __call__(self, request):
        self.asked.append(request.headers.get("range"))
        self.request = request
        if self.moves is not None and str(request.url) == URL:
            return httpx.Response(302, headers={"location": self.moves})
        start = int(re.fullmatch(r"bytes=(\d+)-", self.asked[-1])[1]) if self.asked[-1] and self.ranges else 0
        ends = self.breaks.pop(0) if self.breaks else None

        async def pieces():
            sent = 0
            for at in range(start, len(self.file), 1000):
                if ends is not None and sent >= ends:
                    raise httpx.ReadError("gone")
                if self.waits is not None and sent:
                    await self.waits.wait()
                yield self.file[at:at + 1000]
                sent += 1000
                self.sent += 1000
        part = self.asked[-1] and self.ranges
        headers = {"content-length": str(len(self.file) - start)} | (
            {"content-range": f"bytes {start + self.off}-{len(self.file) - 1}/{len(self.file)}"} if part else {}) | self.says
        return httpx.Response(206 if part else 200, headers={k: v for k, v in headers.items() if v is not None}, content=pieces())


@pytest.fixture
def host(monkeypatch, tmp_path):
    host = Host()
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(pinned, "_transport", httpx.MockTransport(host))
    monkeypatch.setattr(pinned, "_WAITS_S", (0, 0, 0))
    for name, value in {"files": (File(NAME, len(FILE), hashlib.sha256(FILE).hexdigest()),), "total": len(FILE),
                        "fits": lambda: True, "task": None, "why": None, "done": 0}.items():
        monkeypatch.setattr(MODEL, name, value)
    host.folder = tmp_path / "hearing"
    return host


async def _until(seen):
    async with asyncio.timeout(10):
        while not seen():
            await asyncio.sleep(0.005)


async def _over():
    await asyncio.wait_for(asyncio.wait({MODEL.task}), 10)
    return MODEL.status()


def _there(host):
    return sorted(p.name for p in host.folder.iterdir()) if host.folder.exists() else []


async def test_nothing_goes_out_before_his_press_and_then_it_is_there(host):
    assert MODEL.status() == {"state": "absent", "done": 0, "total": len(FILE), "why": None} and host.asked == []
    MODEL.start()
    assert MODEL.status()["state"] == "downloading"
    assert await _over() == {"state": "ready", "done": len(FILE), "total": len(FILE), "why": None}
    assert (host.folder / NAME).read_bytes() == FILE and _there(host) == [NAME]
    assert str(host.request.url) == URL and host.request.headers["user-agent"] == "Arslan"
    MODEL.start()                                                 # there already
    assert host.asked == [None] and MODEL.status()["state"] == "ready"


async def test_two_presses_are_one_download(host):
    host.waits = asyncio.Event()
    MODEL.start()
    first = MODEL.task
    await _until(lambda: MODEL.status()["done"])
    MODEL.start()
    assert MODEL.task is first and MODEL.status()["done"] == 1000
    host.waits.set()
    assert (await _over())["state"] == "ready" and host.asked == [None]


async def test_a_connection_that_breaks_is_gone_on_with_by_itself(host):
    host.breaks = [3000, 0, 0, 2000]                                  # twice with nothing new, then on again
    MODEL.start()
    assert (await _over())["state"] == "ready"
    assert host.asked == [None, "bytes=3000-", "bytes=3000-", "bytes=3000-", "bytes=5000-"]
    assert (host.folder / NAME).read_bytes() == FILE


async def test_when_it_stays_away_he_goes_on_with_what_is_there(host, monkeypatch):
    host.breaks = [3000, 0, 0, 0]
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": 3000, "total": len(FILE), "why": "network"}
    assert _there(host) == [PART]                 # the shell does not see it
    monkeypatch.setattr(MODEL, "why", None)                      # the app was started again meanwhile
    monkeypatch.setattr(MODEL, "task", None)
    assert MODEL.status() == {"state": "stopped", "done": 3000, "total": len(FILE), "why": None} and len(host.asked) == 4
    MODEL.start()
    assert (await _over())["state"] == "ready" and host.asked[-1] == "bytes=3000-"


async def test_another_part_than_asked_for_is_not_written(host):
    host.breaks, host.off = [3000], 1
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": 3000, "total": len(FILE), "why": "network"}
    assert (host.folder / PART).read_bytes() == FILE[:3000] and len(host.asked) == 4


async def test_a_host_that_begins_again_is_taken_from_the_start(host):
    host.breaks, host.ranges = [3000], False
    MODEL.start()
    assert (await _over())["state"] == "ready" and (host.folder / NAME).read_bytes() == FILE


async def test_a_host_that_always_begins_again_and_breaks_is_given_up(host):
    host.breaks, host.ranges = [3000, *[1000, 2000] * 25], False
    MODEL.start()
    assert (await _over())["why"] == "network" and len(host.asked) == 4


async def test_only_the_pinned_file_gets_the_name(host):
    host.file = FILE[:-1] + b"!"
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": 0, "total": len(FILE), "why": "wrong"} and _there(host) == []


async def test_it_has_its_name_only_after_the_check(host, monkeypatch):
    """The shell starts the ear by the name and the size: a wrong one with it for a moment could be opened."""
    right, seen = pinned._right, []
    monkeypatch.setattr(pinned, "_right", lambda *file: seen.append(_there(host)) or right(*file))
    MODEL.start()
    assert (await _over())["state"] == "ready" and seen == [[PART]]


async def test_what_an_earlier_pin_left_is_not_gone_on_with_and_goes(host, monkeypatch):
    """A part of the old file is a wrong beginning for the new one, and a file that no pin names would stay on his disk."""
    his = host.folder.parent / "his notes"
    his.write_bytes(b"his")
    (host.folder / "a folder").mkdir(parents=True)
    (host.folder / "a folder" / "inside").write_bytes(b"in")
    for name in (NAME + ".part", f"{NAME}.00000000.part", "lexicon-old.txt"):
        (host.folder / name).write_bytes(b"old" * 1000)
    (host.folder / "a link").symlink_to(his)
    assert MODEL.status()["state"] == "absent"
    MODEL.start()
    assert (await _over())["state"] == "ready" and host.asked == [None]
    assert _there(host) == ["a folder", "a link", NAME]
    (host.folder / "lexicon-old.txt").write_bytes(b"old")
    await MODEL.remove()
    assert _there(host) == ["a folder", "a link"] and his.read_bytes() == b"his" and (host.folder / "a folder" / "inside").exists()


async def test_nothing_is_cleared_away_where_a_link_leads(host):
    """He put a link in the folder's place: what lies there is not ours to judge."""
    elsewhere = host.folder.parent / "his folder"
    elsewhere.mkdir()
    (elsewhere / "his notes").write_bytes(b"his")
    host.folder.symlink_to(elsewhere)
    MODEL.start()
    assert (await _over())["state"] == "ready"
    await MODEL.remove()
    assert _there(host) == ["his notes"]


async def test_a_link_in_the_place_of_the_part_is_not_written_through(host, monkeypatch):
    other = host.folder.parent / "his notes"
    other.write_bytes(b"his")
    host.folder.mkdir()
    (host.folder / PART).symlink_to(other)
    MODEL.start()
    assert (await _over())["state"] == "ready" and other.read_bytes() == b"his" and not (host.folder / NAME).is_symlink()
    await MODEL.remove()
    fetch = MODEL._fetch

    async def put_there_later(*args):
        (host.folder / PART).symlink_to(other)
        await fetch(*args)
    monkeypatch.setattr(MODEL, "_fetch", put_there_later)
    MODEL.start()
    assert (await _over())["why"] == "failed" and other.read_bytes() == b"his"


async def test_one_that_is_longer_than_it_says_does_not_fill_his_disk(host):
    host.file, host.says = FILE * 50, {"content-length": str(len(FILE))}
    MODEL.start()
    assert (await _over())["why"] == "wrong" and _there(host) == [] and host.sent <= len(FILE) + 1000


@pytest.mark.parametrize("page", [b"<html>Sign in to this network</html>", FILE[:-1], FILE * 50], ids=["a page", "shorter", "longer"])
@pytest.mark.parametrize("says", [{}, {"content-length": None}], ids=["", "no length"])
@pytest.mark.parametrize("have", [0, 3000])
async def test_an_answer_that_is_not_the_file_is_not_taken_for_its_beginning(host, page, says, have):
    """The sign-in page of a hotel's network, say. What is there already stays."""
    if have:
        host.folder.mkdir()
        (host.folder / PART).write_bytes(FILE[:have])
    host.file, host.ranges, host.says = page, False, says
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": have, "total": len(FILE), "why": "network"} and host.sent == 0
    host.file, host.ranges, host.says = FILE, True, {}
    MODEL.start()
    assert (await _over())["state"] == "ready" and host.asked[-1] == (f"bytes={have}-" if have else None)


async def test_a_part_of_another_file_is_not_gone_on_with(host):
    host.breaks, host.says = [3000], {"content-range": f"bytes 3000-{len(FILE)}/{len(FILE) + 1}"}
    MODEL.start()
    assert (await _over())["done"] == 3000 and len(host.asked) == 4


@pytest.mark.parametrize("to,state", [("https://elsewhere.example/file", "ready"), ("http://elsewhere.example/file", "stopped")])
async def test_it_is_only_ever_sent_on_to_https(host, to, state):
    host.moves = to
    MODEL.start()
    assert (await _over())["state"] == state and host.request.url.scheme == "https"


async def test_an_error_nobody_thought_of_is_said_too(host, monkeypatch):
    """A SOCKS proxy in the system's settings, say, without the package for it."""
    def refuses(*_a, **_k):
        raise ImportError("socksio")
    monkeypatch.setattr(pinned.httpx, "AsyncClient", refuses)
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": 0, "total": len(FILE), "why": "failed"}


@pytest.mark.parametrize("have", [len(FILE), len(FILE) + 5], ids=["all of it", "too much"])
async def test_what_a_crash_left_is_checked_too(host, have):
    host.folder.mkdir()
    (host.folder / PART).write_bytes((FILE + b"extra")[:have])
    MODEL.start()
    assert (await _over())["state"] == "ready" and host.asked == ([] if have == len(FILE) else [None])


async def test_without_room_nothing_is_asked(host, monkeypatch):
    monkeypatch.setattr(pinned.shutil, "disk_usage", lambda _p: namedtuple("Usage", "free")(pinned.SPARE + len(FILE) - 1))
    MODEL.start()
    assert (await _over())["why"] == "space" and host.asked == []


async def test_a_disk_that_fills_up_meanwhile(host, monkeypatch):
    async def full(_file, _have):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(MODEL, "_fetch", full)
    MODEL.start()
    assert (await _over())["why"] == "space"


@pytest.mark.parametrize("when", ["while it comes", "while it is checked", "stopped", "ready"])
async def test_removed_nothing_of_it_is_left(host, monkeypatch, when):
    if when == "while it comes":
        host.waits = asyncio.Event()
    elif when == "stopped":
        host.breaks = [3000, 0, 0, 0]
    elif when == "while it is checked":
        right, checked = pinned._right, []

        def slow(*file):
            import time
            checked.append(file)
            time.sleep(0.3)
            return right(*file)
        monkeypatch.setattr(pinned, "_right", slow)
    MODEL.start()
    if when.startswith("while"):
        await _until(lambda: MODEL.status()["done"] if when == "while it comes" else checked)
        assert MODEL.status()["state"] == "downloading"
    else:
        await _over()
    await MODEL.remove()
    assert _there(host) == [] and MODEL.status() == {"state": "absent", "done": 0, "total": len(FILE), "why": None}
    await asyncio.sleep(0.4 if when == "while it is checked" else 0)
    assert _there(host) == []


async def test_on_a_mac_that_cannot_run_it_nothing_begins(host, monkeypatch):
    monkeypatch.setattr(MODEL, "fits", lambda: False)
    MODEL.start()
    assert MODEL.status()["state"] == "unfit" and MODEL.task is None


@pytest.mark.parametrize("system,machine,memory,fits", [
    ("Darwin", "arm64", 16 << 30, True), ("Darwin", "arm64", 8 << 30, False), ("Darwin", "x86_64", 64 << 30, False),
    ("Linux", "arm64", 64 << 30, False)])
def test_which_mac_can(monkeypatch, system, machine, memory, fits):
    monkeypatch.setattr(pinned.platform, "system", lambda: system)
    monkeypatch.setattr(pinned.platform, "machine", lambda: machine)
    monkeypatch.setattr(pinned.os, "sysconf", lambda name: {"SC_PAGE_SIZE": 16384, "SC_PHYS_PAGES": memory // 16384}[name])
    assert MODEL.fits() is fits


def test_the_shell_and_the_helper_mean_the_same():
    shell = (ROOT / "desktop/src-tauri/src/voice.rs").read_text("utf-8")
    assert f'"hearing/{NAME}"' in shell and f"MODEL_BYTES: u64 = {MODEL.total:_};" in shell
    helper = (ROOT / "packaging/listen/voice/SecondEar.swift").read_text("utf-8")
    assert f"memory: UInt64 = {ear_model.MEMORY >> 30} << 30" in helper


async def test_the_window_asks_presses_and_removes(host, client):
    said = (await client.get("/api/v1/voice/ear")).json()
    assert said == {"state": "absent", "done": 0, "total": len(FILE), "why": None, "offered": False} and host.asked == []
    assert (await client.post("/api/v1/voice/ear/offered")).json()["offered"] is True
    assert (await client.post("/api/v1/voice/ear/offered")).status_code == 200 and host.asked == []
    assert (await client.post("/api/v1/voice/ear")).json()["state"] == "downloading"
    await _over()
    assert (await client.get("/api/v1/voice/ear")).json() == {**said, "state": "ready", "done": len(FILE), "offered": True}
    assert (await client.delete("/api/v1/voice/ear")).json()["state"] == "absent" and _there(host) == []


async def test_of_several_files_only_what_is_missing_is_fetched(host, monkeypatch):
    """The voice has four. They count as one download, also after a break between two of them."""
    asked, other = [], FILE[:2500]

    def both(request):
        name = str(request.url).rsplit("/", 1)[1]
        asked.append((name, request.headers.get("range")))
        host.file = other if name == "second" else FILE
        return host(request)
    monkeypatch.setattr(pinned, "_transport", httpx.MockTransport(both))
    monkeypatch.setattr(MODEL, "files", (*MODEL.files, File("second", len(other), hashlib.sha256(other).hexdigest())))
    monkeypatch.setattr(MODEL, "total", len(FILE) + len(other))
    host.breaks = [len(FILE), 1000, 0, 0, 0]
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": len(FILE) + 1000, "total": len(FILE) + 2500, "why": "network"}
    assert not MODEL.ready() and _there(host) == [NAME, MODEL.part(MODEL.files[1]).name]
    MODEL.start()
    assert (await _over())["state"] == "ready" and MODEL.ready() and _there(host) == [NAME, "second"]
    assert [a for a in asked if a[0] == NAME] == [(NAME, None)] and asked[-1] == ("second", "bytes=1000-")


async def test_when_the_second_of_two_files_is_wrong_he_is_told_so_and_the_first_stays(host, monkeypatch):
    def both(request):
        host.file = FILE[:2500] if str(request.url).endswith("/second") else FILE
        return host(request)
    monkeypatch.setattr(pinned, "_transport", httpx.MockTransport(both))
    monkeypatch.setattr(MODEL, "files", (*MODEL.files, File("second", 2500, "0" * 64)))
    monkeypatch.setattr(MODEL, "total", len(FILE) + 2500)
    MODEL.start()
    assert await _over() == {"state": "stopped", "done": len(FILE), "total": len(FILE) + 2500, "why": "wrong"}
    assert not MODEL.ready() and _there(host) == [NAME]
