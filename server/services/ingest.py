"""Ingest material into a spawn's knowledge base: extract text (files), strip
<private> blocks, chunk, and store to knowledge_chunks + FTS5."""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass

from sqlalchemy import text as sa_text

from arslan.core.chunking import chunk_text
from server.db import session as db_session
from server.db.models import KnowledgeChunk, Material, ProjectMaterial
from server.services import ocr_fallback, ocr_vision
from server.services.input_formats import REGISTRY as INPUT_FORMATS
from server.services.llm_factory import build_adapter
from server.services.prompts.kb_compress import COMPRESS_SYSTEM

logger = logging.getLogger(__name__)

_PRIVATE_RE = re.compile(r"<private>.*?</private>", re.DOTALL | re.IGNORECASE)
_OCR_MIN_CHARS = 20
# Recognize the same declared image formats as both pickers. Recognition is not
# a promise that every host/model has a decoder; OCR/vision failures stay explicit.
_IMAGE_EXT_RE = re.compile(r"\.(" + "|".join(re.escape(ext) for ext in INPUT_FORMATS["image"]) + r")$", re.IGNORECASE)


def _strip_private(text: str) -> str:
    return _PRIVATE_RE.sub("", text or "")


@dataclass(frozen=True)
class PDFTextLayer:
    pages: tuple[str, ...]
    # Zero-based pages with drawing content but no extractable text. Truly
    # empty pages are not OCR candidates and must not become fake warnings.
    unread_pages: tuple[int, ...] = ()
    image_text_pages: tuple[int, ...] = ()

    @property
    def ocr_pages(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.unread_pages + self.image_text_pages)))

    @property
    def has_text(self) -> bool:
        # Neither locators nor empty-page separators count as source text.
        return sum(len(page.strip()) for page in self.pages) >= _OCR_MIN_CHARS

    @property
    def located_text(self) -> str:
        return "\n\n".join(f"[page {index}]\n{page}" for index, page in enumerate(self.pages, 1) if page.strip())


def _pdf_text_layer(data: bytes) -> PDFTextLayer:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    texts = tuple(page.extract_text() or "" for page in reader.pages)
    unread = []
    image_text = []
    for i, page in enumerate(reader.pages):
        if texts[i].strip():
            # Keys enumerate image resources (including forms/inline images)
            # without decoding each image to a PIL object. A text layer does
            # not prove the images on this page contain no additional text.
            try:
                has_images = bool(page.images.keys())
            except Exception:  # noqa: BLE001 — optional image inventory is not native text
                # Unknown is not "no images": attempt the bounded rendered
                # page path, retaining native text even if rendering/OCR fails.
                has_images = True
            if has_images:
                image_text.append(i)
            continue
        content = page.get_contents()
        if content is not None and content.get_data().strip():
            unread.append(i)
    return PDFTextLayer(texts, tuple(unread), tuple(image_text))


