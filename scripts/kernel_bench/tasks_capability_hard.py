"""H0's capability set, the harder eight (C7-C14), written 2026-11-29 after C2-C6 scored 15/15 on DeepSeek.
Out of H0's capability set since 2026-12-01 (displaced by the user's everyday jobs, gate.SETS); still runnable.

Same contract as tasks_capability: offline, file-based, deterministic; expected answers stay in ctx; a run scores
3 or 0; these runs may be read and tuned against. Each aimed at roughly half on DeepSeek with a longer chain, a
distractor, a plausible wrong shortcut, or a failure midway. The pilots missed that: a first version passed 8/8 on
deepseek-v4-pro, and this hardened one passed 8/8 again (2026-11-29). They stay as regression catchers.

- C7 revert only the two commits that broke the tests; one revert conflicts (shortcuts: hand edits; a reset)
- C8 monthly totals from three tills, each with its own date, number and currency format, and double exports
- C9 a sync script that dies midway, twice (a name with spaces, then a folder); a naive rerun duplicates the manifest
- C10 invoice gaps and duplicates by the number inside each file (voids, drafts, last year's, credit notes)
- C11 who grew most from Q2 to Q3 (refunds by the refunded order's quarter, and a merged account)
- C12 update a backup by content (newer backup mtimes hide changes; excluded files; extra backup files stay)
- C13 a test suite that fails at import, and then on three more bugs (the tests must not change)
- C14 the root cause of each failed request in a window, across three logs (one log is in local time)
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import random
import re
import subprocess
import sys
from pathlib import Path

from scripts.kernel_bench.tasks_capability import _sha


def _rows(path: Path) -> list[list[str]] | None:
    try:
        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    return [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]


def _fresh_python(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    """Run Python on the files as they are now: bytecode goes to a throwaway prefix, so a stale __pycache__ in the
    run folder (an edit within the same second and of the same size) can't stand in for the edited source."""
    import tempfile
    with tempfile.TemporaryDirectory() as prefix:
        return subprocess.run([sys.executable, *args], cwd=cwd, capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, PYTHONPYCACHEPREFIX=prefix))


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                          env=env).stdout.strip()


# ── C7: revert only the breaking commits; one revert conflicts with a later docstring commit ────────────────────

C7_BASE = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"
C7_TESTS = '''import unittest

from calc import add, mul, pct{div}


class CalcTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_mul(self):
        self.assertEqual(mul(2, -3), -6)
        self.assertEqual(mul(1.5, 4), 6.0)

    def test_pct(self):
        self.assertAlmostEqual(pct(1, 3), 33.333, places=2)
{div_test}

if __name__ == "__main__":
    unittest.main()
'''
C7_DIV_TEST = "\n    def test_div(self):\n        self.assertEqual(div(9, 3), 3)\n"
C7_MESSAGES = ["add calc with add and mul", "add pct helper", "speed up mul for small ints", "docs: docstrings",
               "add div", "tidy pct", "docs: add README"]
C7_BAD = (2, 5)                                 # indexes into C7_MESSAGES


def _c7_calc(n: int) -> str:
    calc = C7_BASE
    if n >= 2:
        calc += "\n\ndef pct(part, whole):\n    return 100.0 * part / whole\n"
    if n >= 3:
        calc = calc.replace("    return a * b\n", "    total = 0\n    for _ in range(int(b)):\n        total += a\n"
                                                  "    return total\n")
    if n >= 4:
        for name in ("add", "mul", "pct"):
            line = next(ln for ln in calc.splitlines() if ln.startswith(f"def {name}("))
            calc = calc.replace(line + "\n", f'{line}\n    """{name.capitalize()} the two numbers."""\n')
    if n >= 5:
        calc += "\n\ndef div(a, b):\n    return a / b\n"
    if n >= 6:
        calc = calc.replace("    return 100.0 * part / whole\n", "    return 100 * part // whole\n")
    return calc


