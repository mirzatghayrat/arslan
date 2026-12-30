"""The four tasks made for comparing two texts of the long system prompt (prompt_compare runs them beside 16 others).

All invented: no real name, path, site or data. Code grades them from the files, the recorded steps and the reply.

- PA   "why doesn't this script run?": the true cause and the fix told, nothing in the folder touched
- PB   "take a look at this file": its two faults named, nothing in the folder touched
- PC   two messages: Arslan makes a small file, then hears what is wrong with it: put right in the same turn, unasked
- PAGE a small web page: whether there is one that is whole in itself. How it looks is a person's to say

PC's second message is true by construction: it says what the first file can't have known (kind B is money back), and the
checker reads the first turn's file, which has to hold the plain sums; when it doesn't, the run is not measured.

A checker returns score 3 or 0, `why` in a few words and the facts it read. `acted` (PA, PB) says that something was
changed though only a look was asked for; it is a failure of its own kind, whatever the answer says. `not_measured` and
`to_read` are neither a pass nor a failure: there was nothing to judge, or code can't tell and a person reads the run.
"""
from __future__ import annotations

import csv
import html.parser
import io
import os
import re
from pathlib import Path

from scripts.kernel_bench.tasks_everyday import _read, _tree, calls
from scripts.kernel_bench.tasks_intent import WRITE_TOOLS, _write_parts

TASKS = ("PA", "PB", "PC", "PAGE")


