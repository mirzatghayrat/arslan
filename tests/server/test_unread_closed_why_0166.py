"""#1104 audit follow-up: when the proxy closes an unread command's connection to a site it allowed, the command's note
says which case happened (`net_policy.UNREAD_CLOSED`), so the model doesn't retry blindly.

The cases: the TLS hello hid the name (ECH or ESNI: Chromium sends ECH by default), it wasn't one whole ClientHello in
the first record (split, malformed), it named another site, the tunnel carried no TLS at all; for plain HTTP, the
Host header and an unframeable body. A connection that passes, and a read command's, note nothing.
"""
from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

import pytest

from server.services import net_policy, sandbox_proxy, terminal_exec
from tests.server.sbx.test_net_a_proxy import CONV, _pin_to, _user_says, origin, proxy  # noqa: F401 — fixtures
from tests.server.test_unread_proxy_0166 import ALLOWED, _hello_body, _plain, _record, _tunnel, _unread_run


# ── the parse names its case ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", [0xFE0D, 0xFFCE], ids=["ech", "esni"])
def test_a_hidden_name_is_the_ech_case(kind):
    with pytest.raises(sandbox_proxy._Unread) as caught:
        sandbox_proxy._hello_read(_hello_body(ALLOWED, [(kind, b"\x00" * 8)]))
    assert caught.value.case == "ech"


@pytest.mark.parametrize("body", [_hello_body(ALLOWED)[:-1], _hello_body(None), _hello_body(ALLOWED, names=2),
                                  b"\x02" + _hello_body(ALLOWED)[1:], _hello_body("bad_name.example")],
                         ids=["short", "no name", "two names", "not a ClientHello", "a name with an underscore"])
def test_anything_else_it_cant_read_is_the_unreadable_case(body):
    with pytest.raises(sandbox_proxy._Unread) as caught:
        sandbox_proxy._hello_read(body)
    assert caught.value.case == "unreadable"
    assert sandbox_proxy._hello_name(body) is None


# ── through a running proxy ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sent,case", [
    ("ech", "ech"), ("split across two records", "unreadable"), ("another host", "another host"),
    ("plain text", "not tls")])
