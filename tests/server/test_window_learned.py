"""A published window that is wrong costs no failed turn: a request refused for its length is trimmed to fit and sent
again, and the smaller window is kept for that endpoint and model. Real providers over a stand-in HTTP transport."""
import json

import httpx
import pytest

from arslan.context_budget import estimate_tokens
from arslan.execution_budget import Budget, Limits, scope
from arslan.llm import model_windows, output_fallback
from arslan.llm.adapter import LLMAdapter
from arslan.llm.providers.openai_provider import OpenAIProvider
from server.db.models import Setting
from server.orchestrator import context_window, memory, model_call, tool_loop

BASE, MODEL = "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3.7-plus"
STATED = ("This model's maximum context length is {window} tokens. However, you requested {asked} tokens. Please reduce the "
          "length of the messages.")
UNSTATED = "invalid params, context window exceeds limit (2013)"


def _tokens(body) -> int:
    return estimate_tokens(json.dumps(body["messages"], ensure_ascii=False)) + estimate_tokens(
        json.dumps(body.get("tools") or [], ensure_ascii=False))


class Cloud:
    """An endpoint whose window is `window` in truth: it refuses a longer request, with or without its output limit, in
    `words`. `replies`: what it answers, in order, then "done"."""

    def __init__(self, monkeypatch, window, words=STATED, *, replies=(), base_url=BASE, model=MODEL, provider="qwen",
                 counts_output=False, inflated=1):
        self.window, self.words, self.replies, self.inflated = window, words, list(replies), inflated
        self.counts_output, self.bodies, self.answered = counts_output, [], []
        self.monkeypatch = monkeypatch
        self.adapter = LLMAdapter("openai", model, api_key="k", base_url=base_url, report_provider=provider)
        self.adapter._provider = OpenAIProvider(model=model, api_key="k", base_url=base_url,
                                                transport=httpx.MockTransport(self.handle))
        monkeypatch.setattr(tool_loop, "_get_adapter", lambda: self.adapter)

    def handle(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        asked = int(_tokens(body) * self.inflated) + (body["max_tokens"] if self.counts_output else 0)
        if asked > self.window:
            return httpx.Response(400, json={"error": {"message": self.words.format(window=self.window, asked=asked)}})
        self.answered.append(body)
        message = self.replies.pop(0) if self.replies else {"content": "done"}
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    async def turn(self, history=(), execute="page"):
        class Tool:
            times = 0

            async def execute(self, args):
                Tool.times += 1
                return {"ok": True, "text": f"{Tool.times} {execute}"}          # another result each time: progress

        async def tools():
            return [{"key": "web_search", "description": "search"}]
        from server.registry import executors
        self.monkeypatch.setitem(executors.EXECUTORS, "web_search", Tool())
        self.budget = Budget(Limits(tokens=100_000_000))
        with scope(self.budget):
            return await tool_loop.run_native(
                system="S", user_content="the question", history=list(history), emit=lambda e: None,
                on_chunk=lambda c: None, resolve_tools=tools)


def _talk(tokens, *, message=1_000):
    return [{"role": "assistant" if i % 2 else "user", "content": f"m{i} " + "word" * (message - 1)}
            for i in range(tokens // message)]


def _steps(count):
    return [{"content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {
        "name": "web_search", "arguments": json.dumps({"query": f"q{i}"})}}]} for i in range(count)]


@pytest.fixture(autouse=True)
def _plain(monkeypatch, execution_db):
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)


async def test_a_refusal_that_states_the_window_is_trimmed_to_it_and_sent_once_more(monkeypatch):
    cloud = Cloud(monkeypatch, 60_000)
    result = await cloud.turn(_talk(79_000))
    assert result["final"] == "done" and len(cloud.bodies) == 2
    sent = json.dumps(cloud.bodies[1])
    assert "the question" in sent and "m78 " in sent and "m1 " not in sent        # the newest stays, the oldest goes
    assert _tokens(cloud.bodies[1]) > 0.35 * 60_000                               # to fit, no more than needed
    assert memory._window_of(cloud.adapter)[:2] == (60_000, "learned")
    assert {"kind": "window_smaller", "reason": "refused as too long; believed 1000000", "count": 60_000}.items() <= next(
        e for e in cloud.budget.snapshot()["context_events"] if e["kind"] == "window_smaller").items()


async def test_a_window_less_than_half_of_what_was_sent_takes_one_more_request_not_two(monkeypatch):
    cloud = Cloud(monkeypatch, 20_000)
    assert (await cloud.turn(_talk(79_000)))["final"] == "done" and len(cloud.bodies) == 2
    assert memory._window_of(cloud.adapter)[:2] == (20_000, "learned")


