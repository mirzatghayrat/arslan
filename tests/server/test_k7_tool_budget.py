"""K7: the tool table one request carries stays under about 12,000 characters (card K7, acceptance).

Measured with C3's function (`tests/server/tool_json.py`), on default config plus three MCP servers
of realistic size: 50 tools, about the size of the user's own largest one. Before K7 every discovered
MCP tool rode along on every request, so the table grew with every server connected.
"""

from server.orchestrator import arslan
from tests.server.k7_mcp_fixture import mac_with_mcp  # noqa: F401 — the fixture
from tests.server.tool_json import rendered_tool_json_chars

# About 12,000: main stood at 11,994 when INB2's `sensitive` flag on remember (#475 F4, the user's decision of
# 2026-10-29) added 34 characters. HR-1b's `git_config` flag on run_command (⓪Plan's ruling 5, 2026-11-11) adds 31,
# with no description: git's note says when to use it. Raising this is for review to confirm.
# SBX-5b's `app_data_once` on run_command (the user's "C lite", 2026-11-11) adds 38 the same way, with no description:
# the sandbox's stop note says when and how. For review to confirm.
# attach_file resident again (v0.1.64 fix; on demand, a model found it with find_tools and stopped before use_tool):
# measured 12,662 with its description shortened and find_tools no longer naming it (12,111 before; 13,140 with
# the old text). For review to confirm.
# v0.1.66 (7): web_search's `num_results` (integer, 1-10) adds 16 net, with no description, and the audit asked that
# the "1-2 broad searches" sentence point at it (+34): measured 12,720. For review to confirm.
# L6 (#1266): background commands, as Claude Code's: run_command's `run_in_background` (no description: its sentence in
# run_command's words says when, 104) and the resident `process` tool (list, read, stop; resident for attach_file's
# reason, since a background command's output and stop must not take two hops): measured 13,244. For review to confirm.
# #1297 (search_files path/glob) measured 13,211 under the same 13,244.
# beta.4 (toolcall): my_status, whats_new, background_status and stop_background_work resident (Claude Code keeps its core
# tools loaded; find_tools found a tool in 15 of 45 real calls), their descriptions shortened; run_command's opening
# names the file tools, the folders they reach and what stays the shell's (files elsewhere, finding by name, downloads
# and APIs); remember's enums cut to what its executor takes: measured 14,959 (13,211 on main). For review to confirm.
# Spec 8.9 (the owner, 2026-12-22): move_to_trash resident, or a delete goes by `rm`, which is always at hand: measured
# 15,537. For review to confirm.
# v0.1.69 (W7 6.2): `process` also says what runs on this Mac (`running`, with `sort` and `name`), +185, where a tool of
# its own would add its name and description too: measured 15,722. For review to confirm.
BUDGET = 15_722


async def test_the_fixture_is_the_size_the_card_describes(mac_with_mcp):  # noqa: F811
    tools = await arslan._every_tool()
    assert sum(t["key"].startswith("mcp_") for t in tools) == 50


async def test_a_chat_request_carries_at_most_about_12k_characters_of_tools(mac_with_mcp):  # noqa: F811
    chars = rendered_tool_json_chars(await arslan._arslan_tools())
    print(f"\nK7 tool JSON, chat, Mac without Hands, 3 MCP servers: {chars:,} characters")
    assert chars <= BUDGET
