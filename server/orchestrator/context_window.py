"""How much conversation history a turn may carry, by the model's context window (K2).

The window comes from the tables shipped with the app (arslan.llm.model_windows: the published window for
the exact id, else the family's), NOT from the model catalog: the chat path
never reads ModelCatalogCache (its docstring in server/db/models.py: the cache is a Settings-only
surface, filled from the network, often stale or empty — DeepSeek's /models carries no window).
⓪Plan decided this for K2 on 2026-10-20 (plan correction E26). A cloud model nobody can look up gets
DEFAULT_WINDOW; the run records which one was used (Budget.note_history), so M2 can count
how often that happens. A window that turns out smaller is learned from the provider's refusal (`refused`).
"""
from __future__ import annotations

import logging
from contextvars import ContextVar, Token
from dataclasses import dataclass
from urllib.parse import urlsplit

from arslan.llm import model_windows

logger = logging.getLogger(__name__)

# The rest of the window holds the system prompt, the tools, the new message and the reply.
FRACTION = 0.4
# The fixed history budget before K2: no model gets less history than it had then.
FLOOR = 3000
# Bounds the history on big windows (estimated tokens per request). T1 (2026-12-12): 80k, the fraction of Claude's 200k
# window, for every provider: the history now carries the earlier turns' tool results (turn_tools.results), and is
# compacted only past COMPACT_AT of this (memory.maybe_compact). Was 48k where the provider clears old tool results itself
# (v0.1.66 (7)) and 24k elsewhere (OLD_CAP), whose in-turn bound was 64k characters; that bound is now by the window
# too (tool_loop._fit_history). Capped, not the whole window, for the same named risk as model_windows.IN_TURN_CAP:
# a 1M window would otherwise carry 400k tokens of history into every request, past the long-context price tier.
CAP = 80_000
OLD_CAP = 24_000
#: The history budget the compact tool block's limits scale with (v0.1.66 (7)'s cap; `limits_for`).
BLOCK_SCALE_BUDGET = 48_000
# A cloud model that no table places (the user's decision, 2026-12-30; it was 32k): of the 436 OpenRouter models that take
# tools, 426 had at least this much then. Too large costs one refused request, which `refused` learns from.
DEFAULT_WINDOW = 128_000
# Ollama serves a model with a small context unless the user raised it, whatever the model's own
# window (③Hands' review: deepseek-r1:8b matched the 128k family). Any Ollama connection, LAN
# included: the limit comes from how it serves, not from where it runs.
LOCAL_WINDOW = 8_192


def window_for(model: str | None, *, provider: str | None = None, base_url: str = "") -> tuple[int, str]:
    """(window, "table" | "default" | "local") for a model id: the published window or the family's, else the default."""
    name = (model or "").lower()
    # v0.1.66 (7), Exec's after-run: a "claude" id at a self-hosted address is a proxy to Anthropic in practice (LiteLLM,
    # a company gateway, a usage meter), so it keeps Claude's window. Only "claude": a self-hosted "gpt-…" id is often a
    # local model aliased as gpt-4 or gpt-3.5-turbo (LM Studio, LiteLLM), so gpt and gemini ids there keep the local
    # guess, a known limit for those proxies (the coordinator, 2026-12-02). Ollama is always local, whatever the id.
    proxied_claude = "claude" in name
    if (provider or "").casefold() == "ollama" or (_self_hosted(base_url) and not proxied_claude):
        return LOCAL_WINDOW, "local"
    window = model_windows.cloud_window(name, provider=provider, base_url=base_url)
    return (DEFAULT_WINDOW, "default") if window is None else (window, "table")


