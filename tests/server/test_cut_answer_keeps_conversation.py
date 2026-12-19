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


def _not_the_turn():
    """The model calls made around a turn that are not the turn's own request, each with a prompt of its own and its
    own input, so the earlier messages do not go with them. Anything else that reaches the transport of a turn is
    held to the rule (Guard)."""
    from server.orchestrator import promise_guard
    from server.services import goal_command
    from server.services import (classifier, ingest, judgment, lessons, proactive_diagnosis, project_drafter,
                                 project_retro, titler, turn_facts)
    return {
        "titler": (titler._SYSTEM, "names a chat from its first message"),
        "judgment": (judgment._SYSTEM, "the router's yes/no judgments on one reading"),
        "turn_facts": (turn_facts._SYSTEM, "the router's facts about one message"),
        "classifier": (classifier._SYSTEM, "classifies one input"),
        "lessons detour": (lessons._DETOUR_SYSTEM, "writes a lesson from a finished turn's trace"),
        "ingest describe": (ingest._DESCRIBE_SYSTEM, "describes one attachment"),
        "promise_guard": (promise_guard._CORRECTION_SYS, "writes one product notice in the user's language"),
        "proactive_diagnosis": (proactive_diagnosis.SYSTEM, "diagnoses a background signal"),
        "project_drafter": (project_drafter._SYSTEM, "drafts a project from a brief"),
        "project_retro": (project_retro._SYSTEM, "writes a project's retrospective"),
        # inline prompts (their text is in the code, so the first words are matched here)
        "goal judge": ("Assess only the stated non-critical criterion.",
                       "judges one criterion of a finished job's output; it acts for the job, not for a chat turn"),
        "goal blocked step": ("This goal is blocked: its checks made no progress.",
                              "writes the one unblock step for a blocked goal from its objective and unmet checks"),
        "goal draft": (goal_command.DRAFT_SYSTEM, "drafts a goal's checks from its objective, before any turn exists"),
    }


class Guard:
    """The rule, at the fake transport: once a request of the conversation carried the first message, every later
    request that is the turn's own carries it too (whatever the request is: a step, a salvage, a repeat). A request
    that is not the turn's own must be one of `_not_the_turn`, named; any other request that lacks the history is a
    violation, so a new caller that passes none fails here, not in a text search for `history=[]`."""

    def __init__(self, first=ASK[:30]):
        self.first, self.armed, self.violations, self.requests = first, False, [], 0

    def check(self, body):
        blob = json.dumps(body, ensure_ascii=False)
        self.requests += 1
        if any(system[:40] in blob for system, _why in _not_the_turn().values()):
            return
        if self.first in blob:
            self.armed = True
        elif self.armed:
            self.violations.append(f"request {self.requests} carried no earlier messages")


class Provider:
    def __init__(self, replies, streamed):
        self.replies, self.streamed, self.bodies, self.guard = list(replies), streamed, [], Guard()

    def handler(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        self.guard.check(body)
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
    read, write, providers = Tool(), Tool(), []

    async def tools():
        return [{"key": "fixture_read", "description": "Reads."}, {"key": "fixture_write", "description": "Writes."}]
    monkeypatch.setattr(arslan_mod, "_arslan_tools", tools)
    monkeypatch.setattr(arslan_mod, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_read", read)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_write", write)

    def wire(replies, streamed):
        provider = Provider(replies, streamed)
        providers.append(provider)
        adapter = LLMAdapter("anthropic", MODEL, api_key="k")
        adapter._provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(provider.handler))
        monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)
        return provider
    yield wire, read, write
    for provider in providers:        # the rule, over every request of every test that used the world
        assert provider.guard.violations == [], provider.guard.violations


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