def _mixed_pdf_text(data: bytes, layer: PDFTextLayer, ui_language: str | None,
                    chosen_languages: str | None = None) -> tuple[str, bool]:
    """Keep native text; locally read scan/image-bearing pages under the cap.

    No cloud call. Whole-page OCR can repeat native text; retain both sources
    explicitly rather than risk deleting distinct near-matching content.
    Explicit per-page provenance and
    unresolved-page markers prevent a partially read PDF looking complete.
    """
    import json

    pages = list(layer.pages)
    unresolved = []
    pdf = None
    try:
        if ocr_vision.is_available():
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(data)
        for ordinal, index in enumerate(layer.ocr_pages):
            status = "page_limit" if ordinal >= VISION_PDF_MAX_PAGES else "unavailable"
            if pdf is not None and ordinal < VISION_PDF_MAX_PAGES:
                page = bitmap = None
                try:
                    page = pdf[index]
                    bitmap = page.render(scale=2)
                    image = bitmap.to_pil().convert("RGB")
                    try:
                        buffer = io.BytesIO()
                        image.save(buffer, format="PNG")
                        text, status = ocr_fallback.read_locally(
                            buffer.getvalue(), ui_language=ui_language,
                            chosen_languages=chosen_languages)
                    finally:
                        image.close()
                    if status == ocr_vision.OK and text.strip():
                        original = layer.pages[index]
                        if original.strip():
                            pages[index] = original + "\n[local OCR of whole page; may repeat native text]\n" + text
                        else:
                            pages[index] = "[local OCR]\n" + text
                        continue
                except Exception:  # noqa: BLE001 — retain all other source pages
                    status = "error"
                finally:
                    if bitmap is not None:
                        bitmap.close()
                    if page is not None:
                        page.close()
            unresolved.append(index + 1)
            label = "additional image text not read" if layer.pages[index].strip() else "page text not read"
            pages[index] = (layer.pages[index] + f"\n[{label}: {status}]").strip()
    except Exception:  # noqa: BLE001 — rasterizer unavailable, preserve native text
        unresolved = [i + 1 for i in layer.ocr_pages]
        for index in layer.ocr_pages:
            label = "additional image text not read" if layer.pages[index].strip() else "page text not read"
            pages[index] = (layer.pages[index] + f"\n[{label}: unavailable]").strip()
    finally:
        if pdf is not None:
            pdf.close()
    body = PDFTextLayer(tuple(pages)).located_text
    if unresolved:
        body += "\n" + json.dumps({"extraction_truncated": True, "unread_pages": unresolved})
    return body, bool(unresolved)


def _ocr_pdf(data: bytes) -> str:
    """OCR a scanned PDF (no text layer). Best-effort; returns '' on any failure.

    Rasterizes with pypdfium2 (BSD-3-Clause / Apache-2.0). It replaced pymupdf
    in S4.3-a: pymupdf is AGPL-3.0, and shipping it inside the distributed .dmg
    would pull AGPL onto the whole app. See pyproject.toml's `ocr` extra.

    NOT INSTALLED IN THE PACKAGED APP. Both this import and pytesseract live in
    the opt-in `ocr` extra, so in a released build the ImportError below is the
    NORMAL path and scanned PDFs yield no text. The fix is the vision round
    (BYOK image input), not re-adding tesseract —
    see docs/specs/2026-07-26-s4.3a-packaging.md §9.
    """
    try:
        import pypdfium2 as pdfium
        import pytesseract
        out = []
        doc = pdfium.PdfDocument(data)
        try:
            for page in doc:
                # scale is a multiple of PDF user space (72 units/inch); the
                # 200 dpi target is what tesseract wants for body text.
                bitmap = page.render(scale=200 / 72)
                # Normalize the mode. MEASURED on pypdfium2 5.12.1: to_pil()
                # already hands back "RGB" for this render call, so today this
                # convert is a no-op — it is kept as a cheap guarantee that
                # pytesseract never sees RGBA/L from a future version or a
                # transparency-carrying render. Pinned by
                # test_whatever_the_rasterizer_returns_is_normalized_to_rgb,
                # which stubs to_pil() to RGBA because asserting the mode of a
                # REAL render cannot tell the two apart.
                img = bitmap.to_pil().convert("RGB")
                try:
                    out.append(pytesseract.image_to_string(img, lang="chi_sim+eng"))
                except Exception:  # noqa: BLE001 — language pack missing → English only
                    out.append(pytesseract.image_to_string(img))
        finally:
            doc.close()
        return PDFTextLayer(tuple(out)).located_text
    except Exception as exc:  # noqa: BLE001 — OCR is best-effort
        logger.warning("OCR failed: %s", exc)
        return ""


# ── vision (S4.2-e) ────────────────────────────────────────────────────────
# What the model is asked to produce for a fed image, and how the result is
# labelled so a retrieval hit can never pass as text taken FROM the picture.

_DESCRIBE_SYSTEM = (
    "You are looking at an image the user filed into their knowledge base. "
    "Describe it so it can be found later and reasoned about: what it shows, "
    "and — if it contains text, tables or a UI — transcribe that content "
    "faithfully. Be concrete. Do not speculate about anything not visible."
)

