"""Where the two questions about what a turn took in meet: how it came by its mark (`by`, which decides whether its reply
passes the mark on), and whether a text that isn't the user's own is in view (`others`, which decides whose words its
notes hold). Neither answers the other."""
import dataclasses

import pytest

from server.orchestrator import untrusted
from server.services import net_policy
from tests.server.test_learning_after_delete import CID, chat  # noqa: F401 -- the fixture
from tests.server.test_tools_whose_words import (  # noqa: F401 -- the fixture
    ARSLANS, BREW, HABIT, _stored, turn)


@pytest.mark.parametrize("whose, marks", [("read", True), ("kept", False), (None, False)])
async def test_the_turn_after_one_shown_a_note_is_marked_by_its_reply(turn, monkeypatch, whose, marks):  # noqa: F811
    """The next one doesn't have the note, but the reply that could say what it says."""
    await _stored(HABIT, kind="experience", core=None, actor=dataclasses.replace(ARSLANS, words_from=whose))
    marked = []
    for said in ("Is steering easier at night?", "What time is it?"):
        monkeypatch.setattr(net_policy, "_outside", {})
        await turn(said)
        marked.append(net_policy.outside_seen(CID))
    assert marked == [marks, marks]


@pytest.fixture
def holder():
    """A turn's own record of what it took in."""
    token = untrusted.track_turn("c-9")
    yield untrusted._EXTERNAL.get()
    untrusted._EXTERNAL.reset(token)


@pytest.mark.parametrize("tool, result, took_in, others", [
    ("web_extract", {"ok": True, "content": BREW}, True, True),
    ("recall", {"ok": True, "results": [BREW]}, True, False),               # which notes it showed says that apart
    ("remember", {"ok": True}, False, False),
    ("memory_note", {"ok": True, "entries": [{"id": "n-1", "content": BREW}]}, False, False),       # nor here
    ("remember", {"ok": False, "external": True, "error": BREW}, True, True),       # on INB2's list, and says it holds others' text
    ("run_command", {"ok": True, "exit_code": 0, "stdout": BREW}, False, True)])
def test_a_result_answers_each_question_by_itself(holder, monkeypatch, tool, result, took_in, others):
    from server.orchestrator import tool_loop
    tool_loop._record_tool_result(tool, {"command": "ls"}, result, lambda _event: None, [], "", [])
    assert (untrusted.took_in(), holder["others"]) == (took_in, others)


@pytest.mark.parametrize("by", [untrusted.FOLLOWED, untrusted.REPLAYED, untrusted.TOOK_IN])
def test_however_a_turn_came_by_its_mark_others_text_is_in_view(holder, by):
    untrusted.mark_external(BREW, by=by)
    assert (holder["by"], holder["others"]) == (by, True)
    with untrusted.carried(True, text=BREW, by=by):
        token = untrusted.track_turn("c-9")
        inner = untrusted._EXTERNAL.get()
        assert (inner["by"], inner["others"]) == (by, True)
        untrusted.end_turn(token)