def test_a_cut_asked_again_with_a_lower_effort_and_cut_again_says_what_happened(make_client, world):
    """Cut twice in a row: one repeat that really differs from the first request (asserted at the transport: the
    effort is lowered for it alone), then the plain message. No third request, none without the history or the tools,
    no salvage, no made-up ending; the message names the request that is open (not "继续") and what to answer."""
    wire, read, write = world
    p = wire([text_reply(PLAN), tool_reply("fixture_read", {"tag": "a"}, "c1"), cut_reply(), cut_reply(),
              text_reply("never asked")], False)
    client = make_client()
    send(client, "cut-5", ASK)
    age(client, "cut-5", 1.5)
    send(client, "cut-5", "继续")
    assert len(p.bodies) == 1 + 3 and read.ran == [{"tag": "a"}]      # one repeat, no more; the tool ran once
    cut, repeat = p.bodies[2], p.bodies[3]
    assert "output_config" not in cut and repeat["output_config"] == {"effort": "low"}     # only the repeat
    assert [k for k in cut if k not in ("messages", "output_config")] == [k for k in repeat if k not in ("messages", "output_config")]
    assert cut["system"] == repeat["system"] and cut["tools"] == repeat["tools"] and cut["max_tokens"] == repeat["max_tokens"]
    assert CUT_NOTE in json.dumps(repeat["messages"], ensure_ascii=False) and CUT_NOTE not in json.dumps(cut["messages"])
    assert ASK in json.dumps(repeat["messages"], ensure_ascii=False)                 # and the conversation
    assert all(b.get("tools") for b in p.bodies)
    stored = [c for _i, role, c in rows(client, "cut-5") if role == "arslan"][-1]
    assert "cut off at the model’s output limit" in stored and "Reply “continue”" in stored
    assert "no setting" in stored and ASK[:30] not in stored and "继续" not in stored      # the request is never quoted
    assert "earlier question" not in stored and "reply 继续" not in stored
    receipt = receipt_requests(client, "cut-5")[-1]
    assert [(r["kind"], r["finish"], r["effort"]) for r in receipt] == [
        ("normal", "tool_calls", None), ("normal", "length", None), ("carried_on", "length", "low")]
    # and answering it works because the next request carries the whole conversation, not because of what the
    # message says: continue -> cut -> message -> continue -> done
    again = wire([cut_reply(), cut_reply()], False)
    send(client, "cut-5", "continue")
    assert ASK[:30] in json.dumps(again.bodies[0]["messages"], ensure_ascii=False)
    assert "cut off at the model’s output limit" in json.dumps(again.bodies[0]["messages"], ensure_ascii=False)
    done = wire([text_reply("继续做了。", out=10)], False)
    send(client, "cut-5", "continue")
    assert ASK[:30] in json.dumps(done.bodies[0]["messages"], ensure_ascii=False)
    assert [c for _i, role, c in rows(client, "cut-5") if role == "arslan"][-1] == "继续做了。"


def test_an_empty_reply_twice_is_asked_twice_then_says_so_with_no_salvage(make_client, world):
    wire, *_ = world
    empty = {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 3}, "content": []}
    p = wire([text_reply(PLAN), empty, empty, empty, text_reply("never", out=5)], False)
    client = make_client()
    send(client, "cut-5b", ASK)
    send(client, "cut-5b", "继续")
    assert len(p.bodies) == 4 and all(b.get("tools") for b in p.bodies)        # 2 repeats, unchanged, no third request
    assert all("output_config" not in b for b in p.bodies)
    stored = [c for _i, role, c in rows(client, "cut-5b") if role == "arslan"][-1]
    assert "came back empty" in stored and ASK[:30] not in stored and "no setting" not in stored


def test_the_guard_flags_a_request_without_the_history_and_the_named_calls_exist():
    """The rule is checked at the transport: a request that does not carry the first message, whatever built it
    (`history=None`, a variable, a new caller), is a violation; the calls that are not the turn's own are the named
    few in `_not_the_turn`, each found by its own prompt."""
    guard = Guard(first="FIRST")
    guard.check({"messages": [{"role": "user", "content": "FIRST"}]})
    guard.check({"messages": [{"role": "user", "content": "FIRST"}, {"role": "assistant", "content": "x"}]})
    assert guard.violations == []
    guard.check({"messages": [{"role": "user", "content": "only the salvage question"}]})
    assert guard.violations == ["request 3 carried no earlier messages"]
    named = _not_the_turn()
    guard.check({"system": next(iter(named.values()))[0], "messages": [{"role": "user", "content": "a title please"}]})
    assert len(guard.violations) == 1 and all(why for _system, why in named.values())


def test_the_message_says_only_what_is_certain_in_every_locale():
    from server.services import runtime_messages
    for locale in ("en", "zh", "ja", "es", "de", "fr"):
        parts = [runtime_messages.render(key, locale, step="STEP", files="a.txt") for key in (
            "cut_off_cut", "cut_off_clamp", "cut_off_empty", "cut_off_declined", "cut_off_window", "cut_off_step",
            "cut_off_files", "cut_off_limit", "cut_off_go", "cut_off_tail")]
        assert "STEP" in parts[5] and "a.txt" in parts[6] and "{" not in "".join(parts) and len(set(parts)) == len(parts)


