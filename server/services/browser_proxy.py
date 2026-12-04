"""Per-visit HTTPS CONNECT tunnel: public destinations only, no TLS interception.

Connecting directly, the tunnel connects to the address it validated: the name is resolved
once, every answer must pass `net_pin`, and the connection goes to that address. That address
is public, except on a Mac whose DNS is fake-IP (a TUN-mode proxy, 0.1.61): there it is the
name's stand-in in 198.18.0.0/15, which the TUN maps back to the name and routes, so the TUN
decides the real destination. The tunnel only ever asks for https on port 443, the one request
`net_pin` lets a faked name make, and TLS, checked by Chromium against the real name, bounds
who can answer. With a system HTTPS proxy set (0.1.61; see `_upstream_proxy` for which settings
count) the destination check still runs first,
and the proxy then connects BY NAME, so the pinning is the proxy's and not ours (see the last
paragraph).

Chromium's trusted network service is configured to route page requests here;
scripts, QUIC and proxy bypasses are disabled by the preview service. This is
NOT kernel-enforced egress isolation for the Node/Chromium parent processes.
TLS remains end-to-end and certificate validation stays enabled in Chromium.
This is a destination boundary, not HTTP-method filtering or a filesystem jail.

With a system HTTPS proxy set (0.1.61: the "Secure Web Proxy" setting, or HTTPS_PROXY or
ALL_PROXY, with an http:// address; a Web Proxy (HTTP)-only setting, SOCKS or PAC goes
direct), the tunnel chains through it BY NAME: the proxy
resolves and connects, which is where fake-IP DNS lives, and dialling a fake address
ourselves only works under a TUN. The destination check still runs first, so a local
name or a real private answer is refused before the proxy is asked. The proxy then resolves
the name itself, so "resolve once, connect to that address" is delegated to it, and a
warning says so (once per proxy per 10 minutes; each name at DEBUG, so a page that mints
fresh names cannot flood the log). Credentials in the proxy URL go out as
`Proxy-Authorization: Basic` on the CONNECT and are never logged.

v0.1.66 (#1149 review): the tunnel serves only its own browser's processes. Its port is a fresh loopback port, and
since the user's decision on #1104 every command in the sandbox reaches loopback, minus the ports Arslan listened on
when it started; a tunnel opened later isn't among them. A process a command left running could find the port and
reach any public site through it, past the proxy's check of the sites a command may reach. So a connection is served
only when its client end is held by a process of the browser the tunnel was opened for (`root`, the process Arslan
started for it, and its descendants: `peer_process.held`, the check Arslan's sandbox proxy makes of a command's
connections). Until the browser is named every connection is refused.

The follow-up (#1149 round 3): the process table that check reads is kept a moment (`_KEEP`), to refuse with only,
while no process started or ended since (#1154 review). Checks run one at a time, and past `_WAITING` waiting checks a
connection is refused unchecked, so a flood can't fill the server's thread pool. A flood that keeps starting processes
(a fork loop) still costs about one table read per refused connection (#1154 review round 2; a follow-up issue), and
can crowd out the browser's own connections while it lasts: that is a page that fails, not a way out.
"""
from __future__ import annotations

import asyncio
import base64
import json
from contextlib import contextmanager, suppress
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import time
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

from server.registry import net_pin
from server.registry.net_pin import _BlockedHost, _resolve_pinned
from arslan.aio import close_connection, within

logger = logging.getLogger(__name__)

#: Each warning is said at most once per key per this many seconds: one page makes dozens of
#: tunnels, and each would say the same thing. A key names a proxy, never a destination ...
_WARN_EVERY = 600.0
#: ... and the table remembers at most this many keys, so a long-lived server cannot grow
#: without bound.
_WARN_KEYS = 256
#: key -> time.monotonic() of its last warning. Module state, so tests that look at the log
#: reset it.
_warned: dict[tuple, float] = {}


