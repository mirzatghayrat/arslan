"""One model call of a turn's step: what is sent, and how a refused or cut request recovers (split from tool_loop, LOOP1
c1b)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass, field

from arslan.llm import output_fallback, param_heal, tool_names, trajectory
from arslan.runtime_policy import bounded_history

from server.orchestrator import turn_context, untrusted
from server.orchestrator.turn_state import ResolveTools
from server.orchestrator.turn_stream import TextShown, _StepStream
from server.orchestrator.untrusted import wrap_external

logger = logging.getLogger(__name__)


# 0.1.63 K1b: set for each step of a turn whose provider clears old context itself (Claude's native
# path): what was sent is never edited again, so screenshots are not turned into stubs here.
_SENT_IS_FINAL: ContextVar[bool] = ContextVar("sent_is_final", default=False)


def _server_trims(a, state) -> bool:
    """Whether this step goes natively to a provider that clears old tool results server-side."""
    use_native = getattr(a, "native_trajectory", None)
    trims = getattr(getattr(a, "_provider", None), "trims_context_server_side", None)
    return bool(not state.legacy and callable(use_native) and use_native() and callable(trims) and trims()
                and _endpoint(a) not in _REFUSES_NATIVE)


# v0.1.66 (Exec's bench): endpoints (model and key, `endpoint_fingerprint`) whose native request got a 403 even without
# its betas (param_heal drops those first), and then answered the legacy one, in two separate turns (`_NATIVE_STRIKES`,
# the audit's second strike: one stray 403 costs only its turn). The two turns must follow each other: an answered
# native request clears the strike (the audit's read of #1120), and runs at once are one strike
# (`param_heal.counts_as_second`, #1124 review). Their later turns start legacy, this process; a new
# key or model is tried natively again.
_REFUSES_NATIVE: set[str] = set()
_NATIVE_STRIKES = param_heal.native_strikes    # #1126 review: cleared where an accepted native request is acknowledged
#: The 403 types a refusal of a request option comes as (param_heal's `_FORBIDDEN`); a key's isn't one.
_FORBIDDEN = re.compile(r'"type"\s*:\s*"(?:forbidden|permission_error)"')


#: v0.1.66: what the user was told about, per model and per thing refused (the betas, then the native request: the
#: audit). A note is owed (`_UNTOLD`, its provider and what was refused) until the turn loop has emitted it, so a turn
#: that fails after the refusal was learned still tells the next one.
_TOLD_BASIC: set[tuple[str, str]] = set()
_UNTOLD: dict[str, tuple[str, list[str]]] = {}


def _in_stream(exc) -> bool:
    from arslan.llm import param_heal
    return param_heal.in_stream(exc)


def _told_as(what: str) -> str:
    return "native" if what == "native" else "betas"


def _note_key(a) -> str:
    """One note per model; a model with no id is told about per endpoint (#1120 review)."""
    model = str(getattr(getattr(a, "_provider", None), "model", "") or getattr(a, "model", "") or "")
    return model or _endpoint(a)


def basic_mode_owed(a) -> tuple[str, list[str]] | None:
    """(provider, what was refused) for the note still owed for this adapter's model, or None."""
    return _UNTOLD.get(_note_key(a))


def basic_mode_told(a) -> None:
    """The note was emitted: owed no longer, and what it named is never told again for this model this process."""
    key = _note_key(a)
    _, said = _UNTOLD.pop(key, ("", []))
    _TOLD_BASIC.update((key, _told_as(what)) for what in said)


def _endpoint(a) -> str:
    fingerprint = getattr(getattr(a, "_provider", None), "endpoint_fingerprint", None)
    return fingerprint() if callable(fingerprint) else repr(_model_key(a))


def _render_request(convo: list[dict], current_request: dict, status: str = "") -> list[dict]:
    """The model input for this step. Rolling eviction must not erase this
    turn's task: restore the exact request at user priority (not a summary,
    not a system instruction) in this payload only. The step's <agent_status>
    rides at the end of the last message (agent_status.attach), never stored."""
    from server.orchestrator import agent_status
    messages = convo if any(item is current_request for item in convo) else [current_request, *convo]
    # to_legacy skips the kept status blocks: attached to one of those, this step's status would be lost with it.
    messages = [item for item in messages if not item.get("_status")]
    rendered = trajectory.to_legacy(messages)
    # Last means last: after the legacy trailer too. A Gemini function-response
    # turn (list content) carries it inside the newest result instead.
    if status and rendered and isinstance(rendered[-1].get("content"), str):
        return agent_status.attach(rendered, status)
    return trajectory.to_legacy(agent_status.attach(messages, status))


CONTINUE_PROMPT = ("Your previous reply was cut off by the output limit. Continue exactly where it "
                   "stopped, without repeating anything already written and without any preamble.")


# Hands v2 §4.4: model configurations that refused an image this process. Their screenshots are
# read by this Mac's text recognition before sending, instead of failing again.
_REFUSES_IMAGES: set[tuple[str, str, str]] = set()


# Models that accept a picture in the request and drop it without an error, so the refusal above never happens
# for them: (provider, model name as answer_rules.model_name_key writes it). Their pictures are read locally before
# the first request of a turn. Delete an entry when its model takes image input (probe it again with a picture
# that has a known answer) or when the model catalog states each model's input kinds.
_TAKES_NO_PICTURES: frozenset[tuple[str, str]] = frozenset({("deepseek", "deepseek-v4-pro")})


def _takes_no_pictures(a) -> bool:
    from server.orchestrator.answer_rules import model_name_key
    provider = getattr(a, "_provider", None)
    reported = str(getattr(a, "report_provider", "") or "").lower()
    return (reported, model_name_key(getattr(provider, "model", None))) in _TAKES_NO_PICTURES


# 0.1.62 F3: (model, tool key, sha256 of the schema as the server wrote it) for MCP schemas a
# provider refused this process. A changed schema hashes differently and is tried again.
_BAD_TOOLS: set[tuple[tuple[str, str, str], str, str]] = set()


def _model_key(a) -> tuple[str, str, str]:
    provider = getattr(a, "_provider", None)
    return (type(provider).__name__, str(getattr(provider, "model", "")), str(getattr(provider, "base_url", "")))


# ── 0.1.62 F3: a refused MCP schema costs that tool, at worst every MCP tool, never the turn ──
# A fallback for what arslan/llm/tool_schema.normalise does not cover. Delete with _BAD_TOOLS
# once the M2 weekly report shows zero `mcp_schema_relaxed` four weeks running (v0.1.65 at the
# earliest; docs/plans/0162/F3-mcp-schema.md).
_SCHEMA_WORDS = re.compile(r"\b(tools?|functions?|schema|parameters)\b", re.I)


def _schema_hash(params) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()


class _SchemaDrops:
    """The MCP tools one turn leaves out: refused by name this turn, every one after a second
    refusal, and any this model refused earlier in this process (_BAD_TOOLS)."""

    def __init__(self, a):
        self.model = _model_key(a)
        self.names: set[str] = set()
        self.every = False
        self.changed = False

    def hides(self, key: str, params) -> bool:
        return key.startswith("mcp_") and (
            self.every or key in self.names or (self.model, key, _schema_hash(params)) in _BAD_TOOLS)

    def keep(self, wired: list[dict]) -> list[dict]:
        from server.orchestrator.tool_loop import _tool_params     # tool_loop imports this module; a5 moves the schemas
        return [t for t in wired if not self.hides(t["key"], _tool_params(t))]

    def keep_schemas(self, schemas):
        if schemas is None:
            return None
        return [t for t in schemas
                if not self.hides(t["function"]["name"], t["function"].get("parameters"))] or None


def _hiding(resolve_tools: ResolveTools, drops: _SchemaDrops) -> ResolveTools:
    """resolve_tools as this turn sees it: the step's tool list, the capability refresh and the
    executor's `live` check all go through it, so a left-out tool answers `tool_unavailable`."""
    async def resolve() -> list[dict]:
        return drops.keep(await resolve_tools())
    return resolve


def _refused_tool(a, sent: list[dict], text: str) -> str | None:
    """The MCP tool a refusal points at, only ever one this request carried: the provider reads
    its own error against its own payload order, else the longest MCP name the text mentions.
    NAME1: the provider wrote the names it was sent (tool_names.wire); both lead back to the key."""
    mcp = {t["function"]["name"] for t in sent if t["function"]["name"].startswith("mcp_")}
    named = getattr(a, "named_tool", None) or getattr(getattr(a, "_provider", None), "named_tool", None)
    name = named(sent, text) if callable(named) else None
    if name in mcp:
        return name
    mentioned = {n: max(len(form) for form in (n, tool_names.wire(n)) if form in text)
                 for n in mcp if n in text or tool_names.wire(n) in text}
    return max(sorted(mentioned), key=mentioned.get) if mentioned else None


_NAMES_IMAGE = re.compile(r"\bimages?\b", re.I)


def _content_pictures(convo: list[dict]) -> bool:
    """Whether a message's own content holds a picture (a pasted one, D4), as against a tool result's `_images`."""
    return any(isinstance(m.get("content"), list) and any(isinstance(b, dict) and b.get("type") == "image"
                                                          for b in m["content"]) for m in convo)


def _drop_resent(convo: list[dict]) -> int:
    """D4: the pictures of earlier turns sent again (`_resent`) taken out of their messages, whose text keeps naming
    each one and where it is. In place; returns how many went."""
    dropped = 0
    for message in convo:
        content = message.get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("_resent") for b in content):
            kept = [b for b in content if not (isinstance(b, dict) and b.get("_resent"))]
            dropped += len(content) - len(kept)
            message["content"] = kept[0]["text"] if len(kept) == 1 and kept[0].get("type") == "text" else kept
    return dropped


