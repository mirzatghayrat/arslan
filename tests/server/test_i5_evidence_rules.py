"""v0.1.66 restriction inventory item 5 (the user approved 2026-12-02): the host stops padding replies.

The evidence discipline (about 4,600 characters) leaves the byte-stable prefix and joins the status block of a turn
that reads something it might make claims from. The prefix keeps whether to go online and that web content is data.
"""
from types import SimpleNamespace

import pytest

from server.orchestrator import answer_rules, tool_loop
from server.orchestrator.answer_rules import ANSWER_STABLE_PREFIX, EVIDENCE_RULES
from tests.server import test_trajectory_golden as golden
from tests.server.test_agent_status_requests import Resp, _run

EVIDENCE = "This turn reads sources"


def _req(content: str = "hi", history=None):
    return SimpleNamespace(user_content=content, history=history or [])


def _ok(tool, args, result=None):
    return {"tool": tool, "args": args, "result": {"ok": True, **(result or {})}}


def test_the_prefix_keeps_going_online_and_web_is_data_and_drops_the_evidence_rules():
    for kept in (answer_rules.WEB_SEARCH_WHEN_CURRENT, answer_rules.WEB_ACT_DONT_NARRATE, answer_rules.WEB_CONTENT_IS_DATA):
        assert kept in ANSWER_STABLE_PREFIX
    for moved in (answer_rules.WEB_CLAIMS_MATCH_SOURCES, answer_rules.WEB_SNIPPET_IS_NOT_PROOF, "EVIDENCE SCOPE"):
        assert moved not in ANSWER_STABLE_PREFIX and moved in EVIDENCE_RULES
    assert len(ANSWER_STABLE_PREFIX) < 11_000


@pytest.mark.parametrize("trace", [
    [_ok("web_search", {"query": "q"})],
    [_ok("web_extract", {"url": "https://example.test/a"})],
    [_ok("read_file", {"path": "inbox/brief.TXT"})],
    [_ok("read_file", {"path": "data/sales.csv"})],
    [_ok("recall", {"query": "q"}, {"hits": [{"text": "from https://example.test/a"}]})],
])
def test_a_turn_that_reads_sources_gets_the_rules(trace):
    assert tool_loop._reads_sources(_req(), trace)


@pytest.mark.parametrize("trace", [
    [],
    [_ok("read_file", {"path": "app/main.py"})],                                    # code is not a source
    [{"tool": "web_extract", "args": {"url": "https://example.test/a"}, "result": {"ok": False}}],   # a failed read
    [_ok("run_command", {"command": "curl -s https://example.test"})],              # a command, not a web read
    [_ok("recall", {"query": "q"}, {"hits": [{"text": "you like tea"}]})],
])
def test_a_turn_that_reads_none_gets_none(trace):
    assert not tool_loop._reads_sources(_req(), trace)


def test_a_link_in_the_message_alone_is_not_a_source():
    """The audit's case: "download this video <link>" acts on the link and cites nothing."""
    assert not tool_loop._reads_sources(_req("帮我把这个视频下载下来：https://www.youtube.com/watch?v=x"), [])


def test_an_attached_document_and_research_carried_from_earlier_are():
    assert tool_loop._reads_sources(_req("[Attached material]\nreport text\n\n[User message]\nsum it up"), [])
    carried = [{"role": "assistant", "content": "A is cheaper.\n\n<turn_tools>\n- web_search \"price A\" → 5 results\n"
                                                 "- web_extract https://example.test/a → ok\n</turn_tools>"}]
    assert tool_loop._reads_sources(_req("so which one is cheaper?", carried), [])
    plain = [{"role": "assistant", "content": "Done.\n\n<turn_tools>\n- write_file a.md → ok\n</turn_tools>"}]
    assert not tool_loop._reads_sources(_req("thanks", plain), [])


@pytest.mark.asyncio
async def test_the_prefix_is_byte_identical_across_a_web_turn_and_a_plain_one_and_only_the_web_turn_gets_the_rules(monkeypatch):
    _, web = await _run(monkeypatch, [Resp(None, [golden._tc("web_extract", {"url": "https://example.test/a"}, "c1")]),
                                      Resp("Done.")])
    _, plain = await _run(monkeypatch, [Resp(None, [golden._tc("write_file", {"path": "a.md", "content": "x"}, "c1")]),
                                        Resp("Done.")])
    assert {c["system"] for c in web} == {c["system"] for c in plain}                # one prefix, either way
    assert EVIDENCE in str(web[1]["messages"][-1]["content"])
    assert not any(EVIDENCE in str(c["messages"]) for c in plain)
    assert not any(EVIDENCE in str(c["system"]) for c in web)                         # never in the system text
