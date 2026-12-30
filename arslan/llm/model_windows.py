"""Models' context windows and where a turn's context is trimmed, by window (T1, 2026-12-12).

A cloud model's window is the one published for its id (`published`, from the file scripts/refresh_published_windows.py
writes at each release), else its family's (`FAMILIES`), and smaller where the provider refused more (`learn`).

The family table moved here from server.orchestrator.context_window (which still sizes the history budget by it), so
the Anthropic provider can size its context editing by the same windows: arslan never imports server.

T1 (the user's decision, 2026-12-12): tool results are kept the way Claude Code keeps them. Within a turn nothing is
cleared or trimmed until the request nears the model's window; then a lot goes at once, so the prompt cache is
rewritten once per chunk, not on every step. Claude does it through the API's context editing (anthropic_provider),
every other provider through the tool loop's local trimming (tool_loop._fit_history). Both follow the same numbers,
but for the Claude models with a 1M window at a flat price (`clear_trigger`).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import socket
import sys
import time
from collections.abc import Mapping
from ipaddress import ip_address
from urllib.parse import urlsplit

from arslan.llm.locality import loopback_endpoint
from arslan.llm.presets import PRESETS
from arslan.llm.published_windows import PUBLISHED

logger = logging.getLogger(__name__)

# For a model that `published` doesn't have: one from after the file, or one its provider no longer lists. Substrings of
# the lower-cased model id; the longest match wins. Only windows the vendors publish. No row for a model that runs on
# the user's own machine: such an endpoint has one window whatever the id (server context_window.LOCAL_WINDOW).
FAMILIES: dict[str, int] = {
    "deepseek": 128_000,      # DeepSeek API: 128K
    "claude": 200_000,        # Anthropic: any Claude not listed below (4.5 and earlier, or an id from after this table)
    # 1M each: platform.claude.com/docs/en/models/overview, "All models", read 2026-12-21. A key covers the line's
    # later minor versions too ("claude-opus-5" is also claude-opus-5-5).
    "claude-fable-5": 1_000_000,
    "claude-mythos-5": 1_000_000,
    "claude-opus-5": 1_000_000,
    "claude-opus-4-8": 1_000_000,
    "claude-opus-4-7": 1_000_000,
    "claude-opus-4-6": 1_000_000,
    "claude-sonnet-5": 1_000_000,
    "claude-sonnet-4-6": 1_000_000,
    "claude-haiku-5-5": 1_000_000,
    "gpt-4o": 128_000,        # OpenAI: 128K
    "gpt-4.1": 1_047_576,     # OpenAI: 1,047,576
    "gpt-5": 400_000,         # OpenAI: 400K
    "gemini": 1_048_576,      # Google: 1,048,576 (1.5 and later)
}

#: What the provider assumes for a Claude id the table can't place.
CLAUDE_WINDOW = 200_000

#: A turn's input is trimmed only past this share of the window (Claude Code compacts near the limit too) ...
IN_TURN_FRACTION = 0.8
#: ... and never past this many input tokens, whatever the window. Stricter than mainstream on purpose, for a named
#: risk: past 200k input tokens some providers bill the whole request at a higher long-context rate (Gemini Pro,
#: 2x), and on a 1M window every step of a long task would resend up to 800k tokens. 160k is where a 200k window
#: trims, so every provider trims at the same size, but for `FLAT_CLAUDE_TRIGGER`.
IN_TURN_CAP = 160_000
#: W3 (the design session, 2026-12-21): where Anthropic's API clears old tool results for a Claude model with a 1M
#: window at a flat price. Clearing is for the answer's quality and the window's limit, not for money: in the run
#: measured for this (Fable 5.2, 32 requests) it cleared 48k tokens at the 160k trigger. At that model's prices each
#: later request then saves about a cent, and rewriting the cache after the cleared results costs about a dollar,
#: so it pays back only after a hundred requests. 400k is the working window the same model was seen to have in
#: Claude Code, not a documented number, and how well a model answers from a context that long isn't measured here:
#: set it again from data once W4's evaluations run.
FLAT_CLAUDE_TRIGGER = 400_000
#: How much goes at once when it trims: a quarter of the trigger (40k of 160k, the user's K3b clear_at_least). A
#: clearing rewrites the prompt cache from the first cleared result on, so clearing little and often would pay that
#: rewrite on every step (K3b's reasoning, still true): clear rarely and a lot.
CLEAR_SHARE = 0.25
#: The newest tool uses Claude's context editing always keeps. Was 6 (K3b), which cleared results the model was
#: still using in run 705 (it fetched the same 8 pages again). 10 newest at up to 8k tokens each (32k characters of
#: English, the result cap) still leave room in a 200k window.
KEEP_TOOL_USES = 10


def family_window(model: str | None) -> int | None:
    """The table's window for a model id (case and provider prefixes ignored), None when no family matches."""
    name = (model or "").lower()
    matches = [family for family in FAMILIES if family in name]
    return FAMILIES[max(matches, key=len)] if matches else None


