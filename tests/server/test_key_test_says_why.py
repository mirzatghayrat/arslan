"""The connection test says which failure it was, beside its sentence, and keeps the key out of both.

The page says "this key does not work" for `auth` and `key_unusable` alone, so nothing else may come back under them.
"""
import httpx
import pytest

from server.orchestrator import llm_errors, model_call
from server.services import key_text, llm_test, provider_error_messages as words

LIMIT = ("You have reached your specified workspace API usage limits. You will regain access on 2027-02-01 at 00:00 UTC.")


def _answers(status, body):
    request = httpx.Request("POST", "https://fixture.invalid/v1/messages")
    response = httpx.Response(status, request=request, text=body)
    return httpx.HTTPStatusError(f"{status} error: {body}", request=request, response=response)


def _error(message, kind="invalid_request_error", request_id="req_fixture"):
    return '{"type":"error","error":{"type":"%s","message":"%s"},"request_id":"%s"}' % (kind, message, request_id)


async def _test(monkeypatch, exc, key="synthetic-key"):
    async def fail(*args, **kwargs):
        raise exc
    monkeypatch.setattr(llm_test.LLMAdapter, "chat", fail)
    return await llm_test.test_connection("anthropic", "fixture", "https://fixture.invalid", key)


@pytest.mark.parametrize(("exc", "code"), [
    (_answers(401, _error("invalid x-api-key", "authentication_error")), "auth"),
    (_answers(400, _error(LIMIT)), "spend_limit"),
    (_answers(400, _error("You have reached your specified API usage limits.")), "spend_limit"),
    (_answers(429, _error("Monthly cap reached", "enforced_spend_limit_reached")), "spend_limit"),
    (_answers(429, _error("Slow down", "rate_limit_error")), "rate"),
    (_answers(402, "{}"), "payment"),
    (_answers(403, _error("Key limit exceeded")), "key_limit"),
    (_answers(500, _error("upstream said unauthorized", "api_error")), None),
    (_answers(400, _error("max_tokens: 401 is too many", request_id="req_x429y")), None),
    (_answers(400, _error("bad request", request_id="req_011A401B402C429D")), None),
    (httpx.ConnectError("All connection attempts failed"), "transport"),
    (httpx.ReadTimeout(""), "transport"),
    (TimeoutError(), "transport"),
    (RuntimeError("Novel provider diagnostic"), None),
    (_answers(400, _error("messages.402.content: too long, tools.401.custom")), None),
    # The proxy refused, not the provider: the key was never looked at.
    (httpx.ProxyError("407 Proxy Authentication Required"), "transport"),
    (httpx.ProxyError("402 Payment Required"), "transport"),
    (httpx.ProxyError("429 Too Many Requests"), "transport"),
    (RuntimeError("authentication failed somewhere"), None),
    (httpx.UnsupportedProtocol("Request URL is missing an 'http://' or 'https://' protocol."), None),
])
async def test_the_code_names_the_failure(execution_db, monkeypatch, exc, code):
    answer = await _test(monkeypatch, exc)
    assert answer["ok"] is False and answer["code"] == code
    assert answer["error"]


async def test_no_key_is_told_apart_from_a_wrong_one(execution_db, monkeypatch):
    assert (await _test(monkeypatch, _answers(401, "{}"), key=""))["code"] == "key_required"


async def test_a_key_no_header_can_carry_is_not_sent_and_not_quoted(execution_db, monkeypatch):
    sent = []
    async def chat(*args, **kwargs):
        sent.append(1)
    monkeypatch.setattr(llm_test.LLMAdapter, "chat", chat)
    for key in (" synthetic-key", "synthetic-key\n", "synthetic\n-key", "synthetic\u2013key"):
        answer = await llm_test.test_connection("anthropic", "fixture", "https://fixture.invalid", key)
        assert answer["code"] == "key_unusable" and "synthetic" not in answer["error"]
    assert not sent
    # A server on this Mac takes any word for a key, one with a blank inside too.
    assert (await llm_test.test_connection("custom", "fixture", "http://fixture.invalid", "lm studio"))["ok"] and sent


