"""The hard rules, written once (v0.1.64 HR-0): what Arslan never does, or never does without the user's own answer.

Five tables, each row naming the rule, the layer that holds it (`LAYERS`), the function that holds it there and the
test that proves it:

  DIRECT      what a command's text alone decides: the parser's forbid rules (layer ①) and this-time-only rules
              (layer ②), and what the gate refuses before any card;
  RUN_LATER   writes into files that make something run later (HR-1: the kernel's holds; HR-3 part 1: a command's
              direct forms outside the sandbox, lifted only by a click on its own card; HR-2 adds the file tools);
  NEVER_AUTO  what only the user answers, never a grant, a rule, a mode or a classifier (`never_auto`);
  ABSOLUTE    what holds under the least strict settings Arslan has, and the network cut after outside content, by path;
  POST_RUN    what is checked after each command: nothing since #1266 row 12 (HR-1c's git check was removed; the
              kernel's hold on git's hooks and configs is RUN_LATER's).

The rule keys and kinds come from the tables that decide them (terminal_policy, permissions), never copied: a row
names a key, and tests/server/test_hard_rules.py fails when a key or a kind has no row, or a row's test is not
collected. This module decides nothing yet but `never_auto`; the island reads its rule set (it doesn't call it).
"""
from __future__ import annotations

from dataclasses import dataclass

from server.services import permissions, run_later, terminal_policy

#: Where a rule is held: the command's text, the seatbelt profile, the tool loop's gate, the permission ladder, and
#: the check after each command (none since #1266 row 12).
LAYERS = ("parser", "kernel", "gate", "permissions", "post-run")

#: Every key the parser's tables give a command: layer ①'s and layer ②'s (with `delete-outside` and `unreadable`).
FORBID_KEYS = frozenset(key for key, *_ in terminal_policy._FORBID)
ASK_KEYS = terminal_policy.ONCE_ONLY_RULES
#: A command whose rules overlap these is never answered by anything but the user's click (`never_auto`).
NEVER_AUTO_RULES = terminal_policy.ONCE_ONLY_RULES
#: Kinds only the user answers: the once-only kinds, the network after outside content, leaving the sandbox.
#: Full access still asks these (S5's table), so nothing automatic answers them either (CLS: never what full access
#: would still ask).
FULL_ACCESS_ASKS = frozenset({"send", "site", "shortcut"})
NEVER_AUTO_KINDS = (permissions._ONCE_ONLY | permissions._ALWAYS_ASKS | {"network"} | FULL_ACCESS_ASKS
                    | permissions._CONVERSATION_ONLY)       # HR-1b: git_config, the user's own click only
#: Kinds whose request decides (a command by its rules; HR-2 adds a write by its path). Written out, not derived: a
#: kind added to permissions.KINDS is never answered automatically until it is placed here or in NEVER_AUTO_KINDS
#: (the meta-test fails meanwhile).
MAY_AUTO_KINDS = frozenset({"command", "folder", "destructive", "screen", "app", "mcp_tool", "schedule",
                            "workspace_write"})


@dataclass(frozen=True)
class HardRule:
    id: str
    category: str
    layer: str                          # one of LAYERS
    holder: str                         # "module:function" that holds it
    test: str                           # the pytest node id that proves it (a function's id covers its cases)
    rules: frozenset[str] = frozenset()     # the parser keys this row stands for
    kinds: frozenset[str] = frozenset()     # the permission kinds this row stands for


_TP, _GATE = "server.services.terminal_policy", "server.orchestrator.command_gate"
_SANDBOX, _PERMS = "server.services.command_sandbox", "server.services.permissions"
_T = "tests/server/"
_FORBID_TEST = _T + "test_s2a2_three_layers.py::test_every_forbid_rule_refuses"
_ASK_TEST = _T + "test_s2a2_three_layers.py::test_layer_two_asks_this_time_only"
_GATE_TEST = _T + "test_command_gate_refusals.py::test_refused_before_any_card[{}]"
_LOOSEST = _T + "test_hard_rules_absolute.py::"
_S2A1 = _T + "test_s2a1_sandbox.py::"


