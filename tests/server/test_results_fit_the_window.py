"""How much of a tool result a turn gives the model where the provider doesn't clear old results itself: by what the turn
is trimmed to, in tokens, so that four reads made side by side are still there at the next step, even where every
character is a token (Chinese)."""
import json
from types import SimpleNamespace

import pytest

from arslan.llm import trajectory
from arslan.llm.adapter import LLMAdapter
from server.orchestrator import context_window, memory, model_call, parallel_reads, tool_loop, turn_tools, untrusted
from server.orchestrator.context_window import Limits, limits_for
from server.orchestrator.model_step import _rendered_tokens
from tests.server.test_window_learned import Cloud, _talk

LONG = "\u6c49" * 60_000
LEFT_OUT = "Some newly fetched content may have been omitted"
MIDDLE = {"base_url": "https://api.openai.com/v1", "model": "gpt-4o", "provider": "openai"}         # 128k, published
LARGE = {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen3.7-plus", "provider": "qwen"}
RELAY = {"base_url": "https://relay.example.com/v1", "model": "someone-new", "provider": "custom"}


@pytest.fixture(autouse=True)
def _plain(monkeypatch, execution_db):
    monkeypatch.delenv("ARSLAN_TOOL_PROTOCOL", raising=False)
    monkeypatch.delenv("ARSLAN_WORKING_TOKEN_BUDGET", raising=False)


def _batch(count=parallel_reads.CONCURRENCY):
    return {"content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {
        "name": "web_search", "arguments": json.dumps({"query": f"q{i}"})}} for i in range(count)]}


def _results(body) -> list[str]:
    return [m["content"].split("\n\n<agent_status")[0] for m in body["messages"] if m["role"] == "tool"]


def _state(adapter, *, convo=(), legacy=False, fits=None, pending=0):
    return SimpleNamespace(adapter=adapter, recovery=model_call.TurnRecovery(fits=fits, legacy=legacy), system="S",
                           schemas=None, convo=list(convo), tool_trace=[], wired_keys=set(), pending_feedback=pending,
                           history_compacted=False)


@pytest.mark.parametrize("room, chars", [
    (None, 8_000), (-5_000, 8_000), (20_000, 8_000), (34_000, 8_000), (40_000, 9_500), (60_000, 14_500), (80_000, 19_500),
    (150_000, 19_500)])
def test_a_result_is_a_quarter_of_the_room_less_its_frame(room, chars):
    assert limits_for(128_000, source="table", server_trims=False, room=room) == Limits(result_chars=chars)
    assert limits_for(128_000, source="learned", server_trims=False, room=room) == Limits(result_chars=chars)


@pytest.mark.parametrize("window, prompt_and_tools, chars", [
    (32_000, 10_000, 8_000), (64_000, 10_000, 8_000), (128_000, 10_000, 12_027), (128_000, 25_000, 8_277),
    (200_000, 25_000, 19_500), (262_144, 25_000, 19_500), (1_000_000, 25_000, 19_500),
    (1_000_000, 90_000, 8_250)])                                    # half the bound is more than what a trim takes off it
def test_the_sum_in_the_docstring(monkeypatch, window, prompt_and_tools, chars):
    monkeypatch.setattr(memory, "_window_of", lambda adapter: (window, "table", False))
    state = _state(Cloud(monkeypatch, 1, **MIDDLE).adapter)
    state.system = "word" * prompt_and_tools
    tool_loop._fit_history(state, [])
    assert context_window.current().result_chars == chars


@pytest.mark.parametrize("source", ["default", "local"])
def test_a_guess_widens_nothing(source):
    assert limits_for(128_000, source=source, server_trims=False, room=150_000) == Limits()


def test_where_the_provider_clears_results_nothing_changes():
    assert limits_for(200_000, room=10_000).result_chars == limits_for(200_000).result_chars == 32_000


