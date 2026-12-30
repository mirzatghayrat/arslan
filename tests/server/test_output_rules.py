"""0.1.58 §2: the answer prompt asks for answers the window can use — code blocks for things
to paste, full local paths (they open in the reader), long deliverables as files with a short
summary — in the cached stable prefix, so it costs nothing per turn."""
from server.orchestrator import answer_rules, arslan


def test_the_output_rules_are_in_the_stable_prefix():
    prefix = arslan._ANSWER_STABLE_PREFIX
    assert answer_rules.WHAT_YOU_WRITE in prefix
    for phrase in ("fenced code block", "full path", "is saved as a file", "2–5 lines"):
        assert phrase in answer_rules.WHAT_YOU_WRITE, phrase
