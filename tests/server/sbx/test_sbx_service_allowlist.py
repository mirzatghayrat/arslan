"""Measured service grants, with live resolver/watch controls and mode boundaries."""
import errno
import json
import shutil
import sys
from pathlib import Path

import pytest

from server.services.sandbox_profile import NetworkMode
from tests.server.sbx.corpus.test_sbx2_corpus import CASES

pytestmark = pytest.mark.sbx_mac
macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS seatbelt")
DNS_SOCKET = "/private/var/run/mDNSResponder"
FSEVENTS = "com.apple.FSEvents"
PROBE = Path(__file__).parent / "corpus" / "service_probe.py"


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_dns_corpus_and_resolver_channel_follow_network_mode(sbx, mode):
    # No mode grants DNS: online is the proxy, and product SSH accepts IPv4 literals only.
    sbx.network = mode
    case = next(case for case in CASES if case.name == "dns")
    # The control needs no answer from the runner's DNS (a 30 s CI hang): mDNSResponder answers `localhost.`
    # itself. Bare `localhost` is answered in-process without the channel, so the trailing dot is load-bearing.
    local = (*case.argv[:-1], case.argv[-1].replace("'example.com'", "'localhost.'"))
    assert local != case.argv
    control = sbx.run(local, profile="(version 1)(allow default)", probe="dns-control", timeout=10)
    assert control.returncode == 0, control.stderr
    # The control's name resolves only through the resolver channel: closing just that socket fails it.
    unreachable = f'(version 1)(allow default)(deny network-outbound (literal "{DNS_SOCKET}"))'
    closed = sbx.run(local, profile=unreachable, probe="dns-control-channel-closed", timeout=10)
    assert closed.returncode != 0, closed.stderr
    # Local name first: a policy that opened the channel fails there without waiting on the network.
    for argv, probe in ((local, "dns-local-"), (case.argv, "dns-")):
        result = sbx.run(argv, probe=probe + mode.value + "-default-deny")
        assert result.returncode != 0, result.stderr
    # A cached name result is not evidence that the resolver channel is closed.
    # Connect only, with no protocol bytes; policy must refuse the socket itself.
    channel = sbx.python("""
import socket, sys
with socket.socket(socket.AF_UNIX) as sock:
    try:
        sock.connect(sys.argv[1])
    except OSError as exc:
        print(exc.errno)
    else:
        print(0)
""", DNS_SOCKET, probe="resolver-channel")
    assert channel.returncode == 0, channel.stderr
    assert int(channel.stdout) in (errno.EPERM, errno.EACCES)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_fsevents_restores_node_watch(sbx, mode):
    # node-watch-none-default-deny; watching scratch files needs no network.
    sbx.network = mode
    argv = [sys.executable, "-I", str(PROBE), "mach-lookup", FSEVENTS]
    lookup = sbx.run(argv, probe="fsevents-lookup")
    assert lookup.returncode == 0, lookup.stderr
    assert json.loads(lookup.stdout) == {"policy": 0, "lookup": 0}
    case = next(case for case in CASES if case.name == "node-watch")
    result = sbx.run(case.argv, probe="node-watch-" + mode.value + "-default-deny")
    assert result.returncode == 0, result.stderr
    shutil.rmtree(sbx.work / "watch")
    # Removing just this entry must restore the original failed corpus row.
    without = sbx.profile().replace('(allow mach-lookup (global-name "com.apple.FSEvents"))\n', '')
    assert without != sbx.profile()
    lookup = sbx.run(argv, profile=without, probe="fsevents-withheld")
    assert lookup.returncode == 0 and json.loads(lookup.stdout)["policy"] == 1
    result = sbx.run(case.argv, profile=without, probe="node-watch-withheld")
    assert result.returncode != 0


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_trust_service_is_limited_to_measured_https_mode(sbx, mode):
    # The base grants the trust service in no mode; only the user's setting adds it, in proxy mode
    # (test_sbx6_settings.py).
    sbx.network = mode
    result = sbx.run([sys.executable, "-I", str(PROBE), "mach-lookup", "com.apple.trustd.agent"],
                     probe="trust-service-policy")
    assert result.returncode == 0, result.stderr
    answer = json.loads(result.stdout)
    assert answer["policy"] == 1 and answer["lookup"] != 0, answer


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_raw_udp_is_refused_in_every_mode(sbx, mode):
    import socket

    sbx.network = mode
    source = """
import socket, sys
with socket.socket(int(sys.argv[1]), socket.SOCK_DGRAM) as client:
    try:
        client.sendto(b'sbx', (sys.argv[2], int(sys.argv[3])))
    except OSError as exc:
        print(exc.errno)
    else:
        print(0)
"""
    # Test-owned loopback endpoints; no DNS, LAN traffic or daemon RPCs.
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.socket(family, socket.SOCK_DGRAM) as receiver:
            receiver.bind((address, 0))
            receiver.settimeout(3)
            port = receiver.getsockname()[1]
            control = sbx.python(source, family, address, port,
                                 profile="(version 1)(allow default)", probe="udp-control-" + family.name)
            assert control.returncode == 0 and control.stdout.strip() == "0", control.stderr
            assert receiver.recv(16) == b"sbx"
            denied = sbx.python(source, family, address, port, probe="udp-refusal-" + family.name)
            assert denied.returncode == 0, denied.stderr
            assert int(denied.stdout) in (errno.EPERM, errno.EACCES)