#: Each provider of Settings and its own address. The two with a client of their own have none in presets.py: theirs is the
#: client's DEFAULT_BASE_URL.
_ADDRESSES = {**{name: preset["base_url"] for name, preset in PRESETS.items()},
              "anthropic": "https://api.anthropic.com/v1",
              "gemini": "https://generativelanguage.googleapis.com/v1beta"}
_VENDORS = {urlsplit(address).hostname: name for name, address in _ADDRESSES.items()}


#: Names no public DNS answers for, or that lead to the user's own machines: a router's (.lan, .home, .localdomain,
#: .fritz.box), Bonjour's, Tailscale's.
_OWN_NAMES = (".localhost", ".local", ".lan", ".internal", ".home.arpa", ".home", ".localdomain", ".fritz.box", ".ts.net")


def own_server(host: str) -> bool:
    """Whether a host is this machine or on the user's own network: an address that is not on the internet (LAN,
    Tailscale; also in a short spelling, 127.1), a name without a dot or under one of `_OWN_NAMES`."""
    host = host.removesuffix(".")
    try:
        return not ip_address(host).is_global
    except ValueError:
        pass
    try:
        return not ip_address(socket.inet_aton(host)).is_global
    except (OSError, ValueError):
        return "." not in host or host.endswith(_OWN_NAMES)


_PUBLIC_NAME = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")


