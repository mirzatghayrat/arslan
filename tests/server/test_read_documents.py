"""read_file reads a PDF and an Office file (v0.1.69): the attachment readers, in a sandboxed child process.

Every document here is invented and built in the test. A test marked `macos` starts the real child; the others stand in
for it with the same readers in this process (`here`), so the paging, the words and the write rule run on every platform."""
import asyncio
import contextlib
import errno
import io
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from server import document_reader_entry as entry
from server.orchestrator import context_window
from server.registry import file_tools, tool_time
from server.services import document_reader, extract, ingest, last_read, ocr_fallback, ocr_vision
from tests.server.conftest import begun
from tests.server.test_file_tools import ws  # noqa: F401
from tests.server.test_file_tools_tilde_search import env  # noqa: F401 (the scratch home: ws, Documents, Desktop)
from tests.server.test_stage2_inputs import pdf_bytes, word_bytes
from tests.server.test_write_what_was_read import chat, edit, read, write

MAC = pytest.mark.skipif(sys.platform != "darwin", reason="macOS seatbelt")


@pytest.fixture(autouse=True)
def _nothing_read_yet():
    last_read.forget()
    yield
    last_read.forget()


def package(parts: dict, method=zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        for name, body in parts.items():
            archive.writestr(name, body)
    return out.getvalue()


def sheet(rows: list[list[str]]) -> bytes:
    cells = "".join(f'<row r="{r}">' + "".join(
        f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{value}</t></is></c>' for c, value in enumerate(row)) + "</row>"
        for r, row in enumerate(rows, 1))
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    return package({"xl/worksheets/sheet1.xml": f'<worksheet xmlns="{main}"><sheetData>{cells}</sheetData></worksheet>'})


def deck(slides: list[str]) -> bytes:
    return package({f"ppt/slides/slide{n}.xml": '<p:sld xmlns:p="urn:p" xmlns:a="http://schemas.openxmlformats.org/'
                    f'drawingml/2006/main"><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>'
                    for n, text in enumerate(slides, 1)})


def drawn(*kinds: str) -> bytes:
    """A PDF whose pages are, each: a text; "" for an empty page; "#" for a drawing with no text, as a scan's page is."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes(["" if k == "#" else k for k in kinds]))))
    for page, kind in zip(writer.pages, kinds):
        if kind == "#":
            stream = DecodedStreamObject()
            stream.set_data(b"0 0 0 rg 50 50 100 100 re f")
            page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def here(monkeypatch):
    """The readers in this process in place of the child, and how many documents were parsed; the recogniser reads
    "words of page N"."""
    parsed: list[str] = []
    looked: list[int] = []

    def recognise(png, **_):
        looked.append(1)
        return f"words of picture {len(looked)}", ocr_vision.OK

    async def run(kind, data, ui_language, ocr_languages, _answers):
        parsed.append(kind)
        looked.clear()
        kept = ocr_vision.is_available, ocr_fallback.read_locally, sys.modules.get("Vision")
        try:
            return json.loads(json.dumps(entry._result({"name": f"document.{kind}", "recognise": True}, data, recognise)))
        except Exception as exc:  # noqa: BLE001
            return {"error": entry._why(exc)}
        finally:
            ocr_vision.is_available, ocr_fallback.read_locally = kept[:2]
            sys.modules.pop("Vision", None)
            if kept[2] is not None:
                sys.modules["Vision"] = kept[2]
    monkeypatch.setattr(document_reader, "_run", run)
    return SimpleNamespace(parsed=parsed)


def tarred(name: str, body: bytes) -> bytes:
    out, entry_ = io.BytesIO(), tarfile.TarInfo(name)
    entry_.size = len(body)
    with tarfile.open(fileobj=out, mode="w") as archive:
        archive.addfile(entry_, io.BytesIO(body))
    return out.getvalue()


DOCUMENTS = {
    "report.pdf": (pdf_bytes(["First page words here", "", "Third page words here"]), "[page 3]\nThird page words here"),
    "letter.docx": (word_bytes(["Dear reader", "第二段 naïve"]), "[word/document.xml#paragraph=2] 第二段 naïve"),
    "table.xlsx": (sheet([["name", "sum"], ["Ada", "12"]]), "[xl/worksheets/sheet1.xml!B2] 12"),
    "Deck.PPTX": (deck(["One", "Two", "Three", "Four", "The fifth"]), "[ppt/slides/slide5.xml#paragraph=1] The fifth"),
}


# ── each kind, and the same text as an attachment ──────────────────────────

@pytest.mark.parametrize("name", DOCUMENTS)
async def test_each_kind_is_read_with_its_marks_of_place(ws, here, name):  # noqa: F811
    data, holds = DOCUMENTS[name]
    (ws / name).write_bytes(data)
    result = await read(name)
    assert result["ok"] and holds in result["content"] and result["kind"] == name.rsplit(".")[-1].lower(), result
    assert result["truncated"] is False and "pages_read" not in result
    assert (await extract.extract_text(filename=name, data=data))[0] == result["content"]


@MAC
@pytest.mark.macos
@pytest.mark.parametrize("name", [*DOCUMENTS, "scan.pdf", "mixed.pdf"])
async def test_the_same_document_attached_and_read_gives_the_same_text(ws, monkeypatch, name):  # noqa: F811
    """Through the real child. The recogniser is a stand-in for both, so what is compared is the way there."""
    data = {**{k: v[0] for k, v in DOCUMENTS.items()}, "scan.pdf": drawn("#", "", "#"),
            "mixed.pdf": drawn("Native words on this page", "#", "")}[name]
    monkeypatch.setattr(ocr_vision, "is_available", lambda: True)
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda png, **_: (f"picture of {len(png)} bytes", ocr_vision.OK))
    (ws / name).write_bytes(data)
    result = await read(name)
    text, truncated = await extract.extract_text(filename=name, data=data)
    assert text.strip() and result["content"] == text and truncated is False
    if name in ("scan.pdf", "mixed.pdf"):
        assert "picture of" in text


async def test_a_file_named_like_a_document_is_what_its_bytes_say(ws, here):  # noqa: F811
    (ws / "plain.docx").write_text("only text\n")
    assert (await read("plain.docx"))["content"] == "only text\n"
    (ws / "names.txt").write_text("BZhang\nRar!\n7z\n")
    assert (await read("names.txt"))["content"].startswith("BZhang")
    (ws / "letter").write_bytes(DOCUMENTS["report.pdf"][0])
    assert (await read("letter"))["kind"] == "pdf"
    (ws / "mail.pdf").write_bytes(b"\r\n\r\n" + DOCUMENTS["report.pdf"][0])       # some mail programs leave this
    mail = await read("mail.pdf")
    assert mail["kind"] == "pdf" and "[page 3]\nThird page" in mail["content"]
    (ws / "stored.docx").write_bytes(word_bytes(["plain ascii words " * 40] * 40))    # nothing compressed: looks like text
    assert "[word/document.xml#paragraph=1]" in (await read("stored.docx"))["content"]


# ── parts ──────────────────────────────────────────────────────────────────

async def test_a_long_pdf_is_read_to_its_end_and_parsed_once(ws, here):  # noqa: F811
    (ws / "long.pdf").write_bytes(pdf_bytes([f"Page {n} says " + "words " * 40 if n % 7 else "" for n in range(1, 81)]))
    got, offset, last_page = "", 0, 0
    with chat():
        while True:
            part = await read("long.pdf", **({"offset": offset} if offset else {}))
            got += part["content"]
            assert len(json.dumps(part, ensure_ascii=False)) <= context_window.current().result_chars
            where = part["pages_read"]
            first, to = (int(n) for n in where.split("(pages ")[1].split(" of 80)")[0].split("-"))
            assert first in (last_page, last_page + 1, last_page + 2) and to >= first, where
            marks = [int(line[6:-1]) for line in part["content"].splitlines() if line.startswith("[page ")]
            assert to == marks[-1], where
            last_page = to
            if not part["truncated"]:
                break
            offset += len(part["content"].splitlines())
            assert where.endswith(f"; offset {offset} goes on")
            assert "Nothing is on pages 7, 14, 21" in part["note"]             # in every part, not only in the text
    assert last_page == 80 and here.parsed == ["pdf"]
    assert got == (await extract.extract_text(filename="long.pdf", data=(ws / "long.pdf").read_bytes()))[0][:len(got)]


async def test_another_conversation_and_a_restart_parse_it_again(ws, here):  # noqa: F811
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    with chat("one"):
        await read("a.docx")
        await read("a.docx", offset=1)
    with chat("two"):
        await read("a.docx")
    assert len(here.parsed) == 2
    last_read.forget()
    with chat("one"):
        await read("a.docx")
    assert len(here.parsed) == 3


async def test_a_few_documents_are_kept_and_go_with_their_reader(ws, here, monkeypatch):  # noqa: F811
    for n in range(5):
        (ws / f"{n}.docx").write_bytes(word_bytes([f"number {n}"]))
    with chat("one"):
        for n in range(5):
            await read(f"{n}.docx")
        assert len(last_read._documents) == last_read.KEEP_DOCUMENTS
        await read("4.docx")
        assert len(here.parsed) == 5
        await read("0.docx")
        assert len(here.parsed) == 6
    monkeypatch.setattr(last_read, "KEEP_READERS", 1)
    with chat("two"):
        await read("notes.md")
    assert not last_read._documents
    monkeypatch.setattr(last_read, "KEEP_CHARS", 60)
    with chat("two"):
        await read("1.docx")
        await read("2.docx")
    assert len(last_read._documents) == 1


async def test_a_deleted_conversation_leaves_no_text_behind(ws, here):  # noqa: F811
    from sqlalchemy import select

    from server.api.conversations import delete_conversation
    from server.db import session as db_session
    from server.db.models import ArslanMessage
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    for name in ("goes", "stays"):
        with chat(name):
            assert "Dear reader" in (await read("a.docx"))["content"]
    async with db_session.AsyncSessionLocal() as db:
        db.add(ArslanMessage(conversation_id="goes", role="user", content="words"))
        await db.commit()
        assert (await delete_conversation("goes", sub_sessions=None, sub_session=False, side_chat=False, db=db))["ok"]
        assert not (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == "goes"))).all()
    assert {reader[0] for reader, _ in last_read._documents} == {reader[0] for reader in last_read._read} == {"stays"}


async def test_a_read_that_ends_after_its_conversation_was_deleted_keeps_nothing(ws, here, monkeypatch):  # noqa: F811
    from server.services import sub_sessions
    (ws / "letter.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    real = document_reader._run

    async def run(*args):
        monkeypatch.setattr(sub_sessions, "_deleted", {"one"})
        last_read.forget(["one"])
        return await real(*args)
    monkeypatch.setattr(document_reader, "_run", run)
    with chat():
        assert "Dear reader" in (await read("letter.docx"))["content"]
    assert not last_read._documents and not last_read._read


async def test_a_document_saved_between_two_parts_is_read_anew_and_says_so(ws, here):  # noqa: F811
    (ws / "a.docx").write_bytes(word_bytes([f"old {n}" for n in range(9)]))
    with chat():
        assert "old 0" in (await read("a.docx", limit=3))["content"]
        (ws / "a.docx").write_bytes(word_bytes([f"new {n}" for n in range(9)]))
        part = await read("a.docx", offset=3, limit=3)
        assert "new 3" in part["content"] and "changed since this conversation last read it" in part["note"]
        assert len(here.parsed) == 2


async def test_a_save_while_it_is_read_is_never_kept_under_the_old_version(ws, here, monkeypatch):  # noqa: F811
    old, new = word_bytes(["old words"]), word_bytes(["new words"])
    (ws / "a.docx").write_bytes(old)
    real = last_read.version

    def version(fd):
        seen = real(fd)
        (ws / "a.docx").write_bytes(new)
        monkeypatch.setattr(last_read, "version", real)
        return seen
    monkeypatch.setattr(last_read, "version", version)
    with chat():
        assert "new words" in (await read("a.docx"))["content"]
        (ws / "a.docx").write_bytes(old)
        assert "old words" in (await read("a.docx"))["content"]


async def test_a_page_whose_own_text_looks_like_a_mark(ws, here):  # noqa: F811
    pages = ["see\\n[page 9]" if n == 2 else f"words of page {n}" for n in range(1, 10)]
    lines = "\n\n".join(f"[page {n}]\n{p}" for n, p in enumerate(pages, 1)).replace("\\n", "\n").splitlines(keepends=True)
    assert file_tools._on_pages(lines, 0, 7, (9, tuple(range(1, 10)))) == " (pages 1-2 of 9)"
    assert file_tools._on_pages(lines, 4, len(lines), (9, tuple(range(1, 10)))) == " (pages 2-9 of 9)"
    assert file_tools._on_pages(lines, 0, 2, (9, tuple(range(1, 10)))) == " (page 1 of 9)"
    own = ["[page 1]\n", "see\n", "\n", "[page 9]\n", "\n", "[page 2]\n"]          # after an empty line, as a mark is
    assert file_tools._on_pages(own, 0, 4, (9, (1, 2, 3))) == " (page 1 of 9)"


def test_a_page_that_couldnt_be_drawn_isnt_one_past_the_recognisers_limit():
    scan = SimpleNamespace(pages=["", "", ""], ocr_pages=[0, 1, 2], has_text=False)
    found = entry.pages_of(scan, ["ok"], "words", False)
    assert (found["listed"], found["unread"], found["past"]) == ([1], [2, 3], [])


@pytest.mark.parametrize("scan, statuses, late, unread", [
    (True, ["ok", "no_text", "no_time", "no_time"], [3, 4], [2]),
    (False, ["ok", "no_text", "no_time", "no_time"], [4, 5], [3]),
    # one of the pictures couldn't be drawn, and nobody says which: the first page there was no time for is among them
    (False, ["ok", "no_time", "no_time"], [3, 4, 5], []),
    (False, ["ok", "ok", "ok", "ok"], [], [3, 4, 5])])
def test_a_page_there_was_no_time_for_isnt_an_unread_one(scan, statuses, late, unread):
    layer = SimpleNamespace(pages=[""] * 4 if scan else ["Native words"] + [""] * 4, has_text=not scan,
                            ocr_pages=[0, 1, 2, 3] if scan else [1, 2, 3, 4])
    said = "words" if scan else "words\n" + json.dumps({"unread_pages": [3, 4, 5]})
    found = entry.pages_of(layer, statuses, said, not scan)
    assert (found["late"], found["unread"], found["past"]) == (late, unread, [])


# ── what was left out ──────────────────────────────────────────────────────

async def test_a_long_scan_says_where_the_recogniser_stopped(ws, here, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ingest, "VISION_PDF_MAX_PAGES", 3)
    (ws / "scan.pdf").write_bytes(drawn("#", "#", "#", "#", "", "#"))
    result = await read("scan.pdf")
    assert "words of picture 3" in result["content"] and result["pages"] == 6
    assert result["note"] == ("Not read: the pictures or scans on pages 4, 6; text recognition reads 3 pages of a "
                              "document. Nothing is on page 5.")
    (ws / "mixed.pdf").write_bytes(drawn("Native words on the first", "#", "#", "#", "#"))
    assert "on page 5; text recognition reads 3" in (await read("mixed.pdf"))["note"]


async def test_pages_the_recogniser_finds_nothing_on(ws, here, monkeypatch):  # noqa: F811
    def result(request, data, ask, real=entry._result):
        answers = iter(["ok", "no_text", "ok"])
        return real(request, data, lambda png: ("some words", s) if (s := next(answers)) == "ok" else ("", s))
    monkeypatch.setattr(entry, "_result", result)
    for name, data in (("scan.pdf", drawn("#", "#", "#")),
                       ("mixed.pdf", drawn("#", "#", "Native words on it, enough of them to be a text", "#"))):
        (ws / name).write_bytes(data)
        assert (await read(name))["note"] == "No text was read from the pictures or scans on page 2."


async def test_no_text_at_all_says_so_with_the_page_count_and_no_line(ws, here, monkeypatch):  # noqa: F811
    monkeypatch.setattr(entry, "_result", lambda request, data, ask, real=entry._result: real(
        request, data, lambda png: ("", "no_text")))
    (ws / "empty.pdf").write_bytes(pdf_bytes(["", ""]))
    result = await read("empty.pdf")
    assert "content" not in result and result["ok"] and result["pages"] == 2
    assert result["note"].startswith("No text was found in this PDF (") and "2 pages)." in result["note"]
    (ws / "empty.docx").write_bytes(word_bytes([""]))
    result = await read("empty.docx")
    assert "content" not in result and "No text was found in this Word document (" in result["note"]


async def test_a_sheet_cut_at_the_readers_limit_says_so_in_the_result(ws, here):  # noqa: F811
    (ws / "big.xlsx").write_bytes(sheet([["w" * 1000]] * 300))
    result = await read("big.xlsx")
    assert "goes on after this text: at most 200,000 characters" in result["note"]


async def test_more_text_than_is_kept_says_so(ws, here, monkeypatch):  # noqa: F811
    monkeypatch.setattr(entry, "MAX_CHARS", 30)
    (ws / "a.docx").write_bytes(word_bytes(["words " * 20]))
    assert "Only the first 30 of its 152 characters are read." == (await read("a.docx"))["note"]


# ── what isn't read ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, data, said", [
    ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "This is an older Word document (.doc) ("),
    ("old.bin", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "This is an older Office file ("),
    ("secret.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "This is a Word document locked with a password ("),
    ("a.pages", package({"Index/Document.iwa": b"x"}), "This is a Pages document ("),
    ("a.numbers", package({"Index/Document.iwa": b"x"}), "This is a Numbers spreadsheet ("),
    ("macro.docm", word_bytes(["x"]), "This is a Word document with macros (.docm) ("),
    ("a.zip", package({"notes.txt": b"plain " * 900}, zipfile.ZIP_STORED), "This is a ZIP archive ("),
    ("a.tgz", b"\x1f\x8b\x08\0" + b"\x01" * 60, "This is a gzip archive ("),
    ("a.tbz", b"BZh91AY&SY" + b"\x01" * 60, "This is a bzip2 archive ("),
    ("a.bin", bytes(range(256)) * 8, "This is a binary file ("),
    ("a.plist", b"bplist00\xd1\x01\x02Tnamewords, invented" + b"plain " * 90, "This is a binary property list ("),
    ("a.db", b"SQLite format 3\0" + b"CREATE TABLE notes(words) " * 40, "This is a SQLite database ("),
    ("a.tar", tarred("notes.txt", b"plain " * 900), "This is a tar archive ("),
], ids=lambda value: value if isinstance(value, str) and " " not in value else "")     # an archive holds the time it was made
async def test_a_kind_that_stays_unread_says_what_it_is(ws, here, name, data, said):  # noqa: F811
    (ws / name).write_bytes(data)
    result = await read(name)
    assert result["ok"] and "content" not in result and result["note"].startswith(said), result
    assert "which read_file doesn't read; a command may convert it" in result["note"] and not here.parsed


@pytest.mark.parametrize("words", ["\x1b[31mred\x1b[0m", "a\x0cb", "\x1b]0;title\x07$ ls", "ab\b", "dir\r\n\x1a",
                                   "x\x1e", " " * 257 + "ustar is a format"], ids=repr)
async def test_a_short_text_with_a_control_character_stays_text(ws, here, words):  # noqa: F811
    (ws / "a.txt").write_bytes(words.encode())
    with chat():
        assert (await read("a.txt"))["content"] == words
        assert (await write("a.txt", "new words"))["ok"]


@pytest.mark.parametrize("head, binary", [(b"a\x01" + b"b" * 30, False), (b"a\x01\0" + b"b" * 9, True),
                                          (b"a\0" + b"b" * 30, False)])
def test_one_control_character_beside_an_empty_byte_is_no_text(head, binary):
    assert (file_tools._sniff(head) == "binary") is binary


async def test_a_document_that_grows_past_the_limit_while_it_is_opened(ws, here, monkeypatch):  # noqa: F811
    path = ws / "a.docx"
    path.write_bytes(DOCUMENTS["letter.docx"][0])
    monkeypatch.setattr(document_reader, "MAX_BYTES", path.stat().st_size + 10)
    real = last_read.document

    def grows(key):
        with path.open("ab") as more:                       # after its size was looked at, before its bytes are read
            more.write(b"x" * 100)
        return real(key)
    monkeypatch.setattr(last_read, "document", grows)
    assert "is too large to read" in (await read("a.docx"))["note"] and not here.parsed


async def test_a_document_over_the_size_limit_is_never_parsed(ws, here, monkeypatch):  # noqa: F811
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    monkeypatch.setattr(document_reader, "MAX_BYTES", 100)
    result = await read("a.docx")
    assert result["note"].startswith("This Word document is too large to read (1 KB; read_file reads documents up to")
    assert not here.parsed and "content" not in result
    assert document_reader.REGISTRY["max_bytes"] == 31_457_280


async def test_a_bad_offset_is_told_before_anything_is_parsed(ws, here):  # noqa: F811
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    assert "offset must be" in (await read("a.docx", offset=-1))["error"] and not here.parsed


async def test_a_credential_name_and_a_masked_place_keep_their_answer(ws, here, tmp_path):  # noqa: F811
    (ws / ".env").write_bytes(DOCUMENTS["letter.docx"][0])
    masked = await read(".env")
    assert masked["kind"] == "masked" and "Dear" not in json.dumps(masked)
    (ws / "settings.pdf").write_text("TOKEN=invented-value-1234567890\n%PDF-1.4\n")   # by its name and bytes a PDF
    (ws / ".env").unlink()
    (ws / ".env").symlink_to("settings.pdf")
    masked = await read(".env")
    assert masked["masked"] and "TOKEN" in masked["content"] and "invented-value" not in json.dumps(masked)
    (ws / "id_rsa").write_bytes(DOCUMENTS["report.pdf"][0])
    assert (await read("id_rsa"))["ok"] is False
    (tmp_path / "outside.pdf").write_bytes(DOCUMENTS["report.pdf"][0])
    (ws / "link.pdf").symlink_to(tmp_path / "outside.pdf")
    assert (await read("link.pdf"))["ok"] is False
    assert not here.parsed


@pytest.mark.parametrize("parts, code", [
    ({"word/document.xml": b"<x>" + b" " * (9 << 20)}, "inputs.limit"),                        # 8 MB in one part
    ({"word/document.xml": b"<x/>", **{f"m/{n}": b"\0" * (7 << 20) for n in range(10)}}, "inputs.limit"),     # 64 in all
    ({"word/document.xml": b'<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>'}, "inputs.invalid"),
    ({"word/document.xml": b'<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/hosts">]><x>&a;</x>'}, "inputs.invalid"),
], ids=["part", "whole", "entities", "outside-entity"])
async def test_a_small_file_that_unpacks_to_far_more_is_refused(ws, here, parts, code):  # noqa: F811
    data = package(parts)
    assert len(data) < 200_000
    (ws / "bomb.docx").write_bytes(data)
    result = await read("bomb.docx")
    assert result["note"] == document_reader.why_not("docx", code, file_tools._size_text(len(data)))
    assert ("larger inside" in result["note"]) == (code == "inputs.limit") and "content" not in result


def test_an_archive_that_lies_about_its_size_gives_no_more_than_it_says(tmp_path):
    """The limits above count the sizes the archive declares; zipfile never hands out more than those."""
    data = bytearray(package({"word/document.xml": b"<x>" + b"a" * (20 << 20) + b"</x>"}))
    for at in (data.find(b"PK\x03\x04") + 22, data.find(b"PK\x01\x02") + 24):
        data[at:at + 4] = (1000).to_bytes(4, "little")
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as archive:
        assert archive.getinfo("word/document.xml").file_size == 1000
        got = b""
        with archive.open("word/document.xml") as part, pytest.raises(zipfile.BadZipFile):
            while True:
                got += part.read(100)
        assert len(got) <= 1000
    with pytest.raises(Exception, match="inputs"):
        extract.read_document("a.docx", bytes(data))


# ── the real child ─────────────────────────────────────────────────────────

def bomb_pdf(size: int, pages: int = 1, unit: bytes = b"BT /F1 12 Tf 20 250 Td (slow words) Tj ET\n") -> bytes:
    """Pages that share one compressed stream of `size` bytes."""
    packed = zlib.compress(unit * (size // len(unit)), 9)
    kids = b" ".join(b"%d 0 R" % (n + 5) for n in range(pages))
    bodies = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, kids),
              b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
              b"<</Length %d/Filter/FlateDecode>>stream\n%s\nendstream" % (len(packed), packed),
              *[b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]/Contents 4 0 R/Resources<</Font<</F1 3 0 R>>>>>>"] * pages]
    out, at = b"%PDF-1.4\n", []
    for n, body in enumerate(bodies, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    table = b"".join(b"%010d 00000 n \n" % n for n in at)
    return out + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (
        len(at) + 1, table, len(at) + 1, len(out))


@pytest.fixture
def started(monkeypatch):
    """The pids of the children started."""
    pids, real = [], asyncio.create_subprocess_exec

    async def spawn(*argv, **kwargs):
        process = await real(*argv, **kwargs)
        pids.append((process.pid, argv, kwargs))
        return process
    monkeypatch.setattr(document_reader.asyncio, "create_subprocess_exec", spawn)
    return pids


def gone(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


@MAC
@pytest.mark.macos
async def test_a_slow_document_ends_within_the_bound_and_leaves_nothing(ws, monkeypatch, started):  # noqa: F811
    (ws / "slow.pdf").write_bytes(bomb_pdf(8_000_000, pages=400))              # 190,000 lines of text on each page
    monkeypatch.setattr(document_reader, "SECONDS", 2.0)
    with chat():
        begun = time.monotonic()
        result = await read("slow.pdf")
        assert time.monotonic() - begun < 30
        assert result["ok"] is False and "wasn't read within 2 seconds, so reading it was stopped" in result["error"]
        assert file_tools._size_text((ws / "slow.pdf").stat().st_size) in result["error"]
        assert last_read.last(ws / "slow.pdf") == last_read.NEVER
    assert len(started) == 1 and gone(started[0][0])


@MAC
@pytest.mark.macos
async def test_a_stop_ends_the_child(ws, started):  # noqa: F811
    (ws / "slow.pdf").write_bytes(bomb_pdf(8_000_000, pages=400))
    call = asyncio.ensure_future(read("slow.pdf"))
    while not started:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.5)
    assert not gone(started[0][0])
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert gone(started[0][0])


@MAC
@pytest.mark.macos
async def test_a_document_that_takes_too_much_memory_is_stopped(ws, monkeypatch, started):  # noqa: F811
    (ws / "slow.pdf").write_bytes(bomb_pdf(8_000_000, pages=400))
    monkeypatch.setattr(document_reader, "MAX_MEMORY", 150_000_000)
    result = await read("slow.pdf")
    assert "needs more than 0.15 GB of memory" in result["error"] and gone(started[0][0])


@MAC
@pytest.mark.macos
async def test_a_pdf_stream_that_unpacks_to_far_more(ws):  # noqa: F811
    data = bomb_pdf(400_000_000, unit=b"\0" * 1000)
    assert len(data) < 1_000_000
    (ws / "bomb.pdf").write_bytes(data)
    result = await read("bomb.pdf")
    assert "content" not in result and ("can't be read" in result.get("note", "") or "memory" in result.get("error", ""))


@MAC
@pytest.mark.macos
async def test_damaged_and_locked_documents_are_told_without_the_parsers_words(ws):  # noqa: F811
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(DOCUMENTS["report.pdf"][0])))
    writer.encrypt("open sesame", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    (ws / "locked.pdf").write_bytes(out.getvalue())
    assert "is locked with a password" in (await read("locked.pdf"))["note"]
    (ws / "cut.pdf").write_bytes(DOCUMENTS["report.pdf"][0][:300])
    (ws / "cut.docx").write_bytes(DOCUMENTS["letter.docx"][0][:-30])
    for name in ("cut.pdf", "cut.docx"):
        assert (await read(name))["note"].endswith("can't be read: it is damaged, or isn't what its name says.")


@MAC
@pytest.mark.macos
async def test_nothing_a_document_names_is_fetched_and_no_macro_runs(ws, tmp_path):  # noqa: F811
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(0.2)
    url, asked, stop = f"http://127.0.0.1:{server.getsockname()[1]}/x", [], threading.Event()

    def listen():
        while not stop.is_set():
            try:
                asked.append(server.accept()[1])
            except TimeoutError:
                continue
    thread = threading.Thread(target=listen)
    thread.start()
    rel = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" '
           f'Type="{{}}" Target="{url}" TargetMode="External"/></Relationships>')
    kinds = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    word = zipfile.ZipFile(io.BytesIO(DOCUMENTS["letter.docx"][0])).read("word/document.xml")
    outside = {"word/document.xml": word, "word/_rels/settings.xml.rels": rel.format(kinds + "attachedTemplate"),
               "word/_rels/document.xml.rels": rel.format(kinds + "image"), "word/vbaProject.bin": b"Sub AutoOpen()"}
    pdf = DOCUMENTS["report.pdf"][0].replace(b"/Type /Catalog", b"/Type /Catalog /OpenAction << /S /URI /URI (" +
                                             url.encode() + b") >>", 1)
    try:
        (ws / "template.docx").write_bytes(package(outside))
        (ws / "action.pdf").write_bytes(pdf)
        assert "Dear reader" in (await read("template.docx"))["content"]
        assert url.encode() in pdf and "First page words" in (await read("action.pdf"))["content"]
        assert not asked
        with socket.create_connection(server.getsockname(), timeout=5):              # CONTROL: the listener hears a call
            time.sleep(0.4)
        assert len(asked) == 1
    finally:
        stop.set()
        thread.join()
        server.close()


@MAC
@pytest.mark.macos
def test_the_child_reaches_nothing_but_the_program(tmp_path):
    """Code run in the child's own sandbox and environment; each step's CONTROL is the same step without the sandbox."""
    server = socket.create_server(("127.0.0.1", 0))
    (tmp_path / "his.txt").write_text("his words")
    argv, program = document_reader._program()
    steps = {
        "read": f"open({str(tmp_path / 'his.txt')!r}).read()",
        "list": f"__import__('os').listdir({str(tmp_path)!r})",
        "write": f"open({str(tmp_path / 'new.txt')!r}, 'w').write('x')",
        "write-temp": "open('/private/tmp/arslan-test-read-documents', 'w').write('x')",
        "connect": f"__import__('socket').create_connection(('127.0.0.1', {server.getsockname()[1]}), 2)",
        "listen": "__import__('socket').create_server(('127.0.0.1', 0))",
        "run": "__import__('subprocess').run(['/usr/bin/true'], check=True)",
        "fork": "__import__('os').fork() or __import__('os')._exit(0)",
        "service": "look_up(b'com.apple.FSEvents')",
        "service-2": "look_up(b'com.apple.bsd.dirhelper')",
        "terminal": "__import__('os').open('/dev/ptmx', 2)",
        "checkout": f"open({str(Path(document_reader.__file__).parents[2] / 'pyproject.toml')!r}).read(1)",
        # this test's own process, standing for another program of his
        "programs": "told(c.proc_listpids(1, 0, room, size))",
        "program's path": f"told(c.proc_pidpath({os.getpid()}, room, 4096))",
        "program's folder": f"told(c.proc_pidinfo({os.getpid()}, 9, zero, room, 2352))",
        "program's files": f"told(c.proc_pidinfo({os.getpid()}, 1, zero, room, 8192))",
        "table of programs": "table(1, 14, 0)",
        "program's arguments": f"table(1, 49, {os.getpid()})",
        "open sockets": "table_of(b'net.local.stream.pcblist')",
        "itself": "told(c.proc_pidpath(__import__('os').getpid(), room, 4096))",
    }
    code = """if True:
        import ctypes, json, sys
        c, size, zero = ctypes.CDLL(None, use_errno=True), 1 << 20, ctypes.c_uint64(0)
        room = ctypes.create_string_buffer(size)

        def look_up(name):
            port = ctypes.c_uint(0)
            if c.bootstrap_look_up(ctypes.c_uint.in_dll(c, "bootstrap_port"), name, ctypes.byref(port)):
                raise OSError(1, "no")

        def told(got):
            if got <= 0:
                raise OSError(ctypes.get_errno(), "no")

        def table(*name):
            told(1 - (c.sysctl((ctypes.c_int * len(name))(*name), len(name), room,
                               ctypes.byref(ctypes.c_size_t(size)), None, 0) != 0))

        def table_of(name):
            told(1 - (c.sysctlbyname(name, room, ctypes.byref(ctypes.c_size_t(size)), None, 0) != 0))

        out = {}
        for name, step in json.loads(sys.argv[1]).items():
            try:
                eval(step)
                out[name] = "done"
            except OSError as exc:
                out[name] = exc.errno
        print(json.dumps(out))"""
    run = [*argv[:argv.index("-c")], "-c", code, json.dumps(steps)]
    free = subprocess.run(run, env=document_reader._env(), capture_output=True, text=True, timeout=30)
    held = subprocess.run(["/usr/bin/sandbox-exec", "-p", document_reader.profile(Path(argv[0]), program), *run],
                          env=document_reader._env(), capture_output=True, text=True, timeout=30)
    Path("/private/tmp/arslan-test-read-documents").unlink(missing_ok=True)
    server.close()
    assert json.loads(free.stdout) == dict.fromkeys(steps, "done"), free.stderr
    assert json.loads(held.stdout) == {**dict.fromkeys(steps, errno.EPERM), "itself": "done"}, held.stderr


@MAC
@pytest.mark.macos
def test_the_child_becomes_no_other_program():
    argv, program = document_reader._program()
    run = [*argv[:argv.index("-c")], "-c", "import os; os.execv('/bin/echo', ['echo', 'ran'])"]
    clean = document_reader._env()
    assert subprocess.run(run, env=clean, capture_output=True, text=True, timeout=30).stdout == "ran\n"         # CONTROL
    held = subprocess.run(["/usr/bin/sandbox-exec", "-p", document_reader.profile(Path(argv[0]), program), *run],
                          env=clean, capture_output=True, text=True, timeout=30)
    assert held.stdout == "" and "PermissionError" in held.stderr


@MAC
@pytest.mark.macos
async def test_the_child_is_given_no_secret_and_no_path(ws, monkeypatch, started):  # noqa: F811
    monkeypatch.setenv("ARSLAN_SECRET_KEY", "invented-secret-value")
    monkeypatch.setenv("SOME_API_KEY", "invented-secret-value")
    (ws / "Private name.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    assert "Dear reader" in (await read("Private name.docx"))["content"]
    _pid, argv, kwargs = started[0]
    told = " ".join(map(str, argv)) + json.dumps(kwargs["env"])
    assert "invented-secret-value" not in told and "Private name" not in told
    assert set(kwargs["env"]) == {"PATH", "HOME", "ARSLAN_DATA_DIR", "ARSLAN_SECRET_KEY_FILE", "LC_ALL"}
    assert kwargs["env"]["ARSLAN_SECRET_KEY_FILE"] == "" and kwargs["start_new_session"]


@MAC
@pytest.mark.macos
async def test_ten_documents_at_once_run_two_at_a_time(ws, monkeypatch):  # noqa: F811
    now, most, real = [0], [0], document_reader._run

    async def run(*args):
        now[0] += 1
        most[0] = max(most[0], now[0])
        try:
            return await real(*args)
        finally:
            now[0] -= 1
    monkeypatch.setattr(document_reader, "_run", run)
    for n in range(6):
        (ws / f"{n}.docx").write_bytes(word_bytes([f"number {n}"]))
    results = await asyncio.gather(*(read(f"{n}.docx") for n in range(6)))
    assert [f"number {n}" in r["content"] for n, r in enumerate(results)] == [True] * 6 and most[0] == 2


def stand_in(monkeypatch, code: str) -> None:
    """The child runs `code` in the readers' place, in the same sandbox."""
    argv, program = document_reader._program()
    monkeypatch.setattr(document_reader, "_program", lambda: ([*argv[:argv.index("-c")], "-c", code], program))


#: A child that sends pictures without end and never listens; `size`: of each.
def pictures(size: int) -> str:
    return ("import struct, sys\nbody = b'\\x89PNG\\r\\n\\x1a\\n\\0\\0\\0\\rIHDR' + struct.pack('>II', 100, 100)\n"
            f"body = body.ljust({size}, b'x')\nwhile True:\n    sys.stdout.buffer.write(b'P' + struct.pack('>I', {size}) + body)")


@MAC
@pytest.mark.macos
@pytest.mark.parametrize("how", ["slow", "stop"])
async def test_a_child_that_floods_ends_with_the_call_and_leaves_its_place(ws, monkeypatch, started, how):  # noqa: F811
    """Killed while a picture is still coming in: the pipe is held then, and the call must not wait for its end."""
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    looking = asyncio.Event()

    async def looks(*_):
        looking.set()
        await asyncio.sleep(60)
    with monkeypatch.context() as flood:
        flood.setattr(document_reader, "SECONDS", 2.0 if how == "slow" else 60.0)
        flood.setattr(document_reader, "_recognise", looks)
        stand_in(flood, pictures(1_000_000))
        calls = [asyncio.ensure_future(read("a.docx")) for _ in range(document_reader.AT_ONCE)]
        if how == "stop":
            await asyncio.wait_for(looking.wait(), 20)
            await asyncio.sleep(0.5)                        # what the pipe holds before it is paused has come in
            for call in calls:
                call.cancel()
        _, hang = await asyncio.wait(calls, timeout=10)
        assert not hang
        for call in calls:
            assert call.cancelled() if how == "stop" else "wasn't read within 2 seconds" in call.result()["error"]
    assert len(started) == 2 and all(gone(pid) for pid, *_ in started)
    assert "Dear reader" in (await asyncio.wait_for(read("a.docx"), 20))["content"]


@MAC
@pytest.mark.macos
async def test_a_picture_past_the_limit_ends_the_document_and_the_memory_comes_back(ws, monkeypatch):  # noqa: F811
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    looked = []

    async def looks(png, *_):
        looked.append(len(png))
        return "", ocr_vision.NO_TEXT
    monkeypatch.setattr(document_reader, "_recognise", looks)
    stand_in(monkeypatch, pictures(20_000_000))
    before = document_reader.footprint(os.getpid())
    assert "can't be read" in (await read("a.docx"))["note"]
    assert looked == [20_000_000] * ingest.VISION_PDF_MAX_PAGES
    assert document_reader.footprint(os.getpid()) - before < 200_000_000           # of 720 MB of pictures


@MAC
@pytest.mark.macos
async def test_a_frame_larger_than_its_kind_may_be_is_refused_by_its_length(ws, monkeypatch):  # noqa: F811
    """The rest never comes: waiting for it would end as "slow"."""
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    monkeypatch.setattr(document_reader, "SECONDS", 5.0)
    for head in (b"P" + struct.pack(">I", entry.MAX_PAGE + 1), b"R" + struct.pack(">I", entry.MAX_RESULT + 1)):
        stand_in(monkeypatch, f"import sys, time; sys.stdout.buffer.write({head!r}); sys.stdout.flush(); time.sleep(60)")
        assert "can't be read" in (await read("a.docx")).get("note", "slow")


@MAC
@pytest.mark.macos
def test_a_recognised_picture_leaves_no_memory_behind():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (400, 400), "white").save(out, "PNG")
    pad = b"\0" * 30_000_000                                # a PNG chunk no reader looks into
    png = out.getvalue()
    png = png[:33] + struct.pack(">I", len(pad)) + b"prVt" + pad + struct.pack(">I", zlib.crc32(b"prVt" + pad)) + png[33:]
    languages = ocr_vision.supported_languages()[:1]
    held = []
    for _ in range(12):
        assert ocr_vision.recognize(png, languages=languages) == ("", ocr_vision.NO_TEXT)
        held.append(document_reader.footprint(os.getpid()))
    assert held[-1] - held[3] < 60_000_000                  # of 240 MB


def test_a_child_that_never_stops_working_is_ended_by_the_kernel():
    """Its server may be gone, with nothing left to watch it: started alone here."""
    code = ("import server.document_reader_entry as entry\nentry.CPU_SECONDS = 1\n"
            "def works(*_):\n    while True:\n        pass\nentry._result = works\nentry.run()")
    alone = subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(entry.__file__).parents[1],
                           input=entry.frame(b"H", b"{}") + entry.frame(b"D", b"x"), capture_output=True, timeout=30)
    assert alone.returncode in (-signal.SIGXCPU, -signal.SIGKILL), alone.stderr[-300:]