@pytest.mark.parametrize("frame", [untrusted.wrap_external, untrusted.wrap_tool_output])
def test_the_largest_result_can_be_replayed_in_the_next_turn(frame):
    """A stored result longer than STORED_RESULT_CHARS, frame and all, keeps the turn from being sent again as it was."""
    top = limits_for(1_000_000, source="table", server_trims=False, room=10**6).result_chars
    assert len(frame("x" * top)) <= turn_tools.STORED_RESULT_CHARS
    assert len(frame("x" * (top + 500))) > turn_tools.STORED_RESULT_CHARS


@pytest.mark.parametrize("where, least, most", [(MIDDLE, 11_000, 16_000), (LARGE, 18_000, 20_000), (RELAY, 7_000, 8_500)],
                         ids=["128k", "1M", "nobody states it"])
async def test_four_long_chinese_results_side_by_side_arrive_and_fit(monkeypatch, where, least, most):
    cloud = Cloud(monkeypatch, 10**9, replies=[_batch()], **where)
    assert (await cloud.turn(execute=LONG))["final"] == "done"
    results = _results(cloud.bodies[1])
    assert len(results) == 4 and all(least < len(text) < most and "characters omitted" in text for text in results)
    state = _state(cloud.adapter)
    bound, _trim_to = tool_loop._in_turn_tokens(state, floor=0)
    assert sum(map(len, results)) < bound and LEFT_OUT not in json.dumps(cloud.bodies[1])


async def test_a_result_that_just_fits_uncut_fits_four_times_over(monkeypatch):
    adapter = Cloud(monkeypatch, 1, **MIDDLE).adapter
    state = _state(adapter)
    state.system = "word" * 15_000
    tool_loop._fit_history(state, [])
    chars = context_window.current().result_chars
    batch = [trajectory.assistant("", [{"id": f"c{i}", "name": "read_file", "arguments": {"path": "a/long/name.md"},
                                        "arguments_raw": '{"path": "a/long/name.md"}'} for i in range(4)]),
             *(trajectory.tool_result(f"c{i}", "read_file", untrusted.wrap_tool_output("\u6c49" * chars)) for i in range(4))]
    assert 8_000 < chars < 19_500
    _bound, trim_to = tool_loop._in_turn_tokens(state, floor=0)
    assert trim_to - 2_000 < _rendered_tokens(batch) <= trim_to


@pytest.mark.parametrize("where", [MIDDLE, LARGE], ids=["128k", "1M"])
def test_four_results_side_by_side_are_still_there_at_the_next_steps(monkeypatch, where):
    state = _state(Cloud(monkeypatch, 1, **where).adapter, convo=[trajectory.request("the question")])
    state.system = "word" * 10_000
    tool_loop._fit_history(state, [])
    full = "\u6c49" * context_window.current().result_chars
    for step, count in enumerate((4, 1, 1)):
        calls = [f"{step}{i}" for i in range(count)]
        state.convo += [trajectory.assistant("", [{"id": c, "name": "read_file", "arguments": {}, "arguments_raw": "{}"}
                                                  for c in calls]),
                        *(trajectory.tool_result(c, "read_file", untrusted.wrap_tool_output(full)) for c in calls)]
        state.pending_feedback = count + 1
        tool_loop._fit_history(state, [])
    assert sum(full in m["content"] for m in state.convo if m["role"] == "tool") == 6


def test_the_prompt_and_the_tools_are_taken_off(monkeypatch):
    state = _state(Cloud(monkeypatch, 1, **MIDDLE).adapter)
    state.system = "word" * 10_000
    tool_loop._fit_history(state, [])
    before = context_window.current().result_chars
    state.system, state.schemas = "word" * 14_000, [{"type": "function", "function": {"name": "a", "description": "word" * 4_000}}]
    tool_loop._fit_history(state, [])
    assert 2_000 <= before - context_window.current().result_chars < 2_020


def test_after_a_refusal_the_results_go_by_what_fitted(monkeypatch):
    state = _state(Cloud(monkeypatch, 1, **LARGE).adapter, fits=88_000)
    tool_loop._fit_history(state, [])
    assert context_window.current().result_chars == 11_500