async def test_the_next_turn_starts_from_the_smaller_window_also_after_a_restart(monkeypatch, execution_db):
    cloud = Cloud(monkeypatch, 60_000)
    assert await memory.turn_budget("c") == context_window.CAP
    await cloud.turn(_talk(79_000))
    assert await memory.turn_budget("c") == context_window.history_budget(60_000) == 24_000
    model_windows._learned.clear()                                                 # the restart
    assert await memory.turn_budget("c") == context_window.CAP
    async with execution_db() as db:
        await context_window.load(db)
    with scope(budget := Budget()):
        assert await memory.turn_budget("c") == 24_000
    assert budget.snapshot()["history"] == {"window": 60_000, "source": "learned", "budget": 24_000}
    other = LLMAdapter("openai", "qwen3.7-max", api_key="k", base_url=BASE, report_provider="qwen")
    assert memory._window_of(other)[:2] == (1_000_000, "table")                    # this endpoint and model only


def test_the_start_loads_them():
    import inspect

    from server import main
    assert "context_window.load(" in inspect.getsource(main.lifespan)    # the call site is the whole contract here


async def test_a_release_with_another_number_starts_from_that(monkeypatch, execution_db):
    cloud = Cloud(monkeypatch, 60_000)
    await cloud.turn(_talk(79_000))
    monkeypatch.setitem(model_windows.PUBLISHED["qwen"], MODEL, 500_000)
    assert memory._window_of(cloud.adapter)[:2] == (500_000, "table")
    await context_window.refused(cloud.adapter, 300_000)
    async with execution_db() as db:
        kept = [row.value for row in (await db.execute(Setting.__table__.select())).all()
                if row.key.startswith("model_window:")]
    assert kept == ["300000 500000"] and MODEL not in kept[0]


async def test_a_refusal_without_a_number_halves_it_and_halves_it_once_more(monkeypatch):
    """Wrong by more than twice: half is refused too. One more request, then it stands."""
    cloud = Cloud(monkeypatch, 25_000, UNSTATED)
    result = await cloud.turn(_talk(79_000))
    assert result["final"] == "done" and len(cloud.bodies) == 3
    window, source, _ = memory._window_of(cloud.adapter)
    assert source == "learned" and window == model_windows.SMALLEST_GUESSED        # a guess goes no lower
    cloud.bodies.clear()
    history = _talk(await memory.turn_budget("c"))
    assert (await cloud.turn(history))["final"] == "done" and len(cloud.bodies) == 1     # the next turn: no refusal


async def test_a_guess_is_no_smaller_than_what_was_taken(monkeypatch):
    cloud = Cloud(monkeypatch, 60_000, UNSTATED)
    assert (await cloud.turn(_talk(79_000)))["final"] == "done" and len(cloud.bodies) == 2
    window, source, _ = memory._window_of(cloud.adapter)
    assert source == "learned" and _tokens(cloud.bodies[1]) < window < 60_000


async def test_it_gives_up_after_the_third_refusal_and_the_next_turn_starts_lower(monkeypatch):
    cloud = Cloud(monkeypatch, 9_000, UNSTATED)
    with pytest.raises(model_call.ModelCallError) as caught:
        await cloud.turn(_talk(79_000))
    assert caught.value.kind == "context" and len(cloud.bodies) == 3
    cloud.bodies.clear()
    assert (await cloud.turn(_talk(await memory.turn_budget("c"))))["final"] == "done" and len(cloud.bodies) <= 3


async def test_with_nothing_left_to_take_out_it_is_not_sent_a_third_time_and_nothing_is_learned(monkeypatch):
    cloud = Cloud(monkeypatch, 10, UNSTATED)
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn()
    assert len(cloud.bodies) == 2 and not model_windows._learned


async def test_the_rest_of_the_turn_keeps_to_what_fitted_although_the_window_was_right(monkeypatch):
    """The window is what was believed, but this text takes the model twice the tokens Arslan estimates (code, or
    a language of few characters a token). Learned for the turn only: the window itself was right."""
    steps = _steps(24)
    cloud = Cloud(monkeypatch, 128_000, replies=steps, base_url="https://relay.example.com/v1", model="someone-new",
                  provider="custom", inflated=2)
    result = await cloud.turn(_talk(49_000), execute="word" * 1_900)
    assert result["final"] == "done"
    assert len(cloud.answered) == 25 and len(cloud.bodies) == 26                   # refused once, not at every step
    assert memory._window_of(cloud.adapter)[:2] == (128_000, "default") and not model_windows._learned


@pytest.mark.parametrize("says, kept", [(5_000_000, None), (1_000_000, None), (3, 8_192), (200_000, 200_000)])
async def test_what_the_message_says_is_bounded(monkeypatch, says, kept):
    """A claim from outside: never a larger window than believed, never one smaller than 8,192."""
    cloud = Cloud(monkeypatch, 60_000, STATED.replace("{window}", str(says)))
    result = await cloud.turn(_talk(79_000))
    assert result["final"] == "done" or kept is None
    assert context_window.learned(cloud.adapter, 1_000_000) == kept
    assert not model_windows.learn("k", 8_192, 8_192) and model_windows.learn("k", 3, 1_000_000) == 8_192