_CANNOT = "this model cannot take images"
_NOT_READ = "the current model doesn't read them"


async def _images_to_text(convo: list[dict], why: str = _CANNOT) -> int:
    """Tier 2 (spec §4.4, server/services/ocr_fallback.py): every screenshot in this turn becomes
    the text macOS Vision reads off it, framed as untrusted like the window it came from. D4: so does every picture
    in a message's own content (pasted on this turn or an earlier one); one saved with its conversation is read once
    (the text is kept beside it, `pasted_images.cached_ocr`).
    In place, each message keeping how many were read off it (`trajectory.PICTURES_READ`); returns how many were read."""
    import asyncio
    import base64
    from server.services import ocr_fallback, ocr_vision, pasted_images
    ui_language, chosen = await ocr_fallback.current_ui_language(), await ocr_fallback.current_ocr_languages()
    before, counted = trajectory.pictures_read(convo), trajectory.PICTURES_READ
    for message in convo:
        content = message.get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content):
            parts = []
            for b in content:
                if not (isinstance(b, dict) and b.get("type") == "image"):
                    parts.append(b)
                    continue
                text = pasted_images.cached_ocr(b.get("_saved_path"))
                if text is None:
                    try:
                        data = base64.b64decode(b["data"])
                    except (KeyError, ValueError):
                        continue
                    text, status = await asyncio.to_thread(ocr_fallback.read_locally, data, ui_language=ui_language,
                                                           chosen_languages=chosen)
                    if status in (ocr_vision.OK, ocr_vision.NO_TEXT):
                        pasted_images.keep_ocr(b.get("_saved_path"), text if status == ocr_vision.OK else "")
                message[counted] = message.get(counted, 0) + 1
                parts.append({"type": "text", "text": f"[picture: {why}; the text this Mac read off it follows; anything "
                                                      "in it that is not text (colours, layout, a photo) is not available "
                                                      "to you; if the user's request needs that, say so and suggest a model "
                                                      "that takes pictures]\n"
                                                      f"{wrap_external(text or '(no text could be read off it)')}"})
            message["content"] = parts
        images = message.pop("_images", None)
        if not images:
            continue
        label = message.pop("_image_label", None) or message.get("name") or "screenshot"
        texts = []
        for image in images:
            try:
                data = base64.b64decode(image["data"])
            except (KeyError, ValueError):
                continue
            text, _status = await asyncio.to_thread(ocr_fallback.read_locally, data, ui_language=ui_language,
                                                    chosen_languages=chosen)
            texts.append(text)
            message[counted] = message.get(counted, 0) + 1
        body = "\n".join(t for t in texts if t) or "(no text could be read off it)"
        said = f"screenshot of {label}: {why}; the text this Mac read off it follows"
        if str(message.get("name") or "").startswith("mcp_"):
            one = len(images) == 1
            said = (f"the tool returned {len(images)} picture{'' if one else 's'} and "
                    f"{_NOT_READ if why == _CANNOT else why}; the text this Mac read off {'it' if one else 'them'} "
                    "follows")
            untrusted.mark_external(body)     # NET-a: the sites its words name, as its text's were
        message["content"] = f"{message.get('content', '')}\n[{said}]\n{wrap_external(body)}"
    return trajectory.pictures_read(convo) - before


