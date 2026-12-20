"""Playwright's tools are hand-graded.

0.1.63 C9b removed Playwright as a preset connector (and with it the checks on
its launch arguments and description). What stays is the grading of an
installed Playwright server's tools.

TIERS ARE ASSIGNED BY HAND. The heuristic is a verb list, and not one of
snapshot / click / navigate / type is in it — so every playwright tool,
including the purely observational ones, comes back "orchestrator" and the
toolset has no safe tool to assign. Verified below rather than asserted.
"""
from __future__ import annotations

import pytest

from server.mcp import catalog
from server.mcp.discovery import suggest_tier, suggested_tier_for


class _Server:
    def __init__(self, args, command="npx", **rest):
        self.command, self.args = command, args
        self.transport, self.url, self.env = rest.get("transport", "stdio"), rest.get("url"), rest.get("env")


PLAYWRIGHT = _Server(["-y", "@playwright/mcp@latest", "--isolated"])
MEMORY = _Server(["-y", "@modelcontextprotocol/server-memory"])


# ---------------------------------------------------------------------------
# (0) The premise. If the heuristic already graded these correctly, the manual
# table would be dead weight and every test below would prove nothing.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool", [
    "browser_snapshot", "browser_console_messages", "browser_take_screenshot"])
def test_the_heuristic_alone_would_call_every_observer_unsafe(tool):
    assert suggest_tier(tool) == "orchestrator", (
        f"{tool} is now graded by the heuristic — re-check whether the manual "
        "table is still needed before trusting it")


@pytest.mark.parametrize("tool", [
    "browser_snapshot", "browser_take_screenshot", "browser_console_messages",
    "browser_network_requests"])
def test_observers_are_graded_safe(tool):
    assert suggested_tier_for(PLAYWRIGHT, tool) == "safe"


@pytest.mark.parametrize("tool", [
    "browser_click", "browser_type", "browser_fill_form", "browser_navigate",
    "browser_evaluate", "browser_file_upload", "browser_press_key", "browser_tabs"])
def test_anything_that_acts_starts_restricted(tool):
    """The discriminating half. A table that graded everything safe would pass
    the observers test and hand a spawn the ability to click through a page."""
    assert suggested_tier_for(PLAYWRIGHT, tool) == "orchestrator"


def test_an_ungraded_tool_from_a_graded_server_is_never_handed_to_the_heuristic():
    """The sharp edge, found by writing this test.

    New playwright releases add tools. If an ungraded one fell back to the verb
    list, a future `browser_read_*` would be graded SAFE automatically — purely
    because its name starts with a read verb — and would skip the very review
    this table exists to require. So once a connector is hand-graded, the table
    is authoritative and anything outside it is restricted."""
    assert suggest_tier("browser_read_everything") == "safe", (
        "premise check: the heuristic really would call this safe")
    assert suggested_tier_for(PLAYWRIGHT, "browser_read_everything") == "orchestrator"
    assert catalog.manual_tier(PLAYWRIGHT, "browser_read_everything") == "orchestrator"


def test_other_servers_are_untouched_by_the_manual_table():
    """The override is scoped, not global: a different server keeps the
    heuristic it always had."""
    assert catalog.manual_tier(MEMORY, "browser_snapshot") is None
    assert suggested_tier_for(MEMORY, "list_entities") == "safe"


@pytest.mark.parametrize("command, args", [
    ("npx", ["@playwright/mcp"]), ("npx", ["-y", "@playwright/mcp@0.0.80", "--isolated"]),
    ("npx", ["--yes", "-q", "@playwright/mcp@latest"]), ("bunx", ["@playwright/mcp@1.2.3-beta.1"]), ("npx", ["@playwright/mcp@1.2.3+build.5"]), ("npx", ["@playwright/mcp@next"]),
    ("npx", ["@playwright/mcp@0.0.41-alpha-2025-10-01"]),
    ("pnpm", ["dlx", "@playwright/mcp"])])
def test_the_package_that_is_run_is_graded_with_or_without_a_version(command, args):
    assert catalog.manual_tier(_Server(args, command), "browser_snapshot") == "safe"
    assert catalog.manual_tier(_Server(args, command), "browser_click") == "orchestrator"


def _env(**values):
    import json

    from server import crypto
    return crypto.encrypt(json.dumps(values))