@MAC
@pytest.mark.macos
def test_the_child_loads_no_recogniser():
    code = ("import sys\nif sys.argv[1] == 'child':\n    import server.document_reader_entry as entry\n"
            "    data = sys.stdin.buffer.read()\n"
            "    assert 'Dear reader' in entry._result({'name': 'a.docx', 'recognise': True}, data, None)['text']\n"
            "else:\n    import server.services.ocr_vision\nprint('objc' in sys.modules)")
    for who, loaded in (("server", b"True"), ("child", b"False")):                  # the first is the CONTROL
        ran = subprocess.run([sys.executable, "-B", "-c", code, who], cwd=Path(entry.__file__).parents[1],
                             input=DOCUMENTS["letter.docx"][0], capture_output=True, timeout=30)
        assert ran.stdout.split()[-1:] == [loaded], ran.stderr[-300:]


async def test_a_document_of_nothing_but_spaces_has_no_text(ws, monkeypatch):  # noqa: F811
    async def run(*_):
        return {"text": " \n\t ", "truncated": False, "of_chars": 4}
    monkeypatch.setattr(document_reader, "_run", run)
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    result = await read("a.docx")
    assert result["note"].startswith("No text was found in this Word document") and "content" not in result


def test_half_of_a_character_never_leaves_the_child(monkeypatch):
    for name in ("is_available", "read_locally"):           # `_result` replaces them, for good in the child
        owner = ocr_vision if name == "is_available" else ocr_fallback
        monkeypatch.setattr(owner, name, getattr(owner, name))
    monkeypatch.setitem(sys.modules, "Vision", None)
    monkeypatch.setattr(extract, "read_document", lambda *_: ("a\ud800b \ud83d\ude00", False, None))
    out = entry._result({"name": "a.docx", "recognise": False}, b"", None)
    assert out["text"] == "a\ufffdb \U0001f600" and out["of_chars"] == 5


