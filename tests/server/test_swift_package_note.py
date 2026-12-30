"""v0.1.68: a Swift package's build that the command sandbox stopped tells the model which options build it here.

SwiftPM's lines below are what `swift build` and `swift test` printed under the real sandbox (macOS 27.2.1, Swift 6.4),
with the paths and the compiler's arguments shortened.
"""
import time

import pytest

from server.orchestrator import recovery_hints
from server.orchestrator.recovery_hints import (SANDBOX_SWIFT_KEYCHAIN_HINT, SANDBOX_SWIFT_KEYCHAIN_OUTSIDE,
                                                SANDBOX_SWIFT_PACKAGE_HINT, hint_for)

CACHE = ("warning: /Users/x/Library/Caches/org.swift.swiftpm is not accessible or not writable, disabling user-level "
         "cache features.\n")
MANIFEST = (CACHE + "error: 'greeter': Invalid manifest (compiled with: [\"/toolchain/usr/bin/swiftc\", "
            "\"/w/Package.swift\", \"-o\", \"/t/TemporaryDirectory.2lk22L/greeter-manifest\"])\n"
            "sandbox-exec: sandbox_apply: Operation not permitted\n")
#: Swift 6.4, macOS 27.2: its warnings about the manifest come between (one such block a platform), and the last of them, a
#: link, stands on `sandbox-exec`'s own line.
_WARNED = ("/w/Package.swift:7:27: warning: 'v10_13' is deprecated: macOS 12.0 is the oldest supported version "
           "[#DeprecatedDeclaration]\n 5 |     name: \"greeter\",\n 6 |     platforms: [\n 7 |         .macOS(.v10_13),\n"
           "   |                 `- warning: 'v10_13' is deprecated\n 8 |     ],\n\n")
_PAGE = "[#DeprecatedDeclaration]: <https://docs.swift.org/compiler/documentation/diagnostics/deprecated-declaration>"
_FIRST, _LAST = MANIFEST.removeprefix(CACHE).splitlines(keepends=True)
WARNED = CACHE + _FIRST + _WARNED * 5 + _PAGE + _LAST
LINK = (CACHE + "error: permissionDenied\nerror: Ld /w/.build/out/Products/Debug/greeter normal failed with a nonzero "
        "exit code. Command line:     cd /w\n    /toolchain/usr/bin/swiftc -o greeter\nerror: Build failed\n")
PLIST = ("error: mkdtemp(/private/var/folders/ab/cd/T/swbuild.tmp.mRZ2jxmS): Operation not permitted (1)\n"
         "error: ProcessInfoPlistFile /w/.build/out/Products/Debug/GreeterLibTests.xctest/Contents/Info.plist\n")
XCODEBUILD = ("error: mkdtemp(/private/var/folders/ab/cd/T/swbuild.tmp.Z4INL6MU): Operation not permitted (1) "
              "(in target 'App' from project 'App')\n** BUILD FAILED **\n")


def _ran(stderr="", stdout="", *, sandbox="workspace", exit_code=1) -> dict:
    return {"ok": exit_code == 0, "exit_code": exit_code, "stdout": stdout, "stderr": stderr, "sandbox": sandbox,
            **({"error": f"exit code {exit_code}"} if exit_code else {})}


@pytest.mark.parametrize("output", [MANIFEST, WARNED, LINK, PLIST], ids=["manifest", "warned", "link", "plist"])
def test_a_stopped_package_build_gets_the_two_options(output):
    assert hint_for("run_command", _ran(output)) == SANDBOX_SWIFT_PACKAGE_HINT
    assert hint_for("run_command", _ran(stdout=output)) == SANDBOX_SWIFT_PACKAGE_HINT
    assert hint_for("run_command", _ran(stdout=output, exit_code=0)) == SANDBOX_SWIFT_PACKAGE_HINT     # `2>&1 | tail`


@pytest.mark.parametrize("output", [MANIFEST, WARNED, LINK, PLIST], ids=["manifest", "warned", "link", "plist"])
@pytest.mark.parametrize("sandbox", ["outside", "off", "unavailable"])
def test_outside_the_sandbox_it_gets_no_such_note(output, sandbox):
    assert hint_for("run_command", _ran(output, sandbox=sandbox)) != SANDBOX_SWIFT_PACKAGE_HINT


@pytest.mark.parametrize("output", [
    XCODEBUILD,                                                                 # these options are not xcodebuild's
    "xcodebuild: error: Could not resolve package dependencies:\n  " + MANIFEST.splitlines()[1] + "\n"
    "sandbox-exec: sandbox_apply: Operation not permitted\n",
    "sandbox-exec: sandbox_apply: Operation not permitted\n",                   # some other nested sandbox
    "Sources/App/main.swift:3:1: error: cannot find 'foo' in scope\nerror: Build failed\n",
    "error: 'greeter': Invalid manifest (compiled with: [])\nPackage.swift:3:1: error: expected ')'\n",
    CACHE + "Build complete! (1.22s)\n",
    CACHE + _FIRST + _WARNED * 5 + _PAGE + "\n",                                 # the warnings alone
    CACHE + _WARNED * 5 + _PAGE + _LAST,                                        # no manifest failed
    CACHE + _FIRST + "error: Build failed\n" + _LAST,                           # another error's line
    CACHE + _FIRST + "x\n" * 81 + _LAST,                                        # too far apart to be one failure
    CACHE + _FIRST + "x: " + _LAST,                                             # a quoted line, or another program's
    CACHE + _FIRST + "[#A]: <a> " + _LAST,
    "foo: error: permissionDenied\nerror: Ld /w/x normal failed\n",     # not at a line start: a wrapped/prefixed line
    "note: see the log\nerror: permissionDenied\n(no linker line under it)\n",   # the bare line, as a page/file echoes it
])
def test_other_failures_get_no_such_note(output):
    for result in (_ran(output), _ran(stdout=output), _ran(stdout=output, exit_code=0)):
        assert hint_for("run_command", result) != SANDBOX_SWIFT_PACKAGE_HINT


