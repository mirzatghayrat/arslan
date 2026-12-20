"""W2: the short system prompt, and the guards on wording that are off with it, for the listed models only."""
import pytest

from arslan.llm.cached_system import build_cached_system
from server.config import settings
from server.orchestrator import answer_guards, answer_rules, arslan, run_trace, tool_loop
from tests.server import test_trajectory_golden as golden

SHORT, TODAY = "claude-fable-5-2", "claude-opus-5-5"
CALL_AS_TEXT = '{"tool": "web_search", "args": {"query": "x"}}'


@pytest.mark.parametrize("model, short", [
    (SHORT, True), ("anthropic/Claude-Fable-5-2", True), ("claude-fable-5-2-20261101", True),
    (TODAY, False), ("claude-fable-5", False), ("claude-fable-5-1", False), ("claude-fable-5-20", False),
    ("claude-fable-5-2-mini", False), ("my-claude-fable-5-2", False), ("", False), (None, False),
])
def test_only_a_listed_model_takes_it(model, short):
    assert answer_rules.takes_short_prompt(model) is short


def test_it_replaces_the_whole_prefix_and_keeps_what_a_route_added():
    system, short = answer_rules.for_model(arslan._build_answer_system(route="\n\nROUTE"), SHORT)
    assert short and system == f"{answer_rules.SHORT_PROMPT}\n\nYou are Arslan {settings.app_version}.\n\nROUTE"
    assert system.stable == answer_rules.SHORT_STABLE_PREFIX and system.volatile == "\n\nROUTE"    # still cached


def test_another_model_or_another_callers_prompt_is_left_alone():
    own = arslan._build_answer_system()
    assert answer_rules.for_model(own, TODAY) == (own, False)
    for other in ("SYS", str(own), build_cached_system("A judge.", "")):
        assert answer_rules.for_model(other, SHORT) == (other, False)


def test_off_the_list_everything_is_back(monkeypatch):
    monkeypatch.setattr(answer_rules, "SHORT_PROMPT_MODELS", ())
    own = arslan._build_answer_system()
    assert answer_rules.for_model(own, SHORT) == (own, False)


async def _turn(monkeypatch, model, replies, system=None):
    adapter = golden._Recorder([golden._Resp(text) for text in replies])
    adapter.model = model
    monkeypatch.setattr(tool_loop, "_get_adapter", lambda: adapter)
    result = await tool_loop.run_native(
        system=system or arslan._build_answer_system(), user_content="save a table", history=[],
        emit=lambda e: None, on_chunk=lambda c: None, resolve_tools=golden._resolve)
    return result, adapter


GUARDED = ["I searched and found it.", "I'll fetch that for you now.", "I cannot write the file to your folder."]


@pytest.mark.parametrize("said", GUARDED)
async def test_the_answers_wording_stands_on_the_short_prompt(monkeypatch, said):
    result, adapter = await _turn(monkeypatch, SHORT, [said, "Another answer."])
    assert result["final"] == said and len(adapter.calls) == 1 and result["short_prompt"] is True
    assert adapter.calls[0]["system"].startswith(answer_rules.SHORT_STABLE_PREFIX)
    assert answer_rules.WEB_HEADER not in adapter.calls[0]["system"]


@pytest.mark.parametrize("said", GUARDED)
async def test_another_model_is_still_asked_again(monkeypatch, said):
    result, adapter = await _turn(monkeypatch, TODAY, [said, "Another answer."])
    assert result["final"] == "Another answer." and len(adapter.calls) == 2 and result["short_prompt"] is False
    assert adapter.calls[0]["system"].startswith(answer_rules.ANSWER_STABLE_PREFIX)


async def test_a_listed_model_on_another_prompt_keeps_the_guards(monkeypatch):
    result, adapter = await _turn(monkeypatch, SHORT, [GUARDED[0], "Another answer."], system="SYS")
    assert result["final"] == "Another answer." and len(adapter.calls) == 2


async def test_a_call_written_as_text_is_still_sent_back(monkeypatch):
    result, adapter = await _turn(monkeypatch, SHORT, [CALL_AS_TEXT, "Here it is."])
    assert result["final"] == "Here it is." and len(adapter.calls) == 2


def test_an_earlier_text_may_stand_by_the_same_rule():
    for said in GUARDED[:2]:
        assert not answer_guards._stands(said, [], set())
        assert answer_guards._stands(said, [], set(), short_prompt=True)
    assert not answer_guards._stands(CALL_AS_TEXT, [], set(), short_prompt=True)


async def test_the_run_records_the_prompt_really_sent(monkeypatch):
    record = {"system_prompt": f"{arslan._build_answer_system()}\n\nCONTEXT"}
    token = run_trace._prompt.set(record)
    try:
        await _turn(monkeypatch, SHORT, ["Done."])
    finally:
        run_trace._prompt.reset(token)
    assert record["system_prompt"] == f"{answer_rules.SHORT_STABLE_PREFIX}\n\nCONTEXT"
