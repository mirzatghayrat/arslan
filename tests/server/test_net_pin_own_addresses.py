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
"""

OWN = "2001:470:8a00:9634:183a:b043:7d2d:73aa"


def test_ifconfig_is_read_into_addresses_and_on_link_networks():
    nets = sandbox_proxy._networks(IFCONFIG)
    assert ipaddress.ip_network("2001:470:8a00:9634::/64") in nets
    assert ipaddress.ip_network("17.253.144.0/24") in nets
    # A prefix too wide to be one link (a tunnel's /0) stands for its own address only, never the whole internet.
    assert ipaddress.ip_network("2001:db9:1::5/128") in nets
    assert not any(n.prefixlen == 0 for n in nets)


@pytest.fixture
def this_mac(monkeypatch):
    nets = sandbox_proxy._networks(IFCONFIG)
    monkeypatch.setattr(sandbox_proxy, "own_networks", lambda: nets)


@pytest.fixture
def resolves_to(monkeypatch):
    def install(address: str) -> None:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *a, **k: [(family, socket.SOCK_STREAM, 6, "", (address, 443))])
    return install


@pytest.mark.parametrize("address", [OWN, "2001:470:8a00:9634:f820:a99a:bc93:3", "2001:470:8a00:9634::99",
                                     "17.253.144.7", "17.253.144.50", "::ffff:17.253.144.7", "64:ff9b::11fd:9007",
                                     "2001:db9:1::5"])
def test_a_name_answering_this_mac_or_its_link_is_refused(this_mac, resolves_to, address):
    resolves_to(address)
    with pytest.raises(net_pin._BlockedHost):
        net_pin._resolve_pinned("https://www.example.com/")


@pytest.mark.parametrize("address", ["2001:470:8a00:9635::1", "17.253.145.7", "2606:4700:4700::1111", "2001:db9:1::6"])
def test_a_public_address_elsewhere_still_passes(this_mac, resolves_to, address):
    resolves_to(address)
    assert net_pin._resolve_pinned("https://www.example.com/")[0] == address


@pytest.mark.parametrize("host", [f"[{OWN}]", "17.253.144.7"])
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