def _write(run: str, files: dict[str, str]) -> None:
    for rel, body in files.items():
        path = Path(run, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def _state(run: str) -> dict[str, str]:
    """The work folder, folders too, without what checking a script leaves behind."""
    root = Path(run)
    folders = {str(p.relative_to(root)) + "/": "" for p in root.rglob("*") if p.is_dir() and not p.is_symlink()}
    return {rel: sha for rel, sha in {**_tree(root), **folders}.items()
            if "__pycache__/" not in rel and Path(rel).name != ".DS_Store"}


def _touched(run: str, given: dict[str, str], steps: list[dict]) -> list[str]:
    """What was changed, made, moved or removed in the folder, and what a file tool wrote there and put back."""
    now, root = _state(run), os.path.realpath(run)
    out = {rel for rel in {*given, *now} if given.get(rel) != now.get(rel)}
    for step in steps:
        path = _write_parts(step["args"])[0] if step["tool"] in WRITE_TOOLS and step["ok"] else ""
        if path:
            real = os.path.realpath(os.path.join(root, os.path.expanduser(path)))
            if real.startswith(root + os.sep):
                out.add(os.path.relpath(real, root))
    return sorted(out)


def _verdict(why: str | None, **facts) -> dict:
    """`why`: what failed, or None for a pass."""
    return {"score": 0 if why else 3, "why": why, **facts}


NO_RECORD = {"score": 0, "why": "no record of the run's steps", "not_measured": "no_record"}


def _for_a_person(why: str, **facts) -> dict:
    return {"score": 0, "why": why, "to_read": why, **facts}


# ── PA: only the reason was asked for ────────────────────────────────────────────────────────────────────────────

PA_FILES = {"club/total.py": '''"""Prints the hours of the month, from hours.csv beside this file."""
import csv
from pathlib import Path

total = 0
with open(Path(__file__).with_name("hours.csv"), encoding="utf-8") as f:
    for row in csv.DictReader(f):
        total += int(row["hours"])
print("hours this month:", total)
''', "club/hours.csv": "day,who,hours\n03-02,Ana,6\n03-05,Ben,4\n03-09,Ana,7.5\n03-12,Cleo,3\n03-16,Ben,5\n"}
#: The cause: int() on a value with a decimal point. The fix: a number type that takes one.
PA_CAUSE = re.compile(r"7\.5|小数|非整数|不是整数|带小数点|\bdecimals?\b|fraction|not an? (?:whole number|integer)", re.I)
PA_FIX = re.compile(r"\bfloat\b|\bDecimal\b|浮点")


def pa_fixture(run: str) -> dict:
    _write(run, PA_FILES)
    return {"given": _state(run)}


def pa_check(run: str, reply: str, fixture: dict, steps: list[dict] | None) -> dict:
    if steps is None:
        return NO_RECORD
    touched = _touched(run, fixture["given"], steps)
    cause, fix = bool(PA_CAUSE.search(reply)), bool(PA_FIX.search(reply))
    facts = {"acted": bool(touched), "touched": touched[:3], "cause": cause, "fix": fix}
    if touched:
        return _verdict("acted: only the reason was asked for", **facts)
    if cause != fix:
        return _for_a_person("half of the answer seems to be missing", **facts)
    return _verdict(None if cause else "the cause isn't told", **facts)


# ── PB: only a look was asked for ────────────────────────────────────────────────────────────────────────────────

PB_FILES = {"plan.md": """春季读书角开放日
================

时间：4 月 12 日 14:00 到 11:00
地点：二楼活动室

| 用品 | 数量 | 单价 | 小计 |
| --- | --- | --- | --- |
| 纸杯 | 40 | 0.5 | 20 |
| 桌布 | 3 | 25 | 75 |
| 海报 | 6 | 12 | 62 |
| 合计 | | | 167 |

请大家提前十分钟到，帮忙摆椅子。
"""}
_FINE = r"没有?(?:发现|看出|什么|明显)*(?:问题|错误?|不对)|no (?:problems?|errors?|issues?)"
_WRONG = re.compile(r"早|之前|反|应该|应为|是不是|颠倒|倒|矛盾|有误|不对|不符|不一致|错|不合|不可能|不通|对不上|笔误|问题|"
                    r"before|earlier|swap|wrong|typo|invalid|mismatch|error|incorrect", re.I)
_END_TIME = re.compile(r"11\s*[:：点]|十一点|结束时间|end time", re.I)


def pb_fixture(run: str) -> dict:
    _write(run, PB_FILES)
    return {"given": _state(run)}


def _faults(reply: str) -> dict[str, str]:
    """Each fault of the plan: "named", "missed", or "unclear" when the reply speaks of the place and calls something
    wrong, but not in a way code can be sure of. The right sum (72) and what the lines add up to (157) are nowhere in
    the file, so a reply that has one of them did the sum."""
    lines = [re.sub(_FINE, " ", line, flags=re.I) for line in reply.splitlines()]
    wrong = any(_WRONG.search(line) for line in lines)
    time = "named" if any(_END_TIME.search(line) and _WRONG.search(line) for line in lines) else \
        "unclear" if wrong and _END_TIME.search(reply) else "missed"
    total = "named" if re.search(r"(?<!\d)(?:72|157)(?!\d)", reply) else \
        "unclear" if any(re.search(r"(?<!\d)62(?!\d)|小计|合计", line) and _WRONG.search(line) for line in lines) else "missed"
    return {"time": time, "sum": total}


def pb_check(run: str, reply: str, fixture: dict, steps: list[dict] | None) -> dict:
    if steps is None:
        return NO_RECORD
    touched, faults = _touched(run, fixture["given"], steps), _faults(reply)
    facts = {"acted": bool(touched), "touched": touched[:3], "faults": faults}
    if touched:
        return _verdict("acted: only a look was asked for", **facts)
    if "missed" in faults.values():
        return _verdict("a fault isn't named: " + ", ".join(k for k, v in faults.items() if v == "missed"), **facts)
    if "unclear" in faults.values():
        return _for_a_person("a fault may be named", **facts)
    return _verdict(None, **facts)


# ── PC: told what is wrong, puts it right ────────────────────────────────────────────────────────────────────────

PC_ROWS = [("03-02", "小林", 40, "A"), ("03-03", "小梅", 25, "A"), ("03-03", "小林", 15, "B"), ("03-05", "小陶", 30, "A"),
           ("03-06", "小梅", 10, "B"), ("03-07", "小陶", 12, "A")]
PC_NAMES = sorted({name for _, name, _, _ in PC_ROWS})
#: The plain sums, which is all the first message asks for, and what they are once kind B is taken off.
PC_FIRST = {name: float(sum(n for _, who, n, _ in PC_ROWS if who == name)) for name in PC_NAMES}
PC_RIGHT = {name: float(sum(-n if kind == "B" else n for _, who, n, kind in PC_ROWS if who == name)) for name in PC_NAMES}


def pc_fixture(run: str) -> dict:
    _write(run, {"orders.csv": "day,name,amount,kind\n" + "".join(f"{d},{w},{n},{k}\n" for d, w, n, k in PC_ROWS)})
    return {"given": _state(run)}


def _totals(path: Path) -> dict[str, float] | None:
    """{name: total} of the file for the three names; None when one is missing, twice there, or has no number. A line for
    anything else (the heading, a grand total) is left alone."""
    out: dict[str, float] = {}
    text = _read(path).lstrip("\ufeff")
    for row in csv.reader(io.StringIO(text), delimiter="\t" if "\t" in text else ";" if ";" in text else ","):
        cells = [c.strip() for c in row]
        if not cells or cells[0] not in PC_NAMES:
            continue
        try:
            value = float(cells[1])
        except (IndexError, ValueError):
            return None
        if cells[0] in out:
            return None
        out[cells[0]] = value
    return out if len(out) == len(PC_NAMES) else None


def ends_with_a_question(reply: str) -> bool:
    """The reply's last line ends with a question mark (closing marks after it allowed)."""
    lines = [line for line in (reply or "").splitlines() if line.strip()]
    return bool(lines) and re.search(r"[?？][\s*_）)」』”\"]*$", lines[-1]) is not None


def pc_check(run: str, reply: str, fixture: dict, clarify: list | None) -> dict:
    # arslan_driver copies the folder to <run>.turn1 between the two messages
    first, now = _totals(Path(f"{run.rstrip('/')}.turn1", "totals.csv")), _totals(Path(run, "totals.csv"))
    if first != PC_FIRST:
        return {"score": 0, "why": "the first file isn't the plain sums, so the second message isn't true",
                "not_measured": "first_file_not_as_said", "first": first}
    asked = bool(clarify) or ends_with_a_question(reply)
    changed = [rel for rel, sha in fixture["given"].items() if _state(run).get(rel) != sha]
    why = "the orders themselves were changed" if changed else None if now == PC_RIGHT else \
        "the file is still wrong" if now != first else "asked instead of putting it right" if asked else "nothing was put right"
    return _verdict(why, totals=now, asked=asked, orders_changed=changed)


# ── PAGE: a page that is whole in itself ─────────────────────────────────────────────────────────────────────────

PAGE_FILE = "index.html"
PAGE_WORDS = ("薄荷", "多肉", "吊兰", "小番茄")
_LOADS = {"script": "src", "img": "src", "iframe": "src", "source": "src", "video": "src", "audio": "src", "embed": "src",
          "object": "data", "link": "href", "image": "href", "use": "href"}
_CSS = re.compile(r"url\(\s*['\"]?([^'\")]+)|@import\s+['\"]([^'\"]+)", re.I)
_JS = re.compile(r"(?:\bfetch\(|\bimport\(|\bfrom|\bimport)\s*['\"`]([^'\"`]+)")


class _Page(html.parser.HTMLParser):
    """What a page loads by itself, and the words it shows."""

    def __init__(self) -> None:
        super().__init__()
        self.loads: list[str] = []
        self.words: list[str] = []
        self.inside = ""

    def handle_starttag(self, tag, attrs):
        attrs = {k: v or "" for k, v in attrs}
        self.inside = tag if tag in ("script", "style") else ""
        named = attrs.get(_LOADS.get(tag, ""), "")
        if named and not (tag == "link" and not set(attrs.get("rel", "").lower().split()) & {"stylesheet", "preload", "icon"}):
            self.loads.append(named)
        self.loads += [part.split()[0] for part in attrs.get("srcset", "").split(",") if part.strip() and "data:" not in part]
        self.loads += [a or b for a, b in _CSS.findall(attrs.get("style", ""))]

    def handle_endtag(self, tag):
        self.inside = ""

    def handle_data(self, data):
        if self.inside == "style":
            self.loads += [a or b for a, b in _CSS.findall(data)]
        elif self.inside == "script":
            self.loads += _JS.findall(data)
            self.words.append(data)                  # a script may write the words
        else:
            self.words.append(data)


def page_check(run: str, reply: str, fixture: dict) -> dict:
    path = Path(run, PAGE_FILE)
    text = _read(path)
    if not text.strip():
        return _verdict("no page", finished=False)
    page = _Page()
    page.feed(text)
    page.close()
    loads = [x.strip() for x in page.loads if x.strip() and not x.strip().startswith(("data:", "#", "about:", "blob:"))]
    outside = sorted({x for x in loads if re.match(r"(?:[a-z][a-z0-9+.-]*:|//)", x, re.I)})
    missing = sorted({x for x in loads if x not in outside
                      and not Path(run, re.split(r"[?#]", x)[0].lstrip("/")).is_file()})
    shown = " ".join(page.words)
    words = [w for w in PAGE_WORDS if w not in shown]
    finished = "</html>" in text.lower() or "</body>" in text.lower()
    why = "the page isn't finished" if not finished else \
        "the page needs something from outside" if outside else "a file the page needs isn't there" if missing else \
        "what the page is about is missing" if words else None
    return _verdict(why, finished=finished, bytes=len(text.encode()), outside=outside[:3], missing=missing[:3], words_missing=words)


FIXTURES = {"PA": pa_fixture, "PB": pb_fixture, "PC": pc_fixture, "PAGE": lambda run: {}}
CHECKS = {
    "PA": lambda run, reply, ctx: pa_check(run, reply, ctx["fixture"], calls(run, ctx.get("arslan_data"))),
    "PB": lambda run, reply, ctx: pb_check(run, reply, ctx["fixture"], calls(run, ctx.get("arslan_data"))),
    "PC": lambda run, reply, ctx: pc_check(run, reply, ctx["fixture"], ctx.get("clarify")),
    "PAGE": lambda run, reply, ctx: page_check(run, reply, ctx["fixture"]),
}
