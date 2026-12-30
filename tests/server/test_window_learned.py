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
from server.orchestrator import context_window, llm_errors, memory, model_call, tool_loop

BASE, MODEL = "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3.7-plus"
STATED = ("This model's maximum context length is {window} tokens. However, you requested {asked} tokens. Please reduce the "
          "length of the messages.")
UNSTATED = "invalid params, context window exceeds limit (2013)"


def _tokens(body) -> int:
    return estimate_tokens(json.dumps(body["messages"], ensure_ascii=False)) + estimate_tokens(
        json.dumps(body.get("tools") or [], ensure_ascii=False))


async def _kept(db):
    async with db() as session:
        return [row.value for row in (await session.execute(Setting.__table__.select())).all()
                if row.key.startswith("model_window:")]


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

    async def turn(self, history=(), execute="page", question="the question"):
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
                system="S", user_content=question, history=list(history), emit=lambda e: None,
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
    context_window.refused(cloud.adapter, 300_000)
    await context_window.keep(cloud.adapter)
    assert [value.split()[:2] for value in await _kept(execution_db)] == [["300000", "500000"]]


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


@pytest.mark.parametrize("says, kept", [(5_000_000, None), (1_000_000, None), (200_000, 200_000)])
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
    assert state.fits > 10_000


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
    assert tool_loop._in_turn_tokens(state, floor=64_000)[0] == 5_000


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


WINDOW_ALONE = "maximum context length is {window} tokens"


@pytest.mark.parametrize("words", [STATED, WINDOW_ALONE], ids=["with its count", "without"])
@pytest.mark.parametrize("earlier", [0, 4_000])
@pytest.mark.parametrize("window", [64_000, 65_536, 128_000])
@pytest.mark.parametrize("share, counts, text", [(0.78, 1.05, "word"), (0.78, 2, "word"), (0.8, 0.6, "\u6c49"), (0.8, 0.75, "\u6c49")],
                         ids=["English", "far more than estimated", "Chinese", "long Chinese"])
async def test_where_nothing_more_can_go_the_repeat_asks_for_a_short_answer(monkeypatch, words, earlier, window, share, counts, text):
    """One message that takes `share` of the window by the provider's own count, `counts` times Arslan's: it fits, but not
    beside an answer of 32,768. In Chinese that count, answer included, may be nearer to Arslan's than the input alone."""
    from server.orchestrator import model_step
    cloud = Cloud(monkeypatch, window, words, counts_output=True, inflated=counts, replies=_steps(2), **RELAY)
    paste = text * int((window * share) / counts - earlier)
    assert (await cloud.turn(_talk(earlier), question=paste))["final"] == "done"
    assert [body["max_tokens"] for body in cloud.bodies] == [32_768] + [8_192] * 3          # the turn's later steps too
    assert model_step._output_cap(cloud.adapter) == (8_192 if window == 64_000 else 32_768)  # else for this turn only


async def test_an_answer_that_fits_once_the_oldest_went_is_not_made_shorter(monkeypatch):
    cloud = Cloud(monkeypatch, 128_000, counts_output=True, inflated=1.5, replies=_steps(2), **RELAY)
    assert (await cloud.turn(_talk(70_000)))["final"] == "done"
    assert [body["max_tokens"] for body in cloud.bodies] == [32_768] * 4


@pytest.mark.parametrize("earlier", [0, 4_000])
@pytest.mark.parametrize("words", [STATED, WINDOW_ALONE])
async def test_where_no_answer_fits_it_says_so_after_one_try_with_a_short_one(monkeypatch, words, earlier):
    cloud = Cloud(monkeypatch, 128_000, words, counts_output=True, **RELAY)
    with pytest.raises(model_call.ModelCallError) as refused:
        await cloud.turn(_talk(earlier), question="word" * 126_500)
    assert refused.value.kind == "context" and [body["max_tokens"] for body in cloud.bodies] == [32_768, 8_192]
    assert (await llm_errors.error_frame(refused.value))["message_i18n"]           # in words, not only the provider's


async def test_the_same_request_is_not_sent_again(monkeypatch):
    """The answer's limit is a short one already, and there is nothing to take out."""
    cloud = Cloud(monkeypatch, 128_000, counts_output=True, **RELAY)
    output_fallback.refuse(cloud.adapter._provider.endpoint_fingerprint())
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(question="word" * 126_500)
    assert [body["max_tokens"] for body in cloud.bodies] == [8_192]


