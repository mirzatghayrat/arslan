"""K5: a working method that finishes the job (card K5, master plan K-5; ⓪Plan's Q6).

The stable prefix carries five lines:
- finish the job;
- read before you change;
- check after you change;
- read the error before changing approach;
- in research, cite only what was read this turn.
The last one is U13's citation rule, which replaces the research review that C8 deletes. It is in "Your tools" and
"Honesty" (answer_rules.py), the others in "How you work".
"""
from server.orchestrator import answer_rules, arslan

METHOD = (
    "Keep going until every part is there",
    "Work from the real thing: open the file, the data or the page before you change it",
    # beta.4 (toolcall): run it, don't re-read a file just written (Claude Code's rule)
    "Check what you changed by using it: run it, open it, load it.",
    "When a call fails, read the error and try another way",
)
CITE = ("Cite only pages you opened.", "Say what you did not check and what did not work.")


def test_how_you_work_carries_the_working_method():
    for line in METHOD:
        assert line in answer_rules.HOW_YOU_WORK, line
    assert CITE[0] in answer_rules.YOUR_TOOLS and CITE[1] in answer_rules.HONESTY


def test_the_method_is_in_the_cached_stable_part_of_every_answer_system():
    system = arslan._build_answer_system()
    for line in METHOD + CITE:
        assert line in system.stable, line


def test_the_citation_rule_reaches_background_work_too():
    background = arslan._build_answer_system(route=arslan.BACKGROUND_SYSTEM)
    assert all(line in background.stable for line in CITE)
