"""Specific alternatives at the moment a tool fails (0.1.50 P2, design 1.3).

A system-prompt rule ("when a tool fails, try another route") did not change
behaviour in the kernel bench: on T1 Arslan handed back after AppleScript was
refused, while Hermes switched to EventKit every time. What works is naming
the alternative where the failure happens. This table maps known failure
signatures to concrete routes; the hint is trusted host text appended after
the untrusted result frame, never inside it.
"""
from __future__ import annotations

import re

_HINTS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"-1743\b|-10004\b|not authori[sz]ed to send apple events|privilege violation", re.I),
     "macOS refused AppleScript automation for this app. Other routes, in order: a Swift script that uses "
     "EventKit for Reminders or Calendar (write it to a .swift file and run `swift file.swift`; it uses a "
     "different permission), a Shortcut (mac_list_shortcuts / mac_run_shortcut), or ask the user to allow "
     "Automation for Arslan in System Settings. Do not retry the same AppleScript."),
    (re.compile(r"command not found|/bin/bash: [\w./-]+: no such file or directory", re.I),
     "That command is not installed. Use an installed alternative, or a short python3 or swift script; "
     "installing it is a heavier step: propose it in one line first unless the user asked for it."),
    (re.compile(r"permission denied|operation not permitted|read-only file system", re.I),
     "The system refused that location. Save inside the workspace folder (it is writable), or explain "
     "exactly which path was refused."),
)

_WEB_EMPTY = ("That page gave no readable text (it may need scripts). Try browser_open (via find_tools) for script-rendered "
              "pages, or another source from your search results.")
_WEB_BLOCKED = "That site refused the request. Use another source; do not retry this URL."
# web_extract says "url refused: <label>" when Arslan's OWN network guard (net_pin) refused the
# address. It is never the site's refusal: "blocked address (local network)" matched the pattern
# above and was answered "That site refused the request" (0.1.61 final review).
_WEB_GUARD_PREFIX = "url refused:"
_WEB_GUARD_HTTPS_ONLY_LABEL = "behind fake-IP DNS only https:// on port 443 is fetched"
_WEB_GUARD_HTTPS_ONLY = ("Arslan's own network guard refused this address, not the site. Retry once "
                         "with the https:// form of the same page if it has one; otherwise use "
                         "another source.")
#: E16 (#1153): a public address refused only for how it is written (`net_pin._RespelledLiteral`): the plain form
#: is fetched, so this one, unlike the other guard refusals, invites one retry.
_WEB_GUARD_RESPELLED_LABEL = "address not in its plain form"
_WEB_GUARD_RESPELLED = ("Arslan's own network guard refused how this address is written, not the address or the "
                        "site. Retry once with the plain form of the address (no trailing dot, no %zone after an "
                        "IPv6 address); otherwise use another source.")
_WEB_GUARD_REFUSED = ("Arslan's own network guard refused this address (it is on the local network "
                      "or not a valid public host). Don't retry it; use another source.")
# web_extract says "fetch failed: the site refused (http 403)" when the SITE answered 401, 403 or
# 451 to a page read (it used to say "key-rejected", a search API key's word). The generic
# site-refusal pattern in `hint_for` matches that text too, since the number is in it, and would
# answer "That site refused the request": the branch for this label has to come before it. The
# label is the executor's own, so it is matched at the start of the error and nowhere else. The
# hint follows the code, because the remedy does: a 403 blocks automated reading, a 401 wants a
# sign-in Arslan does not have, a 451 is a legal block. Any other code in that shape (none is
# produced today) gets the 403 sentence.
_WEB_SITE_REFUSED_LABEL = re.compile(r"fetch failed: the site refused \(http (\d{3})\)")
_WEB_SITE_REFUSED = ("This site blocks automated reading. Don't retry this URL; use another "
                     "source, or browser_open (via find_tools) if the page is essential.")
_WEB_SITE_REFUSED_BY_CODE = {
    401: "This page needs a sign-in Arslan doesn't have; use another source.",
    451: "This page is unavailable for legal reasons here; use another source.",
}


# S2a-1: inside the command sandbox no Apple Event reaches any app (-600 under its deny rule; -10004
# under any seatbelt wrapper on macOS 26, measured 2026-10-20). Automation permission is not the
# cause there, so the hint never sends the user to System Settings, and no outside card is offered.
# SBX-3: on the default-deny base the app's lookup is refused first, so osascript reports the app itself as
# not found (-1728, measured 2026-11-02 on macOS 26.6.2). Only that form: -1728 for an element is the script's.
_SANDBOX_APPLE_EVENTS = re.compile(r"execution error: (?:.*\((?:-600|-1743|-10004)\)"
                                   r"|Can[\u2019']t get application \"[^\"]*\"\. \(-1728\))")
