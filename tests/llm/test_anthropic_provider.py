"""Tests for the native AnthropicProvider (Tier 1)."""
import json

import httpx

from arslan.llm.adapter import LLMAdapter
from arslan.llm.cached_system import build_cached_system
from arslan.llm.providers.anthropic_provider import AnthropicProvider


def _capture_handler(captured: dict):
    def handler(request):
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"role": "assistant", "content": [{"type": "text", "text": "ok"}],
                  "usage": {"input_tokens": 1, "output_tokens": 1}},
        )
    return handler


def test_provider_name_and_default_base_url():
    p = AnthropicProvider(model="claude-opus-4-8", api_key="k")
    assert p.provider_name == "anthropic"
    assert p.base_url == AnthropicProvider.DEFAULT_BASE_URL


def test_split_system_separates_system_from_conversation():
    p = AnthropicProvider(model="claude-opus-4-8")
    messages = [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "more"},
    ]
    system, convo = p._split_system(messages)
    assert system == "You are helpful."
    assert convo == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "more"},
    ]


def test_parse_response_joins_text_blocks():
    p = AnthropicProvider(model="claude-opus-4-8")
    data = {
        "role": "assistant",
        "content": [{"type": "text", "text": "Hello "}, {"type": "text", "text": "world"}],
        "usage": {"input_tokens": 5, "output_tokens": 2},
    }
    resp = p._parse_response(data)
    assert resp.content == "Hello world"
    assert resp.usage["output_tokens"] == 2


async def test_chat_sends_anthropic_format():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"role": "assistant", "content": [{"type": "text", "text": "ok"}],
                  "usage": {"input_tokens": 1, "output_tokens": 1}},
        )

    p = AnthropicProvider(model="claude-opus-4-8", api_key="sk-ant",
                          transport=httpx.MockTransport(handler))
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "hi"},
    ]
    resp = await p.chat(messages, temperature=0.5)

    assert resp.content == "ok"
    assert captured["url"].endswith("/messages")
    assert captured["headers"]["x-api-key"] == "sk-ant"
    assert captured["headers"]["anthropic-version"]
    # system is a TOP-LEVEL field, not a message
    assert captured["payload"]["system"] == "SYS"
    assert {"role": "system"} not in [{"role": m["role"]} for m in captured["payload"]["messages"]]
    assert "max_tokens" in captured["payload"]


async def test_chat_stream_yields_text_deltas():
    sse = (
        'data: {"type":"message_start"}\n\n'
        'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"He"}}\n\n'
        'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"llo"}}\n\n'
        'data: {"type":"message_stop"}\n\n'
    )

    def handler(request):
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    p = AnthropicProvider(model="claude-opus-4-8", api_key="k",
                          transport=httpx.MockTransport(handler))
    out = []
    async for piece in p.chat_stream([{"role": "user", "content": "hi"}]):
        out.append(piece)
    assert "".join(out) == "Hello"


def test_adapter_registers_anthropic_provider():
    adapter = LLMAdapter("anthropic", "claude-opus-4-8", api_key="k")
    assert isinstance(adapter._provider, AnthropicProvider)


# ---- prompt-cache reorder (D4): cache_control content-block array --------------------

async def test_cached_system_becomes_block_array_with_cache_control():
    """A CachedSystem system → system is a content-block array: the stable prefix is a
    cached block (cache_control ephemeral), the volatile suffix a separate un-cached block.
    The concatenation of the block texts is byte-identical to the full system string."""
    captured = {}
    p = AnthropicProvider(model="claude-opus-4-8", api_key="sk-ant",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    system = build_cached_system("STABLE GUARDS", "\n\nvolatile roster/facts/date")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "hi"},
    ]
    await p.chat(messages)

    blocks = captured["payload"]["system"]
    assert isinstance(blocks, list)
    assert blocks[0] == {"type": "text", "text": "STABLE GUARDS",
                         "cache_control": {"type": "ephemeral"}}
    # Last static (cached) block is the stable prefix; the volatile tail is uncached.
    assert blocks[1] == {"type": "text", "text": "\n\nvolatile roster/facts/date"}
    assert "cache_control" not in blocks[1]
    # Behavior preservation: the model sees exactly the same bytes as the string form.
    assert "".join(b["text"] for b in blocks) == str(system)