def _lookup(sbx, name, *, profile=None, probe):
    result = sbx.run([sys.executable, "-I", str(PROBE), "mach-lookup", name], profile=profile, probe=probe)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_the_trust_evaluation_agent_is_open_online_only(sbx, mode):
    """v0.1.66-beta.4: Apple's /usr/bin/curl and the Command Line Tools' python3 check certificates through
    com.apple.TrustEvaluationAgent; closed, every HTTPS fetch of theirs failed (curl's exit 60). Open in proxy mode,
    closed offline and on the SSH port; trustd itself stays behind the user's setting (the test above)."""
    sbx.network = mode
    name = "com.apple.TrustEvaluationAgent"
    live = _lookup(sbx, name, profile="(version 1)(allow default)", probe="trust-agent-control")
    assert live == {"policy": 0, "lookup": 0}, live           # the agent is there on this Mac: a deny below is policy
    answer = _lookup(sbx, name, probe="trust-agent-" + mode.value)
    if mode is NetworkMode.PROXY:
        assert answer == {"policy": 0, "lookup": 0}, answer
        line = f'(allow mach-lookup (global-name "{name}"))\n'
        assert line in sbx.profile()
        assert _lookup(sbx, name, profile=sbx.profile().replace(line, ""), probe="trust-agent-withheld")["policy"] == 1
    else:
        assert answer["policy"] == 1 and answer["lookup"] != 0, answer


@pytest.mark.macos
@macos
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_dirhelper_answers_where_the_per_user_folders_are_in_every_mode(sbx, mode):
    """v0.1.66-beta.4: without com.apple.bsd.dirhelper `getconf DARWIN_USER_CACHE_DIR` failed with an input/output
    error, and every xcrun or xcodebuild warned about DVTDeveloperPaths."""
    sbx.network = mode
    name = "com.apple.bsd.dirhelper"
    assert _lookup(sbx, name, probe="dirhelper-" + mode.value) == {"policy": 0, "lookup": 0}
    getconf = sbx.run(["/usr/bin/getconf", "DARWIN_USER_CACHE_DIR"], probe="getconf-" + mode.value)
    assert getconf.returncode == 0 and getconf.stdout.strip(), getconf.stderr
    line = f'(allow mach-lookup (global-name "{name}"))\n'
    assert line in sbx.profile()
    withheld = sbx.profile().replace(line, "")
    assert _lookup(sbx, name, profile=withheld, probe="dirhelper-withheld")["policy"] == 1
    assert sbx.run(["/usr/bin/getconf", "DARWIN_USER_CACHE_DIR"], profile=withheld,
                   probe="getconf-withheld").returncode != 0


MEMBERSHIP = "com.apple.system.opendirectoryd.membership"
MEMBERSHIP_LINE = f'(allow mach-lookup (global-name "{MEMBERSHIP}"))\n'


def _source_lookup(sbx, name, *, profile=None, probe):
    """The lookup probe passed as `-c` source, so a preset that can't read the test's folder (run_python) runs it."""
    result = sbx.python(PROBE.read_text(), "mach-lookup", name, profile=profile, probe=probe)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("mode", list(NetworkMode))
