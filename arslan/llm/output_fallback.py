"""v0.1.64: one resend at 8,192 when an endpoint refuses the declared output cap.

OpenAI-compatible, Gemini and streamed Claude requests declare the model's documented maximum, or 32,768 for an
unknown model (output_budget). A custom or smaller model may allow less, and OpenRouter
refuses a cap the key's credit cannot cover (402 "... or fewer max_tokens"). Such a refusal (400, 402
or 422 whose message names the cap parameter this request sent) is answered by sending the same
request again, once, at output_budget.REFUSED_CAP_FALLBACK. Anything else is raised as before. A
refused request was not generated, so it is not billed. Wraps param_heal, which still renames or
drops what an endpoint refuses first.

A refusal is remembered per endpoint fingerprint (base URL, model and key hash), in this process only:
later requests there open at the fallback, so they are not refused once each. After a restart the first
request learns it again with one refused (unbilled) round trip, as param_heal does.
"""
from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx

from arslan.llm import param_heal
from arslan.llm.output_budget import REFUSED_CAP_FALLBACK

T = TypeVar("T")
logger = logging.getLogger(__name__)

_STATUSES = (400, 402, 422)
_TOP_LEVEL = ("max_completion_tokens", "max_tokens")      # OpenAI-compatible bodies
_GEMINI = ("generationConfig", "maxOutputTokens")
# A refusal of the parameter itself, not of its size: param_heal's to rename or drop, never resent here.
_PARAMETER_REFUSED = re.compile(r"unsupported parameter|not supported|unknown (?:parameter|field|name)|"
                                r"unrecognized|extra (?:inputs|fields)|cannot find field|deprecated", re.I)


# Endpoint fingerprints (providers' endpoint_fingerprint) known to refuse a cap above REFUSED_CAP_FALLBACK.
_refused_caps: set[str] = set()


def forget() -> None:
    """Tests only: drop every refusal remembered in this process."""
    _refused_caps.clear()


def refuse(fingerprint: str) -> None:
    """Later requests to this endpoint open at the fallback: its window can't hold a larger cap beside the input."""
    _refused_caps.add(fingerprint)


def opens_at(fingerprint: str, cap: int) -> int:
    """The cap a request that declares `cap` goes out with."""
    return min(cap, REFUSED_CAP_FALLBACK) if fingerprint in _refused_caps else cap


def _opened_at_fallback(fingerprint: str, payload: dict[str, Any]) -> None:
    """A request to an endpoint known to refuse a larger cap is sent at the fallback; a smaller cap is kept."""
    slot = _slot(payload) if fingerprint in _refused_caps else None
    if slot is not None and isinstance(slot[0][slot[1]], int) and slot[0][slot[1]] > REFUSED_CAP_FALLBACK:
        slot[0][slot[1]] = REFUSED_CAP_FALLBACK


def _squashed(text: str) -> str:
    """Lower case without separators: "maxOutputTokens", "max_output_tokens" and "max output tokens" agree."""
    return re.sub(r"[\s_\-`'\"]", "", text.lower())


def _slot(payload: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
    for key in _TOP_LEVEL:
        if key in payload:
            return payload, key
    config = payload.get(_GEMINI[0])
    if isinstance(config, dict) and _GEMINI[1] in config:
        return config, _GEMINI[1]
    return None


def lowered(exc: httpx.HTTPStatusError, payload: dict[str, Any]) -> bool:
    """Set the cap to the fallback when `exc` refused it; True when `payload` changed. An error sent inside a
    reply that had started is no refusal: text may be out already."""
    if param_heal.in_stream(exc) or exc.response.status_code not in _STATUSES:
        return False
    slot = _slot(payload)
    if slot is None:
        return False
    box, key = slot
    if not isinstance(box[key], int) or box[key] <= REFUSED_CAP_FALLBACK:
        return False
    try:
        text = exc.response.text or ""
    except Exception:  # noqa: BLE001 — a body that cannot be read names nothing
        return False
    if _squashed(key) not in _squashed(text) or _PARAMETER_REFUSED.search(text):
        return False
    logger.info("Model endpoint refused %s=%d; sending once more at %d", key, box[key], REFUSED_CAP_FALLBACK)
    box[key] = REFUSED_CAP_FALLBACK
    return True


#: The output cap of the latest request (after any lowering), for the turn's receipt.
_sent: ContextVar[dict | None] = ContextVar("output_limit_sent", default=None)


def track() -> dict:
    """A holder the requests made from here on write their cap in (a child task shares it, as it would not a plain
    ContextVar): `holder["limit"]` is the cap of the latest request, as it went out, `holder["images"]` how many
    pictures it carried."""
    holder: dict = {"limit": None, "effort": None, "images": None}
    _sent.set(holder)
    return holder


def _note_sent(payload: dict[str, Any]) -> None:
    holder, slot = _sent.get(), _slot(payload)
    if holder is not None:
        value = slot[0][slot[1]] if slot else None
        holder["limit"] = value if isinstance(value, int) else None
        config = payload.get("output_config")
        holder["effort"] = config.get("effort") if isinstance(config, dict) else (
            (payload.get(_GEMINI[0]) or {}).get("thinkingConfig") or {}).get("thinkingLevel")
        holder["images"] = _images_in(payload)


def _images_in(payload: dict[str, Any]) -> int:
    """The image parts in the messages of a request body, in any provider's shape (Claude's may sit in a tool result).
    Only where a message holds its parts: a tool call's arguments are never read."""
    def count(parts) -> int:
        return sum((part.get("type") in ("image", "image_url") or "inline_data" in part)
                   + (count(part.get("content")) if part.get("type") == "tool_result" else 0)
                   for part in parts if isinstance(part, dict)) if isinstance(parts, list) else 0
    return sum(count(m.get("content", m.get("parts"))) for m in payload.get("messages") or payload.get("contents") or ())


async def send(fingerprint: str, payload: dict[str, Any],
               attempt: Callable[[dict[str, Any]], Awaitable[T]]) -> T:
    """param_heal.send, sent once more at the fallback cap when the cap was refused."""
    _opened_at_fallback(fingerprint, payload)
    _note_sent(payload)
    try:
        return await param_heal.send(fingerprint, payload, attempt)
    except httpx.HTTPStatusError as exc:
        if not lowered(exc, payload):
            raise
    _refused_caps.add(fingerprint)
    _note_sent(payload)
    return await param_heal.send(fingerprint, payload, attempt)


async def stream(fingerprint: str, payload: dict[str, Any],
                 attempt: Callable[[dict[str, Any]], AsyncIterator[T]]) -> AsyncIterator[T]:
    """param_heal.stream, likewise; only a refusal before the first item is sent again."""
    _opened_at_fallback(fingerprint, payload)
    _note_sent(payload)
    started = False
    try:
        async for item in param_heal.stream(fingerprint, payload, attempt):
            started = True
            yield item
        return
    except httpx.HTTPStatusError as exc:
        if started or not lowered(exc, payload):
            raise
    _refused_caps.add(fingerprint)
    _note_sent(payload)
    async for item in param_heal.stream(fingerprint, payload, attempt):
        yield item
