"""Optional request parameters a vendor stopped accepting, healed by resending.

Field report 2026-10-13: claude-sonnet-5-5 answered every request with 400
"`temperature` is deprecated for this model." — the key was fine, Arslan sent a
parameter the model had retired, and only a new release could fix it. Vendors
retire parameters on their own schedule (OpenAI's reasoning models refuse
`temperature` and want `max_completion_tokens` for `max_tokens`), so a table in
the code is only as new as the release it shipped in.

The rule here: a 400/422 that names, as refused, an optional parameter THIS
request sent is answered by resending without it — or under the name the error
asks for. Nothing else is retried: a parameter the request did not send is
never invented, a key/quota/rate error never matches, and a parameter healed
once is gone from the payload, so the resends are bounded by what it carried.

What is remembered (per endpoint+model, in this process only) is narrower than
what is tried: a heal counts only when the answer after it stopped naming its
parameter — a success, or an error about something else. A strict server that
lists the fields it DOES accept names `temperature` again, and that drop is
never learned. After a restart the first request re-learns with one rejected
(unbilled) round trip.
"""
from __future__ import annotations

import itertools
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from typing import Any, TypeVar

import httpx

T = TypeVar("T")
logger = logging.getLogger(__name__)

# Sampling knobs a request can do without. Never a parameter that changes what
# is asked (messages, tools, thinking switches): dropping those changes meaning.
# `thinkingConfig` is no switch: Gemini's is sent only to have a spoken answer sooner.
_DROPPABLE = ("temperature", "top_p", "top_k", "block_binding", "context_management", "ttl", "display", "thinkingConfig")
# How a refusal writes a parameter it does not name as it was sent. Named like this in a 400, it is the one refused.
_WRITTEN = {"thinkingConfig": re.compile(r"thinking[ _]?(?:config|level)", re.I)}
# 0.1.63 K3: `ttl` sits inside every cache_control marker (system, tool and message blocks). Refused, it
# goes from every marker; the markers stay (the default five-minute cache).
_IN_MARKERS = ("ttl",)
# 0.1.63 K1: an opt-in beta field and the `anthropic-beta` value that enables it go together. An
# endpoint that refuses either (a proxy, an older API version) gets both dropped and remembered;
# the request means the same without them (the caller trims context itself instead, K1b). Betas
# travel in the payload's private "_betas" list until the provider turns it into the header.
_BETA_OF = {"block_binding": "thinking-binding-controls-2026-08-01",
            "context_management": "context-management-2025-06-27",
            # K8b: Claude's progress updates (thinking.display "updates"); without them the blocks are empty
            "display": "thinking-display-updates-2026-08-18"}
# v0.1.66 (Exec's bench): an Anthropic organization not entitled to one of those betas answers the native request
# 403 `forbidden` ("Request not allowed") or `permission_error`, naming none of them. Every beta and its field go at
# once, in one resend. Learned only on a second strike (the audit): answered without them in two separate turns
# (`TURN`); the turn of the first strike sends no betas again, the next turn tries them once more. The two turns must
# follow each other (the audit's read of #1120): a request answered while carrying the betas clears the strike, and the
# second run must have begun after the first one ended (`counts_as_second`: two runs at once under one blip are one
# strike). A request that carried no beta (the legacy one) is never resent: its 403 is the key's or the organization's,
# as before.
_FORBIDDEN = ("forbidden", "permission_error")
# OpenAI's reasoning models: "Use 'max_completion_tokens' instead." Renamed only
# when the error itself names the new key, so the budget is kept, never lost.
_RENAMES = {"max_tokens": "max_completion_tokens"}
# Containers a parameter may sit in (Gemini: generationConfig.temperature).
_NESTED = ("generationConfig", "thinking")

_REFUSED = re.compile(
    r"unsupported|not supported|deprecated|does not support|no longer (?:accepted|supported)|"
    r"not allowed|not permitted|only the default|unknown (?:parameter|field|argument|name)|"
    r"unrecognized|extra (?:inputs|fields) are not permitted|cannot find field|unexpected value", re.I)

#: v0.1.66 (#1120 review): an error a streamed reply sent after it started (anthropic_stream's `error` frame), marked
#: on its stand-in response. The request was accepted and output may be out already: never healed, never resent.
IN_STREAM = "arslan_in_stream"

