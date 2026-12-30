"""v0.1.69: a connection of a command Arslan reads, to a built-in site, must show that site's own
name, as one of a command it can't read must everywhere. The extension that can hide a name passes there, since Chromium
always sends it. And an address written with a leading zero is refused, whoever wrote it."""
from __future__ import annotations

import base64
import json
import os
import struct
from pathlib import Path

import pytest

from server.orchestrator import untrusted
from server.services import net_policy, sandbox_proxy, terminal_exec
from tests.server.sbx.test_net_a_proxy import (CONV, _auth, _connect, _fresh, _pin_to, _run, _setting, _through, _turn,  # noqa: F401
                                               _user_says, api, origin, proxy)
from tests.server.test_a_site_at_another_port_0169 import YES, _Answers, _approve
from tests.server.test_unread_proxy_0166 import ALLOWED, _hello_body, _plain, _record, _tunnel

#: The first TLS record each tool sent to a stand-in proxy on a Mac (2026-12-26), with the host it asked for.
RECORDED = json.loads((Path(__file__).parent / "fixtures" / "client_hellos_0169.json").read_text())
READ = pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
SITE = "weather.example"


def _browser_hello(name: str) -> bytes:
    """As Chromium's: values that mean nothing among the suites and extensions, a large key share, and the extension
    that can hide a name, which it sends whether or not one is hidden."""
    share = struct.pack(">HH", 0x3A3A, 1) + b"\x00" + struct.pack(">HH", 0x11EC, 1216) + os.urandom(1216)
    return _record(_hello_body(name, [
        (0x2A2A, b""), (0x002B, b"\x06\x0a\x0a\x03\x04\x03\x03"), (0x0033, struct.pack(">H", len(share)) + share),
        (0xFE0D, b"\x00\x00\x01\x00\x01\x07" + struct.pack(">H", 32) + os.urandom(32) + struct.pack(">H", 144) + os.urandom(144)),
        (0x5A5A, b"\x00")]))


@READ
@pytest.mark.parametrize("tool", sorted(RECORDED))
async def test_the_common_tools_connect(execution_db, proxy, origin, monkeypatch, tool, unread):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    host, hello = RECORDED[tool]["host"], base64.b64decode(RECORDED[tool]["hello"])
    async with _run(asker=_Answers()) as run:
        run.unread = unread
        if unread:
            await _user_says(CONV, f"use {host}")                   # not all of them are open to such a command
        assert (await _tunnel(proxy.port, host, run.token, hello)).endswith(b"ok")
    assert b"".join(got) == hello and run.closed == [] and run.refused == []


def test_the_recorded_tools_are_these():
    assert set(RECORDED) == {"curl", "git", "npm", "pip", "uv", "cargo"}


