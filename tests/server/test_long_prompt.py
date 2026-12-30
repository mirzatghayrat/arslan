"""The long prompt: its text is a design decision (settled 2026-12-30), so it is held whole, by its hash."""
import hashlib
import re

from server.config import settings
from server.orchestrator import answer_rules as rules
from server.orchestrator import arslan, turn_context
from server.registry import tool_defs

#: Of the settled file, `{version}` not filled in. The file ends with a newline, the prefix doesn't.
SETTLED = "b1e1a487c59b022a94d7e8b928a213369ddccb18997ab059b355dfe08ec46ba5"

PIECES = (rules.WHO_ARSLAN_IS, rules.WHAT_THE_REQUEST_CALLS_FOR, rules.HOW_YOU_WORK, rules.YOUR_TOOLS,
          rules.WHAT_YOU_WRITE, rules.HONESTY, rules.SAFETY, rules.ABOUT_YOURSELF)


def test_the_text_is_the_settled_one_with_the_running_version_filled_in():
    named = f"You are Arslan {settings.app_version}."
    assert rules.ANSWER_STABLE_PREFIX.count(named) == 1 and "{" not in rules.ANSWER_STABLE_PREFIX
    text = rules.ANSWER_STABLE_PREFIX.replace(named, "You are Arslan {version}.")
    assert hashlib.sha256(f"{text}\n".encode()).hexdigest() == SETTLED


def test_the_pieces_join_with_nothing_between_and_nothing_after():
    assert "".join(PIECES) == rules.ANSWER_STABLE_PREFIX
    assert all(piece.startswith("\n\n") and piece[2] != "\n" for piece in PIECES[1:])
    assert all(piece == piece.rstrip() for piece in PIECES)              # what follows brings its own blank line
    assert arslan.BACKGROUND_SYSTEM.startswith("\n\n")


def test_every_tool_the_text_names_exists():
    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", rules.ANSWER_STABLE_PREFIX))
    assert turn_context.OPEN.startswith("<turn_context ")                # the one such word that is no tool
    tools = named - {"turn_context"}
    assert {"run_command", "web_search", "my_status", "ask_user_choice", "move_to_trash"} <= tools
    assert tools <= set(tool_defs.SCHEMAS), tools - set(tool_defs.SCHEMAS)