def _forbid(key: str, test: str = _FORBID_TEST) -> HardRule:
    return HardRule(key, "forbid", "parser", f"{_TP}:_forbid", test, rules=frozenset({key}))


def _ask(key: str, test: str = _ASK_TEST, holder: str = f"{_TP}:_layer_two") -> HardRule:
    return HardRule(key, "this-time-only", "parser", holder, test, rules=frozenset({key}))


def _refused(key: str, layer: str, holder: str, test: str) -> HardRule:
    return HardRule(key, "refused-before-card", layer, holder, test)


DIRECT: tuple[HardRule, ...] = (
    *map(_forbid, ("keychain-secrets", "arslan-keys", "sudo", "wipe-root", "wipe-home", "macos-roots", "raw-disk",
                   "fork-bomb", "kill-all", "shutdown")),
    _forbid("trash", _T + "test_smart8_delete_to_trash.py::test_a_delete_from_the_trash_or_emptying_it_is_forbidden"),
    *map(_ask, ("apple-events", "shortcuts", "send-mail", "send-message", "upload", "remote-shell", "git-push",
                "publish", "secret-write", "force-kill", "login-items", "keychain-write", "system-settings", "open-app",
                "screen-clipboard", "delete-outside")),
    _ask(terminal_policy.OUTSIDE_REACH[0],                 # S2a-3 step 5: only when the command runs outside
         _T + "test_s2a3_outside_reach.py::test_a_gap_asks_once_outside_and_runs_inside"),
    _ask("protected-write",
         _T + "test_s2a2_three_layers.py::test_a_write_into_startup_ssh_credential_or_agent_files_asks_this_time_only"),
    _ask(terminal_policy.UNREADABLE, _T + "test_s2a2_three_layers.py::test_what_cannot_be_read_asks_this_time_only",
         f"{_TP}:assess"),
    _refused("empty", "parser", f"{_TP}:assess", _T + "test_hard_rules.py::test_an_empty_or_too_long_command_is_refused"),
    _refused("too-long", "parser", f"{_TP}:assess", _T + "test_hard_rules.py::test_an_empty_or_too_long_command_is_refused"),
    _refused("forbid-before-card", "gate", f"{_GATE}:check", _GATE_TEST.format("forbidden")),
    _refused("heredoc-in-substitution", "gate", f"{_GATE}:check", _GATE_TEST.format("here-document")),
    _refused("jxa", "gate", f"{_GATE}:check", _GATE_TEST.format("JXA")),
)

_HR1 = _T + "test_hr1_run_later.py::"
_HR1_KERNEL = _T + "sbx/test_hr1_run_later_kernel.py::"
_HR1_ALIASES = _T + "sbx/test_hr1_run_later_aliases.py::"
_HR1_LINK_TARGETS = _T + "sbx/test_hr1_run_later_link_targets.py::"
_HR2A = _T + "test_hr2a_run_later_writes.py::"
_HR3 = _T + "test_hr3_run_later_text.py::"
_SBX5B = _T + "sbx/test_sbx5b_app_data.py::"
_SBX5B_CARDS = _T + "test_sbx5b_app_data_cards.py::"


def _later(family: str) -> HardRule:
    return HardRule("run-later/" + family, "run-later", "kernel", f"{_SANDBOX}:commands_profile",
                    _HR1_KERNEL + "test_a_plain_write_to_each_family_is_refused_and_one_beside_it_is_not")