# Stable and NOT localised, exactly like FACT_CATEGORIES: this is stored data.
# A translated marker would make the same picture read differently depending on
# which language the app happened to be in when it was fed.
_DESCRIBED_SUFFIX = " (image description)"

# How many pages of a scanned PDF may be sent to the model.
#
# NOT a round number picked for comfort — measured, because "there is a cap"
# without a number is not a cap. Each page is rasterised to the same 1568px long
# edge as any other image, i.e. ~1109x1568 for A4 portrait, which prices at
# ~2,319 tokens (Anthropic's pixels/750) or ~2,125 (OpenAI's 512px tiles).
#
#     pages   tokens    deepseek-flash   deepseek-pro   sonnet
#        20   46,371        $0.006          $0.020      $0.14
#        36   83,468        $0.012          $0.037      $0.25
#        50  115,927        $0.016          $0.051      $0.35
#       100  231,855        $0.032          $0.102      $0.70
#
# So money is NOT the binding constraint — the CONTEXT WINDOW is. At 36 pages
# (~83k) a 128k-context model still has ~45k left for the system prompt, the
# history and its own answer. At 50 pages (~116k) any history at all overflows
# it. The true ceiling sits near 40; 36 is the safe side of it.
#
# THE SAME CAP APPLIES TO THE TIER-2 (local OCR) PATH, and the reason has to be
# restated rather than assumed. It is tempting to write "Vision is local and
# free, so the constraint is gone" — that is half wrong, and the half it gets
# wrong is the expensive half: the recognition itself costs nothing, but THE
# TEXT IT PRODUCES IS THEN FED TO A MODEL, and that is tokens. So the cap
# survives on a different pair of reasons: LATENCY (each page is its own
# synchronous Vision pass) and DOWNSTREAM TOKEN COST. Same number, different
# derivation — do not read the shared value as "the limit stopped mattering".
VISION_PDF_MAX_PAGES = 36


def pdf_page_plan(total_pages: int) -> tuple[int, str]:
    """(pages to send, note to show the user).

    The note is EMPTY when nothing was skipped, and names both numbers when
    something was — a vague "some pages were skipped" is what lets someone act
    on 36 pages of a 137-page contract believing they had all of it."""
    take = min(max(total_pages, 0), VISION_PDF_MAX_PAGES)
    if total_pages > VISION_PDF_MAX_PAGES:
        return take, (f"This document has {total_pages} pages; the first "
                      f"{take} were read. The rest were not.")
    return take, ""


def described_source(filename: str) -> str:
    """Provenance marker for a model-described image.

    It rides on `source`, not as a text prefix, because a description long
    enough to be chunked would carry a prefix on the FIRST chunk only, whereas
    `source` is stored on EVERY chunk — and `source` is what knowledge_block
    renders into the model's view ("[source] text") and what the recall
    executor returns."""
    return f"{filename}{_DESCRIBED_SUFFIX}"


def _pdf_page_count(data: bytes) -> int:
    import pypdfium2 as pdfium

    return len(pdfium.PdfDocument(data))


def rasterize_pdf(data: bytes, max_pages: int) -> list[bytes]:
    """Render up to `max_pages` pages to PNG bytes.

    Same long edge as any other image (imagePayload.MAX_EDGE on the client, and
    this scale here) so a page costs what a screenshot costs — the arithmetic
    behind VISION_PDF_MAX_PAGES assumes exactly that."""
    import io

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    out: list[bytes] = []
    for i in range(min(len(pdf), max(max_pages, 0))):
        page = pdf[i]
        # scale 2 ≈ 144 dpi: enough for small print, and the long edge lands
        # near the 1568px the providers downscale to anyway.
        bitmap = page.render(scale=2)
        buf = io.BytesIO()
        bitmap.to_pil().convert("RGB").save(buf, format="PNG")
        out.append(buf.getvalue())
    return out


