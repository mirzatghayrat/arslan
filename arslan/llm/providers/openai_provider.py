"""OpenAI-compatible provider (works with OpenAI, DeepSeek, local vLLM, etc.)."""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from arslan.llm.providers import errors as provider_errors
from arslan.llm import http_pool, output_fallback, request_evidence, tool_schema
from arslan.llm.locality import loopback_endpoint
from arslan.llm.model_windows import stands_for

from arslan.llm.providers.base import BaseLLMProvider
from arslan.models import LLMResponse


# 0.1.62 F3: how a compatible endpoint points at a tool: OpenAI's "Invalid schema for function
# 'x'", or a position in `tools`. Other vendors' wording is not known (not checked).
_FUNCTION_NAMED = re.compile(r"""function ['"`]([\w.\-]+)['"`]""")
_TOOL_INDEX = re.compile(r"\btools\[(\d+)\]")


def _reshaped(tool: dict[str, Any]) -> dict[str, Any]:
    fn = tool.get("function")
    if not isinstance(fn, dict) or "parameters" not in fn:
        return tool
    params = tool_schema.for_tool(fn.get("name"), fn["parameters"], "openai")
    return tool if params is fn["parameters"] else {**tool, "function": {**fn, "parameters": params}}


class OpenAIProvider(BaseLLMProvider):
    """HTTP client for any OpenAI-compatible /chat/completions endpoint."""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"

    # Every request declares an output budget. NOT sending one is what caused the v0.1.25 field report:
    # OpenRouter reserves the MODEL's ceiling when the body is silent and refused a key that could still
    # afford most of it. v0.1.64: the budget is the model's documented maximum, or 32,768 for an unknown
    # model (output_budget.for_model); a refused cap is sent once more at 8,192 (output_fallback.py).

    #: Assistant-message fields some compatible endpoints require back verbatim
    #: (DeepSeek/Kimi/GLM: reasoning_content; OpenRouter: reasoning,
    #: reasoning_details). Allow-list: only what the endpoint itself sent is ever
    #: echoed, so a strict endpoint never receives a field it did not produce.
    CONTINUATION_FIELDS = ("reasoning_content", "reasoning", "reasoning_details")

    def __init__(self, model: str, api_key: str = "", base_url: str = "",
                 max_tokens: int | None = None,
                 transport: httpx.BaseTransport | None = None) -> None:
        effective_base_url = base_url or self.DEFAULT_BASE_URL
        super().__init__(model=model, api_key=api_key, base_url=effective_base_url)
        # v0.1.64: the model's documented maximum output, or 32,768 when unknown; official DeepSeek keeps
        # its 0.1.49 S5 budget (arslan/llm/output_budget.py). An explicit max_tokens still wins.
        from arslan.llm.output_budget import for_model
        budget = for_model(effective_base_url, model)
        self.max_tokens = max_tokens or budget.initial
        self.output_ceiling = max(self.max_tokens, budget.ceiling)
        self._transport = transport

    def _client(self):
        """`async with`: the endpoint's shared client (http_pool), or with a transport (tests) one of its own."""
        return http_pool.borrowed("openai", self.base_url, trust_env=not loopback_endpoint(self.base_url),
                                  transport=self._transport)

    @property
    def APPENDS_STATUS(self) -> bool:  # noqa: N802 — the flag Claude's and Gemini's providers set (K1)
        """#1311: whether a step's status is kept as a user message of its own after the step's results, so that each
        request starts with the whole one before it and the prefix cache reads every result. Glued onto the last
        result (agent_status.attach), the status changed that result at the next step and it was charged for again.

        Only at DeepSeek's own address: its published encoder joins user messages that follow tool messages with them
        into one user block, and with tools in the request it keeps every step's reasoning. The other vendors'
        documentation doesn't say a user message may come there (Mistral's lists the orders without it), and some
        drop the reasoning before the last user message (Qwen's preserve_thinking, GLM's clear_thinking)."""
        from arslan.llm.output_budget import DEEPSEEK_BASES
        return stands_for(self.base_url).rstrip("/") in DEEPSEEK_BASES

    def streams_tool_calls(self) -> bool:
        """Endpoints whose streamed tool calls are known to be complete. Others
        (older local servers often send partial tool-call deltas) stay
        non-streaming (0.1.49 S7)."""
        base = stands_for(self.base_url).rstrip("/")
        return (base in {"https://api.deepseek.com", "https://api.deepseek.com/v1", "https://api.openai.com/v1"}
                or "openrouter.ai" in base)

    def named_tool(self, tools: list[dict[str, Any]] | None, error_text: str) -> str | None:
        named = _FUNCTION_NAMED.search(error_text or "")
        if named:
            return named.group(1)
        index = tool_schema.index_in(error_text, _TOOL_INDEX)        # payload["tools"] is `tools`
        tools = tools or []
        if index is None or index >= len(tools):
            return None
        return (tools[index].get("function") or {}).get("name")

    def supports_native_trajectory(self) -> bool:
        # The OpenAI chat-completions tool protocol is the compatible baseline.
        return True

    def build_trajectory_messages(self, system: Any, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Neutral trajectory (arslan/llm/trajectory.py) -> native wire messages.

        assistant: tool_calls with the server's exact argument text, plus the
        continuation fields it sent (reasoning_content ...) only when they came
        from this endpoint+model. tool: role "tool" bound by tool_call_id. A
        host-run result was never requested by the model, so it is not dressed
        up as a model call (no fabricated assistant turn): it is user context.
        Local bookkeeping keys ("_"-prefixed) never leave this function.

        Images of tool results (Hands v2 screenshots): a role "tool" message carries text
        only, so they follow that step's tool messages as one user message."""
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        endpoint = self.endpoint_fingerprint()
        shots: list[Any] = []

        def flush() -> None:
            if shots:
                out.append({"role": "user", "content": list(shots)})
                shots.clear()

        for m in messages:
            role = m.get("role")
            if not (role == "tool" and not m.get("_synthetic")):
                flush()
            if m.get("_images") and role == "tool":
                shots.append({"type": "text", "text": f"Screenshot for {m['name']} (call "
                              f"{m.get('tool_call_id') or 'host'}): {m.get('_image_label') or m['name']}"})
                shots.extend(m["_images"])
            if role == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
                calls = m.get("tool_calls") or []
                if calls:
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": c["arguments_raw"]}}
                                         for c in calls]
                cont = m.get("_continuation") or {}
                if cont.get("protocol") == "openai" and cont.get("endpoint") == endpoint:
                    msg.update({k: v for k, v in (cont.get("fields") or {}).items()
                                if k in self.CONTINUATION_FIELDS})
                out.append(msg)
            elif role == "tool" and m.get("_synthetic"):
                out.append({"role": "user", "content":
                            f"Result for {m['name']}, run by the host (not requested by you):\n{m['content']}"})
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            else:
                out.append({k: v for k, v in m.items() if not k.startswith("_")})
            if role == "tool" and m.get("_synthetic"):
                flush()
        flush()
        return out

    # ------------------------------------------------------------------
    # BaseLLMProvider interface
    # ------------------------------------------------------------------

    @property
    def provider_name(self) -> str:
        return "openai"


    @staticmethod
    def _translate(content: Any) -> Any:
        """Neutral blocks → OpenAI parts. Plain strings pass through untouched:
        the overwhelming majority of calls are text-only and must not have
        their payload reshaped by a feature they do not use."""
        if not isinstance(content, list):
            return content
        out: list[dict[str, Any]] = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "image":
                out.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{b['mime_type']};base64,{b['data']}"
                    },
                })
            elif isinstance(b, dict) and b.get("type") == "text":
                out.append({"type": "text", "text": b.get("text", "")})
            else:
                out.append(b)
        return out

    def _payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        tool_choice: str | None = None,
    ) -> dict[str, Any]:
        """The ONE place this provider's body is built. chat() and chat_stream()
        both go through here so an image can never survive one path and be lost
        on the other."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {**m, "content": self._translate(m.get("content"))} for m in messages
            ],
            "temperature": temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            # 0.1.62 F3: MCP schemas reshaped (e.g. no `pattern`: DeepSeek refused one, 10-14).
            payload["tools"] = [_reshaped(t) for t in tools]
            if tool_choice:
                payload["tool_choice"] = tool_choice
        # Keep the configured model/endpoint. Only this task-local, tool-free
        # critique changes shape: thinking explicitly OFF on official DeepSeek
        # (the only endpoint where that switch is known), deterministic, short.
        # Never send a vendor-specific option to arbitrary compatible endpoints.
        from arslan.llm.request_policy import (
            CRITIQUE_MAX_OUTPUT_TOKENS, CRITIQUE_TEMPERATURE, bounded_critique)
        if bounded_critique.get() and not tools:
            payload["temperature"] = CRITIQUE_TEMPERATURE
            payload["max_tokens"] = min(self.max_tokens, CRITIQUE_MAX_OUTPUT_TOKENS)
            if self._official_deepseek():
                payload["thinking"] = {"type": "disabled"}
        return payload

    def _official_deepseek(self) -> bool:
        return (stands_for(self.base_url).rstrip("/") in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
                and self.model in {"deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro"})

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        tool_choice: str | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        on_text: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        """POST to {base_url}/chat/completions and return a normalised LLMResponse.

        stream=True (native trajectory on streams_tool_calls() endpoints) reads
        the reply as SSE under an idle watchdog and assembles it; the caller
        still gets one complete response, and `on_text` (K8a) each piece of the
        answer's text as it arrives. A server that answers with plain JSON
        anyway is parsed as before, and never calls `on_text`."""
        payload = self._payload(messages, tools, temperature, tool_choice)
        if max_tokens:
            payload["max_tokens"] = max_tokens
        from arslan.execution_budget import model_request
        payload["max_tokens"] = model_request(payload["max_tokens"])
        self._name_output_param(payload)
        from arslan.execution_checkpoint import save
        await save("before_model")

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        fingerprint = self.endpoint_fingerprint()
        if stream:
            # A resend (param_heal, output_fallback) follows an error status, raised before any body is read.
            return await output_fallback.send(fingerprint, payload,
                                              lambda p: self._chat_streamed(p, headers, on_text))
        return self._parse_response(
            await output_fallback.send(fingerprint, payload, lambda p: self._post(p, headers)))

    def _name_output_param(self, payload: dict[str, Any]) -> None:
        """v0.1.64: OpenAI's reasoning families take the cap as `max_completion_tokens`."""
        from arslan.llm.output_budget import output_param
        name = output_param(self.model)
        if name != "max_tokens":
            payload[name] = payload.pop("max_tokens")

    async def _post(self, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        """One non-streamed send; param_heal may resend a changed payload."""
        evidence = await request_evidence.begin(payload)
        async with self._client() as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                # A thinking model may legitimately take minutes before the
                # first byte of a non-streamed reply (0.1.49: larger budgets).
                timeout=httpx.Timeout(300.0, connect=15.0),
            )
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as _exc:
                # Carry the provider's OWN explanation, not just the status
                # line — see providers/errors.py for why this matters.
                raise httpx.HTTPStatusError(
                    provider_errors.with_body(_exc),
                    request=_exc.request, response=_exc.response) from None
            await request_evidence.acknowledge(evidence)
            return response.json()

    async def _chat_streamed(self, payload: dict[str, Any], headers: dict[str, str],
                             on_text: Callable[[str], None] | None = None) -> LLMResponse:
        from arslan.llm import stream_assembly
        evidence = await request_evidence.begin(payload)
        body = {**payload, "stream": True, "stream_options": {"include_usage": True}}
        async with self._client() as client:
            # The idle watchdog governs reads; httpx's own read timeout only
            # backs it up (keep-alive comments keep the socket busy anyway).
            async with client.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=headers,
                                     timeout=httpx.Timeout(connect=15.0, read=stream_assembly.IDLE_S * 2,
                                                           write=60.0, pool=15.0)) as response:
                if response.status_code >= 400:
                    await response.aread()
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as _exc:
                    raise httpx.HTTPStatusError(
                        provider_errors.with_body(_exc),
                        request=_exc.request, response=_exc.response) from None
                await request_evidence.acknowledge(evidence)
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    await response.aread()
                    return self._parse_response(response.json())
                data = await stream_assembly.assemble(response, on_text)
        return self._parse_response(data)

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """Stream content deltas from an OpenAI-compatible SSE endpoint.

        Yields text content deltas only. Tool-call deltas (delta.tool_calls)
        are NOT surfaced on this path; callers needing tool calls should use
        the non-streaming chat() instead.

        S3-M3: requests the trailing usage frame via stream_options.include_usage
        and stashes it on self._last_stream_usage (read by LLMAdapter after the
        loop). Servers that never send the frame simply leave it None.
        """
        if tools:
            # Ruling ④B. `run_native` only ever calls `chat`, so nothing passes
            # tools here — and a signature that accepts them and drops them on the
            # floor is precisely the bug G1 exists to fix. Refusing keeps the
            # parameter honest until someone actually implements streaming
            # tool-use, rather than leaving a feature that looks usable.
            raise NotImplementedError(
                f"{type(self).__name__}.chat_stream does not support tools; "
                "use chat() for tool-calling turns")
        payload = self._payload(messages, tools, temperature)
        payload["stream"] = True
        # Ask for the trailing usage frame (a data frame with empty choices
        # and a usage object, sent just before [DONE]).
        payload["stream_options"] = {"include_usage": True}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        yielded = False
        try:
            async for piece in self._stream_once(payload, headers):
                yielded = True
                yield piece
            return
        except httpx.HTTPStatusError as exc:
            # Some OpenAI-compatible servers (older vLLM/llama.cpp builds, strict
            # proxies) reject unknown params with a 4xx instead of ignoring them.
            # No retry helper exists in this file, so: minimal fallback — if the
            # request failed before any content arrived, retry exactly ONCE
            # without stream_options so chat never breaks over a nice-to-have.
            # A genuine 4xx (bad model, bad auth) fails identically on the retry
            # and still surfaces to the caller. Re-POSTing is billing-safe: a
            # request the server rejected with a 4xx never started generation
            # and is not billed.
            if yielded or not 400 <= exc.response.status_code < 500:
                raise
        payload.pop("stream_options", None)
        async for piece in self._stream_once(payload, headers):
            yield piece

    async def _stream_once(
        self, payload: dict[str, Any], headers: dict[str, str]
    ) -> AsyncIterator[str]:
        """Single SSE request: yield content deltas, capture the usage frame."""
        self._last_stream_usage = None  # reset per attempt — no stale carry-over
        from arslan.execution_budget import model_request
        payload = {**payload, "max_tokens": model_request(payload["max_tokens"])}
        self._name_output_param(payload)
        from arslan.execution_checkpoint import save
        await save("before_model")
        async for piece in output_fallback.stream(self.endpoint_fingerprint(), payload,
                                                  lambda p: self._sse_attempt(p, headers)):
            yield piece

    async def _sse_attempt(self, payload: dict[str, Any], headers: dict[str, str]) -> AsyncIterator[str]:
        """One streamed send; param_heal may resend it before its first byte."""
        evidence = await request_evidence.begin(payload)
        async with self._client() as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=60.0,
            ) as response:
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as _exc:
                    await provider_errors.read_body(_exc)
                    # Carry the provider's OWN explanation, not just the status
                    # line — see providers/errors.py for why this matters.
                    raise httpx.HTTPStatusError(
                        provider_errors.with_body(_exc),
                        request=_exc.request, response=_exc.response) from None
                await request_evidence.acknowledge(evidence)
                async for raw_line in response.aiter_lines():
                    line = raw_line.lstrip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    # Trailing usage frame: choices is empty, usage is an object.
                    # (With include_usage, OpenAI sends "usage": null on content
                    # frames — hence the isinstance check, not a truthiness one.)
                    usage = obj.get("usage")
                    if isinstance(usage, dict):
                        tin = usage.get("prompt_tokens")
                        tout = usage.get("completion_tokens")
                        if tin is not None or tout is not None:
                            # K4a: the whole frame too (DeepSeek's hit/miss, OpenAI's cached_tokens).
                            self._last_stream_usage = {"tokens_in": tin, "tokens_out": tout, "usage": dict(usage)}
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield content

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _parse_response(self, data: dict[str, Any]) -> LLMResponse:
        """Convert a raw OpenAI-format response dict to LLMResponse."""
        choice = data["choices"][0]
        message = choice["message"]

        content: str | None = message.get("content")

        # Extract tool calls if present
        tool_calls: list[dict[str, Any]] = []
        raw_tool_calls = message.get("tool_calls") or []
        for tc in raw_tool_calls:
            function = tc.get("function", {})
            arguments = function.get("arguments", "{}")
            # The server's exact text: echoed back unchanged in native history,
            # and the only evidence of what a truncated call actually contained.
            arguments_raw = (arguments if isinstance(arguments, str)
                             else json.dumps(arguments, ensure_ascii=False))
            # arguments may be a JSON string — try to parse it
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    pass  # leave as raw string if unparseable
            tool_calls.append(
                {
                    "id": tc.get("id", ""),
                    "type": tc.get("type", "function"),
                    "function": {
                        "name": function.get("name", ""),
                        "arguments": arguments,
                    },
                    "arguments_raw": arguments_raw,
                }
            )

        usage: dict[str, Any] = data.get("usage", {})
        fields = {k: message[k] for k in self.CONTINUATION_FIELDS
                  if message.get(k) is not None}
        finish = choice.get("finish_reason")

        return LLMResponse(
            role=message.get("role", "assistant"),
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=str(finish).lower() if finish else None,
            continuation=({"protocol": "openai", "endpoint": self.endpoint_fingerprint(),
                           "fields": fields} if fields else None),
        )
