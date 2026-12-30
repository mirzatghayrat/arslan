"""v0.1.69: what a command in the sandbox is told when an everyday install or build fails for something the sandbox
closes and the program's own words don't say so: macOS's account lookup (since v0.1.71 closed to run_python alone), and
its certificate service. The way inside comes first."""
import sys

import pytest

from server.orchestrator.recovery_hints import ACCOUNT_LOOKUP_HINT, SANDBOX_SWIFT_PACKAGE_HINT, hint_for
from server.services import code_sandbox, command_sandbox, terminal_exec

NODE = """node:os:123
    throw new ERR_SYSTEM_ERROR(ctx);

SystemError [ERR_SYSTEM_ERROR]: A system error occurred: uv_os_get_passwd returned ENOENT (no such file or directory)
    at Object.userInfo (node:os:365:11) {
  code: 'ERR_SYSTEM_ERROR',
"""
NODE_INFO = """  info: {
    errno: -2,
    code: 'ENOENT',
    message: 'no such file or directory',
    syscall: 'uv_os_get_passwd'
  },
"""
PYTHON = """Traceback (most recent call last):
  File "<string>", line 1, in <module>
KeyError: 'getpwuid(): uid not found: 501'
"""


def _ran(stderr="", stdout="", *, sandbox="workspace", exit_code=1, **more) -> dict:
    return {"ok": exit_code == 0, "exit_code": exit_code, "stdout": stdout, "stderr": stderr, "sandbox": sandbox,
            **({"error": f"exit code {exit_code}"} if exit_code else {}), **more}


# ── who the user is ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("output", [NODE, NODE_INFO, PYTHON], ids=["node", "node's fields", "python"])
def test_a_closed_account_lookup_is_named_with_the_way_inside_first(output):
    for result in (_ran(output), _ran(stdout=output), _ran(stdout=output, exit_code=0)):        # the last: `2>&1 | tail`
        assert hint_for("run_python", {**result, "sandboxed": True}) == ACCOUNT_LOOKUP_HINT
        assert ACCOUNT_LOOKUP_HINT not in (hint_for("run_command", result) or "")             # it has the lookup
    assert "outside" not in ACCOUNT_LOOKUP_HINT and "run_command" in ACCOUNT_LOOKUP_HINT


def test_plan_mode_is_told_the_way_inside_alone():
    assert hint_for("run_python", {**_ran(NODE, read_only=True), "sandboxed": True}) == ACCOUNT_LOOKUP_HINT
    assert hint_for("run_command", _ran(NODE, read_only=True)) is None


@pytest.mark.parametrize("result", [
    _ran(NODE, sandbox="outside"), _ran(PYTHON, sandbox="off"),
    _ran("KeyError: 'getpwnam(): name not found: builder'\n"),                    # a name nobody on this Mac has
    _ran("grep: see uv_os_get_passwd in the notes\n"),
    _ran("  # KeyError: 'getpwuid(): uid not found: 501' was fixed\n"),
])
def test_other_failures_get_no_word_of_it(result):
    for tool in ("run_command", "run_python"):
        assert ACCOUNT_LOOKUP_HINT not in (hint_for(tool, {**result, "sandboxed": result["sandbox"] == "workspace"}) or "")


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
async def test_the_real_sandbox_fails_with_those_words_and_leaves_the_named_ways_open(tmp_path):
    asks = "import getpass, os, pathlib, pwd; print(getpass.getuser(), pathlib.Path.home()); pwd.getpwuid(os.getuid())"
    result = await code_sandbox.run_python("import os, pwd; pwd.getpwuid(os.getuid())")
    assert result["exit_code"] == 1, result
    assert hint_for("run_python", result) == ACCOUNT_LOOKUP_HINT
    result = await terminal_exec.run(f"'{sys.executable}' -I -c '{asks}'", cwd=tmp_path, sandbox=True, offline=True)
    assert result["ok"] and len(result["stdout"].split()) == 2, result                         # the way the hint names


# ── a connection that failed after the proxy let it through ──────────────────────────────────────────────────────────

FONT = ("There was an issue establishing a connection while requesting https://fonts.example/css2?family=A:wght@100\n"
        "next/font: error:\nFailed to fetch `A` from the fonts' site.\n")


def test_a_connection_that_failed_past_the_proxy_may_be_the_certificate_service():
    for result in (_ran(FONT), _ran(stdout=FONT), _ran(stdout=FONT, exit_code=0),
                   _ran("error: failed to connect to https://fonts.example:443/a\n")):
        assert command_sandbox.maybe_certificate(result, {"fonts.example"}) == "fonts.example"
    note = command_sandbox.MAYBE_CERTIFICATE_NOTE.format(site="fonts.example")
    assert "may be" in note and "Allow system certificate checks in the sandbox" in note
    assert note.index("certificates of its own") < note.index("Allow system") and "outside" not in note


@pytest.mark.parametrize("result, reached", [
    (_ran(FONT), set()),                                                        # the proxy never opened it
    (_ran(FONT), {"other.example"}),
    (_ran(FONT, sandbox="outside"), {"fonts.example"}),
    (_ran(FONT, offline=True), {"fonts.example"}),
    (_ran(FONT + "x509: OSStatus -26276\n"), {"fonts.example"}),                # named: its own note and card say it
    (_ran("Failed to connect while requesting https://fonts.example/a: timed out\n"), {"fonts.example"}),
    (_ran("Error: a connection reset by https://fonts.example/a\n"), {"fonts.example"}),
    (_ran("Failed to fetch https://fonts.example/a: 404 Not Found\n"), {"fonts.example"}),
    (_ran("Connected to https://fonts.example/a\n"), {"fonts.example"}),
])
def test_another_cause_or_an_unknown_one_is_not_called_a_certificate(result, reached):
    assert command_sandbox.maybe_certificate(result, reached) is None


# ── Swift's module cache ─────────────────────────────────────────────────────────────────────────────────────────────

def test_the_next_failure_of_a_swift_package_still_gets_its_two_options():
    """With its module cache in reach, a package that imports `CompilerPluginSupport` gets as far as SwiftPM's own
    sandbox, as any other does."""
    after = ("error: 'macros': Invalid manifest (compiled with: [\"/toolchain/usr/bin/swiftc\"])\n"
             "sandbox-exec: sandbox_apply: Operation not permitted\n")
    assert hint_for("run_command", _ran(after)) == SANDBOX_SWIFT_PACKAGE_HINT