def test_the_tool_waits_longer_than_the_reader():
    """Else its own limit ends the call first, and the reader's words are never said."""
    assert document_reader.WAIT + document_reader.SECONDS + 10 <= file_tools.ReadFileExecutor.timeout_s \
        <= tool_time.MOST_S
    assert document_reader.RECOGNISE_S + 10 <= document_reader.SECONDS


# ── the two places, and the time ───────────────────────────────────────────

async def test_with_both_places_taken_by_slow_documents_a_third_is_told_to_try_again(ws, monkeypatch):  # noqa: F811
    monkeypatch.setattr(document_reader, "WAIT", 0.3)
    monkeypatch.setattr(document_reader, "SECONDS", 1.5)
    monkeypatch.setattr(file_tools.ReadFileExecutor, "timeout_s", 2.5)
    parsed = []

    async def run(kind, data, *_):
        parsed.append(data)
        await asyncio.sleep(60)
    monkeypatch.setattr(document_reader, "_run", run)
    for n in range(3):
        (ws / f"{n}.docx").write_bytes(word_bytes([f"number {n}"]))
    async with asyncio.timeout(file_tools.ReadFileExecutor.timeout_s):              # what the tool loop puts around it
        results = await asyncio.gather(*(read(f"{n}.docx") for n in range(3)))
    third, *others = sorted((r["error"] for r in results if not r["ok"]), key=lambda said: "two other" not in said)
    assert len(others) == 2 == len(parsed) and all("wasn't read within 2 seconds, so" in said for said in others)
    assert third.endswith("wasn't read: two other documents were being read, and neither was done within "
                                   "0 seconds. Read this one again.")