def _ocr_pdf_pages_locally(data: bytes, ui_language: str | None,
                           chosen_languages: str | None = None) -> list[str]:
    """Tier 2 for a scanned PDF: rasterise under the cap, recognise each page.

    Returns [] when NO page yielded text — not a list of "nothing here" labels.
    The distinction is load-bearing in both callers: a non-empty return means
    "this document was read", and a page-shaped placeholder that says nothing
    would satisfy that while shadowing a real (short) text layer and skipping
    the tesseract path a Linux install still depends on. Caught by
    test_ocr_output_is_discarded_when_it_finds_nothing.

    Pages that individually yield nothing ARE labelled, but only once at least
    one page produced text — so a document whose middle pages are photographs
    does not silently renumber itself."""
    read: list[str] = []
    found_any = False
    try:
        total = _pdf_page_count(data)
        take, _ = pdf_page_plan(total)
        for n, png in enumerate(rasterize_pdf(data, take), 1):
            text, status = ocr_fallback.read_locally(
                png, ui_language=ui_language, chosen_languages=chosen_languages)
            if status == ocr_vision.OK and text.strip():
                found_any = True
                read.append(f"[page {n}]\n{text}")
            else:
                read.append(f"[page {n}]\n(no text was read from this page)")
    except Exception as exc:  # noqa: BLE001 — honest partial, never a fake success
        logger.warning("local OCR of a scanned PDF failed: %s", exc)
        return []
    return read if found_any else []


IMAGE_MAX_INPUT_BYTES = 30 * 1024 * 1024
IMAGE_MAX_PIXELS = 40_000_000
IMAGE_MAX_EDGE = 1568
IMAGE_MAX_PAYLOAD_BYTES = 12 * 1024 * 1024
_FIRST_FRAME_NOTE = "[Image input: only the first frame/page was read.]"


def _gif_frame0(data: bytes) -> tuple[int, int, int, int, int, int] | None:
    """A GIF's logical screen and first frame (screen width, height, frame x0, y0, x1, y1), read from its header before
    Pillow opens it: Image.open builds frame 0's canvas, max(x1, screen width) by max(y1, screen height), and its
    disposal canvas at the frame's own extent, before any pixel cap (#1143 max review: +169 MB for 13000x13000).
    None for a file that isn't a GIF. ValueError past IMAGE_MAX_PIXELS, and for any layout where Pillow's walk
    (GifImagePlugin._seek) could read frame 0 differently: fail closed (#1145 max review). So: a stray byte between
    blocks (Pillow skips it and goes on), an extension other than a comment whose first sub-block is empty (Pillow
    reads one length past its terminator), a NETSCAPE2.0 block with no data sub-block (the same), or no image.

    It mirrors Pillow 13's GIF walk (GifImagePlugin._seek, frame 0). A Pillow version bump means re-running the parity
    and decoy tests in tests/server/test_read_file_images_1134.py, and reading that walk again if either fails."""
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    unsure = ValueError("a GIF laid out in a way this check can't be sure Pillow reads the same")
    if len(data) < 13:
        raise unsure
    screen_w, screen_h = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    at = 13 + (3 << ((data[10] & 7) + 1) if data[10] & 0x80 else 0)
    while True:
        if at >= len(data) or data[at] not in (0x21, 0x2C):
            raise unsure                                # a stray byte, the trailer, or the end before any image
        if data[at] == 0x2C:
            if at + 10 > len(data):
                raise unsure
            x0, y0, width, height = (int.from_bytes(data[at + 1 + 2 * i:at + 3 + 2 * i], "little") for i in range(4))
            x1, y1 = x0 + width, y0 + height
            if max(x1, screen_w) * max(y1, screen_h) > IMAGE_MAX_PIXELS:
                raise ValueError("image input pixel limit exceeded")
            return screen_w, screen_h, x0, y0, x1, y1
        if at + 2 >= len(data):
            raise unsure
        label, first = data[at + 1], data[at + 2]
        if first == 0:
            if label != 0xFE:
                raise unsure                            # Pillow would read a length past this terminator
            at += 3                                     # an empty comment: Pillow stops here too
            continue
        block = data[at + 3:at + 3 + first]
        at += 3 + first
        if label == 0xFF and block.startswith(b"NETSCAPE2.0") and (at >= len(data) or data[at] == 0):
            raise unsure                                # its data sub-block is empty: the same over-read
        while True:                                     # the rest of the sub-blocks, to the zero length
            if at >= len(data):
                raise unsure
            length = data[at]
            at += 1 + length
            if length == 0:
                break


