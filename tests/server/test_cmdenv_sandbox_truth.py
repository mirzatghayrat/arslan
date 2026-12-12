"""v0.1.66-beta.4, the command sandbox tells the truth (lane cmdenv). What runs on every platform: the readings of a
finished command's output (`terminal_exec.explain`, `command_sandbox`'s patterns), the proxy's record of a destination
it refused outright, and the tool's own description. The kernel's side (/tmp and /var/tmp writable, the trust agent and
dirhelper open) is measured on macOS: tests/server/sbx/test_cmdenv_seatbelt.py and test_sbx_service_allowlist.py.

- A: bash's "cannot create temp file for here document" is a sandbox stop and a failed step, even at exit 0.
- B: Apple's curl (exit 60) and Python's certificate failures read as a failed certificate check; only
  Security.framework's own wordings offer the trust service's card (the switch that can't help curl or Python).
- C: every 403 the proxy answers reads as its refusal (`UNREAD_REFUSED` was missing), and a destination it refused
  outright is named in the result's note even when the command printed nothing (curl -s, exit 0).
- F: the tool description names exactly what a command may write.
"""
import asyncio
from pathlib import Path

import pytest

from server.registry.tool_defs import terminal as terminal_tool
from server.services import command_sandbox, net_policy, sandbox_proxy, terminal_exec
from tests.server.sbx import proxy_token

HEREDOC_LINE = "/bin/bash: cannot create temp file for here document: Operation not permitted\n"


def _explain(result: dict, **kw) -> dict:
    return terminal_exec.explain({"stdout": "", "stderr": "", **result}, cwd=Path("/w"), closed=[], mode="workspace",
                                 timed_out=False, command="python3 - <<'PY'", **kw)


# ── A: a here-document bash couldn't write ───────────────────────────────────

@pytest.mark.parametrize("exit_code", [0, 1])
def test_a_here_document_bash_couldnt_write_is_a_failed_step_whatever_the_exit_code(exit_code):
    result = _explain({"ok": exit_code == 0, "exit_code": exit_code, "stderr": HEREDOC_LINE, "sandbox": "workspace"})
    assert result["ok"] is False and result["sandbox_denied"] is True, result
    assert result["error"].startswith("the sandbox stopped this command")
    assert "$TMPDIR" in result["note"] and "printf" in result["note"]


@pytest.mark.parametrize("stderr", ["bash: cannot create temp file for here-document: No space left on device\n"])
def test_bash_5s_wording_reads_the_same(stderr):
    assert command_sandbox.heredoc_refused({"sandbox": "workspace", "stderr": stderr})


@pytest.mark.parametrize("sandbox", ["outside", "off", "unavailable"])
def test_outside_the_sandbox_the_line_is_not_the_sandboxs(sandbox):
    result = _explain({"ok": True, "exit_code": 0, "stderr": HEREDOC_LINE, "sandbox": sandbox}, )
    assert result["ok"] is True and "sandbox_denied" not in result


def test_the_stop_note_no_longer_says_tmp_is_closed():
    note = command_sandbox.note(Path("/w"), refused="touch: /tmp/x: Operation not permitted")
    assert "/tmp is closed" not in note and "/tmp, /var/tmp" in note


# ── B: certificate checks ────────────────────────────────────────────────────

CURL_60 = "curl: (60) SSL certificate problem: unable to get local issuer certificate\n"
PYTHON = ("urllib.error.URLError: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to "
          "get local issuer certificate (_ssl.c:1000)>\n")
SWIFT = "Error Domain=NSURLErrorDomain Code=-1202 \"The certificate for this server is invalid.\"\n"


@pytest.mark.parametrize("stderr", [CURL_60, PYTHON, SWIFT])
def test_every_tools_certificate_failure_reads_as_one(stderr):
    result = {"ok": False, "exit_code": 60, "stderr": stderr, "sandbox": "workspace"}
    assert command_sandbox.trust_check_failed(result) and command_sandbox.stopped_by_sandbox(result)
    explained = _explain(dict(result))
    assert explained["sandbox_denied"] is True and "certificate" in explained["note"]


@pytest.mark.parametrize("stderr,card", [(CURL_60, False), (PYTHON, False), (SWIFT, True)])
def test_only_security_frameworks_wordings_offer_the_trust_service_card(stderr, card):
    """The user's switch opens trustd, which Swift, Xcode and Go use; curl and Python use the agent open online
    already, so their failure is likely the site's certificate."""
    assert command_sandbox.trust_service_failed({"ok": False, "stderr": stderr, "sandbox": "workspace"}) is card


# ── C: the proxy's refusals ──────────────────────────────────────────────────

