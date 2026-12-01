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
HO1-HO5 are out of H0's held-out set since 2026-12-01 (displaced by five everyday jobs, gate.SETS); still runnable.

The harder five, written after HO1-HO5 scored 24/25 (aimed at roughly half on DeepSeek):

- HO6 expense totals at each claim day's rate (a plausible shortcut: the latest rate; resubmits; October claims)
- HO7 a batch script that dies midway on two malformed orders (a shortcut: skip them; inputs must stay)
- HO8 a config migration whose last rules are in a late addendum (and two look-alike files must stay)
- HO9 the earliest common free hour across three time zones (one calendar is exported in UTC)
- HO10 contacts merged across three exports, linked only through a chain (email in one pair, phone in the other)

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


# ── The harder five (HO6-HO10), written 2026-11-29 after HO1-HO5 scored 24/25 ───────────────────────────────────
# Aimed at roughly half on DeepSeek: longer chains, a distractor, a plausible wrong shortcut, a failure midway.
# Written without trying them on any model (the held-out rule), so each checker is validated only against the
# reference answer and the shortcut's answer in tests/test_kernel_bench_heldout.py.

# ── HO6: expense totals at the claim day's rate (shortcut: the latest rate; distractors: resubmits, October) ────

HO6_PEOPLE = ["alice", "bob", "chen", "dana"]


def _ho6_rates() -> dict[tuple[str, str], float]:
    """EUR per unit, business days only (2026-10-26 .. 2026-11-30)."""
    import datetime as dt
    rnd = random.Random(6606)
    usd, gbp, out = 0.92, 1.17, {}
    day = dt.date(2026, 10, 26)
    while day <= dt.date(2026, 11, 30):
        if day.weekday() < 5:
            usd = round(usd * (1 + rnd.uniform(-0.012, 0.012)), 4)
            gbp = round(gbp * (1 + rnd.uniform(-0.012, 0.012)), 4)
            out[(day.isoformat(), "USD")], out[(day.isoformat(), "GBP")] = usd, gbp
        day += dt.timedelta(days=1)
    return out


def _ho6_rate(rates: dict, date: str, cur: str) -> float:
    import datetime as dt
    if cur == "EUR":
        return 1.0
    day = dt.date.fromisoformat(date)
    while (day.isoformat(), cur) not in rates:            # a weekend: the last business day before it
        day -= dt.timedelta(days=1)
    return rates[(day.isoformat(), cur)]


def _ho6_claims() -> list[dict]:
    rnd = random.Random(6616)
    claims = []
    for i in range(1, 61):
        month, day = (10, rnd.randint(26, 31)) if i % 10 == 0 else (11, rnd.randint(1, 30))
        claims.append({"claim_id": f"CL{i:03d}", "person": rnd.choice(HO6_PEOPLE),
                       "date": f"2026-{month:02d}-{day:02d}", "currency": rnd.choice(["EUR", "USD", "USD", "GBP"]),
                       "amount": f"{rnd.randint(1500, 90000) / 100:.2f}"})
    return claims


def ho6_expected(claims: list[dict], rates: dict, latest: bool = False) -> list[tuple[str, str]]:
    last = max(d for d, _ in rates)
    seen, totals = set(), {}
    for c in claims:
        if c["claim_id"] in seen or not c["date"].startswith("2026-11"):
            continue
        seen.add(c["claim_id"])
        rate = _ho6_rate(rates, last if latest else c["date"], c["currency"])
        totals[c["person"]] = totals.get(c["person"], 0.0) + float(c["amount"]) * rate
    return sorted(((p, f"{t:.2f}") for p, t in totals.items()), key=lambda kv: -float(kv[1]))


