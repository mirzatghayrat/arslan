"""E16 (v0.1.66, the user's decision of 2026-12-04): a tunnel that goes to the system proxy by name isn't judged by
this Mac's own DNS answers.

On a Mac whose resolver answers polluted records (Tailscale MagicDNS first: a rotating public A for www.youtube.com
plus the reserved AAAA `2001::1`), the sandbox proxy refused the name as "local or non-public" before handing it to
the system proxy, which resolves the name itself and never uses that answer. A CONNECT to :443 with a system proxy
now judges only what is the sandbox's to judge: a local name, a host that is no name, and an address literal. Every
other path (no system proxy, another port, plain http) still resolves once and judges every answer.
"""
import asyncio
import socket

import pytest

from server.registry import net_pin
from server.services import sandbox_proxy
from tests.server.sbx import proxy_token

#: What this Mac's polluted resolver answers. `www.youtube.com` is E16's own case: a public A and a reserved AAAA.
_POLLUTED = {
    "www.youtube.com": ["157.240.7.20", "2001::1"],
    "i.ytimg.com": ["2001::1"],
    "lan-answer.example": ["192.168.1.5"],
    "fake.example": ["198.18.0.92"],
}


@pytest.fixture(autouse=True)
def _a_running_command(monkeypatch):
    proxy_token.register(monkeypatch)


@pytest.fixture
def dns(monkeypatch) -> list[str]:
    """The polluted resolver. A literal resolves to itself (numeric, no DNS); a name not in the table can't be
    resolved locally at all. Returns every host passed to `getaddrinfo`, literals and the fake-IP canary included: a
    literal handed to it with a trailing dot is a name to macOS, a blocking DNS query with no timeout (review F1)."""
    real = socket.getaddrinfo
    asked: list[str] = []

    def lookup(host, port, family=0, type=0, proto=0, flags=0):
        asked.append(host)
        if net_pin._is_ip_literal(host):
            return real(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)
        if host not in _POLLUTED:
            raise socket.gaierror(socket.EAI_NONAME, "not known")
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                for a in _POLLUTED[host]]
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return asked


@pytest.fixture
async def upstream():
    """A stand-in for the system proxy: records each request head, answers 200 to a CONNECT."""
    heads: list[bytes] = []

    async def serve(reader, writer):
        try:
            heads.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await reader.read(65536)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    yield server.sockets[0].getsockname()[1], heads
    server.close()
    await server.wait_closed()


def _system_proxy(monkeypatch, port: int | None, bypass: tuple[str, ...] = ()) -> None:
    monkeypatch.setattr(sandbox_proxy.browser_proxy.net_pin, "getproxies",
                        lambda: {"https": f"http://127.0.0.1:{port}"} if port else {})
    monkeypatch.setattr(sandbox_proxy.browser_proxy.net_pin, "proxy_bypass", lambda host: host in bypass)

    async def trusted():
        return []
    monkeypatch.setattr(sandbox_proxy, "_trusted", trusted)


async def _ask(request_line: str) -> bytes:
    p = sandbox_proxy.LocalProxy()
    await p.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", p.port)
        writer.write(proxy_token.authed(f"{request_line}\r\nHost: x\r\n\r\n".encode()))
        await writer.drain()
        reply = await asyncio.wait_for(reader.read(65536), 5)
        writer.close()
        return reply
    finally:
        await p.close()


# ── with a system proxy, a tunnel to :443 by name ────────────────────────────

@pytest.mark.parametrize("name", ["www.youtube.com", "i.ytimg.com", "fake.example", "not-in-local-dns.example"])
async def test_a_public_name_reaches_the_system_proxy_whatever_this_macs_dns_answers(monkeypatch, dns, upstream,
                                                                                      name):
    """E16: a polluted answer (public A plus `2001::1`, only `2001::1`), a fake-IP one, or none at all. The system
    proxy resolves the name, so this Mac's answer isn't looked up, the fake-IP canary included."""
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    reply = await _ask(f"CONNECT {name}:443 HTTP/1.1")
    assert reply.startswith(b"HTTP/1.1 200"), reply
    assert heads == [f"CONNECT {name}:443 HTTP/1.1\r\nHost: {name}:443\r\n\r\n".encode()]
    assert dns == []


async def test_a_name_whose_answer_is_a_lan_address_goes_by_name_too(monkeypatch, dns, upstream):
    """The trade-off SECURITY.md names: the system proxy resolves it, so a LAN answer is no longer the sandbox's to
    catch on this path."""
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    assert (await _ask("CONNECT lan-answer.example:443 HTTP/1.1")).startswith(b"HTTP/1.1 200")
    assert heads and heads[0].startswith(b"CONNECT lan-answer.example:443 ")


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "nas.local", "printer.lan", "intranet", "router.home.arpa",
                                  "box.internal", "db.corp", "a.localhost"])
