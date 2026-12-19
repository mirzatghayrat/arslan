"""A reply cut off at the output limit, or empty, never loses the conversation and never ends as a made-up plan.

Both of a field run's turns, through the real websocket and turn path, the real Anthropic provider (streamed as
server-sent events, and not) and a fake HTTP transport: turn 1 (tool calls, then a cut while thinking), turn 2 (a
one-word message, cut while thinking). Every request of a turn carries the conversation, its tools and this turn's
tool calls; a call cut off is never run; nothing asks for ever; the user is told the plain fact.
"""
# ruff: noqa: F811, F401
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from server.db.models import ContextReceiptRecord
from server.orchestrator import arslan as arslan_mod
from server.orchestrator import tool_loop as tool_loop_mod
from server.orchestrator.turn_answer import CUT_NOTE, EMPTY_NOTE
from tests.server.test_continue_history_repro import (  # noqa: F401  (fixtures and helpers)
    ASK, PLAN, _clean, age, cut_reply, flat, make_client, rows, seen, send, text_reply)

MODEL = "claude-fable-5-2"


def tool_reply(name, args, call_id, *, cut=False, partial=None):
    return {"role": "assistant", "stop_reason": "max_tokens" if cut else "tool_use",
            "usage": {"input_tokens": 100, "output_tokens": 16384 if cut else 40},
            "content": [{"type": "thinking", "thinking": "", "signature": "sig"},
                        {"type": "tool_use", "id": call_id, "name": name, "input": args}], "_partial": partial}


def sse(reply):
    def event(kind, **body):
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **body})}\n\n"
    out = [event("message_start", message={"id": "m", "type": "message", "role": "assistant", "model": MODEL,
                                           "content": [], "stop_reason": None, "stop_sequence": None,
                                           "usage": {"input_tokens": reply["usage"]["input_tokens"], "output_tokens": 0}})]
    for i, block in enumerate(reply["content"]):
        kind = block["type"]
        start = {"type": kind, **({"thinking": ""} if kind == "thinking" else {"text": ""} if kind == "text" else
                                  {"id": block["id"], "name": block["name"], "input": {}})}
        out.append(event("content_block_start", index=i, content_block=start))
        if kind == "thinking":
            out.append(event("content_block_delta", index=i, delta={"type": "signature_delta", "signature": block["signature"]}))
        elif kind == "text":
            out.append(event("content_block_delta", index=i, delta={"type": "text_delta", "text": block["text"]}))
        else:
            partial = reply.get("_partial")
            out.append(event("content_block_delta", index=i, delta={
                "type": "input_json_delta", "partial_json": partial if partial is not None else json.dumps(block["input"])}))
        out.append(event("content_block_stop", index=i))
    out.append(event("message_delta", delta={"stop_reason": reply["stop_reason"], "stop_sequence": None},
                     usage={"output_tokens": reply["usage"]["output_tokens"]}))
    out.append(event("message_stop"))
    return "".join(out).encode()


class Provider:
    def __init__(self, replies, streamed):
        self.replies, self.streamed, self.bodies = list(replies), streamed, []

    def handler(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        reply = self.replies.pop(0) if self.replies else text_reply("(more)")
        if self.streamed and body.get("stream"):
            return httpx.Response(200, content=sse(reply), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={k: v for k, v in reply.items() if k != "_partial"})


class Tool:
    def __init__(self):
        self.ran = []

    async def execute(self, args):
        self.ran.append(dict(args))
        return {"ok": True, "text": f"done {args.get('tag')}"}


@pytest.fixture
def world(monkeypatch):
    read, write = Tool(), Tool()

    async def tools():
        return [{"key": "fixture_read", "description": "Reads."}, {"key": "fixture_write", "description": "Writes."}]
    monkeypatch.setattr(arslan_mod, "_arslan_tools", tools)
    monkeypatch.setattr(arslan_mod, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_read", read)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_write", write)

    def wire(replies, streamed):
        provider = Provider(replies, streamed)
        adapter = LLMAdapter("anthropic", MODEL, api_key="k")
        adapter._provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(provider.handler))
        monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)
        return provider
    return wire, read, write


def texts(body):
    return [t for _r, t in seen(body)]


def receipt_requests(client, cid):
    async def read():
        async with client.db_maker() as db:
            return [r.receipt.get("requests") for r in (await db.execute(
                select(ContextReceiptRecord).where(ContextReceiptRecord.conversation_id == cid)
                .order_by(ContextReceiptRecord.created_at))).scalars()]
    return client.portal.call(read)


def reply_of(frames):
    return "".join(f.get("content", "") for f in frames if f.get("type") == "stream_chunk") or next(
        (f.get("content") for f in frames if f.get("type") == "stream_end"), "")