def openai_reply(content="", calls=None, finish="stop"):
    message = {"role": "assistant", "content": content or None}
    if calls:
        message["tool_calls"] = [{"id": "w1", "type": "function", "function": {"name": name, "arguments": args}}
                                 for name, args in calls]
    return {"id": "x", "object": "chat.completion", "model": "m", "usage": {"prompt_tokens": 9, "completion_tokens": 9},
            "choices": [{"index": 0, "message": message, "finish_reason": finish}]}


def test_openai_style_provider_a_cut_call_is_never_run_and_a_cut_empty_reply_with_no_change_is_not_asked_again(
        make_client, monkeypatch):
    """No effort switch here and the limit is already the model's documented one, so a repeat would only cut at the
    same place: the second reply is not asked again; the user is told, and what to answer works."""
    from arslan.llm.providers.openai_provider import OpenAIProvider
    write, bodies, guard = Tool(), [], Guard()
    replies = [openai_reply(calls=[("fixture_write", '{"tag": "half", "content": "half of a lo')], finish="length"),
               openai_reply(finish="length"), openai_reply("never asked")]

    def handler(request):
        bodies.append(json.loads(request.content))
        guard.check(bodies[-1])
        return httpx.Response(200, json=replies.pop(0))

    async def tools():
        return [{"key": "fixture_write", "description": "Writes."}]
    monkeypatch.setattr(arslan_mod, "_arslan_tools", tools)
    monkeypatch.setattr(arslan_mod, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_write", write)
    adapter = LLMAdapter("openai", "gpt-5.6-terra", api_key="k", base_url="https://api.openai.com/v1")
    adapter._provider = OpenAIProvider("gpt-5.6-terra", api_key="k", base_url="https://api.openai.com/v1",
                                       transport=httpx.MockTransport(handler))
    assert not adapter.lowers_effort()
    monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)
    client = make_client()
    send(client, "cut-6", ASK)
    assert write.ran == [] and len(bodies) == 2 and len(replies) == 1
    assert all(b.get("tools") and ASK in json.dumps(b["messages"], ensure_ascii=False) for b in bodies)
    stored = [c for _i, role, c in rows(client, "cut-6") if role == "arslan"][-1]
    assert "output limit" in stored and "no setting" in stored and "Reply “continue”" in stored
    assert guard.violations == []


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
    assert kinds[-1] == ("salvage_plain", 2) and all(h == 2 for _k, h in kinds)


def test_files_written_before_the_cut_are_named():
    from server.orchestrator.turn_answer import _written_files
    trace = [{"tool": "write_file", "args": {"path": "a.csv"}, "result": {"ok": True}},
             {"tool": "write_file", "args": {"path": "b.csv"}, "result": {"ok": False}},
             {"tool": "edit_file", "args": {"path": "a.csv"}, "result": {"ok": True}}]
    assert _written_files(trace) == ["a.csv"]


def cut_text_reply(text):
    return {"role": "assistant", "stop_reason": "max_tokens", "usage": {"input_tokens": 900, "output_tokens": 16384},
            "content": [{"type": "text", "text": text}]}


def last_answer(client, cid):
    return [c for _i, role, c in rows(client, cid) if role == "arslan"][-1]


@pytest.mark.parametrize("streamed", [False, True])
def test_text_shown_and_then_cut_at_the_limit_is_told_not_to_be_finished(make_client, world, streamed):
    """The continuations are used up and the answer is still cut: what the user read is not left looking finished."""
    wire, *_ = world
    p = wire([cut_text_reply("第一部分。"), cut_text_reply("第二部分。"), cut_text_reply("第三部分。"),
              text_reply("never")], streamed)
    client = make_client()
    frames = send(client, "cut-9", ASK)
    said = last_answer(client, "cut-9")
    assert len(p.bodies) == 3 and "第一部分" in said and "第三部分" in said
    assert said.rstrip().endswith("Reply “continue” for the rest.") and "not finished" in said
    shown = "".join(f.get("content", "") for f in frames if f.get("type") == "stream_chunk") or said
    assert "not finished" in shown                                    # what went out to the window says it too
    nxt = wire([text_reply("接着写。", out=10)], False)
    send(client, "cut-9", "continue")
    assert ASK in json.dumps(nxt.bodies[0]["messages"], ensure_ascii=False) and "not finished" in json.dumps(
        nxt.bodies[0]["messages"], ensure_ascii=False)