def _warn_once(key: tuple, message: str, *args) -> None:
    """Log a warning at most once per `key` per 10 minutes: a bounded table, purged of stale
    keys when it fills, then cleared. Keys name the proxy and what happened, never the
    destination, so a page that mints fresh names cannot multiply them (net_pin keys its own
    delegation warnings by path for the same reason)."""
    now = time.monotonic()
    last = _warned.get(key)
    if last is not None and now - last < _WARN_EVERY:
        return
    if len(_warned) >= _WARN_KEYS:
        for stale, then in list(_warned.items()):
            if now - then >= _WARN_EVERY:
                _warned.pop(stale, None)
        if len(_warned) >= _WARN_KEYS:
            _warned.clear()
    _warned[key] = now
    logger.warning(message, *args)


def validate_url(url: str) -> str:
    if len(url) > 4000 or any(ord(c) < 33 for c in url) or "\\" in url:
        raise ValueError("Only public HTTPS URLs are supported")
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme == "https" and parsed.hostname and parsed.port in (None, 443)
                 and parsed.username is None and parsed.password is None)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Only public HTTPS URLs on port 443 are supported")
    return url


class _UpstreamProxy(NamedTuple):
    """Where to chain: the proxy's address, and the `Proxy-Authorization` value when its URL
    carried credentials. NOTE: `auth` IS the credentials (base64 hides nothing), so it is never
    logged, and `repr` leaves it out so that an accidental `%s` cannot print it."""
    host: str
    port: int
    auth: str | None = None

    def __repr__(self) -> str:
        return (f"_UpstreamProxy(host={self.host!r}, port={self.port!r}, "
                f"auth={'<hidden>' if self.auth else None})")


def _upstream_proxy(host: str) -> _UpstreamProxy | None:
    """The system or environment HTTPS proxy to chain through. Only plain http:// proxies
    speak CONNECT the way this tunnel does; anything else (socks, https) keeps the direct
    path. A user name in the proxy URL becomes `Proxy-Authorization: Basic`, read the way
    urllib reads it (percent-decoded, UTF-8).

    A value that cannot be parsed, has no scheme, has no host, names port 0, or has an '@'
    outside its netloc raises ValueError, which `_accept` answers with a refusal: a broken
    proxy setting is not a licence to go direct. Only a scheme that is there and is not http
    returns None (that proxy is not ours to speak to). `host` is the destination as the page
    wrote it, lower case and without brackets, for NO_PROXY and the system exception list; a
    trailing dot is kept (stripping it would change what those lists match).

    The error carries a fixed text, never the value or the parser's message, and is raised
    after the handler so that it is not chained to the parser's error either: both can quote
    the password (urlsplit's does for a netloc that normalises to something else), and a chain
    is printed by whatever reports it."""
    proxies = net_pin.getproxies()
    if not proxies:
        return None
    raw = proxies.get("https") or proxies.get("all")
    if not raw or net_pin.proxy_bypass(host):
        return None
    try:
        parsed = urlsplit(raw if "://" in raw else f"http://{raw}")
        if not parsed.scheme:
            # Nothing readable before the "://" (HTTPS_PROXY=$SCHEME://host:7899, SCHEME unset):
            # refused below like an unparsable value, not taken for somebody else's proxy.
            raise ValueError
        if parsed.scheme != "http":
            return None
        if "@" in raw and "@" not in parsed.netloc:
            # An '@' outside the netloc: `http://user:12345/word@proxy:8080` reads as host
            # "user", port 12345, a user name and the start of a password, which the log lines
            # would then print. Whatever was meant, this is not it: refused below.
            raise ValueError
        port = parsed.port
        if not parsed.hostname or port == 0:
            # HTTPS_PROXY=http://$UNSET_VARIABLE:7899 has no host, and port 0 is nobody's port:
            # both are broken settings, refused below like an unparsable one.
            raise ValueError
        auth = None
        if parsed.username or parsed.password:
            credentials = f"{unquote(parsed.username or '')}:{unquote(parsed.password or '')}"
            auth = "Basic " + base64.b64encode(credentials.encode()).decode("ascii")
    except ValueError:      # also UnicodeEncodeError: a byte the environment could not decode
        pass                # refused below, outside the handler (see the docstring)
    else:
        return _UpstreamProxy(parsed.hostname, 80 if port is None else port, auth)
    _warn_once(("malformed",), "browser tunnel: the system proxy setting is malformed; "
                               "every tunnel is refused until it is fixed")
    raise ValueError("The system proxy setting is malformed")