_learned: dict[str, dict[str, str | None]] = {}
#: v0.1.66: per endpoint+model, the betas a 403 took away, until the turn that learned it tells the user (`take_notice`).
_notices: dict[str, list[str]] = {}
_CLOCK = itertools.count()
#: The most strikes kept per endpoint while none counts as a second (runs at once, each struck, none ended yet).
_KEPT_STRIKES = 8


class Run:
    """One run's span: the tool loop's run_native (`TURN`), or a request outside one. Only the order matters, so it is
    a counter, never a clock: `started` when it begins, `ended` when it ends (None while it runs)."""
    __slots__ = ("started", "ended")

    def __init__(self) -> None:
        self.started, self.ended = next(_CLOCK), None

    def end(self) -> None:
        if self.ended is None:
            self.ended = next(_CLOCK)


def counts_as_second(strikes: list[Run], run: Run) -> bool:
    """Record `run`'s strike in `strikes` (once per run); True when an earlier one makes it the second: a run that had
    ENDED before this one began. Runs at once (two conversations, a chat turn and the job it started, a run nested in
    another) see one blip together, and that is one strike (#1124 review)."""
    if not any(seen is run for seen in strikes):
        strikes.append(run)
        del strikes[:-_KEPT_STRIKES]
    return any(seen.ended is not None and seen.ended < run.started for seen in strikes)


#: v0.1.66 (the audit, P2-a): the run a request belongs to, set by the tool loop for each run (`Run`). One stray 403 (a
#: route or a region blip) costs only its turn; the betas are learned refused once two runs, one after the other, saw
#: 403 then an answer.
TURN: ContextVar[Run | None] = ContextVar("param_heal_turn", default=None)
_strikes: dict[str, list[Run]] = {}
#: model_step's `_NATIVE_STRIKES` (the same dict): per endpoint, the runs whose native request got a 403 even without
#: its betas. Kept here so an accepted native request clears them where it is acknowledged (`accepted`).
native_strikes: dict[str, list[Run]] = {}


def forget() -> None:
    """Tests only: drop everything learned in this process."""
    _learned.clear()
    _notices.clear()
    _strikes.clear()
    native_strikes.clear()


def _struck_this_turn(fingerprint: str) -> bool:
    token = TURN.get()
    return token is not None and any(seen is token for seen in _strikes.get(fingerprint, ()))