@pytest.mark.parametrize("answer", [sandbox_proxy.DENIED, sandbox_proxy.OUTSIDE_ONLY, sandbox_proxy.UNREAD_REFUSED])
def test_every_403_the_proxy_answers_reads_as_its_refusal(answer):
    result = {"ok": False, "exit_code": 1, "stdout": "", "sandbox": "workspace",
              "stderr": f"urllib.error.HTTPError: HTTP Error 403: {answer[1]}\n"}
    assert command_sandbox.proxy_refused(result) and command_sandbox.stopped_by_sandbox(result)


def test_a_destination_refused_outright_is_named_even_when_the_command_printed_nothing():
    """`curl -s http://...` to a name behind fake-IP DNS exits 0 with the proxy's 403 and prints nothing."""
    denied = (("plain.example", "fake_ip"), ("10.0.0.1", "local"))
    result = _explain({"ok": True, "exit_code": 0, "sandbox": "workspace"}, net_denied=denied)
    assert result["ok"] is True
    note = result["network_note"]
    assert "plain.example was refused by Arslan's sandbox proxy" in note and "use https://" in note
    assert "10.0.0.1 was refused" in note and "local network" in note
    assert "network_note" not in _explain({"ok": True, "exit_code": 0, "sandbox": "workspace"})


def test_when_the_output_shows_the_refusal_the_stop_note_names_the_host_too():
    result = _explain({"ok": False, "exit_code": 1, "sandbox": "workspace",
                       "stderr": f"HTTP Error 403: {sandbox_proxy.DENIED[1]}\n"}, net_denied=(("10.0.0.1", "local"),))
    assert result["sandbox_denied"] is True and "Arslan's proxy" in result["note"]
    assert result["note"].endswith("10.0.0.1 was refused by Arslan's sandbox proxy: " + net_policy.DENIED_WHY["local"]
                                   + ".")
    assert "network_note" not in result


def test_a_runs_record_keeps_each_once_and_a_bound():
    run = net_policy.Run("t" * 32, None, None, "", lambda: False, False, judged=False)
    for _ in range(3):
        net_policy.note_denied(run, "Plain.Example.", "fake_ip")
    for n in range(100):
        net_policy.note_denied(run, f"10.0.0.{n}", "local")
    assert run.denied[0] == ("plain.example", "fake_ip") and len(run.denied) == net_policy._REFUSED_KEPT
    net_policy.note_denied(None, "x.example", "local")             # no run: nothing to record


async def _ask(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(proxy_token.authed(request))
    await writer.drain()
    data = await asyncio.wait_for(reader.read(65536), 5)
    writer.close()
    return data


async def test_the_real_proxy_records_what_it_refuses_outright_for_the_runs_note(monkeypatch):
    from server.registry.net_pin import _FakeIpOnlyHttps
    net_policy._reset_for_tests()
    proxy_token.register(monkeypatch)
    monkeypatch.setattr(sandbox_proxy, "own_addresses", frozenset)
    monkeypatch.setattr(sandbox_proxy.browser_proxy.net_pin, "getproxies", lambda: {})

    async def nothing_trusted():
        return []
    monkeypatch.setattr(sandbox_proxy, "_trusted", nothing_trusted)
    real = sandbox_proxy._resolve_pinned

    def resolve(url, **kw):
        if "plain.example" in url:
            raise _FakeIpOnlyHttps("plain.example: behind fake-IP DNS only https:// on port 443 is fetched")
        return real(url, **kw)
    monkeypatch.setattr(sandbox_proxy, "_resolve_pinned", resolve)
    proxy = sandbox_proxy.LocalProxy()
    await proxy.start()
    try:
        for line in (b"GET http://plain.example/ HTTP/1.1\r\nHost: plain.example\r\n\r\n",
                     b"CONNECT 10.0.0.1:443 HTTP/1.1\r\nHost: x\r\n\r\n"):
            assert b" 403 " in await _ask(proxy.port, line)
        assert net_policy._runs[proxy_token.TOKEN].denied == [("plain.example", "fake_ip"), ("10.0.0.1", "local")]
    finally:
        await proxy.close()
        net_policy._reset_for_tests()


# ── F: what the tool says a command may write ────────────────────────────────

def test_the_tool_description_names_what_a_command_may_write():
    from dataclasses import fields

    from server.registry.tool import Offer
    [tool] = [t for t in terminal_tool.TERMINAL if t.name == "run_command"]
    offer = Offer(**{**{f.name: False for f in fields(Offer)}, "skills": ""})
    text = tool.description(offer) if callable(tool.description) else tool.description
    assert "write only inside the working folder, $TMPDIR, /tmp, /var/tmp and its cache," in text
    schema = tool.schema.get("parameters", tool.schema)
    outside = schema["properties"]["outside_sandbox"]["description"]
    assert "This call only; may ask the user." in outside and "The user is asked." not in outside