SANDBOX_APPLE_EVENTS_HINT = (
    "Apple Events can't be sent from inside the command sandbox, so this AppleScript reached no app. Run the "
    "AppleScript as its own run_command (`osascript -e '…'` or a here-doc, nothing else in the command): the "
    "user is asked, and an approved one runs outside the sandbox. Or use mac_applescript if it is in your tools, "
    "or the desktop_* tools for that app if you have them; otherwise tell the user what you needed.")
# S2a-1 (U11, ③Hands, ⓪Plan): an approved script runs bare only when it is a plain script for
# Reminders, Calendar, Notes or Contacts that saves, exports or names no file (by Hands' reading and
# task_service.unwrapped_once). Any other is kept under the sandbox's profiles, where it reaches no app.
KEPT_WRAPPED_HINT = (
    "This AppleScript stays sandboxed even approved, where Apple Events can't be sent. Only a plain script "
    "for Reminders, Calendar, Notes or Contacts, each named as a literal, runs outside the sandbox, and only "
    "if it doesn't reach past the app (a shell, other script text, a raw event, AppleScriptObjC, an app's "
    "own actions), touch a file (read, write, save, export, a file path), hand off a URL or the clipboard, "
    "delete, send or pay. Use mac_applescript if it is in your tools: its card shows the user the whole "
    "script. Otherwise tell the user what you needed.")
# 0.1.64 pre-tag (L7-7 T1 r2): an approved script kept wrapped only because of a `--` or `#` comment
# (`task_service.kept_for_comment`, the same check that kept it wrapped, set on the result by tool_execute). It fails
# in the sandbox whatever the error looks like, so the hint says why and that the same script without comments runs
# outside the sandbox once approved. The decision is unchanged; 0.1.65 may strip comments before the check instead.
KEPT_FOR_COMMENT_HINT = (
    "This AppleScript was approved but stayed inside the command sandbox only because it has comments (`--` or "
    "`#`). In there it can't load Standard Additions or send Apple Events, so it fails even when it is valid. Run "
    "the same script again without any comments: approved, it then runs outside the sandbox.")
# STY2 r4: inside the command sandbox osascript can't load Standard Additions or an app's scripting dictionary, so a
# valid script (`return current date`, `set now to (current date)`, an app's terms in a tell block) fails to compile
# with -2740 or -2741, the text a real typo prints (probe of 2026-11-10, macOS 26). T1 spent about 20 calls guessing
# syntax over 9 of them. The note says both causes and names no way out of the sandbox: that stays the card's to
# offer, and only for Apple Events (above). Only osascript's own compile-error form (`start:end: syntax error: …
# (-2740|-2741)`), and only in the command sandbox ("workspace"): the outside wrapper was not measured.
_SANDBOX_OSA_COMPILE = re.compile(r"\d+:\d+: syntax error: [^\n]*\((?:-2740|-2741)\)")
SANDBOX_OSA_COMPILE_HINT = (
    "Inside the command sandbox, osascript can't load Standard Additions or an app's dictionary, so even a valid "
    "script may fail to compile here. A real typo prints the same error.")


# v0.1.68: SwiftPM in the command sandbox. It reads `Package.swift` in a sandbox of its own, which can't start in this
# one, and its default build system (swift-build) stops at the first property list or product it makes. With both
# options below build, test and run pass (probed on macOS 27.2.1, Swift 6.4). Only SwiftPM's own lines are matched, on
# either stream and at any exit code: `swift build 2>&1 | tail` exits 0.
# Each alternative is two lines, or one line anchored to its own start, so a lone `error: permissionDenied` echoed from
# a file or a page is not enough: the link failure needs the `error: Ld ` line under it, the one a stopped SwiftPM
# build prints. `foo: error: permissionDenied` is not at a line start, so it is out too. xcodebuild stops on the same
# `permissionDenied` and the same `mkdtemp`, but its lines differ (`xcodebuild: error: Could not resolve package
# dependencies:` under the first; the target's name after `(1)` on the second) and `--disable-sandbox` is not its
# option, so it gets no note. The result carries no command text, so the hint is not gated on the program being
# `swift`; the two-line shapes stand in for that. A read-only (plan-mode) run gets no note: there the command can
# neither leave the sandbox nor reach the network, so `--disable-sandbox` can't help.
# Between the two lines of the manifest's failure Swift 6.4 prints its warnings about the manifest (41 lines measured, for
# deprecated platforms), the last of them, a link to the warning's page, right before `sandbox-exec` on its line: so up
# to 80 lines, none of them another `error: `.
# LOOK AGAIN when SwiftPM removes `--build-system native`, which it calls deprecated (Swift 6.4): this note, and the
# choice behind it (the profile opens nothing in the per-user temp folder for swift-build).
_SANDBOX_SWIFT_PACKAGE = re.compile(
    r"^error: '[^'\n]*': Invalid manifest \([^\n]*\n(?:(?!error: )[^\n]*\n){0,80}?"
    r"(?:\[#\w+\]: <[^>\n]*>)?sandbox-exec: sandbox_apply: Operation not permitted$"
    r"|^error: permissionDenied\nerror: Ld "
    r"|^error: mkdtemp\([^\n]*/swbuild\.tmp\.\w+\): Operation not permitted \(1\)$", re.M)
