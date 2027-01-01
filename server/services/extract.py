"""Extract text from a file/URL WITHOUT storing it (ephemeral attachments).

Reuses the same extraction internals as ingest (OCR-capable file parse) and the
SSRF-guarded web fetch executor. Caps output to a configurable limit."""
from __future__ import annotations

import re

from server.config import settings
from server.services import ingest
from server.services.input_formats import kind, read_structured, refuse_key, video_metadata


#: Kinds (`input_formats`) whose original read_file reads once it is saved: text and web pages as they are, a PDF and the
#: Office files through `read_document`.
_READ_BY_READ_FILE = frozenset({"text", "document", "spreadsheet", "presentation"})


def _pdf_inventory(text: str, layer: ingest.PDFTextLayer) -> str:
    """Keep physical-page existence distinct from extracted text availability.

    This is parser metadata, never an OCR/visual claim or document quotation.
    Empty extraction stays empty so metadata alone cannot masquerade as content.
    A bounded list avoids unbounded prompt overhead on sparse, long documents.
    """
    if not text.strip():
        return text
    import json
    no_text = [index for index, page in enumerate(layer.pages, 1) if not page.strip()]
    metadata = {
        "page_count": len(layer.pages),
        "page_numbers": "one_based_physical_pages",
        "pages_without_native_text": no_text[:64],
        "pages_without_native_text_count": len(no_text),
        "page_list_truncated": len(no_text) > 64,
        "empty_text_is_not_missing_page": True,
        "visual_layout_verified": False,
        "note": "All physical pages exist in the parsed PDF. Missing native text is not proof of blankness, "
                "a missing page, or an incomplete document. OCR results and unread-page notices below "
                "are separate; this inventory does not certify that all page content was read.",
    }
    return ("[PDF extraction inventory; not document content]\n"
            + json.dumps(metadata, ensure_ascii=False) + "\n\n" + text)


def read_document(filename: str, data: bytes, *, ui_language: str | None = None,
                  ocr_languages: str | None = None) -> tuple[str, bool, ingest.PDFTextLayer | None]:
    """A PDF's or an Office file's text, whether the readers left something out, and a PDF's own text layer. The one way
    in for an attachment and for read_file, so both give the same text."""
    if not filename.lower().endswith(".pdf"):
        return *read_structured(filename, data), None
    layer = ingest._pdf_text_layer(data)
    if layer.has_text and layer.ocr_pages:
        text, truncated = ingest._mixed_pdf_text(data, layer, ui_language, ocr_languages)
    elif layer.has_text:
        text, truncated = layer.located_text, False         # as `_extract_file` gives it, without parsing it twice
    else:
        text = ingest._extract_file(filename, data, ui_language=ui_language, ocr_languages=ocr_languages)
        # a long scan: only its first pages were read (`_extract_file` says so in the text)
        truncated = bool(note := ingest.pdf_page_plan(len(layer.pages))[1]) and note in text
    return _pdf_inventory(text, layer), truncated, layer


async def extract_text(
    *, filename: str | None = None, data: bytes | None = None,
    url: str | None = None, compress: bool = False,
) -> tuple[str, bool]:
    """Return (text, truncated). Raises ValueError on fetch failure / private URL."""
    source_truncated = False
    of_pages = 0
    preserve_source = False
    if url:
        # 🔒 SSRF: only via the guarded WebExtractExecutor (per-hop host revalidation).
        from server.registry.executors import EXECUTORS
        res = await EXECUTORS["web_extract"].execute({"url": url})
        if not res.get("ok"):
            raise ValueError(res.get("error") or "fetch failed")
        text = res.get("text", "")
    elif data is not None:
        # The locale is read here, once, from the same helper the brain-feed
        # route uses — two readers would eventually ask Vision for different
        # languages on the same file depending on which door it came through.
        from server.services import ocr_fallback

        refuse_key(filename or "", data)
        category = kind(filename or "")
        if ((category in {"text", "spreadsheet", "presentation"} and not (filename or "").lower().endswith((".txt", ".md")))
                or (filename or "").lower().endswith(".docx")):
            import asyncio
            text, source_truncated, _ = await asyncio.to_thread(read_document, filename or "file", data)
            preserve_source = True
        elif category == "video":
            import asyncio
            import json
            text = json.dumps(await asyncio.to_thread(video_metadata, filename or "file", data), ensure_ascii=False, indent=2)
            preserve_source = True
        elif (filename or "").lower().endswith(".pdf"):
            import asyncio
            text, source_truncated, layer = await asyncio.to_thread(
                read_document, filename or "file.pdf", data, ui_language=await ocr_fallback.current_ui_language(),
                ocr_languages=await ocr_fallback.current_ocr_languages())
            of_pages = len(layer.pages)
            preserve_source = True
        else:
            text = ingest._extract_file(
                filename or "file", data,
                ui_language=await ocr_fallback.current_ui_language(),
                ocr_languages=await ocr_fallback.current_ocr_languages())
    else:
        raise ValueError("provide url or file data")

    # Source locators, formula metadata and code are evidence, not prose for a
    # cleanup model to rewrite. Keep legacy opt-in prose/URL cleanup separate.
    preserve_source |= data is not None and (filename or "").lower().endswith(".pdf")
    if compress and not preserve_source:
        text = await ingest._compress(text)

    limit = settings.attach_extract_char_limit
    if len(text) > limit:
        return text[:limit] + _cut_note(limit, len(text), _up_to_page(text[:limit], of_pages), page=data is None,
                                        readable=kind(filename or "") in _READ_BY_READ_FILE), True
    return text, source_truncated


def _up_to_page(kept: str, of_pages: int) -> str:
    """", up to page 20 of 80" for a PDF's kept text: the last page marker in it (`PDFTextLayer.located_text`)."""
    marks = [int(n) for n in re.findall(r"^\[page (\d+)\]$", kept, re.M) if int(n) <= of_pages]
    return f", up to page {marks[-1]} of {of_pages}" if marks else ""


def _cut_note(kept: int, total: int, where: str, *, page: bool, readable: bool) -> str:
    """D9 (v0.1.63): the model is told the attachment was cut, so it does not answer from the start
    as if it were all. A phone attachment's original is saved, and its message says where (the
    Bridge's "Attached from iPhone: name → path"); a window attachment is never stored. read_file is
    offered for what it reads (`_READ_BY_READ_FILE`), not for the text of a picture."""
    head = f"\n\n[Only the first {kept:,} of {total:,} characters of this {'page' if page else 'file'} are included{where}"
    if page:
        return head + "; tell the user that only the beginning was read.]"
    if readable:
        return (head + ". If the message says where the file was saved, read the rest from there with read_file; "
                "otherwise tell the user that only the beginning was read.]")
    return head + ". read_file cannot read the rest of it: tell the user that only the beginning was read.]"
