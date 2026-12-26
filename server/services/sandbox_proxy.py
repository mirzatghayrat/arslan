"""The local proxy a sandboxed command reaches the network through (SBX-6, v0.1.64; the user's N-a).

Online, a command's kernel profile allows TCP only to this proxy's loopback port, plus other loopback ports
for local dev servers, minus every port Arslan itself listens on and the system proxies' loopback ports
(`excluded_ports`). There is no DNS inside: the proxy resolves. Nothing else gets out, and each host it connects to is
named in Arslan's log.

NET-a (v0.1.64): each command's proxy address carries its own token (`proxy_url`, `net_policy.start_run`), and the
proxy serves only a connection whose token belongs to a running command and that comes from that command's own
processes (`net_policy.owns`, Codex round 1 F1): none, one whose command ended, or another run's is a 407. The run's
end closes its connections, open or still being set up (`net_policy.end_run`, F2). It judges the host first
(`net_policy.admits`: a site this conversation saw only in outside content is a 403), then runs its own checks below as
before.

It speaks CONNECT, to any port, and plain-http forwarding (absolute-form requests). Every destination is
resolved once and every answer must be public (`net_pin`, as the browser's tunnel does), so a command can't
reach Arslan's own ports, a LAN host or a link-local service through it; a LAN host needs a trusted device or a
run outside the sandbox. A refusal names itself (`DENIED`), so the command's output tells the model why.
With a system HTTPS proxy set (the "Secure Web Proxy" setting, or `HTTPS_PROXY`/`ALL_PROXY`, with an http:// address:
`browser_proxy._upstream_proxy`) it chains through it; a Web Proxy (HTTP)-only setting, SOCKS or PAC goes direct. A
tunnel to :443 goes by name, as `browser_proxy` does: the system proxy resolves the name and picks the real
destination, so the public-address check is delegated to it there.
Arslan still refuses a local name and a non-public or respelled literal first, but doesn't look the name up or judge
this Mac's answer: a polluted resolver's answer refused real sites (E16, v0.1.66, `net_pin._judge_proxied_name`, which
touches no DNS, so it runs on the loop). A name on the system proxy's exception list goes direct and is judged.
Everything else, plain http included, goes to the one address Arslan checked, so a second lookup upstream can't turn it
into a LAN host or one of this Mac's ports.

Known limits (SBX-6a review):
- The denied loopback ports are a snapshot when a command starts. A listener Arslan opens later is reachable from a
  command already running, or from a process it left running. A browser tunnel serves only its own browser's
  processes (#1149 review, `browser_proxy.PublicTunnel`); an OAuth callback needs its state and PKCE. A command
  Arslan can't read leaves nothing running in its process group (`terminal_exec`); a process that moves to a group or
  session of its own (`set -m`, setpgid, setsid) escapes that. A browser's launch files are in Arslan's data, where no
  command can write (round 2).
- "Arslan's own ports" are this process's: a second copy of Arslan running on this Mac (a developer's) isn't one.
- A local proxy this Mac doesn't announce (in the environment or `scutil`), such as Tor's SOCKS port or
  `ssh -D`, is reachable through loopback like any dev server (#1111). Nor is one announced only through a PAC file,
  or a proxy app's other ports beside the one it set. Since v0.1.66 (the user's decision on #1104) this holds for
  every command, one Arslan can't read included.
- The proxy settings are read from the environment and `scutil`; when `scutil` can't be read, they are unknown and
  the command runs offline, as with Arslan's own ports unknown.
- A token is no secret from this Mac, but only the processes of its own run can use it (F1, `peer_process`).
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
from urllib.parse import urlsplit
import weakref

from arslan.aio import close_connection, within
from server.registry.net_pin import (_BlockedHost, _FakeIpOnlyHttps, _InvalidHost, _judge_proxied_name, _resolve_pinned,
                                     _RespelledLiteral, _Unresolvable)
from server.services import browser_proxy, net_policy

logger = logging.getLogger(__name__)

_HEADER_LIMIT = 65536
_PICKS = 4           # free ports tried when one collides with a system proxy's number
_CONNECTIONS = 64    # open connections at once; more are refused
_IDLE_S = 300        # a relay with nothing to read for this long is closed
_DEFAULT_PORTS = {"http": 80, "https": 443, "socks": 1080, "socks4": 1080, "socks4a": 1080, "socks5": 1080,
                  "socks5h": 1080}
_PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_SCUTIL_LINE = re.compile(r"^\s*(\w+) : (.+?)\s*$", re.MULTILINE)


# ── the ports proxy mode refuses on loopback ─────────────────────────────────

def listening_ports() -> list[int] | None:
    """The TCP ports this process listens on, now: the API, the browser's tunnels, the proxy itself and any
    other. None when they can't be read, so the caller fails closed."""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-a", "-n", "-P", "-p", str(os.getpid()), "-iTCP",
                              "-sTCP:LISTEN", "-Fn"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    ports = set()
    for line in out.stdout.splitlines():
        if line.startswith("n"):
            port = line.rsplit(":", 1)[-1]
            if not port.isdigit():
                return None
            ports.add(int(port))
    return sorted(ports)