SANDBOX_SWIFT_PACKAGE_HINT = (
    "Run it again here with `--disable-sandbox --build-system native` (also `swift test`, `swift run`). "
    "Outside this sandbox, leave out `--disable-sandbox`.")
# v0.1.69: SwiftPM looks for a sign-in in the keychain before some downloads, also where none is needed (a package with
# macros asks download.swift.org for a prebuilt swift-syntax), and the sandbox closes the keychain: SwiftPM then ends on
# this line of its own. Its option for that is one of `swift build`, `test`, `run` and `package` alike (Swift 6.4.4's
# help; of `package` itself, not of what follows it). As above: only that line, on either stream, at any exit code.
_SANDBOX_SWIFT_KEYCHAIN = re.compile(r"^error: Failed to find credentials for '[^'\n]*' in keychain: status -?\d+$", re.M)
SANDBOX_SWIFT_KEYCHAIN_HINT = (
    "SwiftPM looked for a sign-in in the keychain, which the sandbox closes. Public packages need none: run it again "
    "with `--disable-keychain` added right after `swift build`, `swift test`, `swift run` or `swift package`, and keep "
    "its other options.")
SANDBOX_SWIFT_KEYCHAIN_OUTSIDE = (
    "Only if a private source needs a sign-in kept in the keychain, run it again with outside_sandbox: true and a short "
    "why, which the user reads before deciding.")
_SANDBOX_SWIFT = ((_SANDBOX_SWIFT_PACKAGE, SANDBOX_SWIFT_PACKAGE_HINT),
                  (_SANDBOX_SWIFT_KEYCHAIN, f"{SANDBOX_SWIFT_KEYCHAIN_HINT} {SANDBOX_SWIFT_KEYCHAIN_OUTSIDE}"))


# v0.1.69: asking macOS who the user is fails in run_python's sandbox (`sandbox_profile`: the account lookup is closed), in
# words that name neither a refusal nor the sandbox: Python's `pwd.getpwuid()`, and node's `os.userInfo()` in a program it
# starts, as printed under the real sandbox on macOS 27.2. Only these lines, on either stream. Python's `getpwnam` isn't
# one: a name can really be missing. A command in the sandbox has the lookup (`command_sandbox._ACCOUNT_LOOKUP`).
_SANDBOX_ACCOUNT_LOOKUP = re.compile(r"\buv_os_get_passwd returned ENOENT\b|^\s*syscall: 'uv_os_get_passwd'"
                                     r"|^KeyError: ['\"]getpwuid\(\): uid not found: \d+['\"]", re.M)
ACCOUNT_LOOKUP_HINT = (
    "run_python's sandbox closes macOS's account lookup, so asking it who the user is fails here (Python's "
    "`pwd.getpwuid()`, node's `os.userInfo()`); the code isn't at fault. A command run with run_command can ask it.")
#: Said no more; here until the tests that pin it change (tests/server/test_everyday_install_hints_0169.py).
ACCOUNT_LOOKUP_OUTSIDE = ("Only if the tool can't do without the lookup itself, run it again with outside_sandbox: true "
                          "and a short why, which the user reads before deciding.")


# An MCP result whose text says an image file was saved and that returned no picture (server/mcp/pictures.py), from a
# tool known to just read. Arslan's own words: they quote nothing of the server's, and ask for no call again (the
# text could be anyone's, about anything).
MCP_IMAGE_SAVED_HINT = (
    "This result mentions a saved image file. The file may be in the tool's own folder, which you can't read. You see "
    "a picture only when a result returns it; a screenshot tool usually returns it when it is given no file name.")


