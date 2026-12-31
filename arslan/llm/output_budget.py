"""Per-endpoint output budgets (0.1.49 P1.2, design section 5.1).

`initial` is what every request declares; `ceiling` is the most a request may
be raised to after a finish_reason == "length" cut. Thinking models spend the
same max_tokens on reasoning AND the answer (S10 probe: a 64-token cap was cut
inside the reasoning), so a flat 8192 truncated real work (kernel sample, T5).

for_endpoint() is official DeepSeek's budget and Claude's non-streamed one (unchanged in v0.1.64). A streamed
request to Claude on Anthropic's own host opens at the model's documented maximum (for_streamed_claude).
v0.1.64: every other OpenAI-compatible key and Gemini declare the model's own
documented maximum output (for_model), as mainstream agents do, or 32,768 for
a model whose maximum is not known. An endpoint that refuses the declared cap
(a smaller model limit, or OpenRouter reserving it against a key's credit, the
v0.1.25 field report) is asked once more at 8,192, and that refusal is
remembered per endpoint and model in this process (output_fallback.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from arslan.llm.model_windows import stands_for

DEEPSEEK_BASES = {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
DEEPSEEK_MODELS = {"deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro"}


@dataclass(frozen=True)
class OutputBudget:
    initial: int
    ceiling: int


def for_endpoint(base_url: str, model: str) -> OutputBudget:
    base = stands_for(base_url or "").rstrip("/")
    if base in DEEPSEEK_BASES and model in DEEPSEEK_MODELS:
        # Official max output 384K; billed per generated token, nothing reserved.
        return OutputBudget(initial=32_768, ceiling=131_072)
    if "openrouter.ai" in base:
        return OutputBudget(initial=8_192, ceiling=32_768)
    return OutputBudget(initial=8_192, ceiling=16_384)


#: Each listed OpenAI and Gemini model's documented maximum output, from the vendor's model page (read
#: 2026-11-14): developers.openai.com/api/docs/models/<id> ("128,000 max output tokens") and
#: aistudio.google.com/docs/models/<id> ("Output token limit 65,536"). gemini-3.6-flash is where Google
#: routes gemini-3.5-flash. Never above the documented value: the API refuses a larger one.
DOCUMENTED_MAX_OUTPUT = {
    "gpt-5.6-sol": 128_000,
    "gpt-5.6-terra": 128_000,
    "gpt-5.6-luna": 128_000,
    "gemini-3.6-flash": 65_536,
    "gemini-3.5-flash": 65_536,
    "gemini-2.5-pro": 65_536,
    "gemini-2.5-flash": 65_536,
}
#: Each Claude model's documented maximum output on the synchronous Messages API, from the vendor's models page
#: (read 2026-12-19, platform.claude.com/docs/en/models/overview: "128K tokens", "64K tokens"), keyed by the id
#: without its date. Only models Anthropic's own host still serves: the 4.0 and 4.1 generations are retired there.
CLAUDE_MAX_OUTPUT = {
    "claude-fable-5-2": 128_000,
    "claude-mythos-5-2": 128_000,
    "claude-fable-5-1": 128_000,
    "claude-mythos-5-1": 128_000,
    "claude-fable-5": 128_000,
    "claude-mythos-5": 128_000,
    "claude-opus-5-6": 128_000,               # this and claude-sonnet-5-6: same page, read 2026-12-22
    "claude-opus-5-5": 128_000,
    "claude-opus-5": 128_000,
    "claude-opus-4-8": 128_000,
    "claude-opus-4-7": 128_000,
    "claude-opus-4-6": 128_000,
    "claude-opus-4-5": 64_000,
    "claude-sonnet-5-6": 128_000,
    "claude-sonnet-5-5": 128_000,
    "claude-sonnet-5": 128_000,
    "claude-sonnet-4-6": 128_000,
    "claude-sonnet-4-5": 64_000,
    "claude-haiku-5-5": 128_000,
    "claude-haiku-4-5": 64_000,
}
#: An unknown or custom model (any other id, on any OpenAI-compatible endpoint or Gemini).
UNKNOWN_MAX_OUTPUT = 32_768
#: What a request whose cap the endpoint refused is sent again with, once (output_fallback.py).
REFUSED_CAP_FALLBACK = 8_192

# OpenAI's reasoning families take `max_completion_tokens`; `max_tokens` is "not compatible with o-series
# models" and deprecated (Chat Completions API reference). A bare id only: OpenRouter's "openai/..." and
# other compatible servers keep `max_tokens`.
_COMPLETION_TOKENS_FAMILY = re.compile(r"(?:gpt-5|o[1-9])(?:[.\-].*)?")


def for_model(base_url: str, model: str) -> OutputBudget:
    """OpenAI-compatible and Gemini keys: the model's documented maximum, or UNKNOWN_MAX_OUTPUT. Official
    DeepSeek keeps for_endpoint() for every model id, listed or not (an unlisted id keeps main's 8,192, which
    the stable-eval spend guard reserves against). The opening budget is the ceiling: a length cut is
    continued, not raised."""
    base = stands_for(base_url or "").rstrip("/")
    if base in DEEPSEEK_BASES:
        return for_endpoint(base_url, model)
    cap = DOCUMENTED_MAX_OUTPUT.get(model, UNKNOWN_MAX_OUTPUT)
    return OutputBudget(initial=cap, ceiling=cap)


def for_streamed_claude(model_id: str, version: tuple[int, int]) -> int:
    """The cap a streamed request to Claude on Anthropic's own host opens at. `model_id`: the id without platform
    prefix or date. A newer model the table doesn't list gets UNKNOWN_MAX_OUTPUT, as on every other provider (every
    Claude from 4.5 on documents at least 64K); 4.0 and 4.1 keep the 16,384 they had (Opus's maximum was 32K)."""
    if version < (4, 5):
        return 16_384
    return CLAUDE_MAX_OUTPUT.get(model_id, UNKNOWN_MAX_OUTPUT)


def output_param(model: str) -> str:
    """The OpenAI-compatible body key that carries the output cap for `model`."""
    return "max_completion_tokens" if _COMPLETION_TOKENS_FAMILY.fullmatch(model or "") else "max_tokens"
