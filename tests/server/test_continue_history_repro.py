"""Does a one-word second message ("继续") reach the model with the
first turn's two messages? Real websocket, real turn path, real Anthropic provider; only the HTTP transport is fake.

What it records per run: every request body the fake provider got, split into system / tools / messages.
Run with  ARSLAN_SECRET_KEY=ci-secret .venv/bin/python -m pytest -q -p no:cacheprovider tests/server/test_continue_history_repro.py -s
"""
from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from arslan.context_budget import estimate_tokens
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.anthropic_provider import AnthropicProvider
from server.db.companion_models import MemoryEntry
from server.db.models import ArslanMessage
from server.orchestrator import tool_loop as tool_loop_mod
from server.services import approvals, run_registry, steering, turn_journal
from tests.server.conftest import build_ws_client
from tests.server.memory_seed import add_manual_fact
from tests.server.test_run_command_confirm_flow import _collect_until

MODEL = "claude-fable-5-2"
ASK = "请帮我把下载文件夹里的发票按月份整理成表格，要求列：日期、金额、商家。（背景见下，共六点）" + "第一点到第六点的要求都写清楚了。" * 30
PLAN = "计划：1 读文件夹 2 提取 3 汇总。回一句继续我就做"
MEMORIES = [
    "Synthetic: when the user sends pictures one after another they say 继续 after each one",
    "Synthetic: the user types 继续 to mean send the next picture in the series",
    "Synthetic: 继续 after a screenshot means keep going with the same screenshot series",
    "Synthetic: a one-word 继续 is the user's picture-series habit, not a task",
    "Synthetic: the user likes tea",
]


def text_reply(text, out=50, thinking=False):
    content = ([{"type": "thinking", "thinking": "", "signature": "sig"}] if thinking else [])
    content.append({"type": "text", "text": text}) if text else None
    return {"role": "assistant", "stop_reason": "end_turn", "usage": {"input_tokens": 1000, "output_tokens": out},
            "content": content}


@pytest.fixture(autouse=True)
def _clean():
    def reset():
        for d in (run_registry._tasks, run_registry._by_conversation, run_registry._sinks, run_registry._recorders):
            d.clear()
        turn_journal._active.clear()
        approvals._reset_for_tests()
        steering._open.clear()
        steering._taken.clear()
    reset()
    yield
    reset()


class Provider:
    def __init__(self, replies):
        self.replies, self.bodies = list(replies), []

    def handler(self, request):
        self.bodies.append(json.loads(request.content))
        reply = self.replies.pop(0) if self.replies else text_reply("(default)")
        return httpx.Response(200, json=reply)


def wire(monkeypatch, provider):
    adapter = LLMAdapter("anthropic", MODEL, api_key="k")
    adapter._provider = AnthropicProvider(MODEL, api_key="k", transport=httpx.MockTransport(provider.handler))
    monkeypatch.setattr(tool_loop_mod, "_get_adapter", lambda: adapter)


def flat(content):
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else
                   json.dumps(b, ensure_ascii=False) for b in content)


def seen(body):
    """(role, text) of every message of a request body."""
    return [(m["role"], flat(m["content"])) for m in body["messages"]]


def sizes(body):
    system = body.get("system")
    return {"system": estimate_tokens(json.dumps(system, ensure_ascii=False)),
            "tools": estimate_tokens(json.dumps(body.get("tools") or [], ensure_ascii=False)),
            "messages": estimate_tokens(json.dumps(body["messages"], ensure_ascii=False)), "n_msgs": len(body["messages"]),
            "n_tools": len(body.get("tools") or [])}


def send(client, cid, text, *, extra=None):
    with client.websocket_connect(f"/ws/arslan/{cid}") as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "content": text, **(extra or {})})
        return _collect_until(ws, "stream_end", max_frames=200)


def rows(client, cid):
    async def read():
        async with client.db_maker() as db:
            return [(r.id, r.role, r.content) for r in (await db.execute(
                select(ArslanMessage).where(ArslanMessage.conversation_id == cid).order_by(ArslanMessage.id))).scalars()]
    return client.portal.call(read)


def age(client, cid, hours):
    async def go():
        async with client.db_maker() as db:
            for r in (await db.execute(select(ArslanMessage).where(ArslanMessage.conversation_id == cid))).scalars():
                if r.timestamp is not None:
                    r.timestamp = r.timestamp - timedelta(hours=hours)
            await db.commit()
    client.portal.call(go)


def has_turn1(body):
    texts = [t for _r, t in seen(body)]
    return any(ASK in t for t in texts), any(PLAN in t for t in texts)


@pytest.fixture
def make_client(tmp_path, monkeypatch, portal):
    def make(env=None):
        return build_ws_client(portal, tmp_path, monkeypatch, db_name="cont.db", env=env)
    return make


def two_turns(client, monkeypatch, second, *, restart=None, cid="cont-a", hours=1.5):
    p = Provider([text_reply(PLAN, out=900), *second])
    wire(monkeypatch, p)
    send(client, cid, ASK)
    age(client, cid, hours)
    c2 = restart() if restart else client
    if restart:
        wire(monkeypatch, p)
    send(c2, cid, "继续")
    return p, c2


def report(name, p):
    print(f"\n== {name}: {len(p.bodies)} requests")
    for i, b in enumerate(p.bodies):
        a, w = has_turn1(b)
        print(f"  req{i+1}: ask_whole={a} plan_whole={w} {sizes(b)} roles={[r for r, _ in seen(b)]}")


