"""Pictures in an MCP tool's result (hands-off design 6.4, item 5): checked here, then sent to the model by the route
read_file's pictures take (`images` of the result: tool_loop._record_tool_result), as bytes Arslan encoded itself.
The chat shows those same bytes, stored with the run (`keep`).

The data is hostile. Nothing is believed but the bytes: strict base64, the type by its first bytes (never `mimeType`),
size caps before base64 and before a decoder sees it, a walk of the file's layout (`_check_layout`), the pixel cap
before any pixel is decoded, off the event loop. A picture that can't be sent is named with its reason; it never fails
the call.

Reading runs in two threads of its own, for every server together: other work never waits for it, and at most two
pictures are decoded at once. Python can't end a thread, so a reading past READ_BOUND_S keeps its thread (and that
picture's memory) until the decoder is done, and holds up quitting Arslan as long. While both are held, a later
picture waits its own READ_BOUND_S and is then named as not sent.

Only `image` blocks are pictures. `structuredContent`, resource links, embedded resources (an image in one too) and
audio are left out of the result, as they were before: nothing is fetched or unpacked for them."""
from __future__ import annotations

import asyncio
import base64
import logging
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from arslan.aio import within
from arslan.llm.trajectory import IMAGES_KEPT

logger = logging.getLogger(__name__)

#: Per result. `keep_latest_images` drops a result's pictures together once they are more than IMAGES_KEPT, so a
#: higher limit would show none of them. Only these are decoded, so a result with thousands costs no more.
MAX_PICTURES = IMAGES_KEPT
#: The types the model providers take. Fewer than read_file's (HEIC, AVIF, BMP): those decoders are not worth opening
#: to a server's bytes.
KINDS = frozenset({"png", "jpeg", "gif", "webp"})
#: One picture's reading; the call's backstop (`MCPProxyExecutor.timeout_s`) has room for all of them.
READ_BOUND_S = 10.0
#: Held from the count of a run's files to the write (`_store`, in a thread): read-only calls run in parallel, and each
#: would count the same files and pass the limit.
_STORING = threading.Lock()
_READERS = ThreadPoolExecutor(2, thread_name_prefix="mcp-pictures")
#: 1280 x 16,384, the tallest full-page screenshot Chromium takes at that width. Below read_file's 40 million.
MAX_PIXELS = 21_000_000
MAX_INPUT_BYTES = 16_000_000             # a picture as it came; a screenshot of MAX_PIXELS is well under it
#: One picture as sent: 1.47 MB as base64. Claude takes 32 MB a request and its native path keeps every picture of
#: the turn, so about 21 pictures at this size fit: ten results of two. A PNG over it goes as JPEG.
MAX_SENT_BYTES = 1_100_000
# What a file's layout may hold (`_check_layout`), each far over what an honest file has.
_MAX_SCANS = 100                         # JPEG: a progressive one has about ten; each is a pass over every pixel
_MAX_SEGMENTS, _MAX_EXIF = 300, 4        # JPEG, before the pixels: Pillow joins EXIF ones, copying all so far each time
_MAX_CHUNKS, _MAX_EXTRA_CHUNKS = 20_000, 200      # PNG: all, and those that aren't pixels (a profile is inflated)
_MAX_GIF_BLOCKS = 200_000                # GIF: read one at a time in Python
LABEL = "picture from an MCP tool"       # never the server's or the tool's own words (file_tools.IMAGE_LABEL)

_TOO_MANY = f"more than {MAX_PICTURES} in one result"
_IMAGE_FILE = r"\.(?:png|jpe?g|webp|gif|bmp|tiff?|heic|avif)\b"
#: A line that says a picture was saved: "Took the screenshot and saved it as ./page.png", or a link such as
#: "[Screenshot of viewport](./page.png)". A web address is not a saved file. Bounded, so hostile text stays cheap.
_PICTURE = re.compile(r"\b(?:screenshot|picture|image|photo)\b", re.I)
_SAVED = re.compile(r"\b(?:saved|saving|save it (?:as|to)|wrote|written|stored|exported)\b"
                    rf"(?:(?!https?://)[^\n]){{1,300}}?{_IMAGE_FILE}", re.I)
