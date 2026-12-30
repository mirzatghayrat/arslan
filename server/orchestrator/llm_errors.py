"""Turn a provider's billing / auth / rate refusal into something actionable.

WHY: OpenRouter answers a capped key with a wall of JSON — "requires more
credits, or fewer max_tokens… you requested up to 65536 tokens, but can only
afford 64381" — and we rendered it verbatim in the chat bubble, key-id URL and
all. Three different faults (empty account, capped key, oversized request) all
look identical in that blob, and none of the three remedies is obvious.

DELIBERATELY NARROW, for the same reason vision_errors is: mislabelling an
unrelated fault sends someone off topping up an account that was never the
problem. Anything unrecognised returns None and the raw error still shows.
"""
from __future__ import annotations

import re

# A key-level cap is NOT an empty account: the money may be there, sitting
# behind a per-key limit the user set and forgot. Different remedy, different
# sentence, and the metadata is what distinguishes them.
_KEY_LIMIT = re.compile(
    # OpenRouter says this two different ways with two different STATUS CODES:
    # 402 with `openrouter_key_limit` metadata, and 403 "Key limit exceeded
    # (total limit)". The sentence below existed for the 402 form only and was
    # therefore unreachable for the 403 one — a written answer that could never
    # be shown. Measured against a real key on 2026-08-24.
    r"openrouter_key_limit|api key's usage limit|key limit exceeded", re.I)
# A spending limit the user set on the workspace or the organization, or the tier's own: not an empty account and not a
# bad key. Anthropic answers its message API with a plain 400 for the first two and 429 for the third.
SPEND_LIMIT = re.compile(r"reached your specified (?:\w+ )?API usage limits?|\benforced_spend_limit_reached\b", re.I)
# OpenAI says an account is out of credit with HTTP 429 and the code `insufficient_quota`: checked before the
# rate limit, which the same 429 would otherwise read as ("wait and retry" for an empty account).
# A status is a number of its own: a request id, a count or a field's path in the body can hold the same three digits.
_PAYMENT = re.compile(r"(?<![\w.])402(?!\w|\.\w)|payment required|insufficient (credits|balance|funds)|\binsufficient_quota\b", re.I)
# A model the account may not use FROM HERE. Not a key fault and not a money
# fault, and it is the one that looks most like both: same 403, same wall of
# JSON, and the remedy (change model, or change where the traffic leaves from)
# has nothing to do with either.
_REGION = re.compile(
    r"not available in your region|unsupported[_ ]country|region[_ ]not[_ ]supported"
    r"|country[,.]? region[,.]? or territory", re.I)
_AUTH = re.compile(r"(?<![\w.])401(?!\w|\.\w)|unauthorized|invalid[_ ]api[_ ]key|authentication", re.I)
# v0.1.66 (#1120 audit): what the API reference documents. A 403 `permission_error` (and the `forbidden` Exec's bench
# saw) is the account's or workspace's policy, the network's region, or an identity verification; a 404
# `not_found_error` naming a model is a model this account can't use. Said with the model's name where the call is
# known, then the provider's own words (`_provider_said`).
_ACCESS = re.compile(r"\b403\b.*\"type\"\s*:\s*\"(?:forbidden|permission_error)\"", re.I | re.S)
_MISSING = re.compile(r"\b404\b.*\"type\"\s*:\s*\"not_found_error\".*\"message\"\s*:\s*\"[^\"]*model", re.I | re.S)
_MESSAGE = re.compile(r'"message"\s*:\s*("(?:[^"\\]|\\.)*")')
#: The most of the provider's own message shown after Arslan's sentence.
SAID_CAP = 200


def _body_message(exc: BaseException | None) -> str | None:
    """error.message from the whole body of the provider's error, along the `raise ... from` chain (as `_call_of`).
    The audit's read of #1120: the error's text holds only the first 500 characters (`model_call._excerpt`), so a long
    message there has no closing quote and `_MESSAGE` finds nothing."""
    import json
    import httpx
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        response = getattr(exc, "response", None)
        if isinstance(response, httpx.Response):
            try:
                err = json.loads(response.text or "").get("error")
            except Exception:  # noqa: BLE001 — an unread, unreadable or non-JSON body: the text's excerpt instead
                return None
            message = err.get("message") if isinstance(err, dict) else None
            return message if isinstance(message, str) else None
        exc = exc.__cause__
    return None


