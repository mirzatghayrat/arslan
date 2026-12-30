"""A stand-in for the Playwright server, for `look_round dry`: opens a page at an address of this Mac and "pictures" it as
one flat colour that comes from the page's bytes, so another page gives another picture. Like a browser it keeps a page it
has fetched, so the same address shows the old page after an edit. No browser, nothing downloaded."""
import asyncio
import base64
import hashlib
import struct
import time
import urllib.request
import zlib

import mcp.types as t
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

app = Server("stand-in browser")
kept: dict[str, bytes] = {}
now = [""]


def png(colour: bytes, size: int = 240) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + colour * size) * size)) + chunk(b"IEND", b""))


@app.list_tools()
async def tools():
    return [t.Tool(name="browser_navigate", description="Navigate to a URL",
                   inputSchema={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
                   annotations=t.ToolAnnotations(readOnlyHint=False, destructiveHint=True)),
            t.Tool(name="browser_take_screenshot", description="Take a screenshot of the current page", inputSchema={"type": "object"},
                   annotations=t.ToolAnnotations(readOnlyHint=True))]


@app.call_tool()
async def call(name, args):
    if name == "browser_navigate":
        url = args["url"]
        if not url.startswith("http"):
            raise ValueError(f'Access to "{url.split(":")[0]}:" URL is blocked.')
        for left in range(20, -1, -1):              # the page's server has only just been started
            try:
                kept[url] = kept.get(url) or urllib.request.urlopen(url, timeout=5).read()
                break
            except OSError:
                if not left:
                    raise
                time.sleep(0.25)
        now[0] = url
        return [t.TextContent(type="text", text=f"### Page\n- Page URL: {url}")]
    colour = hashlib.sha256(kept[now[0]]).digest()[:3]
    return [t.TextContent(type="text", text="### Result\n- [Screenshot of viewport](page.png)"),
            t.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(png(colour)).decode())]


async def main():
    async with stdio_server() as (r, w):
        await app.run(r, w, app.create_initialization_options())
asyncio.run(main())