def test_A1_plain(make_client, monkeypatch):
    client = make_client()
    p, _ = two_turns(client, monkeypatch, [text_reply("好的，开始。", out=20)])
    report("A1 plain", p)
    t2 = p.bodies[-1]
    assert has_turn1(t2) == (True, True)
    assert [r for r, _ in seen(t2)] == ["user", "assistant", "user"]
    assert seen(t2)[-1][1].endswith("继续")


def test_A2_server_restart_between_turns(make_client, monkeypatch):
    client = make_client()
    p, _ = two_turns(client, monkeypatch, [text_reply("好的。", out=20)], restart=lambda: make_client())
    report("A2 restart", p)
    assert has_turn1(p.bodies[-1]) == (True, True)


def test_A3_clock_a_day_later_and_a_week(make_client, monkeypatch):
    for hours in (30, 24 * 8):
        client = make_client()
        p, _ = two_turns(client, monkeypatch, [text_reply("好的。", out=20)], cid=f"cont-{hours}", hours=hours)
        report(f"A3 +{hours}h", p)
        assert has_turn1(p.bodies[-1]) == (True, True)


def test_A4_history_over_budget_is_cut_newest_first(make_client, monkeypatch):
    """History budget: 80,000 estimated tokens for a 200k-window Claude (memory.assemble_working_context). Turn 1 =
    a 30k-token ask and a 60k-token plan: the plan (newest) is kept whole, and the ask is cut to the head that still fits."""
    client = make_client()
    ask = "很长的要求。" * 5000
    plan = "很长的计划。" * 14000 + "回一句继续我就做"
    p = Provider([text_reply(plan), text_reply("ok")])
    wire(monkeypatch, p)
    send(client, "cont-big", ask)
    age(client, "cont-big", 1.5)
    send(client, "cont-big", "继续")
    t2 = seen(p.bodies[-1])
    print("\n== A4 over budget:", [(r, len(t)) for r, t in t2])
    ask_sent = next(t for r, t in t2 if r == "user" and "很长的要求" in t)
    assert len(ask_sent) < len(ask) // 2                                # the ask is cut to its head
    assert "回一句继续我就做" in t2[1][1]                                  # the newest message is whole


def test_A6_short_promise_is_bounced_with_history(make_client, monkeypatch):
    from server.orchestrator import answer_rules
    monkeypatch.setattr(answer_rules, "SHORT_PROMPT_MODELS", ())      # W2: this guard is off on the short prompt
    client = make_client()
    p, _ = two_turns(client, monkeypatch, [text_reply("好的，我这就去搜索。", out=30), text_reply("好的，开始整理。", out=30)])
    report("A6 deferral stub -> bounce", p)
    assert has_turn1(p.bodies[-1]) == (True, True)
    assert "only promises future action" in seen(p.bodies[-1])[-1][1]


def test_B_memories_with_continue(make_client, monkeypatch):
    client = make_client()
    for m in MEMORIES:
        client.portal.call(add_manual_fact, m)

    async def cloud_ok():            # a hand-written memory is local_only until the user lets a cloud model see it
        async with client.db_maker() as db:
            await db.execute(update(MemoryEntry).values(use_policy="cloud_allowed"))
            await db.commit()
    client.portal.call(cloud_ok)
    p, _ = two_turns(client, monkeypatch, [text_reply("好的。", out=20)])
    report("B memories", p)
    last = seen(p.bodies[-1])[-1][1]
    print("---- turn 2 final user message (as sent) ----\n" + last[:3000])
    assert "继续" in last


def cut_reply(out=16384):
    """What the API returns when thinking alone uses up max_tokens: a thinking block, no text, stop_reason max_tokens."""
    return {"role": "assistant", "stop_reason": "max_tokens", "usage": {"input_tokens": 20000, "output_tokens": out},
            "content": [{"type": "thinking", "thinking": "", "signature": "sig"}]}


def test_C_what_the_system_text_and_the_context_block_say_about_a_bare_follow_up(make_client, monkeypatch):
    """Nothing in the system text tells the model to read a bare 继续 against the last turn, or against a memory."""
    import re
    client = make_client()
    for m in MEMORIES:
        client.portal.call(add_manual_fact, m)
    p, _ = two_turns(client, monkeypatch, [text_reply("好的。", out=20)])
    system = p.bodies[-1]["system"]
    system = system if isinstance(system, str) else "".join(b.get("text", "") for b in system)
    hits = [line.strip()[:200] for line in system.splitlines()
            if re.search(r"继续|continue|follow-up|follow up|earlier (message|turn)|previous (message|turn)|conversation so far|short message|one word", line, re.I)]
    print("\n== system text lines about continuing / earlier turns:", hits)


def test_D_a_memory_deleted_whose_source_is_this_chat_hides_its_earlier_messages(make_client, monkeypatch):
    """The one silent way found by which the history is empty before any model call: memory_history.suppressed_message."""
    from datetime import datetime
    from server.db.companion_models import MemorySuppression
    client = make_client()
    p = Provider([text_reply(PLAN), text_reply("ok")])
    wire(monkeypatch, p)
    send(client, "cont-sup", ASK)
    age(client, "cont-sup", 1.5)

    async def suppress():
        async with client.db_maker() as db:
            db.add(MemorySuppression(source_kind="conversation_id", source_id="cont-sup", entry_id="x",
                                     cutoff_at=datetime.utcnow()))
            await db.commit()
    client.portal.call(suppress)
    send(client, "cont-sup", "继续")
    print("\n== D suppression: roles sent in turn 2:", [r for r, _ in seen(p.bodies[-1])])
    assert has_turn1(p.bodies[-1]) == (False, False)