async def test_a_turn_that_loses_claudes_clearing_goes_by_the_same_rule():
    adapter = LLMAdapter("anthropic", "claude-opus-5-6", api_key="k")
    tool_loop._fit_history(_state(adapter), [])
    context_window.use(memory.limits_for_adapter(adapter))
    assert context_window.current().result_chars == 32_000
    tool_loop._fit_history(_state(adapter, legacy=True), [])
    assert context_window.current() == Limits(result_chars=19_500)


async def test_also_for_the_results_of_the_very_call_that_was_refused(monkeypatch):
    """The refusal comes inside the model call, so the limit is asked for again after it (`_request`)."""
    import httpx

    from tests.server.test_beta_refusal_403 import FORBIDDEN, _a_turn_with_a_big_result
    bodies = await _a_turn_with_a_big_result(
        lambda request: httpx.Response(403, json=FORBIDDEN) if request.headers.get("anthropic-beta") else None, monkeypatch)
    carried = json.dumps(bodies[-1])
    assert "x" * 14_500 in carried and "x" * 19_501 not in carried and "THE-END" in carried


def test_a_pinned_budget_keeps_todays(monkeypatch):
    monkeypatch.setenv("ARSLAN_WORKING_TOKEN_BUDGET", "5000")
    tool_loop._fit_history(_state(Cloud(monkeypatch, 1, **LARGE).adapter), [])
    assert context_window.current() == Limits()


@pytest.mark.parametrize("prompt", [14_000, 20_000])
@pytest.mark.parametrize("window", [32_768, 45_561])                    # stated in a refusal; what the half of a refused turn showed
@pytest.mark.parametrize("count", [1, 4])
def test_one_result_as_long_as_it_may_be_is_never_left_out(monkeypatch, prompt, window, count):
    """In Chinese 8,000 characters are about 8,850 tokens with their frame, more than a learned window's bound may leave."""
    adapter = Cloud(monkeypatch, 1, **LARGE).adapter
    context_window.refused(adapter, window)
    batch, notes = _read(8_850, count=count, letter="\u6c49"), []
    state = _state(adapter, convo=[*_talk(3_000), *batch], pending=len(batch))
    state.system = "word" * prompt
    tool_loop._fit_history(state, notes)
    assert context_window.current().result_chars == 8_000
    whole = [m["content"] for m in state.convo if m["role"] == "tool"] == ["\u6c49" * 8_850] * count
    assert whole is (count == 1) and any(LEFT_OUT in note for note in notes) is not whole


# ── the batch too large to deliver ─────────────────────────────────────────────────────────────────────────────────

def _read(size, count=4, letter="x"):
    return [trajectory.assistant("", [{"id": f"c{i}", "name": "web_extract", "arguments": {}, "arguments_raw": "{}"}
                                      for i in range(count)]),
            *(trajectory.tool_result(f"c{i}", "web_extract", letter * size) for i in range(count))]


@pytest.mark.parametrize("where, size, letter, said", [
    (LARGE, 50_000, "x", False),                                    # 200,000 characters, 50,000 tokens: it all arrives
    (LARGE, 50_000, "\u6c49", True),                                # as many tokens as characters: it doesn't
    ({"base_url": "http://localhost:1234/v1", "provider": "custom"}, 23_000, "x", False),    # bounded in characters there
    ({"base_url": "http://localhost:1234/v1", "provider": "custom"}, 25_000, "x", True)])
def test_the_note_that_something_was_left_out_is_there_exactly_when_it_was(monkeypatch, where, size, letter, said):
    batch, notes = _read(size, letter=letter), []
    state = _state(Cloud(monkeypatch, 1, **where).adapter, convo=[*_talk(3_000), *batch], pending=len(batch))
    tool_loop._fit_history(state, notes)
    whole = [m["content"] for m in state.convo if m["role"] == "tool"] == [letter * size] * 4
    assert whole is not said and any(LEFT_OUT in note for note in notes) is said