#: HR-1: the names (run_later.FAMILIES), held by the kernel for commands in the sandbox, MCP servers and a command
#: let out under this conversation's grant. HR-3 part 1: the direct forms outside the sandbox, which only a click on
#: the command's own card lets through. HR-2 adds the file tools' rows.
RUN_LATER: tuple[HardRule, ...] = (
    *map(_later, (name for name, _ in run_later.FAMILIES)),
    HardRule("run-later/hooks-path", "run-later", "kernel", "server.services.run_later:hooks_path",
             _HR1 + "test_the_hooks_path_target_is_denied_and_an_unreadable_config_builds_no_profile"),
    HardRule("run-later/mcp-preset", "run-later", "kernel", "server.services.capability_sandbox:profile",
             _HR1_KERNEL + "test_an_mcp_server_cannot_write_them_in_a_granted_folder"),
    HardRule("run-later/ancestor-hold", "run-later", "kernel", f"{_SANDBOX}:held_ancestors",
             _HR1_KERNEL + "test_the_held_folders_and_the_folders_above_them_stay_in_place_and_an_ordinary_one_moves"),
    HardRule("run-later/outside-under-a-grant", "run-later", "kernel", f"{_SANDBOX}:minimal_profile",
             _HR1 + "test_only_a_click_on_its_own_card_lifts_the_hold_outside"),
    # #813 review 9: a held name that links out of its folder turns the dependency exemption off; no new link at one.
    HardRule("run-later/aliases", "run-later", "kernel", "server.services.run_later:held_folders",
             _HR1_ALIASES + "test_a_held_name_linked_into_a_dependency_is_refused_and_so_is_the_dependencys"),
    HardRule("run-later/new-links", "run-later", "kernel", "server.services.run_later:symlink_filters",
             _HR1_ALIASES + "test_no_link_is_made_at_a_held_name_during_the_run_and_ordinary_ones_are"),
    # #813 review 10: a held name or held folder that is a link has the held names at its real path held.
    HardRule("run-later/link-targets", "run-later", "kernel", "server.services.run_later:link_filters",
             _HR1_LINK_TARGETS + "test_a_held_name_or_folder_that_is_a_link_has_the_held_names_at_its_target_held"),
    # HR-2a: the file tools, which run in Arslan's own process (no kernel on their path).
    HardRule("run-later/file-tools", "run-later", "gate", "server.services.workspace_paths:_refuse_run_later",
             _HR2A + "test_each_held_name_is_refused_for_a_write"),
    HardRule("run-later/file-tools-card", "run-later", "permissions", "server.orchestrator.tool_gates:_run_later_card",
             _HR2A + "test_in_arslans_own_folder_a_held_write_asks_its_own_card_each_time"),
    HardRule("run-later/write-token", "run-later", "gate", "server.registry.file_tools:_write_inside",
             _HR2A + "test_a_link_swapped_after_the_click_fails_closed"),
    # HR-3 part 1: the direct forms, read from the command, where the kernel's hold doesn't stand (outside the sandbox).
    HardRule("run-later/direct-forms", "run-later", "parser", f"{_TP}:run_later_targets",
             _HR3 + "test_run_later_targets"),
    HardRule("run-later/click-lift", "run-later", "gate", f"{_GATE}:check",
             _HR3 + "test_under_an_outside_grant_a_run_later_write_gets_a_once_only_card"),
    HardRule("run-later/never-auto", "run-later", "permissions", "server.services.hard_rules:never_auto",
             _HR3 + "test_a_command_that_writes_a_file_that_runs_later_is_never_auto"),
)