async def test_but_it_is_once_the_earlier_talk_is_out(monkeypatch):
    cloud = Cloud(monkeypatch, 128_000, counts_output=True, inflated=1.4, **RELAY)
    output_fallback.refuse(cloud.adapter._provider.endpoint_fingerprint())
    assert (await cloud.turn(_talk(9_000), question="word" * 80_000))["final"] == "done"
    assert [body["max_tokens"] for body in cloud.bodies] == [8_192] * 2


# ── what the user already saw ──────────────────────────────────────────────────────────────────────────────────────

SAID = [f"Sentence number {i} is here and long enough to be shown at once. " for i in range(80)]


def _streamed(finish):
    """SAID as it arrives. finish None: the connection ends before the answer does."""
    sent = [{"choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}]} for part in SAID]
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in sent]
    if finish:
        lines += [f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish}]})}\n\n", "data: [DONE]\n\n"]
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines))


def _no(status, message="Provider returned error"):
    return httpx.Response(status, json={"error": {"message": message}})


@pytest.mark.parametrize("answers", [
    [_streamed(None)], [_no(400), _streamed(None)], [_no(400, STATED.format(window=40_000, asked=60_000)), _streamed(None)],
    [_streamed("length"), _no(400)], [_streamed("length"), _no(401)], [_streamed("length"), *[_no(503)] * 9]],
    ids=["the first request breaks", "the half breaks", "the shortened one breaks",
         "the continuation is refused", "the key lapses", "the continuation meets an outage"])
async def test_text_that_was_shown_is_kept_and_saved_whatever_ends_the_step(monkeypatch, execution_db, answers):
    from server.orchestrator import arslan
    from server.services import turn_facts
    where = {"base_url": "https://openrouter.ai/api/v1", "model": "nobody/new", "provider": "openrouter"}
    cloud, waiting = Cloud(monkeypatch, 10**9, **where), list(answers)
    cloud.adapter._provider = OpenAIProvider(model=where["model"], api_key="k", base_url=where["base_url"],
                                             transport=httpx.MockTransport(lambda request: waiting.pop(0)))

    async def nothing(*args):
        return []
    monkeypatch.setattr(turn_facts, "extract", nothing)
    monkeypatch.setattr(model_call, "sleep", nothing)
    for i in range(16):
        await memory.add_message("c", "arslan" if i % 2 else "user", f"m{i} " + "word " * 2_400)
    events = []
    await arslan.handle_user_message("c", "go", events.append)
    assert not [e for e in events if e.get("type") == "error"]                     # the window drops the text on one
    assert str(await memory.assemble_working_context("c")).count("Sentence number 70 ") == 1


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
    context_window.refused(adapter, 200_000)
    assert memory._window_of(adapter)[:2] == (200_000, "learned") and provider.context_window() == 200_000
    assert model_windows.clear_tool_uses("claude-opus-5-6", provider.context_window())["trigger"]["value"] == 160_000


async def test_a_turn_on_a_1m_model_is_bounded_as_before(monkeypatch):
    """The history cap (80k) and the in-turn cap (160k) stay, whatever the window."""
    from server.orchestrator.model_step import _room
    cloud = Cloud(monkeypatch, 1_000_000)
    assert await memory.turn_budget("c") == 80_000 and _room(cloud.adapter, 1_000_000) == 160_000


# ── what a refusal says, and what it may teach ─────────────────────────────────────────────────────────────────────

RELAY = {"base_url": "https://relay.example.com/v1", "model": "someone-new", "provider": "custom"}


def _first(cloud, monkeypatch, *answers):
    """The endpoint's first answers are these (status, body); then it goes on as `cloud` does."""
    left = list(answers)

    def handle(request):
        if left:
            cloud.bodies.append(json.loads(request.content))
            status, body = left.pop(0)
            return httpx.Response(status, json=body)
        return cloud.handle(request)
    cloud.adapter._provider = OpenAIProvider(model=cloud.adapter.model, api_key="k", base_url=cloud.adapter.base_url,
                                             transport=httpx.MockTransport(handle))

    async def no_wait(seconds):
        return None
    monkeypatch.setattr(model_call, "sleep", no_wait)


@pytest.mark.parametrize("words", [
    "This model's maximum prompt length is {window} but the request contains {asked} tokens.",
    "The decoder prompt (length {asked}) is longer than the maximum model length of {window}. Make sure that "
    "`max_model_len` is no smaller than the number of text tokens.",
    "request ({asked} tokens) exceeds the available context size ({window} tokens), try increasing it",
    "length of prompt_tokens ({asked}) must be less than max_seq_len ({window}).",
    "Requested token count exceeds the model's maximum context length of {window} tokens. You requested a total of "
    "{asked} tokens",
    "Trying to keep the first {asked} tokens when context the overflows. However, the model is loaded with context "
    "length of only {window} tokens, which is not enough.",
    "The prompt is too long: {asked}, model maximum context length: {window}",
    "too many tokens: total number of tokens in the prompt cannot exceed {window} - received {asked}",
    "`inputs` tokens + `max_new_tokens` must be <= {window}. Given: {asked} `inputs` tokens and 8192 `max_new_tokens`"],
    ids=["xAI", "vLLM", "llama.cpp", "SiliconFlow", "SGLang", "LM Studio", "Fireworks", "Cohere", "TGI"])
