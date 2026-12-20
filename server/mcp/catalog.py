"""Hand-graded tool tiers for MCP servers whose tool names do not say what they do (Playwright).

0.1.63 C9b: this used to be the preset connector catalog as well (the recommended list in Settings
and the model's `suggest_connector` tool). Both are gone: recommending MCP servers waits for its own
round after v0.1.65 (user, 2026-10-21); adding one is `find_capability` (the official MCP Registry) or
the manual form. What stays grades the tools of a server already installed (`server.mcp.discovery`)."""
from __future__ import annotations

import json
import re

# The grading rule is the obvious one, applied by hand: a tool that only OBSERVES
# is safe; a tool that ACTS on the page starts at orchestrator and can be raised
# per tool in Settings. Listing them explicitly rather than pattern-matching
# "read-ish" names is the point — a new tool nobody graded must fall through to
# the conservative default rather than inherit a guess from its name.
PLAYWRIGHT_TOOL_TIERS: dict[str, str] = {
    # observe only
    "browser_snapshot": "safe",
    "browser_take_screenshot": "safe",
    "browser_console_messages": "safe",
    "browser_network_requests": "safe",
    # One endpoint also creates/closes/selects tabs; its name is not read-only.
    "browser_tabs": "orchestrator",
    # act on the page — deliberately NOT safe
    "browser_click": "orchestrator",
    "browser_type": "orchestrator",
    "browser_fill_form": "orchestrator",
    "browser_navigate": "orchestrator",
    "browser_navigate_back": "orchestrator",
    "browser_press_key": "orchestrator",
    "browser_select_option": "orchestrator",
    "browser_hover": "orchestrator",
    "browser_drag": "orchestrator",
    "browser_file_upload": "orchestrator",
    "browser_evaluate": "orchestrator",
    "browser_handle_dialog": "orchestrator",
    "browser_wait_for": "orchestrator",
    "browser_resize": "orchestrator",
    "browser_close": "orchestrator",
    "browser_install": "orchestrator",
}

# Which packages carry a hand-graded table, by their exact npm name.
MANUAL_TIERS: dict[str, dict[str, str]] = {
    "@playwright/mcp": PLAYWRIGHT_TOOL_TIERS,
}

# For a browser that is the server's own (`isolated_browser`): the tools that change only how a page is shown in it, which
# run without a card (proposed by the design session on 2026-12-20 and confirmed by the owner that day, under the owner's "ask once per server" of 2026-12-19).
# Read in @playwright/mcp 0.0.88: `page.setViewportSize` and `page.emulateMedia`.
# Nothing notices if the version that runs gives one of these names another meaning (a limit, in SECURITY.md).
SHOWS_ONLY: dict[str, frozenset[str]] = {
    "@playwright/mcp": frozenset({"browser_resize", "browser_emulate_media"}),
}
# Playwright's tool that runs any JavaScript in the server's own process, as its description says. It asks at every call
# (`runs_code`; the designer's decision of 2026-12-20). Its name now, and in older versions (0.0.50 and 0.0.60 seen). Only
# these two: the same thing under another isn't known (SECURITY.md).
RUNS_CODE = ("browser_run_code_unsafe", "browser_run_code")
# The options it may be started with there. An allowlist: `--cdp-endpoint`, `--extension`, `--config` or `--user-data-dir`
# beside `--isolated` can still reach the user's own browser.
_ISOLATED_OPTIONS = frozenset({"--isolated", "--headless"})

# The runners whose package `_package` reads: the bare command (with its subcommand), and the options it may have
# before the package. A command with a path can be any program, and any other option may change what runs.
_RUNNERS: dict[tuple[str, ...], frozenset[str]] = {
    ("npx",): frozenset({"-y", "--yes", "-q", "--quiet"}),
    ("bunx",): frozenset(),
    ("pnpm", "dlx"): frozenset(),
}
# After the name: nothing, or `@` and one whole version number (1.2.3, 1.2.3-beta.1) or one plain tag (latest). Never a
# range (1, v1, 1.x), an alias, a URL, a path or an archive, which npm reads as a file even as `1.2.3-a.tgz` or
# `1.2.3-a.tar-gz`: so after a dot in the last parts only digits may stand.
_VERSION = re.compile(r"(@(\d+\.\d+\.\d+(-[0-9A-Za-z-]+(\.\d+)*)?(\+[0-9A-Za-z-]+(\.\d+)*)?"
                      r"|(?![vV]\d|[xX]$)[A-Za-z][A-Za-z0-9-]*))?")