def test_a_hostile_output_costs_no_more_than_its_length():
    for text in (_FIRST * 20_000, (_FIRST + "x\n" * 79) * 3_000, _FIRST + "[#A]: <" * 200_000, "error: '" * 200_000,
                 _FIRST + ("[#" + "A" * 2_000 + "\n") * 700):
        began = time.perf_counter()
        assert not recovery_hints._SANDBOX_SWIFT_PACKAGE.search(text)
        assert time.perf_counter() - began < 2


def test_the_note_is_short_and_names_no_way_out_of_the_sandbox():
    assert len(SANDBOX_SWIFT_PACKAGE_HINT) < 220
    assert "--disable-sandbox --build-system native" in SANDBOX_SWIFT_PACKAGE_HINT
    for word in ("outside_sandbox", "xcodebuild", "because"):
        assert word not in SANDBOX_SWIFT_PACKAGE_HINT



def test_a_read_only_plan_mode_run_gets_no_note():
    """A plan-mode command runs read-only and offline in the sandbox, so `--disable-sandbox` can't help there; the
    executor marks the result `read_only` (server/registry/executors.py) and the note is withheld."""
    plan = {**_ran(LINK), "read_only": True}
    assert hint_for("run_command", plan) != SANDBOX_SWIFT_PACKAGE_HINT
    assert hint_for("run_command", _ran(LINK)) == SANDBOX_SWIFT_PACKAGE_HINT        # the same output, not read-only


def test_catting_a_file_that_holds_the_bare_line_gets_no_note():
    """`cat` of a file or page that prints `error: permissionDenied` with no SwiftPM linker line under it is not a
    stopped build, so it gets no note. The result carries no command text, so the two-line shape stands in for it."""
    page = "error: permissionDenied\nSee the troubleshooting guide for details.\n"
    for result in (_ran(stdout=page, exit_code=0), _ran(page)):
        assert hint_for("run_command", result) != SANDBOX_SWIFT_PACKAGE_HINT


# v0.1.69: the end of `swift package --disable-sandbox resolve` for a package with macros under the real sandbox (macOS
# 27.2, Swift 6.4.4), shortened. With `--disable-keychain` such a package built there.
KEYCHAIN = ("Fetched https://github.com/swiftlang/swift-syntax.git (0.15s)\n"
            "Working copy of https://github.com/swiftlang/swift-syntax.git resolved at 601.0.1\n"
            "error: Failed to find credentials for 'https://download.swift.org' in keychain: status -50\n")
KEYCHAIN_NOTE = f"{SANDBOX_SWIFT_KEYCHAIN_HINT} {SANDBOX_SWIFT_KEYCHAIN_OUTSIDE}"


def test_a_fetch_that_asked_the_keychain_gets_the_option_that_leaves_it_out():
    for result in (_ran(KEYCHAIN), _ran(stdout=KEYCHAIN), _ran(stdout=KEYCHAIN, exit_code=0)):      # `2>&1 | tail`
        assert hint_for("run_command", result) == KEYCHAIN_NOTE
    assert "`--disable-keychain`" in SANDBOX_SWIFT_KEYCHAIN_HINT and "outside" not in SANDBOX_SWIFT_KEYCHAIN_HINT
    assert SANDBOX_SWIFT_KEYCHAIN_OUTSIDE.startswith("Only if ")


def test_a_build_stopped_by_both_is_told_both():
    assert hint_for("run_command", _ran(KEYCHAIN + LINK)) == f"{SANDBOX_SWIFT_PACKAGE_HINT} {KEYCHAIN_NOTE}"
    assert hint_for("run_command", _ran(KEYCHAIN, LINK)) == f"{SANDBOX_SWIFT_PACKAGE_HINT} {KEYCHAIN_NOTE}"


@pytest.mark.parametrize("result", [
    _ran(KEYCHAIN, sandbox="outside"), _ran(KEYCHAIN, sandbox="off"), {**_ran(KEYCHAIN), "read_only": True},
    _ran("build.log:7:" + KEYCHAIN.splitlines()[-1] + "\n"),                     # a search that found the line
    _ran("error: Failed to find credentials for 'https://packages.example' in netrc file\n"),
    _ran("security: SecKeychainSearchCopyNext: The specified item could not be found in the keychain.\n"),
    _ran(MANIFEST), _ran(LINK)])
def test_nothing_else_gets_the_keychain_note(result):
    assert SANDBOX_SWIFT_KEYCHAIN_HINT not in (hint_for("run_command", result) or "")