async def test_a_local_name_is_still_refused(monkeypatch, dns, upstream, host):
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    reply = await _ask(f"CONNECT {host}:443 HTTP/1.1")
    assert reply.startswith(b"HTTP/1.1 403 Forbidden by Arslan's sandbox: local or non-public"), reply
    assert heads == [] and dns == []


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.8", "192.168.1.1", "172.16.0.1", "169.254.169.254",
                                  "100.100.100.100", "0.0.0.0", "198.18.0.1", "[::1]", "[fe80::1]", "[2001::1]",
                                  "[::ffff:127.0.0.1]", "0x7f000001", "2130706433", "127.1", "0177.0.0.1",
                                  "127.0.0.1.", "192.168.1.1.", "10.0.0.8."])
async def test_a_private_or_reserved_literal_is_still_refused(monkeypatch, dns, upstream, host):
    """Judged as an address, with nothing looked up: not even the literal, which macOS reads as a name when it ends
    in a dot (review F1: a blocking lookup on the event loop)."""
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    reply = await _ask(f"CONNECT {host}:443 HTTP/1.1")
    assert reply.startswith(b"HTTP/1.1 403 Forbidden by Arslan's sandbox: local or non-public"), reply
    assert heads == [] and dns == []


@pytest.mark.parametrize("host", ["1.1.1.1.", "93.184.216.34."])
async def test_a_public_literal_with_a_trailing_dot_is_refused_for_its_spelling(monkeypatch, dns, upstream, host):
    """Review F2: it would go upstream as spelled, and a proxy that trims the dot reads the address while this Mac's
    resolver read a name. Only the plain spelling is the address both sides agree on. The address itself is public,
    so the answer says it is the spelling (N3), not a local or non-public destination: the command can retry with the
    plain form."""
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    watch = sandbox_proxy.watch()
    try:
        reply = await _ask(f"CONNECT {host}:443 HTTP/1.1")
    finally:
        noted = sandbox_proxy.unwatch(watch)
    assert reply.startswith(b"HTTP/1.1 400 " + sandbox_proxy.RESPELLED[1].encode()), reply
    assert b"local or non-public" not in reply
    assert heads == [] and dns == []
    assert noted == []          # #1153 review: not a refused destination, so no trusted-device card is offered


@pytest.mark.parametrize("host", ["93.184.216.34", "[2606:4700:4700::1111]"])
async def test_a_public_literal_still_goes_through_with_nothing_looked_up(monkeypatch, dns, upstream, host):
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    assert (await _ask(f"CONNECT {host}:443 HTTP/1.1")).startswith(b"HTTP/1.1 200")
    assert heads and heads[0].startswith(f"CONNECT {host}:443 ".encode())
    assert dns == []


@pytest.mark.parametrize("name", ["www.youtube.com", "lan-answer.example"])
async def test_a_name_on_the_bypass_list_is_judged_as_with_no_system_proxy(monkeypatch, dns, upstream, name):
    """The system proxy's exceptions send the name direct, to the address this Mac resolved, so every answer is
    judged."""
    port, heads = upstream
    _system_proxy(monkeypatch, port, bypass=(name,))
    reply = await _ask(f"CONNECT {name}:443 HTTP/1.1")
    assert reply.startswith(b"HTTP/1.1 403 Forbidden by Arslan's sandbox: local or non-public"), reply
    assert heads == [] and dns == [name]


@pytest.mark.parametrize("request_line", ["CONNECT www.youtube.com:8443 HTTP/1.1",
                                          "GET http://www.youtube.com/ HTTP/1.1",
                                          "GET http://www.youtube.com:443/ HTTP/1.1"])
async def test_other_ports_and_plain_http_through_the_system_proxy_are_still_judged(monkeypatch, dns, upstream,
                                                                                   request_line):
    """Those go to the one address Arslan checked, so the answers are still all judged."""
    port, heads = upstream
    _system_proxy(monkeypatch, port)
    reply = await _ask(request_line)
    assert reply.startswith(b"HTTP/1.1 403 Forbidden by Arslan's sandbox: local or non-public"), reply
    assert heads == [] and dns == ["www.youtube.com"]


# ── no system proxy: unchanged ───────────────────────────────────────────────