#: A connected server refused a path outside the folders it allows itself ("File access denied: … is outside allowed
#: roots", Playwright's; "path outside allowed directories", the file server's).
_MCP_OUTSIDE_ROOTS = re.compile(r"\boutside (?:of )?(?:the |its )?allowed (?:roots?|director(?:y|ies)|folders?|paths?)\b", re.I)
MCP_OUTSIDE_ROOTS_HINT = (
    "This server only uses its own folders. For a picture, call the tool again without a file name: the picture then "
    "usually comes back with the result.")


def hint_for(tool_key: str, result: dict) -> str | None:
    """A trusted recovery hint for a failed tool result (or an MCP result whose picture went to a file, or a Swift
    package's build or fetch, or an account lookup, that a pipe hid the failure of), or None."""
    if tool_key.startswith("mcp_") and result.get("ok") and result.get("image_saved") is True:
        return MCP_IMAGE_SAVED_HINT
    if result.get("sandbox") == "workspace" and not result.get("read_only"):
        swift = [hint for pattern, hint in _SANDBOX_SWIFT
                 if any(pattern.search(str(result.get(stream) or "")) for stream in ("stderr", "stdout"))]
        if swift:
            return " ".join(swift)
    if tool_key == "run_python" and result.get("sandboxed") and any(
            _SANDBOX_ACCOUNT_LOOKUP.search(str(result.get(stream) or "")) for stream in ("stderr", "stdout")):
        return ACCOUNT_LOOKUP_HINT
    if result.get("ok"):
        return None
    if tool_key.startswith("mcp_") and _MCP_OUTSIDE_ROOTS.search(str(result.get("error") or "")):
        return MCP_OUTSIDE_ROOTS_HINT
    text = " ".join(str(result.get(k) or "") for k in ("error", "stderr", "stdout", "summary"))
    # #1001 review L3: a compile error only in the command sandbox, as the compile hint below (the outside wrapper's
    # Standard Additions were not measured); an Apple Events refusal in either, as the hints after it.
    if result.get("kept_for_comment") and (
            (result.get("sandbox") in ("workspace", "outside") and _SANDBOX_APPLE_EVENTS.search(text))
            or (result.get("sandbox") == "workspace" and _SANDBOX_OSA_COMPILE.search(text))):
        return KEPT_FOR_COMMENT_HINT
    if result.get("sandbox") in ("workspace", "outside") and _SANDBOX_APPLE_EVENTS.search(text):
        return KEPT_WRAPPED_HINT if result.get("kept_wrapped") else SANDBOX_APPLE_EVENTS_HINT
    if result.get("sandbox") == "workspace" and _SANDBOX_OSA_COMPILE.search(text):
        return SANDBOX_OSA_COMPILE_HINT
    if tool_key == "web_extract":
        error = str(result.get("error") or "")
        if error.startswith(_WEB_GUARD_PREFIX):
            # Checked first: the guard's labels must never reach the site-refusal pattern. Any
            # label but the https-only and the plain-form ones (an unknown one included) means "do not retry".
            label = error[len(_WEB_GUARD_PREFIX):].strip()
            if label == _WEB_GUARD_RESPELLED_LABEL:
                return _WEB_GUARD_RESPELLED
            return _WEB_GUARD_HTTPS_ONLY if label == _WEB_GUARD_HTTPS_ONLY_LABEL else _WEB_GUARD_REFUSED
        refused = _WEB_SITE_REFUSED_LABEL.match(error)
        if refused:
            # Before the generic pattern below, which would call it "That site refused the request".
            return _WEB_SITE_REFUSED_BY_CODE.get(int(refused.group(1)), _WEB_SITE_REFUSED)
        if re.search(r"no extractable text|empty|javascript", text, re.I):
            return _WEB_EMPTY
        if re.search(r"\b(401|403|429|451)\b|blocked|forbidden|rejected|paywall", text, re.I):
            return _WEB_BLOCKED
        return None
    from server.services import command_sandbox
    if tool_key == "run_command" and command_sandbox.only_cant_start(result):
        return None                     # v0.1.69: a program macOS doesn't start, not a location; the note says so
    if tool_key == "run_command" and command_sandbox.WRITE_ALSO in (result.get("note") or ""):
        return None                     # a tool's own folder: its files don't go in the work folder, and the note says how
    for pattern, hint in _HINTS:
        if pattern.search(text):
            return hint
    return None
