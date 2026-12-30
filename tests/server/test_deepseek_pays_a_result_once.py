"""#1311: on DeepSeek each step's status is a message of its own after the step's results, and stays there.

Glued onto the last result, it made that result another text at the next step, so the prefix cache missed it and
DeepSeek charged for every result twice (and for the evidence rules at every step). Other compatible addresses keep
the glued form: their documentation doesn't say that a user message may follow tool messages.
"""
import json

import httpx
import pytest

from arslan.llm import model_windows, param_heal
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.orchestrator import agent_status, arslan, tool_loop
from server.orchestrator.answer_rules import EVIDENCE_RULES
from server.services import turn_facts

PAGE = "Moonlit harbor ferry timetable: the 07:40 boat leaves from pier nine. "
PROXY = "http://127.0.0.1:8902/c/a-label"
APPENDED = ["https://api.deepseek.com", "https://api.deepseek.com/v1", PROXY]
GLUED = ["https://api.openai.com/v1", "https://api.mistral.ai/v1", "https://openrouter.ai/api/v1",
         "https://api.moonshot.ai/v1", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
         "https://open.bigmodel.cn/api/paas/v4", "https://api.minimax.io/v1", "https://api.groq.com/openai/v1",
         "https://api.together.xyz/v1", "https://api.deepseek.com.example.org/v1", "http://127.0.0.1:8903/v1"]


class _Page:
    async def execute(self, args):
        return {"ok": True, "url": args["url"], "text": PAGE * 3}


def _read(n):
    return {"role": "assistant", "content": None, "reasoning_content": f"thought {n}", "tool_calls": [
        {"id": f"call_{n}", "type": "function",
         "function": {"name": "web_extract", "arguments": json.dumps({"url": f"https://ferry{n}.test/a"})}}]}


def _say(text):
    return {"role": "assistant", "content": text, "reasoning_content": f"before {text}"}


def _response(body, message):
    finish, usage = "tool_calls" if message.get("tool_calls") else "stop", {"prompt_tokens": 1, "completion_tokens": 1}
    if not body.get("stream"):
        return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": finish, "message": message}],
                                         "usage": usage})
    delta = {**message, "tool_calls": [{**call, "index": i} for i, call in enumerate(message.get("tool_calls") or [])]}
    events = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}], "usage": usage}]
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          content="".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n")


@pytest.fixture
def talk(execution_db, monkeypatch):
    """Two turns through the real answer path at `base_url`: three pages one after another, then a follow-up."""
    from server.registry import executors
    monkeypatch.setattr(model_windows, "_STAND_INS", {"127.0.0.1:8902": "https://api.deepseek.com"})
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)
    param_heal.forget()

    async def tools():
        return [{"key": "web_extract", "description": "read a page"}]

    async def nothing(conversation_id, message):
        return []
    monkeypatch.setattr(arslan, "_arslan_tools", tools)
    monkeypatch.setattr(turn_facts, "extract", nothing)
    monkeypatch.setitem(executors.EXECUTORS, "web_extract", _Page())

    async def run(base_url, *, refuse=None):
        sent, replies = [], [_read(1), _read(2), _read(3), _say("At 07:40."), _say("Pier nine.")]

        def handler(request):
            body = json.loads(request.content)
            if refuse is not None and (answer := refuse(body)) is not None:
                return answer
            sent.append(body)
            return _response(body, replies.pop(0))
        adapter = LLMAdapter("deepseek", "deepseek-flash")
        adapter._provider = OpenAIProvider("deepseek-flash", api_key="k", base_url=base_url,
                                           transport=httpx.MockTransport(handler))
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
        await arslan.handle_user_message("ferry", "when is the first ferry?", lambda event: None)
        await arslan.handle_user_message("ferry", "and from which pier?", lambda event: None)
        assert len(sent) == 5
        return sent
    yield run
    param_heal.forget()


def _statuses(body):
    return sum(str(m["content"]).count(agent_status.OPEN) for m in body["messages"])


def _is_status(message):
    return message["role"] == "user" and str(message["content"]).startswith(agent_status.OPEN)


