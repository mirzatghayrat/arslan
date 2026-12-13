"""v0.1.66, the user's decision on #1104 (2026-12-04, "直接全放开", open it all the way): a command Arslan can't read,
run online in the sandbox, reaches this Mac's loopback as a command it reads does: every port, IPv4 and IPv6, except
Arslan's own listening ports and the loopback ports of the proxies set on this Mac. Before, it reached the proxy's port
alone, so a script testing the task's own local service failed with "Operation not permitted" and the model searched
for a way round it.

The internet stays "approved sites only" at Arslan's proxy (`net_policy.Run.unread`). Through a local proxy this Mac
doesn't announce (Tor, `ssh -D`, a proxy app's port in TUN mode) such a command reaches any site: #1111, accepted by
the user with this decision and documented in SECURITY.md.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from server.orchestrator import command_gate
from server.services import command_sandbox, sandbox_proxy


@pytest.fixture
def home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / "ws").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    return home


def _network_lines(text: str) -> list[str]:
    """Every rule about network addresses: TCP and UDP, outbound, bind and inbound (#1149 audit). A rule naming paths (a
    Unix socket under a closed folder) follows the files closed, which differ by #1110's unread-only secrets."""
    return [line for line in text.splitlines()
            if ("network" in line or "remote " in line or "local " in line)
            and not any(path in line for path in ("(subpath ", "(literal ", "(regex ", "(prefix "))]


# ── the profile text (every platform) ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("unread", [True, False], ids=["unread", "read"])
def test_loopback_is_open_minus_arslans_ports_and_the_macs_proxies(home, unread):
    text = command_sandbox.commands_profile(home / "ws", proxy_port=41000, bound_ports=[8741, 41000, 52000],
                                            system_proxies=["http://127.0.0.1:7890", "socks5://[::1]:7891"],
                                            unread=unread)
    assert '(allow network-outbound (remote tcp "localhost:*"))' in text
    assert '(allow network-outbound (remote tcp "localhost:41000"))' in text
    for port in (7890, 7891, 8741, 52000):
        assert f'(deny network-outbound (remote tcp "localhost:{port}"))' in text, port
    assert '(deny network-outbound (remote tcp "localhost:41000"))' not in text
    assert 'remote tcp "*:*"' not in text                                 # no other host: the proxy judges those
    assert '(allow network-bind network-inbound (local ip "*:*"))' in text   # #1266 replaces D1: it may listen


def test_an_unread_run_gets_the_network_rules_a_read_one_does(home):
    """The two profiles differ in files only (#1110's unread-only secrets), never in what they reach on the network."""
    def build(unread):
        return command_sandbox.commands_profile(home / "ws", proxy_port=41000, bound_ports=[8741],
                                                system_proxies=["http://127.0.0.1:7890"], unread=unread)
    assert _network_lines(build(True)) == _network_lines(build(False))


def test_with_arslans_ports_unknown_an_unread_run_is_offline(home, monkeypatch):
    """Arslan's own ports can't be read: closed, not open, for an unread run as for a read one."""
    monkeypatch.setattr(sandbox_proxy, "listening_ports", lambda: None)
    text = command_sandbox.commands_profile(home / "ws", proxy_port=41000, system_proxies=[], unread=True)
    assert "(deny network*)" in text and "localhost:*" not in text


def test_the_note_says_local_services_are_reachable_and_the_internet_isnt():
    note = command_gate.UNREAD_ONLINE_NOTE
    assert "this Mac" in note and "reach" in note
    assert "only sites the user approved" in note


# ── on the kernel (macOS) ─────────────────────────────────────────────────────────────────────────────────────────

_LISTENERS = r"""
import socket, sys
socks = []
for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1"), (socket.AF_INET, "127.0.0.1")):
    s = socket.socket(family)
    s.bind((host, 0))
    s.listen(8)
    socks.append(s)
print(" ".join(str(s.getsockname()[1]) for s in socks), flush=True)
sys.stdin.read()
"""

_PROBE = r"""
import socket, sys
for label, family, host, port in (line.split() for line in sys.argv[1:]):
    s = socket.socket(socket.AF_INET6 if family == "6" else socket.AF_INET)
    s.settimeout(3)
    print(label, s.connect_ex((host, int(port))), flush=True)
"""


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt is macOS-only")
@pytest.mark.parametrize("unread", [True, False], ids=["unread", "read"])
def test_a_command_reaches_a_local_service_but_not_arslan_or_the_macs_proxy(tmp_path, monkeypatch, unread):
    """E11's case: a script connects to the task's own local service. Built as `terminal_exec` builds a run
    (`wrapper`, with Arslan's ports read by lsof from this process and the Mac's proxies from the environment).

    Another program's listeners (a child process) stand for the local service, on 127.0.0.1 and on ::1, and for a
    proxy set on this Mac (its port in HTTP_PROXY). This process's own listeners stand for Arslan's proxy (the run's
    `proxy_port`) and for another port Arslan listens on. Connect errors: 0 reached, 1 EPERM (seatbelt)."""
    import socket
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    others = subprocess.Popen([sys.executable, "-c", _LISTENERS], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True)
    own = [socket.socket(), socket.socket()]
    prefix = None
    try:
        service4, service6, mac_proxy = others.stdout.readline().split()
        for each in own:
            each.bind(("127.0.0.1", 0))
            each.listen(8)
        proxy, arslan = (str(each.getsockname()[1]) for each in own)
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{mac_proxy}")
        work, temp = tmp_path / "work", tmp_path / "temp"
        work.mkdir()
        temp.mkdir()
        prefix = command_sandbox.wrapper(work, temp=temp, proxy_port=int(proxy), unread=unread)
        if not prefix:
            pytest.skip("seatbelt can't start here")
        # #1149 review: the refused ports in every address form a command can write for them (v6 loopback, v4-mapped)
        targets = [f"proxy 4 127.0.0.1 {proxy}", f"service4 4 127.0.0.1 {service4}", f"service6 6 ::1 {service6}",
                   f"arslan 4 127.0.0.1 {arslan}", f"arslan6 6 ::1 {arslan}", f"arslan_mapped 6 ::ffff:127.0.0.1 {arslan}",
                   f"mac_proxy 4 127.0.0.1 {mac_proxy}", f"mac_proxy6 6 ::1 {mac_proxy}",
                   f"mac_proxy_mapped 6 ::ffff:127.0.0.1 {mac_proxy}"]
        ran = subprocess.run([*prefix, "/usr/bin/python3", "-c", _PROBE, *targets], capture_output=True, text=True,
                             cwd=work, timeout=60)
    finally:
        if prefix:
            command_sandbox.remove_profile(command_sandbox.profile_path(prefix))
            command_sandbox.release_pins(command_sandbox.profile_path(prefix))
        for each in own:
            each.close()
        others.kill()
        others.wait()
    seen = dict(line.split() for line in ran.stdout.splitlines() if line)
    assert seen == {"proxy": "0", "service4": "0", "service6": "0", "arslan": "1", "arslan6": "1", "arslan_mapped": "1",
                    "mac_proxy": "1", "mac_proxy6": "1", "mac_proxy_mapped": "1"}, ran.stderr
