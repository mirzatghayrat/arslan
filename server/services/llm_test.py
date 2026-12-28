"""LLM connection-test helper.

Called by both /settings/test-llm (raw fields) and
/settings/provider-configs/{id}/test (saved config).

Returns ``{ok: bool, error: str | None, code: str | None, latency_ms: int | None}``.
"""
from __future__ import annotations

import time

import httpx

from arslan.llm.adapter import LLMAdapter
from arslan.llm.presets import expand_preset
from arslan.aio import within

# Smallest possible ping prompt — one token of output is enough.
_PING_SYSTEM = "Reply with one word."
_PING_USER = "ping"

# Seconds before we give up waiting for the provider.
_TIMEOUT_S = 15.0


async def test_connection(
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
) -> dict:
    """Make a minimal chat call and return a result dict.

    This function MUST NOT raise — all exceptions are caught and returned as
    ``{ok: False, error: "…", code: …, latency_ms: None}``. `code` says which failure it is, None when unknown.
    """
    from server.services import key_text, provider_error_messages, runtime_messages

    def failed(error: str, code: str | None) -> dict:
        return {"ok": False, "error": error, "code": code, "latency_ms": None}

    # No header can carry it, and the library that refuses it quotes the header, key and all.
    if not key_text.fits_a_header(api_key):
        return failed(provider_error_messages.render("key_unusable", await runtime_messages.selected_locale()), "key_unusable")

    # Expand a preset name (e.g. "deepseek") into concrete provider/model/base_url.
    real_provider, real_model, real_base_url = expand_preset(provider, model, base_url)

    t0 = time.perf_counter()
    try:
        adapter = LLMAdapter(real_provider, real_model, api_key=api_key, base_url=real_base_url)
        await within(
            adapter.chat(_PING_SYSTEM, _PING_USER),
            timeout=_TIMEOUT_S,
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": True, "error": None, "code": None, "latency_ms": latency_ms}
    except Exception as exc:  # noqa: BLE001
        locale = await runtime_messages.selected_locale()
        # Order matters, most-specific first.
        #
        # (1) With NO key configured, explain the unauthenticated refusal and
        # ask the user to check key requirements/permissions, without assuming
        # every 403 proves a key is required or suggesting replacing no key.
        if (not api_key
                and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code in (401, 403)):
            status = exc.response.status_code
            return failed(provider_error_messages.render("key_required", locale, status=status), "key_required")

        # (2) Otherwise give the SAME explanation the chat path gives (#67). The
        # old code guessed from the status alone and answered every 401/403 with
        # "this server wants an API key" — but a 403 is "key limit exceeded" as
        # often as it is "bad key", and answering the first with the second sends
        # someone to rotate a key that was never the problem. A test button that
        # disagrees with the turn it is meant to predict is worse than none.
        #
        # Imported here, not at module scope: server.orchestrator's package init
        # is heavy and this module is pulled in eagerly by the settings API.
        from server.orchestrator import llm_errors

        raw = key_text.without_key(str(exc), api_key)
        category = llm_errors.classify(str(exc))
        cut_off = isinstance(exc, TimeoutError | httpx.TransportError) and not isinstance(exc, httpx.UnsupportedProtocol)
        if category is None and cut_off:
            category = "transport"   # these often have no text of their own
        # "The key is wrong" needs the provider's own status: a proxy's page or a server's fault can say "unauthorized".
        if category == "auth" and not (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403)):
            category = "transport" if cut_off else None
        if category:
            return failed(llm_errors.in_words(category, locale, raw), category)
        return failed(raw or provider_error_messages.render("connection_failed", locale), None)
