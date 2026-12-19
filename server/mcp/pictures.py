"""Pictures in an MCP tool's result (hands-off design 6.4, item 5): checked here, then sent to the model by the route
read_file's pictures take (`images` of the result: tool_loop._record_tool_result), as bytes Arslan encoded itself.

The data is hostile. Nothing is believed but the bytes: strict base64, the type by its first bytes (never `mimeType`),
size caps before base64 and before a decoder sees it, the pixel cap before any pixel is decoded, off the event loop.
A picture that can't be sent is named with its reason; it never fails the call.

Only `image` blocks are pictures. `structuredContent`, resource links, embedded resources (an image in one too) and
audio are left out of the result, as they were before: nothing is fetched or unpacked for them."""
from __future__ import annotations

import asyncio
import base64
import logging
import re
from collections import Counter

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
LABEL = "picture from an MCP tool"       # never the server's or the tool's own words (file_tools.IMAGE_LABEL)

_TOO_MANY = f"more than {MAX_PICTURES} in one result"
_IMAGE_FILE = r"\.(?:png|jpe?g|webp|gif|bmp|tiff?|heic|avif)\b"
#: A result's text that says a file was saved: "saved it as ./page.png", or a link such as
#: "[Screenshot of viewport](./page.png)". A web address is not a saved file. Bounded, so hostile text stays cheap.
_SAVED = re.compile(r"\b(?:saved|saving|save it (?:as|to)|wrote|written|stored|exported)\b"
                    rf"(?:(?!https?://)[^\n]){{1,300}}?{_IMAGE_FILE}", re.I)
_LINKED = re.compile(r"(?<!!)\[[^\]\n]{0,80}\b(?:screenshot|picture|image|photo)\b[^\]\n]{0,80}\]"
                     rf"\((?!https?://|data:)[^)\n]{{1,300}}?{_IMAGE_FILE}\)", re.I)


class _NotSent(Exception):
    """Why a picture is not passed on, in Arslan's own words."""


def _blocks(content) -> list:
    return [b for b in (content or []) if getattr(b, "type", None) == "image"]


def says_saved(text: str) -> bool:
    """Whether a result's text says the tool saved an image file (judged by its words, never by the tool's name)."""
    return bool(_SAVED.search(text) or _LINKED.search(text))


def _read(data) -> tuple[dict, str]:
    """One picture as it is sent, and its size in words. Runs in a thread."""
    from server.registry import file_tools
    from server.services import ingest
    limit = ingest.IMAGE_MAX_INPUT_BYTES
    if not isinstance(data, str) or not data:
        raise _NotSent("no data")
    if len(data) > 4 * ((limit + 2) // 3):
        raise _NotSent(f"larger than {file_tools._size_text(limit)}")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise _NotSent("not valid base64") from None
    kind = file_tools._sniff(raw[:file_tools._SNIFF_BYTES])
    if kind not in KINDS:
        raise _NotSent("not a PNG, JPEG, GIF or WebP picture")
    try:
        sent, mime, (width, height), shown, multiple = file_tools._image_payload(raw, kind)
    except Exception as exc:  # noqa: BLE001 — a decoder's refusal names a reason, never the bytes
        logger.info("mcp: a %s picture could not be read (%s)", kind, type(exc).__name__)
        raise _NotSent(f"broken, or over {ingest.IMAGE_MAX_PIXELS // 1_000_000} million pixels") from None
    said = f"{width}×{height} px" + (f" made smaller to {shown[0]}×{shown[1]}" if shown != (width, height) else "")
    return ({"mime_type": mime, "data": base64.b64encode(sent).decode()},
            said + (" (first frame only)" if multiple else ""))


async def read(content) -> dict:
    """What a result's image blocks add to it: `images` and `image_label` (taken out before anything is stored), and
    `pictures`, the line that says what was passed on and what was not. Empty without an image block. Never raises."""
    blocks = _blocks(content)
    if not blocks:
        return {}
    images, sizes, why = [], [], Counter()
    for block in blocks[:MAX_PICTURES]:
        try:
            image, size = await asyncio.wait_for(asyncio.to_thread(_read, getattr(block, "data", None)), READ_BOUND_S)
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
    if len(blocks) > MAX_PICTURES:
        why[_TOO_MANY] += len(blocks) - MAX_PICTURES
    lines = [f"{_count(len(images))} returned with this result: {'; '.join(sizes)}."] if images else []
    if missed := sum(why.values()):
        reasons = "; ".join(reason if len(why) == 1 else f"{n} {reason}" for reason, n in why.items())
        lines.append(f"{_count(missed)} {'was' if missed == 1 else 'were'} not passed on: {reasons}.")
    return {"pictures": " ".join(lines), **({"images": images, "image_label": LABEL} if images else {})}


def _count(n: int) -> str:
    return "1 picture" if n == 1 else f"{n} pictures"