def _vision_png(data: bytes, formats: tuple[str, ...] | None = None) -> tuple[bytes, bool]:
    """`_vision_image` without the original size."""
    png, multiple, _size = _vision_image(data, formats)
    return png, multiple


def _vision_image(data: bytes, formats: tuple[str, ...] | None = None, *,
                  max_pixels: int | None = None) -> tuple[bytes, bool, tuple[int, int]]:
    """Decode actual bytes, not the filename/MIME claim, into bounded PNG; with whether there is more than one frame
    and the original's size (read_file says it, #1143: no second probe of the original). `formats` pins the decoders
    Pillow may try (read_file passes the one its sniff found, #1135); None tries every one, as attachments do.
    `max_pixels`: a caller's own cap, under IMAGE_MAX_PIXELS (an MCP tool's pictures).

    Missing host codecs (notably HEIC) fail before adapter construction. This
    does not change the model-refusal-only OCR fallback. Byte and pixel limits
    bound input allocation; they are not a process sandbox or a CPU deadline.
    """
    from PIL import Image, ImageOps

    if not data or len(data) > IMAGE_MAX_INPUT_BYTES:
        raise ValueError("image input byte limit exceeded or empty input")
    max_pixels = min(max_pixels or IMAGE_MAX_PIXELS, IMAGE_MAX_PIXELS)
    _gif_frame0(data)
    with Image.open(io.BytesIO(data), formats=formats) as original:
        size = original.size
        if original.width * original.height > max_pixels:
            raise ValueError("image input pixel limit exceeded")
        # Whether there is a second frame, without building it: seek(1) built a GIF's disposal canvas at the frame's
        # own extent (about +677 MB for a crafted one) before any cap, and a frame that widened the canvas kept it
        # after seek(0). `is_animated` probes without decoding (#1135 max review), so the size stays frame 0's.
        multiple = bool(getattr(original, "is_animated", False))
        # Unreachable now that nothing seeks (is_animated doesn't change the size); kept as belt and braces, in case
        # a plugin's is_animated ever does (#1143 max review).
        if original.width * original.height > max_pixels:
            raise ValueError("image input pixel limit exceeded")
        with ImageOps.exif_transpose(original) as oriented:
            oriented.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE), Image.Resampling.LANCZOS)
            with oriented.convert("RGBA") as normalized:
                # Do not forward location/EXIF or other source metadata.
                normalized.info.clear()
                buf = io.BytesIO()
                normalized.save(buf, format="PNG")
    png = buf.getvalue()
    if len(png) > IMAGE_MAX_PAYLOAD_BYTES:
        raise ValueError("image output byte limit exceeded")
    return png, multiple, size


async def describe_image(data: bytes, mime_type: str) -> str:
    """Ask the configured model to describe an image. Raises on failure — the
    caller turns that into "stored nothing", which the UI reports honestly."""
    import asyncio
    import base64

    from server.services.llm_factory import build_adapter

    # The MIME hint remains accepted for callers, but never labels raw bytes.
    png, multiple = await asyncio.to_thread(_vision_png, data)
    adapter = await build_adapter(role="converse")
    blocks = [
        {"type": "text", "text": "Describe this image for a knowledge base."
         + (" Only the first frame/page is supplied; do not describe unseen frames/pages." if multiple else "")},
        {"type": "image", "mime_type": "image/png",
         "data": base64.b64encode(png).decode()},
    ]
    resp = await adapter.chat(system=_DESCRIBE_SYSTEM, user=blocks)
    text = (resp.content or "").strip()
    if not text:
        raise RuntimeError("the model returned no description")
    return f"{_FIRST_FRAME_NOTE}\n{text}" if multiple else text


