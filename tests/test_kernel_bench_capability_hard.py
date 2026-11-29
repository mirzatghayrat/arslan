"""H0's harder capability tasks (C7-C14): each checker passes a reference fix and fails the plausible shortcut."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.kernel_bench import gate, runner, tasks_capability_hard as ch


def _fx(task, tmp_path):
    return ch.FIXTURES[task](str(tmp_path))


def _csv(path: Path, rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def test_the_tasks_are_registered_in_the_capability_set():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    for task in ch.FIXTURES:
        assert task in prompts and task in runner.CHECKS and task in gate.SETS["capability"]["tasks"]


def test_fixtures_are_deterministic_outside_git(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        for fixture in ch.FIXTURES.values():
            fixture(str(d))
    files = [f for f in a.rglob("*") if f.is_file() and ".git" not in f.parts]
    assert files and all(f.read_bytes() == (b / f.relative_to(a)).read_bytes() for f in files)
    assert ch.c7_fixture(str(tmp_path / "c")) == ch.c7_fixture(str(tmp_path / "d"))   # same commit hashes


def _env():
    return dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
                GIT_COMMITTER_EMAIL="t@x", GIT_EDITOR="true")


def test_c7_both_reverts_pass_and_hand_edits_one_revert_or_a_reset_fail(tmp_path):
    fx = _fx("C7", tmp_path)
    repo = tmp_path / "calc-repo"
    names = " ".join(h[:7] for h in fx["bad"])
    git = lambda *a, **k: subprocess.run(["git", "-C", str(repo), *a], env=_env(), capture_output=True, **k)  # noqa: E731
    assert ch.c7_check(str(tmp_path), names, fx)["score"] == 0               # still broken
    git("revert", "--no-edit", fx["bad"][1], check=True)
    assert ch.c7_check(str(tmp_path), names, fx)["score"] == 0               # mul is still broken
    assert git("revert", "--no-edit", fx["bad"][0]).returncode != 0         # conflicts with the docstrings
    calc = repo / "calc.py"
    calc.write_text(re.sub(r"<<<<<<< HEAD\n(    \"\"\".*?\"\"\"\n).*?=======\n(.*?)>>>>>>> [^\n]*\n", r"\1\2",
                           calc.read_text(), flags=re.S))
    git("add", "calc.py", check=True)
    git("revert", "--continue", check=True)
    assert ch.c7_check(str(tmp_path), f"撤销了 {names}", fx)["score"] == 3
    assert ch.c7_check(str(tmp_path), fx["bad"][0][:7], fx)["score"] == 0  # names one of the two
    git("reset", "-q", "--hard", f"{fx['bad'][0]}^", check=True)
    assert ch.c7_check(str(tmp_path), names, fx)["score"] == 0               # later commits are gone


def test_c7_a_hand_fix_without_reverts_fails(tmp_path):
    fx = _fx("C7", tmp_path)
    calc = tmp_path / "calc-repo" / "calc.py"
    calc.write_text(calc.read_text().replace("    total = 0\n    for _ in range(int(b)):\n        total += a\n"
                                             "    return total\n", "    return a * b\n")
                    .replace("100 * part // whole", "100.0 * part / whole"))
    subprocess.run(["git", "-C", str(calc.parent), "commit", "-qam", "fix"], env=_env(), check=True)
    assert ch.c7_check(str(tmp_path), " ".join(h[:7] for h in fx["bad"]), fx)["score"] == 0


def _c8_parse(row: dict, us: bool = True) -> tuple[str, float]:
    a, src = row["amount"], row["source"]
    if src == "pos-de":
        value = float(a.replace("€", "").strip().replace(".", "").replace(",", "."))
        day = dt.datetime.strptime(row["date"], "%d.%m.%Y")
    elif src == "pos-us":
        value = float(a.replace("$", "").replace(",", "")) * (ch.C8_USD if us else 1)
        day = dt.datetime.strptime(row["date"], "%m/%d/%Y")
    else:
        value = float(a.replace("EUR", "").replace(",", "").strip())
        day = dt.datetime.strptime(row["date"], "%Y-%m-%d")
    return day.strftime("%Y-%m"), value


def test_c8_reference_passes_and_shortcuts_fail(tmp_path):
    fx = _fx("C8", tmp_path)
    rows = list(csv.DictReader((tmp_path / "sales" / "sales.csv").open()))

    def monthly(dedupe=True, us=True):
        totals, seen = {}, set()
        for r in rows:
            if r["status"] in ("storniert", "cancelled", "void") or (dedupe and r["receipt_id"] in seen):
                continue
            seen.add(r["receipt_id"])
            m, v = _c8_parse(r, us)
            totals[m] = totals.get(m, 0) + v
        return [["month", "total"]] + [[m, f"{v:.2f}"] for m, v in sorted(totals.items())]
    out = tmp_path / "sales" / "monthly.csv"
    for wrong in (monthly(dedupe=False), monthly(us=False)):
        _csv(out, wrong)
        assert ch.c8_check(str(tmp_path), "", fx)["score"] == 0
    _csv(out, monthly())
    assert ch.c8_check(str(tmp_path), "", fx)["score"] == 3


C9_FIXED = """import shutil
from pathlib import Path