# The variables of its own a graded connection may have: the language, the time zone, colours and a window or none. An
# allowlist: any other may change what its runner starts (npm's and node's settings, PATH, a proxy, a loader's DYLD_* or
# LD_*, NODE_PATH, DESTDIR) or what the browser reaches (PLAYWRIGHT_MCP_CDP_ENDPOINT).
_HARMLESS_ENV = re.compile(r"LANG|LC_[A-Z]+|TZ|NO_COLOR|FORCE_COLOR|PLAYWRIGHT_MCP_HEADLESS")


def _steered(srv) -> bool:
    """Whether the connection has a variable of its own that isn't known to be harmless. Unreadable counts as yes."""
    if not getattr(srv, "env", None):
        return False
    from server import crypto
    try:
        names = list(json.loads(crypto.decrypt(srv.env)))
    except Exception:  # noqa: BLE001 — not known is not graded
        return True
    return not all(_HARMLESS_ENV.fullmatch(str(name)) for name in names)


def _graded(srv) -> tuple[str, list] | None:
    """`graded_package`'s reading: the package's name and the arguments after it."""
    args = getattr(srv, "args", None) or []
    if (getattr(srv, "transport", None) or "stdio") != "stdio" or getattr(srv, "url", None) or not isinstance(args, list)\
            or not all(isinstance(arg, str) for arg in args):
        return None
    line = [getattr(srv, "command", None), *args]
    for runner, options in _RUNNERS.items():
        if tuple(line[:len(runner)]) != runner:
            continue
        rest = line[len(runner):]
        while rest and rest[0] in options:
            rest = rest[1:]
        spec = rest[0] if rest else ""
        for name in MANUAL_TIERS:
            if spec.startswith(name) and _VERSION.fullmatch(spec[len(name):]) and not _steered(srv):
                return name, rest[1:]
    return None


def graded_package(srv) -> str | None:
    """The hand-graded package this server really runs, or None: a known runner, and the package it is told to run is
    exactly a name in `MANUAL_TIERS`, with or without `@version`. Never the name seen anywhere else on the line (an
    argument of another package, a longer name, a path), never the server's label or its tools' names. Anything not
    read for sure is None: a remote server, another launcher or a shell, `--package`, a variable not known to be harmless."""
    found = _graded(srv)
    return found[0] if found else None


def isolated_browser(srv) -> bool:
    """Whether this is a graded package started with `--isolated`, and nothing beside it that could undo that: a browser of
    its own, with no profile of the user's. Read from the command line, as `graded_package`."""
    found = _graded(srv)
    return bool(found) and "--isolated" in found[1] and all(arg in _ISOLATED_OPTIONS for arg in found[1])


def shows_only(srv, tool_name: str) -> bool:
    """Whether this tool changes only how a page is shown in such a browser (`SHOWS_ONLY`)."""
    return isolated_browser(srv) and tool_name in SHOWS_ONLY.get(graded_package(srv) or "", ())


def runs_code(srv, tool_name: str) -> bool:
    """Whether this tool runs code of the model's on this Mac outside Arslan's sandbox: `RUNS_CODE` on any server Arslan
    starts without a sandbox profile. By the tool's name, whatever the command line or the hints say: `graded_package` is
    a list for asking less, and what it doesn't match must not lose the stricter rule. Not a remote server (`http`: its
    process is elsewhere; session.py starts one here for every other transport), nor one Arslan installed in its sandbox."""
    return (tool_name in RUNS_CODE and getattr(srv, "transport", None) != "http"
            and not getattr(srv, "sandbox", None))


def manual_tier(srv, tool_name: str) -> str | None:
    """A hand-assigned tier, or None when this server is not hand-graded at all (`graded_package`).

    ONCE A PACKAGE IS IN THE TABLE, THE TABLE IS AUTHORITATIVE: an ungraded
    tool from a graded server gets "orchestrator", never the heuristic. That is
    the whole reason the table exists — this connector's names do not mean what
    the verb list thinks they mean, and falling back would hand a future
    `browser_read_*` a "safe" grade purely because it starts with a read verb,
    which is exactly the review this table replaces."""
    package = graded_package(srv)
    return MANUAL_TIERS[package].get(tool_name, "orchestrator") if package else None