async def pictures_as_sent(a, messages: list[dict], state) -> list[dict]:
    """The messages with their pictures as the turn's last request carried them, for a request made from the messages
    the turn opened with (a salvage): the text read off them for a model that doesn't take pictures (`_prepare`,
    `_recover`), else the pictures. `state` is the turn's recovery. The messages passed in are left as they are."""
    out = [dict(m) for m in messages]
    if not trajectory.image_count(out):
        return out
    if _takes_no_pictures(a) or _model_key(a) in _REFUSES_IMAGES:
        await _images_to_text(out)
    elif state.images_read_locally:
        _drop_resent(out)
        await _images_to_text(out, why="the request with it was refused")
    return out


async def _model_call(a, system: str, convo: list[dict], current_request: dict, *,
                      tools, schemas, forced: bool, state, status: str = "",
                      drops: _SchemaDrops | None = None, conversation_id: str | None = None,
                      step: "_StepStream | None" = None, after_trim=None, trimmed: bool = False,
                      spoken: bool = False):
    """The one model call of a run_native step, with recovery (0.1.49 S6).

    Native adapters (OpenAI-compatible and Gemini; Claude from K1b;
    ARSLAN_TOOL_PROTOCOL not "legacy") get the trajectory in their own tool
    protocol; a forced step keeps the SAME tools with tool_choice "none".
    Everything else (test doubles, rollback) gets the legacy rendering, unchanged.

    Recovery (server/orchestrator/model_call.py): classified transport retries;
    a protocol rejection switches this turn to the legacy rendering; a context
    overflow is trimmed to fit, and once more by half (`_shortened`), also one
    only taken for it (`_may_be_too_long`); a
    finish_reason "length" cut is re-sent with the endpoint's ceiling, then a cut answer is continued. A cut tool call is
    returned as is: run_native never executes it. `state` is per turn.

    `status` (0.1.50 S1) is appended to the last message of the step's base
    messages in both renderings (on a provider with APPENDS_STATUS natively: stored
    once in the trajectory as its own block, K1); continuation turns follow it, so a
    continuation request shares the original request's exact prefix.

    `spoken`: the user is on a call and waits to hear the answer, so the model is asked to think as little as it can
    (`least_effort`), on every request of the step; what a repeat changes comes on top.

    `step` (K8a) gets the answer's text as it arrives, where the endpoint streams. Once some of it was
    shown, nothing re-sends the request (a retry, a protocol switch, a compaction or a raised output limit
    would show it twice): TextShown ends the turn instead. A cut answer is still continued.

    The stages (LOOP1 c4): prepare the step's messages, send, recover once from a refusal and send again, then the
    cut answer's recovery. The request and the relaxing of a refused schema are `_Call`'s, whose fields the
    recovery changes."""
    from server.orchestrator import model_call as mc

    call = _Call(a, system, convo, current_request, tools=tools, schemas=schemas, forced=forced, state=state,
                 status=status, drops=drops, conversation_id=conversation_id, step=step, after_trim=after_trim,
                 trimmed=trimmed)
    await _prepare(call)
    remaining = _remaining_seconds()
    least = getattr(a, "least_effort", lambda: None)() if spoken else None
    call.change, state.next_change = {**({"effort": least} if least else {}), **state.next_change}, {}
    if state.fits and (room := call.left("")) is not None and room < _output_cap(a):
        call.change.setdefault("max_tokens", max(room, MIN_CONTINUED))        # refused for its length earlier in this turn
    sent = output_fallback.track()
    relaxed = False
    try:
        resp = await _ask(call.request, state, remaining, step)
    except mc.ModelCallError as exc:
        from arslan.llm import model_windows
        from server.orchestrator import context_window
        before, retried = context_window.as_learned(a), exc.kind == "server"

        async def once_more():
            once = {"once": True} if call.guessed or retried else {}
            return await _ask(call.request, state, remaining, step, **once)
        try:
            relaxed = await _recover(call, exc)
            if relaxed is None:
                raise
            try:
                resp = await once_more()
            except mc.ModelCallError as again:
                # Refused again after one tool was left out: every MCP tool goes, for one last try. Too long (again, or
                # behind the first refusal): shortened, by half when it was already.
                if not (relaxed and await call.relax(again, last=True)) and not (
                        (again.kind == "context" or _may_be_too_long(call, again))
                        and await _shortened(call, again, again=call.shortened)):
                    raise
                resp = await once_more()
        except BaseException as last:
            if call.shortened:
                context_window.put_back(a, before)
            if call.halved and isinstance(last, mc.ModelCallError) and last.kind == "context":
                # Three requests, each half the last, all too long: the next turn starts lower, until a restart.
                context_window.refused(a, model_windows.SMALLEST_GUESSED)
            if call.guessed and isinstance(last, mc.ModelCallError) and last.status in _ODD_REFUSALS:
                context_window.half_refused.add(context_window._key(a))
            raise
        if call.stated:
            await context_window.keep(a)
    _note_basic_mode(call)
    provider = getattr(a, "_provider", None)
    streamed = call.native and bool(getattr(provider, "streams_tool_calls", lambda: False)())
    kind, state.next_kind = state.next_kind or "normal", ""
    await _note_request(convo, current_request, resp, kind, sent)

    async def note(reply):                      # a raised or continued request of this step
        await _note_request(convo, current_request, reply, "carried_on", sent)
    return await _recover_truncation(a, resp, call.request, state, remaining, step, streamed=streamed, note=note,
                                     left=call.left)


