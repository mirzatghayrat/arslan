"""H0's eval gate (scripts/kernel_bench/gate.py): the sets, pass^3, the report, the noise check."""
from __future__ import annotations

import json

import pytest

from scripts.kernel_bench import gate, runner, smart_bench


def _row(task, passed, *, set_="regression", rnd="a", n=1, commit="c1", steps=4, usd=0.1, cards=1, invalid=None):
    return {"set": set_, "task": task, "passed": passed, "round": rnd, "run": f"arslan-{task}-r{n}-{rnd}",
            "commit": commit, "model": "m", "tool_steps": steps, "usd": usd, "cards_shown": cards, "invalid": invalid}


def test_the_sets_name_real_tasks():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    smart = {i["id"] for i in smart_bench.load_prompts()}
    for spec in gate.SETS.values():
        for task in spec["tasks"]:
            assert (int(task[5:]) in smart) if task.startswith("SMART") else (task in prompts and task in runner.CHECKS)
    every = [t for s in gate.SETS.values() for t in s["tasks"]]
    assert len(every) == len(set(every))                             # a task is in one set only
    assert len(gate.SETS["regression"]["tasks"]) in range(10, 14) and gate.SETS["regression"]["runs"] == 5
    assert gate.SETS["capability"]["pending"] and "pending" not in gate.SETS["heldout"]   # held-out: 10, complete


@pytest.mark.parametrize("passes, runs, want", [(5, 5, 1.0), (4, 5, 0.4), (2, 5, 0.0), (3, 3, 1.0), (1, 2, None)])
def test_pass_hat(passes, runs, want):
    got = gate.pass_hat(passes, runs)
    assert got == want if want is None else got == pytest.approx(want)


def test_the_summary_counts_invalid_runs_apart():
    rows = [_row("T5", True, n=i) for i in range(1, 5)] + [_row("T5", False, n=5, invalid="upstream_balance"),
                                                          _row("T7", False, steps=None, cards=None)]
    s = gate.summary(rows)["regression"]
    assert s["invalid"] == 1 and (s["passes"], s["runs"]) == (4, 5)
    assert s["tasks"]["T5"]["pass3"] == 1.0 and s["tasks"]["T7"]["median_steps"] is None
    text = gate.render(rows)
    assert "| T5 | 4/4 | 1.00 | 4 |" in text and "1 invalid (excluded)" in text and "report only" in text


def test_the_noise_check_passes_within_three_and_only_on_one_commit():
    a = [_row("T5", True, n=i) for i in range(1, 6)]
    b = [_row("T5", i > 3, rnd="b", n=i) for i in range(1, 6)]           # 2 passes against 5: 3 apart
    assert gate.noise(a, b)["passed"]
    b[3]["passed"] = False                                                # 4 apart
    v = gate.noise(a, b)
    assert not v["passed"] and v["sets"]["regression"]["diff"] == 4 and "(over)" in gate.render_noise(v)
    other = [dict(r, commit="c2") for r in a]
    assert not gate.noise(a, other)["passed"] and "different commits" in gate.render_noise(gate.noise(a, other))


def test_load_keeps_the_last_row_per_run_and_only_the_rounds_asked(tmp_path):
    rows = [_row("T5", False), _row("T5", True), _row("T7", True, rnd="z")]
    (tmp_path / gate.TABLE).write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = gate.load(tmp_path, ["a"])
    assert [(r["task"], r["passed"]) for r in got] == [("T5", True)]


def test_run_writes_a_row_per_run_and_stops_on_balance(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "ROUND", "g1")
    monkeypatch.setattr(runner, "ensure_root", lambda: None)
    monkeypatch.setattr(runner, "sandbox_profile", lambda: "sb")
    monkeypatch.setattr(gate.compare, "commit_of", lambda: ("c1", False))
    seen = []

    def fake_task(task, n, *a, **k):
        seen.append((task, n))
        return _row(task, True, n=n, rnd="g1", invalid="upstream_balance" if (task, n) == ("T7", 2) else None)
    monkeypatch.setattr(gate, "task_row", fake_task)
    monkeypatch.setattr(gate, "smart_row", lambda task, n, *a: seen.append((task, n)) or
                        _row(task, False, set_="behaviour", n=n, rnd="g1"))
    with pytest.raises(SystemExit, match="STOPPED_ON_BALANCE"):
        gate.run("regression", ["T5", "T7", "SMART01"], 3, "m", "g1")
    assert seen == [("T5", 1), ("T7", 1), ("SMART01", 1), ("T5", 2), ("T7", 2)]
    assert len((tmp_path / gate.TABLE).read_text().splitlines()) == 5


def test_run_refuses_without_a_round_and_a_set_without_tasks(monkeypatch):
    monkeypatch.setattr(runner, "ROUND", "")
    with pytest.raises(SystemExit, match="BENCH_ROUND"):
        gate.run("regression", ["T5"], 1, "m", "g1")
    monkeypatch.setitem(gate.SETS, "empty", {"runs": 1, "tasks": [], "pending": "later"})
    with pytest.raises(SystemExit, match="no tasks yet"):
        gate.main(["run", "--set", "empty", "--round", "g1"])
    with pytest.raises(SystemExit, match="not in regression"):
        gate.main(["run", "--set", "regression", "--round", "g1", "--tasks", "T1"])