async def test_the_time_of_a_document_starts_when_it_has_a_place(ws, here, monkeypatch):  # noqa: F811
    monkeypatch.setattr(document_reader, "SECONDS", 0.6)
    monkeypatch.setattr(document_reader, "AT_ONCE", 1)
    real = document_reader._run

    async def run(*args):
        await asyncio.sleep(0.4)
        return await real(*args)
    monkeypatch.setattr(document_reader, "_run", run)
    for n in range(3):
        (ws / f"{n}.docx").write_bytes(word_bytes([f"number {n}"]))
    results = await asyncio.gather(*(read(f"{n}.docx") for n in range(3)))
    assert [f"number {n}" in r.get("content", "") for n, r in enumerate(results)] == [True] * 3


async def test_a_stop_while_it_waits_takes_no_place(ws, here, monkeypatch):  # noqa: F811
    monkeypatch.setattr(document_reader, "AT_ONCE", 1)
    monkeypatch.setattr(document_reader, "WAIT", 10.0)
    go, inside, real = asyncio.Event(), asyncio.Event(), document_reader._run

    async def run(*args):
        inside.set()
        await go.wait()
        return await real(*args)
    monkeypatch.setattr(document_reader, "_run", run)
    (ws / "a.docx").write_bytes(word_bytes(["words"]))
    holds = asyncio.ensure_future(read("a.docx"))
    await begun(inside.is_set, "the read that holds the place")
    waits = asyncio.ensure_future(read("a.docx"))
    await begun(lambda: document_reader._slots[asyncio.get_running_loop()]._waiters, "the wait for a place")
    waits.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waits
    go.set()
    assert "words" in (await holds)["content"] and "words" in (await read("a.docx"))["content"]


