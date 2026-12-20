"""Models' context windows and where a turn's context is trimmed, by window (T1, 2026-12-12).

The family table moved here from server.orchestrator.context_window (which still sizes the history budget by it), so
the Anthropic provider can size its context editing by the same windows: arslan never imports server.

T1 (the user's decision, 2026-12-12): tool results are kept the way Claude Code keeps them. Within a turn nothing is
cleared or trimmed until the request nears the model's window; then a lot goes at once, so the prompt cache is
rewritten once per chunk, not on every step. Claude does it through the API's context editing (anthropic_provider),
every other provider through the tool loop's local trimming (tool_loop._fit_history). Both follow the same numbers,
but for the Claude models with a 1M window at a flat price (`clear_trigger`).
"""
from __future__ import annotations

# Substrings of the lower-cased model id; the longest match wins. Only windows the vendors publish.
# The local families (served through Ollama and the like) are listed at the window they are
# usually SERVED with, which is far below the model's own: the server's default context is small
# unless the user raised it. The same names through a cloud provider then get the floor, today's
# budget — conservative, never less than before.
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
    "llama": 8_192,           # local
    "mistral": 8_192,         # local
    "gemma": 8_192,           # local
    "phi": 8_192,             # local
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


def in_turn_trigger(window: int) -> int:
    """Input tokens past which a turn's context is trimmed: 80% of the window, at most IN_TURN_CAP."""
    return min(IN_TURN_CAP, int(window * IN_TURN_FRACTION))


def clear_at_least(window: int) -> int:
    """Input tokens trimmed at once when it trims."""
    return int(in_turn_trigger(window) * CLEAR_SHARE)


def clear_trigger(model: str | None) -> int:
    """Input tokens past which Anthropic's API clears old tool results for this Claude model. Haiku 5.5 keeps the
    shared trigger: past 100k input tokens it costs more ("Long context pricing" in Anthropic's docs, read
    2026-12-21), so a later trigger isn't free there."""
    window = family_window(model) or CLAUDE_WINDOW
    if window >= 1_000_000 and "haiku" not in (model or "").lower():
        return FLAT_CLAUDE_TRIGGER
    return in_turn_trigger(window)


def clear_tool_uses(model: str | None) -> dict:
    """Claude's context-editing edit for this model (clear_tool_uses_20250919)."""
    trigger = clear_trigger(model)
    return {"type": "clear_tool_uses_20250919",
            "trigger": {"type": "input_tokens", "value": trigger},
            "keep": {"type": "tool_uses", "value": KEEP_TOOL_USES},
            "clear_at_least": {"type": "input_tokens", "value": int(trigger * CLEAR_SHARE)}}