def _self_hosted(base_url: str) -> bool:
    """Whether an endpoint looks like a server of the user's own: LM Studio, llama.cpp, local vLLM
    connect as "OpenAI-compatible" and serve a small context by default (③Hands' K2a review). By the
    address it stands for (model_windows.stands_for, own_server). Only for sizing history, where small is the safe guess
    (never below FLOOR); never a privacy decision: that is arslan.llm.locality's, and stricter."""
    try:
        host = (urlsplit(model_windows.stands_for(base_url)).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and model_windows.own_server(host)


def _key(adapter) -> str:
    """Where this adapter connects and the model there (model_windows.endpoint_key). The provider's address: it knows its
    own default where the config leaves the address empty."""
    base_url = getattr(getattr(adapter, "_provider", None), "base_url", None) or getattr(adapter, "base_url", "")
    return model_windows.endpoint_key(base_url or "", getattr(adapter, "model", None))


def learned(adapter, window: int) -> int | None:
    """The smaller window an earlier refusal showed for this adapter's endpoint and model, None without one."""
    return model_windows.learned(_key(adapter), window)


#: The settings rows that keep a learned window: this and the endpoint's key -> "window believed until".
_KEPT = "model_window:"


#: Endpoints and models (`_key`) that refused a request in unknown words, and its half too, in this process: the next such
#: request goes once more at model_windows.SMALLEST_GUESSED (`model_step._shortened`).
half_refused: set[str] = set()


def refused(adapter, window: int) -> bool:
    """The provider refused a request for its length: from here on this endpoint and model has at most this window in
    this process, and the run says so. Never for a server of the user's own: LOCAL_WINDOW is the smallest there is. False:
    no smaller than what is used now."""
    from arslan.execution_budget import current
    from server.orchestrator import memory
    believed, _source, _trims = memory._believed(adapter)
    kept = model_windows.learn(_key(adapter), window, believed)
    if kept is not None and (budget := current()) is not None:
        budget.note_context("window_smaller", reason=f"refused as too long; believed {believed}", count=kept)
    return kept is not None


def as_learned(adapter):
    """What is learned for this adapter's endpoint now, for `put_back`."""
    return model_windows._learned.get(_key(adapter))


def put_back(adapter, before) -> None:
    """The shortened request was not answered: what its refusal taught is not known to be so."""
    model_windows._learned.pop(_key(adapter), None)
    if before is not None:
        model_windows._learned[_key(adapter)] = before


async def keep(adapter) -> None:
    """The provider stated the window and answered the request shortened to it: kept on this install, also after a
    restart, for model_windows.LEARNED_LASTS."""
    from server.db import session as db_session
    from server.db.models import Setting
    if (learnt := as_learned(adapter)) is None:
        return
    try:
        async with db_session.AsyncSessionLocal() as db:
            await db.merge(Setting(key=_KEPT + _key(adapter), value=" ".join(map(str, learnt))))
            await db.commit()
    except Exception as exc:  # noqa: BLE001 — kept in this process then; the next start learns it again
        logger.warning("a smaller model window was not saved: %s", type(exc).__name__)


async def load(db) -> None:  # noqa: ANN001
    """At the start: the smaller windows learned before."""
    from sqlalchemy import select

    from server.db.models import Setting
    for key, value in (await db.execute(select(Setting.key, Setting.value).where(Setting.key.startswith(_KEPT)))).all():
        numbers = value.split(" ")
        if len(numbers) == 3 and all(number.isdigit() for number in numbers):
            model_windows.learn(key.removeprefix(_KEPT), *map(int, numbers))       # one that lapsed is never used


def history_budget(window: int) -> int:
    """Estimated tokens of history for a window: its fraction, between the floor and the cap. T1: the same for every
    provider, as the in-turn bound is (model_windows.in_turn_trigger)."""
    return max(FLOOR, min(CAP, int(window * FRACTION)))


# ── v0.1.66 (7): the turn's other limits, by the same window (docs/plans/0166/limits-scale-with-model.md) ──────────
#: Where the provider clears old results, a tool result in the model's context: 0.24 chars per token of window (6 % of it at 4 chars a token), never below
#: what every model had before (8,000), nor above RESULT_CAP. Past it, the head and tail (80:20 of the cap's 7,500/8,000
#: share, as before) and the full copy on disk.
RESULT_PER_WINDOW = 0.24
RESULT_FLOOR = 8_000
RESULT_CAP = 32_000
#: Characters of a result besides its text, with room to spare: its frame (untrusted.wrap_external), its call's name and id.
RESULT_FRAME = 500


@dataclass(frozen=True)
class Limits:
    """One turn's limits. The defaults are what every turn had before (7): a caller that doesn't know the model, or a
    turn whose model can't be resolved, gets exactly those. None of them is ever in a system text or a tool's
    description, so the cached prompt prefix is the same whatever the model (a test pins it)."""
    result_chars: int = RESULT_FLOOR          # tool_loop: a result longer than this is cut to head + tail
    tool_lines: int = 20                      # turn_tools: one turn's block, lines
    tool_tokens: int = 800                    # turn_tools: one turn's block, estimated tokens
    tool_result_chars: int = 500              # turn_tools: result text kept (file names only)

    @property
    def head_chars(self) -> int:
        return self.result_chars * 3 // 4     # 6,000 of 8,000, as before

    @property
    def tail_chars(self) -> int:
        return self.result_chars * 3 // 16   # 1,500 of 8,000, as before


def limits_for(window: int | None, *, source: str = "table", server_trims: bool = True, room: int | None = None) -> Limits:
    """The limits for a model's window; today's for None. Each scales from today's value and never goes below it.

    Where the provider clears old tool results itself (`model_step._server_trims`: Claude's native path): the tool result
    with the window, `turn_tools`' block with the history budget (×2 at the 48k cap).

    Everywhere else the turn is trimmed here, and only the result grows. `room` is what a trim leaves of the turn's history,
    in estimated tokens (`tool_loop._trimmed_to`). A full batch of reads made side by side (parallel_reads.CONCURRENCY) fits
    in it whole when every character is a token, as in Chinese, so it is still there at the next step:

        trigger = min(160,000, 80% of the window)                                   model_windows.in_turn_trigger
        input   = min(trigger, max(half the window, 90% of what the answer's limit leaves of it))     model_step._room
        bound   = input - system prompt - tools                                               tool_loop._turn_room
        room    = max(half the bound, bound - a quarter of the trigger)          model_windows.clear_at_least
        result  = room / 4 - RESULT_FRAME characters, from 8,000 to 19,500

    With an answer of up to 32,768 and 10,000 tokens of prompt and tools: 8,000 at a window of 32k and 64k, 12,027 at 128k
    (8,277 with 25,000 tokens of them), 19,500 from 200k on. A reply with more reads than that is delivered whole while it
    fits the bound, else its oldest results are left out and the model is told (`tool_loop._fit_history`). The top is
    turn_tools.STORED_RESULT_CHARS less the frame: past it a turn can't be sent again as it was, and the next one pays for
    it anew. A window nobody states ("default") or a server of the user's own ("local") keeps 8,000: a guess widens
    nothing."""
    if window is None:
        return Limits()
    if not server_trims:
        from server.orchestrator import parallel_reads, turn_tools
        if room is None or source in ("default", "local"):
            return Limits()
        return Limits(result_chars=max(RESULT_FLOOR, min(turn_tools.STORED_RESULT_CHARS, room // parallel_reads.CONCURRENCY)
                                       - RESULT_FRAME))
    # T1: the compact block keeps v0.1.66's scale (x2 at most, at its 48k budget); the results themselves now ride in
    # turn_tools.results, bounded by the history budget.
    scale = max(1.0, min(history_budget(window), BLOCK_SCALE_BUDGET) / OLD_CAP)
    base = Limits()
    return Limits(result_chars=max(RESULT_FLOOR, min(RESULT_CAP, int(window * RESULT_PER_WINDOW))),
                  tool_lines=int(base.tool_lines * scale), tool_tokens=int(base.tool_tokens * scale),
                  tool_result_chars=int(base.tool_result_chars * scale))


_TURN: ContextVar[Limits] = ContextVar("turn_limits", default=Limits())


def current() -> Limits:
    """This turn's limits (set when its history budget is worked out: memory.turn_budget); today's outside a turn."""
    return _TURN.get()


def use(limits: Limits) -> None:
    """The turn's limits from here on (its own task, and the tasks it starts)."""
    _TURN.set(limits)


def enter() -> Token:
    """A run's own scope for its limits: what it sets with `use` ends at `leave`, so a run started inside a turn
    (awaited in the same task) never changes the outer turn's limits."""
    return _TURN.set(_TURN.get())


def leave(token: Token) -> None:
    _TURN.reset(token)