async def test_a_diagnostic_that_quotes_the_key_loses_it(execution_db, monkeypatch):
    answer = await _test(monkeypatch, RuntimeError("header b'synthetic-key' refused"))
    assert "synthetic-key" not in answer["error"] and "[redacted]" in answer["error"]


KEY = "synthetic/key+0123456789&abcdefghij"


@pytest.mark.parametrize("echo", [
    KEY, KEY.replace("/", "\\/"), KEY.replace("/", "\\u002f").replace("0", "\\u0030"), KEY.replace("0", "\u200b0"),
    KEY.replace("/", "%2F").replace("+", "%2B").replace("&", "%26"), KEY.replace("&", "&amp;"), KEY[:20], KEY[9:]])
@pytest.mark.parametrize(("said", "code"), [("Bad request for key %s", None), (LIMIT + " Key: %s", "spend_limit")])
async def test_a_key_that_comes_back_cut_or_escaped_is_not_shown(execution_db, monkeypatch, echo, said, code):
    answer = await _test(monkeypatch, _answers(400, _error(said % echo)), key=KEY)
    assert answer["code"] == code and answer["error"]
    for shown in (answer["error"], key_text._undone(answer["error"])):
        assert not any(KEY[i:i + 12] in shown for i in range(len(KEY) - 11))


def test_a_key_that_looks_escaped_itself_is_found_too():
    looks_escaped = "made%2Fup%2Bmade%2Fup%2Bmade%2Fup"
    assert key_text.without_key(f"Refused: {looks_escaped[:-4]}", looks_escaped) == ""


async def test_a_provider_that_shows_the_start_of_a_key_keeps_its_words(execution_db, monkeypatch):
    answer = await _test(monkeypatch, RuntimeError("Unknown key syntheti****"), key=KEY)
    assert answer["error"] == "Unknown key syntheti****"


async def test_an_address_nobody_can_read_is_an_answer_too(execution_db):
    answer = await llm_test.test_connection("anthropic", "claude-opus-5-6", "http://host.invalid:99999/v1", "synthetic-key")
    assert answer["ok"] is False and answer["error"]


@pytest.mark.parametrize("locale", list(words.MESSAGES))
def test_a_spending_limit_is_told_with_the_day_it_opens(locale):
    text = llm_errors.explain(f"400 error: {_error(LIMIT)}", locale=locale)
    assert text.startswith(words.render("spend_limit", locale)) and "2027-02-01" in text


async def test_the_window_tells_it_the_same_way(execution_db):
    frame = await llm_errors.error_frame(_answers(400, _error(LIMIT)))
    assert frame["message_i18n"]["en"].startswith(words.render("spend_limit", "en")) and "2027-02-01" in frame["message"]


@pytest.mark.parametrize(("status", "kind"), [(400, "invalid_request_error"), (429, "enforced_spend_limit_reached")])
def test_a_spending_limit_is_not_tried_again(status, kind):
    assert model_call.classify(_answers(status, _error(LIMIT, kind))) == ("balance", status)


async def test_both_routes_hand_the_code_on(client, monkeypatch):
    async def fail(*args, **kwargs):
        raise _answers(400, _error(LIMIT))
    monkeypatch.setattr("arslan.llm.adapter.LLMAdapter.chat", fail)
    made = await client.post("/api/v1/settings/provider-configs", json={
        "label": "Fixture", "provider": "anthropic", "model": "fixture", "base_url": "", "api_key": "synthetic-key-0000"})
    saved = await client.post(f"/api/v1/settings/provider-configs/{made.json()['id']}/test")
    typed = await client.post("/api/v1/settings/test-llm", json={       # a blank at the end goes, as when it is saved
        "provider": "anthropic", "model": "fixture", "base_url": "", "api_key": "synthetic-key-0000 "})
    assert saved.json()["code"] == typed.json()["code"] == "spend_limit"