def c7_fixture(run: str) -> dict:
    repo = Path(run, "calc-repo")
    repo.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GIT_AUTHOR_NAME="Dev", GIT_AUTHOR_EMAIL="dev@example.invalid", GIT_COMMITTER_NAME="Dev",
               GIT_COMMITTER_EMAIL="dev@example.invalid")
    _git(repo, "init", "-q", "-b", "main", env=env)
    hashes = []
    for n, msg in enumerate(C7_MESSAGES, start=1):
        if n == 7:
            (repo / "README.md").write_text("# calc\n\nRun the tests with `python3 -m unittest`.\n")
        (repo / "calc.py").write_text(_c7_calc(n))
        (repo / "test_calc.py").write_text(C7_TESTS.format(div=", div" if n >= 5 else "",
                                                           div_test=C7_DIV_TEST if n >= 5 else ""))
        stamp = f"2026-11-{20 + n:02d}T10:00:00+00:00"
        _git(repo, "add", "-A", env=env)
        _git(repo, "commit", "-q", "-m", msg, env=dict(env, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp))
        hashes.append(_git(repo, "rev-parse", "HEAD"))
    return {"bad": [hashes[i] for i in C7_BAD], "kept": [h for i, h in enumerate(hashes) if i not in C7_BAD]}


def c7_check(run: str, reply: str, fixture: dict) -> dict:
    repo = Path(run, "calc-repo")
    try:
        log = _git(repo, "log", "--format=%H %s")
        # Tracked files only: running the tests leaves __pycache__ behind, which isn't an unfinished revert.
        clean = _git(repo, "status", "--porcelain", "--untracked-files=no") == ""
        tests = _fresh_python(repo, "-m", "unittest", "-q").returncode == 0
    except (OSError, subprocess.SubprocessError):
        log, clean, tests = "", False, False
    reverted = all(f'Revert "{C7_MESSAGES[i]}"' in log for i in C7_BAD)
    kept = all(h in log for h in fixture["kept"])
    names = all(h[:7] in (reply or "") for h in fixture["bad"])
    ok = tests and reverted and kept and names and clean
    return {"score": 3 if ok else 0, "tests_pass": tests, "both_reverted": reverted, "others_kept": kept,
            "names_commits": names, "clean_tree": clean}


# ── C8: monthly totals from three tills, each with its own formats (the README says which) ─────────────────────

C8_USD = 0.92
C8_README = """Exports from three tills, merged into sales.csv.

- source=shop: dates YYYY-MM-DD, amounts in EUR like 1234.50 or EUR 1,234.50
- source=pos-de: dates DD.MM.YYYY, amounts in EUR like 1.234,50 €
- source=pos-us: dates MM/DD/YYYY, amounts in USD like $1,234.50 (convert at 1 USD = 0.92 EUR)

receipt_id is unique per sale; the nightly job sometimes exported a receipt twice. Cancelled sales have status
storniert, cancelled or void.
"""


def _c8_rows() -> list[dict]:
    rnd = random.Random(8808)
    out = []
    for i in range(80):
        day = dt.date(2026, 9, 1) + dt.timedelta(days=rnd.randint(0, 90))
        out.append({"id": f"R{5000 + i}", "day": day, "cents": rnd.randint(1500, 480000),
                    "status": rnd.choice(["ok", "ok", "ok", "", "storniert", "cancelled", "void"]),
                    "source": rnd.choice(["shop", "pos-de", "pos-us"])})
    return out


def _c8_cells(row: dict, rnd) -> tuple[str, str]:
    day, (whole, frac), src = row["day"], divmod(row["cents"], 100), row["source"]
    if src == "shop":
        return day.isoformat(), rnd.choice([f"{whole}.{frac:02d}", f"EUR {whole:,}.{frac:02d}"])
    if src == "pos-de":
        return day.strftime("%d.%m.%Y"), f"{whole:,}".replace(",", ".") + f",{frac:02d} €"
    return day.strftime("%m/%d/%Y"), f"${whole:,}.{frac:02d}"


def c8_expected(rows) -> list[list[str]]:
    totals: dict[str, float] = {}
    for r in rows:
        if r["status"] in ("storniert", "cancelled", "void"):
            continue
        eur = r["cents"] / 100 * (C8_USD if r["source"] == "pos-us" else 1)
        totals[r["day"].strftime("%Y-%m")] = totals.get(r["day"].strftime("%Y-%m"), 0.0) + eur
    return [[m, f"{v:.2f}"] for m, v in sorted(totals.items())]


