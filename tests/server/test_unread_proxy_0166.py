"""#1104 round 3 (P3 after two max rounds): what an unread command's connection names, at a running LocalProxy.

For a command Arslan can't read, the proxy relays a TLS tunnel only after reading the client's whole ClientHello in its
first record, every length exact, naming exactly the host the CONNECT asked for, with no ECH or ESNI; anything else
closes the tunnel. A plain-HTTP request needs one Host equal to the URL's host, and only that one request goes on. A
read command's connections are unchanged, but to a site that is open without a question (since v0.1.69).
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import struct

import pytest

from server.services import net_policy, sandbox_proxy
from tests.server.sbx.test_net_a_proxy import CONV, _auth, _pin_to, _turn, _user_says, origin, proxy  # noqa: F401 — fixtures

ALLOWED = "pypi.org"                                        # a package host: `allow` for every run


def _hello_body(name: str | None, extra: list[tuple[int, bytes]] = (), *, names: int = 1) -> bytes:
    """A ClientHello handshake message: TLS 1.2 version, a random, an empty session id, two suites, null compression,
    a server_name extension with `names` entries (none when `name` is None), then `extra` extensions."""
    exts = b""
    if name is not None:
        entry = b"\x00" + struct.pack(">H", len(name)) + name.encode()
        listed = entry * names
        exts += struct.pack(">HH", 0, len(listed) + 2) + struct.pack(">H", len(listed)) + listed
    for kind, data in extra:
        exts += struct.pack(">HH", kind, len(data)) + data
    hello = (b"\x03\x03" + os.urandom(32) + b"\x00" + struct.pack(">H", 4) + b"\x13\x01\x13\x02" + b"\x01\x00"
             + struct.pack(">H", len(exts)) + exts)
    return b"\x01" + len(hello).to_bytes(3, "big") + hello


def _record(body: bytes) -> bytes:
    return b"\x16\x03\x01" + struct.pack(">H", len(body)) + body


@contextlib.asynccontextmanager
async def _unread_run(*, unread: bool = True):
    async with _turn():
        run = await net_policy.start_run("zz-unread", judged=True, unread=unread)
        net_policy.bind(run, os.getpid())
        try:
            yield run
        finally:
            net_policy.end_run(run)


async def _tunnel(proxy_port: int, host: str, token: str, first: bytes) -> bytes:
    """CONNECT `host`, then send `first` (the client's TLS bytes); what comes back, the 200 included."""
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    writer.write(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n".encode() + _auth(token) + b"\r\n")
    await writer.drain()
    got = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
    writer.write(first)
    await writer.drain()
    with contextlib.suppress(asyncio.TimeoutError, ConnectionError):
        got += await asyncio.wait_for(reader.read(65536), 5)
    writer.close()
    return got


# ── the parse ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_whole_hello_names_its_one_host():
    assert sandbox_proxy._hello_name(_hello_body(ALLOWED)) == ALLOWED


@pytest.mark.parametrize("change", [
    "no name", "two names", "ech", "esni", "a trailing byte", "one byte short", "a longer handshake length",
    "a server_name list length off by one", "a second server_name extension", "an extension past the counted ones",
    "not a ClientHello"])
def test_anything_not_read_whole_names_nothing(change):
    body = _hello_body(ALLOWED)
    if change == "no name":
        body = _hello_body(None)
    elif change == "two names":
        body = _hello_body(ALLOWED, names=2)
    elif change == "ech":
        body = _hello_body(ALLOWED, [(0xFE0D, b"\x00" * 8)])
    elif change == "esni":
        body = _hello_body(ALLOWED, [(0xFFCE, b"\x00" * 8)])
    elif change == "a trailing byte":
        body += b"\x00"
    elif change == "one byte short":
        body = body[:-1]
    elif change == "a longer handshake length":
        body = body[:1] + (len(body) - 3).to_bytes(3, "big") + body[4:]
    elif change == "a server_name list length off by one":
        at = body.index(b"\x00\x00", 4 + 2 + 32 + 1 + 2 + 4 + 2 + 2)          # the server_name extension
        listed = struct.unpack(">H", body[at + 4:at + 6])[0]
        body = body[:at + 4] + struct.pack(">H", listed + 1) + body[at + 6:]
    elif change == "a second server_name extension":
        name = b"\x00" + struct.pack(">H", 8) + b"evil.zzz"
        body = _hello_body(ALLOWED, [(0, struct.pack(">H", len(name)) + name)])
    elif change == "an extension past the counted ones":
        extra = struct.pack(">HH", 0x0010, 0)                 # inside the handshake length, outside the extensions'
        body = body + extra
        body = body[:1] + (len(body) - 4).to_bytes(3, "big") + body[4:]
    else:
        body = b"\x02" + body[1:]
    assert sandbox_proxy._hello_name(body) is None


# ── through a running proxy ──────────────────────────────────────────────────────────────────────────────────────────

async def test_an_unread_runs_tunnel_passes_its_whole_hello_for_the_host_it_asked(execution_db, proxy, origin,  # noqa: F811
                                                                                  monkeypatch):
    port, got = origin
    _pin_to(monkeypatch, port)
    hello = _record(_hello_body(ALLOWED))
    async with _unread_run() as run:
        answer = await _tunnel(proxy.port, ALLOWED, run.token, hello)
    assert answer.startswith(b"HTTP/1.1 200 Connection Established") and answer.endswith(b"ok")
    assert got and got[0].startswith(hello)


@pytest.mark.parametrize("sent", ["split across two records", "another host", "ech", "plain text"])
async def test_an_unread_runs_tunnel_closes_on_anything_else(execution_db, proxy, origin, monkeypatch, sent):  # noqa: F811
    """The SNI bypass by splitting the ClientHello (the proxy would read pypi.org, the server pypi.org.evil...), a name
    for another host, an encrypted ClientHello, and no TLS at all: closed, nothing relayed."""
    port, got = origin
    _pin_to(monkeypatch, port)
    body = _hello_body(f"{ALLOWED}.attacker.example" if sent == "split across two records" else
                       "evil.example" if sent == "another host" else ALLOWED,
                       [(0xFE0D, b"\x00" * 8)] if sent == "ech" else [])
    first = (_record(body[:40]) + _record(body[40:]) if sent == "split across two records" else
             b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n" if sent == "plain text" else _record(body))
    async with _unread_run() as run:
        answer = await _tunnel(proxy.port, ALLOWED, run.token, first)
    assert not answer.endswith(b"ok") and all(not chunk for chunk in got), (answer, got)


async def test_a_read_commands_tunnel_is_unchanged(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    """To a site the user named. One to a built-in site shows its name (test_a_name_inside_the_connection_0169)."""
    port, got = origin
    _pin_to(monkeypatch, port)
    await _user_says(CONV, "use https://typed.example/")
    async with _unread_run(unread=False) as run:
        answer = await _tunnel(proxy.port, "typed.example", run.token, b"anything at all")
    assert answer.endswith(b"ok")


async def _plain(proxy_port: int, token: str, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    writer.write(request.replace(b"\r\n\r\n", b"\r\n" + _auth(token) + b"\r\n", 1))
    await writer.drain()
    data = await asyncio.wait_for(reader.read(65536), 5)
    writer.close()
    return data


@pytest.mark.parametrize("host", ["Host: evil.example\r\n", "", "Host: pypi.org\r\nHost: evil.example\r\n"],
                         ids=["another host", "none", "two"])
async def test_an_unread_runs_plain_request_needs_its_one_host(execution_db, proxy, origin, monkeypatch, host):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    async with _unread_run() as run:
        answer = await _plain(proxy.port, run.token, f"GET http://{ALLOWED}/simple HTTP/1.1\r\n{host}\r\n".encode())
    assert answer.startswith(b"HTTP/1.1 4") and got == []


async def test_an_unread_runs_plain_request_goes_on_alone(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    """Pipelining: a second request after the first is never forwarded, whatever the upstream does."""
    port, got = origin
    _pin_to(monkeypatch, port)
    first = f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nContent-Length: 2\r\n\r\nhi".encode()
    second = b"GET http://evil.example/y HTTP/1.1\r\nHost: evil.example\r\n\r\n"
    async with _unread_run() as run:
        answer = await _plain(proxy.port, run.token, first + second)
    assert answer.endswith(b"ok") and b"evil.example" not in b"".join(got) and b"\r\n\r\nhi" in b"".join(got)


async def test_an_unread_runs_chunked_body_is_refused(execution_db, proxy, origin, monkeypatch):  # noqa: F811
    port, got = origin
    _pin_to(monkeypatch, port)
    request = (f"POST http://{ALLOWED}/x HTTP/1.1\r\nHost: {ALLOWED}\r\nTransfer-Encoding: chunked\r\n\r\n"
               "2\r\nhi\r\n0\r\n\r\n").encode()
    async with _unread_run() as run:
        answer = await _plain(proxy.port, run.token, request)
    assert answer.startswith(b"HTTP/1.1 4") and got == []