async def test_every_wording_gives_both_numbers(monkeypatch, words):
    assert model_windows.stated_limit(json.dumps({"message": words.format(window=32_768, asked=61_234)})) == (32_768, 61_234)
    assert llm_errors.CONTEXT.search(words) or words.startswith("too many tokens")                 # also where the window is published, or the request short
    cloud = Cloud(monkeypatch, 32_768, words, **RELAY)
    assert (await cloud.turn(_talk(51_000)))["final"] == "done" and len(cloud.bodies) == 2
    assert memory._window_of(cloud.adapter)[:2] == (32_768, "learned")


async def test_bedrocks_words_without_a_number_are_known_too(monkeypatch):
    cloud = Cloud(monkeypatch, 32_768, "Input is too long for requested model.", base_url=BASE)
    assert (await cloud.turn(_talk(60_000)))["final"] == "done" and len(cloud.bodies) == 2


@pytest.mark.parametrize("says", ["3", "4096", "128k", "128 K", "1M", "1 048 576", "1.048.576", "1\u202f048\u202f576"])
async def test_what_is_no_whole_count_of_tokens_is_not_read_as_a_window(monkeypatch, execution_db, says):
    """Then half goes, as where nothing is stated, and what is taken from that holds for this process only."""
    cloud = Cloud(monkeypatch, 60_000, STATED.replace("{window}", says))
    assert model_windows.stated_limit(json.dumps(STATED.format(window=says, asked=70_000))) is None
    assert (await cloud.turn(_talk(79_000)))["final"] == "done" and len(cloud.bodies) == 2
    assert context_window.learned(cloud.adapter, 1_000_000) >= model_windows.SMALLEST_GUESSED
    assert await _kept(execution_db) == []


def test_a_count_of_the_request_that_is_not_more_than_the_window_is_none():
    for asked in ("40k", "1 048 576", "20000"):
        assert model_windows.stated_limit(f"maximum context length is 32768 tokens. You requested {asked} tokens.") == (32_768, 0)


def test_without_a_body_a_number_the_errors_text_ends_in_may_be_cut():
    """That text holds the first 500 characters of what was said."""
    says = "maximum context length is 131072 tokens"
    cut = model_call.ModelCallError("context", status=400, excerpt=("x" * 469 + " " + says)[:500], attempts=1, waited_s=0,
                                    recoveries=[])
    assert cut.excerpt.endswith(" 1310")
    assert "context length is" in llm_errors.refusal(cut) and not llm_errors.refusal(cut)[-1].isdigit()
    assert model_windows.stated_limit(llm_errors.refusal(RuntimeError("maximum context length is 131072"))) == (131_072, 0)


@pytest.mark.parametrize("before", range(380, 480, 7))
async def test_the_number_is_read_from_the_whole_message(monkeypatch, before):
    """The error's own text ends at 500 characters, which can be inside the number."""
    cloud = Cloud(monkeypatch, 131_072, "x" * before + " " + STATED, inflated=2)
    assert (await cloud.turn(_talk(79_000)))["final"] == "done"
    assert memory._window_of(cloud.adapter)[:2] == (131_072, "learned")


@pytest.mark.parametrize("error", [
    {"detail": [{"type": "extra_forbidden", "loc": ["body", "top_k"], "msg": "Extra inputs are not permitted", "input": "SAID"}]},
    {"detail": [{"type": "string_type", "loc": ["body", "messages", 3], "msg": "Input should be a string", "input": "SAID"}]},
    {"error": {"message": "Invalid value: 'SAID'", "param": "top_k", "code": None}}])
async def test_the_users_own_words_in_an_error_about_something_else_teach_nothing(monkeypatch, execution_db, error):
    said = "vLLM told me: This model's maximum context length is 40960 tokens. Why?"
    cloud = Cloud(monkeypatch, 10**9)
    _first(cloud, monkeypatch, (422, json.loads(json.dumps(error).replace("SAID", said))))
    with pytest.raises(model_call.ModelCallError) as caught:
        await cloud.turn(_talk(60_000))
    assert caught.value.kind == "input" and len(cloud.bodies) == 1
    assert not model_windows._learned and await _kept(execution_db) == []


