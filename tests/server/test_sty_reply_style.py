"""STY (v0.1.64): warm but not fake in chat; four rules for reports (docs/plans/0164/STY-reply-style.md).

These tests pin only that the prompt carries the rules, in the cached stable prefix, and the words
that say to match the user's register. Whether replies read better is the user's read
of 20 side-by-side replies plus the M64 bench, not something pytest can show.
"""
from server.orchestrator import answer_rules, arslan

CHAT = "\n- Chat: talk like a person, short and relaxed, no lists."
REGISTER = "match them: brief and warm in chat, crisp at work."

WARM_NOT_FAKE = (
    "Warmth is saving them effort, not stock sympathy.",
    "Don't guess or name their feelings",
    "or show off what you remember",
    "give life advice unasked",
    REGISTER,                                      # their length too
    "say you'll remember or follow up only when it was really saved",
)

REPORT_RULES = (
    "the outcome first, and if something failed or isn't finished, that is the outcome",
    "one action per sentence, numbered steps",
    "one name for one thing",
    "who did it (\"I saved…\")",
    "Write results, steps and errors so they can't be misread",      # these, not chatting
)


def test_the_register_paragraph_is_kept_word_for_word():
    assert CHAT in answer_rules.WHAT_THE_REQUEST_CALLS_FOR
    assert REGISTER in answer_rules.WHAT_YOU_WRITE


def test_warm_not_fake_sits_with_the_register_paragraph():
    for line in WARM_NOT_FAKE:
        assert line in answer_rules.WHAT_YOU_WRITE + answer_rules.HONESTY, line
    assert answer_rules.WHAT_YOU_WRITE.index(REGISTER) < answer_rules.WHAT_YOU_WRITE.index(WARM_NOT_FAKE[0])


def test_report_rules_live_in_the_working_method_not_the_chat_paragraph():
    for line in REPORT_RULES:
        assert line in answer_rules.WHAT_YOU_WRITE, line
        assert line not in answer_rules.WHO_ARSLAN_IS + answer_rules.WHAT_THE_REQUEST_CALLS_FOR, line
    assert "Keep words like because and so" in answer_rules.WHAT_YOU_WRITE


def test_every_new_line_is_in_the_cached_stable_prefix():
    """K3: new text in the per-turn part would break the prompt cache."""
    system = arslan._build_answer_system()
    for line in WARM_NOT_FAKE + REPORT_RULES:
        assert line in system.stable, line
        assert line not in system.volatile, line


def test_a_background_run_ends_with_a_report_in_three_parts():
    text = arslan.BACKGROUND_SYSTEM
    assert "written as a report (outcome first, one action per sentence" in text
    for part in ("what you checked yourself, with the evidence",
                 "what the user should look at, at most one or two things",
                 "what you did not check (not run, failed, or only stated)"):
        assert part in text, part
    assert "concise result" not in text
