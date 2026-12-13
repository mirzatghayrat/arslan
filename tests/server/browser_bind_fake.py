"""A stand-in for Playwright MCP 0.0.80's `browser.bind()` (#1156), as measured on the real runtime: at the MCP's first
tool call (not at `initialize`) it listens on `<cwd>/$PWTEST_SOCKETS_DIR/browser/browser-<id>.sock`, bound by that
relative name, and records the endpoint in `$PWTEST_SERVER_REGISTRY/<guid>`. A relaunch binds again, under a new id."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path


class FakeBind:
    def __init__(self):
        self.sockets: list[socket.socket] = []
        self.launches = 0

    def bind(self, params) -> Path:
        """Bind as the MCP does when it (re)creates its browser; returns the socket's absolute path."""
        self.launches += 1
        cwd = Path(params.cwd)
        relative = Path(params.env["PWTEST_SOCKETS_DIR"]) / "browser" / f"browser-{self.launches:06x}.sock"
        (cwd / relative.parent).mkdir(parents=True, exist_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        here = os.getcwd()
        os.chdir(cwd)                       # bound by its relative name: the absolute path may be past sun_path
        try:
            listener.bind(str(relative))
        finally:
            os.chdir(here)
        listener.listen(1)
        self.sockets.append(listener)
        registry = Path(params.env["PWTEST_SERVER_REGISTRY"])
        registry.mkdir(parents=True, exist_ok=True)
        (registry / f"guid-{self.launches}").write_text(json.dumps({"endpoint": str(relative)}))
        return cwd / relative

    def close(self) -> None:
        for listener in self.sockets:
            listener.close()
        self.sockets.clear()