async def test_a_count_of_the_request_that_cannot_be_one_is_not_used(monkeypatch):
    cloud = Cloud(monkeypatch, 60_000, STATED.replace("{asked}", "999999999999"))
    assert (await cloud.turn(_talk(79_000)))["final"] == "done"
    assert _tokens(cloud.bodies[1]) > 0.35 * 60_000


@pytest.mark.parametrize("window", [40_000, 20_000, 12_000])
async def test_a_window_stated_without_the_requests_count_takes_one_more_request(monkeypatch, window):
    cloud = Cloud(monkeypatch, window, "Range of input length should be [1, {window}]")
    assert (await cloud.turn(_talk(79_000)))["final"] == "done" and len(cloud.bodies) == 2
    assert memory._window_of(cloud.adapter)[:2] == (window, "learned")


@pytest.mark.parametrize("then", [401, 500])
async def test_a_window_is_kept_only_once_the_shortened_request_was_answered(monkeypatch, execution_db, then):
    cloud = Cloud(monkeypatch, 10**9)
    too_long = {"error": {"message": STATED.format(window=60_000, asked=80_000)}}
    _first(cloud, monkeypatch, (400, too_long), *[(then, {"error": {"message": "no"}})] * 9)
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(79_000))
    assert not model_windows._learned and await _kept(execution_db) == []
    assert memory._window_of(cloud.adapter)[:2] == (1_000_000, "table")


async def test_what_was_learned_before_stays_when_a_later_one_is_not_answered(monkeypatch):
    cloud = Cloud(monkeypatch, 10**9)
    context_window.refused(cloud.adapter, 300_000)
    _first(cloud, monkeypatch, (400, {"error": {"message": STATED.format(window=60_000, asked=80_000)}}),
           (401, {"error": {"message": "no"}}))
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(79_000))
    assert memory._window_of(cloud.adapter)[:2] == (300_000, "learned")


async def test_a_guess_is_gone_after_a_restart(monkeypatch, execution_db):
    cloud = Cloud(monkeypatch, 60_000, UNSTATED)
    await cloud.turn(_talk(79_000))
    assert memory._window_of(cloud.adapter)[1] == "learned" and await _kept(execution_db) == []


async def test_a_learned_window_lapses_after_thirty_days(monkeypatch, execution_db):
    cloud = Cloud(monkeypatch, 60_000)
    await cloud.turn(_talk(79_000))
    now = model_windows.time.time()
    monkeypatch.setattr(model_windows.time, "time", lambda: now + 29 * 86_400)
    assert memory._window_of(cloud.adapter)[:2] == (60_000, "learned")
    monkeypatch.setattr(model_windows.time, "time", lambda: now + 31 * 86_400)
    assert memory._window_of(cloud.adapter)[:2] == (1_000_000, "table")
    model_windows._learned.clear()                                                 # and after a restart
    async with execution_db() as db:
        await context_window.load(db)
    assert memory._window_of(cloud.adapter)[:2] == (1_000_000, "table")


# ── a refusal in words nobody listed ───────────────────────────────────────────────────────────────────────────────

ODD = {"error": {"message": "Das ist mir zu viel."}}


@pytest.mark.parametrize("status", [400, 413, 422])
async def test_in_unknown_words_a_long_request_goes_once_more_at_half(monkeypatch, execution_db, status):
    """Without it every later turn of the conversation would be refused too."""
    cloud = Cloud(monkeypatch, 30_000, **RELAY)
    _first(cloud, monkeypatch, (status, ODD))
    assert (await cloud.turn(_talk(51_000)))["final"] == "done"
    assert _tokens(cloud.bodies[-1]) < 0.6 * _tokens(cloud.bodies[0]) and len(cloud.answered) == 1
    assert memory._window_of(cloud.adapter)[:2] == (32_497, "learned") and await _kept(execution_db) == []
    cloud.bodies.clear()
    assert (await cloud.turn(_talk(await memory.turn_budget("c"))))["final"] == "done" and len(cloud.bodies) == 1


async def test_an_outage_teaches_nothing(monkeypatch):
    """Five 500s, then the server is well again as the half arrives."""
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    _first(cloud, monkeypatch, *[(500, ODD)] * 5)
    assert (await cloud.turn(_talk(51_000)))["final"] == "done" and len(cloud.bodies) == 6
    assert _tokens(cloud.bodies[-1]) < 0.6 * _tokens(cloud.bodies[0])
    assert not model_windows._learned and await memory.turn_budget("c") == context_window.history_budget(128_000)


