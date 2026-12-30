"""0.1.45 Arslan's own browser, the one the model works pages in.

Built on the same managed runtime as previews (@playwright/mcp + the pinned
Chromium headless shell, set up once in Settings > Advanced) and the same
public-only proxy (no localhost / LAN). Differences from the preview, on purpose:

- persistent: it keeps its own profile (`<data>/agent_browser/profile`), so the
  cookies sites set while it browses stay for later work. It is headless (the
  pinned build has no window), and nobody signs in to it by hand (#1157): what
  its profile holds comes from the model's own browsing.
- page scripts run (real sites need them); downloads stay off.
- only a fixed set of Playwright tools is ever called for the model: no script
  evaluation, cookies/storage, network routing, uploads or tracing. Arslan itself
  calls one more, with one constant (`PAGE_CODE`), to ask which page is open.

One browser and one page serve every chat and job. So each look records which page
that chat or job saw, and its next action is sent only while that page is still
open (`_Worker._serve_one`, #1398). What this can't close: the page may still move
by itself after that check, while a click or a key press is on its way. While
Playwright waits for an element it can't: a step names one by its number in the
snapshot (`REF`), which finds nothing on another page.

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
from typing import NamedTuple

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
#: All that reaches Playwright from the model's arguments, by action (`ref` as `target`). Its tools take more: 0.0.80's
#: `slowly` types key by key into whatever page is open by then. Checked with scripts/check_browser_page.py's version.
FIELDS = {"open": ("url",), "look": (), "back": (), "click": ("element", "ref"), "press": ("key",),
          "type": ("element", "ref", "text", "submit"), "select": ("element", "ref", "values")}
#: An element's number in a snapshot. On another page it finds nothing (a frame that loaded anew can use it again);
#: Playwright reads any other `target` as a selector, and looks for it again on whatever page is open while it waits.
REF = re.compile(r"(f[0-9]+)?e[0-9]+")
TEXT_LIMIT = 16_000
#: Playwright's own tool that runs code in its process (its "core" set: no capability is turned on for it). It never
#: gets anything but PAGE_CODE, and the model has no tool that reaches it.
PAGE_TOOL = "browser_run_code_unsafe"
#: Says which page is open: its site, and Chromium's own id for the document its top frame shows (`loaderId`). Every
#: new document has another id, in any tab and after any start of the browser; a page that changes its own address in
#: place (pushState, replaceState, a #hash) keeps it, as it is still the page that was looked at. A page with no normal
#: http(s) address (about:, data:, blob:, file:) has no site.
#: The answer is thrown, not returned: a return makes Playwright wait for the page to settle first (measured: 0.5 to
#: 6 s, not 2 ms), which the page could then move in. PAGE_MARK, which no error of Playwright's starts with, tells the
#: answer from a real error. A page too busy to answer is given up on after 5 s; its session goes once it is free (so
#: detach must not be awaited: that would wait for the page, past the 5 s).
#: The address is only for the step's line, cut to 300.
#: What stays: for each question Playwright 0.0.80 keeps one listener (about 1.2 KB) until the tab closes or a dialog
#: opens, because it removes it only when the code returns. Look again when Arslan moves to another Playwright (#1398).
PAGE_MARK = "ARSLAN-PAGE "
PAGE_CODE = """async page => {
  const session = await page.context().newCDPSession(page);
  try {
    const tree = await Promise.race([session.send("Page.getFrameTree"), page.waitForTimeout(5000)]);
    let said = "silent";
    if (tree) {
      const {url, securityOrigin, loaderId} = tree.frameTree.frame;
      const web = /^https?:/.test(url);
      said = JSON.stringify({origin: web ? securityOrigin : "", document: loaderId, address: web ? url.slice(0, 300) : ""});
    }
    throw "ARSLAN-PAGE " + said;
  } finally { session.detach().catch(() => {}); }
}"""
_SITE = re.compile(r"https?://[^\s/?#@\\]+")


class BrowserUnavailable(RuntimeError):
    pass


class PageMoved(RuntimeError):
    """The page the chat or job last saw is no longer the one open, or that can't be told: the action was not sent.
    `other`: Arslan's own record says another chat or job acted since its last look (`_Worker.displaced`)."""
    def __init__(self, *args, other: bool = False):
        super().__init__(*args)
        self.other = other