# DEBT PAID (OCR fallback round). The vision round left this note here: "the
# same scanned PDF is READ when fed to the second brain and still UNREADABLE
# when attached to a chat message". _extract_file below now reads both with the
# system recogniser, so the two routes agree.
#
# The pytesseract helpers stay for source installs on Linux, where there is no
# Vision framework (decision ④A). They are unreachable on macOS.
def _ocr_image(data: bytes) -> str:
    """OCR a standalone image attachment. Best-effort; returns '' on any failure
    (undecodable bytes, missing tesseract) or when no text is found. convert("RGB")
    normalizes RGBA/palette modes and takes an animated GIF's first frame."""
    try:
        import pytesseract
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        try:
            text = pytesseract.image_to_string(img, lang="chi_sim+eng")
        except Exception:  # noqa: BLE001 — language pack missing → English only
            text = pytesseract.image_to_string(img)
        return text if text.strip() else ""
    except Exception as exc:  # noqa: BLE001 — OCR is best-effort
        logger.warning("image OCR failed: %s", exc)
        return ""


def _extract_file(filename: str, data: bytes, *, ui_language: str | None = None,
                  ocr_languages: str | None = None) -> str:
    # NOTE ON TIERS: this endpoint has no tier 1. A PDF attached to chat is
    # never rasterised for the model, so the system recogniser is not a SECOND
    # reader here, it is the only one. Running it is therefore not the "both
    # tiers at once" that decision ①A forbids.
    name = (filename or "").lower()
    from server.services.input_formats import kind, read_structured, video_metadata
    category = kind(filename)
    if category in {"text", "spreadsheet", "presentation"} and not name.endswith((".txt", ".md")):
        text, truncated = read_structured(filename, data)
        if truncated:
            text += '\n{"extraction_truncated": true}'
        return text
    if category == "video":
        import json
        return json.dumps(video_metadata(filename, data), ensure_ascii=False, indent=2)
    if name.endswith(".txt") or name.endswith(".md"):
        return data.decode("utf-8", errors="replace")
    if name.endswith(".pdf"):
        layer = _pdf_text_layer(data)
        if layer.has_text and layer.ocr_pages:
            return _mixed_pdf_text(data, layer, ui_language, ocr_languages)[0]
        if not layer.has_text:
            if ocr_vision.is_available():
                pages = _ocr_pdf_pages_locally(data, ui_language, ocr_languages)
                if pages:
                    note = pdf_page_plan(len(layer.pages))[1]
                    return "\n\n".join([f"[{note}]"] * bool(note) + pages)
            try:
                ocr = _ocr_pdf(data)
            except Exception as exc:  # noqa: BLE001 — defense in depth (stubbed _ocr_pdf may raise)
                logger.warning("OCR fallback errored: %s", exc)
                ocr = ""
            if ocr.strip():
                return ocr
        return layer.located_text
    if name.endswith(".docx"):
        text, truncated = read_structured(filename, data)
        return text + ('\n{"extraction_truncated": true}' if truncated else "")
    if name.endswith((".html", ".htm")):
        import lxml.html  # available in the venv
        try:
            return lxml.html.fromstring(data).text_content()
        except Exception:  # noqa: BLE001 — bad/empty HTML → no text (caller surfaces "no text")
            return ""
    if _IMAGE_EXT_RE.search(name):
        # No text found / OCR unavailable → '' (caller surfaces "no text", never 500).
        if ocr_vision.is_available():
            text, _status = ocr_fallback.read_locally(
                data, ui_language=ui_language, chosen_languages=ocr_languages)
            return text
        return _ocr_image(data)
    raise ValueError(f"unsupported file type: {filename}")


async def _compress(text: str) -> str:
    """LLM-clean text; best-effort — returns original on failure/empty."""
    try:
        adapter = await build_adapter(role="converse")
        resp = await adapter.chat(system=COMPRESS_SYSTEM, user=text)
        cleaned = (resp.content or "").strip()
        return cleaned if cleaned else text
    except Exception as exc:  # noqa: BLE001
        logger.warning("kb compress failed, using original: %s", exc)
        return text