def in_stream(exc: BaseException | None) -> bool:
    """Whether `exc`, or an error it was raised from, came inside a streamed reply (`IN_STREAM`)."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        response = getattr(exc, "response", None)
        if isinstance(response, httpx.Response) and response.extensions.get(IN_STREAM):
            return True
        exc = exc.__cause__
    return False


def take_notice(fingerprint: str) -> list[str]:
    """The fields this endpoint+model's organization refused with a 403 (`_FORBIDDEN`), once: for the user's note."""
    return _notices.pop(fingerprint, [])


def refused(fingerprint: str, key: str) -> bool:
    """Whether this endpoint+model is known to refuse `key` (it is left out of every request), or, for a beta's field,
    refused it once in this turn (left out for the rest of the turn)."""
    learned = _learned.get(fingerprint, {})
    return (key in learned and learned[key] is None) or (key in _BETA_OF and _struck_this_turn(fingerprint))


def _containers(payload: dict[str, Any]):
    yield payload
    for name in _NESTED:
        inner = payload.get(name)
        if isinstance(inner, dict):
            yield inner


def _markers(payload: dict[str, Any]):
    """Every cache_control object of an Anthropic payload."""
    blocks = [*(payload.get("system") if isinstance(payload.get("system"), list) else []),
              *(payload.get("tools") if isinstance(payload.get("tools"), list) else [])]
    for message in payload.get("messages") if isinstance(payload.get("messages"), list) else []:
        content = message.get("content") if isinstance(message, dict) else None
        blocks += content if isinstance(content, list) else []
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get("cache_control"), dict):
            yield block["cache_control"]


def _sent(payload: dict[str, Any]) -> set[str]:
    keys = {key for box in _containers(payload) for key in box}
    return keys | {key for marker in _markers(payload) for key in marker if key in _IN_MARKERS}


def _change(payload: dict[str, Any], key: str, new: str | None) -> bool:
    if key in _IN_MARKERS:
        found = [marker for marker in _markers(payload) if key in marker]
        for marker in found:
            del marker[key]
        return bool(found)
    for box in _containers(payload):
        if key in box:
            value = box.pop(key)
            if new is not None:
                box[new] = value
            beta = _BETA_OF.get(key)
            betas = payload.get("_betas")
            if beta and isinstance(betas, list) and beta in betas:
                betas.remove(beta)
            return True
    return False


def prepare(fingerprint: str, payload: dict[str, Any]) -> None:
    """Apply what this endpoint+model already refused, before the first send (and, in a turn that saw its betas
    refused once, the betas: not sent again in that turn)."""
    for key, new in _learned.get(fingerprint, {}).items():
        _change(payload, key, new)
    if payload.get("_betas") and _struck_this_turn(fingerprint):
        for key in _BETA_OF:
            _change(payload, key, None)
        payload.pop("_betas", None)


def _reason(response: httpx.Response) -> tuple[str, str | None]:
    """The vendor's message (error.message when the body is the usual JSON, else
    the raw body) and the parameter it blames (OpenAI's error.param), if any."""
    try:
        text = response.text or ""
    except Exception:  # noqa: BLE001 — a body that cannot be read heals nothing
        return "", None
    try:
        data = json.loads(text)
    except ValueError:
        return text, None
    err = data.get("error") if isinstance(data, dict) else None
    if not isinstance(err, dict):
        return text, None
    message, param = err.get("message"), err.get("param")
    return (message if isinstance(message, str) and message else text,
            param if isinstance(param, str) else None)


def _error_type(response: httpx.Response) -> str:
    """The error's type (Anthropic: error.type, "forbidden" or "permission_error" on a 403), or ""."""
    try:
        err = json.loads(response.text or "").get("error")
    except Exception:  # noqa: BLE001 — an unreadable or non-JSON body names no type
        return ""
    kind = err.get("type") if isinstance(err, dict) else None
    return kind if isinstance(kind, str) else ""


def _position(key: str, text: str) -> int | None:
    found = (_WRITTEN[key].search(text) if key in _WRITTEN else
             re.search(rf"(?<!\w){re.escape(key)}(?!\w)", text))
    return found.start() if found else None


class Heals:
    """The resends of one request, and which of them earned remembering."""

    def __init__(self) -> None:
        self.pending: tuple[str, str | None] | None = None
        self.forbidden: list[str] | None = None        # v0.1.66: the betas a 403 took away, pending
        self.kept: list[tuple[str, str | None]] = []
        self.struck: list[str] = []                    # v0.1.66: answered without them: one strike (`settle`)

    def judge(self, message: str | None) -> None:
        """The answer after the last heal: None = success, else its message."""
        if self.pending is not None:
            if message is None or _position(self.pending[0], message) is None:
                self.kept.append(self.pending)
            self.pending = None
        if self.forbidden is not None:
            # A strike only if this request is answered (`settle`): a 403 after the drop is raised, never settled.
            self.struck += self.forbidden
            self.forbidden = None


def recover(exc: httpx.HTTPStatusError, payload: dict[str, Any], heals: Heals) -> bool:
    """True when `payload` was changed and should be sent again."""
    if in_stream(exc):
        heals.judge("")
        return False
    status = exc.response.status_code
    if status == 403:
        heals.judge("")
        return _drop_betas(exc.response, payload, heals)
    if status not in (400, 422):
        heals.judge("")
        return False
    message, param = _reason(exc.response)
    heals.judge(message)
    sent = _sent(payload)
    if not _REFUSED.search(message) and not any(key in sent and _position(key, message) is not None for key in _WRITTEN):
        return False
    candidates: dict[str, int] = {}
    for key in (*_DROPPABLE, *_RENAMES):
        at = _position(key, message)
        if at is None and key in _BETA_OF:
            at = _position(_BETA_OF[key], message)       # the beta value named instead of the field
        if key not in sent or (at is None and key != param):
            continue
        new = _RENAMES.get(key)
        if new is not None and _position(new, message) is None:
            continue
        candidates[key] = at or 0
    if param is not None:
        # The vendor said which parameter; anything else it names is context.
        candidates = {param: 0} if param in candidates else {}
    if not candidates:
        return False
    # Otherwise the one named first: "unknown field `max_tokens`, expected one of
    # …, `temperature`" blames max_tokens, not the field it says it accepts.
    key = min(candidates, key=candidates.__getitem__)
    new = _RENAMES.get(key)
    if not _change(payload, key, new):
        return False        # nothing changed: resending would loop
    heals.pending = (key, new)
    logger.info("Model endpoint refused %r; sending again %s", key,
                f"as {new!r}" if new else "without it")
    return True


def _drop_betas(response: httpx.Response, payload: dict[str, Any], heals: Heals) -> bool:
    """v0.1.66: a 403 refusal (`_FORBIDDEN`) of a request that carried betas: every beta field and header value goes,
    once (no `_betas` is left, so a second 403 is raised)."""
    if not payload.get("_betas") or _error_type(response) not in _FORBIDDEN:
        return False
    sent = _sent(payload)
    heals.forbidden = [key for key in _BETA_OF if key in sent and _change(payload, key, None)]
    payload.pop("_betas", None)          # a beta with no field of its own goes too: the refusal names none
    logger.warning("Model endpoint refused the request's betas (403); sending again without them")
    return True


def settle(fingerprint: str, heals: Heals, *, carried_betas: bool = False, run: Run | None = None) -> None:
    """The request succeeded: remember the heals that earned it. Answered while still carrying its betas, it shows the
    account takes them: an earlier strike was a stray one and is forgotten (only strikes in a row are learned)."""
    heals.judge(None)
    accepted(fingerprint, carried_betas=carried_betas)
    if heals.struck:
        run = run or TURN.get() or Run()            # outside a turn, each request is its own run (`send`)
        if counts_as_second(_strikes.setdefault(fingerprint, []), run):     # learned, and the user is told
            _learned.setdefault(fingerprint, {}).update({key: None for key in heals.struck})
            _notices[fingerprint] = sorted({*_notices.get(fingerprint, []), *heals.struck})
            del _strikes[fingerprint]
        heals.struck = []
    if heals.kept:
        _learned.setdefault(fingerprint, {}).update(heals.kept)
        logger.info("Remembered for this model endpoint: %s", ", ".join(
            f"{key} -> {new}" if new else f"no {key}" for key, new in heals.kept))
        heals.kept = []


def accepted(fingerprint: str, *, carried_betas: bool, native: bool = False) -> None:
    """The API accepted a request (its status was 2xx): one that carried the betas shows the account takes them, and a
    native one that it takes the native request, so an earlier strike of that kind was a stray one and is forgotten.
    Called by `settle`, and by a streamed send as soon as its stream starts (#1124 and #1126 reviews): a stream that
    fails after that was still accepted."""
    if carried_betas:
        _strikes.pop(fingerprint, None)
    if native:
        native_strikes.pop(fingerprint, None)


async def send(fingerprint: str, payload: dict[str, Any],
               attempt: Callable[[dict[str, Any]], Awaitable[T]]) -> T:
    """One request: `attempt(payload)` is a single HTTP send that raises
    httpx.HTTPStatusError (body readable) on an error status."""
    prepare(fingerprint, payload)
    heals, own = Heals(), (Run() if TURN.get() is None else None)       # outside a turn, this request is its run
    try:
        while True:
            try:
                result = await attempt(payload)
            except httpx.HTTPStatusError as exc:
                if recover(exc, payload, heals):
                    continue
                raise
            settle(fingerprint, heals, carried_betas=bool(payload.get("_betas")), run=own)
            return result
    finally:
        if own is not None:
            own.end()


async def stream(fingerprint: str, payload: dict[str, Any],
                 attempt: Callable[[dict[str, Any]], AsyncIterator[T]]) -> AsyncIterator[T]:
    """As send(), for a streamed reply: resent only if it failed before its
    first item, and settled at that first item (a reader may stop early)."""
    prepare(fingerprint, payload)
    heals, own = Heals(), (Run() if TURN.get() is None else None)       # outside a turn, this request is its run
    try:
        while True:
            started = False
            try:
                async for item in attempt(payload):
                    if not started:
                        started = True
                        settle(fingerprint, heals, carried_betas=bool(payload.get("_betas")), run=own)
                    yield item
            except httpx.HTTPStatusError as exc:
                if not started and recover(exc, payload, heals):
                    continue
                raise
            if not started:
                settle(fingerprint, heals, carried_betas=bool(payload.get("_betas")), run=own)
            return
    finally:
        if own is not None:
            own.end()