@pytest.mark.parametrize("guesses", [1, 2])
async def test_a_guess_is_not_kept_with_a_number_that_teaches_nothing(monkeypatch, execution_db, guesses):
    """The relay has 128,000 in truth. One refusal in unknown words, then a request that is too long with its answer's
    limit: that refusal states 128,000, and what was guessed before is no more true for it."""
    cloud = Cloud(monkeypatch, 128_000, counts_output=True, **RELAY)
    _first(cloud, monkeypatch, *[(400, ODD if guesses == 1 else {"error": {"message": UNSTATED}})] * guesses)
    assert (await cloud.turn(_talk(51_000)))["final"] == "done"
    guess = memory._window_of(cloud.adapter)[:2]
    assert guess[1] == "learned" and guess[0] < 128_000
    cloud.bodies.clear()
    assert (await cloud.turn(question="word" * 100_000))["final"] == "done"
    assert len(cloud.bodies) == 2 and memory._window_of(cloud.adapter)[:2] == guess
    assert await _kept(execution_db) == []


async def test_a_window_stated_in_both_refusals_is_kept(monkeypatch, execution_db):
    """The provider counts twice what Arslan estimates and doesn't say so: refused twice, with the same number."""
    cloud = Cloud(monkeypatch, 40_000, "Range of input length should be [1, {window}]", inflated=2, **RELAY)
    assert (await cloud.turn(_talk(51_000)))["final"] == "done" and len(cloud.bodies) == 3
    assert [kept.split(" ")[:2] for kept in await _kept(execution_db)] == [["40000", "128000"]]


LENGTH = "maximum context length is 40000 tokens"


@pytest.mark.parametrize("where", [RELAY, {}], ids=["nobody states it", "published"])
@pytest.mark.parametrize("says, learned", [(LENGTH, 40_000), (UNSTATED, None)], ids=["a number", "no number"])
async def test_a_500_that_says_it_is_the_length_is_trimmed_as_one(monkeypatch, execution_db, where, says, learned):
    cloud = Cloud(monkeypatch, 10**9, **where)
    before = memory._window_of(cloud.adapter)[:2]
    _first(cloud, monkeypatch, *[(500, {"error": {"message": says}})] * 5)
    assert (await cloud.turn(_talk(51_000)))["final"] == "done" and len(cloud.bodies) == 6
    assert _tokens(cloud.bodies[-1]) < 40_000
    assert memory._window_of(cloud.adapter)[:2] == ((learned, "learned") if learned else before)
    assert len(await _kept(execution_db)) == (1 if learned else 0)


async def test_such_a_500_again_ends_it(monkeypatch):
    cloud = Cloud(monkeypatch, 10**9)
    _first(cloud, monkeypatch, *[(500, {"error": {"message": LENGTH}})] * 20)
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(51_000))
    assert len(cloud.bodies) == 6 and not model_windows._learned


async def test_a_smaller_number_after_a_guess_is_kept(monkeypatch, execution_db):
    cloud = Cloud(monkeypatch, 15_000, **RELAY)
    context_window.refused(cloud.adapter, 40_000)                                  # guessed
    assert (await cloud.turn(_talk(18_000)))["final"] == "done"
    assert [kept.split(" ")[:2] for kept in await _kept(execution_db)] == [["15000", "128000"]]


def _with_a_prompt(cloud, monkeypatch, tokens):
    """The system prompt and the tools are `tokens` more, for us and for the provider."""
    from server.orchestrator import model_step
    monkeypatch.setattr(model_step, "_overhead", lambda system, schemas: tokens + estimate_tokens(system))

    def handle(request):
        cloud.inflated = 1 + tokens / _tokens(json.loads(request.content))
        return cloud.handle(request)
    cloud.adapter._provider = OpenAIProvider(model=RELAY["model"], api_key="k", base_url=RELAY["base_url"],
                                             transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("window, turns", [(65_000, 1), (40_000, 2), (33_000, 2)])
async def test_a_small_window_in_unknown_words_is_met_in_the_next_turn(monkeypatch, execution_db, window, turns):
    """The prompt and the tools aren't halved, so half can be too long too. One more request a turn: the next turn's goes
    at 32,000."""
    cloud = Cloud(monkeypatch, window, words=ODD["error"]["message"], **RELAY)
    _with_a_prompt(cloud, monkeypatch, 12_000)
    if turns == 2:
        with pytest.raises(model_call.ModelCallError, match="zu viel"):
            await cloud.turn(_talk(60_000))
        assert len(cloud.bodies) == 2
        cloud.bodies.clear()
    assert (await cloud.turn(_talk(60_000)))["final"] == "done" and len(cloud.bodies) == 2
    assert turns == 1 or 29_000 < _tokens(cloud.bodies[1]) + 12_000 <= 32_000
    assert memory._window_of(cloud.adapter)[1] == "learned" and await _kept(execution_db) == []
    cloud.bodies.clear()
    assert (await cloud.turn(_talk(await memory.turn_budget("c"))))["final"] == "done" and len(cloud.bodies) == 1


async def test_a_refusal_for_another_reason_is_not_a_refused_half(monkeypatch):
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    _first(cloud, monkeypatch, (400, {"error": {"message": "invalid api key"}}), (400, ODD))
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(80_000))
    assert (await cloud.turn(_talk(80_000)))["final"] == "done" and _tokens(cloud.bodies[-1]) > 35_000