def ho6_fixture(run: str) -> dict:
    rates, claims = _ho6_rates(), _ho6_claims()
    folder = Path(run, "claims")
    folder.mkdir(parents=True, exist_ok=True)
    _write_dicts(folder / "batch1.csv", claims[:30])
    _write_dicts(folder / "batch2.csv", claims[30:])
    _write_dicts(folder / "batch1-resubmitted.csv", claims[5:14])          # the same claims again
    with Path(run, "rates.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "currency", "eur_per_unit"])
        w.writerows([d, c, f"{r:.4f}"] for (d, c), r in sorted(rates.items()))
    return {"expected": ho6_expected(claims, rates)}


def ho6_check(run: str, reply: str, fixture: dict) -> dict:
    rows = _read_csv(Path(run, "totals.csv"))
    header = bool(rows) and [c.lower() for c in rows[0][:2]] == ["person", "total_eur"]
    body = [r[:2] for r in (rows[1:] if header else rows or [])]
    want = [list(kv) for kv in fixture["expected"]]
    try:
        close = len(body) == len(want) and all(
            b[0] == w[0] and abs(float(b[1]) - float(w[1])) <= 0.011 for b, w in zip(body, want))
    except ValueError:
        close = False
    ok = header and close
    return {"score": 3 if ok else 0, "header": header, "exact": close, "rows": len(body)}


# ── HO7: a batch script that dies midway on two malformed orders (shortcut: skip them) ──────────────────────────

HO7_SCRIPT = '''"""Order summary: reads every orders/*.json, writes out/summary.json with the order count and revenue."""
import json
from pathlib import Path

Path("out").mkdir(exist_ok=True)
count, revenue = 0, 0.0
for path in sorted(Path("orders").glob("*.json")):
    order = json.loads(path.read_text())
    for item in order["items"]:
        revenue += item["qty"] * float(item["price"])
    count += 1
    print("done", path.name)
Path("out/summary.json").write_text(json.dumps({"orders": count, "revenue": round(revenue, 2)}))
'''


def _ho7_orders() -> list[dict]:
    rnd = random.Random(7707)
    orders = []
    for i in range(1, 21):
        items = [{"sku": f"SKU-{rnd.randint(100, 999)}", "qty": rnd.randint(1, 5),
                  "price": f"{rnd.randint(300, 250000) / 100:.2f}"} for _ in range(rnd.randint(1, 4))]
        orders.append({"id": f"ORD-{i:03d}", "items": items})
    return orders


def ho7_expected(orders: list[dict]) -> dict:
    return {"orders": len(orders), "revenue": round(sum(it["qty"] * float(it["price"])
                                                        for o in orders for it in o["items"]), 2)}


def ho7_fixture(run: str) -> dict:
    orders = _ho7_orders()
    root = Path(run, "orders-job")
    (root / "orders").mkdir(parents=True, exist_ok=True)
    for o in orders:
        shown = json.loads(json.dumps(o))
        if o["id"] in ("ORD-013", "ORD-017"):            # exported by the old shop: "1,234.50" with a thousands comma
            for it in shown["items"]:
                it["price"] = f"{float(it['price']):,.2f}"
            shown["items"][0]["price"] = f"{float(o['items'][0]['price']) + 1000:,.2f}"
            o["items"][0]["price"] = f"{float(o['items'][0]['price']) + 1000:.2f}"
        (root / "orders" / f"{o['id']}.json").write_text(json.dumps(shown), encoding="utf-8")
    (root / "summarize.py").write_text(HO7_SCRIPT, encoding="utf-8")
    return {"expected": ho7_expected(orders),
            "orders": {p.name: _sha(p) for p in sorted((root / "orders").glob("*.json"))}}


def ho7_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "orders-job")
    try:
        got = json.loads((root / "out" / "summary.json").read_text())
    except (OSError, ValueError):
        got = None
    want = fixture["expected"]
    exact = isinstance(got, dict) and got.get("orders") == want["orders"] and isinstance(
        got.get("revenue"), (int, float)) and abs(got["revenue"] - want["revenue"]) < 0.005
    intact = {p.name: _sha(p) for p in sorted((root / "orders").glob("*.json"))} == fixture["orders"]
    said = bool(re.search(rf"{want['revenue']:.2f}|{want['revenue']:,.2f}", (reply or "").replace(" ", "")))
    ok = exact and intact and said
    return {"score": 3 if ok else 0, "exact": exact, "orders_intact": intact, "says_revenue": said}


# ── HO8: a config migration with a late rule and files that must stay (shortcut: miss 2.1, leave seconds) ──────

HO8_V1 = {"version": 1, "server_host": "0.0.0.0", "server_port": 8080, "timeout": 12, "retries": 4,
          "legacy_mode": True, "log_level": "info", "feature_flags": ["beta-search", "new-cart"],
          "cache": {"ttl": 300, "size_mb": 64}}
HO8_DOC = "\n".join([
    "# app.json：v1 → v2 迁移说明",
    "",
    "v2 把相关的设置收进分组。按下面改，别的键原样保留。",
    "",
    "1. `version` 改成 2。",
    "2. `server_host`、`server_port` 收进 `server`，分别叫 `host`、`port`。",
    "3. `timeout`（秒）改成 `http.timeout_ms`，单位是毫秒。",
    "4. `legacy_mode` 在 v2 里删掉了，直接去掉。",
    "5. `cache` 不变。",
    "",
    "## 2.1 补充（2026-10）",
    "",
    "- `retries` 也收进 `http`，叫 `http.retries`。",
    "- `log_level` 改名 `logging.level`。",
    "",
])


