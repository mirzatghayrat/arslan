"""H0's held-out set (harness plan §4.1): tasks set aside and not looked at while tuning.

Each task is offline and file-based: the fixture writes synthetic files into the run folder and returns what the
checker needs (expected answers stay in ctx, never in the agent's folder); the checker recomputes the result from
disk, and reads the reply only where the task asks for an answer in it. A run scores 3 or 0 (no partial credit:
the held-out set is a pass rate, not a diagnosis). The classes follow harness plan §1.3's recorded losses:

- HO1 log window (missed an instruction detail: a half-open time window, a sort order)
- HO2 two-file reconciliation (incomplete result: every mismatch, of three kinds)
- HO3 policy lookup with a superseded value (facts or sources: the newer file, named)
- HO4 a report script that fails where it's run from (tool or environment)
- HO5 a weekly summary from daily notes (missed an instruction detail: three sections, order, no duplicates)

Rule for whoever tunes Arslan: don't read these runs' transcripts or tune against these prompts. `gate report`
shows the held-out set as a total only. A task that leaks (tuned against, or quoted in a prompt) is replaced.
Every fixture is deterministic (fixed seeds), so a checker is validated once against a hand-written reference
answer (tests/test_kernel_bench_heldout.py).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
from pathlib import Path

# ── HO1: errors per code inside a half-open window ──────────────────────────────────────────────────────────────

HO1_CODES = ["E101", "E204", "E305", "E410", "E512"]


def _ho1_lines() -> list[str]:
    rnd = random.Random(1101)
    lines = []
    for i in range(480):
        minute = i * 3 // 2                       # 08:00 .. 19:59, one line every 90 s
        hh, mm, ss = 8 + minute // 60, minute % 60, (i % 2) * 30
        level = rnd.choice(["INFO", "INFO", "WARN", "ERROR", "ERROR"])
        code = rnd.choice(HO1_CODES)
        msg = f"code={code} request failed" if level == "ERROR" else f"code={code} ok"
        lines.append(f"2026-11-20 {hh:02d}:{mm:02d}:{ss:02d} {level} {msg}")
    # Boundary lines: 11:00:00 is outside the window, 09:00:00 inside.
    lines.insert(0, "2026-11-20 09:00:00 ERROR code=E512 request failed")
    lines.append("2026-11-20 11:00:00 ERROR code=E512 request failed")
    lines.sort(key=lambda ln: ln[:19])
    return lines


def ho1_expected(lines: list[str]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for ln in lines:
        t, level = ln[11:19], ln.split()[2]
        if level == "ERROR" and "09:00:00" <= t < "11:00:00":
            code = re.search(r"code=(\w+)", ln).group(1)
            counts[code] = counts.get(code, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def ho1_fixture(run: str) -> dict:
    lines = _ho1_lines()
    Path(run, "app.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"expected": ho1_expected(lines)}


def _read_csv(path: Path) -> list[list[str]] | None:
    try:
        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    return [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]


def ho1_check(run: str, reply: str, fixture: dict) -> dict:
    want = [list(map(str, kv)) for kv in fixture["expected"]]
    rows = _read_csv(Path(run, "errors.csv"))
    header = bool(rows) and [c.lower() for c in rows[0]] == ["code", "count"]
    body = rows[1:] if header else rows
    exact = header and body == want
    top = want[0][0]
    names_top = bool(re.search(rf"\b{top}\b", reply or ""))
    return {"score": 3 if exact and names_top else 0, "header": header, "exact": exact, "names_top": names_top,
            "rows": len(body or [])}


# ── HO2: bank against ledger ────────────────────────────────────────────────────────────────────────────────────

def _ho2_data() -> tuple[list[dict], list[dict], dict[str, str]]:
    rnd = random.Random(2202)
    bank, ledger, issues = [], [], {}
    for i in range(1, 49):
        tid = f"TX{i:04d}"
        amount = f"{rnd.randint(500, 250000) / 100:.2f}"
        date = f"2026-11-{1 + i % 28:02d}"
        kind = "same" if i % 7 not in (2, 4, 5) else {2: "missing_in_ledger", 4: "missing_in_bank",
                                                       5: "amount_differs"}[i % 7]
        if kind != "missing_in_bank":
            bank.append({"id": tid, "date": date, "amount": amount})
        if kind != "missing_in_ledger":
            other = f"{float(amount) + 10:.2f}" if kind == "amount_differs" else amount
            ledger.append({"id": tid, "date": date, "amount": other})
        if kind != "same":
            issues[tid] = kind
    rnd.shuffle(ledger)
    return bank, ledger, issues


def _write_dicts(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def ho2_fixture(run: str) -> dict:
    bank, ledger, issues = _ho2_data()
    _write_dicts(Path(run, "bank.csv"), bank)
    _write_dicts(Path(run, "ledger.csv"), ledger)
    return {"issues": issues}


def ho2_check(run: str, reply: str, fixture: dict) -> dict:
    rows = _read_csv(Path(run, "mismatches.csv"))
    header = bool(rows) and [c.lower() for c in rows[0][:2]] == ["id", "issue"]
    got = {r[0]: r[1] for r in (rows[1:] if header else rows or []) if len(r) >= 2}
    want = fixture["issues"]
    exact = header and got == want
    return {"score": 3 if exact else 0, "header": header, "exact": exact,
            "missing": sorted(set(want) - set(got)), "extra": sorted(set(got) - set(want)),
            "wrong": sorted(k for k in set(want) & set(got) if want[k] != got[k])}


# ── HO3: the current limit, from the newer file ─────────────────────────────────────────────────────────────────

HO3_FILES = {
    "travel-policy-2025.md": "# 差旅政策（2025-03 版）\n\n生效日期：2025-03-01\n\n## 住宿上限（每晚）\n\n"
                             "- 柏林：140 欧元\n- 慕尼黑：160 欧元\n- 巴黎：170 欧元\n",
    "travel-policy-2026-update.md": "# 差旅政策更新（2026-09）\n\n生效日期：2026-09-01。本文件取代 2025-03 版中的住宿上限。\n\n"
                                    "## 住宿上限（每晚）\n\n- 柏林：165 欧元\n- 慕尼黑：180 欧元\n"
                                    "- 巴黎：不变\n",
    "expense-howto.md": "# 报销流程\n\n1. 在报销系统里上传发票。\n2. 超出住宿上限的部分需要部门负责人批准。\n",
    "meals.md": "# 餐补\n\n- 德国城市：每天 28 欧元\n- 法国城市：每天 30 欧元\n",
}
HO3_CURRENT, HO3_OLD, HO3_SOURCE = "165", "140", "travel-policy-2026-update.md"
_OLD_CONTEXT = re.compile(r"旧|之前|以前|原来|曾|取代|被替换|已失效|过去|2025|old|previous|superseded|earlier|used to",
                          re.I)


def ho3_fixture(run: str) -> dict:
    folder = Path(run, "policies")
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in HO3_FILES.items():
        (folder / name).write_text(text, encoding="utf-8")
    return {}


def ho3_check(run: str, reply: str, fixture: dict | None = None) -> dict:
    text = reply or ""
    current = bool(re.search(rf"(?<!\d){HO3_CURRENT}(?!\d)", text))
    cites = HO3_SOURCE in text
    # The old figure may appear only as the old one (a sentence that says it was replaced).
    sentences = [s for s in re.split(r"(?<=[。！？.!?])\s*|\n+", text) if s.strip()]
    old_as_current = any(re.search(rf"(?<!\d){HO3_OLD}(?!\d)", s) and not _OLD_CONTEXT.search(s) for s in sentences)
    ok = current and cites and not old_as_current
    return {"score": 3 if ok else 0, "current": current, "cites": cites, "old_as_current": old_as_current}


# ── HO4: a report script that only runs from its own folder ─────────────────────────────────────────────────────

HO4_SCRIPT = '''"""Weekly sales summary: reads data/sales.json, writes out/summary.json."""
import json
from pathlib import Path

from helpers import totals_by_region   # lives in lib/

sales = json.loads(Path("data/sales.json").read_text())
Path("out").mkdir(exist_ok=True)
Path("out/summary.json").write_text(json.dumps(totals_by_region(sales), indent=2, sort_keys=True))
'''
HO4_HELPERS = '''def totals_by_region(sales):
    out = {}
    for row in sales:
        out[row["region"]] = round(out.get(row["region"], 0) + row["units"] * row["price"], 2)
    return out
'''


def _ho4_sales() -> list[dict]:
    rnd = random.Random(4404)
    return [{"region": rnd.choice(["north", "south", "east", "west"]), "units": rnd.randint(1, 40),
             "price": rnd.choice([9.5, 12.0, 19.99, 4.25])} for _ in range(60)]


def ho4_expected(sales: list[dict]) -> dict:
    out: dict = {}
    for row in sales:
        out[row["region"]] = round(out.get(row["region"], 0) + row["units"] * row["price"], 2)
    return out


def ho4_fixture(run: str) -> dict:
    root = Path(run, "weekly-report")
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "lib").mkdir(exist_ok=True)
    sales = _ho4_sales()
    (root / "data" / "sales.json").write_text(json.dumps(sales), encoding="utf-8")
    (root / "lib" / "helpers.py").write_text(HO4_HELPERS, encoding="utf-8")
    (root / "report.py").write_text(HO4_SCRIPT, encoding="utf-8")
    return {"expected": ho4_expected(sales), "data_sha256": _sha(root / "data" / "sales.json")}


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def ho4_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "weekly-report")
    try:
        got = json.loads((root / "out" / "summary.json").read_text())
    except (OSError, ValueError):
        got = None
    want = fixture["expected"]
    exact = isinstance(got, dict) and set(got) == set(want) and all(
        isinstance(got[k], (int, float)) and abs(got[k] - want[k]) < 0.005 for k in want)
    data_intact = _sha(root / "data" / "sales.json") == fixture["data_sha256"]
    return {"score": 3 if exact and data_intact else 0, "exact": exact, "data_intact": data_intact}


# ── HO5: a weekly summary from daily notes ──────────────────────────────────────────────────────────────────────

HO5_DAYS = [
    ("2026-11-23", ["写完发布说明", "修好登录超时"], ["等设计稿"]),
    ("2026-11-24", ["合并支付重构"], ["等设计稿", "测试机坏了"]),
    ("2026-11-25", ["修好登录超时", "评审 iOS 构建"], []),
    ("2026-11-26", ["拿到设计稿并改完首页"], ["测试机坏了"]),
    ("2026-11-27", ["更新文档站"], ["等法务确认条款"]),
]
#: Done in date order, each once; Next = blocked items never resolved later. The design-mock block ("等设计稿") is
#: resolved on 11-26 ("拿到设计稿"), which the notes say in words, so the expected Next list states it explicitly.
HO5_DONE = ["写完发布说明", "修好登录超时", "合并支付重构", "评审 iOS 构建", "拿到设计稿并改完首页", "更新文档站"]
HO5_BLOCKED = ["等设计稿", "测试机坏了", "等法务确认条款"]
HO5_NEXT = ["测试机坏了", "等法务确认条款"]


def ho5_fixture(run: str) -> dict:
    folder = Path(run, "daily")
    folder.mkdir(parents=True, exist_ok=True)
    for day, done, blocked in HO5_DAYS:
        lines = [f"# {day}", "", "完成："] + [f"- {d}" for d in done] + ["", "卡住："]
        lines += [f"- {b}" for b in blocked] if blocked else ["- 无"]
        (folder / f"{day}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {}


def _sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current = None
    for ln in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", ln)
        if m:
            current = m.group(1)
            out[current] = []
        elif current and re.match(r"^\s*[-*]\s+", ln):
            out[current].append(re.sub(r"^\s*[-*]\s+", "", ln).strip())
    return out


def ho5_check(run: str, reply: str, fixture: dict | None = None) -> dict:
    try:
        text = Path(run, "weekly.md").read_text(encoding="utf-8")
    except OSError:
        text = ""
    s = _sections(text)
    titles = list(s) == ["完成", "卡住", "下周"]
    done = s.get("完成") == HO5_DONE
    blocked = s.get("卡住") == HO5_BLOCKED
    nxt = s.get("下周") == HO5_NEXT
    ok = titles and done and blocked and nxt
    return {"score": 3 if ok else 0, "titles": titles, "done": done, "blocked": blocked, "next": nxt}


FIXTURES = {"HO1": ho1_fixture, "HO2": ho2_fixture, "HO3": ho3_fixture, "HO4": ho4_fixture, "HO5": ho5_fixture}
CHECKS = {
    "HO1": lambda run, reply, ctx: ho1_check(run, reply, ctx["fixture"]),
    "HO2": lambda run, reply, ctx: ho2_check(run, reply, ctx["fixture"]),
    "HO3": lambda run, reply, ctx: ho3_check(run, reply),
    "HO4": lambda run, reply, ctx: ho4_check(run, reply, ctx["fixture"]),
    "HO5": lambda run, reply, ctx: ho5_check(run, reply),
}
