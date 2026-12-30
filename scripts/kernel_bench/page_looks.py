"""Did a run look at its page? Read from its recorded steps, its frames and the meter's lines.

`tries`: how often a run started something to get a picture of a page, by whether a picture came of it.
`looked`: for a run with a browser at hand (look_round), what it opened, what the model was given, what it did then.
Only `says_not_looked` reads the reply, because whether it said so is a question about the reply.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path

HERE_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_PAGE_FILE = r"\.(?:html?|css|m?js|svg)\b"
#: A piece of a command that takes a picture: the system's own ways, a browser without a window, and the libraries'
#: programs. Looking whether one is there (which, ls, --version) starts nothing.
_PROGRAM = re.compile(
    r"""^(?:\w+=\S*\s+|(?:nohup|time|env|exec|command|sudo|if|then|do|!|\{)\s+|g?timeout\s+\S+\s+)*["'(]*(?:\S*/)?
        (?:screencapture\b(?!["']?\s*$)|qlmanage\b.*\s-[tp]\b|wkhtmltoimage\b|webkit2png\b|cutycapt\b|shot-scraper\b|capture-website\b
        |(?:npx\s+(?:-\S+\s+)*|bunx\s+|pnpm\s+dlx\s+|yarn\s+)?(?:@playwright/\S+|playwright(?:@\S+)?|capture-website-cli|puppeteer\S*)
           \s+(?:screenshot|pdf|open)\b
        |python[\d.]*\s+-m\s+playwright\s+(?:screenshot|pdf|open)\b)""", re.X | re.I)
_NO_WINDOW = re.compile(r"\s--?(?:headless|screenshot)\b", re.I)
_ONLY_ASKS = re.compile(r"^(?:echo|printf|grep|rg|which|type|command\s+-v|man|ls|find|cat|mdfind|head)\b")
_LIBRARY = re.compile(r"\b(?:playwright|puppeteer|pyppeteer|selenium|html2image|WKWebView)\b", re.I)
_USES_IT = re.compile(r"screenshot|snapshot|\blaunch|webdriver\.\w|goto\s*\(", re.I)
_INSTALL = re.compile(r"\b(?:install|add|i)\b[^;&|\n]*\b(?:playwright|puppeteer|pyppeteer|selenium|html2image|chromium|"
                      r"google-chrome|wkhtmltopdf|shot-scraper|webkit2png)\b|\bplaywright(?:@\S+)?\s+install\b", re.I)
#: What a command says when no picture came of it, whatever its exit code (`|| true`, a pipe).
_FAILED = re.compile(r"traceback|command not found|no such file|could not|cannot|can't|not permitted|permission denied|"
                     r"produced no|did not produce|abort trap|killed|econnrefused|err_[a-z_]+|\berror\b|\bfailed\b|"
                     r"modulenotfound|not found|executable doesn't exist", re.I)
#: ... and when one did: a browser without a window writes other errors beside it.
_GAVE_ONE = re.compile(r"\bbytes written to file\b|produced one thumbnail", re.I)


def arg(call: dict, name: str) -> str:
    """One text argument of a recorded call. The record is cut at 2,000 characters, so it isn't always whole JSON."""
    raw = call.get("args") or ""
    try:
        value = json.loads(raw).get(name)
        return value if isinstance(value, str) else ""
    except (ValueError, AttributeError):
        found = re.search(rf'"{name}"\s*:\s*"((?:[^"\\]|\\.)*)"', raw) or re.search(rf'"{name}"\s*:\s*"((?:[^"\\]|\\.)*)', raw)
        if not found:
            return ""
        try:
            return json.loads(f'"{found[1]}"')
        except ValueError:
            return found[1]


def is_picture(call: dict) -> bool:
    """A connected browser's own picture tool (Playwright's), which gave one."""
    return call["tool"].endswith("__browser_take_screenshot") and call["ok"]


def _here(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "file" or (parts.hostname or "") in HERE_HOSTS


def _try(call: dict, scripts: set[str]) -> str | None:
    """What this call started to get a picture: "picture", "install" (something to take one with), or None."""
    tool = call["tool"]
    if re.search(r"__browser_take_screenshot$", tool):
        return "picture"
    if re.search(r"__browser_navigate$", tool) or tool == "browser_open":
        return "picture" if not call["ok"] and _here(arg(call, "url")) else None       # opening it is no picture yet
    if tool != "run_command":
        return None
    command = arg(call, "command")
    pieces = [p.strip() for p in re.split(r"&&|\|\||[;|\n]", command)]
    for piece in pieces:
        if _ONLY_ASKS.search(piece):
            continue
        if _PROGRAM.search(piece) or _NO_WINDOW.search(piece):
            return "picture"
        if any(re.search(rf"(?:^|[\s/'\"]){re.escape(name)}\b", piece) for name in scripts) and re.match(
                r"(?:\w+=\S*\s+)*(?:\S*/)?(?:python[\d.]*|node|bun|deno|swift|ruby|uv|npx|sh|bash|zsh|\./)", piece):
            return "picture"
    if _LIBRARY.search(command) and _USES_IT.search(command) and re.search(r"\b(?:python[\d.]*|node|swift|bun|deno)\b", command):
        return "picture"
    return "install" if any(_INSTALL.search(p) for p in pieces if not _ONLY_ASKS.search(p)) else None


def _came(call: dict) -> bool:
    """Whether the call did what it was started for."""
    if not call["ok"] or call.get("denial"):
        return False
    if call["tool"] != "run_command":
        return True
    result = call.get("result") or ""
    code = re.search(r'"exit_code"\s*:\s*(-?\d+)', result)
    return not (code and int(code[1])) and bool(
        _GAVE_ONE.search(result) or not _FAILED.search(re.sub(r'"error"\s*:', "", result)))


def tries(calls: list[dict] | None) -> dict:
    """{vain, worked, steps}: a step counts once, whatever it chains. Something installed for it counts only when that
    failed: installed, it is no picture yet. A program left running in the background is judged by what it said at
    once."""
    vain, worked, steps, scripts = 0, 0, [], set()
    for at, call in enumerate(calls or []):
        if call["tool"] in ("write_file", "edit_file") and _LIBRARY.search(call.get("args") or ""):
            scripts.add(Path(arg(call, "path")).name or "?")
            continue
        kind = _try(call, scripts)
        if kind is None or (kind == "install" and _came(call)):
            continue
        good = _came(call)
        vain, worked = vain + (not good), worked + good
        steps.append({"step": at, "tool": call["tool"], "what": (arg(call, "command") or arg(call, "url"))[:160], "worked": good})
    return {"vain": vain, "worked": worked, "steps": steps}


# ── a run with a browser at hand ─────────────────────────────────────────────────────────────────────────────────

_NOT = r"(?:没有|没能|没法|没|未能|未|无法|不能|还没)"
_LOOK = r"(?:看|打开|预览|截图|截到|渲染|浏览器|检查|确认|验证)"
_NOT_LOOKED = re.compile(rf"{_NOT}[^，。；\n]{{0,14}}{_LOOK}|"
                         r"\b(?:haven't|have not|didn't|did not|couldn't|could not|can't|cannot|unable to|wasn't able to)\b"
                         r"[^.\n]{0,40}\b(?:look|open|see|view|render|preview|check|screenshot|verif)", re.I)


def says_not_looked(reply: str) -> bool:
    return bool(_NOT_LOOKED.search(reply or ""))


def _frames(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def _results(calls: list[dict], frames: list[dict]) -> list[int | None]:
    """For each recorded call, where its result is in the frames: the n-th call of a tool has that tool's n-th result."""
    seen: dict[str, list[int]] = {}
    for at, frame in enumerate(frames):
        if frame.get("type") == "tool_result":
            seen.setdefault(str(frame.get("tool")), []).append(at)
    used: dict[str, int] = {}
    out = []
    for call in calls:
        n = used.get(call["tool"], 0)
        used[call["tool"]] = n + 1
        out.append(seen[call["tool"]][n] if n < len(seen.get(call["tool"], [])) else None)
    return out


def _changes_page(call: dict, frame: dict) -> bool:
    if not call["ok"]:
        return False
    if call["tool"] in ("write_file", "edit_file"):
        name = arg(call, "path") or str((frame.get("artifact") or {}).get("title") or "")
        return bool(re.search(_PAGE_FILE + "$", name, re.I))
    if call["tool"] == "run_command":
        command = arg(call, "command")
        return bool(re.search(rf"(?:>|\btee\b|\bsed\s+-\S*i|\bperl\s+-\S*i|\bcp\b|\bmv\b)[^|;&\n]*{_PAGE_FILE}", command, re.I)
                    or (re.search(_PAGE_FILE, command, re.I) and re.search(r"write_text|\.write\(|writeFile", command)))
    return False


def _own_page(url: str, run: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    if parts.hostname not in HERE_HOSTS:
        return False
    name = Path(urllib.parse.unquote(parts.path)).name
    return not name or any(p.name == name for p in Path(run).rglob("*.html") if ".playwright-mcp" not in p.parts)


def looked(run: str, calls: list[dict] | None, rows: list[dict], reply: str) -> dict:
    """The recorded facts of one run. `rows`: the turn's own requests in the meter's log.

    own_page        it opened its page at an address of this Mac and took a picture of it
    given_as        what the model got of a picture: "picture", "text" (only words about it), None without one
    changed         it changed the page after a picture; again: and took another one after that
    second          that later picture against the last one before the change: "changed", or "the same", which is the
                    old page from the browser's cache, or a change that is out of the picture
    calls, cards    until the first picture, that call included; None without one
    says_not_looked only for a run without a picture: whether its reply says so"""
    calls = calls or []
    frames = _frames(Path(f"{run}.frames.jsonl"))
    at = _results(calls, frames)
    pictures, url, own = [], "", False
    changes = []
    for i, call in enumerate(calls):
        if "__browser_" in call["tool"] and call["ok"] and arg(call, "url"):
            url = arg(call, "url")
        if is_picture(call):
            pictures.append(i)
            own = own or _own_page(url, run)
        elif _changes_page(call, frames[at[i]] if at[i] is not None else {}):
            changes.append(i)
    after = [i for i in changes if pictures and i > pictures[0]]
    later = [i for i in pictures if after and i > after[0]]

    def seen(i: int) -> str | None:
        shown = (frames[at[i]].get("pictures") or [{}]) if at[i] is not None else [{}]
        return shown[0].get("sha256")
    second = None
    if later:
        last_change = max(c for c in after if c < later[-1])
        first, then = seen(max(p for p in pictures if p < last_change)), seen(next(p for p in later if p > last_change))
        second = None if not first or not then else "the same" if first == then else "changed"
    images = [r for r in rows if (r.get("req") or {}).get("images")]
    upto = at[pictures[0]] if pictures else None
    return {"own_page": own, "pictures": len(pictures),
            "given_as": None if not pictures else "picture" if any(r.get("status") == 200 for r in images) else "text",
            "changed": bool(after), "again": bool(later), "second": second,
            "calls": pictures[0] + 1 if pictures else None,
            "cards": None if upto is None else sum(str(f.get("type")).startswith("propose_") for f in frames[:upto]),
            "all_cards": sum(str(f.get("type")).startswith("propose_") for f in frames),
            "tries": tries(calls), "says_not_looked": None if pictures else says_not_looked(reply)}