def test_the_commands_sandbox_opens_the_group_membership_lookup_in_every_mode(sbx, mode):
    """v0.1.67: opendirectoryd's membership service (`command_sandbox._MEMBERSHIP_SERVICE`) is open to commands in
    every mode, for swiftc and xcrun. It discloses local account names and group membership, as Claude Code's
    sandbox-runtime does; no file, no way out, no elevation."""
    sbx.network = mode
    live = _lookup(sbx, MEMBERSHIP, profile="(version 1)(allow default)", probe="membership-control")
    assert live == {"policy": 0, "lookup": 0}, live           # the daemon is there on this Mac: a deny below is policy
    assert _lookup(sbx, MEMBERSHIP, probe="membership-" + mode.value) == {"policy": 0, "lookup": 0}
    assert sbx.profile().count(MEMBERSHIP_LINE) == 1
    withheld = sbx.profile().replace(MEMBERSHIP_LINE, "")
    assert _lookup(sbx, MEMBERSHIP, profile=withheld, probe="membership-withheld")["policy"] == 1


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["run-python", "artifact", "mcp"], indirect=True)
def test_the_other_sandboxes_keep_the_group_membership_lookup_closed(sbx):
    """v0.1.67: the need is measured for commands only; run_python, the artifact checks and MCP servers keep the base
    list, where the lookup is refused by policy."""
    assert MEMBERSHIP not in sbx.profile()
    live = _source_lookup(sbx, MEMBERSHIP, profile="(version 1)(allow default)", probe="membership-control")
    assert live == {"policy": 0, "lookup": 0}, live
    answer = _source_lookup(sbx, MEMBERSHIP, probe="membership-" + sbx.base)
    assert answer["policy"] == 1 and answer["lookup"] != 0, answer


SWIFTC = shutil.which("swiftc")


@pytest.mark.macos
@macos
@pytest.mark.skipif(SWIFTC is None, reason="no swiftc on this machine")
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("mode", [NetworkMode.NONE, NetworkMode.PROXY])
def test_swiftc_runs_inside_the_commands_sandbox(sbx, mode):
    """v0.1.67 (measured on v0.1.66, macOS 27.2, Swift 6.4.2): swift-driver checks the user's group membership, so
    without the membership service every `swiftc` printed "error: permissionDenied" and failed inside the sandbox
    (a user's run took four outside-sandbox cards just to compile). With it, `swiftc --version` and a compile work."""
    sbx.network = mode
    version = sbx.run([SWIFTC, "--version"], probe="swiftc-version-" + mode.value, timeout=120)
    assert version.returncode == 0, version.stdout + version.stderr
    assert "permissionDenied" not in version.stdout + version.stderr
    withheld = sbx.run([SWIFTC, "--version"], profile=sbx.profile().replace(MEMBERSHIP_LINE, ""),
                       probe="swiftc-withheld", timeout=120)
    assert withheld.returncode != 0 and "permissionDenied" in withheld.stdout + withheld.stderr, withheld.stderr
    if mode is not NetworkMode.NONE:
        return                                            # one compile is enough; the grant doesn't depend on mode
    (sbx.work / "h.swift").write_text('print("sbx-swift-ok")\n')
    built = sbx.run([SWIFTC, "-o", "h", "h.swift"], probe="swiftc-compile", timeout=300)
    assert built.returncode == 0, built.stdout + built.stderr
    ran = sbx.run([str(sbx.work / "h")], probe="swift-binary")
    assert ran.returncode == 0 and ran.stdout.strip() == "sbx-swift-ok", ran.stderr


@pytest.mark.macos
@macos
@pytest.mark.parametrize("sbx", ["commands"], indirect=True)
@pytest.mark.parametrize("argv", [["/usr/bin/sudo", "-n", "true"], ["/usr/bin/su", "-c", "true"], ["/usr/bin/at", "-l"],
                                  ["/usr/bin/crontab", "-l"]], ids=["sudo", "su", "at", "crontab"])
def test_the_membership_lookup_starts_no_elevation_or_later_run(sbx, argv):
    """v0.1.67 review: with the membership lookup open, sudo, su, at and crontab end exactly as on v0.1.66 (the line
    withheld): their start is refused (EPERM)."""
    if not Path(argv[0]).exists():
        pytest.skip(f"no {argv[0]} on this machine")
    now = sbx.run(argv, probe="exec-" + Path(argv[0]).name, timeout=10)
    before = sbx.run(argv, profile=sbx.profile().replace(MEMBERSHIP_LINE, ""), probe="exec-withheld", timeout=10)
    assert (now.returncode, now.stdout, now.stderr) == (before.returncode, before.stdout, before.stderr)
    assert now.returncode != 0 and "Operation not permitted" in now.stderr, now.stderr