@pytest.mark.parametrize("streamed", [False, True])
def test_turn_1_cut_while_thinking_after_tool_calls_asks_again_with_the_conversation(make_client, world, streamed):
    """The field's turn 1: two tool steps, then a request cut at the cap while thinking. It is asked again with the
    same tools and the same tool calls and results, plus a note; the tools that ran are not run again."""
    wire, read, write = world
    p = wire([tool_reply("fixture_read", {"tag": "a"}, "c1"), tool_reply("fixture_read", {"tag": "b"}, "c2"),
              cut_reply(), text_reply("整理好了。", out=30)], streamed)
    client = make_client()
    send(client, "cut-1", ASK)
    assert len(p.bodies) == 4 and read.ran == [{"tag": "a"}, {"tag": "b"}]
    again = p.bodies[3]
    assert again.get("tools") and len(again["tools"]) == len(p.bodies[2]["tools"])
    blob = json.dumps(again["messages"], ensure_ascii=False)
    assert blob.count("tool_result") == 2 and "done a" in blob and "done b" in blob     # this turn's work is there
    assert CUT_NOTE in blob
    assert [r for r in texts(p.bodies[2])] != [] and ASK in blob
    assert all(b.get("tools") for b in p.bodies)                           # no request without tools
    kinds = [(r["kind"], r["finish"]) for r in receipt_requests(client, "cut-1")[0]]
    assert kinds == [("normal", "tool_calls"), ("normal", "tool_calls"), ("normal", "length"), ("carried_on", "stop")]


@pytest.mark.parametrize("streamed", [False, True])
def test_turn_2_one_word_cut_while_thinking_keeps_turn_1_in_every_request(make_client, world, streamed):
    wire, *_ = world
    p = wire([text_reply(PLAN, out=900), cut_reply(), text_reply("好，开始。", out=20)], streamed)
    client = make_client()
    send(client, "cut-2", ASK)
    age(client, "cut-2", 1.5)
    send(client, "cut-2", "继续")
    for body in p.bodies[1:]:
        blob = json.dumps(body["messages"], ensure_ascii=False)
        assert ASK in blob and "回一句继续我就做" in blob and body.get("tools")      # every request of turn 2
    assert CUT_NOTE in json.dumps(p.bodies[2]["messages"], ensure_ascii=False)
    kinds = [(r["kind"], r["finish"], r["history"]) for r in receipt_requests(client, "cut-2")[-1]]
    assert kinds == [("normal", "length", 2), ("carried_on", "stop", 2)]
    limits = {r["output_limit"] for r in receipt_requests(client, "cut-2")[-1]}
    assert limits == {p.bodies[1]["max_tokens"]}            # the limit that was sent, not a configured one


def test_a_one_word_message_whose_first_reply_is_empty_is_asked_again_with_turn_1(make_client, world):
    wire, *_ = world
    empty = {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 3}, "content": []}
    p = wire([text_reply(PLAN), empty, text_reply("好。", out=5)], False)
    client = make_client()
    send(client, "cut-3", ASK)
    send(client, "cut-3", "继续")
    assert len(p.bodies) == 3
    assert ASK in json.dumps(p.bodies[2]["messages"], ensure_ascii=False) and EMPTY_NOTE in json.dumps(p.bodies[2]["messages"], ensure_ascii=False)


@pytest.mark.parametrize("streamed", [False, True])
def test_a_tool_call_cut_in_the_middle_of_writing_is_never_run(make_client, world, streamed):
    wire, read, write = world
    cut = tool_reply("fixture_write", {"tag": "half", "content": "half of a long fil"}, "w1", cut=True,
                     partial='{"tag": "half", "content": "half of a long fil')
    p = wire([cut, text_reply("我分几次写。", out=20)], streamed)
    client = make_client()
    send(client, "cut-4", ASK)
    assert write.ran == []                                           # half an argument never reaches a tool
    assert len(p.bodies) == 2 and p.bodies[1]["messages"] != p.bodies[0]["messages"]      # never the same request again
    assert "nothing was executed" in json.dumps(p.bodies[1]["messages"], ensure_ascii=False)
    assert p.bodies[1].get("tools")


def test_a_cut_that_stays_cut_asks_at_most_twice_then_says_what_happened(make_client, world):
    wire, read, write = world
    p = wire([text_reply(PLAN), tool_reply("fixture_read", {"tag": "a"}, "c1"), cut_reply(), cut_reply(), cut_reply(),
              cut_reply()], False)
    client = make_client()
    send(client, "cut-5", ASK)
    age(client, "cut-5", 1.5)
    send(client, "cut-5", "继续")
    assert len(p.bodies) == 1 + 1 + 3 and read.ran == [{"tag": "a"}]      # 2 asks again, none more; the tool ran once
    stored = [c for _i, role, c in rows(client, "cut-5") if role == "arslan"][-1]
    assert "cut off at the output limit" in stored and "continue" in stored.lower()
    assert "earlier question" not in stored and "reply 继续" not in stored
    assert all(ASK in json.dumps(b["messages"], ensure_ascii=False) for b in p.bodies[1:])
    # and answering it works: the next turn carries the whole conversation, the message included
    wire_again = wire([text_reply("继续做了。", out=10)], False)
    send(client, "cut-5", "continue")
    assert "cut off at the output limit" in json.dumps(wire_again.bodies[0]["messages"], ensure_ascii=False)
    assert ASK in json.dumps(wire_again.bodies[0]["messages"], ensure_ascii=False)