async def ingest_text(spawn_id: int | None, source: str, text: str, *,
                      collection_id: int | None = None, compress: bool = False,
                      project_id: str | None = None) -> int:
    """Strip private blocks, chunk, store into EXACTLY ONE of a spawn's private
    well (spawn_id) or a shared collection (collection_id), then best-effort
    embed the new chunks. Returns number of chunks stored.

    0115 (#1378): in a collection it is a material of its own, also under a name that is there already. With
    `project_id` it goes into that project too, in the same commit: after a crash it is in the project or nowhere."""
    if (spawn_id is None) == (collection_id is None):
        raise ValueError("provide exactly one of spawn_id / collection_id")
    cleaned = _strip_private(text)
    if compress:
        cleaned = await _compress(cleaned)
    chunks = chunk_text(cleaned)
    if not chunks:
        return 0
    ids_texts: list[tuple[int, str]] = []
    async with db_session.AsyncSessionLocal() as db:
        material = None
        if collection_id is not None:
            material = Material(collection_id=collection_id, name=source)
            db.add(material)
            await db.flush()
            if project_id is not None:
                db.add(ProjectMaterial(project_id=project_id, material_id=material.id))
        for i, chunk in enumerate(chunks):
            row = KnowledgeChunk(spawn_id=spawn_id, collection_id=collection_id,
                                 material_id=material.id if material else None, source=source, chunk_index=i, text=chunk)
            db.add(row)
            await db.flush()  # populate row.id for the FTS rowid
            # Defensive: clear any stale FTS row at this rowid first. knowledge_chunks
            # ids restart from 1 when the table is emptied, so a leftover FTS orphan
            # (from a crash / partial delete / migration edge) would otherwise collide
            # and 500 every ingest. Delete-then-insert keeps the FTS mirror consistent.
            await db.execute(
                sa_text("DELETE FROM knowledge_chunks_fts WHERE rowid = :rid"),
                {"rid": row.id},
            )
            await db.execute(
                sa_text("INSERT INTO knowledge_chunks_fts (rowid, text) VALUES (:rid, :t)"),
                {"rid": row.id, "t": chunk},
            )
            ids_texts.append((row.id, chunk))
        await db.commit()
    await _embed_new_chunks(ids_texts)
    return len(chunks)


async def _embed_new_chunks(ids_texts: list[tuple[int, str]]) -> None:
    """Vectorize freshly stored chunks with the installed local model. Best-effort: any failure leaves the
    embedding NULL and the chunks retrievable via FTS only. All chunks from one
    ingest are sent as a single un-chunked provider batch, so an oversized
    input can fail the whole batch at once; recovery relies on the
    embed_missing() backfill picking up the resulting NULL rows later."""
    if not ids_texts:
        return
    try:
        from server.services import embedding_service, local_embedding
        provider = local_embedding.provider_if_ready()
        if provider is None:
            return
        vecs = await provider.embed([t for _, t in ids_texts])
        async with db_session.AsyncSessionLocal() as db:
            for (cid, _), vec in zip(ids_texts, vecs):
                await db.execute(
                    sa_text("UPDATE knowledge_chunks SET embedding = :b, embedding_model = :m "
                            "WHERE id = :id"),
                    {"b": embedding_service.vec_to_blob(vec), "m": provider.model_id, "id": cid},
                )
            await db.commit()
    except Exception as exc:  # noqa: BLE001 — embedding is never fatal
        logger.warning("chunk embedding failed (non-fatal, FTS-only): %s", exc)


async def ingest_url(spawn_id: int | None, url: str, *,
                     collection_id: int | None = None, compress: bool = False,
                     project_id: str | None = None) -> int:
    """Fetch + extract a web page via the SSRF-guarded WebExtractExecutor (per-hop
    host revalidation + private-IP block — NEVER a raw httpx request), then ingest.
    Raises ValueError on fetch failure / private-address rejection."""
    from server.registry.executors import EXECUTORS
    res = await EXECUTORS["web_extract"].execute({"url": url})
    if not res.get("ok"):
        raise ValueError(res.get("error") or "fetch failed")
    return await ingest_text(spawn_id, url, res.get("text", ""),
                             collection_id=collection_id, compress=compress, project_id=project_id)


