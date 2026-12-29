"""Unified LLMAdapter — thin facade over any provider."""
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any

from arslan.context_budget import estimate_tokens
from arslan.llm import tool_names, usage_sink
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from arslan.llm.providers.base import BaseLLMProvider
from arslan.llm.providers.gemini_provider import GeminiProvider
from arslan.llm.providers.openai_provider import OpenAIProvider
from arslan.models import LLMResponse


def _first_present(u: dict[str, Any], *keys: str) -> Any:
    """First key whose value is not None — None-aware alternative to an `or`
    chain, so a provider's REAL 0 token count survives extraction (review S2)."""
    for k in keys:
        v = u.get(k)
        if v is not None:
            return v
    return None


# Registry mapping provider_name -> provider class
_PROVIDER_REGISTRY: dict[str, type[BaseLLMProvider]] = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    # OpenAI-compatible endpoints (DeepSeek, Qwen, Ollama, …) use "openai" + base_url;
    # see arslan/llm/presets.py.
}


class LLMAdapter:
    """Single entry-point for all LLM interactions.

    Usage::

        adapter = LLMAdapter("openai", "gpt-5.6-terra", api_key="sk-...")
        response = await adapter.chat("You are helpful.", "Hello!")
    """

    #: What this adapter is for (SMART-3, v0.1.64): "chat" unless a helper slot built it ("vision", "router",
    #: "compaction", "synthesis"). A failed call says it, so an error can name the call that failed.
    role: str | None = None

    def __init__(
        self,
        provider_name: str,
        model: str,
        api_key: str = "",
        base_url: str = "",
        report_provider: str | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self.provider_name = provider_name
        # Usage-attribution identity (S3-M3): Tier-0 presets (deepseek/qwen/ollama/…)
        # all expand to the "openai" PROTOCOL before reaching this adapter, which
        # made every usage bucket/summary row claim provider="openai". The caller
        # passes the CONFIG-level provider key here; reporting uses it, the
        # protocol name stays authoritative for client construction/routing.
        self._report_provider = report_provider or provider_name
        self.model = model
        self.api_key = api_key
        # Where it connects (server.orchestrator.context_window sizes history by it: a self-hosted
        # OpenAI-compatible server serves a small context).
        self.base_url = base_url
        from arslan.llm.locality import note_local_endpoint
        note_local_endpoint(base_url)       # #1266 review: a loopback model's port is closed to sandboxed binds
        self._provider = self._create_provider(provider_name, model, api_key, base_url)
        if max_tokens is not None:
            # Explicit opening output budget (e.g. a cost-capped eval whose
            # approved spend math assumes it); overrides output_budget.py.
            if not isinstance(self._provider, OpenAIProvider):
                raise ValueError("max_tokens override is only supported for OpenAI-compatible providers")
            self._provider.max_tokens = max_tokens

    @property
    def report_provider(self) -> str:
        # Fallback for __new__-constructed doubles (tests) that bypass __init__.
        return getattr(self, "_report_provider", None) or self.provider_name

    def _calling(self) -> None:
        """Note the model this run tries, so a run whose only call fails still records it (SMART-3)."""
        usage_sink.note_attempt(model=self.model, provider=self.report_provider)

    def _attribute(self, exc: BaseException) -> None:
        """Stamp a failed call's provider, model and role on its error, innermost first (SMART-3): the error a user
        sees can then say which call failed, on which provider and model."""
        if getattr(exc, "arslan_call", None) is None:
            try:
                exc.arslan_call = {"role": self.role or "chat", "provider": self.report_provider, "model": self.model}
            except AttributeError:   # an exception type that takes no attributes keeps its own text
                pass

    def anthropic_first_party(self) -> tuple[str, str] | None:
        """(base_url, api_key) when this is Claude on Anthropic's own host or a listed verbatim proxy to it: the
        one place server-side tools (context editing, 0.1.63 D5's web search) are sent. The same check as K1b's,
        not a copy of it. The provider's base_url, which is the official one when the config leaves it empty."""
        provider = getattr(self, "_provider", None)
        if isinstance(provider, AnthropicProvider) and provider._clears_server_side():
            return provider.base_url, provider.api_key
        return None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def chat(
        self,
        system: str,
        # str for the 34 text-only call sites; a neutral block list carries
        # images (see providers/base.build_messages for the shape).
        user: str | list[dict[str, Any]],
        history: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        effort: str | None = None,
    ) -> LLMResponse:
        """Build messages and delegate to the underlying provider. `max_tokens`
        (OpenAI-compatible and Anthropic) raises this one request after a length cut.
        Tools go under names every provider takes, and the reply's calls come back under
        their keys (NAME1, arslan/llm/tool_names.py)."""
        names = tool_names.Names(tools)
        messages = tool_names.messages(self._provider.build_messages(system, user, history))
        extra = {"max_tokens": max_tokens} if max_tokens else {}
        if effort and (self.lowers_effort() or effort == self.least_effort()):
            extra["effort"] = effort
        self._calling()
        try:
            resp = await self._provider.chat(messages, tools=names.tools(tools), temperature=temperature, **extra)
        except Exception as exc:
            self._attribute(exc)
            raise
        return names.reply(await self._account(resp, system, user))

    def lowers_effort(self) -> bool:
        """Whether this endpoint takes one request at lower effort (Anthropic's provider only)."""
        return bool(getattr(self._provider, "lowers_effort", lambda: False)())

    def least_effort(self) -> str | None:
        """The effort to ask for while the user waits on a call, or None. Apart from `lowers_effort`, which decides whether
        a cut request is asked again: Gemini has the first and not the second. Claude has none here: another effort in
        the middle of a conversation can lose its prompt cache, which can cost more time than the thinking it saves."""
        return getattr(self._provider, "least_effort", lambda: None)()

    def native_trajectory(self) -> bool:
        """Whether run_native should send the neutral trajectory natively
        (0.1.49). ARSLAN_TOOL_PROTOCOL=legacy is the rollback switch; for Claude and
        Gemini it goes in v0.1.64 (0.1.63 K1: 7 days of v0.1.63 with no protocol-class
        400 from them in M2, and M1 holds)."""
        if os.environ.get("ARSLAN_TOOL_PROTOCOL", "native").strip().lower() == "legacy":
            return False
        provider = getattr(self, "_provider", None)
        return bool(provider is not None and provider.supports_native_trajectory())

    async def chat_trajectory(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        on_text=None,
        effort: str | None = None,
    ) -> LLMResponse:
        """Send the neutral in-turn trajectory (arslan/llm/trajectory.py) in the
        provider's native tool protocol. Only for native_trajectory() adapters.
        `on_text` (K8a) gets the answer's text as it arrives, where the endpoint
        streams; elsewhere it is never called and the reply comes whole. Names as in `chat`."""
        names = tool_names.Names(tools)
        wire = self._provider.build_trajectory_messages(system, tool_names.messages(messages))
        extra = {"max_tokens": max_tokens} if max_tokens else {}
        if effort and (self.lowers_effort() or effort == self.least_effort()):
            extra["effort"] = effort
        if getattr(self._provider, "streams_tool_calls", lambda: False)():
            extra["stream"] = True   # idle watchdog instead of a total timeout (0.1.49 S7)
            if on_text is not None:
                extra["on_text"] = on_text
        self._calling()
        try:
            resp = await self._provider.chat(wire, tools=names.tools(tools), temperature=temperature,
                                             tool_choice=tool_choice, **extra)
        except Exception as exc:
            self._attribute(exc)
            raise
        last = messages[-1].get("content") if messages else ""
        return names.reply(await self._account(resp, system, last if isinstance(last, (str, list)) else ""))

    def named_tool(self, tools: list[dict[str, Any]] | None, error_text: str) -> str | None:
        """0.1.62 F3: the key of the tool a refusal points at, read against the names this request sent."""
        named = getattr(getattr(self, "_provider", None), "named_tool", None)
        names = tool_names.Names(tools)
        found = named(names.tools(tools), error_text) if callable(named) else None
        return names.real(found) if isinstance(found, str) else None

    def _usd(self, usage: dict | None) -> float | None:
        """K4a: this response's price by cache tier, or None when it can't be known honestly."""
        from arslan.llm import prices
        long_cache = getattr(self._provider, "_long_cache", None)
        return prices.usd_for_usage(self.model, usage, provider=self.report_provider,
                                    long_cache=bool(long_cache()) if callable(long_cache) else False)

    async def _account(self, resp: LLMResponse, system: str, user: Any) -> LLMResponse:
        u = resp.usage or {}
        # None-aware on purpose (NOT `or` chains — review S2): a REAL 0 is falsy
        # and would launder to None, flipping the bucket to estimated.
        tin = _first_present(u, "prompt_tokens", "input_tokens", "promptTokenCount")
        tout = _first_present(u, "completion_tokens", "output_tokens", "candidatesTokenCount")
        # Total normalization (S1 fold-in, M3 Task 3 review): gemini's non-stream
        # usageMetadata carries totalTokenCount (not total_tokens), and anthropic
        # sends no total at all — only in/out. Without these fallbacks a response
        # with REAL per-side counts still fell through to the character estimate.
        # None-aware on purpose (NOT an `or` chain): a REAL total of 0 must be
        # reported as 0, never laundered into an estimate.
        total = u.get("total_tokens")
        if total is None:
            total = u.get("totalTokenCount")
        if total is None and tin is not None and tout is not None:
            total = tin + tout
        if total is None:
            total = estimate_tokens(system, user, resp.content)
        from arslan.llm.usage_weight import cache_split, charged_tokens
        usd = self._usd(u)
        usage_sink.report(total, charged=charged_tokens(u), usd=usd)
        usage_sink.report_detail(
            tokens_in=tin,
            tokens_out=tout,
            model=self.model,
            provider=self.report_provider,
            usd=usd,
            **(cache_split(u) or {}),
        )
        from arslan.execution_checkpoint import save
        await save("after_model")
        return resp

    async def chat_stream(
        self,
        system: str,
        # str for the 34 text-only call sites; a neutral block list carries
        # images (see providers/base.build_messages for the shape).
        user: str | list[dict[str, Any]],
        history: list[dict[str, Any]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """Build messages and stream content deltas from the provider (tool names as in `chat`)."""
        messages = tool_names.messages(self._provider.build_messages(system, user, history))
        chunks: list[str] = []
        self._calling()
        try:
            async for piece in self._provider.chat_stream(
                messages, tools=tool_names.Names(tools).tools(tools), temperature=temperature
            ):
                chunks.append(piece)
                yield piece
        except Exception as exc:
            self._attribute(exc)
            raise
        finally:
            # S3-M3: providers stash the stream's real usage frame on themselves
            # (see BaseLLMProvider._last_stream_usage); the adapter stays the ONE
            # reporting point — real when captured, estimate only as fallback, so
            # real + estimate can never double-report. Providers publish the stash
            # only once the backend confirmed the message completed (anthropic:
            # at message_delta, never from message_start alone — review I2), so an
            # aborted stream leaves it None/partial and lands here on the estimate
            # branch: real and guessed fields must never mix.
            real = getattr(self._provider, "_last_stream_usage", None) or {}
            tokens_in = real.get("tokens_in")
            tokens_out = real.get("tokens_out")
            if tokens_in is not None and tokens_out is not None:
                # K4a: charged as `_account` charges a non-streamed answer (cache reads at 0.1). The raw sum
                # charged DeepSeek's cache hits in full and left out Anthropic's cache reads and writes.
                from arslan.llm.usage_weight import charged_tokens
                usd = self._usd(real.get("usage"))
                usage_sink.report(int(tokens_in) + int(tokens_out), charged=charged_tokens(real.get("usage")), usd=usd)
                usage_sink.report_detail(
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    model=self.model,
                    provider=self.report_provider,
                    usd=usd,
                    # K3: a provider that saw the cache in the stream says so (Anthropic's message_start).
                    **{k: real[k] for k in ("cache_read", "cache_write", "input_total") if k in real},
                )
            else:
                usage_sink.report(estimate_tokens(system, user, "".join(chunks)), usd=None)
                usage_sink.report_detail(
                    tokens_in=None,
                    tokens_out=None,
                    model=self.model,
                    provider=self.report_provider,
                )
            from arslan.execution_checkpoint import save
            await save("after_model")

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _create_provider(
        provider_name: str,
        model: str,
        api_key: str,
        base_url: str,
    ) -> BaseLLMProvider:
        provider_cls = _PROVIDER_REGISTRY.get(provider_name)
        if provider_cls is None:
            # Graceful fallback: use OpenAI-compatible interface with supplied base_url
            return OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
        return provider_cls(model=model, api_key=api_key, base_url=base_url)