_LINKED = re.compile(r"(?<!!)\[[^\]\n]{0,80}\b(?:screenshot|picture|image|photo)\b[^\]\n]{0,80}\]"
                     rf"\((?!https?://|data:)[^)\n]{{1,300}}?{_IMAGE_FILE}\)", re.I)


class _NotSent(Exception):
    """Why a picture is not passed on, in Arslan's own words."""


def _blocks(content) -> list:
    return [b for b in (content or []) if getattr(b, "type", None) == "image"]


def says_saved(text: str) -> bool:
    """Whether a result's text says an image file was saved. Anyone's words can say so: the executor asks this only of
    a tool known to just read."""
    return any(_PICTURE.search(line) and (_SAVED.search(line) or _LINKED.search(line)) for line in text.split("\n"))


def _check_layout(raw: bytes, kind: str) -> None:
    """Refuses a file laid out so that a decoder would work for long on few bytes, before one sees it. Strict: what
    these walks can't follow is refused, so Pillow never reads the file another way. WebP needs none: libwebp reads
    its layout in C, and only the first frame is decoded."""
    odd, at = _NotSent("broken, or laid out in an unusual way"), 0
    try:
        if kind == "jpeg":
            # Every scan's marker is these two bytes (pixel data never holds them), so however a decoder finds its way
            # through a malformed file, it can't find more scans than this.
            if raw.count(b"\xff\xda") > _MAX_SCANS:
                raise odd
            at, exif = 2, 0
            for _ in range(_MAX_SEGMENTS):
                if raw[at] != 0xFF or raw[at + 1] in (0x00, 0x01, 0xFF) or 0xD0 <= raw[at + 1] <= 0xD9:
                    raise odd
                if raw[at + 1] == 0xDA:
                    return
                length = int.from_bytes(raw[at + 2:at + 4], "big")
                exif += raw.startswith(b"Exif\0\0", at + 4)
                if length < 2 or exif > _MAX_EXIF:
                    raise odd
                at += 2 + length
            raise odd
        if kind == "png":
            at, extra = 8, 0
            for _ in range(_MAX_CHUNKS):
                name = raw[at + 4:at + 8]
                if len(name) < 4:
                    raise odd
                extra += name not in (b"IDAT", b"fdAT", b"fcTL")
                if extra > _MAX_EXTRA_CHUNKS:
                    raise odd
                if name == b"IEND":
                    return
                at += 12 + int.from_bytes(raw[at:at + 4], "big")
            raise odd
        if kind == "gif":
            at = 13 + (3 << ((raw[10] & 7) + 1) if raw[10] & 0x80 else 0)
            blocks = 0
            while raw[at] != 0x3B:                              # the trailer
                if raw[at] == 0x2C:                             # a frame: its own colours, then its pixels
                    flags = raw[at + 9]
                    at += 11 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0)
                elif raw[at] == 0x21:                           # an extension
                    label, first = raw[at + 1], raw[at + 2]
                    if first == 0 and label != 0xFE:
                        raise odd                               # Pillow reads past these two (ingest._gif_frame0)
                    if label == 0xFF and raw.startswith(b"NETSCAPE2.0", at + 3) and raw[at + 3 + first] == 0:
                        raise odd
                    at += 2
                else:
                    raise odd
                while raw[at]:
                    at += 1 + raw[at]
                    blocks += 1
                    if blocks > _MAX_GIF_BLOCKS:
                        raise odd
                at += 1
                blocks += 1
    except IndexError:                                          # it ends in the middle
        raise odd from None