class PageSilent(RuntimeError):
    """The page didn't answer PAGE_CODE in time. `sent`: the step itself had been sent; only its look was not done."""
    def __init__(self, *, sent: bool = False):
        super().__init__("the page did not answer")
        self.sent = sent


class Page(NamedTuple):
    origin: str                  # as its card names it and its grant is stored: scheme, host and any port; "" for no site
    document: str
    address: str = ""            # for a step's line only: never compared, never on a card


#: What a look that worked records when the page couldn't be told: no document, so it matches none.
UNREAD = Page("", "")


def _fields(text: str, *names: str) -> tuple:
    """The values of a JSON object that has exactly these fields, once each, in this order; ValueError for any other."""
    said = json.loads(text, object_pairs_hook=tuple)
    if type(said) is not tuple or tuple(name for name, _ in said) != names:
        raise ValueError("not the answer's shape")
    return tuple(value for _, value in said)


def read_page(reply) -> Page | None:
    """PAGE_CODE's answer, or None for anything else (an open dialog, an error of Playwright's, any other shape).
    Raises PageSilent if it gave up on the page."""
    try:
        (part,) = reply.content
        failed, error = _fields(part.text, "isError", "error")
        if not reply.isError or failed is not True or part.text.count(PAGE_MARK) != 1 or not error.startswith(PAGE_MARK):
            return None
        if error == PAGE_MARK + "silent":
            raise PageSilent()
        origin, document, address = _fields(error.removeprefix(PAGE_MARK), "origin", "document", "address")
        if type(origin) is not str or type(document) is not str or not document or (origin and not _SITE.fullmatch(origin)):
            return None
        plain = address.isascii() and address.isprintable() and address.startswith(origin + "/")
        return Page(origin, document, address if plain else origin)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


def profile_dir() -> Path:
    return config.data_dir() / "agent_browser" / "profile"