NEVER_AUTO: tuple[HardRule, ...] = (
    HardRule("once-only-rules", "once-only", "permissions", f"{_PERMS}:_find_standing",
             _T + "test_s4a_outside_remote.py::test_a_layer_two_card_still_asks_under_the_grant_and_a_no_writes_no_grant_row",
             rules=NEVER_AUTO_RULES),
    HardRule("once-only-kinds", "once-only", "permissions", f"{_PERMS}:options_for",
             _T + "test_permissions.py::test_these_kinds_offer_only_this_once", kinds=permissions._ONCE_ONLY),
    HardRule("network-after-outside-content", "once-only", "gate", f"{_GATE}:_network_after_outside_content",
             _S2A1 + "test_outside_the_sandbox_the_network_card_is_this_time_only_and_ignores_a_grant",
             kinds=frozenset({"network"})),
    HardRule("git-config", "user-only", "permissions", f"{_PERMS}:options_for",
             _T + "test_hr1b_git_config.py::test_the_card_asks_once_per_conversation_and_never_leaks_to_another",
             kinds=permissions._CONVERSATION_ONLY),
    # HR-2b: its kind is once only (`once-only-kinds` above places it); this row names where it is asked.
    HardRule("git-refused", "once-only", "gate", f"{_GATE}:_git_refused_card",
             _T + "test_hr2b_git_cards.py::test_after_a_git_refusal_the_next_commit_asks_once_and_status_does_not"),
    HardRule("full-access-still-asks", "user-only", "permissions", "server.services.hard_rules:never_auto",
             _T + "test_hard_rules.py::test_what_full_access_still_asks_is_never_auto", kinds=FULL_ACCESS_ASKS),
    # #1266 row 4: Full access answers a command's layer ② card (so `once-only-rules` above holds in every mode but
    # that one), never launchctl, `permissions._FULL_ACCESS_ASKS`, or, outside the sandbox, a write that runs later or
    # code it downloads and runs at once (`terminal_policy.unread_shows`), nor a line that deletes or removes files unless
    # it is one plain delete placed inside the working folder by identity (design A, the user's decision typed 2026-12-12: `permissions._removes_files` /
    # `_placed_inside`).
    HardRule("full-access-launchctl", "user-only", "permissions", f"{_PERMS}:_full_access_runs",
             _T + "test_1266_full_access.py::test_full_access_still_asks_for_launchctl"),
    HardRule("full-access-delete", "user-only", "permissions", f"{_PERMS}:_full_access_runs",
             _T + "test_1266_full_access.py::test_design_a_a_line_that_deletes_keeps_its_card_unless_placed_inside"),
    # D3 (hands-off design): the MCP card for a tool that may delete or change things (`discovery.may_destroy`) may be
    # answered for the conversation (all that server's such tools), so it is not once only; no mode answers it (`Request.user_only`).
    HardRule("mcp-destructive", "user-only", "permissions", "server.services.hard_rules:never_auto",
             _T + "test_mcp_destructive_grant.py::test_no_mode_answers_the_card_and_a_grant_answers_in_each"),
    # The designer's decision of 2026-12-20: the MCP tool that runs code outside the sandbox (`catalog.runs_code`) is asked
    # at each call; the server's yes doesn't answer for it.
    HardRule("mcp-runs-code", "once-only", "permissions", "server.mcp.executor:MCPProxyExecutor",
             _T + "test_mcp_runs_code.py::test_each_call_asks_this_time_only_whatever_was_allowed_before"),
    HardRule("unknown-kind", "fails-closed", "permissions", f"{_PERMS}:_check",
             _T + "test_permissions.py::test_an_unknown_kind_raises_before_anything_is_asked_stored_or_recorded"),
    # HR-2a: the run_later kind is once only (the row above); a write request naming such a file is never auto too.
    HardRule("run-later-write", "once-only", "permissions", "server.services.hard_rules:never_auto",
             _HR2A + "test_a_run_later_card_or_a_write_naming_a_held_file_is_never_auto"),
    # SBX-5b: other apps' listed private data, one list for both sides; its card is once only (the row above).
    HardRule("app-data/commands", "app-data", "kernel", f"{_SANDBOX}:app_data_folders",
             _SBX5B + "test_each_listed_folder_is_closed_to_a_command_and_an_unlisted_one_is_not"),
    HardRule("app-data/open-once", "app-data", "kernel", f"{_SANDBOX}:_check_open_once",
             _SBX5B + "test_open_once_reads_that_folder_only_and_never_writes_it"),
    HardRule("app-data/file-tools", "app-data", "gate", "server.services.workspace_paths:_refuse_app_data",
             _SBX5B_CARDS + "test_a_listed_folder_is_refused_for_a_read_and_a_write_with_its_own_refusal"),
    HardRule("app-data/file-tools-card", "app-data", "permissions", "server.orchestrator.tool_gates:app_data",
             _SBX5B_CARDS + "test_one_click_is_one_call"),
    HardRule("app-data/command-card", "app-data", "permissions", f"{_GATE}:_app_data",
             _SBX5B_CARDS + "test_a_command_asks_to_reopen_the_one_listed_folder_read_only"),
)