def gemini_reply(calls=None, text="", finish="STOP"):
    parts = ([{"text": text}] if text else []) + [{"functionCall": {"name": n, "args": a}} for n, a in calls or ()]
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": finish}],
            "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 9}}


@pytest.mark.parametrize("streamed", [False, True])
def test_gemini_a_cut_call_is_never_run_whether_the_reply_came_whole_or_streamed(make_client, monkeypatch, streamed):
    base = "" if streamed else "https://gemini.example.com/v1beta"          # only Google's own host streams
    """Gemini sends a function call's arguments as one object, so a call cut at the limit can look complete: the
    finish reason (MAX_TOKENS) is what says it is not, and a reply with that reason runs none of its calls."""
    from arslan.llm.providers.gemini_provider import GeminiProvider
    write, bodies, guard = Tool(), [], Guard()
    cut = gemini_reply(calls=[("fixture_write", {"tag": "half", "content": "half of a long fil"})], finish="MAX_TOKENS")
    replies = [cut, gemini_reply(text="我分几次写。")]

    def handler(request):
        bodies.append(json.loads(request.content))
        guard.check(bodies[-1])
        reply = replies.pop(0)
        if request.url.path.endswith(":streamGenerateContent"):
            return httpx.Response(200, content=f"data: {json.dumps(reply)}\n\n".encode(),
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=reply)

    async def tools():
        return [{"key": "fixture_write", "description": "Writes."}]
    monkeypatch.setattr(arslan_mod, "_arslan_tools", tools)
    monkeypatch.setattr(arslan_mod, "_callable_tools", tools)
    monkeypatch.setitem(tool_loop_mod.EXECUTORS, "fixture_write", write)
    adapter = LLMAdapter("gemini", "gemini-3.6-flash", api_key="k")
    adapter._provider = GeminiProvider("gemini-3.6-flash", api_key="k", base_url=base,
                                       transport=httpx.MockTransport(handler))
    assert adapter._provider.streams_tool_calls() is streamed
    monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)
    client = make_client()
    send(client, "cut-10", ASK)
    assert write.ran == [] and len(bodies) == 2 and guard.violations == []
    assert "nothing was executed" in json.dumps(bodies[1], ensure_ascii=False)
    assert last_answer(client, "cut-10").startswith("我分几次写。") and "output_truncated" in last_answer(client, "cut-10")


def test_the_receipt_of_model_requests_is_never_served_to_the_app(make_client, world):
    wire, *_ = world
    wire([text_reply(PLAN)], False)
    client = make_client()
    send(client, "cut-11", ASK)
    assert receipt_requests(client, "cut-11")[0]                   # the host kept it
    served = client.get("/api/v1/conversations/cut-11/context/receipts")
    assert served.status_code == 200 and served.json()
    assert all("requests" not in item["receipt"] for item in served.json())


def test_a_receipt_note_costs_one_small_write_and_only_where_a_receipt_exists(monkeypatch):
    """note_request writes only on the turn's own receipt: a temporary chat, a helper and a background job hold none
    (no receipt is written for them), so it returns before touching the database."""
    import asyncio
    from types import SimpleNamespace
    from server.services import personal_context

    used = []

    def never():
        used.append("db")
        raise RuntimeError("the database was used")        # note_request swallows errors: the record is the proof
    monkeypatch.setattr(personal_context.db_session, "AsyncSessionLocal", never)
    temporary = SimpleNamespace(temporary=True, conversation_id="c", task_id="t", no_memory=False)
    monkeypatch.setattr(personal_context, "current", lambda: temporary)

    async def go():
        assert await personal_context.record(SimpleNamespace(receipt=None)) is None       # a temporary chat: no receipt
        await personal_context.note_request(history=2, finish="stop", kind="normal", output_limit=1, effort=None)
    asyncio.run(go())
    monkeypatch.setattr(personal_context, "current", lambda: None)          # a helper or job with no context
    asyncio.run(personal_context.note_request(history=2, finish="stop", kind="normal"))
    assert used == []