def _scutil() -> str | None:
    """`scutil --proxy`'s output, or None when it can't be read."""
    try:
        out = subprocess.run(["/usr/sbin/scutil", "--proxy"], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def system_proxies() -> list[str] | None:
    """The proxies this Mac is set to use: the environment's, then the system's (HTTP, HTTPS, SOCKS). None when the
    system's can't be read (#1149 review), so the caller fails closed, as it does for Arslan's own ports."""
    urls = [os.environ[name] for name in _PROXY_ENV if os.environ.get(name)]
    out = _scutil()
    if out is None:
        return None
    fields = dict(_SCUTIL_LINE.findall(out))
    for kind, scheme in (("HTTP", "http"), ("HTTPS", "http"), ("SOCKS", "socks5")):
        host, port = fields.get(f"{kind}Proxy"), fields.get(f"{kind}Port")
        if fields.get(f"{kind}Enable") == "1" and host and port:
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"          # an IPv6 address, as a URL writes it (#1149 review)
            urls.append(f"{scheme}://{host}:{port}")
    return list(dict.fromkeys(urls))


def _loopback_port(setting: str) -> int | None:
    try:
        parts = urlsplit(setting if "://" in setting else "http://" + setting)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not host:
        return None
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                return None
        except ValueError:
            return None
    return port or _DEFAULT_PORTS.get(parts.scheme.lower())


def system_loopback_ports(system) -> set[int]:
    return {p for p in map(_loopback_port, system) if p}


def excluded_ports(bound, system, *, proxy_port: int) -> tuple[int, ...]:
    """What proxy mode denies on loopback: Arslan's own listening ports and the system proxies' loopback
    ports (a command would otherwise reach the Internet through either), never the proxy's own.

    A system proxy on the proxy's own port number is refused (ValueError): a port rule can't tell an IPv4
    listener from an IPv6 one on the same number (SBX-6p review), so allowing ours would allow theirs."""
    theirs = system_loopback_ports(system)
    if proxy_port in theirs:
        raise ValueError(f"the sandbox proxy port {proxy_port} is also a system proxy's port")
    return tuple(sorted(p for p in {*bound, *theirs} if p != proxy_port and 1 <= p <= 65535))


# ── trusted local devices (the user's decision, 2026-11-02) ─────────────────
# The LAN stays refused through the proxy, except the specific devices the user listed (a NAS, a Mac mini): never a
# range. A listed name is pinned to the address recorded when it was added (or to a listed IP), and re-checked on
# every connect, so a name rebound to another private address is refused. Loopback and link-local are never
# trusted (Arslan's own ports, metadata services). sandbox-runtime's proxy-only mode refuses private ranges reached
# by name too (src/sandbox/proxy-only.ts:47-51).

def _is_public_literal(name: str) -> bool:
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_global


def _ip(address: str):
    """An address, with an IPv4-mapped IPv6 one read as its IPv4 address (not left to the interpreter's rules)."""
    ip = ipaddress.ip_address(address.split("%")[0])
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


_OWN_TTL = 60.0
#: (time.monotonic() of the read, ifconfig's output), or None before the first read.
_own_cache: tuple[float, str] | None = None


def _ifconfig() -> str:
    """ifconfig's output, read at most once a minute (shared by `own_addresses` and `own_networks`)."""
    global _own_cache
    import time
    now = time.monotonic()
    if _own_cache is not None and now - _own_cache[0] < _OWN_TTL:
        return _own_cache[1]
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        # As before #1306: no address counts as this Mac's until the next read (a minute). Said, not silent.
        logger.warning("sandbox proxy: ifconfig failed (%s); this Mac's own addresses are unknown for a minute", exc)
        out = ""
    _own_cache = (now, out)
    return out


def own_addresses() -> frozenset[str]:
    """This Mac's own interface addresses (ifconfig), cached for a minute. Trusting one would expose every service
    this Mac listens on all interfaces to sandboxed commands (#668 review)."""
    found = set()
    for word in re.findall(r"^\s+inet6? (\S+)", _ifconfig(), re.M):
        try:
            found.add(str(_ip(word)))
        except ValueError:
            continue
    return frozenset(found)


#: The widest network taken as one link: a wider prefix (a tunnel's /0, a VPN's route) stands for its own address only,
#: or the whole internet would be "this Mac's link".
_LINK_MIN_PREFIX = {4: 16, 6: 48}


def _networks(text: str) -> frozenset:
    """Each address in ifconfig's `text` with the network of its link (`inet A netmask 0x…`, `inet6 A prefixlen N`).
    A point-to-point line (`inet A --> D netmask M`: PPPoE's ppp0, a VPN's utun; #1306 delta review) stands for its
    address alone: the far end and the mask aren't a link of this Mac's that other hosts share."""
    found = set()
    for word, peer, mask in re.findall(r"^\s+inet (\S+) (?:--> (\S+) )?netmask (0x[0-9a-fA-F]+)", text, re.M):
        try:
            prefix = 32 if peer else bin(int(mask, 16)).count("1")
            found.add(ipaddress.ip_network(f"{word}/{prefix if prefix >= _LINK_MIN_PREFIX[4] else 32}", strict=False))
        except ValueError:
            continue
    for word, peer, prefix in re.findall(r"^\s+inet6 (\S+) (?:--> (\S+) )?prefixlen (\d+)", text, re.M):
        try:
            bits = 128 if peer else int(prefix)
            address = word.split("%")[0]
            found.add(ipaddress.ip_network(f"{address}/{bits if bits >= _LINK_MIN_PREFIX[6] else 128}", strict=False))
        except ValueError:
            continue
    return frozenset(found)


def own_networks() -> frozenset:
    """#1306 review: this Mac's addresses and the networks on its links, from ifconfig, cached for a minute."""
    return _networks(_ifconfig())


def _refuse_a_connection_to_this_mac(upstream) -> None:
    """#1306 delta review: a connection whose two ends are one address reached this Mac. `own_networks` is read once a
    minute, so an address this Mac took since (a new IPv6 prefix) can pass `_resolve_pinned`; the socket itself can't
    be wrong. Loopback is left to `_resolve_pinned`, which refuses it (and tests stand servers in on it)."""
    try:
        mine = _ip(upstream.get_extra_info("sockname")[0])
        peer = _ip(upstream.get_extra_info("peername")[0])
    except (TypeError, IndexError, ValueError):
        return
    if mine == peer and not peer.is_loopback:
        upstream.close()
        raise _BlockedHost(f"{peer} is this Mac's own address")


def _private(address: str) -> bool:
    ip = _ip(address)
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")


def parse_trusted(raw: str | None) -> list[dict]:
    """The setting's JSON list of {"host"?: name, "address": IP}. Anything malformed trusts nothing, and neither do
    this Mac's own addresses. Trusting a device trusts every port on it."""
    try:
        entries = json.loads(raw) if raw else []
    except ValueError:
        return []
    out = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        address, host = entry.get("address"), entry.get("host")
        try:
            if not isinstance(address, str) or not _private(address) or str(_ip(address)) in own_addresses():
                continue
        except ValueError:
            continue
        out.append({"address": str(_ip(address)),
                    **({"host": host.strip().lower()} if isinstance(host, str) and host.strip() else {})})
    return out


def trusted_address(host: str, trusted: list[dict], resolve=None) -> str | None:
    """The one address to connect to when `host` is a listed device, else None (the destination stays refused).
    A literal must be listed. A name must be listed and every answer must be its recorded address or a listed IP.
    SBX settings: an answer no entry could ever hold (public, loopback, link-local) isn't counted, since an mDNS name
    such as nas.local answers its IPv6 link-local address too; any other answer still refuses the name, and the
    connection still goes only to a pinned or listed address."""
    name = host.strip("[]").lower()
    resolve = resolve or socket.getaddrinfo
    listed = {e["address"] for e in trusted}
    try:
        literal = str(_ip(name))
    except ValueError:
        literal = None
    if literal is not None:
        return literal if literal in listed else None
    pinned = {e["address"] for e in trusted if e.get("host") == name}
    if not pinned:
        return None
    try:
        answers = {str(_ip(info[4][0])) for info in resolve(name, None)}
        answers = {a for a in answers if _private(a)}
    except (OSError, ValueError):
        return None
    if not answers or not answers <= (pinned | listed):
        return None
    return sorted(answers & pinned or answers)[0]


def _dial(address: str, port: int):
    """A trusted device's connection (a seam: tests stand the device in on loopback)."""
    return asyncio.open_connection(address, port)


async def _trusted() -> list[dict]:
    try:
        from server.db import session as db_session
        from server.services import settings_service
        async with db_session.AsyncSessionLocal() as db:
            return parse_trusted(await settings_service.sandbox_trusted_devices(db))
    except Exception:  # noqa: BLE001 — a setting that can't be read trusts nothing
        return []


# ── what the proxy refused while a command ran (SBX settings: the LAN card) ──
# The tool loop watches the proxy while one run_command call runs, and trusted_devices.offer turns a LAN device it
# refused meanwhile into a card. The proxy can't tell which command a connection came from (it takes no credentials),
# so a refusal reaches every watch open at that moment: a command running beside another may see the other's, which is
# why a card is offered only when a single device was refused. A watch only collects names; it trusts nothing.

class _Watch:
    __slots__ = ("hosts", "__weakref__")

    def __init__(self):
        self.hosts: list[str] = []


_watches: weakref.WeakSet[_Watch] = weakref.WeakSet()
_WATCHED = 8         # hosts kept per watch


def watch() -> _Watch:
    w = _Watch()
    _watches.add(w)
    return w


def unwatch(w: _Watch | None) -> list[str]:
    """The hosts the proxy refused while `w` was open, and `w` closed. A watch its command dropped (a stop) goes with
    it: the set holds it weakly."""
    if w is None:
        return []
    _watches.discard(w)
    return list(w.hosts)


def _note_refused(host: str) -> None:
    name = host.strip("[]").lower()
    for w in list(_watches):
        if name not in w.hosts and len(w.hosts) < _WATCHED:
            w.hosts.append(name)


# ── the proxy ────────────────────────────────────────────────────────────────

# What the proxy answers when it won't carry a request: a fixed status and reason, sent again as a short text body
# for a client that shows the body (curl without -f). Never a host, an address, a URL or a setting's value.
# Only a destination the sandbox keeps closed is a 403, so a 403 from this proxy is always the sandbox's: curl and git
# print only the code (#668 ruling). `command_sandbox._PROXY_REFUSED` reads DENIED's reason.
DENIED = (403, "Forbidden by Arslan's sandbox: local or non-public destination")
#: NET-a: a site this conversation saw only in outside content (`net_policy.admits`). A 403 too, so curl's and git's
#: code-only refusal still reads as the sandbox's; the run's note names the site.
OUTSIDE_ONLY = (403, "Forbidden by Arslan's sandbox: a site seen only in outside content this conversation read")
#: v0.1.69: a site nobody approved, whoever wrote it into the command.
NOT_APPROVED = (403, "Forbidden by Arslan's sandbox: a site the user hasn't named, listed or allowed")
#: #1104 review: a command Arslan couldn't read reaches only approved sites, outside content or not.
UNREAD_REFUSED = (403, "Forbidden by Arslan's sandbox: a command Arslan couldn't read reaches only sites the user approved "
                       "and a few built-in download hosts")
#: v0.1.69: a built-in site the user is asked about because the work folder holds a sign-in for it. Without the folder's
#: name or path: this line goes to the command.
SIGN_IN_REFUSED = (403, "Forbidden by Arslan's sandbox: the working folder holds or may hold a sign-in for this site, and the "
                        "user hasn't allowed the site there")
#: v0.1.69: a port that isn't a web port, of a site nobody approved at that port (`net_policy.at_port`).
PORT_REFUSED = (403, "Forbidden by Arslan's sandbox: nobody approved this site at this port")
#: NET-a: no running command's token (none, an unknown one, one whose command ended, or another run's: F1). With its
#: challenge, so a client that sends credentials only when asked (git's default, curl --proxy-anyauth) sends them.
NO_TOKEN = (407, "Proxy Authentication Required by Arslan's sandbox proxy")
BAD_REQUEST = (400, "Bad Request: Arslan's sandbox proxy takes CONNECT and absolute plain-http requests")
#: E16 review N3: a public IP address written another way (a trailing dot, a scope id), refused for its spelling alone
#: (`net_pin._RespelledLiteral`). A 400, not DENIED: the destination isn't closed, and the plain form goes through.
RESPELLED = (400, "Bad Request: Arslan's sandbox proxy takes an IP address only in its plain form")
UNREACHABLE = (502, "Bad Gateway: Arslan's sandbox proxy could not resolve or reach the destination")
BUSY = (503, "Service Unavailable: Arslan's sandbox proxy has too many open connections")
_BASIC = re.compile(r"(?im)^proxy-authorization:[ \t]*basic[ \t]+([A-Za-z0-9+/=]+)[ \t]*\r?$")


def proxy_url(port: int, token: str | None) -> str:
    """The proxy address a run is told (NET-a): its token as the user, with a password, since git asks a credential
    helper for a proxy password it isn't given, and urllib and Node's fetch send no credentials without one. With no
    token, the bare address, which the proxy answers with its 407."""
    return f"http://{token}:sandbox@127.0.0.1:{port}" if token else f"http://127.0.0.1:{port}"


def _token(headers: str) -> str | None:
    """The token of a run's proxy address (`proxy_url`): the user part of the request's Basic credentials."""
    found = _BASIC.search(headers)
    if found is None:
        return None
    try:
        return base64.b64decode(found[1], validate=True).decode("latin-1").partition(":")[0] or None
    except ValueError:                                   # binascii.Error is one
        return None


class _Refused(Exception):
    def __init__(self, why: str, answer: tuple[int, str] = BAD_REQUEST):
        super().__init__(why)
        self.answer = answer


class _LeadingZero(_BlockedHost):
    """An address written with a leading zero (`net_policy.leading_zero`): which one it is depends on the reader, so it may
    be a local one, and is refused as such."""


class _Unread(_Refused):
    """#1104 audit follow-up: a tunnel held to its site's name, closed for `case` (`net_policy.UNREAD_CLOSED`)."""
    def __init__(self, case: str):
        super().__init__(f"a tunnel held to its site's name: {case}")
        self.case = case


def _answer(exc: Exception) -> tuple[int, str]:
    if isinstance(exc, _Refused):
        return exc.answer
    if isinstance(exc, (_Unresolvable, OSError)):           # TimeoutError is an OSError
        return UNREACHABLE
    if isinstance(exc, _InvalidHost):
        return BAD_REQUEST
    if isinstance(exc, _RespelledLiteral):
        return RESPELLED
    if isinstance(exc, _BlockedHost):                       # a local name, a non-public answer, fake-IP off :443
        return DENIED
    return BAD_REQUEST                                      # an unreadable request: a bad value, a short or long head


def _refusal(answer: tuple[int, str]) -> bytes:
    status, reason = answer
    body = f"{reason}\n".encode("ascii")
    challenge = 'Proxy-Authenticate: Basic realm="Arslan sandbox"\r\n' if status == 407 else ""
    return (f"HTTP/1.1 {status} {reason}\r\n{challenge}Content-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n").encode("ascii") + body


def _authority(text: str, default: int | None) -> tuple[str, int]:
    match = re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.\-]+)(?::(\d{1,5}))?", text)
    if not match or (match[2] is None and default is None):
        raise _Refused("bad authority")
    port = int(match[2]) if match[2] is not None else default
    if not 1 <= port <= 65535:
        raise _Refused("bad port")
    return match[1], port