def _connect_request(host: str, proxy: _UpstreamProxy) -> bytes:
    lines = [f"CONNECT {host}:443 HTTP/1.1", f"Host: {host}:443"]
    if proxy.auth:
        lines.append(f"Proxy-Authorization: {proxy.auth}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


#: Whether this start of Arslan swept the launch folders an earlier one left (`_sweep`), and the thread that does.
_swept = False
_sweeper: threading.Thread | None = None
#: A launch folder younger than this may be another copy of Arslan's, starting, before its pid file is written.
_STARTING = 60.0


def _sweep(base: Path) -> None:
    """#1149 round 3: what an earlier start left in `base` (one killed with its browsers running, by SIGKILL, never ran
    `launch_folder`'s cleanup). A folder whose pid file names the live process that wrote it stays (a second copy of
    Arslan sharing this data folder, or a browser that outlived its Arslan): #1154 review P3-3, a process given that
    pid later (after a restart) started after the file was written, so its folder goes. One too young to have written
    its pid stays too; a link is removed, never followed. In a thread of its own (a leftover holds a browser profile,
    #1154 review P3-2). Best effort."""
    from server.services import peer_process
    now = time.time()
    for path in list(base.iterdir()):
        try:
            if path.is_symlink() or not path.is_dir():
                path.unlink()
                continue
            pidfile = path / "browser.pid"
            root = read_root(pidfile)
            if root is not None:
                began = peer_process.started_at(root)
                if began is not None and began <= os.lstat(pidfile).st_mtime + 2:
                    continue                     # the process that wrote it, still running
            elif now - path.stat().st_mtime < _STARTING:
                continue
            shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


@contextmanager
def launch_folder():
    """A fresh folder for a browser's launch files (its pid file, its settings), in Arslan's own data, which no command
    in the sandbox can write (#1149 round 2: in /tmp, a command whose work folder held /tmp could replace the pid with
    its own, or plant a link the unsandboxed /bin/sh wrote through). Private to this user; removed afterwards. The
    first one after Arslan starts sweeps what an earlier start left (`_sweep`)."""
    global _swept, _sweeper
    from server import config
    base = config.data_dir() / "browser_launch"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    held = os.lstat(base)
    # #1154 review P3-1: Arslan's own folder, never a link to another, and private
    if stat.S_ISLNK(held.st_mode) or not stat.S_ISDIR(held.st_mode) or held.st_uid != os.getuid():
        raise RuntimeError("The browser's launch folder in Arslan's data is not a folder of Arslan's own")
    if stat.S_IMODE(held.st_mode) != 0o700:
        os.chmod(base, 0o700)
    if not _swept:
        _swept = True
        _sweeper = threading.Thread(target=_sweep, args=(base,), name="browser-launch-sweep", daemon=True)
        _sweeper.start()
    folder = Path(tempfile.mkdtemp(dir=base))         # 0700
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


#: #1156: where a browser's Playwright MCP makes its control socket (`browser.bind()`, which every MCP 0.0.80 launch we
#: use calls) and records it, relative to the MCP's working folder, its launch folder (`mcp_place`). The socket's
#: absolute path there is longer than a Unix socket path may be (104 bytes on macOS), so it is bound by this relative
#: name and nothing may ever connect to it by its absolute path. These are Playwright's own settings
#: (`PWTEST_SOCKETS_DIR`, `PWTEST_SERVER_REGISTRY`), pinned with the runtime's version.
SOCKETS, REGISTRY = "s", "r"
#: A record's size cap: it names one endpoint.
_RECORD = 64 * 1024


def mcp_place(launch: Path) -> dict[str, str]:
    """The MCP's environment for its control socket: in `launch` (its working folder, which the caller sets), inside
    Arslan's data, where no command in the sandbox, none under Arslan's floor, no MCP server and no computation can
    reach it (#1156). Then `seal` takes its name."""
    return {"PWTEST_SOCKETS_DIR": SOCKETS, "PWTEST_SERVER_REGISTRY": str(launch / REGISTRY)}


class SocketLeft(RuntimeError):
    """A browser's control socket isn't where `mcp_place` put it, or couldn't be unnamed: the browser is stopped."""


def seal(launch: Path, *, first: bool = False) -> None:
    """#1156: take the name of every control socket the MCP bound in `launch`, so after this no actor reaches it by
    any name. Run once the browser is up (`first`: exactly one record, its socket there) and after every call (a
    relaunch binds again).

    The records are untrusted: each endpoint must resolve, by real path, to a name in a folder inside `launch` with no
    link on the way, and be a socket with one name (`st_nlink` 1: none was hard-linked in the window); it is unlinked
    through that folder, opened without following a link. Then `launch` holds no socket at all, which catches one no
    record names. Any of this failing raises `SocketLeft`: whatever goes wrong (a file that can't be read, a record
    with a NUL byte or nested past the parser's depth, #1158 audit P2-1), so every caller stops the browser."""
    try:
        _seal(os.path.realpath(launch), first)
    except SocketLeft:
        raise
    except Exception as exc:  # noqa: BLE001 — any failure is a socket that can't be shown to be gone
        raise SocketLeft(f"the browser's control socket can't be checked ({type(exc).__name__})") from exc


def _seal(base: str, first: bool) -> None:
    folder = os.path.join(base, REGISTRY)
    try:
        held = os.lstat(folder)
    except FileNotFoundError:
        held = None
    if held is not None and not stat.S_ISDIR(held.st_mode):
        raise SocketLeft("the browser's socket record isn't a folder")
    records = sorted(os.listdir(folder)) if held is not None else []
    if first and len(records) != 1:
        raise SocketLeft(f"the browser recorded {len(records)} control sockets, not one")
    for name in records:
        _unname(base, _endpoint(os.path.join(folder, name)), must_exist=first)
    for root, dirs, files in os.walk(base, onerror=_unlisted):    # a folder it can't list stops it (#1158 P3-4)
        for name in (*dirs, *files):
            try:
                mode = os.lstat(os.path.join(root, name)).st_mode
            except FileNotFoundError:                              # a temporary file Playwright removed meanwhile
                continue
            if stat.S_ISSOCK(mode):
                raise SocketLeft("a socket no record names is in the browser's launch folder")


def _unlisted(exc: OSError) -> None:
    raise exc


def _endpoint(record: str) -> str:
    fd = os.open(record, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SocketLeft("a socket record isn't a file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            endpoint = json.loads(stream.read(_RECORD)).get("endpoint")
    except (ValueError, AttributeError) as exc:
        raise SocketLeft("a socket record can't be read") from exc
    finally:
        os.close(fd)
    if not isinstance(endpoint, str) or not endpoint:
        raise SocketLeft("a socket record names no endpoint")
    return endpoint


def _unname(base: str, endpoint: str, *, must_exist: bool) -> None:
    path = os.path.normpath(os.path.join(base, endpoint))         # an absolute endpoint stays itself
    parent, name = os.path.split(path)
    if os.path.commonpath([base, parent]) != base or parent == base or os.path.realpath(parent) != parent:
        raise SocketLeft("the browser's control socket isn't in its launch folder")
    try:
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if must_exist:
            raise SocketLeft("the browser's control socket isn't where it was recorded") from None
        return
    try:
        try:
            held = os.lstat(name, dir_fd=fd)
        except FileNotFoundError:
            if must_exist:
                raise SocketLeft("the browser's control socket isn't where it was recorded") from None
            return                                                 # unnamed before (a record outlives its socket)
        if not stat.S_ISSOCK(held.st_mode) or held.st_nlink != 1:
            raise SocketLeft("the browser's control socket isn't a socket with one name")
        os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)


def recorded(command: list[str], pidfile: Path) -> list[str]:
    """`command`, started through /bin/sh, which first writes its own pid to `pidfile` and then becomes `command`
    (`exec` keeps the pid): for a launcher that doesn't say its process's pid (the MCP SDK's `stdio_client`). `set -C`
    (noclobber): a name already there, a link included, isn't written through, and the command doesn't start."""
    return ["/bin/sh", "-c", 'set -C && echo $$ > "$0" && exec "$@"', str(pidfile), *command]


def write_launch_file(path: Path, text: str) -> None:
    """A launch file (the preview's settings), created new and private: a name already there, a link included, isn't
    written through (FileExistsError). #1149 round 3: the launch folder is fresh, so this holds only if it isn't."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)


def read_root(pidfile: Path) -> int | None:
    """The pid `recorded` wrote, or None (nothing written, a link, or not a process Arslan could have started)."""
    try:
        fd = os.open(pidfile, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)     # a FIFO never blocks (P3-2)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    with os.fdopen(fd) as stream:
        text = stream.read(32).strip()
    return int(text) if text.isdigit() and int(text) > 1 else None


#: #1149 round 3: how long the tunnel keeps the process table it read (seconds). A kept table only refuses: a connection
#: it places in the browser is decided on a table read then (#1154 review: a process given a browser helper's pid
#: after the helper exited would otherwise pass for it), and it is kept only while no process started or ended since.
_KEEP = 1.0
#: Checks waiting at a tunnel, past which a connection is refused unchecked: they run one at a time.
_WAITING = 64
#: The tunnel's clock (a test sets it).
_clock = time.monotonic


class PublicTunnel:
    def __init__(self, *, byte_limit: int = 50 * 1024 * 1024, connection_limit: int = 32):
        #: The process Arslan started for this tunnel's browser and when it started (`serve`). Only its processes are
        #: served (#1149 review); until then, nothing is.
        self.root: int | None = None
        self.root_started: tuple[int, int] | None = None
        #: The process table last read, the pids there were then, and when (`_clock`); checks waiting, and the lock
        #: they take in turn.
        self._table: tuple[dict | None, frozenset | None, float] = (None, None, 0.0)
        self._waiting = 0
        self._checking = asyncio.Lock()
        self.byte_limit = byte_limit
        self.connection_limit = connection_limit
        self.bytes = 0
        self.connections = 0
        self.blocked = 0
        self.tasks: set[asyncio.Task] = set()
        self.server = None

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=8192)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *args):
        self.server.close()
        await self.server.wait_closed()
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def serve(self, root: int | None) -> None:
        """Name the browser this tunnel serves: the process Arslan started for it (None: nobody yet)."""
        from server.services import peer_process
        self.root = root
        self.root_started = None if root is None else peer_process.started(root)

    async def _from_its_browser(self, writer) -> bool:
        """#1149 review: whether this connection's client end is held by a process of this tunnel's browser. Round 2:
        while that process is the one named, not another given its pid after it exited (its start time)."""
        root, began = self.root, self.root_started
        if root is None or began is None or self._waiting >= _WAITING:
            return False
        self._waiting += 1
        try:
            async with self._checking:      # one at a time: a flood waits here, not in the server's threads
                return await asyncio.to_thread(self._check, root, began, writer.get_extra_info("peername"),
                                               writer.get_extra_info("sockname"))
        finally:
            self._waiting -= 1

    def _check(self, root: int, began: tuple[int, int], client, server) -> bool:
        """In a thread, under `_checking`. The root's start time is read each time. A kept table refuses a connection
        it doesn't place in the browser while it is under `_KEEP` old and no process started or ended since (a new
        browser process is read at once); any other connection is decided on a table read now (#1154 review)."""
        from server.services import peer_process
        if peer_process.started(root) != began:
            return False
        now = _clock()
        procs, listing, read_at = self._table
        if (procs is not None and now - read_at < _KEEP and self._pids() == listing
                and not peer_process.held(root, client, server, table=procs)):
            return False
        return peer_process.held(root, client, server, table=self._read(now))

    @staticmethod
    def _pids() -> frozenset | None:
        from server.services import peer_process
        try:
            return peer_process.pids()
        except Exception:  # noqa: BLE001 — unknown: the table is read again
            return None

    def _read(self, now: float) -> dict:
        """The process table, read now and kept; what can't be read holds nothing (an empty table: refused)."""
        from server.services import peer_process
        listing = self._pids()
        try:
            procs = peer_process.table()
        except Exception as exc:  # noqa: BLE001 — refused, as `peer_process.held` refuses what it can't read
            logger.warning("browser tunnel: can't read the process table (%s); the connection is refused", exc)
            procs, listing = {}, None
        self._table = (procs, listing, now)
        return procs

    async def _copy(self, reader, writer):
        while block := await reader.read(16384):
            self.bytes += len(block)
            if self.bytes > self.byte_limit:
                raise ValueError("Page transfer budget exhausted")
            writer.write(block)
            await writer.drain()

    async def _accept(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        upstream = None
        relays = []
        established = False
        try:
            if not await self._from_its_browser(writer):        # first: a refusal spends no budget (round 2)
                raise ValueError("Not this tunnel's browser")
            self.connections += 1
            if self.connections > self.connection_limit or self.bytes >= self.byte_limit:
                raise ValueError("Page connection budget exhausted")
            async with asyncio.timeout(40):
                raw = await reader.readuntil(b"\r\n\r\n")
                if len(raw) > 8192:
                    raise ValueError("Oversized proxy header")
                first = raw.split(b"\r\n", 1)[0].decode("ascii")
                match = re.fullmatch(r"CONNECT ([A-Za-z0-9.\-\[\]:]+):443 HTTP/1\.[01]", first)
                if not match:
                    raise ValueError("Only HTTPS tunnels to port 443 are allowed")
                host = match[1]
                url = validate_url(f"https://{host}:443/")
                name = host.strip("[]").lower()
                chain = _upstream_proxy(name)
                if chain is not None:
                    net_pin._refuse_respelled_literal(url)      # it leaves as spelled: #1148's check (F2)
                    # The proxy resolves and connects; we still refuse a local name or a real
                    # private answer first (fake-IP answers pass: via_proxy).
                    await within(
                        asyncio.to_thread(_resolve_pinned, url, via_proxy=True), 5)
                    # Keyed by the proxy, never the destination: a page can mint a fresh name
                    # for every tunnel, and each would be a WARNING. The name goes to DEBUG.
                    logger.debug("browser tunnel: %s via the system proxy %s:%s",
                                 name, chain.host, chain.port)
                    _warn_once(("delegated", chain.host, chain.port),
                               "browser tunnel: tunnels go through the system proxy %s:%s, which "
                               "resolves each name; rebinding protection is delegated there "
                               "(each name is logged at DEBUG)", chain.host, chain.port)
                    try:
                        remote, upstream = await within(
                            asyncio.open_connection(chain.host, chain.port), 8, dispose=close_connection)
                        upstream.write(_connect_request(host, chain))
                        await upstream.drain()
                        head = await within(remote.readuntil(b"\r\n\r\n"), 8)
                    except (OSError, TimeoutError, asyncio.IncompleteReadError,
                            asyncio.LimitOverrunError) as exc:
                        _warn_once(("unreachable", chain.host, chain.port),
                                   "browser tunnel: upstream proxy %s:%s unreachable (%s)",
                                   chain.host, chain.port, type(exc).__name__)
                        raise
                    if not re.match(rb"HTTP/1\.[01] 200\b", head):
                        status = re.match(rb"HTTP/1\.[01] (\d{3})\b", head)
                        what = f"HTTP {status[1].decode('ascii')}" if status else "a non-HTTP reply"
                        logger.debug("browser tunnel: upstream proxy %s:%s refused the tunnel "
                                     "to %s (%s)", chain.host, chain.port, name, what)
                        _warn_once(("refused", chain.host, chain.port, what),
                                   "browser tunnel: upstream proxy %s:%s refused a tunnel (%s); "
                                   "each refused name is logged at DEBUG",
                                   chain.host, chain.port, what)
                        raise ValueError("The upstream proxy refused the tunnel")
                else:
                    # Resolver rejects EVERY non-public answer. Connect by IP, never resolve twice.
                    ip, _, port = await within(asyncio.to_thread(_resolve_pinned, url), 5)
                    remote, upstream = await within(asyncio.open_connection(ip, port), 8,
                                                    dispose=close_connection)
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                established = True
                relays = [asyncio.create_task(self._copy(reader, upstream)),
                          asyncio.create_task(self._copy(remote, writer))]
                done, _ = await asyncio.wait(relays, return_when=asyncio.FIRST_COMPLETED)
                for finished in done:
                    finished.result()
        except (ValueError, UnicodeError, OSError, TimeoutError, _BlockedHost,
                asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            self.blocked += 1
            if not established:
                with suppress(OSError):
                    writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
        finally:
            for relay in relays:
                relay.cancel()
            await asyncio.gather(*relays, return_exceptions=True)
            for stream in (upstream, writer):
                if stream is not None:
                    stream.close()
                    with suppress(OSError, asyncio.CancelledError, TimeoutError):
                        await within(stream.wait_closed(), 1)
            self.tasks.discard(task)
