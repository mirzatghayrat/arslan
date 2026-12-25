"""The text of a PDF or an Office file for read_file: the readers an attachment goes through (`extract.read_document`),
in a child process of their own.

Why a child: a parser runs on a file the model chose, and one that doesn't return can't be stopped inside this process
(a thread has no end from outside). The child is this same program (`server/document_reader_entry.py`): the packaged
server starts itself with `--read-document`, a source checkout starts its own Python. It gets

- the document's bytes on stdin, read from the file read_file already has open; it is never told a path;
- a default-deny sandbox (`profile`): no network, no file it can write, no other program, and to read only the program's
  own files; so what a document names (a template, a picture, a link) is out of its reach even if a parser asked for it;
- an environment with no secret in it (`_env`), and no key file to look for.

It ends with the call: past `SECONDS`, past `MAX_MEMORY`, when the turn is stopped, and after its answer it is killed with
everything in its process group. Should the server die first, its end of the pipes closes, and a child that reads or
writes them ends; one that is busy ends by its processor limit (`entry.CPU_SECONDS`). Nothing ends one that only sleeps,
which no reader does and a child taken over by a document could.

What the readers themselves refuse stays theirs (`input_formats`): a file over 30 MB, an Office file that unpacks to more
than 64 MB in all or 8 MB in one part (the sizes the archive declares; Python's zipfile gives no more than those), a
DOCTYPE or an entity in its XML. What a PDF unpacks to is held by pypdf's own limits and by `MAX_MEMORY`.

Text recognition stays in the server: macOS Vision doesn't run in this sandbox. The child sends a page as a picture and
gets its text (`_recognise`), one page at a time, so a stop leaves at most the page being looked at to finish. The pages
there was no time for are named, and the next call goes on with them (`Document.late`).

Only on a Mac: with no sandbox there is no child, and read_file says so.
"""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import json
import os
import signal
import struct
import sys
import weakref
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from arslan.aio import within
from server import document_reader_entry as entry
from server.services import code_sandbox, ocr_fallback, ocr_vision
from server.services.input_formats import REGISTRY
from server.services.sandbox_profile import (TTY_DEVICES, Profile, close_private, close_trash, default_deny_profile,
                                             literal)

#: What one document may take, from its place among the `AT_ONCE` to its text.
SECONDS = 60.0
#: Of those, when no further page is recognised: the rest is for the child to draw what is left and to finish.
RECOGNISE_S = 45.0
#: The wait for a place. It and `SECONDS` end inside read_file's own limit, which is under what any tool may take
#: (`tool_time.MOST_S`), so it can't be as long as the `SECONDS` that both places may be taken for.
WAIT = 40.0
MAX_MEMORY = 1_500_000_000
_WATCH_S = 0.1
#: Children at once: a reply that reads ten decks reads them two at a time.
AT_ONCE = 2
MAX_BYTES: int = REGISTRY["max_bytes"]
#: The pixels of a page's picture that the recogniser is given, as for a picture he attaches (`ingest.IMAGE_MAX_PIXELS`).
_MAX_PIXELS = 40_000_000

KINDS = {"pdf": "PDF", "docx": "Word document", "xlsx": "Excel workbook", "pptx": "PowerPoint deck"}


@dataclass(frozen=True)
class Document:
    text: str
    truncated: bool = False             # an Office file's readers stopped at their own limit
    of_chars: int = 0                   # what there was before `entry.MAX_CHARS`
    pages: int = 0                      # a PDF's
    listed: tuple[int, ...] = ()        # its pages with a place mark in `text` (`entry.pages_of`, and the rest below)
    blank: tuple[int, ...] = ()
    unread: tuple[int, ...] = ()
    past: tuple[int, ...] = ()
    late: tuple[int, ...] = ()          # no time was left to recognise them
    #: With `late` pages: the line (from 0) of the first one's mark, and what the recogniser said of the pages before it.
    goes_on: int = 0
    answers: tuple[tuple[str, str], ...] = ()


