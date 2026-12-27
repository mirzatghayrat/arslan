"""The pinned browser runtime: whether it is here, and its one-time setup on the user's click.

The browsers that run from it are `agent_browser` (Arslan's own, behind the `browser_*` tools) and `browser_reader`.
Node/MCP is trusted host code; this is not a general MCP filesystem sandbox.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile

from server import config
from server.mcp import spawn_env

VERSION = "0.0.80"
_setup_lock = asyncio.Lock()


def manifests() -> Path:
    return Path(__file__).resolve().parent.parent / "resources" / "browser_runtime"


def runtime_root() -> Path:
    return config.data_dir() / "browser_runtime" / VERSION


def _digest() -> str:
    return hashlib.sha256((manifests() / "package-lock.json").read_bytes()).hexdigest()


def _browser_executable(root: Path) -> Path:
    metadata = json.loads((root / "node_modules/playwright-core/browsers.json").read_text())
    revision = next(item["revision"] for item in metadata["browsers"]
                    if item["name"] == "chromium-headless-shell")
    matches = list((root / "browsers" / f"chromium_headless_shell-{revision}").rglob("chrome-headless-shell"))
    if len(matches) != 1 or not matches[0].is_file():
        raise ValueError("Pinned headless browser is missing")
    return matches[0]


def status() -> dict:
    if sys.platform != "darwin":
        return {"ready": False, "reason": "macos_required", "version": VERSION}
    try:
        spawn_env.resolve_command("node")
        spawn_env.resolve_command("npm")
    except FileNotFoundError:
        return {"ready": False, "reason": "node_required", "version": VERSION}
    root = runtime_root()
    try:
        ready = json.loads((root / ".ready.json").read_text())
        good = (ready["lock_sha256"] == _digest() and Path(ready["browser"]).is_file()
                and Path(ready["browser"]) == _browser_executable(root)
                and (root / "node_modules/@playwright/mcp/cli.js").is_file())
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        good = False
    return {"ready": good, "reason": None if good else "setup_required", "version": VERSION}


async def _command(args: list[str], *, cwd: Path, env: dict, timeout: float) -> str:
    process = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, env=env, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    chunks = bytearray()

    async def drain():
        while block := await process.stdout.read(16384):
            chunks.extend(block)
            if len(chunks) > 20000:
                del chunks[:-20000]
        await process.wait()

    try:
        async with asyncio.timeout(timeout):
            await drain()
    finally:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
    text = chunks.decode("utf-8", errors="replace")
    if process.returncode:
        raise RuntimeError("Browser setup failed: " + text[-2000:])
    return text.strip()


async def setup() -> dict:
    """User-click-only public download, exact lockfile + pinned Chromium revision."""
    async with _setup_lock:
        state = await asyncio.to_thread(status)       # node and npm on the user's PATH, in a thread (#674 review)
        if state["ready"]:
            return state
        if state["reason"] != "setup_required":
            raise ValueError(state["reason"])
        root = runtime_root()
        root.mkdir(parents=True, exist_ok=True)
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(manifests() / name, root / name)
        with tempfile.TemporaryDirectory(prefix="arslan-browser-setup-") as temp:
            # TMPDIR too: Playwright's download stages in os.tmpdir(), which falls
            # back to /tmp when unset — refused wherever /tmp is not writable
            # (seen in the 0.1.49 bench sandbox: EPERM mkdtemp /tmp/playwright-download-*).
            path, npm, node = await asyncio.to_thread(
                lambda: (spawn_env.merged_path(), spawn_env.resolve_command("npm"), spawn_env.resolve_command("node")))
            env = {"PATH": path, "HOME": temp, "TMPDIR": temp,
                   "PLAYWRIGHT_BROWSERS_PATH": str(root / "browsers"),
                   "npm_config_userconfig": str(Path(temp) / ".npmrc"),
                   "npm_config_cache": str(root / "npm-cache")}
            await _command([npm, "ci", "--ignore-scripts",
                            "--no-audit", "--no-fund", "--registry=https://registry.npmjs.org"],
                           cwd=root, env=env, timeout=180)
            await _command([node, str(root / "node_modules/playwright/cli.js"),
                            "install", "chromium", "--only-shell"], cwd=root, env=env, timeout=240)
            # Headless Shell has no desktop profile-singleton IPC and needs no
            # exception for sockets in the user's shared macOS temp directory.
            browser = str(_browser_executable(root))
        if not Path(browser).is_file() or not Path(browser).is_relative_to(root):
            raise RuntimeError("Browser installation did not produce the pinned executable")
        (root / ".ready.json").write_text(json.dumps({"browser": browser, "lock_sha256": _digest()}))
        return await asyncio.to_thread(status)