def _read(data) -> tuple[dict, str, str]:
    """One picture as it is sent, its size in words, and what is said when it is too small to read. Runs in a thread."""
    from server.registry import file_tools
    if not isinstance(data, str) or not data:
        raise _NotSent("no data")
    if len(data) > 4 * ((MAX_INPUT_BYTES + 2) // 3):
        raise _NotSent(f"larger than {file_tools._size_text(MAX_INPUT_BYTES)}")
    try:
        # Line breaks are how MIME and Python's encodebytes write base64; nothing else is let through.
        raw = base64.b64decode(data.encode("ascii").translate(None, b" \t\r\n\f\v"), validate=True)
    except ValueError:
        raise _NotSent("not valid base64") from None
    kind = file_tools._sniff(raw[:file_tools._SNIFF_BYTES])
    if kind not in KINDS:
        raise _NotSent("not a PNG, JPEG, GIF or WebP picture")
    _check_layout(raw, kind)
    try:
        sent, mime, (width, height), shown, multiple = file_tools._image_payload(
            raw, kind, max_pixels=MAX_PIXELS, max_bytes=MAX_SENT_BYTES)
    except Exception as exc:  # noqa: BLE001 — a decoder's refusal names a reason, never the bytes
        logger.info("mcp: a %s picture could not be read (%s)", kind, type(exc).__name__)
        raise _NotSent(f"broken, or over {MAX_PIXELS // 1_000_000} million pixels") from None
    said = f"{width}×{height} px" + (f" made smaller to {shown[0]}×{shown[1]}" if shown != (width, height) else "")
    return ({"mime_type": mime, "data": base64.b64encode(sent).decode()},
            said + (" (first frame only)" if multiple else ""),
            file_tools._too_small_note((width, height), shown))


async def read(content) -> dict:
    """What a result's image blocks add to it: `images` and `image_label` (taken out before anything is stored), and
    `pictures`, the line that says what was passed on and what was not. Empty without an image block. Never raises."""
    blocks = _blocks(content)
    if not blocks:
        return {}
    images, sizes, small, why, loop = [], [], [], Counter(), asyncio.get_running_loop()
    for block in blocks[:MAX_PICTURES]:
        try:
            image, size, too_small = await within(loop.run_in_executor(_READERS, _read, getattr(block, "data", None)),
                                                  READ_BOUND_S)
        except _NotSent as exc:
            why[str(exc)] += 1
        except TimeoutError:
            why["took too long to read"] += 1
        except Exception as exc:  # noqa: BLE001 — a picture never fails the call
            logger.warning("mcp: a picture could not be read (%s)", type(exc).__name__)
            why["could not be read"] += 1
        else:
            images.append(image)
            sizes.append(size)
            if too_small:
                small.append(f"Picture {len(images)}: {too_small}")
    if len(blocks) > MAX_PICTURES:
        why[_TOO_MANY] += len(blocks) - MAX_PICTURES
    lines = [f"{_count(len(images))} passed on with this result: {'; '.join(sizes)}.", *small] if images else []
    if missed := sum(why.values()):
        reasons = "; ".join(reason if len(why) == 1 else f"{n} {reason}" for reason, n in why.items())
        lines.append(f"{_count(missed)} {'was' if missed == 1 else 'were'} not passed on: {reasons}.")
    return {"pictures": " ".join(lines), **({"images": images, "image_label": LABEL} if images else {})}


def _store(run_id: int, images: list[dict], source: dict, conversation_id: str | None) -> tuple[list[dict], str]:
    """Each picture as a file of the run, and why one was not kept. The run's own limits, as attach_file reads them: one
    over them is left out and never ends the turn (`reserve_artifact` would). Runs in a thread.

    Tools' pictures take at most half of a run's files, so the files the run makes always have room. Known limit: the
    first ones are kept, so a late screenshot of a long task may be missing. Whether to keep the latest instead is left
    to v0.1.68; nothing stored is removed to make room.

    A conversation deleted meanwhile keeps none. Checked here after writing, not in `keep`: a stop ends `keep` at its
    await while this thread goes on. The delete marks the conversation (`sub_sessions.deleted`) before it looks for
    pictures (`forget`), so either this sees the mark or `forget` sees the files."""
    from arslan.execution_budget import BudgetExceeded, current
    from server.services import artifact_store, sub_sessions
    kept, why, budget = [], "", current()
    most = artifact_store.MAX_FILES // 2
    for image in images:
        data = base64.b64decode(image["data"])
        with _STORING:
            files = artifact_store.list_artifacts(run_id)
            if len(files) - len(artifact_store.deliverables(files)) >= most:
                why = f"this answer already has {most} pictures from tools, the most one run keeps"
            elif len(files) >= artifact_store.MAX_FILES:
                why = f"this answer already has {artifact_store.MAX_FILES} files, the most one run can hold"
            elif budget is not None and budget.artifact_bytes + len(data) > budget.limits.artifact_bytes:
                why = f"it does not fit this turn's file budget ({budget.limits.artifact_bytes // 2**20} MB in all)"
            else:
                try:
                    kept.append(artifact_store.store_bytes(
                        run_id, "tool-picture" + (".jpg" if image["mime_type"] == "image/jpeg" else ".png"), data,
                        from_tool=source))
                except (OSError, ValueError, BudgetExceeded) as exc:
                    logger.warning("mcp: a picture could not be kept (%s)", type(exc).__name__)
                    why = "it could not be saved"
    if conversation_id is not None and sub_sessions.deleted(conversation_id):
        artifact_store.delete_tool_pictures([run_id])
        return [], "this conversation was deleted"
    return kept, why


async def keep(result: dict) -> dict:
    """The chat's copy of the pictures the model gets: the same bytes, stored with the run under Arslan's own name and
    marked with the tool they came from (`picture_from`, set by the executor only). `picture_files` is for the window's
    frame alone; `picture_not_kept` stays in the result, so the step's detail and the model both say it."""
    from server.db import session as db_session
    from server.db.models import Run
    from server.services import execution_context
    source, run_id = result.get("picture_from"), execution_context.current_run_id()
    if not source or not result.get("images") or run_id is None:
        return result
    async with db_session.AsyncSessionLocal() as db:
        run = await db.get(Run, run_id)
    kept, why = await asyncio.to_thread(_store, run_id, result["images"], source, run and run.conversation_id)
    missed = len(result["images"]) - len(kept)
    # What the model reads next: only pictures really stored (and so shown by the chat) are called shown.
    shown = ""
    if kept and not missed:
        shown = "Shown to the user in this chat and kept with the answer; no need to save it or take it again."
    elif kept:
        shown = (f"Only {len(kept)} of these {len(result['images'])} pictures were shown to the user in this chat and "
                 f"kept with the answer; the other {missed} were not.")
    said = {"pictures": f"{result['pictures']} {shown}"} if shown and result.get("pictures") else {}
    return {**({"picture_not_kept": f"{_count(missed)} not kept in the chat: {why}."} if missed else {}),
            **result, **said, "picture_files": kept}


async def forget(db, conversation_ids: list[str]) -> None:
    """DELETE /conversations/{id}: the pictures tools returned go with the conversation, as pasted ones do. They are
    found by its runs, which stay with every other file they stored. Never raises: the conversation is already deleted,
    and what is left goes at the next start (`sweep`)."""
    from sqlalchemy import select

    from server.db.models import Run
    from server.services import artifact_store
    try:
        runs = (await db.execute(select(Run.id).where(Run.conversation_id.in_(conversation_ids)))).scalars().all()
        await asyncio.to_thread(artifact_store.delete_tool_pictures, runs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("the pictures of a deleted conversation's tools were not deleted: %s", type(exc).__name__)


async def sweep() -> int:
    """At startup: the pictures of tools that a deleted conversation (its tombstone) still has, because one could not be
    deleted or Arslan ended first. How many went."""
    from sqlalchemy import select

    from server.db import session as db_session
    from server.db.companion_models import ConversationContext
    from server.db.models import Run
    from server.services import artifact_store, sub_sessions
    async with db_session.AsyncSessionLocal() as db:
        runs = (await db.execute(select(Run.id).join(
            ConversationContext, ConversationContext.id == Run.conversation_id).where(
            ConversationContext.kind == sub_sessions.DELETED))).scalars().all()
    return await asyncio.to_thread(artifact_store.delete_tool_pictures, runs)


def returned(content) -> str:
    """How many pictures a result returned, in words (sent or not); empty for none."""
    blocks = _blocks(content)
    return f"{_count(len(blocks))} returned" if blocks else ""


def _count(n: int) -> str:
    return "1 picture" if n == 1 else f"{n} pictures"