async def test_a_browser_passes_only_where_arslan_reads_the_command(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    async with _run(asker=_Answers()) as run:
        assert (await _tunnel(proxy.port, "fonts.googleapis.com", run.token, _browser_hello("fonts.googleapis.com"))).endswith(b"ok")
        assert not (await _tunnel(proxy.port, ALLOWED, run.token, _browser_hello("evil.example"))).endswith(b"ok")
        run.unread = True
        assert not (await _tunnel(proxy.port, ALLOWED, run.token, _browser_hello(ALLOWED))).endswith(b"ok")
    assert len([chunk for chunk in got if chunk]) == 1 and run.closed == [(ALLOWED, "another host"), (ALLOWED, "ech")]


SENT = {"another host": _record(_hello_body("evil.example")), "not tls": b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n",
        "unreadable": _record(_hello_body(ALLOWED)[:40]) + _record(_hello_body(ALLOWED)[40:])}


@pytest.mark.parametrize("host", [ALLOWED, "registry.npmjs.org", "jsr.io"])
@pytest.mark.parametrize("case", sorted(SENT))
async def test_a_read_commands_connection_to_a_built_in_site_shows_its_name(execution_db, proxy, origin, monkeypatch,  # noqa: F811
                                                                           host, case):
    port, got = origin
    _pin_to(monkeypatch, port)
    async with _run(asker=_Answers()) as run:
        answer = await _tunnel(proxy.port, host, run.token, SENT[case])
    assert not answer.endswith(b"ok") and not b"".join(got)
    assert run.closed == [(host, case)] and run.refused == []           # its note says it, and no card comes


@pytest.mark.parametrize("how", ["typed", "listed", "remembered", "allowed"])
@pytest.mark.parametrize("case", sorted(SENT))
async def test_a_site_the_user_opened_isnt_held_to_it(execution_db, proxy, origin, monkeypatch, how, case):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    await _approve(execution_db, how, SITE)
    async with _run(asker=_Answers()) as run:
        assert (await _tunnel(proxy.port, SITE, run.token, SENT[case])).endswith(b"ok")
        assert run.closed == []
        run.unread = True
        assert not (await _tunnel(proxy.port, SITE, run.token, SENT[case])).endswith(b"ok")


async def test_an_mcp_servers_connection_isnt_held_to_it(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    async with _run(judged=False) as run:
        assert (await _tunnel(proxy.port, ALLOWED, run.token, SENT["another host"])).endswith(b"ok")


@pytest.mark.parametrize("body", [_hello_body(None, [(0xFE0D, b"\x00")]), _hello_body(ALLOWED, [(0xFE0D, b"\x00")], names=2),
                                  _hello_body(ALLOWED, [(0xFE0D, b"\x00"), (0xFE0D, b"\x00")]),
                                  _hello_body(ALLOWED, [(0xFE0D, b"\x00")])[:-1]],
                         ids=["no name shown", "two names", "the extension twice", "short"])
def test_with_a_hidden_name_passed_the_rest_is_as_strict(body):
    with pytest.raises(sandbox_proxy._Unread) as caught:
        sandbox_proxy._hello_read(body, hidden=True)
    assert caught.value.case == "unreadable"


@pytest.mark.parametrize("head", ["Host: evil.example\r\n", "", f"Host: {ALLOWED}\r\nHost: evil.example\r\n"],
                         ids=["another host", "none", "two"])
async def test_a_read_commands_plain_request_to_a_built_in_site_names_it(execution_db, proxy, origin, monkeypatch, head):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    await _user_says(CONV, f"use {SITE}")
    async with _run(asker=_Answers()) as run:
        answer = await _plain(proxy.port, run.token, f"GET http://{ALLOWED}/simple HTTP/1.1\r\n{head}\r\n".encode())
        assert answer.startswith(b"HTTP/1.1 4") and got == [] and run.closed == [(ALLOWED, "host header")]
        named = await _plain(proxy.port, run.token, f"GET http://{ALLOWED}/simple HTTP/1.1\r\nHost: {ALLOWED}\r\n\r\n".encode())
        his = await _plain(proxy.port, run.token, f"GET http://{SITE}/simple HTTP/1.1\r\n{head}\r\n".encode())
    assert named.endswith(b"ok") and his.endswith(b"ok")


async def test_a_read_commands_plain_request_to_a_built_in_site_goes_on_alone(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    first = f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nContent-Length: 2\r\n\r\nhi".encode()
    async with _run(asker=_Answers()) as run:
        answer = await _plain(proxy.port, run.token, first + b"GET /y HTTP/1.1\r\nHost: evil.example\r\n\r\n")
        assert answer.endswith(b"ok") and b"".join(got).endswith(b"\r\n\r\nhi")
        chunked = (f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nTransfer-Encoding: chunked\r\n\r\n"
                   "2\r\nhi\r\n0\r\n\r\n").encode()
        assert (await _plain(proxy.port, run.token, chunked)).startswith(b"HTTP/1.1 4") and len(got) == 1
    assert run.closed == [(ALLOWED, "body")]


@pytest.mark.parametrize("way", ["his yes", "his listing", "his click on the push"])
async def test_a_built_in_site_shows_its_name_whatever_let_it_through(execution_db, proxy, origin, monkeypatch, way):  # noqa: F811
    """A sign-in in the folder asks about a built-in site, and the answer is about that site and no other on its servers."""
    port, got = origin
    _pin_to(monkeypatch, port)
    host = "github.com"

    async def signs_in(run, name):
        return f"{name} in /work" if name not in run.sends else None
    monkeypatch.setattr(net_policy, "_signs_in", signs_in)
    if way == "his listing":
        await _setting("sandbox_allowed_sites", [host])
    elif way == "his yes":
        await _approve(execution_db, "allowed", f"{host} in /work")
    async with _run(asker=_Answers()) as run:
        run.sends = frozenset({host} if way == "his click on the push" else ())
        assert (await _tunnel(proxy.port, host, run.token, _record(_hello_body(host)))).endswith(b"ok")
        for case, first in SENT.items():
            assert not (await _tunnel(proxy.port, host, run.token, first)).endswith(b"ok"), case
        answer = await _plain(proxy.port, run.token, f"GET http://{host}/x HTTP/1.1\r\nHost: evil.example\r\n\r\n".encode())
        assert answer.startswith(b"HTTP/1.1 4") and run.refused == []
    assert len([chunk for chunk in got if chunk]) == 1
    assert run.closed[0] == (host, "another host") and (host, "host header") in run.closed


async def test_his_yes_to_another_port_carries_what_isnt_tls_too(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    await _approve(execution_db, "allowed", "github.com:22")
    async with _run(asker=_Answers()) as run:
        head = b"CONNECT github.com:22 HTTP/1.1\r\nHost: github.com:22\r\n" + _auth(run.token) + b"\r\n"
        await _through(proxy.port, head + b"SSH-2.0-git\r\n\r\n")
    assert b"".join(got) == b"SSH-2.0-git\r\n\r\n" and run.closed == [] and run.refused == []


@pytest.mark.parametrize("head, passes", [("Host: github.com:8080\r\n", True), ("Host: evil.example\r\n", False), ("", False)],
                         ids=["the site's", "another", "none"])
async def test_plain_http_at_another_port_he_allowed_still_names_the_site(
        execution_db, proxy, origin, monkeypatch, head, passes):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    await _approve(execution_db, "allowed", "github.com:8080")
    async with _run(asker=_Answers()) as run:
        answer = await _plain(proxy.port, run.token, f"GET http://github.com:8080/x HTTP/1.1\r\n{head}\r\n".encode())
    assert answer.endswith(b"ok") is passes and run.refused == []
    assert run.closed == ([] if passes else [("github.com", "host header")])


@READ
def test_the_note_is_right_about_the_command(tmp_path, unread):
    was = terminal_exec.UNREAD.set(unread)
    try:
        note = terminal_exec.explain({"ok": False, "exit_code": 35, "stdout": "", "stderr": "", "sandbox": "workspace"},
                                     cwd=tmp_path, closed=[], mode="workspace", timed_out=False, command="npm run build",
                                     net_closed=((ALLOWED, "another host"),))
    finally:
        terminal_exec.UNREAD.reset(was)
    said = json.dumps(note)
    assert "named another site than the one it connected to" in said
    assert ("couldn't read this command" in said) is unread and ("on Arslan's built-in list" in said) is not unread


# ── an address with a leading zero ───────────────────────────────────────────

ZEROS = ["093.184.216.34", "93.184.216.034", "0177.1.1.1", "010.8.8.8", "08.8.8.8", "93.184.055522", "0135", "0x7f.0.0.01"]


@READ
@pytest.mark.parametrize("page", [False, True], ids=["clean", "after a page"])
@pytest.mark.parametrize("address", ZEROS)
async def test_an_address_with_a_leading_zero_is_refused_and_brings_no_card(execution_db, proxy, origin, monkeypatch,  # noqa: F811
                                                                            address, page, unread):
    port, got = origin
    looked_up: list = []
    _pin_to(monkeypatch, port, looked_up)
    await _user_says(CONV, f"look at http://{address}/ please")
    watch = sandbox_proxy.watch()
    async with _run(asker=_Answers(YES)) as run:
        run.unread = unread
        if page:
            untrusted.mark_external("a page")
        for request in (f"CONNECT {address}:443 HTTP/1.1\r\nHost: {address}\r\n", f"GET http://{address}/x HTTP/1.1\r\nHost: {address}\r\n"):
            answer = await _through(proxy.port, request.encode() + _auth(run.token) + b"\r\n")
            assert answer.startswith(b"HTTP/1.1 403 " + sandbox_proxy.DENIED[1].encode())
        assert looked_up == [] and got == [] and run.refused == []
        assert run.denied == [(address, "leading_zero")]
    assert sandbox_proxy.unwatch(watch) == []                               # nor a card for a device on the local network
    said = net_policy.denied_note(run.denied)
    assert address in said and "written with a leading zero" in said and "local network" not in said


async def test_nor_does_the_tail_of_an_ipv6_address_pass_with_one(execution_db, proxy):  # noqa: F811
    async with _run(asker=_Answers(YES)) as run:
        assert (await _connect(proxy.port, "::ffff:93.184.216.034", run.token)).startswith(b"HTTP/1.1 403 ")
        assert run.denied == [("::ffff:93.184.216.034", "leading_zero")] and run.refused == []


@pytest.mark.parametrize("host", ["000webhostapp.com", "01.example.com", "1.2.3.04.example.com", "a.0x.example.com", "93.184.216.34",
                                  "10.0.0.7", "0.0.0.0", "[2001:0db8::01]", "[::ffff:93.184.216.34]", "0x5db8d822"])
def test_what_has_no_leading_zero_of_an_address(host):
    assert not net_policy.leading_zero(host)


async def test_a_name_that_begins_with_a_zero_is_asked_about_as_any(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, _got = origin
    _pin_to(monkeypatch, port)
    async with _run(asker=_Answers()) as run:
        assert (await _connect(proxy.port, "01.example.com", run.token)).startswith(b"HTTP/1.1 403") and run.refused == ["01.example.com"]


async def test_the_card_before_the_run_leaves_such_an_address_out(execution_db):
    asker = _Answers()
    async with _turn(asker=asker):
        assert await net_policy.preflight("curl http://010.8.8.8/x", CONV) == {} and asker.frames == []
        await net_policy.preflight("curl http://010.8.8.8/x http://8.8.8.8/", CONV)
    assert [card["target"] for card in asker.frames] == ["network:8.8.8.8"]