async def test_a_stop_just_as_a_place_comes_free_gives_it_back(ws, here):  # noqa: F811
    asked = asyncio.Event()

    class Late(asyncio.Semaphore):
        async def acquire(self):
            asked.set()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.sleep(60)
            return await super().acquire()
    place = document_reader._slots[asyncio.get_running_loop()] = Late(1)
    (ws / "a.docx").write_bytes(word_bytes(["words"]))
    call = asyncio.ensure_future(read("a.docx"))
    await begun(asked.is_set, "the wait for a place")
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert not place.locked() and here.parsed == []


def test_a_place_mark_comes_after_an_empty_line():
    lines = ["[page 1]", "see", "[page 2]", "", "[page 2]", "", "[page 1]"]
    assert [*document_reader.marks(lines, (1, 2))] == [(0, 1), (4, 2)]


@pytest.fixture
def recogniser(monkeypatch):
    """The recogniser: it reads "words of page N" (by the size of the page's picture). On a page of `stuck` the time is
    over at once, as `within` says it, so how fast this Mac is decides nothing; on one of `endless` it never ends.
    `looked`: the pages it was given."""
    from PIL import Image
    state = SimpleNamespace(stuck=set(), endless=set(), looked=[])

    async def looks(png, *_):
        page = Image.open(io.BytesIO(png)).width - 400
        state.looked.append(page)
        if page in state.stuck:
            raise TimeoutError
        if page in state.endless:
            await asyncio.sleep(60)
        return f"words of page {page}\nand a second line", ocr_vision.OK
    monkeypatch.setattr(document_reader, "_recognise", looks)
    monkeypatch.setattr(ocr_vision, "is_available", lambda: True)
    return state