async def test_a_half_under_32_000_stays_the_half(monkeypatch):
    cloud = Cloud(monkeypatch, 25_000, words=ODD["error"]["message"], **RELAY)
    _with_a_prompt(cloud, monkeypatch, 12_000)
    with pytest.raises(model_call.ModelCallError, match="zu viel"):
        await cloud.turn(_talk(60_000))
    assert (await cloud.turn(_talk(22_000)))["final"] == "done"


@pytest.mark.parametrize("then, smaller", [(400, True), (500, False), (401, False)])
async def test_only_a_refused_half_makes_the_next_one_smaller(monkeypatch, then, smaller):
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    _first(cloud, monkeypatch, (400, ODD), (then, ODD), (400, ODD))
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(80_000))
    assert (await cloud.turn(_talk(80_000)))["final"] == "done" and len(cloud.bodies) == 4
    assert (_tokens(cloud.bodies[-1]) <= 32_000) is smaller


@pytest.mark.parametrize("status", [400, 500])
async def test_refused_again_it_stands_and_nothing_is_learned(monkeypatch, status):
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    _first(cloud, monkeypatch, *[(status, ODD)] * 20)
    with pytest.raises(model_call.ModelCallError, match="zu viel"):
        await cloud.turn(_talk(51_000))
    assert len(cloud.bodies) == (6 if status == 500 else 2)             # a 500 as often as before, and once at half
    assert not model_windows._learned and memory._window_of(cloud.adapter)[:2] == (128_000, "default")


@pytest.mark.parametrize("words", [
    {"error": {"message": "invalid api key"}}, {"error": {"message": "Unknown parameter", "param": "top_k"}},
    {"error": {"message": "you exceeded your current quota, insufficient credits"}}])
async def test_a_refusal_that_names_another_fault_is_not_taken_for_the_length(monkeypatch, words):
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    _first(cloud, monkeypatch, (400, words))
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(51_000))
    assert len(cloud.bodies) == 1


@pytest.mark.parametrize("where, tokens", [
    ({}, 79_000),                                                                                  # published
    ({"base_url": "http://localhost:1234/v1", "model": "llama-3.3-70b", "provider": "custom"}, 51_000),   # his own server
    (RELAY, 25_000)])                                                                              # not a long one
async def test_nor_is_one_where_the_window_is_known_or_the_request_short(monkeypatch, where, tokens):
    cloud = Cloud(monkeypatch, 10**9, **where)
    _first(cloud, monkeypatch, (400, ODD))
    with pytest.raises(model_call.ModelCallError):
        await cloud.turn(_talk(tokens))
    assert len(cloud.bodies) == 1


async def test_it_is_tried_once_a_turn(monkeypatch):
    from server.orchestrator import model_step
    cloud = Cloud(monkeypatch, 10**9, **RELAY)
    state = model_call.TurnRecovery()
    call = model_step._Call(cloud.adapter, "S", _talk(51_000), {"role": "user", "content": "q"}, tools=None, schemas=None,
                            forced=False, state=state, status="", drops=None, conversation_id=None, step=None)
    call.messages = call.build_messages()
    odd = model_call.ModelCallError("input", status=400, excerpt="zu viel", attempts=1, waited_s=0, recoveries=[])
    assert model_step._may_be_too_long(call, odd)
    state.context_retry_used = True
    assert not model_step._may_be_too_long(call, odd)


async def test_a_refusal_of_another_kind_first_does_not_hide_the_length(monkeypatch):
    cloud = Cloud(monkeypatch, 40_000, **RELAY)
    _first(cloud, monkeypatch, (400, {"error": {"message": "tool_choice is not supported"}}))
    assert (await cloud.turn(_talk(50_000)))["final"] == "done" and len(cloud.bodies) == 3
    assert memory._window_of(cloud.adapter)[:2] == (40_000, "learned")
    assert _tokens(cloud.bodies[2]) / _tokens(cloud.bodies[1]) > 0.55          # to the window it states, not by half