async def test_ttl_is_default_5min_ephemeral_no_1h():
    captured = {}
    p = AnthropicProvider(model="claude-opus-4-8", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    system = build_cached_system("STABLE", "\n\nvol")
    await p.chat([{"role": "system", "content": system}, {"role": "user", "content": "hi"}])
    cc = captured["payload"]["system"][0]["cache_control"]
    assert cc == {"type": "ephemeral"}  # default 5-minute TTL; no {"ttl": "1h"}


async def test_plain_string_system_stays_a_string_no_cache_control():
    """A plain-str system (spawns, tests, non-reordered callers) is unchanged: a bare
    string, no cache_control block — zero behavior change for those paths."""
    captured = {}
    p = AnthropicProvider(model="claude-opus-4-8", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    await p.chat([{"role": "system", "content": "PLAIN"}, {"role": "user", "content": "hi"}])
    assert captured["payload"]["system"] == "PLAIN"


async def test_empty_volatile_yields_single_cached_block():
    """Router case: volatile == "" (dynamic content is in the user message) → one cached
    block, no trailing volatile block, value byte-identical to the stable rubric."""
    captured = {}
    p = AnthropicProvider(model="claude-opus-4-8", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    system = build_cached_system("RUBRIC", "")
    await p.chat([{"role": "system", "content": system}, {"role": "user", "content": "x"}])
    blocks = captured["payload"]["system"]
    assert blocks == [{"type": "text", "text": "RUBRIC", "cache_control": {"type": "ephemeral"}}]


async def test_under_floor_prefix_still_constructs_no_error():
    """R4 floor degrade: a stable prefix below a model's minimum-cacheable floor is simply
    not honored by Anthropic — it does NOT error. The request must still construct fine;
    we do not gate/branch on model floor."""
    captured = {}
    p = AnthropicProvider(model="claude-haiku-4-5", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    system = build_cached_system("tiny", "\n\nvol")  # well under any floor
    resp = await p.chat([{"role": "system", "content": system}, {"role": "user", "content": "hi"}])
    assert resp.content == "ok"
    assert captured["payload"]["system"][0]["cache_control"] == {"type": "ephemeral"}


async def test_tools_are_serialized_and_the_cached_system_prefix_survives():
    """G1 reversed this test's subject; the half worth keeping is the cache.

    It used to assert tools were NOT serialized, and its stated reason was that
    "the OpenAI-protocol convo is incompatible with Anthropic's strict
    tool_use/tool_result block pairing". That reason was wrong: tool RESULTS go
    back as neutral text (trajectory.to_legacy), so no tool_use block
    ever re-enters the wire history and the pairing constraint never activates.
    The belief, not the API, was what kept tools off this wire.

    What still needs protecting is the CACHE: tools render before the system
    prefix that carries the breakpoint, so adding them must not disturb it."""
    captured = {}
    p = AnthropicProvider(model="claude-opus-4-8", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    system = build_cached_system("STABLE", "\n\nvol")
    tools = [{"type": "function", "function": {"name": "web_search", "parameters": {}}}]
    resp = await p.chat(
        [{"role": "system", "content": system}, {"role": "user", "content": "hi"}], tools=tools)
    assert resp.content == "ok"
    assert [t["name"] for t in captured["payload"]["tools"]] == ["web_search"]
    assert captured["payload"]["system"][0]["cache_control"] == {"type": "ephemeral"}


# A pasted picture on Claude's native request path (bug: the user's image was translated twice and the
# second pass raised KeyError('mime_type'), so the request never left Arslan and the picture was lost).

def _native_user_turn_with_image(p):
    from arslan.llm import trajectory
    req = trajectory.request([{"type": "text", "text": "what is this"},
                              {"type": "image", "mime_type": "image/png", "data": "AAAA"}])
    return p.build_trajectory_messages("S", [req])


def test_native_request_with_a_user_image_builds_one_anthropic_image_block():
    p = AnthropicProvider(model="claude-mythos-5-2", api_key="k")
    payload = p._payload(_native_user_turn_with_image(p), 0.7, None)
    images = [{k: b[k] for k in ("type", "source")} for m in payload["messages"] if isinstance(m["content"], list)
              for b in m["content"] if b.get("type") == "image"]       # the tail breakpoint may add cache_control
    assert images == [{"type": "image",
                       "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]


async def test_native_request_with_a_user_image_reaches_the_wire():
    captured: dict = {}
    p = AnthropicProvider(model="claude-mythos-5-2", api_key="k",
                          transport=httpx.MockTransport(_capture_handler(captured)))
    await p.chat(_native_user_turn_with_image(p))
    sent = [b for m in captured["payload"]["messages"] if isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "image"]
    assert sent and sent[0]["source"]["media_type"] == "image/png"


def test_native_synthetic_tool_result_with_images_builds_its_image_block():
    from arslan.llm import trajectory
    p = AnthropicProvider(model="claude-mythos-5-2", api_key="k")
    syn = trajectory.tool_result("c1", "web_search", "r", synthetic=True,
                                 images=[{"mime_type": "image/jpeg", "data": "B"}])
    payload = p._payload(p.build_trajectory_messages("S", [trajectory.request("hi"), syn]), 0.7, None)
    images = [{k: b[k] for k in ("type", "source")} for m in payload["messages"] if isinstance(m["content"], list)
              for b in m["content"] if b.get("type") == "image"]
    assert images == [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "B"}}]


async def test_adapter_chat_trajectory_sends_a_pasted_image_to_claude():
    """The real entry point (AdapterLLM.chat_trajectory, what run_native calls) with a user turn shaped as
    server/orchestrator/arslan.py build_user_blocks makes it: the picture reaches the wire."""
    from arslan.llm import trajectory
    captured: dict = {}
    adapter = LLMAdapter("anthropic", "claude-mythos-5-2", api_key="k")
    adapter._provider = AnthropicProvider(model="claude-mythos-5-2", api_key="k",
                                          transport=httpx.MockTransport(_capture_handler(captured)))
    adapter._provider.streams_tool_calls = lambda: False      # the capture handler answers whole, not as a stream
    turn = trajectory.request([{"type": "text", "text": "what is this"},
                               {"type": "image", "mime_type": "image/png", "data": "AAAA"}])
    await adapter.chat_trajectory("S", [turn])
    sent = [b for m in captured["payload"]["messages"] if isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "image"]
    assert [b["source"] for b in sent] == [{"type": "base64", "media_type": "image/png", "data": "AAAA"}]