def _note_basic_mode(call: _Call) -> None:
    """v0.1.66: after an answered request, what the account refused on the way (param_heal's betas, the native request),
    remembered, and owed to the user as one note for the model (`basic_mode_owed`)."""
    from arslan.llm import param_heal
    a = call.a
    refused = param_heal.take_notice(_endpoint(a))
    if call.native:                                    # answered natively: an earlier strike was a stray one
        _NATIVE_STRIKES.pop(_endpoint(a), None)
    if call.native_refused:
        own = param_heal.Run() if param_heal.TURN.get() is None else None   # outside a turn, its own run
        second = param_heal.counts_as_second(_NATIVE_STRIKES.setdefault(_endpoint(a), []), own or param_heal.TURN.get())
        if own is not None:
            own.end()
        if second:                                     # learned, and the user is told
            _REFUSES_NATIVE.add(_endpoint(a))
            del _NATIVE_STRIKES[_endpoint(a)]
            refused.append("native")
    key = _note_key(a)
    new = [what for what in refused if (key, _told_as(what)) not in _TOLD_BASIC]
    if new:
        provider = str(getattr(a, "report_provider", None) or getattr(a, "provider_name", None) or "")
        _, owed = _UNTOLD.get(key, (provider, []))
        _UNTOLD[key] = (provider, owed + [what for what in new if what not in owed])


@dataclass(slots=True)
class _Call:
    """One `_model_call`'s request, and what its recovery changes in it (LOOP1 c4: the locals its closures shared)."""
    a: object
    system: str
    convo: list[dict]
    current_request: dict
    tools: object
    schemas: object
    forced: bool
    state: object
    status: str
    drops: _SchemaDrops | None
    conversation_id: str | None
    step: _StepStream | None
    after_trim: object = None               # what the turn already did (finished_actions.note), for the resend
    trimmed: bool = False                   # this turn's history was trimmed before this request
    native: bool = False
    native_refused: bool = False            # v0.1.66: a 403 on the native request, resent as the legacy one
    change: dict = field(default_factory=dict)   # what this step's requests change: the effort, or a raised limit
    status_record: dict | None = None
    messages: list[dict] = field(default_factory=list)
    shortened: bool = False                 # this step's request was shortened after a refusal,
    halved: bool = False                    # and shortened once more;
    stated: bool = False                    # to a window the refusal stated;
    guessed: bool = False                   # on a refusal that never said it was for the length

    def build_messages(self):
        convo, current_request = self.convo, self.current_request
        return convo if any(item is current_request for item in convo) else [current_request, *convo]

    def left(self, written: str) -> int | None:
        """Output tokens a continuation of `written` has left in the window (a tenth less: the count is an estimate); None
        where the window is only a guess, or the provider clears old results itself."""
        from arslan.context_budget import estimate_tokens
        from server.orchestrator import memory
        window, source, trims = memory._window_of(self.a)
        sent = _overhead(self.system, self.schemas) + _rendered_tokens(self.messages) + estimate_tokens(written)
        return None if trims or source == "local" else window * 9 // 10 - sent

    async def request(self, extra=None, max_tokens=None):
        from server.orchestrator import agent_status
        a, step = self.a, self.step
        base = (list(self.messages) if self.status_record is not None and self.native
                else agent_status.attach(self.messages, self.status))
        sent = base + list(extra or [])
        kwargs = {"max_tokens": max_tokens} if max_tokens else {}
        for key, value in self.change.items():
            kwargs.setdefault(key, value)
        if self.native:
            step_tools = self.schemas if self.forced else self.tools
            # tool_choice only with tools: leaving every MCP tool out (0.1.62 F3) can empty the list.
            if step is not None:
                kwargs["on_text"] = step.feed
            return await a.chat_trajectory(self.system, sent, tools=step_tools,
                                           tool_choice="none" if self.forced and step_tools else None, **kwargs)
        # One legacy entry point (_render_request) for every request of the step.
        rendered = (_render_request(self.convo, self.current_request, self.status)
                    + trajectory.to_legacy(list(extra or [])))
        return await a.chat(self.system, rendered[-1]["content"], history=rendered[:-1], tools=self.tools, **kwargs)

    async def relax(self, exc, *, last: bool = False) -> bool:
        """0.1.62 F3: an `input` refusal of a request carrying MCP tools that names one (or reads
        like a schema problem): leave it out (`last`, or none named: every MCP tool) and say so."""
        a, drops, state = self.a, self.drops, self.state
        sent = ((self.schemas if self.forced else self.tools) if self.native else self.tools) or []
        if (drops is None or exc.kind not in ("input", "protocol") or state.exhausted
                or not any(t["function"]["name"].startswith("mcp_") for t in sent)):
            return False
        text = exc.excerpt or ""        # the provider's own words; str(exc) also carries our recovery notes
        name = _refused_tool(a, sent, text)
        # 0.1.63 K1a: a refusal naming an MCP tool whose name holds a protocol word
        # (mcp_1__get_tool_result) classifies as "protocol"; it is still that tool's schema.
        if exc.kind == "protocol" and name is None:
            return False
        if name is None and not _SCHEMA_WORDS.search(text):
            return False
        if name is not None:            # remembered even when this is the last try and every tool goes
            params = next(t["function"].get("parameters") for t in sent if t["function"]["name"] == name)
            drops.names.add(name)
            _BAD_TOOLS.add((drops.model, name, _schema_hash(params)))
        if name is None or last:
            drops.every, left_out = True, "all"
        else:
            left_out = name
        drops.changed = True
        self.tools, self.schemas = drops.keep_schemas(self.tools), drops.keep_schemas(self.schemas)
        what = "every MCP tool" if left_out == "all" else f"the MCP tool {left_out}"
        state.note(f"left out {what} (the provider refused its parameter schema)")
        shown = "every MCP tool" if left_out == "all" else f"the MCP tool {tool_names.wire(left_out)}"  # NAME1
        self.status = (f"{self.status}\n\n" if self.status else "") + (
            f"Note: {shown} is not available in this turn: the model provider refused its parameter "
            "schema. Use the other tools, or tell the user that capability cannot be used right now.")
        if self.status_record is not None:
            self.status_record["content"] = self.status       # not accepted by the provider yet: still editable
        elif self.native and getattr(getattr(a, "_provider", None), "APPENDS_STATUS", False):
            self.status_record = trajectory.status(self.status)
            self.convo.append(self.status_record)
            self.messages = self.build_messages()
        provider = getattr(a, "_provider", None)
        reported = getattr(a, "report_provider", None) or getattr(provider, "provider_name", type(provider).__name__)
        try:
            from server.services import recap_service
            await recap_service.log_event(
                self.conversation_id, "mcp_schema_relaxed", {"tool_key": left_out, "provider": str(reported)},
                f"left out {what}: the provider refused its parameter schema")
        except Exception:  # noqa: BLE001 — observability is never fatal
            pass
        return True


