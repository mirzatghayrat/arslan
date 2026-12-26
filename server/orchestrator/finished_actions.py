"""What this turn already did, for a model whose history was trimmed: it may no longer see its own calls, and a message
it doesn't remember sending is sent again. The host names the finished calls; it doesn't stop a repeat, which is
sometimes right (a key pressed again).

Read from the turn's own trace, so nothing more is stored (the action journal keeps no arguments). A summary can hold
words from outside (a page's text in a message): each call is one cleaned line without angle brackets, so it can't
close or fake one of the host's blocks, and the list stands in the frame of data, never of instructions.
"""
from __future__ import annotations

from collections import Counter

from server.orchestrator import untrusted
from server.orchestrator.turn_state import TurnState

ARGS_MAX = 120          # characters of one call's arguments
LISTED = 30             # the newest calls, one line each; older ones are counted by tool
COUNTED = 20            # tools in that count
HEAD = ("These actions of this turn already succeeded. The history was trimmed, so you may not see them above. If one is "
        "needed again, call it again as usual. Oldest first:")
_BRACKETS = str.maketrans("<>", "‹›")
#: Calls `effect_of` doesn't know as reads, though they change nothing (with tool_loop._LOOKS_ONLY).
_ASKS_ONLY = frozenset({"ask_user_choice"})


def _line(tool: str, args: dict, result: dict | None = None) -> str:
    """One call, as its step shows it (`card_purpose.args_summary`), cleaned before it is cut."""
    from arslan.companion.content_policy import contains_secret_data
    from server.services import card_purpose, tool_review
    if contains_secret_data(args):
        return f"{tool} (arguments left out: they look like they hold a secret)"
    shown = tool_review.shown_args(tool, args, result)
    said = untrusted.clean_name(card_purpose.args_summary(shown, 2_000), 2_000).translate(_BRACKETS)
    return f"{tool} {said[:ARGS_MAX] + '…' if len(said) > ARGS_MAX else said}"


async def _read_trace(state: TurnState) -> list[tuple[str, str]]:
    """The turn's calls that succeeded and can change something, by the effect the action journal records
    (`task_service.effect_of`). Each call is judged once."""
    from arslan.llm import tool_names
    from server.orchestrator.tool_loop import _LOOKS_ONLY
    from server.services import task_service
    new, state.finished_seen = state.tool_trace[state.finished_seen:], len(state.tool_trace)
    for step in new:
        tool, args = str(step.get("tool")), step.get("args") or {}
        result = step.get("result") or {}
        if result.get("ok") is not True or False in (result.get("stored"), result.get("changed")) or tool in _LOOKS_ONLY | _ASKS_ONLY:
            continue
        try:
            effect = await task_service.effect_of(tool, args)
        except Exception:  # noqa: BLE001 — the list is never a reason to fail a turn; unknown is not a read
            effect = "external_write"
        if effect != "read":
            name = tool_names.wire(tool)           # letters, digits, `_` and `-`, whatever the server called it
            state.finished.append((name, _line(name, args, step["result"])))
    return state.finished


async def note(state: TurnState) -> str:
    """The list for the step's status block; "" when nothing that can change something has finished."""
    done = await _read_trace(state)
    if not done:
        return ""
    older, lines = Counter(tool for tool, _ in done[:-LISTED]), []
    if older:
        named = [f"{tool} x{count}" for tool, count in older.most_common(COUNTED)]
        more = sum(older.values()) - sum(count for _, count in older.most_common(COUNTED))
        lines.append("earlier: " + ", ".join(named) + (f", and {more} more" if more else ""))
    lines += [line for _, line in done[-LISTED:]]
    text = f"{HEAD}\n{untrusted.wrap_tool_output(chr(10).join(lines))}"
    state.finished_told.add(text)
    return text


def kept(state: TurnState) -> bool:
    """Whether an earlier step's status block still in the trajectory holds a list (as `_evidence_kept`). An older list
    is enough: a trim drops the oldest first, so the calls made after it are still there too. Only a whole list this
    turn was given counts: a block also holds model-written text (a saved file's name), which can start like one."""
    if getattr(state.recovery, "legacy", False):
        return False
    blocks = [str(m.get("content") or "") for m in state.convo or [] if isinstance(m, dict) and m.get("_status")]
    return any(text in block for block in blocks for text in state.finished_told)