def numbered(*kinds: str) -> bytes:
    """`drawn`, with each page a little wider than the one before."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(drawn(*kinds))))
    for n, page in enumerate(writer.pages, 1):
        page.mediabox = page.cropbox = RectangleObject((0, 0, 200 + n / 2, 300))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@MAC
@pytest.mark.macos
@pytest.mark.parametrize("kinds", ["#####", "N####", "N##N#"])
async def test_a_scan_there_is_no_time_for_gives_its_pages_and_goes_on(ws, recogniser, kinds):  # noqa: F811
    pages = numbered(*(k if k == "#" else "Native words on this page, enough to be a text" for k in kinds))
    (ws / "scan.pdf").write_bytes(pages)
    scans = [n for n, k in enumerate(kinds, 1) if k == "#"]
    late = scans[2:]
    recogniser.stuck = {late[0]}
    with chat():
        first = await read("scan.pdf")
        assert all((f"words of page {n}\n" in first["content"]) is (n not in late) for n in scans)
        assert first["ok"] and recogniser.looked == scans[:3]                       # one was begun, none after it
        said = "s 4-5" if late == [4, 5] else "s 3-5" if late == [3, 4, 5] else " 5"
        at = int(first["note"].rsplit("offset ", 1)[1].split()[0])
        assert first["note"] == (f"Not read yet: the pictures or scans on page{said}. The time one call has for them "
                                 f"was over; call read_file again with offset {at} to go on with them.")
        lines = first["content"].splitlines(keepends=True)
        assert lines[at].strip() == f"[page {late[0]}]"
        recogniser.stuck, recogniser.looked = {late[-1]} if len(late) > 1 else set(), []
        if len(late) > 1:                                                           # the same call again goes on as well
            again = await read("scan.pdf")
            assert f"words of page {late[0]}\n" in again["content"] and recogniser.looked == late
            at, lines = int(again["note"].rsplit("offset ", 1)[1].split()[0]), again["content"].splitlines(keepends=True)
            first, late = again, late[-1:]
            recogniser.stuck, recogniser.looked = set(), []
        other = await read("scan.pdf", offset=at + 1)                               # any other part: the text it has
        assert other["note"] == first["note"] and recogniser.looked == []
        second = await read("scan.pdf", offset=at)
        assert recogniser.looked == late and "note" not in second                   # and none a second time
        assert all(f"words of page {n}\n" in second["content"] for n in late)
        whole = await read("scan.pdf")
        assert recogniser.looked == late and "".join(lines[:at]) + second["content"] == whole["content"]


@MAC
@pytest.mark.macos
async def test_a_page_that_came_too_late_to_be_looked_at_isnt_passed_over(ws, recogniser, monkeypatch):  # noqa: F811
    real, frames = document_reader._frame, []

    async def late(stream):
        frames.append(1)
        got = await real(stream)
        if len(frames) == 1:
            await asyncio.sleep(0.8)                        # of the one second for recognition
        return got
    monkeypatch.setattr(document_reader, "_frame", late)
    monkeypatch.setattr(document_reader, "RECOGNISE_S", 1.0)
    recogniser.endless = {1}
    (ws / "scan.pdf").write_bytes(numbered(*"##"))
    assert "Not read yet: the pictures or scans on pages 1-2." in (await read("scan.pdf"))["note"]


@MAC
@pytest.mark.macos
async def test_a_page_that_never_ends_is_left_when_the_time_is_over(ws, recogniser, monkeypatch):  # noqa: F811
    """On the real clock. Whether page 1 counts as passed over depends on how fast the child started, so it isn't asked."""
    monkeypatch.setattr(document_reader, "RECOGNISE_S", 3.0)
    recogniser.endless = {1}
    (ws / "scan.pdf").write_bytes(numbered(*"##"))
    result = await read("scan.pdf")
    assert result["ok"] and "content" not in result and "Not read yet: the pictures or scans on page" in result["note"]
    assert recogniser.looked in ([1], [])                   # none is begun after it