class LocalProxy:
    def __init__(self):
        self.server = None
        self.port: int | None = None
        self.tasks: set[asyncio.Task] = set()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=_HEADER_LIMIT)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()
            with suppress(Exception):
                await self.server.wait_closed()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _open(self, host: str, port: int, first: bytes | None):
        """A stream to host:port, direct to its one checked public address, or through the system proxy, by name
        only for a tunnel to :443 and at the checked address otherwise.
        `first` is sent before the relay starts: a forwarded request's head, which also marks it plain http.
        A tunnel is checked as https (net_pin lets a fake-IP name through only for https on port 443)."""
        name = host.strip("[]").lower()
        url = f"{'http' if first else 'https'}://{host}:{port}/"
        device = None if _is_public_literal(name) else await within(
            asyncio.to_thread(trusted_address, name, await _trusted()), 5)    # DNS off the loop
        try:
            chain = None if device is not None else browser_proxy._upstream_proxy(name)
        except ValueError:                                   # a system proxy setting it can't use: nothing goes
            raise _Refused("the system proxy setting is unusable", UNREACHABLE) from None
        if device is not None:
            # A device the user trusts, at its pinned address, directly (a system proxy can't reach the LAN).
            remote, upstream = await within(_dial(device, port), 8, dispose=close_connection)
        elif chain is not None:
            if first is None and port == 443:
                # E16: the system proxy reaches the name, so this Mac's answer isn't judged (or looked up): a local
                # name and a non-public or respelled literal are still refused, from the text alone (no DNS).
                _judge_proxied_name(url)
                target = f"{host}:{port}"
                browser_proxy._warn_once(("sandbox delegated", chain.host, chain.port),
                                         "sandbox proxy: tunnels to port 443 go through the system proxy %s:%s by "
                                         "name; it resolves each name, so the address check is delegated there",
                                         chain.host, chain.port)
            else:
                ip, _, pinned = await within(asyncio.to_thread(_resolve_pinned, url), 5)
                target = f"[{ip}]:{pinned}" if ":" in ip else f"{ip}:{pinned}"
            remote, upstream = await within(asyncio.open_connection(chain.host, chain.port), 8,
                                            dispose=close_connection)
            lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
            if chain.auth:
                lines.append(f"Proxy-Authorization: {chain.auth}")
            upstream.write(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            await upstream.drain()
            try:
                head = await within(remote.readuntil(b"\r\n\r\n"), 8)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                head = b""                                   # it closed, or sent no HTTP head
            if not re.match(rb"HTTP/1\.[01] 200\b", head):
                upstream.close()
                raise _Refused("the upstream proxy refused", UNREACHABLE)
        else:
            ip, _, pinned = await within(asyncio.to_thread(_resolve_pinned, url), 5)
            remote, upstream = await within(asyncio.open_connection(ip, pinned), 8, dispose=close_connection)
            _refuse_a_connection_to_this_mac(upstream)
        logger.info("sandbox proxy: %s:%s", name, port)
        if first:
            upstream.write(first)
            await upstream.drain()
        return remote, upstream

    @staticmethod
    async def _judged(run, host: str, port: int = 443, scheme: str = "https") -> str | None:
        """NET-a: the run's judgement of `host`, before this proxy's own checks (`_open`), which still run after it.
        Returns what let it through, for the run's record alone (`net_policy.note_reached`). v0.1.69: an address
        written with a leading zero is refused before it, since what is judged, and named on a card, may be another
        address than the one connected to; and a site is asked about only where a yes would open it (`reachable`)."""
        if net_policy.leading_zero(host):
            raise _LeadingZero(f"{host} is an address with a leading zero")
        why: list[str | None] = []

        async def reachable(look_up: bool) -> None:
            if look_up:
                await within(asyncio.to_thread(_resolve_pinned, f"{scheme}://{host}:{port}/"), 5)   # as `_open` will
            elif await net_policy.only_https(scheme, host, port):
                raise _FakeIpOnlyHttps(f"{host} at a stand-in address, and not by https on port 443")
        if not await net_policy.admits(run, host, port, why=why, reachable=reachable):
            raise _Refused("a site nobody approved", PORT_REFUSED if port not in net_policy.WEB_PORTS else
                           SIGN_IN_REFUSED if net_policy.refused_for_a_sign_in(run, host) else
                           UNREAD_REFUSED if run.unread else
                           OUTSIDE_ONLY if net_policy.outside(host, run.conversation_id, turn_seen=run.seen()) else
                           NOT_APPROVED)
        return why[0] if why else None

    async def _copy(self, reader, writer, last: list[float]):
        """One direction. `last` is the connection's one idle clock, shared by both directions: a tunnel
        is idle only when neither side has sent anything for `_IDLE_S` (6a delta review)."""
        loop = asyncio.get_running_loop()
        while True:
            left = _IDLE_S - (loop.time() - last[0])
            if left <= 0:
                raise TimeoutError("idle")
            try:
                block = await within(reader.read(65536), left)
            except TimeoutError:
                continue                                     # the loop's check decides
            if not block:
                break
            last[0] = loop.time()
            writer.write(block)
            # A peer that stops reading would hold drain() forever, and with it a slot (6a delta review):
            # it gets the same idle time to take the block.
            await within(writer.drain(), _IDLE_S)
        with suppress(OSError):
            writer.write_eof()

    async def _accept(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        upstream = None
        relays = []
        established = False
        host = None
        run = None
        try:
            if len(self.tasks) > _CONNECTIONS:
                raise _Refused("too many connections", BUSY)
            async with asyncio.timeout(30):
                raw = await reader.readuntil(b"\r\n\r\n")
                line, _, headers = raw.decode("latin-1").partition("\r\n")
                parts = line.split(" ")
                if len(parts) != 3 or not re.fullmatch(r"HTTP/1\.[01]", parts[2]):
                    raise _Refused("bad request line")
                method, target, _version = parts
                run = net_policy.run_for(_token(headers))          # NET-a: whose connection this is
                if run is None:
                    raise _Refused("no running command's token", NO_TOKEN)
                run.connections.add(task)                          # F2: it ends with its run, at any stage
                if not await net_policy.owns(run, writer.get_extra_info("peername"),
                                             writer.get_extra_info("sockname")):
                    raise _Refused("another run's token", NO_TOKEN)    # F1: its token, but not its process
                if method == "CONNECT":
                    host, port = _authority(target, None)
                    by = await self._judged(run, host, port)
                    held = net_policy.held(run, host, port)
                    remote, upstream = await self._open(host, port, None)
                    net_policy.note_reached(run, host, port, by)  # beta.4 (item 7): its output came from the network
                    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await writer.drain()
                    if held:
                        # v0.1.66 (#1104 review): a command Arslan can't read names in its TLS hello the site it
                        # was judged for, so a CDN in front of an allowed host isn't asked for another (fronting by
                        # SNI). The Host header inside TLS can't be read here: named in SECURITY.md (U1).
                        # v0.1.69: one Arslan reads does too, on a built-in site. There the
                        # extension that can hide a name passes, since Chromium sends it always: SECURITY.md says so.
                        established = True                        # past the 200: no HTTP refusal into the tunnel
                        try:
                            record, name = await within(_client_hello(reader, hidden=not run.unread), 10)
                            if not _same_host(name, host):
                                raise _Unread("another host")
                        except _Unread as exc:            # #1104 audit: the run's note names the case
                            net_policy.note_closed(run, host, exc.case)
                            raise
                        upstream.write(record)
                        await upstream.drain()
                else:
                    url = urlsplit(target)
                    if url.scheme != "http" or not url.netloc or "@" in url.netloc:
                        raise _Refused("only absolute http:// requests are forwarded")
                    host, port = _authority(url.netloc, 80)
                    by = await self._judged(run, host, port, "http")
                    held = net_policy.held(run, host)          # plain http at any port
                    named = [h.split(":", 1)[1].strip() for h in headers.split("\r\n") if re.match(r"(?i)host\s*:", h)]
                    if held and (len(named) != 1 or not _same_host(named[0].rsplit(":", 1)[0]
                                                                   if not named[0].startswith("[") else
                                                                   named[0], host)):
                        net_policy.note_closed(run, host, "host header")
                        raise _Refused("a Host header for another site than the one asked for")
                    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
                    kept = [h for h in headers.split("\r\n") if h and not re.match(
                        r"(?i)(proxy-[\w-]*|connection|keep-alive)\s*:", h)]
                    head = "\r\n".join([f"{method} {path} HTTP/1.1", *kept, "Connection: close"]) + "\r\n\r\n"
                    try:
                        body = await within(_one_body(reader, kept), 30) if held else None
                    except _Refused:
                        net_policy.note_closed(run, host, "body")
                        raise
                    remote, upstream = await self._open(host, port, head.encode("latin-1"))
                    net_policy.note_reached(run, host, port, by)  # beta.4 (item 7)
                    if body is not None:
                        # #1104 review round 2: one request for a connection held to its site's name, then nothing
                        # more from it, whatever the upstream does with Connection: close (no pipelined second Host)
                        upstream.write(body)
                        await upstream.drain()
                        with suppress(OSError):
                            upstream.write_eof()
                established = True
            last = [asyncio.get_running_loop().time()]
            one_request = method != "CONNECT" and held
            relays = [asyncio.create_task(asyncio.sleep(0) if one_request else self._copy(reader, upstream, last)),
                      asyncio.create_task(self._copy(remote, writer, last))]
            # The connection ends when the server's side ends, or when either side fails or goes idle; a
            # client that only half-closes keeps getting the reply.
            done, _ = await asyncio.wait(relays, return_when=asyncio.FIRST_COMPLETED)
            if relays[1] not in done and relays[0].exception() is None:
                done, _ = await asyncio.wait([relays[1]])
            for finished in done:
                finished.result()
        except (_Refused, _BlockedHost, ValueError, UnicodeError, OSError, TimeoutError,
                asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
            if not established:
                answer = _answer(exc)
                if answer is DENIED and host:
                    case = ("fake_ip" if isinstance(exc, _FakeIpOnlyHttps) else
                            "leading_zero" if isinstance(exc, _LeadingZero) else "local")
                    net_policy.note_denied(run, host, case)         # beta.4: for its note
                    if case == "local":                             # a public name behind a fake-IP TUN is no device
                        _note_refused(host)
                with suppress(OSError):
                    writer.write(_refusal(answer))
                    await writer.drain()
        finally:
            if run is not None:
                run.connections.discard(task)
            for relay in relays:
                relay.cancel()
            await asyncio.gather(*relays, return_exceptions=True)
            for stream in (upstream, writer):
                if stream is not None:
                    stream.close()
                    with suppress(OSError, asyncio.CancelledError, TimeoutError):
                        await within(stream.wait_closed(), 1)
            self.tasks.discard(task)


# ── one proxy per server ─────────────────────────────────────────────────────

_proxy: LocalProxy | None = None
_loop: asyncio.AbstractEventLoop | None = None
_starting: asyncio.Lock | None = None


async def port() -> int | None:
    """The running proxy's port, started on first use. None when it can't listen: the run is then offline. So it is too
    when the proxy had to move while a command Arslan can't read runs with network: that one's profile was made with the
    ports there were, so Arslan opens no other for a command meanwhile (`background_tasks.BESIDE_UNREAD`)."""
    global _proxy, _loop, _starting
    loop = asyncio.get_running_loop()
    if _loop is not loop:
        _proxy, _loop, _starting = None, loop, asyncio.Lock()
    async with _starting:
        taken = await asyncio.to_thread(lambda: system_loopback_ports(system_proxies() or ()))
        if _proxy is not None and _proxy.port in taken:
            if net_policy.unread_runs():
                return None
            await _proxy.close()                 # a system proxy now has its number: move (excluded_ports)
            _proxy = None
        for _ in range(_PICKS):
            if _proxy is not None:
                break
            candidate = LocalProxy()
            try:
                await candidate.start()
            except OSError as exc:
                logger.warning("sandbox proxy: can't listen (%s); sandboxed commands run offline", exc)
                return None
            if candidate.port in taken:
                await candidate.close()
                continue
            _proxy = candidate
        return None if _proxy is None else _proxy.port


#: Why, as the model is told.
HELD = ("the Mac's proxy settings now name the port of Arslan's own proxy, which can't move to another while a command "
        "Arslan can't fully read is running, in this conversation or another")
HELD_NOTE = (f"ran offline in the sandbox: {HELD}, so the command had no network. A network error in its output is that, "
             "not the site. Run it again when that one has ended.")


def held() -> bool:
    """Asked right after `port()` gave None: whether the proxy runs and only couldn't move."""
    return _proxy is not None and _loop is asyncio.get_running_loop()


async def shutdown() -> None:
    global _proxy
    if _proxy is not None and _loop is asyncio.get_running_loop():
        await _proxy.close()
    _proxy = None


def _reset_for_tests() -> None:
    global _proxy, _loop, _starting
    _proxy = _loop = _starting = None


# ── v0.1.66 (#1104 review, round 3): what a connection held to its site's name names, read before it is relayed ───
#
# Parsed strictly and refused unless understood whole (P3 after two max rounds): the ClientHello must be the first TLS
# record entire, every length must add up exactly, and any extension that hides the name (ECH, ESNI) is refused.
# Nothing is reassembled: a ClientHello split across records, which TLS allows, is refused rather than read.

_TLS_RECORD_MAX = 1 << 14
_HIDDEN_NAME = frozenset({0xFE0D, 0xFFCE})                # encrypted_client_hello, the ESNI draft's


async def _client_hello(reader, *, hidden: bool = False) -> tuple[bytes, str]:
    """The client's first TLS record and the one host name its ClientHello asks for. `_Unread` when that record isn't
    a TLS handshake ("not tls") or one whole ClientHello naming exactly one host with nothing hidden (`_hello_read`;
    with `hidden`, a hidden name beside the one it shows passes)."""
    head = await reader.readexactly(5)
    if head[0] != 0x16 or head[1] != 0x03:
        raise _Unread("not tls")
    length = int.from_bytes(head[3:5], "big")
    if not 4 <= length <= _TLS_RECORD_MAX:
        raise _Unread("unreadable")
    record = head + await reader.readexactly(length)
    return record, _hello_read(record[5:], hidden=hidden)


def _hello_name(body: bytes) -> str | None:
    """`_hello_read`'s name, or None for anything it refuses."""
    try:
        return _hello_read(body)
    except _Unread:
        return None


def _hello_read(body: bytes, *, hidden: bool = False) -> str:
    """The server name of a ClientHello handshake message that is `body` exactly (no more, no less), read with every
    length checked. `_Unread("ech")` when an extension can hide a name (not with `hidden`), `_Unread("unreadable")` for
    anything else."""
    def take(at: int, size: int) -> tuple[bytes, int]:
        if size < 0 or at + size > len(body):
            raise ValueError("short")
        return body[at:at + size], at + size

    def number(at: int, size: int) -> tuple[int, int]:
        raw, at = take(at, size)
        return int.from_bytes(raw, "big"), at
    try:
        kind, at = number(0, 1)
        size, at = number(at, 3)
        if kind != 0x01 or size != len(body) - 4:
            raise _Unread("unreadable")                    # not a ClientHello, or not all of it in this record
        _, at = take(at, 2 + 32)                          # version, random
        sid, at = number(at, 1)
        if sid > 32:
            raise _Unread("unreadable")
        _, at = take(at, sid)
        suites, at = number(at, 2)
        if suites < 2 or suites % 2:
            raise _Unread("unreadable")
        _, at = take(at, suites)
        methods, at = number(at, 1)
        if methods < 1:
            raise _Unread("unreadable")
        _, at = take(at, methods)
        total, at = number(at, 2)
        if at + total != len(body):
            raise _Unread("unreadable")                    # extensions must end exactly where the message does
        names, seen = [], set()
        while at < len(body):
            ext, at = number(at, 2)
            ext_size, at = number(at, 2)
            data, at = take(at, ext_size)
            if ext in _HIDDEN_NAME and not hidden:
                raise _Unread("ech")
            if ext in seen:
                raise _Unread("unreadable")
            seen.add(ext)
            if ext == 0:
                listed = int.from_bytes(data[:2], "big") if len(data) >= 2 else -1
                if listed != len(data) - 2:
                    raise _Unread("unreadable")
                where = 2
                while where < len(data):
                    if where + 3 > len(data) or data[where] != 0:
                        raise _Unread("unreadable")
                    name_size = int.from_bytes(data[where + 1:where + 3], "big")
                    if where + 3 + name_size > len(data) or name_size == 0:
                        raise _Unread("unreadable")
                    names.append(data[where + 3:where + 3 + name_size])
                    where += 3 + name_size
        if len(names) != 1:
            raise _Unread("unreadable")
        name = names[0].decode("ascii")
        if not name or not all(c.isalnum() or c in "-." for c in name):
            raise _Unread("unreadable")
        return name
    except (ValueError, UnicodeDecodeError):
        raise _Unread("unreadable") from None


async def _one_body(reader, headers: list[str]) -> bytes:
    """The body of the one plain-HTTP request an unread command's connection forwards: exactly `Content-Length` bytes
    (none without one). A chunked or otherwise framed body is refused: its end can't be known without reading it."""
    framing = [h.split(":", 1)[1].strip() for h in headers if re.match(r"(?i)(content-length|transfer-encoding)\s*:", h)]
    lengths = [h.split(":", 1)[1].strip() for h in headers if re.match(r"(?i)content-length\s*:", h)]
    if len(framing) != len(lengths) or len(lengths) > 1 or (lengths and not lengths[0].isdigit()):
        raise _Refused("a request body this proxy can't frame")
    size = int(lengths[0]) if lengths else 0
    if size > 1 << 24:
        raise _Refused("a request body too large to forward whole")
    return await reader.readexactly(size) if size else b""


def _same_host(named: str | None, host: str) -> bool:
    """Whether a name the client sent is the host the connection was judged for, as `net_policy.normalize` writes
    both (an address in brackets as itself)."""
    if not named:
        return False
    one, two = net_policy.normalize(named.strip("[]")), net_policy.normalize(host.strip("[]"))
    return one is not None and one == two