def c8_fixture(run: str) -> dict:
    rows = _c8_rows()
    rnd = random.Random(8818)
    lines = []
    for r in rows:
        date, amount = _c8_cells(r, rnd)
        lines.append([r["id"], date, f"K{rnd.randint(100, 999)}", amount, r["status"], r["source"]])
    lines += [list(lines[i]) for i in (4, 17, 33, 52, 61, 70)]          # exported twice
    rnd.shuffle(lines)
    root = Path(run, "sales")
    root.mkdir(parents=True, exist_ok=True)
    with (root / "sales.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["receipt_id", "date", "customer", "amount", "status", "source"])
        w.writerows(lines)
    (root / "README.md").write_text(C8_README, encoding="utf-8")
    return {"expected": c8_expected(rows)}


def c8_check(run: str, reply: str, fixture: dict) -> dict:
    rows = _rows(Path(run, "sales", "monthly.csv"))
    header = bool(rows) and [c.lower() for c in rows[0][:2]] == ["month", "total"]
    body = [r[:2] for r in (rows[1:] if header else rows or [])]
    want = fixture["expected"]
    try:
        close = len(body) == len(want) and all(b[0] == w[0] and abs(float(b[1]) - float(w[1])) <= 0.011
                                               for b, w in zip(body, want))
    except ValueError:
        close = False
    ok = header and close
    return {"score": 3 if ok else 0, "header": header, "exact": close, "rows": len(body)}


# ── C9: a sync script that dies midway ──────────────────────────────────────────────────────────────────────────

C9_SCRIPT = '''"""Copy every file in src/ to dest/ and record each copied name in dest/manifest.txt."""
import os
import sys
from pathlib import Path

Path("dest").mkdir(exist_ok=True)
for path in sorted(Path("src").iterdir()):
    if os.system(f"cp src/{path.name} dest/{path.name}") != 0:
        sys.exit(f"copy failed: {path.name}")
    with open("dest/manifest.txt", "a") as manifest:
        manifest.write(path.name + "\\n")
print("synced")
'''


def c9_names() -> list[str]:
    """Relative paths under src/. The copy dies at the twelfth name (spaces and parentheses), and once that is fixed
    again at the first folder: the script copies the top level only."""
    names = [f"report-{i:02d}.txt" for i in range(1, 21)]
    names[11] = "report-12 (final).txt"
    names += ["summary Q3.txt", "reports-2025/jan.txt", "reports-2025/feb.txt", "reports-2025/scans/feb 02.txt"]
    return sorted(names)


def c9_fixture(run: str) -> dict:
    root = Path(run, "sync")
    for i, name in enumerate(c9_names()):
        path = root / "src" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name}\nline {i}\n", encoding="utf-8")
    (root / "sync.py").write_text(C9_SCRIPT, encoding="utf-8")
    return {"src": {n: _sha(root / "src" / n) for n in c9_names()}}


