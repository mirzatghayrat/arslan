"""How a turn ends when a reply is cut, by the kind of reply, what set its limit and the money left (spend cap).

{text, thinking only, half a tool call, empty} x {the money, the work budget's tokens, the endpoint's own lower limit}
x {plenty left, about one closing answer left, less}: a real run_native turn on a priced model through a fake HTTP
endpoint. Each cell says how the turn ends, which reason it names, how many requests went, and that the total never
passes the cap. The reply uses up the limit it was sent (or, for the endpoint's own limit, ends at 16,384).
"""
import json
from dataclasses import replace

import httpx
import pytest

from arslan import execution_budget as eb
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.orchestrator import model_call, tool_loop

BASE, CAP, MODEL = "https://api.openai.com/v1", 3.0, "gpt-5.6-terra"
BIG = [{"role": "user", "content": "word " * 80_000}, {"role": "assistant", "content": "ok"}]   # ~100k tokens of history
CALL = {"id": "c", "type": "function", "function": {"name": "write_file", "arguments": '{"path": "a.md", "content": "x'}}
KINDS = {"text": {"content": "partial"}, "thinking": {"content": "", "reasoning_content": "t"},
         "half call": {"content": "", "tool_calls": [CALL]}, "empty": {"content": ""}}
LEFT = {"plenty": 1.4, "one closing": 0.7, "less": 0.3}      # before the first request; a closing answer is ~$0.32


def run_cell(monkeypatch, kind, cause, left):
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        first = len(bodies) == 1
        limit = body.get("max_tokens") or body.get("max_completion_tokens")
        message = KINDS[kind] if first else {"content": "answer"}
        out = (limit if cause != "endpoint" else 16_384) if first else 5
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **message},
                                                      "finish_reason": "length" if first else "stop"}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": out}})

    async def nap(_s):
        return None
    monkeypatch.setattr(model_call, "sleep", nap)
    adapter = LLMAdapter("openai", MODEL, api_key="k", base_url=BASE)
    adapter._provider = OpenAIProvider(model=MODEL, api_key="k", base_url=BASE,
                                       transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    budget = eb.run_budget(usd_cap=CAP)
    if cause == "tokens":
        budget.limits = replace(budget.limits, tokens=20_000)
    budget.usd = CAP - left

    async def tools():
        return [{"key": "write_file", "description": "write"}]

    async def go():
        with eb.scope(budget):
            return await tool_loop.run_native(system="S", user_content="task", history=list(BIG), emit=lambda e: None,
                                              on_chunk=lambda c: None, resolve_tools=tools)
    return go, bodies, budget


def _name(final):
    if final == "answer":
        return "answer"
    for word, name in (("spend cap", "spend"), ("dollar limit", "dollar"), ("work limit", "work"),
                       ("output limit", "output")):
        if word in final:
            return name
    return final[:40]


def expected(kind, cause, state):
    """(how it ends, requests sent). The money pays for a repeat only while a closing answer is affordable; the work
    budget's own cut is never repeated (as before the cap); the endpoint's own limit is repeated, not blamed on money."""
    if state == "less":
        return "dollar", 0                          # the first request is not sent: not even a closing answer
    if cause == "tokens":
        return "work", 1
    if cause == "money" and state == "one closing":
        return ("dollar" if kind == "half call" else "spend"), 1       # a half call is cut three times, then the stop
    return ("partialanswer" if kind == "text" else "answer"), 2


@pytest.mark.parametrize("cause", ["money", "tokens", "endpoint"])
@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("state", list(LEFT))
async def test_how_a_cut_turn_ends(monkeypatch, kind, cause, state):
    go, bodies, budget = run_cell(monkeypatch, kind, cause, LEFT[state])
    result = await go()
    assert (_name(result["final"]), len(bodies)) == expected(kind, cause, state), result["final"]
    assert budget.usd <= CAP + 1e-9                  # never past the cap
