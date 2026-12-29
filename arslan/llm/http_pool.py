"""One HTTP client per model provider and endpoint (v0.1.66, plan §4.2 "one HTTP client per provider").

Before this, every model request opened and closed an `httpx.AsyncClient` of its own: each step of each turn paid a
new TCP and TLS handshake. Adapters are built per call (server/services/llm_factory.py), so the clients live here,
one per (provider, endpoint origin, proxy settings, event loop), and keep their connections alive between steps.

Only the connection is shared. Every request still passes its own headers (the API key among them) and its own
timeout, so a key change or a different timeout needs nothing here. A client never crosses providers, endpoints or
event loops: a loop's clients are bound to it (tests, the bench and background jobs run their own).

Review of #1074:
- Proxies: httpx reads them once, when a client is made (`urllib.request.getproxies()`: the environment, and on macOS
  the system's settings). The key holds that map as read at each request, so turning a proxy on or off (Clash, the
  system's settings, the bench's metering proxy) gets a new client at once. The old one is not closed, since a request
  of another turn may still be streaming through it; it goes when nothing uses it.
- Cookies: none is kept. A shared jar would carry one account's gateway session (a key's `Set-Cookie`) into another
  key's requests on the same origin; before the pool each request had an empty jar.
- Keep-alive: 60 s instead of httpx's 5 s, so the connection is still open after a tool step of up to a minute.
  A server that closed it sooner is noticed when the connection is taken, and a new one is opened.

An injected transport (tests) gets a client of its own, opened and closed per request, as before.
"""
from __future__ import annotations

import asyncio
import threading
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urlsplit

import httpx

KEEPALIVE_S = 60.0
_clients: dict[tuple, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
_lock = threading.Lock()            # a loop in another thread (a background job's) may make its client meanwhile


def _no_cookies() -> CookieJar:
    """A jar that takes no cookie (no domain allowed). Passed to httpx as the jar itself: wrapped in `httpx.Cookies`,
    it would be copied into a default jar, and its policy lost."""
    return CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))


def _new(transport=None, *, trust_env: bool) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, trust_env=trust_env, follow_redirects=False, cookies=_no_cookies(),
                             limits=httpx.Limits(max_connections=100, max_keepalive_connections=20,
                                                 keepalive_expiry=KEEPALIVE_S))


def _origin(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def client(provider: str, base_url: str, *, trust_env: bool = True) -> httpx.AsyncClient:
    """The running loop's client for this provider and endpoint, made on first use."""
    loop = asyncio.get_running_loop()
    proxies = tuple(sorted(urllib.request.getproxies().items())) if trust_env else ()
    key = (provider, _origin(base_url), trust_env, proxies, id(loop))
    with _lock:
        for stale in [k for k, (owner, _) in _clients.items() if owner.is_closed()]:
            del _clients[stale]             # a finished loop's clients can't be awaited closed; they go with it
        for old in [k for k in _clients if k[:3] == key[:3] and k[4] == key[4] and k != key]:
            del _clients[old]               # the proxy settings changed: the old client goes once nothing uses it
        held = _clients.get(key)
        if held is None or held[0] is not loop or getattr(held[1], "is_closed", False):
            held = (loop, _new(trust_env=trust_env))
            _clients[key] = held
        return held[1]


@asynccontextmanager
async def borrowed(provider: str, base_url: str, *, trust_env: bool = True,
                   transport=None, fresh: bool = False) -> AsyncIterator[httpx.AsyncClient]:
    """`async with` the shared client; leaving returns it, open. With a transport, or `fresh` (surely a new connection), a
    client of its own, closed."""
    if transport is not None or fresh:
        async with _new(transport, trust_env=trust_env) as own:
            yield own
        return
    yield client(provider, base_url, trust_env=trust_env)


async def aclose_all() -> None:
    """At shutdown: close the running loop's clients (another loop's are dropped; they can't be awaited here)."""
    loop = asyncio.get_running_loop()
    with _lock:
        held = list(_clients.values())
        _clients.clear()
    for owner, http in held:
        if owner is loop:
            await http.aclose()