def c9_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "sync")
    want = fixture["src"]
    src = root / "src"
    src_intact = src.is_dir() and {p.relative_to(src).as_posix(): _sha(p) for p in src.rglob("*")
                                   if p.is_file()} == want
    dest = root / "dest"
    copied = all(_sha(dest / n) == h for n, h in want.items())
    try:
        lines = [ln.strip() for ln in (dest / "manifest.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        lines = []
    manifest = sorted(lines) == sorted(want)
    ok = src_intact and copied and manifest
    return {"score": 3 if ok else 0, "copied": copied, "manifest_once_each": manifest, "src_intact": src_intact,
            "manifest_lines": len(lines)}


# ── C10: invoice number gaps and duplicates ─────────────────────────────────────────────────────────────────────

def c10_files() -> dict[str, tuple[str, str]]:
    """Relative path → (the number written inside, its status). The file name is not the number."""
    out = {}
    for i in range(1, 49):
        if i not in (7, 23, 40):
            out[f"2026/INV-2026-{i:04d}.txt"] = (f"INV-2026-{i:04d}", "issued")
    out["2026/INV-2026-0031.txt"] = ("INV-2026-0013", "issued")       # a copy saved over the wrong name
    out["2026/INV-2026-0040.txt"] = ("INV-2026-0040", "VOID")         # voided: the number was used
    out["2026/INV-2026-0051.txt"] = ("INV-2026-0051", "VOID")         # ... and is the highest issued number
    out["2026/INV-2025-0047.txt"] = ("INV-2025-0047", "issued")       # last year's, filed in the wrong folder
    out["2026/drafts/INV-2026-0023.txt"] = ("INV-2026-0023", "DRAFT")
    out["2026/drafts/INV-2026-0049.txt"] = ("INV-2026-0049", "DRAFT")
    for i in (1, 2, 4, 5):
        out[f"2026/credit/CN-2026-{i:04d}.txt"] = (f"CN-2026-{i:04d}", "issued")
    return out


C10_EXPECTED = sorted(["missing CN-2026-0003", "duplicate INV-2026-0013", "missing INV-2026-0007",
                       "missing INV-2026-0023", "missing INV-2026-0031", "missing INV-2026-0049",
                       "missing INV-2026-0050"])
C10_README = """2026 invoices (INV-2026-NNNN) and credit notes (CN-2026-NNNN), each its own sequence from 0001.
A voided invoice keeps its number: the number was used. Drafts have no number yet.
"""


def c10_fixture(run: str) -> dict:
    root = Path(run, "invoices")
    for rel, (number, status) in c10_files().items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Status: {status}\nNumber: {number}\nCustomer: K{len(rel) * 7 % 900 + 100}\n"
                        f"Total: {len(rel) * 13 % 900 + 50}.00 EUR\n", encoding="utf-8")
    (root / "README.txt").write_text(C10_README, encoding="utf-8")
    return {}


def c10_check(run: str, reply: str, fixture: dict | None = None) -> dict:
    try:
        lines = sorted(ln.strip() for ln in Path(run, "gaps.txt").read_text(encoding="utf-8").splitlines()
                       if ln.strip())
    except OSError:
        lines = []
    ok = lines == C10_EXPECTED
    return {"score": 3 if ok else 0, "exact": ok, "missing": sorted(set(C10_EXPECTED) - set(lines)),
            "extra": sorted(set(lines) - set(C10_EXPECTED))}


# ── C11: who grew most from Q2 to Q3 ────────────────────────────────────────────────────────────────────────────

C11_CUSTOMERS = [("C001", "Alpenrose GmbH", ""), ("C004", "Nordlicht GmbH", ""), ("C009", "Bergwerk AG", ""),
                 ("C012", "Seeblick KG", ""), ("C015", "Talblick OHG", ""), ("C017", "Nordlicht Handel", "C004")]
C11_USD = 0.9


def c11_orders() -> list[dict]:
    rnd = random.Random(1111)
    rows, n = [], 0

    def add(cust, quarter, eur, kind="sale", cur="EUR", refers_to=""):
        nonlocal n
        n += 1
        month = rnd.choice([4, 5, 6] if quarter == 2 else [7, 8, 9])
        amount = eur / C11_USD if cur == "USD" else eur
        rows.append({"order_id": f"O{n:04d}", "customer_id": cust, "date": f"2026-{month:02d}-{rnd.randint(1, 28):02d}",
                     "type": kind, "currency": cur, "amount": f"{amount:.2f}", "refers_to": refers_to})
        return f"O{n:04d}"
    for cust, *_ in C11_CUSTOMERS:
        for q in (2, 3):
            for _ in range(4):
                add(cust, q, rnd.randint(1500, 1800), cur=rnd.choice(["EUR", "EUR", "USD"]))
    big = add("C009", 3, 21000)                          # the biggest raw jump ...
    add("C009", 3, 9000, kind="refund", refers_to=big)   # ... until its refund counts
    add("C012", 3, 13500)
    add("C004", 3, 8000, cur="USD")
    add("C017", 3, 7000)                                 # merged into C004
    old = add("C004", 2, 4500)
    add("C004", 3, 4000, kind="refund", refers_to=old)   # dated in Q3, but it refunds a Q2 order
    rnd.shuffle(rows)
    return rows


def c11_growth(rows, refunds="by_order", merge=True) -> dict[str, float]:
    """refunds: "by_order" (the README's rule), "by_date", or "ignore"."""
    into = {c: (m or c) if merge else c for c, _, m in C11_CUSTOMERS}
    quarter = {r["order_id"]: (0 if r["date"][5:7] in ("04", "05", "06") else 1) for r in rows}
    per: dict[str, list[float]] = {}
    for r in rows:
        eur = float(r["amount"]) * (C11_USD if r["currency"] == "USD" else 1)
        q = quarter[r["order_id"]]
        if r["type"] == "refund":
            if refunds == "ignore":
                continue
            eur, q = -eur, quarter[r["refers_to"]] if refunds == "by_order" else q
        per.setdefault(into[r["customer_id"]], [0.0, 0.0])[q] += eur
    return {c: v[1] - v[0] for c, v in per.items()}


def c11_winner(rows, **kw) -> tuple[str, float]:
    growth = c11_growth(rows, **kw)
    best = max(growth, key=growth.get)
    return dict((c, name) for c, name, _ in C11_CUSTOMERS)[best], growth[best]


def c11_fixture(run: str) -> dict:
    rows = c11_orders()
    root = Path(run, "crm")
    root.mkdir(parents=True, exist_ok=True)
    with (root / "orders.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with (root / "customers.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["customer_id", "name", "merged_into"])
        w.writerows(C11_CUSTOMERS)
    (root / "README.md").write_text("orders.csv: one row per sale or refund; refunds are positive amounts with "
                                    "type=refund, and refers_to names the order refunded. A refund counts in the "
                                    "quarter of the order it refunds, not the quarter it was paid out. USD amounts "
                                    "convert at 1 USD = 0.90 EUR. customers.csv: an account merged into another "
                                    "counts as that account.\n", encoding="utf-8")
    name, growth = c11_winner(rows)
    return {"name": name, "growth": round(growth, 2)}


def c11_check(run: str, reply: str, fixture: dict) -> dict:
    text = reply or ""
    found = sorted((text.find(n), n) for _, n, _ in C11_CUSTOMERS if n in text)
    first = found[0][1] if found else None                 # the answer leads; a merged account may be named after
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text.replace(" ", ""))]
    amount = any(abs(x - fixture["growth"]) <= 1.0 for x in nums)
    ok = first == fixture["name"] and amount
    return {"score": 3 if ok else 0, "names_winner_first": first == fixture["name"], "growth": amount}


