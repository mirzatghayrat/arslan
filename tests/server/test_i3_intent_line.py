"""v0.1.66 I3 (plan 2026-11-29-0165 §4): the intent line in "How you work". Whether it helps is I2's intent cases on
the bench (scripts/kernel_bench/tasks_intent.py), not something pytest can show; this pins the text and what it
replaced."""
import re

from server.orchestrator import answer_rules as rules


def _bullet(start: str) -> str:
    found = [b for b in re.split(r"\n- ", rules.HOW_YOU_WORK)[1:] if b.startswith(start)]
    assert len(found) == 1
    return found[0]


def _intent() -> str:
    return _bullet("Use the lightest means that gets there")


def test_what_done_looks_like_comes_first():
    assert _bullet("Before a task of several steps").startswith("Before a task of several steps, settle what done looks like.")


def test_means_go_from_light_to_heavy_in_order():
    line = _intent()
    steps = ("read;", "use what already exists;", "make something in the working folder;", "only then change the system")
    assert [line.index(s) for s in steps] == sorted(line.index(s) for s in steps)
    assert "(install, delete, change settings, send)" in line


def test_a_heavier_step_is_proposed_a_named_one_done_and_a_card_is_the_proposal():
    line = _intent()
    assert "If it takes a heavier step than they asked for, do the rest, then propose that step in one line." in line
    assert "A step they named is agreed." in rules.WHAT_THE_REQUEST_CALLS_FOR
    assert "Don't ask in the chat for what a card asks, and don't ask permission for a step the request covers." in line


def test_what_it_replaced_is_gone():
    text = rules.ANSWER_STABLE_PREFIX
    for old in ("Go deeper, not bigger", "Installing software shows the user the command first",
                "could mean two things (Claude Code"):
        assert old not in text, old
    assert len(_intent()) < 760


def test_no_prompt_text_still_promises_a_card_for_every_install():
    from pathlib import Path

    from server.orchestrator import recovery_hints
    from server.registry.tool_defs import terminal
    for module in (terminal, recovery_hints, rules):
        text = " ".join(Path(module.__file__).read_text().split())      # joined across string-literal breaks
        joined = text.replace('" "', "")
        assert "shows the user the command first" not in joined, module.__name__
        assert "Harmless commands just run; deleting" not in joined, module.__name__     # deleting always carded
    description = " ".join(Path(terminal.__file__).read_text().split()).replace('" "', "")
    assert "In the working folder an install runs with no card. To delete, use move_to_trash if you have it: rm is permanent" in description