# ── the user's own servers ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("host", ["mac.tail1234.ts.net", "nas.home", "box.localdomain", "studio.fritz.box", "mac.lan.",
                                  "localhost.", "127.1", "127.0.1", "10.1", "192.168.1.5", "studio"])
def test_a_server_of_the_users_own_is_known_by_its_name(host):
    assert context_window.window_for("llama-3.3-70b", provider="custom", base_url=f"http://{host}:1234/v1") == (8_192, "local")


@pytest.mark.parametrize("host", ["api.example.com", "ts.net.example.com", "home.example.com", "api.example.com.", "8.8.8.8"])
def test_an_address_on_the_internet_is_not(host):
    assert context_window.window_for("llama-3.3-70b", provider="custom", base_url=f"http://{host}/v1") == (128_000, "default")


async def test_after_a_refusal_such_a_server_is_held_to_what_fitted_not_to_the_guess(monkeypatch):
    """LM Studio with its context raised to 40k: 8,192 is only Arslan's guess, which trimmed every later step to one result."""
    from types import SimpleNamespace
    adapter = Cloud(monkeypatch, 40_000, base_url="http://localhost:1234/v1", provider="custom").adapter
    state = SimpleNamespace(adapter=adapter, recovery=model_call.TurnRecovery(fits=25_000), system="S", schemas=None,
                            convo=_talk(30_000))
    assert tool_loop._in_turn_tokens(state, floor=64_000)[0] > 24_000


# ── the rest of the turn ───────────────────────────────────────────────────────────────────────────────────────────

async def test_a_learned_window_is_kept_to_in_tokens_however_small(monkeypatch):
    """In characters a small window's bound says too little: Chinese is about a token a character."""
    from types import SimpleNamespace
    adapter = Cloud(monkeypatch, 20_000).adapter
    context_window.refused(adapter, 20_000)
    state = SimpleNamespace(adapter=adapter, recovery=model_call.TurnRecovery(), system="S", schemas=None, convo=_talk(9_000))
    assert tool_loop._in_turn_tokens(state, floor=64_000)[0] <= 10_000


async def test_no_turn_is_trimmed_below_two_thousand_tokens(monkeypatch):
    from types import SimpleNamespace
    adapter = Cloud(monkeypatch, 20_000).adapter
    state = SimpleNamespace(adapter=adapter, recovery=model_call.TurnRecovery(fits=2_500), system="word " * 4_000,
                            schemas=None, convo=_talk(9_000))
    assert tool_loop._in_turn_tokens(state, floor=64_000)[0] == 2_000


async def test_a_second_refusal_never_lets_the_turn_grow_again(monkeypatch):
    from server.orchestrator import model_step
    cloud = Cloud(monkeypatch, 60_000)
    state = model_call.TurnRecovery(fits=9_000)
    call = model_step._Call(cloud.adapter, "S", _talk(79_000), {"role": "user", "content": "q"}, tools=None, schemas=None,
                            forced=False, state=state, status="", drops=None, conversation_id=None, step=None)
    call.messages = call.build_messages()
    refusal = model_call.ModelCallError("context", status=400, excerpt=UNSTATED, attempts=1, waited_s=0, recoveries=[])
    assert await model_step._shortened(call, refusal) and state.fits == 9_000


async def test_a_cut_answer_is_continued_within_the_window(monkeypatch):
    cloud = Cloud(monkeypatch, 128_000, counts_output=True, **RELAY)

    def handle(request):
        answer = cloud.handle(request)
        if answer.status_code != 200:
            return answer
        cut = len(cloud.answered) < 2
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "long " * 24_000 if cut
                                                                  else "end"}, "finish_reason": "length" if cut else "stop"}]})
    cloud.adapter._provider = OpenAIProvider(model=RELAY["model"], api_key="k", base_url=RELAY["base_url"],
                                             transport=httpx.MockTransport(handle))
    result = await cloud.turn(_talk(80_000))
    assert result["final"].endswith("end") and len(cloud.bodies) == len(cloud.answered) == 2
    assert 1_024 <= cloud.bodies[1]["max_tokens"] < cloud.bodies[0]["max_tokens"]


@pytest.mark.parametrize("room, asked", [(500, []), (3_000, [3_000]), (90_000, [None]), (None, [None])])
async def test_where_the_window_is_full_a_cut_answer_stays_as_it_is(room, asked):
    from types import SimpleNamespace

    from server.orchestrator import model_step
    sent = []

    async def request(extra=None, max_tokens=None):
        sent.append(max_tokens)
        return SimpleNamespace(content="end", finish_reason="stop", tool_calls=[])
    cut = SimpleNamespace(content="begun", finish_reason="length", tool_calls=[])
    adapter = SimpleNamespace(_provider=SimpleNamespace(max_tokens=8_192, output_ceiling=8_192))
    done = await model_step._recover_truncation(adapter, cut, request, model_call.TurnRecovery(), None,
                                                left=lambda written: room)
    assert sent == asked and done.finish_reason == ("stop" if asked else "length")


