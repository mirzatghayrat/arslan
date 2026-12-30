"""SMART-3 and SMART-4 (v0.1.64, docs/plans/0164/SMART-feels-smart.md): guide the user when blocked, and follow the
user's focus. Prompt text only, each in the line that covers its subject (docs/sessions.md §12 rule 3), so no
second list; none is in the line about chatting. Whether replies get better is SMART-5's bench
(scripts/kernel_bench/smart_bench.py), not something pytest can show.
"""
import re

from server.orchestrator import answer_rules, arslan

# SMART-3: guide when blocked.
BLOCKED = "When something outside you is in the way"
GUIDE = (
    "say what is wrong in one line",
    "the one step the user takes and where",
    "the exact command or Settings path",
    "Tell me when it's done and I'll retry.",
)
# SMART-4: follow the user's focus.
ANSWER_FIRST = "Answer first. A short question gets one to three sentences"
CORRECTED = "If you were wrong or hadn't checked, say so in a few words"
NO_OFFER = "no closing offer unless there is a real next step"
AMBIGUOUS = "when what they named fits two things"
PRIVATE = "Leave other apps' private settings and data alone"
UNREAD = "Cite only pages you opened."
POINTS = (BLOCKED, *GUIDE, ANSWER_FIRST, CORRECTED, NO_OFFER, AMBIGUOUS, PRIVATE, UNREAD)


def _bullets(text: str) -> list[str]:
    return re.split(r"\n- ", text)[1:]


def _bullet_with(phrase: str) -> str:
    found = [b for b in _bullets(arslan._ANSWER_STABLE_PREFIX) if phrase in b]
    assert len(found) == 1, (phrase, found)
    return found[0]


def test_every_point_is_in_how_you_work():
    for point in POINTS:
        assert point in arslan._ANSWER_STABLE_PREFIX, point


def test_each_point_extends_an_existing_line():
    """Folded, not stacked: each sits in the bullet that covers its subject, and in one only."""
    assert all(g in _bullet_with(BLOCKED) for g in GUIDE)
    assert ANSWER_FIRST in _bullet_with("Reply in the user's language and match them")       # for every reply
    assert ANSWER_FIRST not in _bullet_with("After a piece of work, a few lines: the outcome first")
    assert CORRECTED in _bullet_with("When they say you are wrong or ask whether you really checked")
    assert NO_OFFER in _bullet_with("No servile openers")
    assert AMBIGUOUS in _bullet_with("Ask only when the answer is something only they know")
    assert PRIVATE in answer_rules.SAFETY
    assert UNREAD in _bullet_with("For anything current")


def test_the_examples_name_the_cases_the_card_lists():
    failing = _bullet_with(BLOCKED)
    for case in ("a permission", "a missing tool", "a machine you can't reach"):
        assert case in failing, case
    # A sandbox stop has its own note (find a way, or ask to leave with a reason), not a command to hand the user.
    assert "sandbox" not in failing
    assert "unless the user asks" in _bullet_with(PRIVATE)
    # Settings first: the command fails in Terminal without Full Disk Access (#673 review).
    assert failing.index("System Settings ›") < failing.index("sudo systemsetup")


def test_the_chat_paragraph_is_untouched():
    for point in POINTS:
        assert point not in _bullet_with("Chat: talk like a person"), point


def test_every_new_line_is_in_the_cached_stable_prefix_of_chat_and_background_work():
    for route in (None, arslan.BACKGROUND_SYSTEM):
        system = arslan._build_answer_system(route=route) if route else arslan._build_answer_system()
        for point in POINTS:
            assert point in system.stable, point
            assert point not in system.volatile, point
