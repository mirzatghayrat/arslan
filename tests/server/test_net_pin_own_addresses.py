"""#1306 max review (pre-existing P2): this Mac's own global addresses, and the networks it is on, are not public.

Measured by the reviewer: `pinned_get` to this Mac's temporary en0 IPv6 address reached a local listener, so a page
seen over IPv6 could send web_extract to `[that address]:port` and read a server bound to `::`. `_is_non_public` can't
know an address is this Mac's (it is global unicast); the two callers now also refuse this Mac's own addresses and the
networks on its links (`sandbox_proxy.own_networks`, from ifconfig, cached for a minute), for the direct and the
proxied path alike.
"""
from __future__ import annotations

import ipaddress
import socket

import pytest

from server.registry import net_pin
from server.services import sandbox_proxy

IFCONFIG = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
\tinet6 ::1 prefixlen 128
\tinet6 fe80::1%lo0 prefixlen 64 scopeid 0x1
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tinet6 fe80::cca:8064:cce3:8d6e%en0 prefixlen 64 secured scopeid 0xe
\tinet 192.168.2.39 netmask 0xffffff00 broadcast 192.168.2.255
\tinet6 2001:470:8a00:9634:f820:a99a:bc93:3 prefixlen 128 dynamic
\tinet6 2001:470:8a00:9634:183a:b043:7d2d:73aa prefixlen 64 autoconf secured
\tinet 17.253.144.7 netmask 0xffffff00 broadcast 17.253.144.255
utun3: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
\tinet6 2001:db9:1::5 prefixlen 0
ppp0: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1492
\tinet 17.253.150.9 --> 17.253.150.1 netmask 0xffffff00
utun8: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1400
\tinet 52.10.20.30 --> 52.10.20.30 netmask 0xffffffff
\tinet6 2001:470:aaaa::5 --> 2001:470:aaaa::6 prefixlen 64
"""

OWN = "2001:470:8a00:9634:183a:b043:7d2d:73aa"


def test_a_point_to_point_address_stands_for_itself_alone():
    """#1306 delta review: macOS prints point-to-point links as `inet A --> D netmask M` (PPPoE's ppp0, a VPN's
    utun); the address is this Mac's, the far end and its netmask are not a link of this Mac's."""
    nets = sandbox_proxy._networks(IFCONFIG)
    assert ipaddress.ip_network("17.253.150.9/32") in nets and ipaddress.ip_network("52.10.20.30/32") in nets
    assert ipaddress.ip_network("2001:470:aaaa::5/128") in nets
    assert not any(n.prefixlen < 32 and ipaddress.ip_address("17.253.150.9") in n for n in nets)


def test_an_own_address_the_networks_miss_is_still_refused(monkeypatch, resolves_to):
    """`_on_this_mac` asks `own_addresses()` too, so a line the network parser can't read still counts."""
    monkeypatch.setattr(sandbox_proxy, "own_networks", frozenset)
    monkeypatch.setattr(sandbox_proxy, "own_addresses", lambda: frozenset({"17.253.150.9"}))
    resolves_to("17.253.150.9")
    with pytest.raises(net_pin._BlockedHost):
        net_pin._resolve_pinned("https://www.example.com/")
    with pytest.raises(net_pin._BlockedHost):
        net_pin._judge_proxied_name("https://17.253.150.9:443/")


def test_ifconfig_is_read_into_addresses_and_on_link_networks():
    nets = sandbox_proxy._networks(IFCONFIG)
    assert ipaddress.ip_network("2001:470:8a00:9634::/64") in nets
    assert ipaddress.ip_network("17.253.144.0/24") in nets
    # A prefix too wide to be one link (a tunnel's /0) stands for its own address only, never the whole internet.
    assert ipaddress.ip_network("2001:db9:1::5/128") in nets
    assert not any(n.prefixlen == 0 for n in nets)


@pytest.fixture
def this_mac(monkeypatch):
    monkeypatch.setattr(sandbox_proxy, "_ifconfig", lambda: IFCONFIG)


@pytest.fixture
def resolves_to(monkeypatch):
    def install(address: str) -> None:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *a, **k: [(family, socket.SOCK_STREAM, 6, "", (address, 443))])
    return install


@pytest.mark.parametrize("address", [OWN, "2001:470:8a00:9634:f820:a99a:bc93:3", "2001:470:8a00:9634::99",
                                     "17.253.144.7", "17.253.144.50", "::ffff:17.253.144.7", "64:ff9b::11fd:9007",
                                     "2001:db9:1::5", "17.253.150.9", "52.10.20.30", "2001:470:aaaa::5"])
def test_a_name_answering_this_mac_or_its_link_is_refused(this_mac, resolves_to, address):
    resolves_to(address)
    with pytest.raises(net_pin._BlockedHost):
        net_pin._resolve_pinned("https://www.example.com/")


