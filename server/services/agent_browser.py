"""0.1.45 Arslan's own browser, the one the model works pages in.

Built on the same managed runtime as previews (@playwright/mcp + the pinned
Chromium headless shell, set up once in Settings > Advanced) and the same
public-only proxy (no localhost / LAN). Differences from the preview, on purpose:

- persistent: it keeps its own profile (`<data>/agent_browser/profile`), so the
  cookies sites set while it browses stay for later work. It is headless (the
  pinned build has no window), and nobody signs in to it by hand (#1157): what
  its profile holds comes from the model's own browsing.
- page scripts run (real sites need them); downloads stay off.
- only a fixed set of Playwright tools is ever called — no script evaluation,
  cookies/storage, network routing, uploads or tracing.

One dedicated task owns the MCP connection (the SDK's AnyIO scopes must be
entered and left in the same task); calls are queued to it.
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

from server import config
from server.mcp import spawn_env
from server.services import browser_proxy, managed_browser
from server.services.browser_proxy import PublicTunnel, validate_url

logger = logging.getLogger(__name__)

# Our tool name -> the Playwright MCP tool it calls. Nothing else is reachable.
PLAYWRIGHT_TOOLS = {
    "open": "browser_navigate", "look": "browser_snapshot", "back": "browser_navigate_back",
    "click": "browser_click", "type": "browser_type", "select": "browser_select_option",
    "press": "browser_press_key",
}
TEXT_LIMIT = 16_000
#: Playwright's own line, at a line's start: a tab's title, which a page chooses, can hold these words too.
_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.MULTILINE)
#: From here on a reply quotes a page's dialog, line breaks included. A whole line too: a title can hold the words.
_DIALOG = re.compile(r"^### Modal state$", re.MULTILINE)


class BrowserUnavailable(RuntimeError):
    pass


class PageMoved(RuntimeError):
    """The browser is no longer on the site the action was allowed on: the action was not sent."""


def origin(url: str | None) -> str | None:
    """A page's site, as its card names it and its grant is stored; None for an address that can't be read."""
    try:
        parts = urlsplit(url) if url else None
    except ValueError:
        return None
    return f"{parts.scheme}://{parts.hostname}" if parts and parts.hostname else None


def profile_dir() -> Path:
    return config.data_dir() / "agent_browser" / "profile"


class _Worker:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.url: str | None = None

    async def call(self, tool: str, arguments: dict, *, on: str | None = None) -> str:
        """`on`: the site an action was allowed on. One browser serves every chat and job, so it is compared when the
        call's turn comes, not when it is queued: another may have opened another page while the card waited."""
        if self.task is None or self.task.done():
            ready = asyncio.get_running_loop().create_future()
            self.task = asyncio.create_task(self._run(ready))
            await ready                               # raises if the browser cannot start
        future = asyncio.get_running_loop().create_future()
        await self.queue.put((tool, arguments, on, future))
        return await future

    async def _run(self, ready: asyncio.Future) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        try:
            state = await asyncio.to_thread(managed_browser.status)      # it reads the user's PATH (#674 review)
            if not state["ready"]:
                raise BrowserUnavailable(state["reason"] or "setup_required")
            root = managed_browser.runtime_root()
            chromium = json.loads((root / ".ready.json").read_text())["browser"]
            profile = profile_dir()
            profile.mkdir(parents=True, exist_ok=True)
            output = profile.parent / "output"
            output.mkdir(exist_ok=True)
            settings = json.dumps({"browser": {"launchOptions": {"args": [
                "--disable-quic", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]},
                "contextOptions": {"acceptDownloads": False, "ignoreHTTPSErrors": False}}})
            async with PublicTunnel(byte_limit=2 * 1024 ** 3, connection_limit=100_000) as proxy:
                node = await asyncio.to_thread(spawn_env.resolve_command, "node")
                args = [node, str(root / "node_modules/@playwright/mcp/cli.js"),
                        "--sandbox", "--executable-path", chromium, "--user-data-dir", str(profile),
                        "--proxy-server", f"http://127.0.0.1:{proxy.port}",
                        "--proxy-bypass", "<-loopback>", "--output-dir", str(output),
                        "--image-responses", "omit", "--viewport-size", "1280x860",
                        "--timeout-navigation", "30000", "--timeout-action", "8000"]
                # #1149 review: the tunnel serves this browser only; its pid is written as it starts, in a folder of
                # Arslan's data (round 2: no command can write it, as one could in /tmp). Playwright's temp files go there
                # too (round 3). #1156: so does its control socket: the MCP runs in that folder and binds the socket by
                # a short relative name (`browser_proxy.mcp_place`; its absolute path is too long for a Unix socket),
                # and `seal` takes its name once the browser is up and after every call.
                with browser_proxy.launch_folder() as launch:
                    pidfile = launch / "browser.pid"
                    # #1154 review P3-7: its settings created new in the launch folder, as the preview's
                    cfg = launch / "browser.json"
                    browser_proxy.write_launch_file(cfg, settings)
                    args = browser_proxy.recorded([*args, "--config", str(cfg)], pidfile)
                    params = StdioServerParameters(command=args[0], args=args[1:], cwd=str(launch),
                        env={"PATH": "/usr/bin:/bin", "HOME": str(profile.parent), "TMPDIR": str(launch),
                             "PLAYWRIGHT_BROWSERS_PATH": str(root / "browsers"), **browser_proxy.mcp_place(launch)})
                    async with stdio_client(params) as (read, write):
                        async with ClientSession(read, write) as client:
                            await client.initialize()
                            try:
                                # #1156: the browser starts on the first call; Arslan makes it, on a page that needs no
                                # network (the tunnel serves nobody yet), and unnames its socket before anything else.
                                # Never one of the model's steps.
                                await client.call_tool("browser_navigate", {"url": "about:blank"})
                                browser_proxy.seal(launch, first=True)
                                proxy.serve(browser_proxy.read_root(pidfile))     # written before its exec
                                ready.set_result(True)
                                while True:
                                    await self._serve_one(client, launch)
                            finally:
                                with suppress(browser_proxy.SocketLeft):
                                    browser_proxy.seal(launch)      # #1156: once more at close
        except Exception as exc:  # noqa: BLE001
            if not ready.done():
                ready.set_exception(exc if isinstance(exc, BrowserUnavailable) else BrowserUnavailable(str(exc)))
            logger.warning("agent browser stopped: %s", type(exc).__name__)

    async def _serve_one(self, client, launch) -> None:
        """One queued call. #1156: a relaunch binds a new socket, so after every call (a failure, a time limit or a
        cancel too) its name is taken before the result goes back; one that can't be stops the browser."""
        tool, arguments, on, future = await self.queue.get()
        if future.cancelled():                                     # its turn was stopped while it waited: never sent
            return
        if on is not None and origin(self.url) != on:
            future.set_exception(PageMoved(on))
            return
        try:
            try:
                result = await client.call_tool(tool, arguments)
            finally:
                browser_proxy.seal(launch)
            text = " ".join(getattr(part, "text", "") for part in result.content)
            if result.isError:
                # It may have moved the page before it failed, and a failed reply can carry a dialog's own words.
                self.url = None
                future.set_exception(RuntimeError(text[:1500] or "browser action failed"))
            else:
                found = _PAGE_URL.search(_DIALOG.split(text, maxsplit=1)[0])
                if found:
                    self.url = found.group(1)
                elif tool == PLAYWRIGHT_TOOLS["look"]:
                    self.url = None                                # a look always names the page
                future.set_result(text)
        except browser_proxy.SocketLeft as exc:
            if not future.done():
                future.set_exception(BrowserUnavailable(f"stopped: {exc}"))
            raise                                                  # the browser stops
        except Exception as exc:  # noqa: BLE001 — one failed call never kills the browser
            self.url = None                                        # no reply: the page may have moved
            if not future.done():
                future.set_exception(exc)

    async def close(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — the task cancelled just above; run() logged its failure
                pass
        self.task, self.url = None, None


_worker = _Worker()


def available() -> bool:
    """Offered when ready, and also when it only needs the one-time setup: the
    tool then says where to set it up, instead of Arslan silently lacking a browser."""
    return offered(managed_browser.status())


def offered(state: dict) -> bool:
    """`available()` for a status already read (in a thread: it looks node and npm up on the user's PATH)."""
    return bool(state["ready"] or state["reason"] == "setup_required")


def current_url() -> str | None:
    return _worker.url


async def run(action: str, arguments: dict, *, on: str | None = None) -> str:
    """Call one allowed Playwright tool, then return the page as the model needs
    it: an inline accessibility snapshot with element refs.

    Playwright MCP 0.0.80 (probed in the real runtime, 2026-09-30): navigation
    and actions reply with a LINK to a snapshot file, and element arguments are
    named `target`, not `ref`. A second `browser_snapshot` call (no filename)
    returns the snapshot inline. `on`: the site an action was allowed on (`PageMoved` if the browser left it)."""
    tool = PLAYWRIGHT_TOOLS[action]
    args = dict(arguments)
    if action == "open":
        validate_url(args["url"])
    if "ref" in args:
        args["target"] = args.pop("ref")
    if action == "press":
        args = {"key": args.get("key", "")}
    reply = "" if action == "look" else await _worker.call(tool, args, on=on)
    snapshot = await _worker.call(PLAYWRIGHT_TOOLS["look"], {})
    note = ""
    if reply and "### Error" in reply:
        note = reply[:1500] + "\n"
    return (note + snapshot)[:TEXT_LIMIT]


async def shutdown() -> None:
    await _worker.close()
