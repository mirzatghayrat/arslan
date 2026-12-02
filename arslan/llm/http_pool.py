"""One HTTP client per model provider and endpoint (v0.1.66, plan §4.2 "one HTTP client per provider").

Before this, every model request opened and closed an `httpx.AsyncClient` of its own: each step of each turn paid a
new TCP and TLS handshake. Adapters are built per call (server/services/llm_factory.py), so the clients live here,
one per (provider, endpoint origin, trust_env, event loop), and keep their connections alive between steps.

Only the connection is shared. Every request still passes its own headers (the API key among them) and its own
timeout, so a key change or a different timeout needs nothing here. A client never crosses providers, endpoints or
event loops: a loop's clients are bound to it (tests, the bench and background jobs run their own).

An injected transport (tests) gets a client of its own, opened and closed per request, as before.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx

_clients: dict[tuple, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def _origin(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def client(provider: str, base_url: str, *, trust_env: bool = True) -> httpx.AsyncClient:
    """The running loop's client for this provider and endpoint, made on first use."""
    loop = asyncio.get_running_loop()
    for key in [k for k, (owner, _) in _clients.items() if owner.is_closed()]:
        del _clients[key]                   # a finished loop's clients: their sockets went with it
    key = (provider, _origin(base_url), trust_env, id(loop))
    held = _clients.get(key)
    if held is None or held[0] is not loop or getattr(held[1], "is_closed", False):
        held = (loop, httpx.AsyncClient(trust_env=trust_env, follow_redirects=False))
        _clients[key] = held
    return held[1]


@asynccontextmanager
async def borrowed(provider: str, base_url: str, *, trust_env: bool = True,
                   transport=None) -> AsyncIterator[httpx.AsyncClient]:
    """`async with` the shared client; leaving returns it, open. With a transport, a client of its own, closed."""
    if transport is not None:
        async with httpx.AsyncClient(transport=transport, trust_env=trust_env, follow_redirects=False) as own:
            yield own
        return
    yield client(provider, base_url, trust_env=trust_env)


async def aclose_all() -> None:
    """At shutdown: close the running loop's clients (another loop's are dropped; they can't be awaited here)."""
    loop = asyncio.get_running_loop()
    held = list(_clients.values())
    _clients.clear()
    for owner, http in held:
        if owner is loop:
            await http.aclose()