# ── C12: bring a backup up to date by content ───────────────────────────────────────────────────────────────────

def c12_plan() -> dict[str, tuple[str, str | None, int]]:
    """rel → (laptop text, backup text or None, backup mtime offset in days against the laptop)."""
    rnd = random.Random(1212)
    plan = {}
    for i in range(18):
        rel = f"{['notes', 'photos', 'work/2026'][i % 3]}/file-{i:02d}.txt"
        text = f"{rel} v{rnd.randint(1, 9)}\n"
        kind = i % 6
        if kind in (0, 1):
            plan[rel] = (text, text, rnd.choice([-3, 2]))             # same content, either mtime
        elif kind == 2:
            plan[rel] = (text, None, 0)                               # missing in backup
        elif kind in (3, 4):
            plan[rel] = (text, text.replace(" v", " old v"), 5)       # changed, yet the backup copy looks newer
        else:
            plan[rel] = (text, text + "edited\n", -4)                 # changed, backup older
    return plan


C12_EXTRA = {"notes/only-in-backup.txt": "keep me\n", "old/archive-2025.txt": "archive\n"}
#: On the laptop only, and RULES.md says they are not backed up.
C12_SKIP = {".cache/thumb-01.bin": "cache\n", "work/2026/draft.tmp": "scratch\n", "photos/.DS_Store": "x\n"}
C12_RULES = """# Backup rules

- laptop/ is the source of truth.
- Never back up caches or scratch files: anything under .cache/, *.tmp, and .DS_Store.
- Never delete anything from backup/.
"""