def _provider_said(raw: str, exc: BaseException | None = None) -> str:
    """The provider's error.message, from the whole body of `exc` where it has one, else from the body in `raw`, without
    control or format characters, spaces collapsed, cut at SAID_CAP; "" when there is none."""
    import json
    import unicodedata
    text = _body_message(exc)
    if text is None:
        found = _MESSAGE.search(raw)
        if found is None:
            return ""
        try:
            text = json.loads(found.group(1))
        except ValueError:
            return ""
    # Control characters (line breaks, tabs, escapes) become spaces; format ones (bidi overrides, zero-width) go.
    kept = (" " if unicodedata.category(ch) == "Cc" else ch for ch in str(text) if unicodedata.category(ch) != "Cf")
    text = " ".join("".join(kept).split())
    return text if len(text) <= SAID_CAP else text[:SAID_CAP].rstrip() + "…"
_RATE = re.compile(r"(?<![\w.])429(?!\w|\.\w)|too many requests|rate.?limit", re.I)
#: A request refused for its length. From the vendors' error pages, read 2026-12-30: "context_length_exceeded"
#: (OpenRouter, Alibaba Cloud), "Range of input length should be [1, xxx]" and "max_model_seq_len_" (Alibaba Cloud),
#: "Input token length too long" (Moonshot), 1261 "Prompt too long" (Zhipu, in Chinese on its own site: the escape). The
#: rest is how they answer without documenting it: DeepSeek and Mistral ("maximum context length"), MiniMax ("context
#: window exceeds limit"), Moonshot ("exceeded model token limit"), Google ("input token count (N) exceeds").
#: The last line: vLLM ("maximum model length"), SiliconFlow ("max_seq_len"), xAI ("maximum prompt length"), Bedrock
#: ("input is too long"), llama.cpp ("context size"), TGI ("`inputs` tokens + `max_new_tokens` must be <=").
CONTEXT = re.compile(r"context[_ ](?:length|limit|size)|maximum context|context window|reduce the length|"
                     r"prompt (?:is )?too long|prompt \u8d85\u957f|\"code\": ?\"?1261\b|input token length|"
                     r"input token count|input length should be|max_model_seq_len|model token limit|"
                     r"maximum (?:model|prompt) length|max_seq_len|input is too long|max_new_tokens`? must be <=", re.I)
#: A field of a request whose length can be what is refused.
_LENGTH_FIELD = re.compile(r"messages?|inputs?|prompt|contents?|token|length|context", re.I)


def refusal(exc: BaseException | None) -> str:
    """What the provider says in refusing a request, whole (an error's own text holds its first few hundred characters),
    without the user's words it quotes: the `input` a validation error gives back, and all of an error that names a
    field with no length to it ("top_k"). Where there is no body it is the error's own text, less a number that may be
    cut at its end."""
    import json

    import httpx
    seen: set[int] = set()
    text = getattr(exc, "excerpt", None) or str(exc or "")
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        response = getattr(exc, "response", None)
        if isinstance(response, httpx.Response):
            try:
                text = response.text or text
                return json.dumps(_own_words(json.loads(text)), ensure_ascii=False)
            except (httpx.StreamError, ValueError):         # an unread body, or one that isn't JSON
                return text
        exc = exc.__cause__
    return re.sub(r"\d[\d,_]*$", "", text) if len(text) >= 500 else text


def _own_words(value):
    if isinstance(value, list):
        return [_own_words(item) for item in value]
    if not isinstance(value, dict):
        return value
    at = value.get("param") or value.get("loc")
    names = [str(part) for part in (at if isinstance(at, list) else [at]) if part and part != "body"]
    if names and not any(_LENGTH_FIELD.search(name) for name in names):
        return OTHER_FIELD
    return {key: _own_words(item) for key, item in value.items() if key != "input"}


#: Stands in `refusal` for an error about another field.
OTHER_FIELD = "[about another field]"

# Connection failures, including interruptions after sending. These errors do
# not establish whether the provider processed the request.
_TRANSPORT = re.compile(
    r"\bssl\b|certificate[_ ]verify|handshake|"
    r"connect(ion)?\s*(error|refused|reset|aborted|timed?\s*out)|"
    r"connecterror|connecttimeout|readtimeout|"
    r"eof occurred|remote end closed|econnreset|econnrefused|"
    r"network is unreachable|temporary failure in name resolution|"
    r"nodename nor servname|name or service not known|failed to establish",
    re.I)