def test_only_claude_five_on_anthropics_host_takes_one_request_at_lower_effort():
    kinds = {("claude-fable-5-2", ""): True, ("claude-opus-5-5", ""): True, ("claude-sonnet-5-5", ""): True,
             ("claude-sonnet-4-6", ""): False, ("claude-fable-5-2", "https://proxy.example.com/v1"): False}
    for (model, base), expected in kinds.items():
        assert AnthropicProvider(model, api_key="k", base_url=base).lowers_effort() is expected, (model, base)


def test_what_the_repeat_changes_is_a_raised_limit_then_lower_effort_then_nothing():
    from types import SimpleNamespace
    from server.orchestrator.model_call import TurnRecovery
    from server.orchestrator.model_step import repeat_change

    def adapter(effort, ceiling=100000, streamed=50000):
        return SimpleNamespace(_provider=SimpleNamespace(output_ceiling=ceiling, streamed_max_tokens=streamed),
                               lowers_effort=lambda: effort)
    from arslan.llm import output_fallback
    sent_low, at_top = TurnRecovery(), TurnRecovery()
    output_fallback.track()["limit"] = 20000
    assert repeat_change(adapter(False), sent_low) == {"max_tokens": 100000}         # sent below what the endpoint takes
    output_fallback.track()["limit"] = 100000
    assert repeat_change(adapter(True), at_top) == {"effort": "low"}                 # at the top: lower effort instead
    assert repeat_change(adapter(False), at_top) is None                             # neither: no repeat
    at_top.effort_lowered = True
    assert repeat_change(adapter(True), at_top) is None                              # it was lowered once already


def _stop(reply, reason):
    return {**reply, "stop_reason": reason}


def test_a_cut_reply_holding_tool_call_text_is_never_salvaged_and_says_it_is_not_finished(make_client, world):
    wire, *_ = world
    # out=2000: six replies of a dear model at 16,384 would meet the $10 spend cap here, and the turn would say so
    cut = _stop(text_reply('{"tool": "web_search", "args": {"q": "x"}}', out=2000), "max_tokens")
    p = wire([text_reply(PLAN), cut, cut, cut, cut, cut], False)
    client = make_client()
    send(client, "cut-9", ASK)
    send(client, "cut-9", "继续")
    assert all(b.get("tools") for b in p.bodies)                         # no tool-less salvage request
    receipt = receipt_requests(client, "cut-9")[-1]
    assert not any(r["kind"].startswith("salvage") for r in receipt)
    stored = [c for _i, role, c in rows(client, "cut-9") if role == "arslan"][-1]
    assert "output limit" in stored and "web_search" not in stored


@pytest.mark.parametrize("streamed", [False, True])
def test_a_reply_that_filled_the_context_window_runs_no_call_and_is_not_asked_again_unchanged(make_client, world, streamed):
    wire, read, write = world
    full = tool_reply("fixture_write", {"tag": "half", "content": "x"}, "w1")
    full["stop_reason"] = "model_context_window_exceeded"
    p = wire([full, text_reply("never", out=5)], streamed)
    client = make_client()
    send(client, "cut-10", ASK)
    assert write.ran == [] and len(p.bodies) == 1
    stored = [c for _i, role, c in rows(client, "cut-10") if role == "arslan"][-1]
    assert "too long for this model" in stored and "Reply “continue”" in stored


def test_a_refusal_is_not_repeated_and_the_user_is_told_the_model_declined(make_client, world):
    wire, *_ = world
    refused = {"role": "assistant", "stop_reason": "refusal", "usage": {"input_tokens": 9, "output_tokens": 0}, "content": []}
    p = wire([refused, text_reply("never", out=5)], False)
    client = make_client()
    send(client, "cut-11", ASK)
    assert len(p.bodies) == 1
    assert "declined" in [c for _i, role, c in rows(client, "cut-11") if role == "arslan"][-1]


def test_after_a_refused_cap_the_repeat_is_never_the_same_limit_again():
    from types import SimpleNamespace
    from arslan.llm import output_fallback
    from server.orchestrator.model_call import TurnRecovery
    from server.orchestrator.model_step import repeat_change
    adapter = SimpleNamespace(_provider=SimpleNamespace(output_ceiling=100000, streamed_max_tokens=50000),
                              lowers_effort=lambda: False)
    output_fallback.track()["limit"] = output_fallback.REFUSED_CAP_FALLBACK
    assert repeat_change(adapter, TurnRecovery()) is None


