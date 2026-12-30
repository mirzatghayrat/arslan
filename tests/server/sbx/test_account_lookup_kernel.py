"""macOS's account lookup (who an account is) for run_command's commands in the sandbox: open to them alone, and only
beside a resolver that stays closed, so no host name gets an address through it."""
from __future__ import annotations

import json
import os
import pwd
import sys

import pytest

from server.orchestrator.recovery_hints import ACCOUNT_LOOKUP_HINT, hint_for
from server.services import code_sandbox, command_sandbox, terminal_exec

macos = pytest.mark.skipif(sys.platform != "darwin" or not command_sandbox.available(), reason="seatbelt is macOS-only")
LOOKUP = '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))'
ASKS = "import os, pwd; print(pwd.getpwuid(os.getuid()).pw_name)"
MODES = {"offline": {"offline": True}, "online": {}, "through the proxy": {"proxy_port": 50123},
         "unread": {"proxy_port": 50123, "unread": True}, "plan mode": {"offline": True, "read_only": True},
         "certificates": {"proxy_port": 50123, "trust_service": True}}


# ── the text (every CI job) ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", MODES)
def test_the_lookup_opens_only_beside_a_closed_resolver(tmp_path, mode):
    """A host lookup goes to the resolver's own socket. A rule that lets a command reach a Unix socket, or the network
    past this Mac and the proxy, would let the lookup carry a question out: then this fails, and the lookup goes."""
    (tmp_path / "ws").mkdir()
    lines = command_sandbox.commands_profile(tmp_path / "ws", account_lookup=True, **MODES[mode]).splitlines()
    assert lines.count(LOOKUP) == 1 and "(deny default)" in lines
    reached = [line for line in lines if line.startswith("(allow") and ("network" in line.split(" (", 1)[0] or "socket" in line)]
    port = MODES[mode].get("proxy_port")
    assert set(reached) <= {'(allow network-outbound (remote tcp "localhost:*"))', '(allow network-bind network-inbound (local ip "*:*"))',
                            f'(allow network-outbound (remote tcp "localhost:{port}"))'}
    text = "\n".join(lines)
    assert "mDNSResponder" not in text and "dnssd" not in text and "com.apple.sysmond" not in text


@pytest.mark.parametrize("mode", MODES)
def test_only_who_asks_for_the_lookup_gets_it(tmp_path, mode):
    """The base (run_python, the artifact checks, MCP servers), a plugin hook's and the start test's commands profile."""
    (tmp_path / "ws").mkdir()
    assert "libinfo" not in command_sandbox.commands_profile(tmp_path / "ws", **MODES[mode])


@pytest.mark.parametrize("private, asked", [(False, True), (True, False)], ids=["run_command", "verify"])
async def test_run_command_asks_for_it_and_verify_does_not(tmp_path, monkeypatch, private, asked):
    seen = []

    def wrapper(workspace, **kw):
        seen.append(kw["account_lookup"])
        raise ZeroDivisionError

    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    monkeypatch.setattr(command_sandbox, "wrapper", wrapper)
    (tmp_path / "ws").mkdir()
    (tmp_path / "own").mkdir()
    with pytest.raises(ZeroDivisionError):
        await terminal_exec.run("true", cwd=tmp_path / "ws", sandbox=True, offline=True,
                                **({"private": tmp_path / "own"} if private else {}))
    assert seen == [asked]


# ── the real sandbox (macOS) ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.macos
@macos
@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
async def test_a_command_can_ask_who_the_user_is_and_no_host_gets_an_address(tmp_path, offline):
    """`localhost.` is a name the resolver answers itself: with its socket in reach it would get an address here."""
    code = f"""
import json, socket
{ASKS}
def fails(call):
    try:
        call()
    except OSError as exc:
        return type(exc).__name__, exc.errno
sock = socket.socket(socket.AF_UNIX)
print(json.dumps([fails(lambda: socket.getaddrinfo("localhost.", 443)), fails(lambda: socket.gethostbyname("localhost.")),
                  fails(lambda: sock.connect("/private/var/run/mDNSResponder"))]))
"""
    script = tmp_path / "ask.py"
    script.write_text(code)
    result = await terminal_exec.run(f"'{sys.executable}' -I ask.py", cwd=tmp_path, sandbox=True, offline=offline)
    assert result["ok"] is True and result["sandbox"] == "workspace", result
    name, answers = result["stdout"].split("\n", 1)
    assert name == pwd.getpwuid(os.getuid()).pw_name
    one, two, sock = json.loads(answers)
    assert one[0] == two[0] == "gaierror" and sock == ["PermissionError", 1]


@pytest.mark.macos
@macos
async def test_run_python_keeps_it_closed_and_is_told_where_it_is_open():
    result = await code_sandbox.run_python(ASKS)
    assert result["ok"] is False or result["exit_code"] != 0, result
    assert hint_for("run_python", result) == ACCOUNT_LOOKUP_HINT
    assert "run_command" in ACCOUNT_LOOKUP_HINT and "outside" not in ACCOUNT_LOOKUP_HINT


@pytest.mark.macos
@macos
async def test_the_process_table_did_not_come_with_it(tmp_path):
    result = await terminal_exec.run("/usr/bin/pgrep -x launchd", cwd=tmp_path, sandbox=True, offline=True)
    assert result["ok"] is False and result["stdout"].strip() == "", result


def test_a_command_that_still_fails_that_way_is_not_told_its_sandbox_closes_it():
    failed = {"ok": False, "exit_code": 1, "stdout": "", "stderr": "KeyError: 'getpwuid(): uid not found: 501'\n", "error": "exit code 1"}
    assert ACCOUNT_LOOKUP_HINT not in (hint_for("run_command", {**failed, "sandbox": "workspace"}) or "")
    assert hint_for("run_python", {**failed, "sandboxed": True}) == ACCOUNT_LOOKUP_HINT
    assert ACCOUNT_LOOKUP_HINT not in (hint_for("run_python", {**failed, "sandboxed": False}) or "")
