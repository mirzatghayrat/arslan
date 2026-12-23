"""v0.1.68: a Swift package's build that the command sandbox stopped tells the model which options build it here.

SwiftPM's lines below are what `swift build` and `swift test` printed under the real sandbox (macOS 27.2.1, Swift 6.4),
with the paths and the compiler's arguments shortened.
"""
import pytest

from server.orchestrator.recovery_hints import SANDBOX_SWIFT_PACKAGE_HINT, hint_for

CACHE = ("warning: /Users/x/Library/Caches/org.swift.swiftpm is not accessible or not writable, disabling user-level "
         "cache features.\n")
MANIFEST = (CACHE + "error: 'greeter': Invalid manifest (compiled with: [\"/toolchain/usr/bin/swiftc\", "
            "\"/w/Package.swift\", \"-o\", \"/t/TemporaryDirectory.2lk22L/greeter-manifest\"])\n"
            "sandbox-exec: sandbox_apply: Operation not permitted\n")
LINK = (CACHE + "error: permissionDenied\nerror: Ld /w/.build/out/Products/Debug/greeter normal failed with a nonzero "
        "exit code. Command line:     cd /w\n    /toolchain/usr/bin/swiftc -o greeter\nerror: Build failed\n")
PLIST = ("error: mkdtemp(/private/var/folders/ab/cd/T/swbuild.tmp.mRZ2jxmS): Operation not permitted (1)\n"
         "error: ProcessInfoPlistFile /w/.build/out/Products/Debug/GreeterLibTests.xctest/Contents/Info.plist\n")
XCODEBUILD = ("error: mkdtemp(/private/var/folders/ab/cd/T/swbuild.tmp.Z4INL6MU): Operation not permitted (1) "
              "(in target 'App' from project 'App')\n** BUILD FAILED **\n")


def _ran(stderr="", stdout="", *, sandbox="workspace", exit_code=1) -> dict:
    return {"ok": exit_code == 0, "exit_code": exit_code, "stdout": stdout, "stderr": stderr, "sandbox": sandbox,
            **({"error": f"exit code {exit_code}"} if exit_code else {})}


@pytest.mark.parametrize("output", [MANIFEST, LINK, PLIST], ids=["manifest", "link", "plist"])
def test_a_stopped_package_build_gets_the_two_options(output):
    assert hint_for("run_command", _ran(output)) == SANDBOX_SWIFT_PACKAGE_HINT
    assert hint_for("run_command", _ran(stdout=output)) == SANDBOX_SWIFT_PACKAGE_HINT
    assert hint_for("run_command", _ran(stdout=output, exit_code=0)) == SANDBOX_SWIFT_PACKAGE_HINT     # `2>&1 | tail`


@pytest.mark.parametrize("output", [MANIFEST, LINK, PLIST], ids=["manifest", "link", "plist"])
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
    "foo: error: permissionDenied\nerror: Ld /w/x normal failed\n",     # not at a line start: a wrapped/prefixed line
    "note: see the log\nerror: permissionDenied\n(no linker line under it)\n",   # the bare line, as a page/file echoes it
])
def test_other_failures_get_no_such_note(output):
    for result in (_ran(output), _ran(stdout=output), _ran(stdout=output, exit_code=0)):
        assert hint_for("run_command", result) != SANDBOX_SWIFT_PACKAGE_HINT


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