class NotRead(Exception):
    """The document gave no text; `code` says why: `busy`, `slow`, `memory`, `no_sandbox`, `locked`, `unreadable`, or a
    reader's own (`inputs.limit`, `inputs.invalid`)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _program() -> tuple[list[str], list[Path]]:
    """(the child's command line, what it may read: the program itself)."""
    exe = Path(sys.executable).absolute()
    if getattr(sys, "frozen", False):
        return [str(exe), "--read-document"], [exe, Path(sys._MEIPASS)]
    root = Path(__file__).resolve().parent.parent.parent
    start = "import sys; sys.path.insert(0, sys.argv[1]); from server.document_reader_entry import run; sys.exit(run())"
    # never the checkout itself: a developer's data folder can be in it
    return ([str(exe), "-I", "-B", "-c", start, str(root)],
            [exe, exe.resolve(), Path(sys.prefix), Path(sys.base_prefix), root / "server", root / "arslan",
             root / "web" / "src" / "lib" / "input_formats.json"])


def profile(exe: Path, program: list[Path]) -> str:
    """Default-deny, reading the system's libraries and `program`, writing no file, starting nothing but `exe`. What it
    could still leave: a System V shared memory, queue or semaphore, which macOS makes under any rule and keeps until it
    restarts."""
    system = [Path("/System/Library"), Path("/System/Volumes/Preboot/Cryptexes/OS"), Path("/usr/lib"), Path("/usr/share")]
    text = default_deny_profile((), readable=[*system, *program], terminals=False)
    rules = Profile("deny")                 # after the base, the last rule wins
    rules.deny("file-read* file-read-data file-write* file-write-data file-ioctl", *TTY_DEVICES)
    rules.deny("mach-lookup", '(global-name-regex #"")')      # every name: a bare deny leaves the base's two open
    # his other programs: their paths, folders and open files; and, only with both rules, their arguments and
    # environment; their open sockets, with the paths of those
    rules.deny("process-info*")
    rules.allow("process-info*", "(target self)")
    rules.deny("sysctl-read", '(sysctl-name-prefix "kern.proc")', '(sysctl-name-prefix "net.local")')
    # it also keeps the document's place: a second process, in a session of its own, would outlive the kill and hold the
    # pipes that `_run` waits for
    rules.deny("process-fork")
    rules.deny("process-exec")
    for path in dict.fromkeys([exe, exe.resolve()]):
        rules.allow("process-exec", literal(path))
    # dyld reads the root folder, and Python lists the folder it imports `server` from; neither opens what is in it
    rules.allow("file-read-data", literal("/"), *(literal(p.parent) for p in program if p.name == "server"))
    rules.allow("file-read*", literal("/dev/random"), literal("/dev/urandom"))
    close_private(rules)
    close_trash(rules)
    return text + "".join(rules.text().splitlines(True)[2:])


def _env() -> dict[str, str]:
    """Nothing of this server's own. The empty key file setting is `secret_bootstrap`'s off switch: importing the
    server's modules there looks for no secret and makes none."""
    return {"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "ARSLAN_DATA_DIR": "/var/empty/arslan",
            "ARSLAN_SECRET_KEY_FILE": "", "LC_ALL": "en_US.UTF-8"}


class _Usage(ctypes.Structure):                 # sys/resource.h, rusage_info_v0
    _fields_ = [("uuid", ctypes.c_uint8 * 16), *((name, ctypes.c_uint64) for name in (
        "user", "system", "idle_wakeups", "interrupt_wakeups", "pageins", "wired", "resident", "footprint", "start",
        "exit"))]


def footprint(pid: int) -> int:
    """The memory `pid` holds, as Activity Monitor shows it; 0 when it can't be told. macOS keeps no limit of its own on
    a process's memory (`setrlimit(RLIMIT_AS)` is refused on macOS 27), so it is watched."""
    usage = _Usage()
    try:
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(pid, 0, ctypes.byref(usage)) != 0:
            return 0
    except (OSError, AttributeError):
        return 0
    return usage.footprint


async def _recognise(png: bytes | bytearray, ui_language: str | None, ocr_languages: str | None) -> tuple[str, str]:
    """A page the child asks about, read by this Mac. Only a PNG of a page's size goes to the recogniser."""
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        return "", ocr_vision.ERROR
    width, height = struct.unpack(">II", png[16:24])
    if width * height > _MAX_PIXELS:
        return "", ocr_vision.ERROR
    return await asyncio.to_thread(ocr_fallback.read_locally, png, ui_language=ui_language,
                                   chosen_languages=ocr_languages)


async def _frame(stream: asyncio.StreamReader) -> tuple[bytes, bytearray]:
    head = await stream.readexactly(5)
    letter, size = head[:1], struct.unpack(">I", head[1:])[0]
    if size > {b"P": entry.MAX_PAGE, b"R": entry.MAX_RESULT}.get(letter, 0):
        raise NotRead("unreadable")
    # One buffer of the frame's size, filled in place. `readexactly` grows one, and left each large picture's memory with
    # the server; a list of the pieces takes many times their size when they are very small.
    body, at = bytearray(size), 0
    while at < size:
        if not (piece := await stream.read(size - at)):
            raise asyncio.IncompleteReadError(b"", size)
        body[at:at + len(piece)] = piece
        at += len(piece)
    return letter, body


async def _watch(pid: int) -> None:
    while footprint(pid) <= MAX_MEMORY:
        await asyncio.sleep(_WATCH_S)


async def _talk(process, request: dict, data: bytes, ui_language: str | None, ocr_languages: str | None,
                answers: list[tuple[str, str]]) -> dict:
    """The child's result. `answers`: what the recogniser said of the document's first pictures in calls before this
    one, each call asks about the same ones in the same order; this call's are added."""
    from server.services import ingest
    clock, known = asyncio.get_running_loop().time, len(answers)
    until = clock() + RECOGNISE_S
    process.stdin.write(entry.frame(b"H", json.dumps(request).encode()))
    process.stdin.write(entry.frame(b"D", data))
    await process.stdin.drain()
    asked = 0
    while True:
        letter, body = await _frame(process.stdout)
        if letter == b"R":
            return json.loads(body)
        asked += 1
        if asked > ingest.VISION_PDF_MAX_PAGES:
            raise NotRead("unreadable")             # the readers never ask for more
        if asked > len(answers):
            left = until - clock()
            try:
                answers.append(await within(_recognise(body, ui_language, ocr_languages), left))
            except TimeoutError:
                until = 0.0                                     # no further page is begun
                if len(answers) == known and left > RECOGNISE_S / 2:
                    answers.append(("", ocr_vision.ERROR))      # it had a call to itself: the next one passes it over
        text, status = answers[asked - 1] if asked <= len(answers) else ("", entry.NO_TIME)
        process.stdin.write(entry.frame(b"A", json.dumps({"text": text, "status": status}).encode()))
        await process.stdin.drain()


async def _run(kind: str, data: bytes, ui_language: str | None, ocr_languages: str | None,
               answers: list[tuple[str, str]]) -> dict:
    argv, program = _program()
    wrapper = code_sandbox._seatbelt_wrapper(profile(Path(argv[0]), program))
    if wrapper is None:
        raise NotRead("no_sandbox")
    process = await asyncio.create_subprocess_exec(
        *wrapper, *argv, cwd="/", env=_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    talk = asyncio.ensure_future(_talk(process, {"name": f"document.{kind}", "recognise": ocr_vision.is_available()},
                                       data, ui_language, ocr_languages, answers))
    watch = asyncio.ensure_future(_watch(process.pid))
    try:
        await asyncio.wait({talk, watch}, return_when=asyncio.FIRST_COMPLETED)
        if not talk.done():
            raise NotRead("memory")
        return talk.result()
    except (asyncio.IncompleteReadError, ConnectionError, ValueError, RecursionError):
        raise NotRead("unreadable") from None       # it ended without an answer, or with something that isn't one
    finally:
        if process.returncode is None:
            # macOS answers EPERM for a group whose one process has ended and isn't collected yet
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
        for task in (talk, watch):
            task.cancel()
        await asyncio.gather(talk, watch, return_exceptions=True)
        await process.communicate()     # not wait(): on Python 3.11 that waits for a paused pipe for good (#1252)


_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()


def marks(lines: list[str], listed: tuple[int, ...]) -> Iterator[tuple[int, int]]:
    """(line from 0, page) of each place mark (`[page 3]`, a line of its own after an empty one) of the `listed` pages.
    A mark counts only where the next one is due, so a page whose own text looks like one can move the count by a page,
    never make up a number."""
    due = iter(listed)
    expected = next(due, None)
    for i, line in enumerate(lines):
        if expected is None:
            return
        if line.strip() == f"[page {expected}]" and (i == 0 or not lines[i - 1].strip()):
            yield i, expected
            expected = next(due, None)


def _goes_on(text: str, listed: tuple[int, ...], late: tuple[int, ...]) -> int:
    return next((i for i, page in marks(text.splitlines(), listed) if page == late[0]), 0)


def settled(doc: Document) -> Document:
    """`doc` with its `late` pages as unread ones: another call would get no further, so none is asked for."""
    return replace(doc, late=(), unread=tuple(sorted({*doc.unread, *doc.late})))


async def read(kind: str, data: bytes, *, ui_language: str | None, ocr_languages: str | None,
               before: Document | None = None) -> Document:
    """The text of `data`, a document of `kind` (`KINDS`), or NotRead. `before`: what a call before this one gave of the
    same bytes, with `late` pages: they are read now, and nothing it recognised is looked at again. The lines before
    `before.goes_on` stay as they were. A call that gets no page further than `before` leaves none for later."""
    slots = _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(AT_ONCE))
    answers = [*before.answers] if before else []

    async def give_back(_) -> None:
        slots.release()
    try:
        await within(slots.acquire(), WAIT, dispose=give_back)
    except TimeoutError:
        raise NotRead("busy") from None
    try:
        answer = await within(_run(kind, data, ui_language, ocr_languages, answers), SECONDS)
    except TimeoutError:
        raise NotRead("slow") from None
    finally:
        slots.release()
    if isinstance(answer, dict) and "error" in answer:
        raise NotRead(str(answer["error"]))
    try:                                    # a document could have taken the child over: only the known shape is taken
        text, pages = answer["text"][:entry.MAX_CHARS], answer.get("pages") or {}
        text.encode()
        count, of_chars = int(pages.get("count", 0)), int(answer["of_chars"])
        lists = [tuple(int(n) for n in pages.get(name, ())) for name in ("listed", "blank", "unread", "past", "late")]
        if not 0 <= count <= 1_000_000 or of_chars < 0 or any(
                a >= b for pages_ in lists for a, b in zip((0, *pages_), (*pages_, count + 1))):
            raise ValueError                # page numbers rise, from 1 to the count
        doc = Document(text if text.strip() else "", bool(answer["truncated"]), of_chars, count, *lists)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        raise NotRead("unreadable") from None
    if not doc.late:
        return doc
    if before and len(answers) == len(before.answers):
        return settled(doc)
    goes_on = await asyncio.to_thread(_goes_on, doc.text, doc.listed, doc.late)
    return replace(doc, goes_on=goes_on, answers=tuple(answers))


def _ranges(pages: tuple[int, ...]) -> str:
    """"3, 7-9", and at most a dozen of them."""
    runs: list[list[int]] = []
    for n in pages:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    said = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs[:12])
    return said + (f" and {sum(b - a + 1 for a, b in runs[12:])} more" if len(runs) > 12 else "")


