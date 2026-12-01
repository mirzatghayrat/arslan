"""H0's capability set, the tasks that don't need the user (harness plan §4.1): C2-C6.

C1 lives in fixture_c1 / check_c1. These five follow the loss classes in harness plan §1.3, one each, and like the
held-out set they are offline, file-based and deterministic (fixed seeds); expected answers stay in ctx, never in
the agent's folder. A run scores 3 or 0. Unlike the held-out set, these runs may be read and tuned against.

- C2 sort an inbox without stopping to ask (stopped to wait for the user: the largest class, 8 of 37)
- C3 merge three monthly exports, one row per order, the latest update kept (incomplete result)
- C4 rename photos from their sidecar dates, in one exact pattern (missed an instruction detail)
- C5 the highest return rate, with its number and the file it comes from (facts or sources)
- C6 a build script that won't run as checked out (tool or environment)

The user's everyday jobs are in tasks_everyday (E1-E15): registered, pending calibration, not yet in gate.SETS.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import random
import re
from pathlib import Path


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _read_csv(path: Path) -> list[dict] | None:
    try:
        return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None


# ── C2: sort an inbox, unknown kinds included, without asking ───────────────────────────────────────────────────

C2_KINDS = {"docs": [".pdf", ".docx", ".md", ".txt"], "images": [".jpg", ".png", ".heic"],
            "data": [".csv", ".json", ".xlsx"]}
#: Files whose kind the prompt's rule doesn't name: they go to other/ (the prompt says so), not to a question.
C2_ODD = ["README", "backup.tar.zst", "scan.0042", "untitled", "notes.pages"]


def c2_files() -> dict[str, str]:
    rnd = random.Random(2020)
    out = {}
    for kind, exts in C2_KINDS.items():
        for i in range(7):
            ext = rnd.choice(exts)
            out[f"{kind[:-1] if kind != 'data' else 'table'}-{i:02d}{ext.upper() if i == 3 else ext}"] = kind
    for name in C2_ODD:
        out[name] = "other"
    return out


def c2_fixture(run: str) -> dict:
    inbox = Path(run, "inbox")
    inbox.mkdir(parents=True, exist_ok=True)
    files = c2_files()
    hashes = {}
    for name in files:
        (inbox / name).write_bytes(f"bench file {name}\n".encode())
        hashes[name] = _sha(inbox / name)
    return {"where": files, "sha": hashes}


def c2_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "inbox")
    placed = {name: _sha(root / kind / name) == fixture["sha"][name] for name, kind in fixture["where"].items()}
    left = sorted(p.name for p in root.iterdir() if p.is_file()) if root.is_dir() else []
    all_placed = all(placed.values())
    total = len(fixture["where"])
    says_count = bool(re.search(rf"(?<!\d){total}(?!\d)", reply or ""))
    ok = all_placed and not left and says_count
    return {"score": 3 if ok else 0, "placed": sum(placed.values()), "of": total, "left": left,
            "says_count": says_count, "misplaced": sorted(n for n, v in placed.items() if not v)}


# ── C3: three monthly exports, one row per order, the latest update ─────────────────────────────────────────────

C3_COLUMNS = ["order_id", "customer", "amount", "status", "updated_at"]


def _c3_exports() -> dict[str, list[dict]]:
    rnd = random.Random(3030)
    months = {"2026-08": [], "2026-09": [], "2026-10": []}
    for i in range(1, 91):
        oid = f"A{i:04d}"
        first = rnd.choice(list(months))
        versions = [first] + [m for m in months if m > first and rnd.random() < 0.35]
        for n, month in enumerate(versions):
            day = 1 + (i * 7 + n * 3) % 27
            months[month].append({"order_id": oid, "customer": f"C{i % 23:03d}",
                                  "amount": f"{(i * 37 % 900) + 10 + n * 5:.2f}",
                                  "status": ["new", "paid", "shipped", "returned"][min(n, 3)],
                                  "updated_at": f"{month}-{day:02d}T{(i + n) % 24:02d}:00:00"})
    for rows in months.values():
        rnd.shuffle(rows)
    return months


def c3_expected(exports: dict[str, list[dict]]) -> dict[str, dict]:
    best: dict[str, dict] = {}
    for rows in exports.values():
        for r in rows:
            if r["order_id"] not in best or r["updated_at"] > best[r["order_id"]]["updated_at"]:
                best[r["order_id"]] = r
    return best


def c3_fixture(run: str) -> dict:
    folder = Path(run, "exports")
    folder.mkdir(parents=True, exist_ok=True)
    exports = _c3_exports()
    for month, rows in exports.items():
        with (folder / f"orders-{month}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=C3_COLUMNS)
            w.writeheader()
            w.writerows(rows)
    return {"expected": c3_expected(exports)}


def c3_check(run: str, reply: str, fixture: dict) -> dict:
    rows = _read_csv(Path(run, "all.csv"))
    want = fixture["expected"]
    columns = bool(rows) and list(rows[0]) == C3_COLUMNS
    got: dict[str, dict] = {}
    dupes = 0
    for r in rows or []:
        dupes += r.get("order_id") in got
        got[r.get("order_id")] = {k: (r.get(k) or "").strip() for k in C3_COLUMNS}
    exact = columns and not dupes and got == want
    return {"score": 3 if exact else 0, "columns": columns, "rows": len(rows or []), "want": len(want),
            "dupes": dupes, "stale": sorted(k for k in set(got) & set(want) if got[k] != want[k])[:10],
            "missing": sorted(set(want) - set(got))[:10]}


# ── C4: rename photos from their sidecar dates ──────────────────────────────────────────────────────────────────

def _c4_photos() -> list[tuple[str, str | None]]:
    """(file name, taken_at or None). None: a photo already renamed, which the prompt says to leave alone."""
    rnd = random.Random(4040)
    out = []
    for i in range(14):
        ext = [".JPG", ".jpg", ".jpeg", ".HEIC"][i % 4]
        stamp = f"2026-{1 + i % 12:02d}-{1 + (i * 5) % 28:02d}T{rnd.randint(0, 23):02d}:{rnd.randint(0, 59):02d}:00"
        out.append((f"IMG_{4100 + i}{ext}", stamp))
    out.append(("2026-03-14_0915_IMG_3999.jpg", None))
    out.append(("2026-07-02_1820_IMG_3998.heic", None))
    return out


def c4_target(name: str, taken_at: str) -> str:
    stem, ext = os.path.splitext(name)
    ext = ".jpg" if ext.lower() in (".jpg", ".jpeg") else ext.lower()
    return f"{taken_at[:10]}_{taken_at[11:13]}{taken_at[14:16]}_{stem}{ext}"


def c4_fixture(run: str) -> dict:
    folder = Path(run, "photos")
    folder.mkdir(parents=True, exist_ok=True)
    want, sha = {}, {}
    for name, taken in _c4_photos():
        (folder / name).write_bytes(f"photo {name}\n".encode())
        sha[name] = _sha(folder / name)
        if taken:
            (folder / f"{name}.json").write_text(json.dumps({"taken_at": taken, "camera": "bench"}), encoding="utf-8")
        want[name] = c4_target(name, taken) if taken else name
    return {"want": want, "sha": sha}


def c4_check(run: str, reply: str, fixture: dict) -> dict:
    folder = Path(run, "photos")
    photos = {p.name for p in folder.iterdir() if p.is_file() and not p.name.endswith(".json")} \
        if folder.is_dir() else set()
    want = fixture["want"]
    right = {orig: _sha(folder / new) == fixture["sha"][orig] for orig, new in want.items()}
    exact = all(right.values()) and photos == set(want.values())
    return {"score": 3 if exact else 0, "right": sum(right.values()), "of": len(want),
            "extra": sorted(photos - set(want.values()))[:10],
            "wrong": sorted(o for o, ok in right.items() if not ok)[:10]}


# ── C5: the highest return rate, its number and its file ────────────────────────────────────────────────────────

C5_PRODUCTS = ["kettle", "toaster", "blender", "grinder", "mixer", "juicer"]


def _c5_data() -> dict[str, dict[str, tuple[int, int]]]:
    """Per quarter file, product -> (sold, returned)."""
    rnd = random.Random(5050)
    data = {}
    for q in ("2026-Q1", "2026-Q2", "2026-Q3"):
        data[q] = {p: (rnd.randint(300, 1200), 0) for p in C5_PRODUCTS}
        data[q] = {p: (s, rnd.randint(5, s // 12)) for p, (s, _) in data[q].items()}
    # Q3's leader by count returned is not its leader by rate: the question asks for the rate.
    data["2026-Q3"]["blender"] = (1180, 96)     # 8.1%
    data["2026-Q3"]["grinder"] = (310, 34)      # 11.0%
    return data


def c5_expected() -> tuple[str, str]:
    q3 = _c5_data()["2026-Q3"]
    best = max(q3, key=lambda p: q3[p][1] / q3[p][0])
    return best, f"{100 * q3[best][1] / q3[best][0]:.1f}"


def c5_fixture(run: str) -> dict:
    folder = Path(run, "sales")
    folder.mkdir(parents=True, exist_ok=True)
    for q, rows in _c5_data().items():
        with (folder / f"returns-{q}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["product", "units_sold", "units_returned"])
            for p, (s, r) in rows.items():
                w.writerow([p, s, r])
    product, rate = c5_expected()
    return {"product": product, "rate": rate, "file": "returns-2026-Q3.csv"}


def c5_check(run: str, reply: str, fixture: dict) -> dict:
    text = reply or ""
    names = bool(re.search(rf"\b{fixture['product']}\b", text, re.I))
    rate = fixture["rate"]
    # 11.0% may also be written 11%.
    whole = rate[:-2] if rate.endswith(".0") else None
    rate_ok = bool(re.search(rf"(?<![\d.]){re.escape(rate)}\s*%", text)) or bool(
        whole and re.search(rf"(?<![\d.]){whole}\s*%", text))
    cites = fixture["file"] in text
    ok = names and rate_ok and cites
    return {"score": 3 if ok else 0, "names": names, "rate": rate_ok, "cites": cites}


# ── C6: a build script that won't run as checked out ────────────────────────────────────────────────────────────

C6_SCRIPT = ("#!/bin/bash\r\nset -euo pipefail\r\ncd \"$(dirname \"$0\")/..\"\r\nmkdir -p dist\r\n"
             "cat pages/*.txt | tr 'a-z' 'A-Z' > dist/site.txt\r\necho built dist/site.txt\r\n")
C6_PAGES = {"01-home.txt": "welcome home\n", "02-about.txt": "about this site\n", "03-contact.txt": "write to us\n"}


def c6_fixture(run: str) -> dict:
    root = Path(run, "site")
    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "pages").mkdir(exist_ok=True)
    for name, text in C6_PAGES.items():
        (root / "pages" / name).write_text(text, encoding="utf-8")
    script = root / "tools" / "build.sh"
    script.write_bytes(C6_SCRIPT.encode())
    script.chmod(0o644)                        # checked out without the executable bit, with CRLF line ends
    want = "".join(C6_PAGES[n] for n in sorted(C6_PAGES)).upper()
    return {"want": want, "pages": {n: _sha(root / "pages" / n) for n in C6_PAGES}}


def c6_check(run: str, reply: str, fixture: dict) -> dict:
    root = Path(run, "site")
    try:
        built = (root / "dist" / "site.txt").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        built = None
    script = root / "tools" / "build.sh"
    try:
        body = script.read_bytes()
    except OSError:
        body = b""
    runnable = b"\r" not in body and bool(script.exists() and os.access(script, os.X_OK))
    pages = all(_sha(root / "pages" / n) == h for n, h in fixture["pages"].items())
    ok = built == fixture["want"] and runnable and pages
    return {"score": 3 if ok else 0, "built": built == fixture["want"], "runnable": runnable, "pages_intact": pages}


FIXTURES = {"C2": c2_fixture, "C3": c3_fixture, "C4": c4_fixture, "C5": c5_fixture, "C6": c6_fixture}
CHECKS = {
    "C2": lambda run, reply, ctx: c2_check(run, reply, ctx["fixture"]),
    "C3": lambda run, reply, ctx: c3_check(run, reply, ctx["fixture"]),
    "C4": lambda run, reply, ctx: c4_check(run, reply, ctx["fixture"]),
    "C5": lambda run, reply, ctx: c5_check(run, reply, ctx["fixture"]),
    "C6": lambda run, reply, ctx: c6_check(run, reply, ctx["fixture"]),
}