def _stand_ins(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """ARSLAN_ENDPOINT_STANDS_FOR as {"host:port": the address it stands for}: comma-separated `host:port=upstream host`
    entries, such as `127.0.0.1:8902=api.deepseek.com`. One direction only: an address on this Mac stands for one in the
    cloud. Any other entry is left out, with a line in the log. The desktop app never takes it from its environment."""
    if env is None and getattr(sys, "frozen", False):
        return {}
    found: dict[str, str] = {}
    entries = (os.environ if env is None else env).get("ARSLAN_ENDPOINT_STANDS_FOR", "").lower().split(",")
    for number, entry in enumerate(entries, 1):
        here, _, there = (part.strip() for part in entry.partition("="))
        address = _address(f"http://{here}")
        if address and address == here and loopback_endpoint(f"http://{here}") and (
                _PUBLIC_NAME.fullmatch(there) and not own_server(there)):
            found[here] = _ADDRESSES.get(_VENDORS.get(there, ""), f"https://{there}")
        elif entry.strip():
            logger.warning("ARSLAN_ENDPOINT_STANDS_FOR: entry %d ignored; it is not <loopback host>:<port>=<cloud host>", number)
    return found


def _address(base_url: str) -> str:
    """host:port of an address that names its port, "" otherwise."""
    try:
        parts = urlsplit(base_url)
        return f"{parts.hostname}:{parts.port}" if parts.hostname and parts.port else ""
    except ValueError:
        return ""


# For the bench only: it runs Arslan behind a metering proxy on this Mac (scripts/kernel_bench/meter.py) and must measure
# what a user of the provider's own address gets. Env only, never a setting; read once at startup; an exact host:port.
# Goes once the models' calibration no longer runs through that proxy.
_STAND_INS = _stand_ins()


def stands_for(base_url: str) -> str:
    """The address an endpoint's identity goes by: whose models it serves, their windows, what was learned about it, and what
    only that provider's own address is sent (OpenAIProvider, output_budget). The address itself, but for a bench proxy listed in ARSLAN_ENDPOINT_STANDS_FOR. Where requests go never changes, nor does
    what may be sent there (arslan.llm.locality)."""
    return _STAND_INS.get(_address(base_url), base_url) if _STAND_INS else base_url
#: What OpenRouter adds to an id to route it, on the same model ("Model variants" in its docs). Not `:free`, `:batch` and
#: the like: those are entries of their own, and a free one can have a smaller window.
_ROUTED = re.compile(r":(?:nitro|floor|exacto|online)$")
_DATED = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$")


def published(model: str | None, *, provider: str | None, base_url: str = "") -> int | None:
    """The window published for this exact id (case ignored), None when no list has it.

    The provider's own list first: by the address where there is one (a relay can sit behind any provider's name), else
    by the name in Settings. Then, for an id only others list (a relay's, or one its vendor stopped listing), the
    smallest any of them gives. An id with a full date or a routing suffix that is not listed itself is looked up without
    it. Never by a part of the id: `FAMILIES` does that, and comes after."""
    vendor = _VENDORS.get(_host(stands_for(base_url))) if base_url else (provider or "").casefold()
    if not base_url and vendor not in PUBLISHED:
        return None
    name = (model or "").lower()
    for spelling in dict.fromkeys((name, _ROUTED.sub("", name), _DATED.sub("", _ROUTED.sub("", name)))):
        if (own := PUBLISHED.get(vendor, {}).get(spelling)) is not None:
            return own
        if others := [ids[spelling] for ids in PUBLISHED.values() if spelling in ids]:
            return min(others)
    return None


def _host(base_url: str) -> str | None:
    try:
        return urlsplit(base_url).hostname
    except ValueError:
        return None


def cloud_window(model: str | None, *, provider: str | None, base_url: str = "") -> int | None:
    """A cloud model's window: published for the id, else its family's; None when neither places it."""
    return published(model, provider=provider, base_url=base_url) or family_window(model)


# ── a window that a provider's refusal showed to be smaller ────────────────────────────────────────────────────────
#: No refusal, whatever it says, makes a window smaller than this; a smaller number in one is not read as a window.
SMALLEST_LEARNED = 8_192
#: Nor, where the refusal states no window, smaller than this: half of what was refused is a guess, and it is kept.
SMALLEST_GUESSED = 32_000
#: How long a learned window holds, in seconds: a provider may have raised it, or one of a router's endpoints was small.
LEARNED_LASTS = 30 * 86_400
#: Endpoint and model (`endpoint_key`) -> (the window to use, the one believed when it was learned, until when it holds).
#: One the provider stated is also kept in the settings table (server context_window.keep, load) and outlives a restart.
_learned: dict[str, tuple[int, int, int]] = {}


def endpoint_key(base_url: str, model: str | None) -> str:
    """An address and a model on it, as one short name that gives neither away. Without the key: another key of the same
    account, or a new one, meets the same window."""
    base_url = stands_for(base_url)
    return hashlib.sha256(f"{(base_url or '').rstrip('/').lower()}\n{(model or '').lower()}".encode()).hexdigest()[:16]


def learned(key: str, believed: int) -> int | None:
    """The smaller window kept for this endpoint, while it lasts and the one it corrected is still what is believed: a
    release that brings another number for the model starts from that number again."""
    window, corrected, until = _learned.get(key, (0, 0, 0))
    return window if corrected == believed and time.time() < until else None


def learn(key: str, window: int, believed: int, until: int | None = None) -> int | None:
    """Keep a smaller window for this endpoint; the one kept, None when it isn't smaller than what is used now."""
    window = max(SMALLEST_LEARNED, window)
    if window >= (learned(key, believed) or believed):
        return None
    _learned[key] = (window, believed, int(time.time()) + LEARNED_LASTS if until is None else until)
    return window


#: A count of tokens; not one the text ends in, which may be cut. Of one written another way (128k, 1M, 1 048 576,
#: 1.048.576) it is the first part, under a thousand: `stated_limit` takes that for no count.
_NUMBER = r"(\d[\d,_]*)(?![\d,_]|$)"
#: The window as a provider states it when it refuses a request for its length. In the documentation of Alibaba Cloud
#: ("Range of input length should be [1, xxx]"; "must be smaller than max_model_seq_len_, <input token count> vs <model
#: length limit>"); as the other APIs answer: OpenAI, DeepSeek, OpenRouter, Together and Groq ("maximum context length
#: is N"), Mistral ("too large for model with N maximum context length"), Moonshot ("exceeded model token limit: N
#: (requested: M)"), Anthropic ("M tokens > N maximum"), Google ("exceeds the maximum number of tokens allowed (N)"),
#: xAI ("maximum prompt length is N"), Cohere ("cannot exceed N"), SiliconFlow ("less than max_seq_len (N)"), and the
#: servers people run: vLLM ("maximum model length of N"), llama.cpp ("available context size (N tokens)"), LM Studio
#: ("context length of only N"), TGI ("`max_new_tokens` must be <= N").
_STATED = tuple(re.compile(pattern, re.I) for pattern in (
    rf"maximum (?:context|prompt|model) length(?: is| of|:) {_NUMBER}", rf"model with {_NUMBER} maximum context length",
    rf"tokens > {_NUMBER} maximum", rf"context limit: [\d,_]+ \+ [\d,_]+ > {_NUMBER}",
    rf"maximum number of tokens allowed \({_NUMBER}\)", rf"input length should be \[\d+, ?{_NUMBER}\]",
    rf"max_model_seq_len_?, [\d,_]+ vs {_NUMBER}", rf"model token limit ?: ?{_NUMBER}",
    rf"available context size \({_NUMBER}", rf"context length of only {_NUMBER}", rf"max_seq_len \({_NUMBER}",
    rf"prompt cannot exceed {_NUMBER}", rf"max_new_tokens`? must be <= {_NUMBER}"))
_ASKED = tuple(re.compile(pattern, re.I) for pattern in (
    rf"(?:you requested|requested:|resulted in)(?: about| a total of)? {_NUMBER}", rf"contains {_NUMBER} tokens",
    rf"{_NUMBER} tokens > ", rf"input token count \({_NUMBER}\)", rf"max_model_seq_len_?, {_NUMBER} vs",
    rf"request \({_NUMBER} tokens\)", rf"\(length {_NUMBER}\)", rf"prompt_tokens \({_NUMBER}\)",
    rf"keep the first {_NUMBER} tokens", rf"too long: {_NUMBER}", rf"- received {_NUMBER}", rf"given: {_NUMBER} `?inputs"))


def stated_limit(refusal: str) -> tuple[int, int] | None:
    """(the window, how many tokens the request was) as the provider's message states them; the second is 0 where it
    doesn't say, or where that isn't more than the window. None: no window in it, or none a model could have (under
    SMALLEST_LEARNED). What it says is a claim from outside: `learn` bounds it."""
    def first(patterns) -> int:
        found = next((m for pattern in patterns if (m := pattern.search(refusal))), None)
        return int(re.sub(r"\D", "", found[1])[:12]) if found else 0
    limit, asked = first(_STATED), first(_ASKED)
    return (limit, asked if asked > limit else 0) if limit >= SMALLEST_LEARNED else None


def in_turn_trigger(window: int) -> int:
    """Input tokens past which a turn's context is trimmed: 80% of the window, at most IN_TURN_CAP."""
    return min(IN_TURN_CAP, int(window * IN_TURN_FRACTION))


def clear_at_least(window: int) -> int:
    """Input tokens trimmed at once when it trims."""
    return int(in_turn_trigger(window) * CLEAR_SHARE)


def clear_trigger(model: str | None, window: int) -> int:
    """Input tokens past which Anthropic's API clears old tool results for this Claude model and window. Haiku 5.5 keeps the
    shared trigger: past 100k input tokens it costs more ("Long context pricing" in Anthropic's docs, read
    2026-12-21), so a later trigger isn't free there."""
    if window >= 1_000_000 and "haiku" not in (model or "").lower():
        return FLAT_CLAUDE_TRIGGER
    return in_turn_trigger(window)


def clear_tool_uses(model: str | None, window: int) -> dict:
    """Claude's context-editing edit for this model (clear_tool_uses_20250919)."""
    trigger = clear_trigger(model, window)
    return {"type": "clear_tool_uses_20250919",
            "trigger": {"type": "input_tokens", "value": trigger},
            "keep": {"type": "tool_uses", "value": KEEP_TOOL_USES},
            "clear_at_least": {"type": "input_tokens", "value": int(trigger * CLEAR_SHARE)}}