@MAC
@pytest.mark.macos
@pytest.mark.parametrize("kinds", ["##", "N##"])
async def test_a_second_call_that_reads_no_page_stops_asking_for_a_third(ws, recogniser, started, monkeypatch, kinds):  # noqa: F811
    """The first picture comes after the time for recognition is over, each time."""
    real, on = document_reader._frame, "1-2" if kinds == "##" else "2-3"

    async def late(stream):
        got = await real(stream)
        await asyncio.sleep(0.3)
        return got
    monkeypatch.setattr(document_reader, "_frame", late)
    monkeypatch.setattr(document_reader, "RECOGNISE_S", 0.2)
    (ws / "scan.pdf").write_bytes(numbered(*(k if k == "#" else "Native words on this page, enough of them" for k in kinds)))
    with chat():
        first = await read("scan.pdf")
        assert f"Not read yet: the pictures or scans on pages {on}." in first["note"] and "read_file again" in first["note"]
        for _ in range(2):
            again = await read("scan.pdf")
            assert again["ok"] and again["note"].endswith(f"No text was read from the pictures or scans on pages {on}.")
            assert "again" not in again["note"] and "yet" not in again["note"]
            assert again.get("content") == first.get("content")
        assert len(started) == 2 and recogniser.looked == []            # the third call has nothing left to try


@MAC
@pytest.mark.macos
async def test_a_child_that_claims_pages_for_later_is_asked_twice_at_most(ws, monkeypatch, started):  # noqa: F811
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    says = entry.frame(b"R", json.dumps({"text": "his words", "truncated": False, "of_chars": 9,
                                         "pages": {"count": 1, "late": [1]}}).encode())
    stand_in(monkeypatch, f"import sys; sys.stdin.buffer.read(20); sys.stdout.buffer.write({says!r}); sys.stdout.flush()")
    with chat():
        notes = [(await read("a.docx"))["note"] for _ in range(4)]
    assert "read_file again" in notes[0] and not any("again" in note for note in notes[1:]) and len(started) == 2


@MAC
@pytest.mark.macos
@pytest.mark.parametrize("ends", ["busy", "slow"])
async def test_a_second_try_that_fails_still_gives_what_there_is(ws, recogniser, monkeypatch, ends):  # noqa: F811
    (ws / "scan.pdf").write_bytes(numbered(*"####"))
    recogniser.stuck = {3}
    with chat():
        first = await read("scan.pdf")
        at = int(first["note"].rsplit("offset ", 1)[1].split()[0])
        recogniser.stuck, places = set(), document_reader._slots[asyncio.get_running_loop()]
        with monkeypatch.context() as failing:
            if ends == "busy":
                failing.setattr(document_reader, "WAIT", 0.2)
                await places.acquire(), await places.acquire()
            else:
                failing.setattr(document_reader, "SECONDS", 0.05)
            second = await read("scan.pdf")
        assert second["ok"] and second["content"] == first["content"]
        if ends == "busy":                                  # nothing was tried: the next call may still go on
            places.release(), places.release()
            assert "two other documents were being read" in second["note"] and second["note"].endswith(first["note"])
            assert "words of page 4" in (await read("scan.pdf", offset=at))["content"]
        else:
            assert "wasn't read within" in second["note"] and "again" not in second["note"]
            assert second["note"].endswith("No text was read from the pictures or scans on pages 3-4.")
            assert (await read("scan.pdf"))["content"] == first["content"] and recogniser.looked == [1, 2, 3]


async def test_a_failed_second_try_leaves_what_another_call_read_meanwhile(ws, monkeypatch):  # noqa: F811
    (ws / "scan.pdf").write_bytes(numbered(*"##"))
    some = document_reader.Document("some", pages=2, late=(1, 2))
    more = document_reader.Document("some and more", pages=2)

    async def reads(*_, before=None, **__):
        if before is None:
            return some
        last_read._documents[next(iter(last_read._documents))] = more           # by the other call, just now
        raise document_reader.NotRead("slow")
    monkeypatch.setattr(document_reader, "read", reads)
    with chat():
        assert [(await read("scan.pdf"))["content"] for _ in range(3)] == ["some", "some", "some and more"]


@MAC
@pytest.mark.macos
async def test_what_was_recognised_is_never_put_into_a_file_saved_since(ws, recogniser, monkeypatch):  # noqa: F811
    (ws / "scan.pdf").write_bytes(numbered(*"###"))
    recogniser.stuck = {2}
    with chat():
        await read("scan.pdf")
        recogniser.stuck, recogniser.looked, real = set(), [], last_read.version

        def version(fd):
            seen = real(fd)
            (ws / "scan.pdf").write_bytes(numbered(*"##"))              # saved just after its version was taken
            return seen
        monkeypatch.setattr(last_read, "version", version)
        assert "words of page 1\n" in (await read("scan.pdf"))["content"] and recogniser.looked == [1, 2]


@MAC
@pytest.mark.macos
async def test_the_same_call_again_goes_on_too_and_no_page_holds_up_the_rest(ws, recogniser):  # noqa: F811
    (ws / "scan.pdf").write_bytes(numbered(*"###"))
    recogniser.stuck = {1, 2}
    with chat():
        first = await read("scan.pdf")                      # its first page took all the time: passed over from now on
        assert first["ok"] and "content" not in first and first["pages"] == 3
        assert first["note"].startswith("No text was read yet from this PDF (") and "on pages 2-3. The" in first["note"]
        assert "read from the pictures or scans on page 1." in first["note"]
        second = await read("scan.pdf")
        assert "on page 3. The" in second["note"]
        third = await read("scan.pdf")
        assert "words of page 3" in third["content"] and recogniser.looked == [1, 2, 3]
        assert third["note"] == "No text was read from the pictures or scans on pages 1-2."


async def test_a_frame_in_very_small_pieces_takes_its_own_size():
    """Not the many times more that an object for each piece takes."""
    import tracemalloc
    size = 400_000

    class Trickle:
        async def readexactly(self, _):
            return b"P" + struct.pack(">I", size)

        async def read(self, _):
            return bytes(bytearray(b"xx"))              # an object of its own each time
    tracemalloc.start()
    try:
        letter, body = await document_reader._frame(Trickle())
        assert (letter, bytes(body)) == (b"P", b"x" * size) and tracemalloc.get_traced_memory()[1] < 4 * size
    finally:
        tracemalloc.stop()


@MAC
@pytest.mark.macos
async def test_an_answer_that_is_no_answer_is_a_document_not_read(ws, monkeypatch):  # noqa: F811
    """A child taken over by a document says what it likes: only frames of the known kinds and sizes are taken."""
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    good = {"text": "his words", "truncated": False, "of_chars": 9}
    for says, taken in ((b"R\xff\xff\xff\xff", False), (b"X\0\0\0\1x", False), (b"", False), (b"R\0\0\0\x09[", False),
                        (entry.frame(b"R", json.dumps(good).encode() + b" ")[:-1], False),      # ends before its length
                        (entry.frame(b"R", b"null"), False), (entry.frame(b"R", b"{}"), False),
                        (entry.frame(b"R", b"[" * 65536), False), (entry.frame(b"R", json.dumps(good).encode()), True),
                        (entry.frame(b"R", json.dumps({**good, "text": "\ud800"}).encode()), False),
                        (entry.frame(b"R", json.dumps({**good, "pages": {"count": 1, "blank": ["x"]}}).encode()), False),
                        *((entry.frame(b"R", json.dumps({**good, **odd}).encode()), False) for odd in (
                            {"of_chars": float("inf")}, {"of_chars": -1}, {"pages": {"count": float("inf")}},
                            {"pages": {"count": 1_000_001}}, {"pages": {"count": -1}},
                            {"pages": {"count": 3, "listed": [0]}}, {"pages": {"count": 3, "blank": [4]}},
                            {"pages": {"count": 3, "unread": [2, 1]}}, {"pages": {"count": 3, "past": [2, 2]}},
                            {"pages": {"count": 3, "late": [2, 1]}})),
                        (entry.frame(b"R", json.dumps({**good, "pages": {"count": 3, "listed": [1, 3]}}).encode()), True)):
        stand_in(monkeypatch, f"import sys; sys.stdin.buffer.read(20); sys.stdout.buffer.write({says!r}); "
                              "sys.stdout.flush()")
        result = await read("a.docx")
        assert result.get("content") == "his words" if taken else "can't be read" in result["note"], says