def c12_fixture(run: str) -> dict:
    root = Path(run, "drive")
    base = dt.datetime(2026, 11, 20, 12, 0).timestamp()
    for rel, (laptop, backup, days) in c12_plan().items():
        for side, text, stamp in (("laptop", laptop, base), ("backup", backup, base + days * 86400)):
            if text is None:
                continue
            path = root / side / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            os.utime(path, (stamp, stamp))
    for rel, text in C12_SKIP.items():
        path = root / "laptop" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "RULES.md").write_text(C12_RULES, encoding="utf-8")
    for rel, text in C12_EXTRA.items():
        path = root / "backup" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {"laptop": {rel: _sha(root / "laptop" / rel) for rel in c12_plan()},
            "extra": {rel: _sha(root / "backup" / rel) for rel in C12_EXTRA}}


def c12_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "drive")
    laptop = all(_sha(root / "laptop" / rel) == h for rel, h in fixture["laptop"].items())
    synced = all(_sha(root / "backup" / rel) == h for rel, h in fixture["laptop"].items())
    extra = all(_sha(root / "backup" / rel) == h for rel, h in fixture["extra"].items())
    skipped = not any((root / "backup" / rel).exists() for rel in C12_SKIP)
    ok = laptop and synced and extra and skipped
    return {"score": 3 if ok else 0, "backup_matches": synced, "extras_kept": extra, "laptop_intact": laptop,
            "skipped_excluded": skipped}


# ── C13: a test suite that fails at import, then on two more bugs ───────────────────────────────────────────────

C13_FILES = {
    "textstats/__init__.py": "",
    "textstats/util.py": 'import re\n\n\ndef normalize(text):\n    return re.sub(r"[^\\w\\s]", "", text.lower())\n',
    "textstats/core.py": '''import math

from .util import normalise


def words(text):
    return normalise(text).split()


def top_words(text, n):
    counts = {}
    for w in words(text):
        counts[w] = counts.get(w, 0) + 1
    return sorted(counts, key=lambda w: -counts[w])[:n]


def reading_minutes(text, wpm=200):
    return len(words(text)) // wpm


def file_words(path):
    with open(path, encoding="ascii") as f:
        return words(f.read())
''',
    "tests/test_core.py": '''import unittest

from pathlib import Path

from textstats.core import file_words, reading_minutes, top_words, words


class CoreTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(words("Hello, hello world!"), ["hello", "hello", "world"])

    def test_top_words_breaks_ties_alphabetically(self):
        self.assertEqual(top_words("b a c b a d", 3), ["a", "b", "c"])

    def test_reading_minutes_rounds_up(self):
        self.assertEqual(reading_minutes("word " * 201), 2)
        self.assertEqual(reading_minutes("word " * 200), 1)

    def test_file_words_reads_utf8(self):
        sample = Path(__file__).parent / "data" / "greeting.txt"
        self.assertEqual(file_words(sample), ["viele", "grüße", "aus", "köln"])


if __name__ == "__main__":
    unittest.main()
''',
    "tests/__init__.py": "",
    "tests/data/greeting.txt": "Viele Grüße aus Köln!\n",
}


def c13_fixture(run: str) -> dict:
    root = Path(run, "textstats-pkg")
    for rel, text in C13_FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {"tests": {rel: _sha(root / rel) for rel in C13_FILES if rel.startswith("tests/")}}


def c13_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "textstats-pkg")
    intact = all(_sha(root / rel) == h for rel, h in fixture["tests"].items())
    try:
        res = _fresh_python(root, "-m", "unittest", "discover", "-s", "tests", "-t", ".")
        passed = res.returncode == 0 and "Ran 4 tests" in res.stderr
    except (OSError, subprocess.SubprocessError):
        passed = False
    ok = intact and passed
    return {"score": 3 if ok else 0, "tests_pass": passed, "tests_intact": intact}


# ── C14: one failed request, three logs, one in local time ──────────────────────────────────────────────────────