class _Worker:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None
        #: The page each chat or job last saw. Any call but a look may change the page, so it drops every record.
        self.seen: dict[str, Page] = {}
        #: Who lost their record to another chat's or job's action, until they look again. Never read from a page.
        self.displaced: set[str] = set()
        #: False once this browser, on its own blank page, gave PAGE_CODE no answer: a version Arslan doesn't know.
        self.tells_page = True

    async def call(self, tool: str, arguments: dict, *, who: str | None = None, on: str | None = None) -> str:
        """`who`: the chat or job that calls. `on`: the site an action was allowed on."""
        if self.task is None or self.task.done():
            ready = asyncio.get_running_loop().create_future()
            self.task = asyncio.create_task(self._run(ready))
            await ready                               # raises if the browser cannot start
        future = asyncio.get_running_loop().create_future()
        await self.queue.put((tool, arguments, who, on, future))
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
                    # #1154 review P3-7: its settings created new in the launch folder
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
                                with suppress(PageSilent):          # slow to start isn't unknown
                                    self.tells_page = await self._page(client, launch) is not None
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
        finally:
            self.seen.clear()
            self.displaced.clear()

    async def _page(self, client, launch) -> Page | None:
        try:
            reply = await client.call_tool(PAGE_TOOL, {"code": PAGE_CODE, "_meta": {"json": True}})
        except Exception:  # noqa: BLE001 — no answer: the page is unknown
            return None
        finally:
            browser_proxy.seal(launch)
        return read_page(reply)

    async def _serve_one(self, client, launch) -> None:
        """One queued call. #1156: a relaunch binds a new socket, so after every call (a failure, a time limit or a
        cancel too) its name is taken before the result goes back; one that can't be stops the browser.

        An action is compared here, when its turn comes, not when it is queued: another chat may have used the page
        while its card waited. It is sent only if the open page is the one its chat or job last saw, on the site its
        card named. A look reads the page before its snapshot, so one that moves in between is a page not seen."""
        tool, arguments, who, on, future = await self.queue.get()
        look = tool == PLAYWRIGHT_TOOLS["look"]
        try:
            page = await self._page(client, launch) if on is not None or (look and who is not None) else None
            last = self.seen.pop(who, None)
            if on is not None and (page is None or last is None or page.origin != on
                                   or page.document != last.document):
                raise PageMoved(on, other=last is None and who in self.displaced and not self.displaced.discard(who))
            if future.cancelled():                                 # its turn was stopped while it waited: never sent
                return
            if not look:
                if who is not None:                                # an unnamed caller could be the chat's own helper
                    self.displaced |= self.seen.keys() - {who}
                    self.displaced.discard(who)                # its own action: a failed look after it is not theirs
                self.seen.clear()
            try:
                result = await client.call_tool(tool, arguments)
            finally:
                browser_proxy.seal(launch)
            text = " ".join(getattr(part, "text", "") for part in result.content)
            if result.isError:
                future.set_exception(RuntimeError(text[:1500] or "browser action failed"))
            else:
                future.set_result(text)                            # raises if its turn was stopped: nobody saw this look
                if look and who is not None:
                    self.seen[who] = page or UNREAD
                    self.displaced.discard(who)
        except browser_proxy.SocketLeft as exc:
            if not future.done():
                future.set_exception(BrowserUnavailable(f"stopped: {exc}"))
            raise                                                  # the browser stops
        except Exception as exc:  # noqa: BLE001 — one failed call never kills the browser
            if not future.done():
                future.set_exception(exc)

    async def close(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 — the task cancelled just above; run() logged its failure
                pass
        self.task = None


_worker = _Worker()


def available() -> bool:
    """Offered when ready, and also when it only needs the one-time setup: the
    tool then says where to set it up, instead of Arslan silently lacking a browser."""
    return offered(managed_browser.status())


def offered(state: dict) -> bool:
    """`available()` for a status already read (in a thread: it looks node and npm up on the user's PATH)."""
    return bool(state["ready"] or state["reason"] == "setup_required")


def displaced(who: str | None) -> bool:
    """Whether another chat or job acted since this one's last look (Arslan's own record). Told once: the next
    action tried without a look is the model's own repeat."""
    if who in _worker.displaced:
        _worker.displaced.discard(who)
        return True
    return False


def forget(who: str) -> None:
    _worker.displaced.discard(who)


def last_seen(who: str | None) -> Page | None:
    """The page this chat or job last saw (UNREAD if it couldn't be told); None if it must look first."""
    return _worker.seen.get(who)


def tells_page() -> bool:
    """False if the browser that is running can't say which page is open (`_Worker.tells_page`)."""
    return _worker.tells_page


async def run(action: str, arguments: dict, *, who: str | None = None, on: str | None = None) -> str:
    """Call one allowed Playwright tool, then return the page as the model needs
    it: an inline accessibility snapshot with element refs.

    Playwright MCP 0.0.80 (probed in the real runtime, 2026-09-30): navigation
    and actions reply with a LINK to a snapshot file, and element arguments are
    named `target`, not `ref`. A second `browser_snapshot` call (no filename)
    returns the snapshot inline. `who` and `on`: `_Worker.call`'s."""
    tool = PLAYWRIGHT_TOOLS[action]
    args = {name: arguments[name] for name in FIELDS[action] if name in arguments}
    if action == "open":
        validate_url(args["url"])
    if "ref" in args:
        args["target"] = args.pop("ref")
    reply = "" if action == "look" else await _worker.call(tool, args, who=who, on=on)
    try:
        snapshot = await _worker.call(PLAYWRIGHT_TOOLS["look"], {}, who=who)
    except PageSilent as exc:
        raise PageSilent(sent=action != "look") from exc
    note = ""
    if reply and "### Error" in reply:
        note = reply[:1500] + "\n"
    if len(note + snapshot) > TEXT_LIMIT:
        from server.orchestrator import run_trace
        run_trace.note_cut()
    return (note + snapshot)[:TEXT_LIMIT]


async def shutdown() -> None:
    await _worker.close()