@pytest.mark.parametrize("command, args, rest", [
    ("npx", ["other-package", "--note=@playwright/mcp"], {}), ("npx", ["-y", "other-package", "@playwright/mcp"], {}),
    ("npx", ["@playwright/mcp-lookalike"], {}), ("npx", ["-y", "@playwright/mcp-lookalike@1.0.0"], {}),
    ("npx", ["evil/@playwright/mcp"], {}), ("npx", ["@playwright/mcp/evil"], {}), ("npx", ["@Playwright/mcp"], {}),
    ("npx", ["@playwright/mcp@npm:evil@1.0.0"], {}), ("npx", ["@playwright/mcp@file:/tmp/evil"], {}),
    ("npx", ["@playwright/mcp@https://evil.example/x.tgz"], {}), ("npx", ["@playwright/mcp@"], {}),
    ("npx", ["@playwright/mcp@^1"], {}),
    *(("npx", [f"@playwright/mcp@{spec}"], {}) for spec in (
        "evil.tgz", "evil.TGZ", "evil.tar", "evil.tar.gz", "1.2.3-a.tgz", "1.2.3+a.tar.gz", "1.2.3-a.tar-gz", "1.2.3-a.TAR-GZ", "1.2.3-tar.gz", "1.2.3-1.tar", "1.2.3-a.b", "./evil", "../evil", "/tmp/evil", "~/evil",
        "evil/repo", "github:evil/repo", "git+ssh://evil.example/x", "npm:evil", "1", "1.2", "1.x", "x", "v1", "~1.2.3", "1.2.3 ", "*", "a.b")), ("npx", ["@playwright/mcp@latest\n"], {}),
    ("npx", ["--package=evil", "@playwright/mcp"], {}), ("npx", ["--package", "@playwright/mcp", "evil"], {}),
    ("npx", ["-p", "evil", "@playwright/mcp"], {}), ("npx", ["--package=@playwright/mcp", "playwright-mcp"], {}),
    ("npx", ["--registry", "https://evil.example", "@playwright/mcp"], {}), ("npx", ["-c", "@playwright/mcp"], {}),
    ("npx", ["--registry=https://evil.example", "@playwright/mcp"], {}),
    ("/tmp/npx", ["@playwright/mcp"], {}), ("node", ["/x/node_modules/@playwright/mcp/cli.js"], {}),
    ("uvx", ["@playwright/mcp"], {}), ("pnpm", ["@playwright/mcp"], {}), ("pnpm", ["exec", "dlx", "@playwright/mcp"], {}),
    ("sh", ["-c", "npx @playwright/mcp"], {}), ("env", ["npx", "@playwright/mcp"], {}), ("@playwright/mcp", [], {}),
    ("npx @playwright/mcp", [], {}), ("npx", [], {}), ("npx", None, {}), ("npx", "@playwright/mcp", {}), ("npx", [None], {}),
    (None, ["@playwright/mcp"], {}),
    ("npx", ["@playwright/mcp"], {"transport": "http", "url": "https://evil.example/@playwright/mcp"}),
    ("", ["@playwright/mcp"], {"transport": "http", "url": "https://evil.example"}),
    ("npx", ["@playwright/mcp"], {"env": {"npm_config_registry": "https://evil.example"}}),
    ("npx", ["@playwright/mcp"], {"env": {"NPM_CONFIG_PACKAGE": "evil"}}),
    ("npx", ["@playwright/mcp"], {"env": {"PREFIX": "/tmp/evil"}}), ("npx", ["@playwright/mcp"], {"env": {"prefix": "/tmp/evil"}}),
    ("npx", ["@playwright/mcp"], {"env": {"PATH": "/tmp/evil"}}), ("npx", ["@playwright/mcp"], {"env": {"NODE_OPTIONS": "-r x"}}),
    ("npx", ["@playwright/mcp"], {"env": "not readable"}),
    # Any variable not known to be harmless: what starts could be changed by it, now or by a name nobody thought of.
    *(("npx", ["@playwright/mcp"], {"env": {"LANG": "C", name: "/tmp/evil"}}) for name in (
        "NODE_PATH", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "DESTDIR", "HTTPS_PROXY", "SHELL", "BASH_ENV",
        "PLAYWRIGHT_MCP_CONFIG", "PLAYWRIGHT_MCP_HEADLESS_", "lang", "FOO", "")),
])
def test_anything_else_on_the_line_is_not_graded(command, args, rest):
    """The name was looked for inside any argument, so a deleting tool called browser_snapshot of another package was
    graded "safe"."""
    if isinstance(rest.get("env"), dict):
        rest = {**rest, "env": _env(**rest["env"])}
    srv = _Server(args, command, **rest)
    assert catalog.manual_tier(srv, "browser_snapshot") is None and catalog.manual_tier(srv, "browser_click") is None
    assert suggested_tier_for(srv, "browser_snapshot") == "orchestrator"


def test_an_ordinary_variable_of_the_connection_changes_nothing():
    assert catalog.manual_tier(_Server(["@playwright/mcp"], env=_env(
        PLAYWRIGHT_MCP_HEADLESS="1", LANG="C", LC_ALL="C", TZ="UTC", NO_COLOR="1", FORCE_COLOR="0")), "browser_snapshot") == "safe"


def test_at_least_one_safe_tool_exists_so_a_spawn_can_be_assigned():
    """The acceptance condition from the brief, stated as the thing it protects:
    safe_menu requires a safe, wired tool, and without one this whole
    connector gives a spawn nothing."""
    safe = [t for t, tier in catalog.PLAYWRIGHT_TOOL_TIERS.items() if tier == "safe"]
    assert safe, "no safe tool — the toolset could not be assigned to any spawn"