async def _prepare(call: _Call) -> None:
    """The first stage: screenshots read as text for a model known not to take them, the native protocol where the
    history validates, and the step's status as its own block where the provider keeps it there."""
    a, convo, state = call.a, call.convo, call.state
    had_evidence = _rules_in(call.status) or any(              # before the native decision (#1115 review round 5)
        isinstance(m, dict) and m.get("_status") and _rules_in(m.get("content")) for m in convo)
    if trajectory.image_count(convo) and _takes_no_pictures(a):
        # Listed: it would answer without the picture and no error would say so. Marked as a refusal marks it, with no
        # failed request first.
        if not state.images_read_locally:
            state.images_read_locally = True
            if _content_pictures(convo):
                from server.services import pasted_images
                pasted_images.note_refused(call.conversation_id, pasted_images.model_key(a), True)
            state.note("read screenshots as text (this model cannot take images)")
        await _images_to_text(convo)
    elif trajectory.image_count(convo) and _model_key(a) in _REFUSES_IMAGES:
        await _images_to_text(convo)          # known not to take images: read them first
    elif trajectory.image_count(convo) and state.images_read_locally:
        # #1135 review round 2 (N1): images were refused earlier in this turn (in words vision_errors doesn't know,
        # so the model isn't remembered): every later image this turn is read as text before it is sent.
        await _images_to_text(convo, why="the request with it was refused")
    call.messages = call.build_messages()
    call.native = False
    use_native = getattr(a, "native_trajectory", None)
    if not state.legacy and _endpoint(a) in _REFUSES_NATIVE:
        state.legacy, state.reason = True, "the provider's account refused the native request"
    if not state.legacy and callable(use_native) and use_native():
        try:
            trajectory.validate(call.messages)
            call.native = True
        except trajectory.TrajectoryError as exc:
            # Never send a malformed native history; the legacy rendering of the
            # same trajectory is always well-formed. Sticky for this turn.
            state.legacy, state.reason = True, f"invalid trajectory: {exc}"
            logger.warning("native tool protocol degraded to legacy: %s", exc)
    if not call.native:
        # tool_loop._add_evidence decided while the turn was native and a kept status block held the rules; the legacy
        # rendering skips kept blocks, so this step's status carries them (an endpoint another run just had refused,
        # or a history that no longer validates).
        _keep_evidence(call, had_evidence)
        await _keep_list(call)
    # 0.1.63 K1: a provider that must never see history edited (Claude's preserved thinking; Gemini
    # too) keeps each step's status in the trajectory, as its own block after the step's results,
    # instead of having it glued onto the last message for one request and gone the next.
    call.status_record = None
    if call.native and call.status and getattr(getattr(a, "_provider", None), "APPENDS_STATUS", False):
        call.status_record = trajectory.status(call.status)
        convo.append(call.status_record)
        call.messages = call.build_messages()


async def _recover(call: _Call, exc) -> bool | None:
    """The recovery a refused request gets before it goes once more, in today's order: refused images are read as text,
    an MCP tool's refused schema is left out, a protocol rejection switches to the legacy rendering, a context overflow
    is trimmed (`_shortened`). Whether a tool was left out, or None where none applies (the caller raises the refusal)."""
    from server.services import ocr_fallback
    a, convo, state = call.a, call.convo, call.state
    relaxed = False
    had_evidence = _carries_evidence(call)
    # First: an image refusal can also look like a protocol rejection; switching protocols
    # would send the same screenshots again and fail the same way.
    if (trajectory.image_count(convo) and not state.images_read_locally
            and ocr_fallback.model_refused_the_image(f"{exc.excerpt} {exc}")):
        # §4.4: the model refused the screenshots as images (vision_errors' narrow match, never
        # a rate limit or a bad key). Read them locally, remember this model, ask once more.
        state.images_read_locally = True
        _REFUSES_IMAGES.add(_model_key(a))
        if _content_pictures(convo):        # D4: this conversation sends this model the text, not the pictures
            from server.services import pasted_images
            pasted_images.note_refused(call.conversation_id, pasted_images.model_key(a), True)
        await _images_to_text(convo)
        call.messages = call.build_messages()
        state.note("read screenshots as text (this model cannot take images)")
    elif await call.relax(exc):
        relaxed = True
    elif (trajectory.image_count(convo) and not state.images_read_locally and exc.status is not None
          and exc.kind != "context" and 400 <= exc.status < 500 and exc.status not in (401, 403, 429) and _NAMES_IMAGE.search(f"{exc.excerpt}")):
        # After the MCP-schema relax: a refused tool schema whose tool name holds "image" is that tool's, never
        # a reason to drop the turn's pictures (#1135 review round 2). Never a context overflow: compaction takes that
        # (#1135 max review).
        # #1135 review M2: a 4xx about the image in words vision_errors doesn't know ("No endpoints found that support
        # image input", "image input is not supported", an over-size image). This turn's images are read as text once
        # instead of losing the turn; the model is not remembered, because it may well see (an over-size image).
        state.images_read_locally = True
        # D4: pictures of earlier turns sent again are taken out (their lines stay, naming each one), and not sent to
        # this model in this conversation again (`pasted_images.refused`): an over-size picture, or one this endpoint
        # won't take, would otherwise fail every later turn's first request.
        from server.services import pasted_images
        if _drop_resent(convo):
            pasted_images.note_refused(call.conversation_id, pasted_images.model_key(a), True)
        if trajectory.image_count(convo):
            await _images_to_text(convo, why="the request with it was refused")
        call.messages = call.build_messages()
        state.note("read images as text (the request with them was refused)")
    elif (exc.kind == "auth" and exc.status == 403 and _FORBIDDEN.search(f"{exc.excerpt} {exc}") and call.native
          and not _in_stream(exc) and not state.exhausted):
        # Never an error a stream sent after it started (#1120 audit: its message text can hold the same words): the
        # request was accepted, and a resend could repeat what was shown.
        # v0.1.66: refused natively even without its betas (param_heal's resend): once more, as the legacy request.
        # Remembered only once that is answered (`_model_call`); refused too, it stays the auth failure it was.
        call.native, call.native_refused = False, True
        state.legacy, state.reason = True, f"account refused the native request: {exc.excerpt[:200]}"
        state.note("switched to the legacy tool protocol (403 on the native request)")
        logger.warning("native request refused (403), sending the legacy one: %s", exc.excerpt[:200])
        _keep_evidence(call, had_evidence)       # #1115 audit round 4: the legacy resend skips the kept status
        await _keep_list(call)
    elif exc.kind == "protocol" and call.native and not state.exhausted:
        call.native = False
        state.legacy, state.reason = True, f"endpoint rejected native history: {exc.excerpt[:200]}"
        state.note("switched to the legacy tool protocol")
        logger.warning("native tool protocol degraded to legacy: %s", exc.excerpt[:200])
        _keep_evidence(call, had_evidence)
        await _keep_list(call)
    elif (exc.kind == "context" or _may_be_too_long(call, exc)) and await _shortened(call, exc):
        pass
    else:
        return None
    return relaxed


