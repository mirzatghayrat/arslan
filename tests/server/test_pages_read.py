"""A read of a long file or document says which part it covered and how much there is (0.1.69), so the model neither
claims the whole nor reads the same part twice."""
import io
import json

import pytest

from server.orchestrator import context_window, tool_loop
from server.services import extract, ingest
from tests.server.test_file_tools import ws  # noqa: F401
from tests.server.test_write_what_was_read import read


def as_sent(result) -> str:
    """The result as the model gets it."""
    convo = []
    tool_loop._record_tool_result("read_file", {"path": "x"}, dict(result), lambda e: None, [], "{}", convo)
    return convo[-1]["content"]


async def test_a_long_file_is_read_to_its_end_by_what_each_part_says(ws):  # noqa: F811
    body = "".join(f"row {i} \"quoted\"\t\\ 你好\n" for i in range(1500))
    (ws / "long.txt").write_text(body)
    got, offset, steps = "", 0, 0
    while True:
        part = await read("long.txt", **({"offset": offset} if offset else {}))
        sent = as_sent(part)
        assert "saved to" not in sent and len(json.dumps(part, ensure_ascii=False)) <= context_window.current().result_chars
        lines = part["content"].count("\n")
        got, first, offset, steps = got + part["content"], offset + 1, offset + lines, steps + 1
        assert part["pages_read"].startswith(f"lines {first}-{offset} of 1500") and part["pages_read"] in sent
        if not part["truncated"]:
            break
        assert part["pages_read"].endswith(f"; offset {offset} goes on")
    assert got == body and offset == 1500 and part["pages_read"] == f"lines {first}-1500 of 1500"
    assert steps <= len(json.dumps(body, ensure_ascii=False)) // 7_000 + 1             # each part is well filled


async def test_a_file_shown_whole_says_nothing_more(ws):  # noqa: F811
    for args in ({}, {"offset": 0}, {"limit": 50}):
        whole = await read("notes.md", **args)
        assert whole["content"] == (ws / "notes.md").read_text() and whole["truncated"] is False
        assert "pages_read" not in whole


async def test_asked_for_a_part(ws):  # noqa: F811
    (ws / "ten.txt").write_text("".join(f"{i}\n" for i in range(1, 11)))
    part = await read("ten.txt", offset=2, limit=3)
    assert (part["content"], part["pages_read"], part["truncated"]) == ("3\n4\n5\n", "lines 3-5 of 10; offset 5 goes on", True)
    last = await read("ten.txt", offset=8, limit=9)
    assert (last["content"], last["pages_read"], last["truncated"]) == ("9\n10\n", "lines 9-10 of 10", False)
    past = await read("ten.txt", offset=10)
    assert past["ok"] and past["content"] == "" and past["pages_read"] == "nothing: line 10 is the last"


async def test_a_larger_model_gets_larger_parts(ws):  # noqa: F811
    (ws / "long.txt").write_text("a line of text\n" * 5000)
    small = await read("long.txt")
    token = context_window._TURN.set(context_window.Limits(result_chars=32_000))
    try:
        large = await read("long.txt")
        assert "saved to" not in as_sent(large)
    finally:
        context_window._TURN.reset(token)
    assert len(large["content"]) > 3 * len(small["content"])


@pytest.mark.parametrize("line", ["x" * 50_000, "\t\"" * 25_000], ids=["plain", "escaped"])
async def test_a_line_too_long_to_show_says_so_and_the_next_is_reached(ws, line):  # noqa: F811
    (ws / "min.json").write_text(f"a\n{line}\nb\n")
    first = await read("min.json")
    assert first["content"] == "a\n" and first["pages_read"] == "lines 1-1 of 3; offset 1 goes on"
    long = await read("min.json", offset=1)
    assert "saved to" not in as_sent(long) and long["truncated"] is True
    assert long["content"] and line.startswith(long["content"])
    assert long["pages_read"] == ("the start of line 2 of 3, which has 50,000 characters: read_file can't show the "
                                  "rest of it, a command can; offset 2 goes on")
    assert (await read("min.json", offset=2))["pages_read"] == "lines 3-3 of 3"
    (ws / "one.json").write_text(line)
    assert (await read("one.json"))["pages_read"].endswith("a command can")


async def test_a_masked_file_is_counted_as_it_is_shown(ws):  # noqa: F811
    (ws / ".env").write_text("".join(f"KEY_{i}=value{i}\n" for i in range(1000)))
    part = await read(".env")
    assert part["masked"] and "of 1000; offset" in part["pages_read"] and "value1" not in json.dumps(part)
    assert "saved to" not in as_sent(part)
    (ws / ".env").write_text("https://me:value1@host/" + "a" * 9000 + "\n")
    part = await read(".env")
    assert part["pages_read"].endswith("can't show the rest of it")          # never a way around the mask


# ── a PDF attached to a message ────────────────────────────────────────────

def _pdf(pages: int) -> bytes:
    from pypdf import PdfWriter
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(100, 100)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


async def test_a_cut_pdf_says_up_to_which_page(monkeypatch):
    layer = ingest.PDFTextLayer(tuple("see [page 2]\n[page 99]\n" + "w" * 980 for _ in range(80)))
    monkeypatch.setattr(ingest, "_pdf_text_layer", lambda data: layer)
    text, truncated = await extract.extract_text(filename="long.pdf", data=b"%PDF")
    last = [i for i in range(1, 81) if f"[page {i}]\n" in text][-1]
    assert truncated and last < 80
    assert f" characters of this file are included, up to page {last} of 80. " in text


async def test_a_long_scan_says_how_many_pages_were_read(monkeypatch):
    monkeypatch.setattr(ingest.ocr_vision, "is_available", lambda: True)
    monkeypatch.setattr(ingest, "rasterize_pdf", lambda data, take: [b"png"] * take)
    monkeypatch.setattr(ingest.ocr_fallback, "read_locally", lambda *a, **k: ("words", ingest.ocr_vision.OK))
    text, truncated = await extract.extract_text(filename="scan.pdf", data=_pdf(80))
    assert truncated and "This document has 80 pages; the first 36 were read. The rest were not." in text
    short, truncated = await extract.extract_text(filename="scan.pdf", data=_pdf(5))
    assert not truncated and "The rest were not" not in short and "[page 5]" in short


async def test_an_empty_file_says_it_is_empty(ws):  # noqa: F811
    (ws / "e.txt").write_text("")
    assert "pages_read" not in await read("e.txt")
    out = await read("e.txt", offset=3)
    assert out["pages_read"] == "nothing: the file is empty" and out["content"] == "" and out["truncated"] is False