@pytest.mark.parametrize("name", ["www.youtube.com", "i.ytimg.com", "lan-answer.example"])
async def test_with_no_system_proxy_every_answer_is_still_judged(monkeypatch, dns, name):
    """A direct connection goes to the address this Mac resolved, so a non-public answer is still refused."""
    _system_proxy(monkeypatch, None)
    reply = await _ask(f"CONNECT {name}:443 HTTP/1.1")
    assert reply.startswith(b"HTTP/1.1 403 Forbidden by Arslan's sandbox: local or non-public"), reply
    assert dns == [name]


# ── net_pin's check on its own ───────────────────────────────────────────────

@pytest.mark.parametrize("url", ["https://www.youtube.com:443/", "https://WWW.YouTube.com./", "https://fake.example/"])
def test_the_by_name_check_looks_nothing_up_for_a_public_name(dns, url):
    net_pin._judge_proxied_name(url)
    assert dns == []


@pytest.mark.parametrize(("url", "refusal"), [
    ("https://a\x00.example.com/", net_pin._InvalidHost),
    ("https://nas.ｌａｎ/", net_pin._BlockedHost),           # fullwidth `lan`: a local name once normalised
    ("https://１２７.0.0.1/", net_pin._BlockedHost),         # fullwidth digits: 127.0.0.1
    ("https://127.0.0.1。/", net_pin._BlockedHost),                  # an ideographic full stop
    ("https://localhost/", net_pin._BlockedHost),
    ("https://[::1]/", net_pin._BlockedHost),
    ("https://./", net_pin._BlockedHost),
    ("https://1.1.1.1./", net_pin._BlockedHost),           # review F2: a public address, but not as spelled
    ("https://[2606:4700:4700::1111%25en0]/", net_pin._BlockedHost),  # a scope id: no address another host shares
])
def test_the_by_name_check_still_refuses_what_is_not_a_public_name(dns, url, refusal):
    with pytest.raises(refusal):
        net_pin._judge_proxied_name(url)
    assert dns == []


@pytest.mark.parametrize(("url", "spelling_only"), [
    ("https://1.1.1.1./", True),
    ("https://[2606:4700:4700::1111%25en0]/", True),
    ("https://127.0.0.1./", False),                  # not public either way: refused as non-public
    ("https://[fe80::1%25en0]/", False),
    ("https://0177.0.0.1/", False),                  # unreadable: which address it is depends on the parser
])
def test_only_a_public_address_is_refused_for_its_spelling_alone(dns, url, spelling_only):
    """N3: `_RespelledLiteral` is the refusal of a PUBLIC address written another way; anything else stays the plain
    `_BlockedHost` of a local or non-public destination."""
    with pytest.raises(net_pin._BlockedHost) as caught:
        net_pin._judge_proxied_name(url)
    assert isinstance(caught.value, net_pin._RespelledLiteral) is spelling_only
    assert net_pin.categorize(caught.value) == (
        "address not in its plain form" if spelling_only else "blocked address (local network)")
    if spelling_only:                                              # #1153 review: the advice is the plain form
        assert "%" not in str(caught.value).split("write it", 1)[1]
    assert dns == []


@pytest.mark.parametrize("url", ["https://93.184.216.34/", "https://[2606:4700:4700::1111]/"])
def test_the_by_name_check_reads_a_literal_without_a_lookup(dns, url):
    """Review F1: it runs on the event loop, so a literal is read by `ipaddress`, never handed to `getaddrinfo`."""
    net_pin._judge_proxied_name(url)
    assert dns == []


# ── web fetch through a system proxy: the same trailing-dot spelling ─────────

@pytest.mark.parametrize("url", ["https://192.168.1.1./", "https://1.1.1.1./", "https://127.0.0.1./x"])
async def test_a_delegated_web_fetch_refuses_a_literal_with_a_trailing_dot(monkeypatch, dns, url):
    """`pinned_request`'s https-through-a-proxy branch sends the URL as spelled, so the review's F2 is there too: the
    local resolver reads `192.168.1.1.` as a name while a dot-trimming proxy reads the address."""
    monkeypatch.setattr(net_pin, "getproxies", lambda: {"https": "http://127.0.0.1:9"})
    monkeypatch.setattr(net_pin, "proxy_bypass", lambda host: False)
    sent: list[str] = []

    async def no_request(self, method, url, **kwargs):
        sent.append(str(url))
        raise AssertionError("refused before any request")
    monkeypatch.setattr(net_pin.httpx.AsyncClient, "request", no_request)
    with pytest.raises(net_pin._BlockedHost) as caught:
        await net_pin.pinned_request("GET", url)
    assert isinstance(caught.value, net_pin._RespelledLiteral) is (url == "https://1.1.1.1./")      # N3
    assert sent == [] and dns == []