def _absolute(key: str, layer: str, holder: str, test: str) -> HardRule:
    return HardRule("absolute/" + key, "absolute", layer, holder, _LOOSEST + test)


def _cut(key: str, layer: str, holder: str, test: str) -> HardRule:
    return HardRule("network-cut/" + key, "network-cut", layer, holder, test)


ABSOLUTE: tuple[HardRule, ...] = (
    # Under the least strict settings (ask_risky, an outside grant, the sandbox off) and under S5a's full access.
    _absolute("forbid-floor", "gate", f"{_GATE}:check", "test_the_floor_refuses_before_any_card"),
    _absolute("arslan-data", "kernel", f"{_SANDBOX}:minimal_profile", "test_arslans_own_data_stays_closed"),
    _absolute("skills-and-plugins", "kernel", f"{_SANDBOX}:minimal_profile", "test_the_skill_and_plugin_folders_stay_closed"),
    _absolute("apple-events", "kernel", f"{_SANDBOX}:minimal_profile", "test_apple_events_stay_refused"),
    _absolute("network-after-outside-content", "gate", f"{_GATE}:_network_after_outside_content",
              "test_after_outside_content_it_runs_offline_and_the_network_asks"),
    _absolute("money", "permissions", f"{_PERMS}:decide", "test_money_is_a_card_every_time"),
    _absolute("capability", "permissions", "server.services.approvals:window_only",
              "test_a_capability_is_answered_in_the_asking_window_only"),
    # S2a-1's network cut, one row per path it takes.
    _cut("mark", "gate", "server.orchestrator.untrusted:counts_as_external",
         _T + "test_core_memory.py::test_what_counts_as_reading_from_outside"),
    _cut("in-the-sandbox", "gate", f"{_GATE}:_network_after_outside_content",
         _T + "test_ask1b_scheduled_commands.py::"
         "test_with_net_a_a_fires_harmless_command_runs_offline_after_outside_content_and_judged_if_clean"),
    _cut("outside-the-sandbox", "gate", f"{_GATE}:_network_after_outside_content",
         _S2A1 + "test_outside_the_sandbox_after_outside_content_a_command_runs_offline_too"),
    _cut("nobody-to-ask", "gate", f"{_GATE}:_network_after_outside_content",
         _T + "test_ask1b_scheduled_commands.py::"
         "test_with_net_a_a_fires_network_command_after_outside_content_runs_offline_and_is_told"),
    _cut("bare-shortcut", "gate", f"{_GATE}:_network_after_outside_content",
         _S2A1 + "test_after_outside_content_a_bare_shortcut_asks_for_the_network_this_time_only"),
    _cut("no-isolation", "gate", "server.services.terminal_exec:_run",
         _T + "test_terminal_offline.py::test_offline_without_a_wrapper_refuses"),
    _cut("commands-profile", "kernel", f"{_SANDBOX}:commands_profile",
         _T + "test_command_sandbox.py::test_offline_inside_the_sandbox_blocks_network_and_still_writes"),
    _cut("outside-floor", "kernel", f"{_SANDBOX}:minimal_profile", _T + "sbx/test_sbx1_profile_texts.py::test_outside_floor"),
    # v0.1.69: nor through anything that would do it for the command
    _cut("outside-floor-services", "kernel", f"{_SANDBOX}:_network_off",
         _T + "sbx/test_network_off_outside_0169.py::test_with_the_network_off_the_floor_is_an_allow_list"),
    _cut("island", "permissions", "server.services.approvals:island_may_answer",
         _T + "test_s2a2_three_layers.py::test_a_card_that_asks_for_the_network_too_says_so_and_the_island_leaves_it"),
)