@MAC
@pytest.mark.macos
async def test_a_child_that_ends_just_before_it_is_stopped_keeps_its_answer(ws, monkeypatch):  # noqa: F811
    """macOS refuses to signal a group whose one process has ended and isn't collected: shown first, then told of the
    real child, whose moment can't be timed."""
    ended = subprocess.Popen(["/usr/bin/true"], start_new_session=True)
    with pytest.raises(PermissionError):
        for _ in range(100):
            time.sleep(0.05)
            os.killpg(ended.pid, 0)
    ended.wait()
    real, told = os.killpg, []

    def refused(pid, sig):
        with contextlib.suppress(OSError):
            real(pid, sig)
        told.append(pid)
        raise PermissionError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(document_reader.os, "killpg", refused)
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    for _ in range(5):                                      # the child may be collected already: then nothing is signalled
        assert "Dear reader" in (await read("a.docx")).get("content", "")
        if told:
            break
    assert told


@MAC
@pytest.mark.macos
async def test_the_packaged_programs_own_way_in(monkeypatch, tmp_path):
    """The packaged server starts itself with `--read-document`: that mode of its entry, from source, in the same sandbox
    (its frozen form runs in `--selftest`, whose probe is run here too)."""
    from tests.server.test_packaging_entry import _ENTRY, _load_entry
    argv, program = document_reader._program()
    code = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.argv = ['arslan-server', '--read-document']; "
            f"runpy.run_path({str(_ENTRY)!r}, run_name='__main__')")
    monkeypatch.setattr(document_reader, "_program", lambda: (
        [*argv[:argv.index("-c")], "-c", code, argv[-1]], [*program, _ENTRY]))
    for name, (data, holds) in DOCUMENTS.items():
        kind = name.rsplit(".")[-1].lower()
        assert holds in (await document_reader.read(kind, data, ui_language=None, ocr_languages=None)).text
    probe = next(check for name, check, _ in _load_entry()._lazy_resource_probes() if name == "document reader")
    assert (await asyncio.to_thread(probe))[0] is True
    monkeypatch.undo()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert document_reader._program() == ([sys.executable, "--read-document"], [Path(sys.executable), tmp_path])


async def test_only_a_picture_of_a_page_goes_to_the_recogniser(monkeypatch):
    seen = []
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda png, **_: seen.append(png) or ("words", "ok"))
    head = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
    fine = head + (1000).to_bytes(4, "big") * 2
    assert await document_reader._recognise(fine, None, None) == ("words", "ok")
    for bad in (b"GIF89a" + b"\0" * 40, head + (50_000).to_bytes(4, "big") * 2, head, fine[:23], b""):
        assert await document_reader._recognise(bad, None, None) == ("", "error")
    assert seen == [fine]


async def test_with_no_sandbox_nothing_is_parsed(ws, monkeypatch, started):  # noqa: F811
    monkeypatch.setattr(document_reader.code_sandbox, "_seatbelt_wrapper", lambda profile=None: None)
    (ws / "a.docx").write_bytes(DOCUMENTS["letter.docx"][0])
    result = await read("a.docx")
    assert result["ok"] is False and "a sandbox that only macOS has" in result["error"] and not started


# ── no write over a file that isn't text ───────────────────────────────────

@pytest.mark.parametrize("name, what", [("report.pdf", "a PDF"), ("letter.docx", "a Word document"),
                                        ("table.xlsx", "an Excel workbook"), ("Deck.PPTX", "a PowerPoint deck"),
                                        ("shot.png", "a PNG image"), ("a.bin", "a binary file")])
async def test_a_write_over_a_file_that_isnt_text_is_refused(ws, here, name, what):  # noqa: F811
    data = {"shot.png": b"\x89PNG\r\n\x1a\n" + b"\0" * 50, "a.bin": bytes(range(256)) * 8}.get(name) or DOCUMENTS[name][0]
    (ws / name).write_bytes(data)
    for reads in (False, True):
        with chat(str(reads)):
            if reads:
                assert (await read(name))["ok"]
            for refused in (await write(name, "plain words"), await edit(name, "P", "Q")):
                assert refused["ok"] is False and refused["executed"] is False and refused["code"] == "not_text", refused
                assert f"is {what}, not text" in refused["error"]
                assert "new file" in refused["error"] and "a command that writes that format" in refused["error"].replace(
                    "Use a", "a")
    assert (await write(name, "outside any conversation"))["code"] == "not_text"
    assert (ws / name).read_bytes() == data and not [p for p in ws.iterdir() if p.name.endswith(".tmp")]


async def test_the_refusal_says_how_text_gets_that_name_and_that_way_works(ws, here):  # noqa: F811
    (ws / "report.pdf").write_bytes(DOCUMENTS["report.pdf"][0])
    with chat():
        assert (await read("report.pdf"))["ok"]
        refused = await write("report.pdf", "plain words")
        assert refused["error"].endswith("Use a new file name, or a command that writes that format. For text under this "
                                         "very name, the old file has to go to the Trash first, if the user wants that.")
        (ws / "report.pdf").rename(ws.parent / "in-the-trash.pdf")          # a stand-in: never the real Trash
        assert (await write("report.pdf", "plain words"))["ok"]
    assert (ws / "report.pdf").read_text() == "plain words"


async def test_it_is_the_file_as_it_is_when_the_write_lands(ws, monkeypatch):  # noqa: F811
    """A deck saved over the text file between the first look and the swap; and a text file that was a deck once."""
    data, real = DOCUMENTS["Deck.PPTX"][0], file_tools.checkpoints.replacing

    def his_save(run_id, name, folder):
        (ws / "notes.md").write_bytes(data)
        return real(run_id, name, folder)
    monkeypatch.setattr(file_tools.checkpoints, "replacing", his_save)
    with chat():
        await read("notes.md")
        assert (await write("notes.md", "plain words"))["code"] == "not_text"
        assert (ws / "notes.md").read_bytes() == data
        monkeypatch.setattr(file_tools.checkpoints, "replacing", real)
        (ws / "notes.md").write_text("text again\n")
        await read("notes.md")
        assert (await write("notes.md", "plain words"))["ok"]
        assert (await write("new.docx", "a new file, as asked"))["ok"]


# ── the pair: found by name, then read ─────────────────────────────────────

@MAC
@pytest.mark.macos
async def test_where_is_the_deck_and_what_does_its_fifth_slide_say(env, monkeypatch):  # noqa: F811
    """A stand-in model that uses only what it is shown: the path from the search's result, the words from the read's."""
    from server.db import session as db_session
    from server.registry import executors
    from tests.server import scripted_turn
    plan = env / "Documents" / "2026" / "Aurora launch plan.pptx"
    plan.parent.mkdir()
    plan.write_bytes(deck(["Aurora", "Why now", "Who for", "What it costs", "Ship on the 14th of March"]))
    (env / "Desktop" / "aurora.txt").write_text("not the deck")
    turn, real = scripted_turn.Turn(), {key: executors.EXECUTORS[key] for key in ("search_files", "read_file")}
    replies = [scripted_turn.call("search_files", {"glob": "aurora"}), scripted_turn.Reply(), scripted_turn.Reply()]

    async def working_folder():
        return env / "ws"

    def the_real_tools():
        monkeypatch.setattr(file_tools, "_workspace_root", working_folder)
        for key, executor in real.items():
            monkeypatch.setitem(executors.EXECUTORS, key, executor)

    def open_what_it_found():
        path = re.search(r'~/[^"]*\.pptx', turn.added(1)).group()
        replies[1].calls = scripted_turn.call("read_file", {"path": path}, "c2").calls

    def say_what_it_read():
        said = turn.added(2).split("[ppt/slides/slide5.xml#paragraph=1] ")[1]
        replies[2].content = "Its fifth slide says: " + said[:len("Ship on the 14th of March")]
    turn.before_reply = [the_real_tools, open_what_it_found, say_what_it_read]
    await scripted_turn.run_turn(turn, monkeypatch, db_session.AsyncSessionLocal, replies,
                                 tools=scripted_turn.table("search_files", "read_file", "run_command"))
    assert turn.returned["final"] == "Its fifth slide says: Ship on the 14th of March"
    assert [r["tool"] for r in turn.results()] == ["search_files", "read_file"] and not turn.cards and not turn.ran