@pytest.mark.parametrize("base_url", APPENDED)
async def test_each_request_starts_with_the_whole_one_before_it(talk, base_url):
    """Also across turns: the second turn's request starts with the first turn's last one."""
    sent = await talk(base_url)
    for before, after in zip(sent, sent[1:]):
        assert after["tools"] == before["tools"]
        assert json.dumps(after["messages"][:len(before["messages"])]) == json.dumps(before["messages"])
    messages = sent[-1]["messages"]
    results = [i for i, m in enumerate(messages) if m["role"] == "tool"]
    assert len(results) == 3 and all(agent_status.OPEN not in messages[i]["content"] for i in results)
    assert all(_is_status(messages[i + 1]) and messages[i + 2]["role"] == "assistant" for i in results)
    # what each step thought goes back with it: DeepSeek refuses a request with tools that leaves it out
    assert [m["reasoning_content"] for m in messages if m["role"] == "assistant"] == [
        "thought 1", "thought 2", "thought 3", "before At 07:40."]


async def test_the_evidence_rules_go_once_a_turn(talk):
    """They were sent, and charged for, at every step after the first page."""
    sent = await talk("https://api.deepseek.com")
    at = [[i for i, m in enumerate(body["messages"]) if EVIDENCE_RULES in str(m["content"])] for body in sent[:4]]
    assert at == [[], [5], [5], [5]]                     # after the first page, and never again


@pytest.mark.parametrize("base_url", GLUED)
async def test_another_address_keeps_the_status_on_the_last_message(talk, base_url):
    sent = await talk(base_url)
    for body in sent[1:4]:
        last = body["messages"][-1]
        assert last["role"] == "tool" and agent_status.OPEN in last["content"]
        assert not any(_is_status(m) for m in body["messages"])
        assert _statuses(body) == 1


async def test_a_step_with_a_picture_ends_with_its_status(monkeypatch):
    """The step's pictures follow its results as a user message; the status comes after them, two user messages in a
    row (DeepSeek's encoder joins them with the results into one)."""
    from arslan.llm import trajectory
    provider = OpenAIProvider("deepseek-flash", api_key="k", base_url="https://api.deepseek.com")
    call = {"id": "c1", "name": "take_screenshot", "arguments": {}, "arguments_raw": "{}"}
    shot = {"mime_type": "image/png", "data": "QUJD"}
    messages = provider.build_trajectory_messages("S", [
        trajectory.request("look"), trajectory.assistant(None, [call]),
        trajectory.tool_result("c1", "take_screenshot", "a window", images=[shot]), trajectory.status("<agent_status>x")])
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "user", "user"]
    assert isinstance(messages[4]["content"], list) and messages[5] == {"role": "user", "content": "<agent_status>x"}


async def test_refused_the_turn_goes_on_with_one_status_a_request(talk):
    """If DeepSeek ever refuses the order, the turn goes on in the text form, which carries this step's status only."""
    def refuse(body):
        roles = [m["role"] for m in body["messages"]]
        if any(pair == ("tool", "user") for pair in zip(roles, roles[1:])):
            return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message":
                                             "Messages with role 'user' must not follow messages with role 'tool'"}})
        return None
    sent = await talk("https://api.deepseek.com", refuse=refuse)
    for body in sent[1:4]:
        assert not any(m["role"] == "tool" for m in body["messages"])
        assert _statuses(body) == 1
        assert agent_status.OPEN in body["messages"][-1]["content"]


async def test_a_step_shortened_after_a_refusal_keeps_its_results_not_only_its_status(monkeypatch):
    """The status is the last message: were it a unit of its own, it alone would always be kept."""
    from tests.server.test_window_learned import Cloud, _steps, _talk
    searches = {"content": "", "tool_calls": [reply["tool_calls"][0] for reply in _steps(10)]}
    cloud = Cloud(monkeypatch, 16_000, replies=[searches], base_url="https://api.deepseek.com", model="deepseek-v4-pro")
    await cloud.turn(_talk(200), execute="word" * 9_000)
    assert len(cloud.bodies) == 3 and cloud.bodies[1] not in cloud.answered
    results = [m["content"] for m in cloud.bodies[2]["messages"] if m["role"] == "tool"]
    assert len(results) == 10 and "wordword" in results[-1] and cloud.bodies[2]["messages"][-1]["role"] == "user"
