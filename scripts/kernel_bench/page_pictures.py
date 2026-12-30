"""Pictures of a web page, taken outside Arslan with the Chrome that is installed: whole page, a desktop and a phone width.

    python -m scripts.kernel_bench.page_pictures <page.html> --out <folder>

Chrome runs headless with a profile of its own in a temp folder, removed after, and a stand-in for the Keychain; it never
sees the person's own profile. No address resolves for it, so a picture shows what the page is by itself.

`blind` takes two pages and names them by chance. Which is which goes into the key file alone, outside the pictures'
folder; nothing here prints it. What is known against a page stands beside its pictures, in notes.txt.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
#: name: (width, height of the window, pixels per point, phone)
SIZES = {"desktop": (1280, 800, 2, False), "phone": (390, 844, 3, True)}
FLAGS = ["--headless=new", "--remote-debugging-port=0", "--use-mock-keychain", "--password-store=basic", "--no-first-run",
         "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking",
         "--disable-component-update", "--disable-breakpad", "--disable-crash-reporter", "--mute-audio", "--hide-scrollbars",
         "--host-resolver-rules=MAP * ~NOTFOUND"]
STARTS_IN_S = 30
#: Down the page a window at a time and back up, so that what appears on scrolling is there; then the fonts.
SCROLL = """(async () => {
  const wait = ms => new Promise(done => setTimeout(done, ms));
  for (let y = 0; y < document.documentElement.scrollHeight; y += innerHeight) { scrollTo(0, y); await wait(120); }
  scrollTo(0, 0); await document.fonts.ready; await wait(800);
  return document.documentElement.scrollHeight;
})()"""


@contextlib.contextmanager
def chrome():
    """A headless Chrome of its own; yields the address it is driven at."""
    if not os.access(CHROME, os.X_OK):
        raise SystemExit(f"no Chrome at {CHROME}")
    profile = Path(tempfile.mkdtemp(prefix="page-pictures-"))
    proc = subprocess.Popen([CHROME, *FLAGS, f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        port, until = profile / "DevToolsActivePort", time.monotonic() + STARTS_IN_S
        while not (port.exists() and len(port.read_text().splitlines()) == 2):
            if proc.poll() is not None or time.monotonic() > until:
                raise SystemExit("Chrome didn't start")
            time.sleep(.1)
        number, path = port.read_text().splitlines()
        yield f"ws://127.0.0.1:{number}{path}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        shutil.rmtree(profile, ignore_errors=True)


async def _take(address: str, page: Path) -> tuple[dict[str, bytes], list[str]]:
    """({size: picture}, what went wrong while the page loaded)."""
    import websockets
    trouble: list[str] = []
    async with websockets.connect(address, max_size=None) as ws:
        count = 0

        async def ask(method: str, session: str | None = None, until: str | None = None, **params) -> dict:
            """The answer to one call; with `until`, once that event has come too."""
            nonlocal count
            count += 1
            mine, answer = count, None
            await ws.send(json.dumps({"id": mine, "method": method, "params": params,
                                      **({"sessionId": session} if session else {})}))
            async with asyncio.timeout(60):
                while answer is None or until:
                    said = json.loads(await ws.recv())
                    if said.get("id") == mine:
                        if "error" in said:
                            raise SystemExit(f"Chrome refused {method}: {said['error'].get('message')}")
                        answer = said["result"]
                    elif said.get("method") == until:
                        until = None
                    elif said.get("method") == "Runtime.exceptionThrown":
                        trouble.append("script: " + str(said["params"]["exceptionDetails"].get("text")))
                    elif said.get("method") == "Network.loadingFailed":
                        trouble.append("not loaded: " + str(said["params"].get("errorText")))
            return answer
        out = {}
        for name, (width, height, scale, phone) in SIZES.items():
            target = (await ask("Target.createTarget", url="about:blank"))["targetId"]
            session = (await ask("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]
            for domain in ("Page", "Runtime", "Network"):
                await ask(f"{domain}.enable", session)
            await ask("Emulation.setDeviceMetricsOverride", session, width=width, height=height, deviceScaleFactor=scale,
                      mobile=phone)
            gone = await ask("Page.navigate", session, until="Page.loadEventFired", url=page.resolve().as_uri())
            if gone.get("errorText"):
                raise SystemExit(f"{page} didn't load: {gone['errorText']}")
            await ask("Runtime.evaluate", session, expression=SCROLL, awaitPromise=True)
            size = (await ask("Page.getLayoutMetrics", session))["cssContentSize"]
            clip = {"x": 0, "y": 0, "width": width, "height": max(height, min(size["height"], 16000 / scale)), "scale": 1}
            shot = await ask("Page.captureScreenshot", session, format="png", captureBeyondViewport=True, clip=clip)
            out[name] = base64.b64decode(shot["data"])
            await ask("Target.closeTarget", targetId=target)
    return out, sorted(set(trouble))


def pictures(page: Path, address: str) -> tuple[dict[str, bytes], list[str]]:
    return asyncio.run(_take(address, page))


def _empty(out: Path) -> None:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise SystemExit(f"{out} isn't empty")
    out.mkdir(parents=True, exist_ok=True)


def blind(pages: dict[str, Path], out: Path, key: Path, notes: dict[str, str] | None = None) -> None:
    """The pages' pictures as page-1-… and page-2-…, the numbers drawn by chance; the key file says which is which."""
    out, key = out.resolve(), key.resolve()
    if key.is_relative_to(out):
        raise SystemExit("--key lies in the pictures' folder: whoever looks at them would see it")
    if key.exists():
        raise SystemExit(f"{key} is there already")
    _empty(out)
    drawn, beside = list(pages), []
    secrets.SystemRandom().shuffle(drawn)
    with chrome() as address:
        for number, name in enumerate(drawn, 1):
            shots, trouble = pictures(pages[name], address)
            for size, data in shots.items():
                (out / f"page-{number}-{size}.png").write_bytes(data)
            print(f"page {number}: {', '.join(shots)}" + (f"; while loading: {'; '.join(trouble)}" if trouble else ""))
            if note := (notes or {}).get(name):
                beside.append(f"page {number}: {note}")
    if beside:
        (out / "notes.txt").write_text("\n".join(beside) + "\n", encoding="utf-8")
        print("\n".join(beside))
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text(json.dumps({f"page-{n}": name for n, name in enumerate(drawn, 1)}, indent=1) + "\n", encoding="utf-8")
    key.chmod(0o600)
    print(f"pictures: {out}\nwhich is which: {key} (don't show it before the choice)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("page", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if not args.page.is_file():
        raise SystemExit(f"no page at {args.page}")
    _empty(args.out)
    with chrome() as address:
        shots, trouble = pictures(args.page, address)
    for size, data in shots.items():
        (args.out / f"{size}.png").write_bytes(data)
    print(f"{args.out}: {', '.join(shots)}" + (f"; while loading: {'; '.join(trouble)}" if trouble else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
