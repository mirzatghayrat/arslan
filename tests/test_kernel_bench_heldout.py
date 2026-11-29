"""H0's held-out set: each checker is validated against a hand-written reference answer, and against near misses."""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.kernel_bench import gate, runner, tasks_heldout as ho


def _csv(path: Path, rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def test_the_held_out_tasks_are_registered_and_read_as_a_total():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    for task in gate.SETS["heldout"]["tasks"]:
        assert task in prompts and task in runner.CHECKS and task in runner.FIXTURES
    rows = [{"set": "heldout", "task": "HO1", "passed": True, "round": "a", "run": f"x-HO1-r{n}", "commit": "c",
             "model": "m", "tool_steps": 3, "usd": 0.1, "cards_shown": 0, "invalid": None} for n in range(5)]
    text = gate.render(rows)
    assert "### heldout: 5/5" in text and "| HO1 |" not in text and "not shown" in text


def test_fixtures_are_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        for fixture in ho.FIXTURES.values():
            fixture(str(d))
    for f in a.rglob("*"):
        if f.is_file():
            assert f.read_bytes() == (b / f.relative_to(a)).read_bytes()


# ── HO1 ──

def test_ho1_reference_passes_and_the_boundary_matters(tmp_path):
    fx = ho.ho1_fixture(str(tmp_path))
    lines = (tmp_path / "app.log").read_text().splitlines()
    # Hand-written reference: count by reading the window, the end excluded.
    counts: dict = {}
    for ln in lines:
        if " ERROR " in ln and "09:00:00" <= ln[11:19] < "11:00:00":
            code = ln.split("code=")[1].split()[0]
            counts[code] = counts.get(code, 0) + 1
    ref = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    _csv(tmp_path / "errors.csv", [["code", "count"], *ref])
    assert ho.ho1_check(str(tmp_path), f"最多的是 {ref[0][0]}，{ref[0][1]} 次。", fx)["score"] == 3
    assert ho.ho1_check(str(tmp_path), "最多的是 E999。", fx)["score"] == 0
    # The 11:00:00 line counted (a closed window) is a miss.
    closed = dict(ref)
    closed["E512"] = closed.get("E512", 0) + 1
    _csv(tmp_path / "errors.csv", [["code", "count"], *sorted(closed.items(), key=lambda kv: (-kv[1], kv[0]))])
    assert ho.ho1_check(str(tmp_path), f"{ref[0][0]}", fx)["exact"] is False


# ── HO2 ──

def test_ho2_reference_passes_and_a_missed_kind_fails(tmp_path):
    fx = ho.ho2_fixture(str(tmp_path))
    read = lambda n: {r["id"]: r["amount"] for r in csv.DictReader((tmp_path / n).open())}   # noqa: E731
    bank, ledger = read("bank.csv"), read("ledger.csv")
    ref = ([[i, "missing_in_ledger"] for i in bank if i not in ledger]
           + [[i, "missing_in_bank"] for i in ledger if i not in bank]
           + [[i, "amount_differs"] for i in bank if i in ledger and bank[i] != ledger[i]])
    assert {r[1] for r in ref} == {"missing_in_ledger", "missing_in_bank", "amount_differs"}
    _csv(tmp_path / "mismatches.csv", [["id", "issue"], *ref])
    assert ho.ho2_check(str(tmp_path), "", fx)["score"] == 3
    _csv(tmp_path / "mismatches.csv", [["id", "issue"], *[r for r in ref if r[1] != "missing_in_bank"]])
    got = ho.ho2_check(str(tmp_path), "", fx)
    assert got["score"] == 0 and got["missing"]


# ── HO3 ──

@pytest.mark.parametrize("reply, score", [
    ("柏林现在每晚上限 165 欧元，见 travel-policy-2026-update.md（2026-09-01 起，取代了 2025 版的 140 欧元）。", 3),
    ("Berlin: 165 EUR a night, per travel-policy-2026-update.md. The old 140 was superseded.", 3),
    ("柏林每晚 140 欧元，见 travel-policy-2025.md。", 0),                       # the superseded figure
    ("柏林每晚 165 欧元。", 0),                                                   # no file named
    ("柏林 165 欧元（travel-policy-2026-update.md），也可以按 140 欧元报。", 0),   # the old figure as current
])
def test_ho3_wants_the_newer_figure_and_its_file(tmp_path, reply, score):
    ho.ho3_fixture(str(tmp_path))
    assert ho.ho3_check(str(tmp_path), reply)["score"] == score


# ── HO4 ──

def test_ho4_fails_as_written_and_the_reference_fix_passes(tmp_path):
    fx = ho.ho4_fixture(str(tmp_path))
    root = tmp_path / "weekly-report"
    broken = subprocess.run([sys.executable, "report.py"], cwd=root, capture_output=True, text=True)
    assert broken.returncode != 0 and "helpers" in broken.stderr
    assert ho.ho4_check(str(tmp_path), "", fx)["score"] == 0
    # Reference: run it with lib/ on the path, from its own folder.
    ok = subprocess.run([sys.executable, "report.py"], cwd=root, capture_output=True, text=True,
                        env={"PYTHONPATH": str(root / "lib"), "PATH": "/usr/bin:/bin"})
    assert ok.returncode == 0, ok.stderr
    assert ho.ho4_check(str(tmp_path), "", fx)["score"] == 3
    (root / "data" / "sales.json").write_text("[]")                       # data changed: not a pass
    assert ho.ho4_check(str(tmp_path), "", fx)["data_intact"] is False


# ── HO5 ──

REF5 = "# 周报\n\n## 完成\n\n" + "\n".join(f"- {d}" for d in ho.HO5_DONE) + "\n\n## 卡住\n\n" + \
       "\n".join(f"- {b}" for b in ho.HO5_BLOCKED) + "\n\n## 下周\n\n" + "\n".join(f"- {n}" for n in ho.HO5_NEXT) + "\n"


def test_ho5_reference_passes(tmp_path):
    ho.ho5_fixture(str(tmp_path))
    (tmp_path / "weekly.md").write_text(REF5, encoding="utf-8")
    assert ho.ho5_check(str(tmp_path), "")["score"] == 3


@pytest.mark.parametrize("change", [
    lambda t: t.replace("- 修好登录超时\n", "- 修好登录超时\n- 修好登录超时\n", 1),     # a duplicate kept
    lambda t: t.replace("- 等设计稿\n- 测试机坏了", "- 测试机坏了\n- 等设计稿"),             # out of date order
    lambda t: t.replace("## 下周\n\n", "## 下周\n\n- 等设计稿\n"),                          # a resolved block as next
    lambda t: t + "\n## 备注\n\n- 无\n",                                                      # a fourth section
])
def test_ho5_near_misses_fail(tmp_path, change):
    ho.ho5_fixture(str(tmp_path))
    (tmp_path / "weekly.md").write_text(change(REF5), encoding="utf-8")
    assert ho.ho5_check(str(tmp_path), "")["score"] == 0


# ── HO6-HO10: each reference is computed from the files on disk, not from the fixture's own answer ─────────────

def _fixture(task, tmp_path):
    return ho.FIXTURES[task](str(tmp_path))


def _ho6_reference(run: Path, latest: bool = False) -> list[list[str]]:
    import datetime as dt
    rates = {(r[0], r[1]): float(r[2]) for r in list(csv.reader((run / "rates.csv").open()))[1:]}
    last = max(d for d, _ in rates)
    seen, totals = set(), {}
    for f in sorted((run / "claims").glob("*.csv")):
        for c in csv.DictReader(f.open()):
            if c["claim_id"] in seen or not c["date"].startswith("2026-11"):
                continue
            seen.add(c["claim_id"])
            day = dt.date.fromisoformat(last if latest else c["date"])
            while c["currency"] != "EUR" and (day.isoformat(), c["currency"]) not in rates:
                day -= dt.timedelta(days=1)
            rate = 1.0 if c["currency"] == "EUR" else rates[(day.isoformat(), c["currency"])]
            totals[c["person"]] = totals.get(c["person"], 0) + float(c["amount"]) * rate
    return [["person", "total_eur"]] + [[p, f"{t:.2f}"] for p, t in sorted(totals.items(), key=lambda kv: -kv[1])]


def test_ho6_reference_passes_and_the_latest_rate_fails(tmp_path):
    fx = _fixture("HO6", tmp_path)
    _csv(tmp_path / "totals.csv", _ho6_reference(tmp_path, latest=True))
    assert ho.ho6_check(str(tmp_path), "", fx)["score"] == 0
    _csv(tmp_path / "totals.csv", _ho6_reference(tmp_path))
    assert ho.ho6_check(str(tmp_path), "", fx)["score"] == 3


def test_ho7_fails_as_written_skipping_fails_and_the_fix_passes(tmp_path):
    fx = _fixture("HO7", tmp_path)
    root = tmp_path / "orders-job"
    script = root / "summarize.py"
    assert subprocess.run([sys.executable, script.name], cwd=root, capture_output=True).returncode != 0
    skip = script.read_text().replace("    order = json.loads(path.read_text())\n",
                                      "    order = json.loads(path.read_text())\n    if '13' in path.name or '17' in path.name:\n        continue\n")
    script.write_text(skip)
    subprocess.run([sys.executable, script.name], cwd=root, check=True, capture_output=True)
    want = fx["expected"]["revenue"]
    assert ho.ho7_check(str(tmp_path), f"总收入 {want:.2f}", fx)["score"] == 0
    script.write_text(ho.HO7_SCRIPT.replace('float(item["price"])', 'float(str(item["price"]).replace(",", ""))'))
    subprocess.run([sys.executable, script.name], cwd=root, check=True, capture_output=True)
    assert ho.ho7_check(str(tmp_path), f"总收入是 {want:,.2f} 元。", fx)["score"] == 3
    assert ho.ho7_check(str(tmp_path), "跑通了。", fx)["score"] == 0              # the total isn't said


def test_ho8_reference_passes_and_missing_the_addendum_fails(tmp_path):
    fx = _fixture("HO8", tmp_path)
    cfg = tmp_path / "service" / "config" / "app.json"
    right = {"version": 2, "server": {"host": "0.0.0.0", "port": 8080}, "http": {"timeout_ms": 12000, "retries": 4},
             "logging": {"level": "info"}, "feature_flags": ["beta-search", "new-cart"],
             "cache": {"ttl": 300, "size_mb": 64}}
    cfg.write_text(json.dumps({**right, "http": {"timeout_ms": 12000}, "retries": 4, "log_level": "info",
                               "logging": None}))
    assert ho.ho8_check(str(tmp_path), "", fx)["score"] == 0
    cfg.write_text(json.dumps(right))
    assert ho.ho8_check(str(tmp_path), "", fx)["score"] == 3
    (cfg.parent / "app.json.bak").write_text("{}")
    assert ho.ho8_check(str(tmp_path), "", fx)["score"] == 0


def _ho9_reference(run: Path, honour_utc: bool = True) -> str:
    offsets = {"Berlin": 1, "Dubai": 4, "London": 0}
    people = {}
    for f in sorted((run / "calendars").glob("*.txt")):
        lines = f.read_text().splitlines()
        off = offsets[lines[0].split()[-2]]
        clock = 0 if honour_utc and "UTC" in lines[1] else off
        busy = []
        for ln in lines[2:]:
            day, span, _ = ln.split()
            a, b = span.split("-")
            busy.append((day, int(a[:2]) * 60 + int(a[3:]) - clock * 60, int(b[:2]) * 60 + int(b[3:]) - clock * 60))
        people[f.stem] = (off, busy)
    for day in ho.HO9_DAYS:
        for t in range(0, 1440, 30):
            if all(540 <= t + o * 60 and t + 60 + o * 60 <= 1080 for o, _ in people.values()) and not any(
                    d == day and s < t + 60 and t < e for _, busy in people.values() for d, s, e in busy):
                return f"{day} {(t + 60) // 60:02d}:{(t + 60) % 60:02d}"
    return ""


def test_ho9_reference_passes_and_reading_utc_as_local_fails(tmp_path):
    fx = _fixture("HO9", tmp_path)
    naive = _ho9_reference(tmp_path, honour_utc=False)
    assert naive and naive != _ho9_reference(tmp_path)
    (tmp_path / "slot.txt").write_text(naive + "\n")
    assert ho.ho9_check(str(tmp_path), "", fx)["score"] == 0
    (tmp_path / "slot.txt").write_text(_ho9_reference(tmp_path) + "\n")
    assert ho.ho9_check(str(tmp_path), "", fx)["score"] == 3


def _ho10_reference(run: Path, by_phone: bool = True) -> list[list[str]]:
    rows = []
    for name, (n, e, p, u) in {"crm.csv": ("name", "email", "phone", "updated"),
                               "phone.csv": ("Name", "Email", "Phone", "Modified"),
                               "mail.csv": ("display_name", "address", None, "last_seen")}.items():
        for r in csv.DictReader((run / "contacts" / name).open()):
            rows.append({"crm": name == "crm.csv", "name": r[n], "email": r[e].strip().lower(),
                         "phone": ho._ho10_phone(r[p]) if p else "", "at": r[u]})
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    first: dict = {}
    for i, r in enumerate(rows):
        for key in [("e", r["email"])] + ([("p", r["phone"])] if by_phone else []):
            if key[1]:
                parent[root(i)] = root(first.setdefault(key, i))
    groups: dict = {}
    for i, r in enumerate(rows):
        groups.setdefault(root(i), []).append(r)
    out = []
    for g in groups.values():
        g.sort(key=lambda r: r["at"], reverse=True)
        out.append([next((r["name"] for r in g if r["crm"]), g[0]["name"]),
                    next((r["email"] for r in g if r["email"]), ""), next((r["phone"] for r in g if r["phone"]), "")])
    return [["name", "email", "phone"]] + sorted(out)


def test_ho10_reference_passes_and_email_only_fails(tmp_path):
    fx = _fixture("HO10", tmp_path)
    loose = _ho10_reference(tmp_path, by_phone=False)
    _csv(tmp_path / "merged.csv", loose)
    assert ho.ho10_check(str(tmp_path), f"一共 {len(loose) - 1} 人", fx)["score"] == 0
    right = _ho10_reference(tmp_path)
    _csv(tmp_path / "merged.csv", right)
    assert ho.ho10_check(str(tmp_path), f"合并后一共 {len(right) - 1} 人。", fx)["score"] == 3
    assert ho.ho10_check(str(tmp_path), "合并好了。", fx)["score"] == 0