def test_no_model_request_of_a_turn_is_built_without_the_conversation():
    """Where the answer path asks a model for the user's turn, the conversation goes with it. A literal empty history
    is refused here; the places that are not the user's turn (memory notes, titles, judges, a goal's checks) pass
    their own arguments and do not use this literal."""
    root = Path(__file__).resolve().parents[2] / "server"
    allowed: dict[str, str] = {}      # none: "file:line" -> reason
    found = [f"{path.relative_to(root.parent)}:{n}" for path in root.rglob("*.py")
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if re.search(r"\bhistory\s*=\s*(\[\]|\(\)|None)\s*[,)]", line)
             and "def " not in line and "orchestrator" in str(path)]
    assert [f for f in found if f not in allowed] == [], found


def test_the_honest_message_names_the_step_and_the_files_in_every_locale():
    from server.services import runtime_messages
    for locale in ("en", "zh", "ja", "es", "de", "fr"):
        saved = runtime_messages.render("cut_off_saved", locale, step="STEP", files="a.txt")
        unsaved = runtime_messages.render("cut_off_unsaved", locale, step="STEP")
        assert "STEP" in saved and "a.txt" in saved and "STEP" in unsaved and "{" not in saved + unsaved


def openai_reply(content="", calls=None, finish="stop"):
    message = {"role": "assistant", "content": content or None}
    if calls:
        message["tool_calls"] = [{"id": "w1", "type": "function", "function": {"name": name, "arguments": args}}
                                 for name, args in calls]
    return {"id": "x", "object": "chat.completion", "model": "m", "usage": {"prompt_tokens": 9, "completion_tokens": 9},
            "choices": [{"index": 0, "message": message, "finish_reason": finish}]}


def test_openai_style_provider_a_cut_call_is_never_run_and_a_cut_empty_reply_asks_again(make_client, monkeypatch):
    from arslan.llm.providers.openai_provider import OpenAIProvider
    write, bodies = Tool(), []
    replies = [openai_reply(calls=[("fixture_write", '{"tag": "half", "content": "half of a lo')], finish="length"),
               openai_reply(finish="length"), openai_reply("我分几次写。")]

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))

    async def tools():
        return [{"key": "fixture_write", "description": "Writes."}]
    monkeypatch.setattr(arslan_mod, "_arslan_tools", tools)
    monkeypatch.setattr(arslan_mod, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_write", write)
    adapter = LLMAdapter("openai", "gpt-5.6-terra", api_key="k", base_url="https://api.openai.com/v1")
    adapter._provider = OpenAIProvider("gpt-5.6-terra", api_key="k", base_url="https://api.openai.com/v1",
                                       transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)
    client = make_client()
    send(client, "cut-6", ASK)
    assert write.ran == [] and len(bodies) == 3
    assert all(b.get("tools") and ASK in json.dumps(b["messages"], ensure_ascii=False) for b in bodies)
    assert CUT_NOTE in json.dumps(bodies[2]["messages"], ensure_ascii=False)


def test_the_salvage_that_remains_carries_the_conversation(make_client, world):
    """A short promise three times in a row ends in the plain-answer salvage; it carries turn 1, and the receipt
    says which request was the salvage and how much history it had."""
    wire, *_ = world
    stub = text_reply("好的，我这就去搜索。", out=30)
    p = wire([text_reply(PLAN), stub, stub, stub, text_reply("这是结果。", out=20)], False)
    client = make_client()
    send(client, "cut-7", ASK)
    send(client, "cut-7", "继续")
    last = p.bodies[-1]
    assert not last.get("tools") and ASK in json.dumps(last["messages"], ensure_ascii=False)
    kinds = [(r["kind"], r["history"]) for r in receipt_requests(client, "cut-7")[-1]]
    assert kinds[-1] == ("salvage", 2) and all(h == 2 for _k, h in kinds)


def test_files_written_before_the_cut_are_named():
    from server.orchestrator.turn_answer import _written_files
    trace = [{"tool": "write_file", "args": {"path": "a.csv"}, "result": {"ok": True}},
             {"tool": "write_file", "args": {"path": "b.csv"}, "result": {"ok": False}},
             {"tool": "edit_file", "args": {"path": "a.csv"}, "result": {"ok": True}}]
    assert _written_files(trace) == ["a.csv"]