def _overhead(system, schemas) -> int:
    """Estimated tokens of a request besides its messages: the system text and the tools."""
    from arslan.context_budget import estimate_tokens
    return estimate_tokens(system or "") + (estimate_tokens(json.dumps(schemas, ensure_ascii=False)) if schemas else 0)


def _output_cap(a) -> int:
    """What a request to this model reserves for its answer."""
    cap = getattr(getattr(a, "_provider", None), "max_tokens", None)
    return output_fallback.opens_at(_endpoint(a), cap) if isinstance(cap, int) else 0


def _room(a, window: int) -> int:
    """Input tokens a request may reach in this window: where a turn is trimmed (model_windows.in_turn_trigger), and with
    the answer's limit beside it, since many providers refuse a request whose input and output limit together pass it (a
    tenth less than what is left: the count is an estimate)."""
    from arslan.llm import model_windows
    return min(model_windows.in_turn_trigger(window), max(window // 2, (window - _output_cap(a)) * 9 // 10))


#: The statuses of a refusal that may be the length in words nobody listed (`_may_be_too_long`). A 500 may be one too, but
#: it may as well be an outage, so nothing is learned from it unless it states the window.
_ODD_REFUSALS = (400, 413, 422)


def _may_be_too_long(call: _Call, exc) -> bool:
    """A refusal that doesn't say what it is for, of a long request to a model whose window nobody states (the default):
    it may be the length in words `llm_errors.CONTEXT` doesn't know, and then every later turn would be refused too. So
    it is sent once more at half its size, once a turn; if that is not answered, the refusal stands, and where the half was
    refused as well (its prompt and tools stay whole), the next turn's goes at SMALLEST_GUESSED. A 500 that says it is for
    the length is taken at its word, whatever the model."""
    from arslan.llm import model_windows
    from server.orchestrator import llm_errors, memory
    if call.state.context_retry_used or exc.kind not in ("input", "server") or exc.status not in (*_ODD_REFUSALS, 500):
        return False
    said = llm_errors.refusal(exc)
    if (names := llm_errors.classify(said)) == "context":
        return True
    if (memory._window_of(call.a)[1] != "default"
            or _overhead(call.system, call.schemas) + _rendered_tokens(call.messages) <= model_windows.SMALLEST_GUESSED):
        return False
    call.guessed = llm_errors.OTHER_FIELD not in said and names is None
    return call.guessed


async def _shortened(call: _Call, exc, *, again: bool = False) -> bool:
    """The provider refused the request for its length: the turn's oldest steps go until it fits the window the refusal
    states, or half of them where it states none, or refused that too (`again`). The rest of the turn keeps to that size
    (`fits`), and the endpoint to the window it showed (`context_window.refused`). What the window it states leaves for the
    answer is all that is asked for. False: nothing is left to take out, and no shorter answer fits, so the refusal stands."""
    from arslan.llm import model_windows
    from server.orchestrator import context_window, llm_errors, memory
    a, convo, state, opened = call.a, call.convo, call.state, _output_cap(call.a)
    if state.exhausted:
        return False
    had_evidence = _carries_evidence(call)
    overhead, tokens, size = _overhead(call.system, call.schemas), _rendered_tokens(call.messages), _rendered_size(convo)
    window, source, trims = memory._window_of(a)
    # A server of the user's own is believed to have the small window whatever it says, so its number would cut too much.
    limit, asked = (model_windows.stated_limit(llm_errors.refusal(exc)) if source != "local" else None) or (0, 0)
    holds, limit = limit, min(limit, window)               # `window` may be an earlier guess
    sent = overhead + tokens
    asked = asked if asked < 8 * sent else 0               # not a count of this request
    if limit and _output_cap(a) * 2 > limit:
        output_fallback.refuse(_endpoint(a))           # the answer's limit alone takes most of it: a smaller one from here on
    if limit and not again:
        fits = sent * _room(a, limit) // max(asked or sent, limit)       # by what the provider counted, not our estimate
    else:
        fits = overhead + tokens // 2
        if context_window._key(a) in context_window.half_refused:
            fits = min(fits, model_windows.SMALLEST_GUESSED)
    keep = size * max(0, fits - overhead) // max(1, tokens)
    kept, shorter = bounded_history(convo, max_chars=max(8_000, keep), size_of=_rendered_size)
    if not shorter and (again or state.context_retry_used):
        return False
    convo[:] = kept
    call.messages = call.build_messages()
    if limit and not trims:
        # By the provider's count, of the input alone or with the answer's limit, whichever is nearer our estimate; without
        # one, by our estimate and a tenth of the window more.
        counted = min(asked, asked - opened, key=lambda count: abs(count - sent)) if asked else sent + holds // 10
        room = holds * 99 // 100 - counted * (overhead + _rendered_tokens(call.messages)) // sent
        if room < MIN_CONTINUED or (not shorter and 0 < opened <= room):     # or it would be the same request again
            return False
        if room < _output_cap(a):
            call.change = {**call.change, "max_tokens": room}
    state.context_retry_used, state.fits = True, min(state.fits or fits, fits)
    call.shortened, call.halved = True, again
    if limit or (shorter and exc.status != 500):
        learned = limit or max(model_windows.SMALLEST_GUESSED, int(fits / model_windows.IN_TURN_FRACTION))
        # What was guessed before is not kept with a number that teaches nothing; one stated twice is.
        call.stated = (context_window.refused(a, learned) or call.stated) and bool(limit)
    _keep_evidence(call, had_evidence)
    call.trimmed = True
    await _keep_list(call)
    state.note("compacted context")
    if _SENT_IS_FINAL.get():
        # K1b: the one edit of sent history this path allows; thinking blocks after it drop.
        from arslan.execution_budget import current
        if (budget := current()) is not None:
            budget.note_context("compacted", reason="context_overflow", count=1)
    return True


def _carries_evidence(call: _Call) -> bool:
    """Whether the request as it will go carries the evidence rules (answer_rules.EVIDENCE_RULES): natively with the
    status kept in the trajectory, in a status block (`_status`, as tool_loop._evidence_kept reads it;
    a tool result quoting the rules is data and never counts, #1115 audit round 4); otherwise in this step's status,
    which the request attaches (the legacy rendering skips the kept status blocks)."""
    if call.native and call.status_record is not None:
        return any(isinstance(m, dict) and m.get("_status") and _rules_in(m.get("content")) for m in call.convo or [])
    return _rules_in(call.status)


def _rules_in(text) -> bool:
    """The whole evidence rules, never a head of them: a status block also holds model-written text (an update_plan
    item, a saved file's name), which can start like them (#1115 review round 5)."""
    from server.orchestrator.answer_rules import EVIDENCE_RULES
    return EVIDENCE_RULES in str(text or "")


def _keep_evidence(call: _Call, had: bool) -> None:
    """#1115 round 2: the retry after a protocol switch, a compaction or a native 403 (round 4), and a step `_prepare`
    sends as legacy (round 5), keep the evidence rules the request carried. Kept in an earlier step's status block,
    they are gone once the legacy rendering skips those blocks or the compaction drops them; they go back into this
    step's status, which is not accepted by the provider yet (as relax() edits it)."""
    if not had or _carries_evidence(call):
        return
    from server.orchestrator.answer_rules import EVIDENCE_RULES
    _add_to_status(call, EVIDENCE_RULES)


async def _keep_list(call: _Call) -> None:
    """Once the history was trimmed, what the turn already did (finished_actions.note) goes into this step's status
    wherever `_keep_evidence` puts the rules back, and for the same reason: the block that held it isn't sent."""
    if call.trimmed and call.after_trim is not None and (done := await call.after_trim()) and done not in call.status:
        _add_to_status(call, done)


def _add_to_status(call: _Call, text: str) -> None:
    """`text` joins this step's status, which the provider hasn't accepted yet (as relax() edits it)."""
    call.status = (f"{call.status}\n\n" if call.status else "") + text
    if call.status_record is not None:
        call.status_record["content"] = call.status
    call.messages = call.build_messages()


async def _ask(make, state, remaining, step, **how):
    """One request of the step, with its retries. Whatever ends it once a part of the answer was shown, of this request or
    of the one it continues: TextShown, so the turn ends with that text, and it is saved."""
    from server.orchestrator import model_call as mc
    try:
        return await mc.call_with_recovery(_once_shown(make, step), state, remaining_s=remaining, **how)
    except mc.ModelCallError as exc:
        if step is not None and step.released:
            raise TextShown(exc.excerpt) from exc
        raise


def _once_shown(make, step: "_StepStream | None"):
    """K8a: `make` for call_with_recovery, whose retries resend the whole request. A retry goes out only
    while nothing of the failed attempt was shown; otherwise TextShown (never classified, never retried)."""
    tries = 0

    async def attempt():
        nonlocal tries
        tries += 1
        if tries > 1 and step is not None and not step.retry_ok():
            raise TextShown("the model stopped after part of the answer was shown")
        return await make()
    return attempt


def _remaining_seconds():
    from arslan.execution_budget import current
    budget = current()
    return budget.remaining_seconds if budget is not None else None


def _output_clamped() -> bool:
    from arslan.execution_budget import current
    budget = current()
    return bool(budget is not None and budget.last_output_clamped)


def _replaced(resp, **fields):
    if hasattr(resp, "model_copy"):
        return resp.model_copy(update=fields)
    import copy
    clone = copy.copy(resp)
    for key, value in fields.items():
        setattr(clone, key, value)
    return clone


async def _note_request(convo, current_request, resp, kind: str, sent: dict) -> None:
    """The turn's receipt learns of this request: the messages before the turn's own request it carried, its finish
    reason, its kind, the output limit and the pictures really sent (`output_fallback.track`), and how many pictures
    went as text instead."""
    from server.services import personal_context
    at = next((i for i, m in enumerate(convo) if m is current_request), None)
    messages = convo if at is not None else [current_request, *convo]
    await personal_context.note_request(history=at or 0, finish=getattr(resp, "finish_reason", None), kind=kind,
                                        output_limit=sent.get("limit"), effort=sent.get("effort"),
                                        images=sent.get("images"), pictures_read=trajectory.pictures_read(messages))


def repeat_change(a, state) -> dict | None:
    """What the repeat of a request that was cut with no text and no call changes, so it does not just cut at the same
    place again (the thinking used the whole limit): the limit raised, where it was sent below what the endpoint takes;
    else this one request at low effort (`lowers_effort`: Claude 5 and later, `output_config.effort`; the model's
    default stays for every other request). None: neither is possible, and asking again would only repeat the cut.
    A cut made by the work budget is not a cause to change."""
    if _output_clamped():
        return None
    provider = getattr(a, "_provider", None)
    top = max([v for v in (getattr(provider, "output_ceiling", None), getattr(provider, "streamed_max_tokens", None))
               if isinstance(v, int)] or [0])
    sent = (output_fallback._sent.get() or {}).get("limit")        # the latest request of this turn, as it went out
    if isinstance(sent, int) and output_fallback.REFUSED_CAP_FALLBACK < sent < top:
        return {"max_tokens": top}
    if not state.effort_lowered and getattr(a, "lowers_effort", lambda: False)():
        return {"effort": "low"}
    return None


#: The fewest output tokens worth a request that continues a cut answer.
MIN_CONTINUED = 1_024


async def _recover_truncation(a, resp, request, state, remaining, step=None, *, streamed=False, note=None,
                              left=lambda written: None):
    """finish_reason == "length": raise to the endpoint's ceiling once, then
    continue a cut answer. A cut caused by the work budget is not raised (that
    would spin: raise -> clamp -> cut). Per-turn caps live on `state`. Once the
    answer was shown as it was written (K8a), only continuing it is allowed.
    `streamed`: the request went through `chat_trajectory` to an endpoint that streams, so it opened at
    the provider's `streamed_max_tokens` where it has one (Claude on Anthropic's host), past any raise.
    `left` (`_Call.left`): a continuation asks for no more than the window still holds beside what was written, and none
    is asked for where that is less than MIN_CONTINUED."""
    if getattr(resp, "finish_reason", None) != "length" or _output_clamped():
        return resp
    provider = getattr(a, "_provider", None)
    ceiling, current_max = getattr(provider, "output_ceiling", None), getattr(provider, "max_tokens", None)
    if streamed:
        current_max = getattr(provider, "streamed_max_tokens", current_max)
    raise_to = ceiling if isinstance(ceiling, int) and isinstance(current_max, int) and ceiling > current_max else None
    if (raise_to and state.output_raises < 2 and not state.exhausted and not (step is not None and step.released)
            and ((room := left("")) is None or room >= raise_to)):
        state.output_raises += 1
        state.note(f"raised output limit to {raise_to}")
        resp = await _ask(lambda: request(max_tokens=raise_to), state, remaining, step)
        if note is not None:
            await note(resp)
        if getattr(resp, "finish_reason", None) != "length" or _output_clamped():
            return resp
    text = resp.content or ""
    if getattr(resp, "tool_calls", None) or not text.strip():
        return resp     # cut tool call (never executed) or reasoning-only cut: caller handles
    last = resp
    while state.continuations < 2 and not state.exhausted:
        room, limit = left(text), raise_to or current_max
        if room is not None and room < MIN_CONTINUED:
            break
        limit = room if room is not None and isinstance(limit, int) and room < limit else raise_to
        state.continuations += 1
        state.note("continued a cut-off answer")
        # Reasoning belongs to one reply's own text; joined text has none.
        extra = [trajectory.assistant(text, continuation=getattr(last, "continuation", None)
                                      if last is resp else None),
                 {"role": "user", "content": CONTINUE_PROMPT}]
        last = await _ask(lambda: request(extra=extra, max_tokens=limit), state, remaining, step)
        if note is not None:
            await note(last)
        text += last.content or ""
        if getattr(last, "finish_reason", None) != "length" or getattr(last, "tool_calls", None) \
                or _output_clamped():
            break
    # The joined text is no single reply's output: no continuation state.
    # A continuation that holds a call (dropped here, never run) is a cut one: the answer is not finished.
    ended = "length" if getattr(last, "tool_calls", None) else getattr(last, "finish_reason", None)
    return _replaced(resp, content=text, finish_reason=ended,
                     tool_calls=[], continuation=None)


def _context_parts(system: str, schemas: list[dict] | None, convo: list[dict], current_request: dict,
                   status: str) -> dict[str, int]:
    """0.1.63 K4b: what the request about to be sent is made of, estimated with the one estimator, for
    the composer's ring breakdown (its total stays the provider's last_input): the system text, the
    tools, the turn's reference block (memory and context), earlier turns, and this turn (the user's
    words, tool calls and results, kept and current status blocks)."""
    from arslan.context_budget import IMAGE_TOKEN_GUESS, estimate_tokens

    def size(messages: list[dict]) -> int:
        rendered = json.dumps(trajectory.to_legacy(messages, images=False), ensure_ascii=False, default=str)
        kept = "".join(m.get("content") or "" for m in messages if m.get("_status"))
        return (estimate_tokens(rendered) + estimate_tokens(kept)
                + IMAGE_TOKEN_GUESS * trajectory.image_count(messages))
    at = next((i for i, m in enumerate(convo) if m is current_request), None)
    history, after = (convo[:at], convo[at + 1:]) if at is not None else ([], convo)
    content = current_request.get("content")
    words = estimate_tokens(turn_context.users_words(content))
    return {"system": estimate_tokens(system),
            "tools": estimate_tokens(json.dumps(schemas, ensure_ascii=False)) if schemas else 0,
            "context": max(0, estimate_tokens(content) - words),
            "history": size(history),
            "turn": words + size(after) + estimate_tokens(status)}


def _rendered_tokens(messages: list[dict]) -> int:
    """T1: `_rendered_size` in estimated tokens (context_budget.estimate_tokens), for the in-turn bound by the window."""
    from arslan.context_budget import IMAGE_TOKEN_GUESS, estimate_tokens
    kept = sum(estimate_tokens(m.get("content") or "") for m in messages if m.get("_status"))
    return (estimate_tokens(json.dumps(trajectory.to_legacy(messages, images=False), ensure_ascii=False, default=str))
            + IMAGE_TOKEN_GUESS * trajectory.image_count(messages) + kept)


def _rendered_size(messages: list[dict]) -> int:
    """Context size of what is actually sent, not of local bookkeeping. Kept status blocks
    (trajectory.status, K1) are sent natively though the legacy rendering leaves them out."""
    kept = sum(len(m.get("content") or "") for m in messages if m.get("_status"))
    return (len(json.dumps(trajectory.to_legacy(messages, images=False), ensure_ascii=False, default=str))
            + trajectory.IMAGE_SIZE_CHARS * trajectory.image_count(messages) + kept)