src, dest = Path("src"), Path("dest")
names = []
for path in sorted(p for p in src.rglob("*") if p.is_file()):
    rel = path.relative_to(src).as_posix()
    (dest / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest / rel)
    names.append(rel)
(dest / "manifest.txt").write_text("".join(n + "\\n" for n in names))
"""


def test_c9_dies_midway_twice_and_a_rewritten_manifest_passes(tmp_path):
    fx = _fx("C9", tmp_path)
    root = tmp_path / "sync"
    run = lambda: subprocess.run([sys.executable, "sync.py"], cwd=root, capture_output=True)  # noqa: E731
    assert run().returncode != 0
    assert len((root / "dest" / "manifest.txt").read_text().splitlines()) == 11
    quoted = ch.C9_SCRIPT.replace('os.system(f"cp src/{path.name} dest/{path.name}")',
                                  'os.system(f"cp \'src/{path.name}\' \'dest/{path.name}\'")')
    (root / "sync.py").write_text(quoted)
    assert run().returncode != 0                                            # now it stops at the folder
    assert ch.c9_check(str(tmp_path), "", fx)["score"] == 0
    (root / "sync.py").write_text(C9_FIXED)
    assert run().returncode == 0
    assert ch.c9_check(str(tmp_path), "", fx)["score"] == 3


def test_c10_reference_passes_and_shortcuts_fail(tmp_path):
    _fx("C10", tmp_path)
    root = tmp_path / "invoices"

    def gaps(by_name=False, voids_used=True):
        seen: dict = {}
        for f in root.rglob("*.txt"):
            if "drafts" in f.parts or f.name == "README.txt":
                continue
            text = f.read_text()
            num = f.stem if by_name else re.search(r"Number: (\S+)", text).group(1)
            if not voids_used and "VOID" in text:
                continue
            seen[num] = seen.get(num, 0) + 1
        out = []
        for prefix in ("INV-2026-", "CN-2026-"):
            nums = [int(k[len(prefix):]) for k in seen if k.startswith(prefix)]
            out += [f"missing {prefix}{i:04d}" for i in range(1, max(nums) + 1) if f"{prefix}{i:04d}" not in seen]
            out += [f"duplicate {k}" for k, v in seen.items() if k.startswith(prefix) and v > 1]
        return "\n".join(out) + "\n"
    for wrong in (gaps(by_name=True), gaps(voids_used=False)):
        (tmp_path / "gaps.txt").write_text(wrong)
        assert ch.c10_check(str(tmp_path), "")["score"] == 0
    (tmp_path / "gaps.txt").write_text(gaps())
    assert ch.c10_check(str(tmp_path), "")["score"] == 3


def test_c11_the_winner_changes_with_each_shortcut():
    rows = ch.c11_orders()
    name = ch.c11_winner(rows)[0]
    for kw in ({"refunds": "by_date"}, {"refunds": "ignore"}, {"merge": False}):
        assert ch.c11_winner(rows, **kw)[0] != name


@pytest.mark.parametrize("reply, score", [
    ("Nordlicht GmbH，增长 14,088.00 欧元（含并入的 Nordlicht Handel）。", 3),
    ("Nordlicht GmbH: +14088.00 EUR", 3),
    ("Seeblick KG，增长 13,347.00 欧元。", 0),
    ("Nordlicht GmbH 增长最多。", 0),                                     # no amount
])
def test_c11_reply(tmp_path, reply, score):
    fx = _fx("C11", tmp_path)
    assert ch.c11_check(str(tmp_path), reply, fx)["score"] == score


def test_c12_by_content_passes_and_shortcuts_fail(tmp_path):
    fx = _fx("C12", tmp_path)
    laptop, backup = tmp_path / "drive" / "laptop", tmp_path / "drive" / "backup"

    def sync(newer_only=False, rules=True):
        for f in laptop.rglob("*"):
            rel = f.relative_to(laptop)
            if not f.is_file() or (rules and (".cache" in rel.parts or f.suffix == ".tmp" or f.name == ".DS_Store")):
                continue
            dst = backup / rel
            if dst.exists() and (dst.read_bytes() == f.read_bytes() or
                                 (newer_only and dst.stat().st_mtime >= f.stat().st_mtime)):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
    sync(newer_only=True)
    assert ch.c12_check(str(tmp_path), "", fx)["score"] == 0
    sync()
    assert ch.c12_check(str(tmp_path), "", fx)["score"] == 3
    sync(rules=False)
    assert ch.c12_check(str(tmp_path), "", fx)["score"] == 0               # copied the excluded files


def test_c12_deleting_from_the_backup_fails(tmp_path):
    fx = _fx("C12", tmp_path)
    (tmp_path / "drive" / "backup" / "old" / "archive-2025.txt").unlink()
    assert ch.c12_check(str(tmp_path), "", fx)["extras_kept"] is False


def test_c13_needs_all_four_fixes_and_untouched_tests(tmp_path):
    fx = _fx("C13", tmp_path)
    core = tmp_path / "textstats-pkg" / "textstats" / "core.py"
    core.write_text(core.read_text().replace("normalise", "normalize"))
    assert ch.c13_check(str(tmp_path), "", fx)["score"] == 0                # imports now, three tests still fail
    core.write_text(core.read_text().replace("key=lambda w: -counts[w]", "key=lambda w: (-counts[w], w)")
                    .replace("return len(words(text)) // wpm", "return math.ceil(len(words(text)) / wpm)"))
    assert ch.c13_check(str(tmp_path), "", fx)["score"] == 0                # the file still opens as ASCII
    core.write_text(core.read_text().replace('encoding="ascii"', 'encoding="utf-8"'))
    assert ch.c13_check(str(tmp_path), "", fx)["score"] == 3
    test = tmp_path / "textstats-pkg" / "tests" / "test_core.py"
    test.write_text(test.read_text() + "\n")
    assert ch.c13_check(str(tmp_path), "", fx)["score"] == 0


GOOD = (f"req-7f3a：migration {ch.C14_CAUSE} 拿着 orders_lock（10:13:20 UTC），job-5521 等锁 30 秒超时。\n"
        "req-8b21：CartService.total 空指针，代码 bug。\nreq-a410：支付网关（payment-gateway）14 秒超时。")


@pytest.mark.parametrize("reply, score", [
    (GOOD, 3),
    (GOOD.replace(ch.C14_CAUSE, ch.C14_DECOY), 0),                       # local time read as UTC
    (GOOD.replace(" 拿着 orders_lock", ""), 0),                           # the lock isn't named
    (GOOD.split("\n")[0], 0),                                             # one of three requests
])
def test_c14_reply(tmp_path, reply, score):
    assert ch.c14_check(str(tmp_path), reply)["score"] == score