def classify(raw_error: str) -> str | None:
    """Recognized category only; unknown diagnostics are not reinterpreted."""
    raw = raw_error or ""
    if not raw.strip():
        return None

    # Context length first: it co-occurs with token counts that read like money.
    if CONTEXT.search(raw):
        return "context"

    # Transport first: a stray "401" inside a proxy's connection error should
    # not become an authentication verdict. Delivery status remains unknown.
    if _TRANSPORT.search(raw):
        return "transport"

    # A key cap answers with BOTH 402 and 403 depending on the provider, so this
    # is checked before either of them rather than nested inside one.
    if _KEY_LIMIT.search(raw):
        return "key_limit"

    if SPEND_LIMIT.search(raw):
        return "spend_limit"

    if _REGION.search(raw):
        return "region"

    if _PAYMENT.search(raw):
        return "payment"

    if _AUTH.search(raw):
        return "auth"

    if _RATE.search(raw):
        return "rate"

    return None


def in_words(category: str, locale: str, raw: str, exc: BaseException | None = None) -> str:
    """The category's sentence; for a spending limit also the provider's own, which has the day it opens again."""
    from server.services import runtime_messages
    from server.services.provider_error_messages import render
    said = _provider_said(raw, exc) if category == "spend_limit" else ""
    return render(category, locale) + (" " + runtime_messages.render("provider_said", locale, text=said) if said else "")


def explain(raw_error: str, *, locale="zh") -> str | None:
    """Legacy synchronous default; production uses an explicit UI locale."""
    category = classify(raw_error)
    return in_words(category, locale, raw_error) if category else None


async def explain_current(raw_error: str, *, had_images=False) -> str | None:
    from server.services.runtime_messages import selected_locale
    from server.orchestrator import vision_errors
    locale = await selected_locale()
    return vision_errors.explain(raw_error, had_images=had_images, locale=locale) or explain(raw_error, locale=locale)


def _call_of(exc: BaseException) -> dict | None:
    """The failed call's {role, provider, model} (LLMAdapter._attribute), along the explicit `raise ... from` chain: the
    provider's httpx error carries it, and call_with_recovery re-raises that as ModelCallError(...) from it (#696
    review). Only __cause__: an unrelated error raised while handling a model failure (__context__) is not that model's."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        call = getattr(exc, "arslan_call", None)
        if call:
            return call
        exc = exc.__cause__
    return None


async def error_frame(exc: Exception, *, code="LLM_ERROR", had_images=False) -> dict:
    """Keep legacy display text while adding only product-owned translations.

    Clients can re-render a live error after changing language without guessing
    from its prose. Unknown diagnostics carry no translations and stay exact.
    """
    from server.services import provider_error_messages as provider, runtime_messages
    from server.orchestrator import vision_errors

    raw = str(exc) or type(exc).__name__   # a bare TimeoutError() has no text
    # SMART-3 (v0.1.64): which call failed, on which provider and model (LLMAdapter._attribute), so the window can
    # name it and offer the way out (switch this chat, or open that helper's setting).
    call = _call_of(exc)
    messages = None
    if isinstance(exc, provider.ModelNotConfiguredError):
        messages = {locale: provider.render("not_configured", locale) for locale in provider.MESSAGES}
    elif vision_errors.explain(raw, had_images=had_images):
        if call:   # Q2 (c): the chat's own model may be the one that can't see; say which, and where to change it
            key = "image_refused_named" if call.get("role") == "chat" else "image_refused_slot"
            messages = {locale: runtime_messages.render(key, locale, model=call["model"], provider=call["provider"])
                        for locale in provider.MESSAGES}
        else:
            messages = {locale: runtime_messages.render("image_refused", locale) for locale in provider.MESSAGES}
    else:
        category = classify(raw)
        if category:
            messages = {locale: in_words(category, locale, raw, exc) for locale in provider.MESSAGES}
        elif (found := "model_access" if _ACCESS.search(raw) else "model_missing" if _MISSING.search(raw) else None):
            said = _provider_said(raw, exc)
            messages = {locale: (runtime_messages.render(f"{found}_named", locale, model=call["model"],
                                                         provider=call["provider"]) if call
                                 else runtime_messages.render(found, locale))
                        + (" " + runtime_messages.render("provider_said", locale, text=said) if said else "")
                        for locale in provider.MESSAGES}
    attempts = getattr(exc, "attempts", 1)
    if messages and isinstance(attempts, int) and attempts > 1:
        # The friendly sentence must not hide that Arslan already retried.
        messages = {locale: text + " " + runtime_messages.render(
            "model_retried", locale, attempts=attempts, seconds=round(getattr(exc, "waited_s", 0) or 0))
            for locale, text in messages.items()}
    frame = {"type": "error", "code": code, "message": raw, "recoverable": True}
    if call:
        frame["call"] = dict(call)
    if messages:
        frame["message"] = messages[await runtime_messages.selected_locale()]
        frame["message_i18n"] = messages
    return frame