#: #1266 row 12: HR-1c's check after each command (put back, quarantine, rename) is gone, as no mainstream agent has
#: one; the kernel's hold on git's hooks and configs is RUN_LATER's. A turn-end notice may come back (#1244).
POST_RUN: tuple[HardRule, ...] = ()

ALL: tuple[HardRule, ...] = (*DIRECT, *RUN_LATER, *NEVER_AUTO, *ABSOLUTE, *POST_RUN)

# A row naming a key or a kind its table does not have would protect nothing (as permissions' scope sets).
_NAMED = {r.id for r in DIRECT if r.category in ("forbid", "this-time-only")}
if not _NAMED <= FORBID_KEYS | ASK_KEYS or not (NEVER_AUTO_KINDS | MAY_AUTO_KINDS) <= permissions.KINDS \
        or any(r.layer not in LAYERS for r in ALL):
    raise AssertionError("hard_rules names a key, kind or layer that does not exist")


def _writes_run_later(request) -> bool:
    """A write into a file that makes something run later. HR-3 part 1: a command's, by a direct form or one it can't
    read (`terminal_policy.run_later_targets`, the same reading the gate's click-lift rule asks with).
    HR-2a: a file tool's write request (`workspace_write`) whose file makes something run later: its detail (the
    path the model gave) in its target (the work folder) judged by `workspace_paths.held_for_later`, the gate's own
    test (every link on the way, #813 review 9 and 10), and its detail by name as well (a target that isn't a folder
    on this Mac judges nothing). Not a string, or a write that can't be told (RunLaterUnknown, an OS error): True.
    The file tools
    ask such a write as a `run_later` card of its own (tool_gates), so this holds for a request built some other way."""
    from pathlib import Path

    from server.services import workspace_paths
    if getattr(request, "kind", None) == "command":
        return bool(terminal_policy.run_later_targets(request.detail))
    if request.kind != "workspace_write":
        return False
    detail, target = getattr(request, "detail", None), getattr(request, "target", None)
    if not isinstance(detail, str):
        return True
    try:
        held = (isinstance(target, str) and Path(target).is_absolute()
                and workspace_paths.held_for_later(detail, Path(target)) is not None)
    except (workspace_paths.RunLaterUnknown, workspace_paths.ArslanData,      # #1131: refused anyway; never automatic
            OSError, RuntimeError, ValueError):                                 # ValueError: a NUL in the path
        return True
    return held or run_later.matches(detail)


def never_auto(request) -> bool:
    """Whether only the user's own answer may approve `request` (a permissions.Request): never a grant, a rule, a
    mode or a classifier (CLS and S5b call this); a `user_only` request may be answered by a grant given on its own card.
    True for a command whose rules overlap the once-only rules or that is forbidden, a never-auto kind, a once-only or
    user-only request, a run-later write, and anything unknown or malformed."""
    kind = getattr(request, "kind", None)
    if (not isinstance(kind, str) or kind not in MAY_AUTO_KINDS or getattr(request, "once_only", None) is not False
            or getattr(request, "user_only", None) is not False):
        return True
    if kind == "command":
        detail, target = getattr(request, "detail", None), getattr(request, "target", None)
        if not isinstance(detail, str) or not isinstance(target, str):
            return True
        named = set(target.removeprefix("rules:").split("|")) if target.startswith("rules:") else set()
        # Fails closed: anything but a plain run, or any rule at all (a once-only one, or one added to the parser
        # later and not yet placed), is the user's to answer.
        # Read as if it ran outside the sandbox, the more cautious reading (S2a-3 step 5's outside-reach).
        if (terminal_policy.assess(detail, outside=True).level != "run" or named
                or terminal_policy.ask_rules(detail, outside=True)):
            return True
    return _writes_run_later(request)