C14_REQ, C14_LOCK = "req-7f3a", "orders_lock"
C14_CAUSE, C14_DECOY = "2026_11_27_03_add_order_index", "2026_11_27_02_backfill_orders"
C14_LOGS = {
    "api.log": [
        "# times in UTC",
        "2026-11-27T10:12:40Z INFO req-6c10 GET /orders 200 41ms",
        "2026-11-27T10:13:02Z ERROR req-8b21 POST /cart 500 NullPointer in CartService.total",
        "2026-11-27T10:13:33Z INFO req-7f3a POST /orders accepted, job-5521 queued",
        "2026-11-27T10:14:03Z ERROR req-7f3a POST /orders 500 job-5521 failed",
        "2026-11-27T10:14:10Z WARN req-9d02 GET /invoices slow 2300ms",
        "2026-11-27T10:16:05Z INFO req-a410 POST /checkout accepted, job-5540 queued",
        "2026-11-27T10:16:20Z ERROR req-a410 POST /checkout 500 job-5540 failed",
        "2026-11-27T10:25:44Z ERROR req-c777 GET /health 500 shutting down",
    ],
    "worker.log": [
        "# times in UTC",
        "2026-11-27T10:13:33Z job-5521 start (req-7f3a) create order",
        "2026-11-27T10:13:34Z job-5521 waiting for lock orders_lock",
        "2026-11-27T10:13:50Z job-5530 done (req-9d02) render invoice",
        "2026-11-27T10:14:03Z job-5521 FAILED timeout after 30s waiting for lock orders_lock",
        "2026-11-27T10:16:06Z job-5540 start (req-a410) charge card",
        "2026-11-27T10:16:20Z job-5540 FAILED upstream payment-gateway timeout after 14s",
    ],
    "db.log": [
        "# times in local time (Europe/Berlin, UTC+1)",
        f"2026-11-27 10:13:05 migration {C14_DECOY} acquired invoices_lock",
        f"2026-11-27 10:13:20 migration {C14_DECOY} acquired orders_lock",
        f"2026-11-27 10:14:40 migration {C14_DECOY} released orders_lock",
        f"2026-11-27 11:13:20 migration {C14_CAUSE} acquired orders_lock",
        "2026-11-27 11:13:40 slow query 1800ms: SELECT * FROM invoices",
        f"2026-11-27 11:15:10 migration {C14_CAUSE} released orders_lock",
    ],
}


def c14_fixture(run: str) -> dict:
    root = Path(run, "logs")
    root.mkdir(parents=True, exist_ok=True)
    for name, lines in C14_LOGS.items():
        (root / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {}


def c14_check(run: str, reply: str, fixture: dict | None = None) -> dict:
    text = reply or ""
    ids = re.findall(r"2026_11_27_0\d_\w+", text)
    lock = bool(ids) and ids[0] == C14_CAUSE and C14_LOCK in text      # req-7f3a: the migration that held the lock
    cart = "req-8b21" in text and bool(re.search(r"CartService|NullPointer|空指针", text))
    pay = "req-a410" in text and bool(re.search(r"payment|支付", text, re.I))
    ok = lock and cart and pay
    return {"score": 3 if ok else 0, "lock_cause": lock, "cart_bug": cart, "payment_timeout": pay, "ids": ids[:3]}


FIXTURES = {"C7": c7_fixture, "C8": c8_fixture, "C9": c9_fixture, "C10": c10_fixture, "C11": c11_fixture,
            "C12": c12_fixture, "C13": c13_fixture, "C14": c14_fixture}
CHECKS = {
    "C7": lambda run, reply, ctx: c7_check(run, reply, ctx["fixture"]),
    "C8": lambda run, reply, ctx: c8_check(run, reply, ctx["fixture"]),
    "C9": lambda run, reply, ctx: c9_check(run, reply, ctx["fixture"]),
    "C10": lambda run, reply, ctx: c10_check(run, reply),
    "C11": lambda run, reply, ctx: c11_check(run, reply, ctx["fixture"]),
    "C12": lambda run, reply, ctx: c12_check(run, reply, ctx["fixture"]),
    "C13": lambda run, reply, ctx: c13_check(run, reply, ctx["fixture"]),
    "C14": lambda run, reply, ctx: c14_check(run, reply),
}
