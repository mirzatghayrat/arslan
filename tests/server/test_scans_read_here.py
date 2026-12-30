"""A scan added to a project or a collection: this Mac reads its pages, and only one it finds nothing on goes to the
model he configured (the owner's decision, 2026-12-24).

The model is always a stand-in: no test here sends anything anywhere. Only the tests marked macos use the real text
recognition; the others tell a page by its width (`scan`), so they run on Linux too.
"""
from __future__ import annotations

import asyncio
import io
import struct
import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from server import document_reader_entry as entry
from server.db import session as db_session
from server.db.migrations.versions._0117_material_words import upgrade_sync
from server.db.models import Base, KnowledgeChunk
from server.services import extract, file_reader, ingest, ocr_fallback, ocr_vision

REFUSED = "messages[0]: unknown variant `image_url`, expected `text`"
UNREAD = "(no text was read from this page)"
MODEL = "[image description, not the page's own words]"


def scan(kinds: str) -> bytes:
    """A PDF with no text in it, a page for each letter: "w" has words, "p" is a photo, "-" is empty. Page n is 100 + n
    points wide, so its picture tells which it is."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject
    writer = PdfWriter()
    for n, kind in enumerate(kinds, 1):
        page = writer.add_blank_page(width=100 + n, height=150)
        if kind != "-":
            stream = DecodedStreamObject()
            stream.set_data(b"0 0 0 rg 20 20 40 40 re f")
            page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def page_of(png: bytes) -> int:
    return struct.unpack(">I", png[16:20])[0] // 2 - 100


@pytest.fixture
def desk(monkeypatch):
    """`feed(kinds)` stores nothing for good: `stored` is what would be. `looked`: the pages this Mac read; `asked`:
    those the model was given; `model`: what it says of a page, or raises."""
    state = SimpleNamespace(looked=[], asked=[], order=[], stored=[], threads=set(), kinds="",
                            describes=ingest.describe_image, model=lambda page: "a red door")

    def look(png, **languages):
        assert languages == {"ui_language": "ja", "chosen_languages": "ja-JP,en-US"}
        page = page_of(png)
        state.looked.append(page)
        state.order.append(("mac", page))
        state.threads.add(threading.get_ident())
        return (f"words of page {page}", ocr_vision.OK) if state.kinds[page - 1] == "w" else ("", ocr_vision.NO_TEXT)

    async def describe(png, _mime):
        page = page_of(png)
        state.asked.append(page)
        state.order.append(("model", page))
        return state.model(page)

    async def store(_spawn, source, text, **_kwargs):
        state.stored.append((source, text))
        return 1

    async def feed(kinds, **changes):
        state.kinds = kinds
        return await ingest.ingest_file(None, "scan.pdf", scan(kinds), collection_id=1, **changes)
    state.feed = feed
    monkeypatch.setattr(ocr_vision, "is_available", lambda: True)
    monkeypatch.setattr(ocr_fallback, "read_locally", look)
    monkeypatch.setattr(ocr_fallback, "_ocr_settings", lambda: asyncio.sleep(0, ("ja", "ja-JP,en-US")))
    monkeypatch.setattr(ingest, "describe_image", describe)
    monkeypatch.setattr(ingest, "ingest_text", store)
    return state


# ── who reads which page, and what the stored text says of it ──────────────

async def test_only_the_page_this_mac_finds_nothing_on_goes_to_the_model(desk):
    assert await desk.feed("wp-w") == 1
    assert desk.looked == [1, 2, 3, 4] and desk.asked == [2]
    assert desk.stored == [("[OCR:scan.pdf (image description)]", "\n\n".join([
        "[page 1]\nwords of page 1", f"[page 2]\n{MODEL}\na red door", "[page 3]\n(nothing is on this page)",
        "[page 4]\nwords of page 4"]))]


async def test_a_scan_this_mac_reads_needs_no_model(desk, monkeypatch):
    async def none(**_):
        raise AssertionError("no model is asked")
    monkeypatch.setattr(ingest, "build_adapter", none)
    assert await desk.feed("www") == 1
    assert desk.asked == [] and desk.stored[0][0] == "[OCR:scan.pdf]" and "description" not in desk.stored[0][1]


async def test_a_scan_of_photos_is_a_description(desk):
    assert await desk.feed("pp") == 1
    assert desk.asked == [1, 2] and desk.stored[0][0] == "scan.pdf (image description)"
    assert desk.stored[0][1].count(MODEL) == 2


async def test_a_page_goes_from_one_to_the_other_before_the_next_is_drawn(desk, monkeypatch):
    drawn = []
    real = ingest._page_png

    def draw(data, index):
        drawn.append(index + 1)
        desk.order.append(("drawn", index + 1))
        desk.threads.add(threading.get_ident())
        return real(data, index)
    monkeypatch.setattr(ingest, "_page_png", draw)
    await desk.feed("wpw")
    assert desk.order == [("drawn", 1), ("mac", 1), ("drawn", 2), ("mac", 2), ("model", 2), ("drawn", 3), ("mac", 3)]
    assert threading.get_ident() not in desk.threads           # neither is done on the event loop


async def test_past_the_limit_the_text_says_so(desk, monkeypatch):
    monkeypatch.setattr(ingest, "VISION_PDF_MAX_PAGES", 2)
    await desk.feed("wpwp")
    assert desk.looked == [1, 2] and desk.asked == [2]
    assert desk.stored[0][1].startswith("This document has 4 pages; the first 2 were read. The rest were not.\n\n[page 1]\n")


# ── the model doesn't answer ───────────────────────────────────────────────

@pytest.mark.parametrize("scanned", [True, False])
async def test_a_pdf_added_to_a_project_goes_into_it(desk, monkeypatch, scanned):
    given = []

    async def store(_spawn, source, _text, **kwargs):
        given.append((source, kwargs["collection_id"], kwargs["project_id"]))
        return 1
    monkeypatch.setattr(ingest, "ingest_text", store)
    if not scanned:
        layer = SimpleNamespace(has_text=True, located_text="[page 1]\nwords", ocr_pages=())
        monkeypatch.setattr(ingest, "_pdf_text_layer", lambda _data: layer)
    assert await desk.feed("w", project_id="heron") == 1
    assert given == [("[OCR:scan.pdf]" if scanned else "scan.pdf", 1, "heron")]


def failing(*pages, error="the connection was lost"):
    def model(page):
        if page in pages:
            raise RuntimeError(error)
        return "a red door"
    return model


async def test_a_model_that_takes_no_pictures_is_asked_once_and_the_words_are_kept(desk):
    desk.model = failing(2, 4, 5, error=REFUSED)
    assert await desk.feed("wpwpp") == 1
    assert desk.asked == [2] and desk.stored == [("[OCR:scan.pdf]", "\n\n".join([
        "[page 1]\nwords of page 1", f"[page 2]\n{UNREAD}", "[page 3]\nwords of page 3", f"[page 4]\n{UNREAD}",
        f"[page 5]\n{UNREAD}"]))]


@pytest.mark.parametrize("kinds, fails, asked", [
    ("ppp", {2}, [1, 2, 3]),                    # one page of it: the next is asked about
    ("ppwppp", {2, 4}, [1, 2, 4]),              # two after each other: the model isn't there now
    ("pppppp", {2, 4}, [1, 2, 3, 4, 5, 6])])
async def test_a_model_that_fails_leaves_that_page_out_and_keeps_the_rest(desk, kinds, fails, asked):
    desk.model = failing(*fails)
    assert await desk.feed(kinds) == 1
    text = desk.stored[0][1]
    assert desk.asked == asked
    assert all((f"[page {n}]\n{MODEL}\na red door" in text) is (n in asked and n not in fails) for n in range(1, len(kinds) + 1))
    assert text.count(UNREAD) == kinds.count("p") - text.count(MODEL)


async def test_no_model_configured(desk, monkeypatch):
    tried = []

    async def none(**_):
        tried.append(1)
        raise RuntimeError("no model is configured")
    monkeypatch.setattr(ingest, "describe_image", desk.describes)
    monkeypatch.setattr("server.services.llm_factory.build_adapter", none)
    assert await desk.feed("wp") == 1 and tried == [1]
    assert desk.stored == [("[OCR:scan.pdf]", f"[page 1]\nwords of page 1\n\n[page 2]\n{UNREAD}")]


@pytest.mark.parametrize("kinds", ["pp", "--", "p-"])
async def test_nothing_read_is_nothing_stored(desk, kinds):
    desk.model = failing(1, 2)
    assert await desk.feed(kinds) == 0 and desk.stored == []
    assert desk.asked == [n for n, kind in enumerate(kinds, 1) if kind == "p"]


async def test_without_text_recognition_the_model_reads_every_page_as_before(desk, monkeypatch):
    monkeypatch.setattr(ocr_vision, "is_available", lambda: False)
    assert await desk.feed("wp-") == 1
    assert desk.looked == [] and desk.asked == [1, 2, 3] and desk.stored[0][0] == "scan.pdf (image description)"
    desk.model = failing(2)
    assert await desk.feed("wpw") == 0 and len(desk.stored) == 1        # all of it or none


# ── drawing a page ─────────────────────────────────────────────────────────

def sized(*sizes: tuple[float, float]) -> bytes:
    from pypdf import PdfWriter
    writer = PdfWriter()
    for width, height in sizes:
        writer.add_blank_page(width=width, height=height)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_a_large_page_is_drawn_smaller_and_a_usual_one_as_ever():
    a4, poster, strip = (struct.unpack(">II", png[16:24]) for png in ingest.rasterize_pdf(
        sized((595, 842), (14_400, 14_400), (100, 14_400)), 5))
    assert a4 == (1190, 1684) and strip == (200, 28_800)
    assert ingest.IMAGE_MAX_PIXELS * .9 < poster[0] * poster[1] <= ingest.IMAGE_MAX_PIXELS and poster[0] == poster[1]


def broken(monkeypatch, *pages):
    def draw(data, index, real=ingest._page_png):
        if index + 1 in pages:
            raise ValueError("a page that can't be drawn")
        return real(data, index)
    monkeypatch.setattr(ingest, "_page_png", draw)


async def test_a_page_that_cant_be_drawn_doesnt_take_the_others_with_it(desk, monkeypatch):
    broken(monkeypatch, 2, 3)
    real = ocr_fallback.read_locally
    monkeypatch.setattr(ocr_fallback, "read_locally", lambda png, **kw: real(png, **kw) if png else ("", ocr_vision.ERROR))
    assert await desk.feed("wwwpw") == 1
    assert desk.asked == [4] and desk.stored[0][1] == "\n\n".join([       # two pages of the file, not of the model
        "[page 1]\nwords of page 1", f"[page 2]\n{UNREAD}", f"[page 3]\n{UNREAD}", f"[page 4]\n{MODEL}\na red door",
        "[page 5]\nwords of page 5"])
    # the other door (an attachment, and read_file's child): the pages after it keep their numbers
    text, truncated, _ = extract.read_document("scan.pdf", scan("wwwpw"), ui_language="ja", ocr_languages="ja-JP,en-US")
    assert "[page 5]\nwords of page 5" in text and f"[page 2]\n{UNREAD}" in text and not truncated


def test_read_file_names_a_page_that_cant_be_drawn(monkeypatch):
    import sys
    broken(monkeypatch, 2)
    monkeypatch.setattr(ocr_vision, "is_available", ocr_vision.is_available)        # `_result` replaces these two
    monkeypatch.setattr(ocr_fallback, "read_locally", ocr_fallback.read_locally)
    monkeypatch.setitem(sys.modules, "Vision", None)
    pages = entry._result({"name": "scan.pdf", "recognise": True}, scan("www"),
                          lambda png: ("words", "ok") if png else ("", "error"))["pages"]
    assert pages["listed"] == [1, 2, 3] and pages["unread"] == [2] and not pages["past"] and not pages["late"]


def test_two_threads_never_draw_at_once():
    """PDFium allows one thread at a time, on any document: a page shown in the window, one of a scan being added."""
    data, done = scan("w"), []
    work = [threading.Thread(target=lambda draw=draw: done.append(bool(draw())), daemon=True) for draw in (
        lambda: ingest._pdf_page_count(data), lambda: ingest._page_png(data, 0), lambda: file_reader.pdf_page(data, 0))]
    with ingest.PDFIUM:
        for thread in work:
            thread.start()
        work[0].join(.3)
        assert not done and all(thread.is_alive() for thread in work)
    for thread in work:
        thread.join(20)
    assert done == [True] * 3


def test_a_page_goes_to_the_model_at_the_size_it_sees():
    from PIL import Image
    large = io.BytesIO()
    Image.effect_noise((3000, 2000), 90).convert("RGB").save(large, format="PNG")
    with Image.open(io.BytesIO(ingest._picture_for_the_model(large.getvalue()))) as shrunk:
        assert shrunk.size == (ingest.IMAGE_MAX_EDGE, 1045)
    plain = io.BytesIO()
    Image.new("RGB", (300, 200), (250, 250, 240)).save(plain, format="PNG")
    assert ingest._picture_for_the_model(plain.getvalue()) is None


# ── what is in the database ────────────────────────────────────────────────

@pytest.fixture
async def rows(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(upgrade_sync)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def read():
        async with Session() as db:
            return (await db.execute(select(KnowledgeChunk.source, KnowledgeChunk.text))).all()
    store = ingest.ingest_text
    monkeypatch.setattr(db_session, "AsyncSessionLocal", Session)
    yield SimpleNamespace(read=read, store=store)
    await engine.dispose()


async def test_every_piece_of_a_long_description_says_it_is_one(rows, desk, monkeypatch):
    monkeypatch.setattr(ingest, "ingest_text", rows.store)
    desk.model = lambda page: "A door in a wall. " * 200
    await desk.feed("wp")
    stored = await rows.read()
    assert len(stored) > 3 and {source for source, _ in stored} == {"[OCR:scan.pdf (image description)]"}


async def test_a_stop_in_between_leaves_nothing_stored(rows, desk, monkeypatch):
    monkeypatch.setattr(ingest, "ingest_text", rows.store)
    waiting = asyncio.Event()

    async def never(_png, _mime):
        waiting.set()
        await asyncio.sleep(60)
    kept = ingest.describe_image
    monkeypatch.setattr(ingest, "describe_image", never)
    feeding = asyncio.ensure_future(desk.feed("wwp"))
    await asyncio.wait_for(waiting.wait(), 20)
    feeding.cancel()
    with pytest.raises(asyncio.CancelledError):
        await feeding
    assert await rows.read() == []
    monkeypatch.setattr(ingest, "describe_image", kept)
    assert await desk.feed("wwp") > 0 and await rows.read()         # and it can be added again


# ── the real recogniser ────────────────────────────────────────────────────

@pytest.mark.macos
@pytest.mark.skipif(not ocr_vision.is_available(), reason="needs macOS text recognition")
async def test_a_scan_of_a_letter_a_photo_and_an_empty_page(monkeypatch):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    letter = Image.new("RGB", (1240, 1754), "white")
    font = ImageFont.load_default(size=48)
    for n, line in enumerate(("The lantern hangs by the harbour gate.", "Bring the copper key on Sunday.")):
        ImageDraw.Draw(letter).text((120, 200 + 90 * n), line, fill="black", font=font)
    photo = Image.linear_gradient("L").resize((1240, 1754)).convert("RGB")
    ImageDraw.Draw(photo).ellipse((300, 500, 900, 1100), fill=(200, 60, 40))
    photo = photo.filter(ImageFilter.GaussianBlur(12))
    out = io.BytesIO()
    letter.save(out, "PDF", save_all=True, append_images=[photo, Image.new("RGB", (1240, 1754), "white")], resolution=150)
    sent, stored = [], []

    async def describe(png, _mime):
        with Image.open(io.BytesIO(png)) as picture:
            sent.append(picture.convert("RGB").getpixel((picture.width // 2, picture.height * 800 // 1754)))
        return "a red ball in the mist"

    async def store(_spawn, source, text, **_kwargs):
        stored.append((source, text))
        return 1
    monkeypatch.setattr(ingest, "describe_image", describe)
    monkeypatch.setattr(ingest, "ingest_text", store)
    monkeypatch.setattr(ocr_fallback, "_ocr_settings", lambda: asyncio.sleep(0, ("en", None)))
    assert await ingest.ingest_file(None, "scan.pdf", out.getvalue(), collection_id=1) == 1
    assert len(sent) == 1 and sent[0][0] > 150 > 100 > sent[0][2]                    # the ball, and only that page
    assert stored == [("[OCR:scan.pdf (image description)]", "\n\n".join([
        "[page 1]\nThe lantern hangs by the harbour gate.\nBring the copper key on Sunday.",
        f"[page 2]\n{MODEL}\na red ball in the mist", "[page 3]\n(nothing is on this page)"]))]
