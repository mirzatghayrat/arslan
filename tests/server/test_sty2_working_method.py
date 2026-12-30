"""STY2 (v0.1.64): how Arslan does work, "deeper, not bigger" (docs/plans/0164/STY-reply-style.md § STY2).

Four points are in the answer prompt (answer_rules.py), each in the line that covers its subject rather than in a
second list (docs/sessions.md §12 rule 3). `BACKGROUND_SYSTEM` gets one line for points 1-3 and a short "Suggestions,
not done" part; STY's three-part ending already carries point 4. The lines about chatting carry none of them.
Whether runs get better is the 27-task bench and the "done without evidence" count
(scripts/kernel_bench/done_without_evidence.py), not something pytest can show.
"""
import re

from server.orchestrator import answer_rules, arslan

DEEPER = "at the size they asked for"
RAW = "open the file, the data or the page before you change it or make claims about it, not from memory or a summary"
CITE = "Cite only pages you opened."
RUN = "run it, open it, load it. Don't reason that it should work"
EVIDENCE = "Say something is done, saved, sent or running only when a tool result in this conversation shows it."
POINTS = (DEEPER, RAW, CITE, RUN, EVIDENCE)

# The two lines about chatting: how to talk, and warm but not fake (STY, #452). STY2's points stay out of them.
CHAT = "Chat: talk like a person, short and relaxed, no lists."
WARM = ("Warmth is saving them effort, not stock sympathy. Don't guess or name their feelings, give life advice unasked, "
        "or show off what you remember. No servile openers, and no closing offer unless there is a real next step. "
        "Introduce yourself only when greeting or asked.")


def _bullets(text: str) -> list[str]:
    return [b for b in re.split(r"\n- ", text)[1:]]


def _bullet_with(text: str, phrase: str) -> str:
    found = [b for b in _bullets(text) if phrase in b]
    assert len(found) == 1, (phrase, found)
    return found[0]


def test_the_four_points_are_in_how_you_work():
    for point in POINTS:
        assert point in arslan._ANSWER_STABLE_PREFIX, point


def test_three_points_extend_k5s_lines_and_one_is_new():
    text = arslan._ANSWER_STABLE_PREFIX
    assert RAW in _bullet_with(answer_rules.HOW_YOU_WORK, "Work from the real thing")
    assert CITE in _bullet_with(answer_rules.YOUR_TOOLS, "For anything current")
    assert RUN in _bullet_with(answer_rules.HOW_YOU_WORK, "Check what you changed by using it")
    assert EVIDENCE in _bullet_with(answer_rules.HONESTY, "Runtime budget and task-progress results")
    assert _bullet_with(text, DEEPER).startswith('"Make", "fix", "change", "send": do it now')
    assert "For questions about yourself" in answer_rules.ABOUT_YOURSELF     # SMART-2's self-state line (#677)
    assert len(_bullets(answer_rules.HOW_YOU_WORK)) == 11


def test_extras_are_suggested_at_the_end_not_built():
    line = _bullet_with(answer_rules.WHAT_THE_REQUEST_CALLS_FOR, DEEPER)
    assert "Extras go at the end as suggestions, not done." in line
    assert "A step they named is agreed." in line


def test_the_evidence_line_names_what_counts_and_asks_for_what_was_not_checked():
    assert "only when a tool result in this conversation shows it" in _bullet_with(answer_rules.HONESTY, EVIDENCE)
    assert "Say what you did not check and what did not work." in answer_rules.HONESTY


def test_the_chat_lines_are_exactly_these_and_carry_no_working_point():
    assert _bullets(answer_rules.WHAT_THE_REQUEST_CALLS_FOR)[0] == CHAT
    assert _bullets(answer_rules.WHAT_YOU_WRITE)[-1] == WARM
    for point in POINTS:
        assert point not in CHAT + WARM, point


def test_every_new_line_is_in_the_cached_stable_prefix():
    system = arslan._build_answer_system()
    for point in POINTS:
        assert point in system.stable, point
        assert point not in system.volatile, point


def test_background_work_gets_one_line_for_points_one_to_three_and_a_suggestions_part():
    text = arslan.BACKGROUND_SYSTEM
    assert "Go deeper, not bigger: work from the raw material, run what can be run, and don't widen the scope" in text
    assert "a short fourth part, 'Suggestions, not done'" in text
    assert text.count("Suggestions, not done") == 1
    # Point 4 is STY's three-part ending, not a second copy.
    assert EVIDENCE not in text
    assert "what you did not check (not run, failed, or only stated)" in text
    # The fourth part comes after the three, and only when there's something real to suggest.
    assert text.index("what you did not check") < text.index("Suggestions, not done")
    assert "only when there is something real to suggest" in text