@pytest.mark.parametrize("address", ["2001:470:8a00:9635::1", "17.253.145.7", "2606:4700:4700::1111", "2001:db9:1::6",
                                     "17.253.150.10", "2001:470:aaaa::7"])
def test_a_public_address_elsewhere_still_passes(this_mac, resolves_to, address):
    resolves_to(address)
    assert net_pin._resolve_pinned("https://www.example.com/")[0] == address


@pytest.mark.parametrize("host", [f"[{OWN}]", "17.253.144.7", "17.253.150.9", "52.10.20.30", "[2001:470:aaaa::5]"])
def test_the_proxied_path_refuses_this_mac_s_literal_too(this_mac, host):
    with pytest.raises(net_pin._BlockedHost):
        net_pin._judge_proxied_name(f"https://{host}:443/")


def test_this_mac_s_real_global_addresses_are_refused():
    """On the machine running this: every global address its interfaces have now (none on most CI runners: nothing
    to check there)."""
    sandbox_proxy._own_cache = None
    real = [n.network_address for n in sandbox_proxy.own_networks() if n.prefixlen == n.max_prefixlen]
    real += [ipaddress.ip_address(a) for a in sandbox_proxy.own_addresses()]
    mine = [ip for ip in real if not net_pin._is_non_public(ip)]
    if not mine:
        pytest.skip("this machine has no global address")
    for ip in mine:
        host = f"[{ip}]" if ip.version == 6 else str(ip)
        with pytest.raises(net_pin._BlockedHost):
            net_pin._resolve_pinned(f"http://{host}:8765/")


def test_an_ifconfig_failure_is_logged(monkeypatch, caplog):
    """#1306 delta review P3-2: no ifconfig means no address counts as this Mac's (main's behaviour, kept), said in the
    log rather than silently."""
    def broken(*a, **k):
        raise OSError("no ifconfig")
    monkeypatch.setattr(sandbox_proxy.subprocess, "run", broken)
    monkeypatch.setattr(sandbox_proxy, "_own_cache", None)
    with caplog.at_level("WARNING"):
        assert sandbox_proxy.own_networks() == frozenset()
    assert any("ifconfig" in r.getMessage() for r in caplog.records), caplog.records


class _Ends:
    def __init__(self, mine, peer):
        self.ends = {"sockname": (mine, 1), "peername": (peer, 2)}
        self.closed = False

    def get_extra_info(self, key):
        return self.ends[key]

    def close(self):
        self.closed = True


@pytest.mark.parametrize("mine, peer, refused", [
    ("192.168.2.39", "192.168.2.39", True), ("2001:470:8a00:9634::5", "2001:470:8a00:9634::5", True),
    ("::ffff:192.168.2.39", "192.168.2.39", True),
    ("192.168.2.39", "17.253.144.7", False), ("2001:470:8a00:9634::5", "2606:4700:4700::1111", False),
    ("127.0.0.1", "127.0.0.1", False),                       # loopback: `_resolve_pinned` refuses it, tests use it
])
def test_a_connection_whose_two_ends_are_one_address_reached_this_mac(mine, peer, refused):
    """#1306 delta review P3-1: own_networks is read once a minute, so an address this Mac took since can pass
    `_resolve_pinned`; the connection itself tells. (The test network guard refuses a real connection to this Mac's
    LAN address, so the socket ends are stood in.)"""
    upstream = _Ends(mine, peer)
    if refused:
        with pytest.raises(net_pin._BlockedHost):
            sandbox_proxy._refuse_a_connection_to_this_mac(upstream)
        assert upstream.closed
    else:
        sandbox_proxy._refuse_a_connection_to_this_mac(upstream)
        assert not upstream.closed


async def test_the_direct_path_checks_its_connection(monkeypatch):
    """The sandbox proxy's direct path asks that check of the connection it opened, and refuses when it refuses."""
    import asyncio
    from tests.server.sbx import proxy_token
    proxy_token.register(monkeypatch)

    async def serve(reader, writer):
        writer.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    asked = []

    def check(upstream):
        asked.append(upstream.get_extra_info("peername")[1])
        raise net_pin._BlockedHost("stood in: this Mac")
    monkeypatch.setattr(sandbox_proxy, "_refuse_a_connection_to_this_mac", check)
    monkeypatch.setattr(sandbox_proxy.browser_proxy.net_pin, "getproxies", lambda: {})
    monkeypatch.setattr(sandbox_proxy, "_resolve_pinned", lambda url, **kw: ("127.0.0.1", "example.com", port))
    p = sandbox_proxy.LocalProxy()
    await p.start()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", p.port)
        writer.write(proxy_token.authed(b"CONNECT 17.253.144.7:" + str(port).encode() +
                                        b" HTTP/1.1\r\nHost: x\r\n\r\n"))
        await writer.drain()
        reply = await asyncio.wait_for(reader.read(65536), 5)
        writer.close()
    finally:
        await p.close()
        server.close()
        await server.wait_closed()
    assert asked == [port], asked
    assert not reply.startswith(b"HTTP/1.1 200"), reply