def left_out(kind: str, doc: Document) -> str:
    """What isn't in the text, in a sentence for each reason; "" when nothing is known to be missing."""
    from server.services import ingest

    def on(pages: tuple[int, ...]) -> str:
        return f"page{'s' if len(pages) > 1 else ''} {_ranges(pages)}"

    said = []
    if doc.late:
        said.append(f"Not read yet: the pictures or scans on {on(doc.late)}. The time one call has for them was over; "
                    f"call read_file again with offset {doc.goes_on} to go on with them.")
    if doc.past:
        said.append(f"Not read: the pictures or scans on {on(doc.past)}; text recognition reads "
                    f"{ingest.VISION_PDF_MAX_PAGES} pages of a document.")
    if doc.unread:
        said.append(f"No text was read from the pictures or scans on {on(doc.unread)}.")
    if doc.blank:
        said.append(f"Nothing is on {on(doc.blank)}.")
    if doc.truncated and kind != "pdf":
        from server.services.input_formats import MAX_TEXT
        said.append(f"The {KINDS[kind]} goes on after this text: at most {MAX_TEXT:,} characters of it are read.")
    if doc.of_chars > entry.MAX_CHARS:
        said.append(f"Only the first {entry.MAX_CHARS:,} of its {doc.of_chars:,} characters are read.")
    return " ".join(said)


def why_not(kind: str, code: str, size: str) -> str:
    """What read_file says of a document that gave no text; `size` as it writes one."""
    what = f"This {KINDS[kind]} ({size})"
    if code == "busy":
        return (f"{what} wasn't read: two other documents were being read, and neither was done within {WAIT:.0f} "
                "seconds. Read this one again.")
    if code == "slow":
        return f"{what} wasn't read within {SECONDS:.0f} seconds, so reading it was stopped."
    if code == "memory":
        return f"{what} needs more than {MAX_MEMORY / 1e9:g} GB of memory to read, so reading it was stopped."
    if code == "no_sandbox":
        return f"{what} can't be read here: documents are read in a sandbox that only macOS has."
    if code == "locked":
        return f"{what} is locked with a password, so it can't be read."
    if code == "inputs.limit":
        return (f"{what} is larger inside than Arslan reads: 64 MB unpacked, 8 MB in one part of it, 100 sheets or 500 "
                "slides.")
    return f"{what} can't be read: it is damaged, or isn't what its name says."
