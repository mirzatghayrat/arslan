"""B7 round 1: every built-in tool is placed, so the next one that hands stored text to a model can't be missed.

Deleting a memory clears the summaries that may hold it (MemoryRepository._summaries_that_may_hold). A tool answer
reaches a conversation's history, and so its summary. A tool whose answer can carry stored memory must write a receipt
citing it (RECEIPTED_TOOLS); one whose answer carries other conversations' words, which no receipt can cite, makes its
tree lose its summaries (CARRIER_TOOLS). Every other tool is declared here, with why its answer carries neither. A new
tool fails this test until it is placed: the "keys that run" lesson (#1042), where a list kept by hand fell behind.

Files and commands read the disk, not Arslan's stores through the app; a model reading the database file itself is
outside what receipts can track, and outside this list's claim. MCP tools come from other servers, not Arslan's stores.
"""
import inspect

from server.registry.executors import EXECUTORS
from server.registry.tool_defs import TOOLS, UNLISTED
from server.services import memory_tools_v2
from server.services.memory_repository import CARRIER_TOOLS, RECEIPTED_TOOLS

NO_STORED_TEXT = {
    # The web: pages fetched now, not Arslan's stores.
    "browser_back": "web", "browser_click": "web", "browser_look": "web", "browser_open": "web",
    "browser_press": "web", "browser_select": "web", "browser_type": "web", "web_extract": "web", "web_search": "web",
    # The Mac's screen and apps.
    "desktop_access": "mac", "desktop_apps": "mac", "desktop_batch": "mac", "desktop_click": "mac",
    "desktop_look": "mac", "desktop_menu": "mac", "desktop_open": "mac", "desktop_press": "mac",
    "desktop_scroll": "mac", "desktop_select": "mac", "desktop_takeover": "mac", "desktop_type": "mac",
    "mac_applescript": "mac", "mac_list_shortcuts": "mac", "mac_run_shortcut": "mac",
    # Files and commands on disk.
    "attach_file": "disk", "edit_file": "disk", "list_dir": "disk", "read_file": "disk", "search_files": "disk",
    "write_file": "disk", "run_command": "disk", "run_python": "disk", "render_chart": "disk", "verify": "disk",
    "move_to_trash": "disk",
    # Other machines.
    "ssh_probe": "remote", "ssh_run": "remote", "scan_local_network": "remote", "enroll_node": "remote",
    "list_nodes": "remote",
    # Catalogs shipped with the app.
    "find_capability": "catalog", "list_my_capabilities": "catalog", "read_skill": "catalog", "whats_new": "catalog",
    # This conversation's own jobs and sub-sessions (its own tree), or settings and task names, never message text.
    "background_status": "own tree", "task_progress": "own tree", "start_background_work": "own tree",
    "stop_background_work": "own tree", "start_sub_session": "own tree", "my_status": "settings",
    "process": "own tree (this conversation's background commands' output, from disk)",
    "list_my_tasks": "task names", "schedule_task": "task names", "cancel_task": "task names",
    # The tools the loop answers itself, and the unlisted ones (round 2: the guard walked only EXECUTORS).
    "ask_user_choice": "the user's answer", "update_plan": "this turn's plan", "escalate": "this turn, a stronger model",
    "find_tools": "catalog", "create_skill": "catalog", "propose_capability": "catalog",
    "propose_plan_change": "this project's plan", "import_memories": "counts only (the stored text goes to the card)",
    # use_tool calls another tool by name, and the call is recorded under that tool's name (so it is placed there).
    "use_tool": "routes to a named tool",
}

ALL_TOOLS = {tool.name for tool in TOOLS} | set(UNLISTED) | set(EXECUTORS)


def test_every_tool_name_is_placed_exactly_once():
    """Every name a model can call: the registry's tools (TOOLS, including those the loop answers itself), the unlisted
    ones (UNLISTED) and the executors."""
    groups = [set(CARRIER_TOOLS), set(RECEIPTED_TOOLS), set(NO_STORED_TEXT)]
    placed = set().union(*groups)
    assert sum(len(group) for group in groups) == len(placed), "a tool is placed twice"
    assert ALL_TOOLS - placed == set(), "place each new tool: receipted, carrier, or no stored text (and why)"
    assert placed - ALL_TOOLS == set(), "a placed tool no longer exists"


def test_the_receipted_tools_do_write_their_receipts():
    """recall goes through the memory block's record; remember and memory_note through record_returned."""
    assert "pc.record(" in inspect.getsource(memory_tools_v2.recall)
    assert "pc.record_returned(" in inspect.getsource(memory_tools_v2.remember)
    assert "_listed(" in inspect.getsource(memory_tools_v2.note)
    assert "pc.record_returned(" in inspect.getsource(memory_tools_v2._listed)