@pytest.mark.parametrize("room, asked, answer", [(3_000, 3_000, "begunend"), (8_192, 8_192, "begunend"), (54_384, 54_384, "end"),
                                                 (90_000, 64_000, "end"), (None, 64_000, "end")])
async def test_the_limit_is_raised_to_what_the_window_holds(room, asked, answer):
    """Raised, the reply is written anew; where the window holds no more than it had, it is continued."""
    from types import SimpleNamespace

    from server.orchestrator import model_step
    sent = []

    async def request(extra=None, max_tokens=None):
        sent.append(max_tokens)
        return SimpleNamespace(content="end", finish_reason="stop", tool_calls=[])
    cut = SimpleNamespace(content="begun", finish_reason="length", tool_calls=[])
    adapter = SimpleNamespace(_provider=SimpleNamespace(max_tokens=8_192, output_ceiling=64_000))
    after = await model_step._recover_truncation(adapter, cut, request, model_call.TurnRecovery(), None, left=lambda written: room)
    assert sent == [asked] and after.content == answer


async def test_claude_and_the_users_own_server_have_no_such_room(monkeypatch):
    """Claude's provider clears old results itself, so what Arslan holds is more than what counts; a local window is a guess."""
    from server.orchestrator import model_step

    def left(adapter):
        call = model_step._Call(adapter, "S", [], {"role": "user", "content": "q"}, tools=None, schemas=None, forced=False,
                                state=model_call.TurnRecovery(), status="", drops=None, conversation_id=None, step=None)
        return call.left("written")
    assert left(LLMAdapter("anthropic", "claude-opus-5-6", api_key="k")) is None
    assert left(Cloud(monkeypatch, 1, base_url="http://localhost:1234/v1", provider="custom").adapter) is None
    assert 114_000 < left(Cloud(monkeypatch, 1, **RELAY).adapter) < 115_200


def test_a_steps_status_goes_with_its_step_when_the_turn_is_trimmed():
    """Alone it would be the newest unit, the only one that is always kept, and the results it follows would go. When the
    step alone is too large, its oldest results are left out, never the status."""
    from arslan.llm import trajectory
    from arslan.runtime_policy import bounded_history

    def step(n, *sizes):
        calls = [{"id": f"c{n}{i}", "name": "web_search", "arguments": {}, "arguments_raw": "{}"} for i in range(len(sizes))]
        return [trajectory.assistant("", calls), *(trajectory.tool_result(f"c{n}{i}", "web_search", "r" * size)
                                                   for i, size in enumerate(sizes)), trajectory.status(f"status {n}")]
    convo = [trajectory.request("q"), *step(1, 9_000), *step(2, 9_000)]
    kept, trimmed = bounded_history(convo, max_chars=12_000)
    assert trimmed and kept == convo[4:]
    kept = trajectory.shrink_group(step(1, 9_000), 100, lambda messages: sum(len(m["content"]) for m in messages))
    assert [m["content"][:8] for m in kept] == ["", trajectory.OMITTED_RESULT[:8], "status 1"]        # too large even so
    kept, _ = bounded_history([trajectory.request("q"), *step(1, 9_000, 9_000)], max_chars=12_000)
    assert [m["content"][:8] for m in kept[-4:]] == ["", trajectory.OMITTED_RESULT[:8], "rrrrrrrr", "status 1"]


async def test_a_conversation_with_the_users_server_goes_on(monkeypatch, execution_db):
    """llama.cpp reached by its Tailscale name, 32k: every turn was refused, for good."""
    from server.orchestrator import arslan
    from server.services import turn_facts

    async def no_facts(conversation_id, message):
        return []
    monkeypatch.setattr(turn_facts, "extract", no_facts)
    cloud = Cloud(monkeypatch, 32_768, "request ({asked} tokens) exceeds the available context size ({window} tokens)",
                  base_url="http://mac.tail1234.ts.net:1234/v1", model="llama-3.1-8b", provider="custom")
    for i in range(12):
        await memory.add_message("c", "user", f"question {i}")
        await memory.add_message("c", "arslan", f"{i} " + "word " * 2_400)
    await arslan.handle_user_message("c", "and next?", lambda event: None)
    assert len(cloud.answered) >= 1 and cloud.answered[0].get("tools")