async def ingest_file(spawn_id: int | None, filename: str, data: bytes, *,
                      collection_id: int | None = None, compress: bool = False,
                      project_id: str | None = None) -> int:
    """Extract text from a supported file then ingest. Raises ValueError on
    unsupported extension; extraction errors propagate (API maps to 400)."""
    if filename.lower().endswith(".pdf"):
        # A PDF with a text layer is read for free by pypdf — rasterising it
        # would burn image tokens on something already available as text.
        layer = _pdf_text_layer(data)
        if layer.has_text:
            body = layer.located_text
            if layer.ocr_pages:
                import asyncio
                body, _ = await asyncio.to_thread(_mixed_pdf_text, data, layer,
                    await ocr_fallback.current_ui_language(),
                    await ocr_fallback.current_ocr_languages())
            return await ingest_text(spawn_id, filename, body,
                                     collection_id=collection_id, compress=compress, project_id=project_id)
        # No text layer ⇒ a scan. Rasterise under the cap and let the model read
        # the pages, saying plainly when only part of the document was read.
        try:
            total = _pdf_page_count(data)
            take, note = pdf_page_plan(total)
            pages = rasterize_pdf(data, take)
            described = []
            for n, png in enumerate(pages, 1):
                described.append(f"[page {n}]\n{await describe_image(png, 'image/png')}")
        except Exception as exc:  # noqa: BLE001 — honest zero, never a fake success
            # Tier 2 for the whole document: if the model refuses page 1 as an
            # image it will refuse all of them, so the switch is made once here
            # rather than per page (which would re-ask a question already
            # answered, N times).
            if ocr_fallback.model_refused_the_image(str(exc)):
                read = _ocr_pdf_pages_locally(
                    data, await ocr_fallback.current_ui_language(),
                    await ocr_fallback.current_ocr_languages())
                if read:
                    body = "\n\n".join(read)
                    if note:
                        body = f"{note}\n\n{body}"
                    return await ingest_text(
                        spawn_id, ocr_fallback.ocr_source(filename), body,
                        collection_id=collection_id, compress=compress, project_id=project_id)
            logger.warning("scanned PDF reading failed (stored nothing): %s", exc)
            return 0
        if not described:
            return 0
        body = "\n\n".join(described)
        if note:
            body = f"{note}\n\n{body}"
        return await ingest_text(spawn_id, described_source(filename), body,
                                 collection_id=collection_id, compress=compress, project_id=project_id)

    if _IMAGE_EXT_RE.search(filename):
        # Tier 1: the MODEL reads the picture (vision round).
        try:
            described = await describe_image(data, "image/png")
        except Exception as exc:  # noqa: BLE001 — never fatal; honest zero
            # Tier 2, and ONLY for a refusal that is about the image itself.
            # A rate limit or a bad key must not start an OCR pass — see
            # ocr_fallback for why that determination is typed, not a catch-all.
            if ocr_fallback.model_refused_the_image(str(exc)):
                text, status = ocr_fallback.read_locally(
                    data, ui_language=await ocr_fallback.current_ui_language(),
                    chosen_languages=await ocr_fallback.current_ocr_languages())
                if status == ocr_vision.OK:
                    # ocr_source, NOT described_source: this is transcription,
                    # not a description, and the two must not be confusable at
                    # retrieval time (decision ②A).
                    return await ingest_text(
                        spawn_id, ocr_fallback.ocr_source(filename), text,
                        collection_id=collection_id, compress=compress, project_id=project_id)
                logger.warning("tier-2 OCR stored nothing: %s", status)
                return 0
            logger.warning("image description failed (stored nothing): %s", exc)
            return 0
        return await ingest_text(spawn_id, described_source(filename), described,
                                 collection_id=collection_id, compress=compress, project_id=project_id)
    extracted = _extract_file(filename, data)
    return await ingest_text(spawn_id, filename, extracted,
                             collection_id=collection_id, compress=compress, project_id=project_id)
