"""#1150: IPv6 spellings that embed or alias a non-public address are non-public.

`net_pin._is_non_public` was `not is_global` for IPv6 too, and Python 3.11's `ipaddress` calls these global:
the IPv4-compatible `::a.b.c.d`, the IPv4-translated `::ffff:0:a.b.c.d`, NAT64's `64:ff9b::/96` with a private
IPv4 inside, and the deprecated site-local `fec0::/10`. The #1153 max review got a 200 for CONNECT to
`[::127.0.0.1]`, `[64:ff9b::a00:1]` and `[fec0::1]` through the sandbox proxy.

What separates the designs: the row set below is run through the old judge (kept here verbatim) and the new one,
and the rows where they differ must be EXACTLY the expected new refusals, so the change can't widen anything and
can't refuse a public address it didn't mean to (a NAT64 network's public `64:ff9b::` answers keep working).
"""
from __future__ import annotations

import ipaddress
import socket

import pytest

from server.registry import net_pin


def _old(ip) -> bool:
    """The judge before #1150, verbatim."""
    return (not ip.is_global) or ip.is_multicast


#: address -> what the new judge must answer (True = non-public, refused).
ROWS: dict[str, bool] = {
    # IPv4: unchanged.
    "8.8.8.8": False, "1.1.1.1": False, "127.0.0.1": True, "10.0.0.1": True, "192.168.1.1": True,
    "100.64.0.1": True, "169.254.169.254": True, "0.0.0.0": True, "224.0.0.1": True, "198.18.0.5": True,
    # IPv6 global unicast: unchanged.
    "2606:4700:4700::1111": False, "2001:4860:4860::8888": False, "2a00:1450:4001:80b::200e": False,
    "::1": True, "::": True, "fe80::1": True, "fc00::1": True, "fd12:3456::1": True, "ff02::1": True,
    "ff0e::1": True, "2001:db8::1": True, "2001::1": True, "100::1": True,
    # v4-mapped: judged by the IPv4 inside, as before.
    "::ffff:8.8.8.8": False, "::ffff:127.0.0.1": True, "::ffff:10.0.0.1": True,
    # NAT64 well-known prefix: judged by the IPv4 inside. A public one stays reachable (DNS64 networks).
    "64:ff9b::808:808": False, "64:ff9b::1.1.1.1": False,
    "64:ff9b::7f00:1": True, "64:ff9b::a00:1": True, "64:ff9b::c0a8:101": True, "64:ff9b::6440:1": True,
    "64:ff9b::a9fe:a9fe": True, "64:ff9b:1::a00:1": True,
    # IPv4-compatible (deprecated) and IPv4-translated: never public, whatever is inside.
    "::127.0.0.1": True, "::7f00:1": True, "::10.0.0.1": True, "::8.8.8.8": True,
    "::ffff:0:7f00:1": True, "::ffff:0:a00:1": True, "::ffff:0:808:808": True,
    # Site-local (deprecated, RFC 3879): non-public.
    "fec0::1": True, "feff::1": True,
    # 6to4 and Teredo embedding a private IPv4: refused (already non-global; must stay so).
    "2002:7f00:1::1": True, "2002:a00:1::1": True, "2001:0:a00:1::1": True,
    # Outside 2000::/3: unallocated, not reachable unicast.
    "4000::1": True, "5f00::1": True, "3fff::1": True,
}

#: The rows the old judge got wrong: the only ones allowed to differ.
NEWLY_REFUSED = {
    "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b::c0a8:101", "64:ff9b::6440:1", "64:ff9b::a9fe:a9fe",
    "::127.0.0.1", "::7f00:1", "::10.0.0.1", "::8.8.8.8",
    "::ffff:0:7f00:1", "::ffff:0:a00:1", "::ffff:0:808:808",
    "fec0::1", "feff::1", "4000::1", "5f00::1",
}


@pytest.mark.parametrize("address, refused", sorted(ROWS.items()))
def test_each_row(address, refused):
    assert net_pin._is_non_public(ipaddress.ip_address(address)) is refused, address


def test_new_judge_differs_from_old_only_by_the_expected_refusals():
    differ = {a for a in ROWS
              if net_pin._is_non_public(ipaddress.ip_address(a)) != _old(ipaddress.ip_address(a))}
    assert differ == NEWLY_REFUSED
    # and every difference is a refusal, never an allowance
    assert all(net_pin._is_non_public(ipaddress.ip_address(a)) for a in differ)


@pytest.fixture
def resolves_to(monkeypatch):
    def install(address: str) -> None:
        monkeypatch.setattr(socket, "getaddrinfo",
                            lambda *a, **k: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 443, 0, 0))])
    return install


@pytest.mark.parametrize("address", ["::127.0.0.1", "64:ff9b::a00:1", "fec0::1", "::ffff:0:7f00:1"])
def test_a_name_answering_an_embedded_private_address_is_refused(resolves_to, address):
    resolves_to(address)
    with pytest.raises(net_pin._BlockedHost):
        net_pin._resolve_pinned("https://www.example.com/")


def test_a_name_answering_nat64_of_a_public_address_is_pinned(resolves_to):
    resolves_to("64:ff9b::808:808")
    assert net_pin._resolve_pinned("https://www.example.com/")[0] == "64:ff9b::808:808"


@pytest.mark.parametrize("host", ["[::127.0.0.1]", "[::7f00:1]", "[64:ff9b::127.0.0.1]", "[64:ff9b::a00:1]",
                                  "[fec0::1]"])
def test_proxied_literal_from_the_1153_review_is_refused(host):
    """The by-name proxy path (E16) judges a literal from its text: the forms the #1153 max review tunnelled."""
    with pytest.raises(net_pin._BlockedHost):
        net_pin._judge_proxied_name(f"https://{host}:443/")


def test_proxied_public_literal_still_passes():
    net_pin._judge_proxied_name("https://[2606:4700:4700::1111]:443/")
    net_pin._judge_proxied_name("https://[64:ff9b::808:808]:443/")