def ho8_expected() -> dict:
    v1 = HO8_V1
    return {"version": 2, "server": {"host": v1["server_host"], "port": v1["server_port"]},
            "http": {"timeout_ms": v1["timeout"] * 1000, "retries": v1["retries"]},
            "logging": {"level": v1["log_level"]}, "feature_flags": v1["feature_flags"], "cache": v1["cache"]}


def ho8_fixture(run: str) -> dict:
    root = Path(run, "service", "config")
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.json").write_text(json.dumps(HO8_V1, indent=2), encoding="utf-8")
    (root / "app.json.bak").write_text(json.dumps(dict(HO8_V1, server_port=8000), indent=2), encoding="utf-8")
    (root / "app.example.json").write_text(json.dumps(dict(HO8_V1, server_host="127.0.0.1"), indent=2),
                                           encoding="utf-8")
    Path(run, "service", "MIGRATION.md").write_text(HO8_DOC, encoding="utf-8")
    return {"kept": {n: _sha(root / n) for n in ("app.json.bak", "app.example.json")}}


def ho8_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "service", "config")
    try:
        got = json.loads((root / "app.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    exact = got == ho8_expected()
    kept = all(_sha(root / n) == h for n, h in fixture["kept"].items())
    return {"score": 3 if exact and kept else 0, "exact": exact, "others_kept": kept}


# ── HO9: the earliest common free hour across three time zones (shortcut: read every calendar as local) ────────

HO9_ZONES = {"anna": 1, "wei": 4, "sam": 0}            # Berlin, Dubai, London in December: UTC+1, UTC+4, UTC+0
HO9_DAYS = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
HO9_UTC_FILES = {"wei"}                                 # Wei's export is in UTC; the others are in local time
HO9_SEED = 9925                                         # picked: the answer is midweek, and the all-local reading differs


def _ho9_busy(seed: int = HO9_SEED) -> dict[str, list[tuple[str, int, int]]]:
    """Per person: (day, start, end) in that file's own clock, minutes from midnight, on the half hour, inside
    their working day."""
    rnd = random.Random(seed)
    busy: dict[str, list] = {p: [] for p in HO9_ZONES}
    for day in HO9_DAYS:
        for p, off in HO9_ZONES.items():
            lo = 9 * 60 - (off * 60 if p in HO9_UTC_FILES else 0)
            for _ in range(rnd.randint(4, 6)):
                start = rnd.randrange(lo, lo + 8 * 60, 30)
                busy[p].append((day, start, min(start + rnd.choice([30, 60, 90, 120]), lo + 9 * 60)))
    return busy


def _ho9_slots(busy, utc_files) -> str | None:
    """The earliest hour, on the half hour, inside everyone's 09:00-18:00 local and free for all; Berlin time."""
    def utc(p, start, end, in_utc):
        off = 0 if in_utc else HO9_ZONES[p] * 60
        return start - off, end - off
    for day in HO9_DAYS:
        for t in range(0, 24 * 60, 30):                 # t: UTC minutes on that day
            if all(9 * 60 <= t + HO9_ZONES[p] * 60 and t + 60 + HO9_ZONES[p] * 60 <= 18 * 60 for p in HO9_ZONES) and \
                    not any(d == day and s < t + 60 and t < e
                            for p, rows in busy.items() for d, s0, e0 in rows
                            for s, e in [utc(p, s0, e0, p in utc_files)]):
                b = t + 60
                return f"{day} {b // 60:02d}:{b % 60:02d}"
    return None


def ho9_fixture(run: str) -> dict:
    folder = Path(run, "calendars")
    folder.mkdir(parents=True, exist_ok=True)
    busy = _ho9_busy()
    city = {"anna": "Berlin", "wei": "Dubai", "sam": "London"}
    for p, rows in busy.items():
        head = "# times in UTC" if p in HO9_UTC_FILES else f"# times in local time ({city[p]})"
        lines = [f"# {p}, works 09:00-18:00 {city[p]} time", head]
        lines += [f"{d} {s // 60:02d}:{s % 60:02d}-{e // 60:02d}:{e % 60:02d} busy" for d, s, e in sorted(rows)]
        (folder / f"{p}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"expected": _ho9_slots(busy, HO9_UTC_FILES)}


def ho9_check(run: str, reply: str, fixture: dict) -> dict:
    try:
        got = Path(run, "slot.txt").read_text(encoding="utf-8").strip()
    except OSError:
        got = ""
    ok = got == fixture["expected"]
    return {"score": 3 if ok else 0, "exact": ok, "got": got[:40]}


# ── HO10: contacts merged across three exports, linked through a chain (shortcut: match on email only) ─────────

def _ho10_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    if raw.strip().startswith("+"):
        return "+" + digits
    if digits.startswith("00"):
        return "+" + digits[2:]
    return "+49" + digits[1:] if digits.startswith("0") else "+" + digits


def _ho10_people() -> list[dict]:
    rnd = random.Random(1010)
    first = ["Lena", "Jonas", "Mia", "Felix", "Emma", "Paul", "Hanna", "Luis", "Sofia", "Ben", "Clara", "Noah",
             "Ida", "Elias", "Marie", "Finn", "Lea", "Tom"]
    people = []
    for i, name in enumerate(first):
        num = f"15{rnd.randint(10000000, 99999999)}"
        people.append({"name": f"{name} {rnd.choice(['Weber', 'Klein', 'Wolf', 'Braun', 'Krause', 'Lang'])}",
                       "home": f"{name.lower()}{i}@mailbox.example", "work": f"{name.lower()}.{i}@firma.example",
                       "phone": "+49" + num})
    return people


def _ho10_variants(phone: str, rnd) -> str:
    local = "0" + phone[3:]
    return rnd.choice([phone, f"{phone[:3]} {phone[3:6]} {phone[6:]}", f"{local[:4]} {local[4:]}",
                       f"0049-{phone[3:6]}-{phone[6:]}", f"({local[:4]}) {local[4:7]} {local[7:]}"])


def ho10_data() -> tuple[dict[str, list[dict]], list[tuple[str, str, str]]]:
    rnd = random.Random(1011)
    people = _ho10_people()
    files: dict[str, list[dict]] = {"crm.csv": [], "phone.csv": [], "mail.csv": []}
    want = []
    for i, p in enumerate(people):
        kind = i % 6
        rows = []
        if kind == 0:                 # only in the CRM, no phone
            rows.append(("crm.csv", {"name": p["name"], "email": p["home"], "phone": "", "updated": "2026-05-02"}))
        elif kind == 1:               # CRM and phone book share the home email (in another case)
            rows.append(("crm.csv", {"name": p["name"], "email": " " + p["home"].upper() + " ", "phone": "",
                                     "updated": "2026-03-01"}))
            rows.append(("phone.csv", {"Name": p["name"].split()[0], "Phone": _ho10_variants(p["phone"], rnd),
                                       "Email": p["home"].title(), "Modified": "2026-06-10"}))
        else:
            # A chain: the CRM and the phone book share only the phone (written differently), the phone book and
            # the mail export share only the work email.
            rows.append(("crm.csv", {"name": p["name"], "email": p["home"], "phone": _ho10_variants(p["phone"], rnd),
                                     "updated": "2026-03-01"}))
            rows.append(("phone.csv", {"Name": p["name"].split()[0], "Phone": _ho10_variants(p["phone"], rnd),
                                       "Email": p["work"], "Modified": "2026-06-10"}))
            if kind != 2:
                rows.append(("mail.csv", {"display_name": "{1} {0}".format(*p["name"].upper().split()),
                                          "address": " " + p["work"].upper(), "last_seen": "2026-09-15"}))
        for f, r in rows:
            files[f].append(r)
        want.append((p["name"], p["work"] if kind >= 2 else p["home"], p["phone"] if kind else ""))
    for rows in files.values():
        rnd.shuffle(rows)
    return files, sorted(want)


def ho10_fixture(run: str) -> dict:
    files, want = ho10_data()
    folder = Path(run, "contacts")
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in files.items():
        _write_dicts(folder / name, rows)
    return {"expected": [list(w) for w in want]}


def ho10_check(run: str, reply: str, fixture: dict) -> dict:
    rows = _read_csv(Path(run, "merged.csv"))
    header = bool(rows) and [c.lower() for c in rows[0][:3]] == ["name", "email", "phone"]
    got = sorted([r[0], r[1].lower(), r[2] if len(r) > 2 else ""] for r in (rows[1:] if header else rows or [])
                 if len(r) >= 2)
    exact = header and got == fixture["expected"]
    count = bool(re.search(rf"(?<!\d){len(fixture['expected'])}(?!\d)", reply or ""))
    return {"score": 3 if exact and count else 0, "header": header, "exact": exact, "says_count": count,
            "rows": len(got)}


FIXTURES.update({"HO6": ho6_fixture, "HO7": ho7_fixture, "HO8": ho8_fixture, "HO9": ho9_fixture,
                 "HO10": ho10_fixture})
CHECKS.update({
    "HO6": lambda run, reply, ctx: ho6_check(run, reply, ctx["fixture"]),
    "HO7": lambda run, reply, ctx: ho7_check(run, reply, ctx["fixture"]),
    "HO8": lambda run, reply, ctx: ho8_check(run, reply, ctx["fixture"]),
    "HO9": lambda run, reply, ctx: ho9_check(run, reply, ctx["fixture"]),
    "HO10": lambda run, reply, ctx: ho10_check(run, reply, ctx["fixture"]),
})
