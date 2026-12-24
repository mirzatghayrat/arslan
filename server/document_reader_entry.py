"""The child that reads one document (`server/services/document_reader.py` starts it and says why).

It gets the document on stdin and gives its text on stdout, through the same readers an attachment goes through
(`extract.read_document`). It runs with no network, nothing it can write and no secret: it is told to look for no key
file, and its sandbox closes Arslan's data. A page that needs text recognition goes back to the server as a picture and
its text comes back (macOS Vision doesn't run inside this sandbox, and the server may one day answer such a page another
way).

Both ways a frame is one letter, a length and that many bytes. In: `H` (the request, JSON), `D` (the document), then an
`A` (JSON) for each page asked about. Out: `P` (a page as PNG) any number of times, then one `R` (JSON).
"""
from __future__ import annotations

import json
import os
import re
import struct
import sys

#: The most of one document's text that is kept, in characters: many books, and far past what a conversation can hold.
MAX_CHARS = 5_000_000
#: A frame's length, as the server takes it (`document_reader`): a page's picture; the result.
MAX_PAGE, MAX_RESULT = 64_000_000, 64_000_000
#: The processor time after which the kernel ends this process, should the server that watches it be gone. It counts work
#: only: asleep, a process uses none.
CPU_SECONDS = 90
#: The server's answer about a page when a call's time for recognition is over: the page wasn't looked at.
NO_TIME = "no_time"
_LONE = re.compile("[\ud800-\udfff]")


def frame(letter: bytes, body: bytes) -> bytes:
    return letter + struct.pack(">I", len(body)) + body


def _limits() -> None:
    import resource
    for name, value in ((resource.RLIMIT_CPU, CPU_SECONDS), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(name, (value, value))


def _read_exactly(stream, size: int) -> bytes:
    body = stream.read(size)
    if len(body) != size:
        raise EOFError
    return body


def _take(stream, letter: bytes) -> bytes:
    head = _read_exactly(stream, 5)
    if head[:1] != letter:
        raise EOFError
    return _read_exactly(stream, struct.unpack(">I", head[1:])[0])


def pages_of(layer, statuses: list[str], text: str, truncated: bool) -> dict:
    """What the readers did with each page of a PDF, as page numbers from 1: `listed` have a place mark in the text;
    `blank` have nothing on them; `unread` hold something no text was read from; `past` too, because they come after the
    last page the recogniser takes; and `late`: there was no time for them (`NO_TIME`). `statuses`: its answers, in the
    order the readers asked."""
    from server.services import ingest
    count, looked = len(layer.pages), len(statuses)
    native = {n for n, page in enumerate(layer.pages, 1) if page.strip()}
    pictures = [i + 1 for i in layer.ocr_pages]
    blank = {*range(1, count + 1)} - native - {*pictures}
    listed, unread, past, late = native, set(), set(), set()
    if layer.has_text and pictures:
        listed = native | {*pictures}
        if truncated:       # the readers' own last line (`_mixed_pdf_text`), there exactly when a page wasn't read
            unread = {*json.loads(text.rstrip().rsplit("\n", 1)[-1])["unread_pages"]}
            past = unread & {*pictures[ingest.VISION_PDF_MAX_PAGES:]}
            if NO_TIME in statuses:     # the last ones asked about; one that couldn't be drawn may be among them
                not_drawn = min(len(pictures), ingest.VISION_PDF_MAX_PAGES) - looked
                late = {*sorted(unread - past)[-(statuses.count(NO_TIME) + not_drawn):]}
    elif not layer.has_text:
        # a scan: the recogniser was asked about every page, from the first one
        unread = {n for n in range(1, looked + 1) if statuses[n - 1] != "ok"} - blank if looked else {*pictures}
        late = {n for n in unread if looked and statuses[n - 1] == NO_TIME}
        after = {n for n in pictures if n > looked} if looked else set()
        if looked >= ingest.VISION_PDF_MAX_PAGES:
            past = after
        else:               # it ended before its limit: a page that couldn't be drawn
            unread |= after
        if "ok" in statuses:
            listed = {*range(1, looked + 1)}
    return {"count": count, "listed": sorted(listed), "blank": sorted(blank), "unread": sorted(unread - past - late),
            "past": sorted(past), "late": sorted(late)}


def _result(request: dict, data: bytes, ask) -> dict:
    sys.modules["Vision"] = None            # not loaded here: the server recognises (`ask`)
    from server.services import extract, ocr_fallback, ocr_vision
    statuses: list[str] = []

    def read_locally(png: bytes, **_languages) -> tuple[str, str]:
        text, status = ask(png)
        statuses.append(status)
        return text, status

    ocr_vision.is_available = lambda: bool(request["recognise"])
    ocr_fallback.read_locally = read_locally
    text, truncated, layer = extract.read_document(request["name"], data)
    if _LONE.search(text):                  # half of a character, from a broken font table: nothing downstream takes it
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    out = {"truncated": truncated, "text": text[:MAX_CHARS], "of_chars": len(text)}
    if layer is not None:
        out["pages"] = pages_of(layer, statuses, text, truncated)
    return out


def _why(exc: Exception) -> str:
    """A code for the server's words; never the parser's own, which can quote the document."""
    from server.services.input_formats import InputError
    if isinstance(exc, InputError):
        return str(exc)
    locked = {"FileNotDecryptedError", "WrongPasswordError", "DependencyError"}
    return "locked" if type(exc).__name__ in locked else "unreadable"


def run() -> int:
    _limits()
    into, out = sys.stdin.buffer, os.fdopen(os.dup(1), "wb")
    quiet = os.open(os.devnull, os.O_WRONLY)
    os.dup2(quiet, 1)                       # what a library prints never lands between two frames
    os.dup2(quiet, 2)

    def send(letter: bytes, body: bytes) -> None:
        out.write(frame(letter, body))
        out.flush()

    def ask(png: bytes) -> tuple[str, str]:
        if len(png) > MAX_PAGE:
            return "", "error"
        send(b"P", png)
        answer = json.loads(_take(into, b"A"))
        return answer["text"], answer["status"]

    try:
        request = json.loads(_take(into, b"H"))
        data = _take(into, b"D")
        try:
            result = _result(request, data, ask)
        except (EOFError, BrokenPipeError):
            raise
        except Exception as exc:  # noqa: BLE001 — any parser's error is an answer: this document can't be read
            result = {"error": _why(exc)}
        send(b"R", json.dumps(result).encode())
    except (EOFError, BrokenPipeError):
        return 1                            # the server is gone, or stopped asking
    return 0
