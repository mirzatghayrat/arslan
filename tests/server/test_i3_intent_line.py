"""v0.1.66 I3 (plan 2026-11-29-0165 §4): the intent line in "How you work". Whether it helps is I2's intent cases on
the bench (scripts/kernel_bench/tasks_intent.py), not something pytest can show; this pins the text and what it
replaced."""
import re

from server.orchestrator import answer_rules as rules
from server.orchestrator import arslan


def _intent() -> str:
    found = [b for b in re.split(r"\n- ", arslan._CAPABILITY_SELF)[1:] if b.startswith("Before a task of several steps")]
    assert len(found) == 1
    return found[0]


def test_goal_done_and_wont_do_come_first():
    assert _intent().startswith("Before a task of several steps, settle the goal, what done looks like, and what you won't do.")


def test_means_go_from_light_to_heavy_in_order():
    line = _intent()
    steps = ("read;", "use what already exists;", "make something in the working folder;", "only then change the system")
    assert [line.index(s) for s in steps] == sorted(line.index(s) for s in steps)
    assert "(install into the system, delete, change settings, send)" in line
    # v0.1.66 restriction item (4): a tool fetched for the job is light; a system install's card is the proposal
    assert "Getting a missing tool for the job is light: run it with uvx or npx" in line
    assert "an install into the system goes through outside_sandbox, and its card is the proposal" in line


def test_a_heavier_step_is_proposed_a_named_one_done_and_a_card_is_the_proposal():
    line = _intent()
    assert "A step heavier than the request implies is proposed in one line first, not done" in line
    assert "a step the request names, on what it names, is just done" in line
    assert "A confirmation card that is actually on screen for that step is the proposal: don't also ask in the chat" in line
    assert "with nobody to answer, list it as a suggestion" in line          # background and goal runs see this block


def test_what_it_replaced_is_gone():
    text = arslan._CAPABILITY_SELF
    for old in ("Go deeper, not bigger", "Installing software shows the user the command first",
                "could mean two things (Claude Code"):
        assert old not in text, old
    assert not hasattr(rules, "WORK_DEEPER_NOT_BIGGER")
    assert len(rules.WORK_INTENT) < 1000          # (4) added the tool-routes sentence (about 200 characters)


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
    assert "In the working folder a delete or install runs with no card; such a delete is permanent" in description