@pytest.mark.parametrize("says", [3, 1_000_000_000])
async def test_a_senseless_number_trims_no_more_than_a_sensible_one(monkeypatch, says):
    cloud = Cloud(monkeypatch, 60_000, STATED.replace("{window}", str(says)))
    state = model_call.TurnRecovery()
    monkeypatch.setattr(model_call, "TurnRecovery", lambda: state)
    await cloud.turn(_talk(79_000))
    assert state.fits > 4_000 if says == 3 else state.fits > 10_000


async def test_a_server_of_the_users_own_keeps_its_window(monkeypatch):
    cloud = Cloud(monkeypatch, 14_000, base_url="http://localhost:1234/v1", model="llama-3.3-70b", provider="custom")
    assert (await cloud.turn(_talk(15_000)))["final"] == "done"
    assert memory._window_of(cloud.adapter)[:2] == (8_192, "local") and not model_windows._learned
    assert len(cloud.bodies) == 2 and _tokens(cloud.bodies[1]) > 6_000            # by half, not down to 8,192


async def test_it_keeps_todays_bound_in_characters_until_a_refusal_says_otherwise(monkeypatch):
    from types import SimpleNamespace
    adapter = Cloud(monkeypatch, 20_000, base_url="http://localhost:1234/v1", provider="custom").adapter
    state = SimpleNamespace(adapter=adapter, recovery=model_call.TurnRecovery(), system="S", schemas=None, convo=_talk(9_000))
    assert tool_loop._in_turn_tokens(state, floor=64_000) is None
    state.recovery.fits = 5_000
    assert tool_loop._in_turn_tokens(state, floor=64_000)[0] < 5_000


async def test_the_answers_limit_counts_against_the_window(monkeypatch):
    """Many providers refuse input and output limit together past the window. An unknown model asks for up to 32,768, so a
    turn on a 128k window is trimmed at what is left beside it, before anything is refused."""
    steps = _steps(40)
    cloud = Cloud(monkeypatch, 128_000, replies=steps, base_url="https://relay.example.com/v1", model="someone-new",
                  provider="custom", counts_output=True)
    await cloud.turn(_talk(50_000), execute="word" * 1_900)
    assert len(cloud.bodies) == len(cloud.answered) > 40                           # none refused
    assert max(map(_tokens, cloud.answered)) > 80_000                              # and it did come near


async def test_a_window_the_answers_limit_would_fill_gets_a_smaller_limit(monkeypatch):
    cloud = Cloud(monkeypatch, 40_000, counts_output=True)
    assert (await cloud.turn(_talk(30_000)))["final"] == "done"
    assert [b["max_tokens"] for b in cloud.bodies] == [32_768, output_fallback.REFUSED_CAP_FALLBACK]


async def test_what_was_shown_is_never_sent_again(monkeypatch):
    """The second trim too: once a part of the answer is out, the refusal stands."""
    from server.orchestrator import model_step
    cloud = Cloud(monkeypatch, 60_000)
    convo = _talk(79_000)
    call = model_step._Call(cloud.adapter, "S", convo, {"role": "user", "content": "q"}, tools=None, schemas=None,
                            forced=False, state=model_call.TurnRecovery(), status="", drops=None, conversation_id=None,
                            step=type("Shown", (), {"released": True})())
    call.messages = call.build_messages()
    refusal = model_call.ModelCallError("context", status=400, excerpt=UNSTATED, attempts=1, waited_s=0, recoveries=[])
    assert not await model_step._shortened(call, refusal, again=True)
    assert len(convo) == 79 and not model_windows._learned


async def test_claude_is_asked_to_clear_earlier_after_a_refusal(monkeypatch):
    from tests.llm.test_k1b_anthropic_context import END, claude_turn, refusal, tool_reply
    replies = [tool_reply("toolu_01", "one", "s1"), refusal("prompt is too long: 250000 tokens > 200000 maximum"), END]
    _, sent, _ = await claude_turn(monkeypatch, replies)
    assert [body["context_management"]["edits"][0]["trigger"]["value"] for body in sent] == [400_000, 400_000, 160_000]


async def test_claude_clears_its_old_results_by_the_smaller_window(execution_db):
    from arslan.llm.providers.anthropic_provider import AnthropicProvider
    provider = AnthropicProvider("claude-opus-5-6", api_key="k")
    adapter = LLMAdapter("anthropic", "claude-opus-5-6", api_key="k")
    assert model_windows.clear_tool_uses("claude-opus-5-6", provider.context_window())["trigger"]["value"] == 400_000
    await context_window.refused(adapter, 200_000)
    assert memory._window_of(adapter)[:2] == (200_000, "learned") and provider.context_window() == 200_000
    assert model_windows.clear_tool_uses("claude-opus-5-6", provider.context_window())["trigger"]["value"] == 160_000


async def test_a_turn_on_a_1m_model_is_bounded_as_before(monkeypatch):
    """The history cap (80k) and the in-turn cap (160k) stay, whatever the window."""
    from server.orchestrator.model_step import _room
    cloud = Cloud(monkeypatch, 1_000_000)
    assert await memory.turn_budget("c") == 80_000 and _room(cloud.adapter, 1_000_000) == 160_000