def test_the_findings_salvage_carries_the_conversation_and_is_named_in_the_receipt(make_client, world):
    wire, *_ = world
    stub = text_reply("好的，我这就去搜索。", out=30)
    p = wire([text_reply(PLAN), tool_reply("fixture_read", {"tag": "a"}, "c1"), stub, stub, stub,
              text_reply("这是结果。", out=20)], False)
    client = make_client()
    send(client, "cut-12", ASK)
    send(client, "cut-12", "继续")
    last = p.bodies[-1]
    assert not last.get("tools") and ASK in json.dumps(last["messages"], ensure_ascii=False)
    kinds = [(r["kind"], r["history"]) for r in receipt_requests(client, "cut-12")[-1]]
    assert kinds[-1] == ("salvage_findings", 2)


def test_a_salvage_that_is_itself_cut_is_not_left_looking_finished(make_client, world):
    wire, *_ = world
    stub = text_reply("好的，我这就去搜索。", out=30)
    wire([text_reply(PLAN), stub, stub, stub, cut_text_reply("这是结果的前半")], False)
    client = make_client()
    send(client, "cut-13", ASK)
    send(client, "cut-13", "继续")
    stored = [c for _i, role, c in rows(client, "cut-13") if role == "arslan"][-1]
    assert stored.startswith("这是结果的前半") and "not finished" in stored


def test_a_continuation_that_holds_a_call_is_dropped_and_the_answer_is_not_finished(make_client, world):
    wire, read, write = world
    call = tool_reply("fixture_write", {"tag": "x", "content": "y"}, "w9")
    wire([cut_text_reply("第一段"), call], False)
    client = make_client()
    send(client, "cut-14", ASK)
    assert write.ran == []
    stored = [c for _i, role, c in rows(client, "cut-14") if role == "arslan"][-1]
    assert stored.startswith("第一段") and "not finished" in stored


@pytest.mark.parametrize("streamed", [False, True])
def test_an_empty_reply_that_filled_the_window_is_not_asked_again(make_client, world, streamed):
    wire, *_ = world
    full = {"role": "assistant", "stop_reason": "model_context_window_exceeded",
            "usage": {"input_tokens": 190000, "output_tokens": 0}, "content": []}
    p = wire([full, text_reply("never", out=5)], streamed)
    client = make_client()
    send(client, "cut-15", ASK)
    assert len(p.bodies) == 1
    stored = [c for _i, role, c in rows(client, "cut-15") if role == "arslan"][-1]
    assert "too long for this model" in stored and "Reply “continue”" in stored


def test_a_streamed_half_call_cut_by_the_window_never_runs(make_client, world):
    wire, read, write = world
    half = tool_reply("fixture_write", {"tag": "half", "content": "hal"}, "w2", partial='{"tag": "half", "content": "hal')
    half["stop_reason"] = "model_context_window_exceeded"
    p = wire([half, text_reply("never", out=5)], True)
    client = make_client()
    send(client, "cut-16", ASK)
    assert write.ran == [] and len(p.bodies) == 1


def test_the_lower_effort_is_on_the_repeat_alone(make_client, world):
    wire, read, write = world
    p = wire([text_reply(PLAN), cut_reply(), tool_reply("fixture_read", {"tag": "a"}, "c1"),
              text_reply("Done.", out=10)], False)
    client = make_client()
    send(client, "cut-17", ASK)
    send(client, "cut-17", "继续")
    efforts = [b.get("output_config") for b in p.bodies]
    assert efforts == [None, None, {"effort": "low"}, None]          # the step after the repeat is back to the default


def test_a_cut_made_by_the_money_says_the_spend_cap_and_not_the_output_limit(make_client, world):
    """Replies of a dear model that each use 16,384 tokens meet the $10 cap; the cut that follows is the money's."""
    wire, *_ = world
    cut = _stop(text_reply('{"tool": "web_search", "args": {"q": "x"}}', out=16384), "max_tokens")
    wire([text_reply(PLAN), cut, cut, cut, cut, cut], False)
    client = make_client()
    send(client, "cut-9", ASK)
    send(client, "cut-9", "继续")
    stored = [c for _i, role, c in rows(client, "cut-9") if role == "arslan"][-1]
    assert "spend cap" in stored and "Dollar limit per task" in stored and "output limit" not in stored
