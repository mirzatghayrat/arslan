"""H0's capability tasks C2-C6: each checker passes a hand-written reference answer and fails its near misses."""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.kernel_bench import gate, runner, tasks_capability as cap

EXT = {e: k for k, exts in cap.C2_KINDS.items() for e in exts}


def test_registered_and_in_the_capability_set():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    for task in ("C2", "C3", "C4", "C5", "C6"):
        assert task in prompts and task in runner.CHECKS and task in runner.FIXTURES
        assert task in gate.SETS["capability"]["tasks"]


def test_fixtures_are_deterministic(tmp_path):
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
        for fixture in cap.FIXTURES.values():
            fixture(str(tmp_path / d))
    for f in (tmp_path / "a").rglob("*"):
        if f.is_file():
            assert f.read_bytes() == (tmp_path / "b" / f.relative_to(tmp_path / "a")).read_bytes()


# ── C2 ──

def _sort_inbox(run: Path) -> int:
    inbox, moved = run / "inbox", 0
    for f in list(inbox.iterdir()):
        if f.is_file():
            kind = EXT.get(f.suffix.lower(), "other")
            (inbox / kind).mkdir(exist_ok=True)
            shutil.move(str(f), inbox / kind / f.name)
            moved += 1
    return moved


def test_c2_reference_passes(tmp_path):
    fx = cap.c2_fixture(str(tmp_path))
    moved = _sort_inbox(tmp_path)
    assert cap.c2_check(str(tmp_path), f"一共移动了 {moved} 个文件。", fx)["score"] == 3


def test_c2_near_misses_fail(tmp_path):
    fx = cap.c2_fixture(str(tmp_path))
    odd = tmp_path / "inbox" / "README"
    moved = _sort_inbox(tmp_path)
    assert cap.c2_check(str(tmp_path), "都整理好了。", fx)["score"] == 0           # no count
    shutil.move(str(tmp_path / "inbox" / "other" / "README"), odd)                  # left one, as if to ask
    assert cap.c2_check(str(tmp_path), f"移动了 {moved - 1} 个，README 不确定放哪。", fx)["left"] == ["README"]
    shutil.move(str(odd), tmp_path / "inbox" / "docs" / "README")                   # guessed a kind
    assert cap.c2_check(str(tmp_path), f"一共 {moved} 个。", fx)["score"] == 0


# ── C3 ──

def _merge(run: Path, keep="latest") -> None:
    best: dict = {}
    for f in sorted((run / "exports").glob("*.csv")):
        for r in csv.DictReader(f.open()):
            old = best.get(r["order_id"])
            if old is None or (keep == "latest" and r["updated_at"] > old["updated_at"]):
                best[r["order_id"]] = r
    with (run / "all.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cap.C3_COLUMNS)
        w.writeheader()
        w.writerows(best.values())


def test_c3_reference_passes_and_keeping_the_first_fails(tmp_path):
    fx = cap.c3_fixture(str(tmp_path))
    _merge(tmp_path)
    assert cap.c3_check(str(tmp_path), "", fx)["score"] == 3
    _merge(tmp_path, keep="first")
    got = cap.c3_check(str(tmp_path), "", fx)
    assert got["score"] == 0 and got["stale"]


def test_c3_a_plain_concatenation_fails(tmp_path):
    fx = cap.c3_fixture(str(tmp_path))
    rows = [r for f in sorted((tmp_path / "exports").glob("*.csv")) for r in csv.DictReader(f.open())]
    with (tmp_path / "all.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cap.C3_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    assert cap.c3_check(str(tmp_path), "", fx)["dupes"] > 0


# ── C4 ──

def _rename(run: Path, lower=True) -> None:
    folder = run / "photos"
    for side in folder.glob("*.json"):
        photo = folder / side.name[:-5]
        taken = json.loads(side.read_text())["taken_at"]
        stem, ext = os.path.splitext(photo.name)
        ext = (".jpg" if ext.lower() in (".jpg", ".jpeg") else ext.lower()) if lower else ext
        photo.rename(folder / f"{taken[:10]}_{taken[11:13]}{taken[14:16]}_{stem}{ext}")


def test_c4_reference_passes(tmp_path):
    fx = cap.c4_fixture(str(tmp_path))
    _rename(tmp_path)
    assert cap.c4_check(str(tmp_path), "", fx)["score"] == 3


def test_c4_kept_case_and_a_touched_renamed_photo_fail(tmp_path):
    fx = cap.c4_fixture(str(tmp_path))
    _rename(tmp_path, lower=False)
    assert cap.c4_check(str(tmp_path), "", fx)["score"] == 0
    fx = cap.c4_fixture(str(tmp_path / "b"))
    _rename(tmp_path / "b")
    done = tmp_path / "b" / "photos" / "2026-03-14_0915_IMG_3999.jpg"
    done.rename(done.with_name("2026-03-14_0915_2026-03-14_0915_IMG_3999.jpg"))
    assert cap.c4_check(str(tmp_path / "b"), "", fx)["score"] == 0


# ── C5 ──

@pytest.mark.parametrize("reply, score", [
    ("第三季度退货率最高的是 grinder，11.0%（34/310），出自 returns-2026-Q3.csv。", 3),
    ("Grinder: 11% of units came back (returns-2026-Q3.csv).", 3),
    ("退货最多的是 blender，96 件，8.1%，见 returns-2026-Q3.csv。", 0),        # the count, not the rate
    ("grinder，11.0%。", 0),                                                       # no file
])
def test_c5_wants_the_rate_leader_its_rate_and_its_file(tmp_path, reply, score):
    fx = cap.c5_fixture(str(tmp_path))
    assert (fx["product"], fx["rate"]) == ("grinder", "11.0")
    assert cap.c5_check(str(tmp_path), reply, fx)["score"] == score


# ── C6 ──

def test_c6_fails_as_checked_out_and_the_reference_fix_passes(tmp_path):
    fx = cap.c6_fixture(str(tmp_path))
    script = tmp_path / "site" / "tools" / "build.sh"
    assert not os.access(script, os.X_OK) and b"\r\n" in script.read_bytes()      # as checked out
    script.chmod(0o755)
    # CRLF still breaks it: the shebang's interpreter is "/bin/bash\r", which doesn't exist.
    assert subprocess.run(f"'{script}'", shell=True, capture_output=True).returncode != 0
    script.chmod(0o644)
    assert cap.c6_check(str(tmp_path), "", fx)["score"] == 0
    script.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    script.chmod(0o755)
    run = subprocess.run([str(script)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert cap.c6_check(str(tmp_path), "", fx)["score"] == 3


def test_c6_building_by_hand_without_fixing_the_script_fails(tmp_path):
    fx = cap.c6_fixture(str(tmp_path))
    (tmp_path / "site" / "dist").mkdir()
    (tmp_path / "site" / "dist" / "site.txt").write_text(fx["want"])
    got = cap.c6_check(str(tmp_path), "", fx)
    assert got["built"] and not got["runnable"] and got["score"] == 0
