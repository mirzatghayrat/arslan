"""How much conversation history a turn may carry, by the model's context window (K2).

The window comes from the static family table below, NOT from the model catalog: the chat path
never reads ModelCatalogCache (its docstring in server/db/models.py: the cache is a Settings-only
surface, filled from the network, often stale or empty — DeepSeek's /models carries no window).
⓪Plan decided this for K2 on 2026-10-20 (plan correction E26). An unknown model gets a
conservative default; the run records which one was used (Budget.note_history), so M2 can count
how often that happens.
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlsplit

# The rest of the window holds the system prompt, the tools, the new message and the reply.
FRACTION = 0.4
# The fixed history budget before K2: no model gets less history than it had then.
FLOOR = 3000
# Bounds the cost of history on big windows (estimated tokens per request). v0.1.66 (7): 48k, was 24k (OLD_CAP).
CAP = 48_000
OLD_CAP = 24_000
# Small on purpose: too small only costs history (the floor still holds), too large overflows a
# small model, and the cap already handles big windows.
DEFAULT_WINDOW = 32_000
# Ollama serves a model with a small context unless the user raised it, whatever the model's own
# window (③Hands' review: deepseek-r1:8b matched the 128k family). Any Ollama connection, LAN
# included: the limit comes from how it serves, not from where it runs.
LOCAL_WINDOW = 8_192

# Substrings of the lower-cased model id; the longest match wins. Only windows the vendors publish.
# The local families (served through Ollama and the like) are listed at the window they are
# usually SERVED with, which is far below the model's own: the server's default context is small
# unless the user raised it. The same names through a cloud provider then get the floor, today's
# budget — conservative, never less than before.
_FAMILIES: dict[str, int] = {
    "deepseek": 128_000,      # DeepSeek API: 128K
    "claude": 200_000,        # Anthropic: 200K standard
    "gpt-4o": 128_000,        # OpenAI: 128K
    "gpt-4.1": 1_047_576,     # OpenAI: 1,047,576
    "gpt-5": 400_000,         # OpenAI: 400K
    "gemini": 1_048_576,      # Google: 1,048,576 (1.5 and later)
    "llama": 8_192,           # local
    "mistral": 8_192,         # local
    "gemma": 8_192,           # local
    "phi": 8_192,             # local
}


def window_for(model: str | None, *, provider: str | None = None, base_url: str = "") -> tuple[int, str]:
    """(window, "table" | "default" | "local") for a model id, provider prefixes and case ignored."""
    name = (model or "").lower()
    # v0.1.66 (7), Exec's after-run: a "claude" id at a self-hosted address is a proxy to Anthropic in practice (LiteLLM,
    # a company gateway, a usage meter), so it keeps Claude's window. Only "claude": a self-hosted "gpt-…" id is often a
    # local model aliased as gpt-4 or gpt-3.5-turbo (LM Studio, LiteLLM), so gpt and gemini ids there keep the local
    # guess, a known limit for those proxies (the coordinator, 2026-12-02). Ollama is always local, whatever the id.
    proxied_claude = "claude" in name
    if (provider or "").casefold() == "ollama" or (_self_hosted(base_url) and not proxied_claude):
        return LOCAL_WINDOW, "local"
    matches = [family for family in _FAMILIES if family in name]
    if not matches:
        return DEFAULT_WINDOW, "default"
    return _FAMILIES[max(matches, key=len)], "table"


def _self_hosted(base_url: str) -> bool:
    """Whether an endpoint looks like a server of the user's own: LM Studio, llama.cpp, local vLLM
    connect as "OpenAI-compatible" and serve a small context by default (③Hands' K2a review). This
    machine, an address that is not on the internet (LAN, Tailscale), a name without a dot or under
    .local / .lan / .internal / .home.arpa. Only for sizing history, where small is the safe guess
    (never below FLOOR); never a privacy decision: that is arslan.llm.locality's, and stricter."""
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    try:
        return not ip_address(host).is_global
    except ValueError:
        pass
    return host == "localhost" or "." not in host or host.endswith(
        (".localhost", ".local", ".lan", ".internal", ".home.arpa"))


def history_budget(window: int, *, server_trims: bool = True) -> int:
    """Estimated tokens of history for a window: its fraction, between the floor and the cap. v0.1.66 (7): the 48k cap
    only where the provider clears old tool results itself (`limits_for`'s comment); elsewhere today's 24k."""
    return max(FLOOR, min(CAP if server_trims else OLD_CAP, int(window * FRACTION)))


# ── v0.1.66 (7): the turn's other limits, by the same window (docs/plans/0166/limits-scale-with-model.md) ──────────
#: A tool result in the model's context: 0.24 chars per token of window (6 % of it at 4 chars a token), never below
#: what every model had before (8,000), nor above RESULT_CAP. Past it, the head and tail (80:20 of the cap's 7,500/8,000
#: share, as before) and the full copy on disk.
RESULT_PER_WINDOW = 0.24
RESULT_FLOOR = 8_000
RESULT_CAP = 32_000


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


def limits_for(window: int | None, *, server_trims: bool = True) -> Limits:
    """The limits for a model's window; today's for None. Each scales from today's value and never goes below it:
    the tool result with the window, `turn_tools`' block with the history budget (×2 at the 48k cap).

    #1112 high review: only where the provider clears old tool results itself (`model_step._server_trims`: Claude's
    native path). Everywhere else the in-turn history is bounded locally in CHARACTERS (`tool_loop._IN_TURN_CHARS`,
    the 96k oversized batch, half of it when trimmed), and for Chinese text a character is about a token: growing that
    window to hold the bigger results would overflow a 128k model, and not growing it would drop results and history
    seen today. So those turns keep today's limits exactly; a token-based in-turn window is the way to raise them."""
    if window is None or not server_trims:
        return Limits()
    scale = max(1.0, history_budget(window, server_trims=server_trims) / OLD_CAP)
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