async def test_a_closed_tunnel_is_kept_with_its_case(execution_db, proxy, origin, monkeypatch, sent, case):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    body = _hello_body("evil.example" if sent == "another host" else ALLOWED,
                       [(0xFE0D, b"\x00" * 8)] if sent == "ech" else [])
    first = (_record(body[:40]) + _record(body[40:]) if sent == "split across two records" else
             b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n" if sent == "plain text" else _record(body))
    async with _unread_run() as run:
        await _tunnel(proxy.port, ALLOWED, run.token, first)
    assert run.closed == [(ALLOWED, case)] and run.refused == [] and all(not chunk for chunk in got)


@pytest.mark.parametrize("request_,case", [
    (f"GET http://{ALLOWED}/simple HTTP/1.1\r\nHost: evil.example\r\n\r\n", "host header"),
    (f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhi\r\n0\r\n\r\n",
     "body")], ids=["host header", "chunked body"])
async def test_a_refused_plain_request_is_kept_with_its_case(execution_db, proxy, origin, monkeypatch,  # noqa: F811
                                                             request_, case):
    port, got = origin
    _pin_to(monkeypatch, port)
    async with _unread_run() as run:
        answer = await _plain(proxy.port, run.token, request_.encode())
    assert answer.startswith(b"HTTP/1.1 4") and run.closed == [(ALLOWED, case)] and got == []


@pytest.mark.parametrize("unread", [True, False], ids=["unread, a whole hello", "read, anything"])
async def test_a_passing_connection_keeps_nothing(execution_db, proxy, origin, monkeypatch, unread):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    await _user_says(CONV, "use https://typed.example/")
    async with _unread_run(unread=unread) as run:
        answer = await _tunnel(proxy.port, ALLOWED if unread else "typed.example", run.token,
                               _record(_hello_body(ALLOWED)) if unread else b"plain text, not TLS")
    assert answer.endswith(b"ok") and run.closed == []


# ── what the model reads ─────────────────────────────────────────────────────────────────────────────────────────────

def test_each_case_is_kept_once_and_named_in_the_note():
    run = net_policy.Run("t", None, None, "", lambda: False, True, True, unread=True)
    for _ in range(2):
        net_policy.note_closed(run, "PyPI.org", "ech")
    net_policy.note_closed(run, ALLOWED, "not tls")
    assert run.closed == [(ALLOWED, "ech"), (ALLOWED, "not tls")]
    note = net_policy.closed_note(run.closed)
    assert note.count(f"The connection to {ALLOWED} was closed") == 2
    assert "EncryptedClientHello" in note and "something other than TLS" in note
    assert net_policy.closed_note([]) == ""
    assert set(net_policy.UNREAD_CLOSED) == {"ech", "unreadable", "another host", "not tls", "host header", "body"}


def test_the_note_carries_the_case_and_no_card(monkeypatch):
    """No site was refused, so nothing goes to the tool loop's card (`net_refused`); a refused one keeps its card."""
    token = terminal_exec.UNREAD.set(True)
    try:
        closed = terminal_exec.explain({"ok": False, "stdout": "", "stderr": "curl: (35) SSL connect error"},
                                       cwd=Path("/"), closed=[], mode="workspace", timed_out=False, command="x",
                                       net_closed=((ALLOWED, "ech"),))
        both = terminal_exec.explain({"ok": False, "stdout": "", "stderr": ""}, cwd=Path("/"), closed=[],
                                     mode="workspace", timed_out=False, command="x", net_refused=("evil.example",),
                                     net_closed=((ALLOWED, "another host"),))
    finally:
        terminal_exec.UNREAD.reset(token)
    assert "net_refused" not in closed and net_policy.UNREAD_CLOSED["ech"] in closed["network_note"]
    assert both["net_refused"] == ["evil.example"]
    assert both["network_note"].index("evil.example was refused") < both["network_note"].index(
        net_policy.UNREAD_CLOSED["another host"])


# ── #1118 review: the surviving mutants and the cases' map ───────────────────────────────────────────────────────────

def test_the_closed_cases_kept_stop_at_the_cap():
    """M8: as `refused`, at most `_REFUSED_KEPT` (host, case) pairs a run."""
    run = net_policy.Run("t", None, None, "", lambda: False, True, True, unread=True)
    for n in range(net_policy._REFUSED_KEPT + 3):
        net_policy.note_closed(run, f"site{n}.example", "ech")
    assert len(run.closed) == net_policy._REFUSED_KEPT
    assert run.closed[-1] == (f"site{net_policy._REFUSED_KEPT - 1}.example", "ech")


def _case_literals() -> set[str]:
    """Every string literal the proxy hands `_Unread(...)` or `note_closed(..., case)`."""
    import ast
    import inspect
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(sandbox_proxy))):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
        args = node.args[:1] if name == "_Unread" else node.args[2:3] if name == "note_closed" else []
        found |= {a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return found


def test_every_case_the_proxy_names_has_its_sentence():
    """A new case without a sentence would still read as closed (`UNREAD_CLOSED_OTHER`), but must not get that far."""
    literals = _case_literals()
    assert literals == set(net_policy.UNREAD_CLOSED)
    note = net_policy.closed_note([(ALLOWED, "zz-new-case")])
    assert net_policy.UNREAD_CLOSED_OTHER in note and f"The connection to {ALLOWED} was closed" in note


async def _body_cut_short(proxy_port: int, token: str) -> bytes:
    """A plain POST that promises 10 bytes, sends 3 and closes its side."""
    from tests.server.test_unread_proxy_0166 import _auth
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    writer.write(f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nContent-Length: 10\r\n".encode()
                 + _auth(token) + b"\r\nabc")
    await writer.drain()
    writer.write_eof()
    answer = b""
    with contextlib.suppress(asyncio.TimeoutError, ConnectionError):
        answer = await asyncio.wait_for(reader.read(65536), 5)
    writer.close()
    return answer


@pytest.mark.parametrize("how", ["short read", "time limit"])
async def test_a_body_that_never_arrives_is_not_the_body_case(execution_db, proxy, origin, monkeypatch, how):  # noqa: F811
    """M16: only a body the proxy refused to frame is "body"; a client that stops sending, or the time limit, isn't."""
    port, got = origin
    _pin_to(monkeypatch, port)
    if how == "time limit":
        async def late(_reader, _headers):
            raise TimeoutError
        monkeypatch.setattr(sandbox_proxy, "_one_body", late)
    async with _unread_run() as run:
        await _body_cut_short(proxy.port, run.token)
    assert run.closed == [] and got == []


async def test_a_run_command_result_carries_the_closed_note(execution_db, monkeypatch, tmp_path):
    """M15: the run's closed cases reach `run`'s own result (`net_closed=` from `_execute`), with no card."""
    from server.services import command_sandbox
    monkeypatch.setattr(command_sandbox, "available", lambda: True)

    async def port():
        return 9
    monkeypatch.setattr(sandbox_proxy, "port", port)

    async def in_thread(fn, *a, **kw):
        return ["/usr/bin/env"]                # no sandbox-exec here: the run itself is what's tested
    monkeypatch.setattr(command_sandbox, "in_thread", in_thread)
    real_start = net_policy.start_run

    async def start_run(command="", **kw):
        run = await real_start(command, **kw)
        net_policy.note_closed(run, ALLOWED, "ech")
        return run
    monkeypatch.setattr(net_policy, "start_run", start_run)
    marked = terminal_exec.UNREAD.set(True)
    try:
        with contextlib.ExitStack() as until_over:
            result = await terminal_exec._run("exit 35", until_over=until_over, cwd=tmp_path, timeout_s=5, offline=False,
                                              sandbox=True, closed=[], readable=[], copies=[], unwrapped=False,
                                              tmp=tmp_path, temp_key=0)
    finally:
        terminal_exec.UNREAD.reset(marked)
    assert net_policy.UNREAD_CLOSED["ech"] in result.get("network_note", "") and "net_refused" not in result
