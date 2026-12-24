"""How long one tool call may hold the model (v0.1.69, docs/specs/2026-12-23-slow-commands.md, section 6).

The tool loop counts a call's own work and cuts it at MOST_S (`tool_execute`); the time a card of the call waits for
the user is not counted (`execution_budget.paused`). A tool gives its own work a bound under that (`timeout_s`), so it
answers by itself and the cut is reached only by a hang. A tool that needs longer stands in HOLDS_LONGER, and is cut
at its bound there. tests/server/test_two_minutes.py walks every tool and keeps the table from growing."""
from __future__ import annotations

from dataclasses import dataclass

MOST_S = 120


@dataclass(frozen=True)
class Longer:
    bound: int              # seconds of its own work, no card's time in it
    reason: str
    until: str              # what removes the entry


_MEASURED = ("Measured on the user's Mac in a beta of v0.1.69, with his yes for the screen: under two minutes the entry "
             "goes, over it the tool is split or handed back. Still here at v0.1.70, it is a release finding.")
_BROWSER = Longer(240, "The first use sets the browser up, a minute or two, before the page is even asked for.", _MEASURED)
_APP = Longer(240, "Several requests to the app, 60 s each, and a read with no answer is tried once more.", _MEASURED)
_SCRIPT = Longer(150, "The script or Shortcut gets 120 s, then its answer is read.", _MEASURED)

#: The one table of the tools that may hold the model longer than MOST_S. Every tool of a connected server is `mcp_*`.
HOLDS_LONGER: dict[str, Longer] = {
    **dict.fromkeys(("browser_open", "browser_look", "browser_back", "browser_click", "browser_type",
                     "browser_select", "browser_press"), _BROWSER),
    **dict.fromkeys(("desktop_look", "desktop_access", "desktop_click", "desktop_type", "desktop_select",
                     "desktop_scroll", "desktop_press", "desktop_menu"), _APP),
    "desktop_apps": Longer(150, "The list of running apps is asked for twice, 60 s each, when the first try gets no "
                                "answer.", _MEASURED),
    "desktop_batch": Longer(MOST_S + _APP.bound, "It starts no step after two minutes, and the last one it started "
                                                 "may take as long as one call of that tool.", _MEASURED),
    "mac_run_shortcut": _SCRIPT,
    "mac_applescript": _SCRIPT,
    "mcp_*": Longer(150, "The server gets 130 s to answer, and two pictures 10 s each to be read.", _MEASURED),
}


def longer(tool_key: str) -> Longer | None:
    return HOLDS_LONGER.get("mcp_*" if tool_key.startswith("mcp_") else tool_key)


def most(tool_key: str) -> int:
    """The longest `tool_key` may hold the model, whatever it declares."""
    entry = longer(tool_key)
    return MOST_S if entry is None else entry.bound
