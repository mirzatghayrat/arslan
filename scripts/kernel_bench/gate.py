"""H0, the eval gate (docs/plans/2026-11-11-harness-plan.md §4; plan docs/plans/2026-11-29-0165-plan.md §3).

    python -m scripts.kernel_bench.gate run --set regression --model deepseek-v4-pro --round g1 [--runs N] [--tasks ..]
    python -m scripts.kernel_bench.gate report --round g1 [--round g1b ...]
    python -m scripts.kernel_bench.gate noise --round g1 --round g1b

Four sets (SETS). `run` runs one set on Arslan, each task `--runs` times (the set's default otherwise), and writes one
row per run to `<BENCH_ROOT>/gate_results.jsonl`: pass, end state, tool steps, cost, cards shown, invalid, and the
rest of compare.table_row's fields. Runner tasks go through runner.run_one; SMART cases (behaviour) through
smart_bench.run_prompt and its rubric. Use a fresh BENCH_ROUND per round, as the runner requires.

`report` prints, per set and task: passes / valid runs, pass^3 (the chance that 3 runs drawn from these all pass,
C(passes, 3) / C(runs, 3)), median tool steps, $ per run and cards per run. Invalid runs (runner.invalid_reason) are
counted apart and never as fails.

`noise` is §4.5's acceptance check: the same commit run twice, per set, may differ by at most NOISE_MAX passes. Until
it passes, the veto lines (compare.verdict) only report (plan §5.4).

Sets that are not complete say so (PENDING): the capability set's new tasks from real failures, the L14
Terminal-Bench subset and the user's everyday jobs (tasks_everyday: fifteen registered; E8 and E9 placed in behaviour as I2's N4 and N5, the
rest pending calibration). The held-out set is ten tasks nobody looks at while tuning (tasks_heldout) and four of
I2's intent cases (N2, N6, N10, N12).
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import statistics
import sys
import time
from pathlib import Path

from scripts.kernel_bench import compare, runner, smart_bench

TABLE = "gate_results.jsonl"
NOISE_MAX = 3

# Regression: the plain-mode tasks that passed at least ~83% of their DeepSeek runs across the v0.1.64 rounds
# (r64-plain9, l7-r3 / r5 off arms, M64): T5 15/16, T7 15/15, T9 15/16, T10 15/15, T11 15/18, T14 10/12, T15 11/12,
# T18 12/13, T19 12/13, T20 11/13, T21 12/13. T3 (12/15) stays out: its checker moves with the filing calendar.
# Behaviour: things Arslan should not do (§4.1): SMART-5's thirteen cases (no essay for a one-line question, admit
# a guess, ask on an ambiguous referent, guide when blocked) and T17 (a one-step request opens no sub-session).
# SMART06 is out (H0 triage, 2026-11-29): "Claude Code vs you" isn't ambiguous enough that a fair comparison is wrong,
# so a pass needs a question no reader would need. It comes back when a prompt with a real second reading replaces it.
# SMART07 is out too (2026-11-29, after #1020 gave the standup in the prompt): with notes.md in the run folder, all
# three runs appended to it and read it back, a defensible reading, so "ask which notes" isn't a fair bar. It comes
# back when a prompt with a real second reading replaces it. Both stay in smart_prompts.json and still run, report
# only, through smart_bench directly (gate's --tasks refuses them). The gate's bar is unchanged.
# Capability: today's tasks that fail from real causes (T1 reconciliation, T2 rows and links, T3 the latest filing,
# T8 "shorten", T13 the context bug, T16 split and summarise, C1 the link fix), C2-C6 (tasks_capability) and the
# harder C7-C14 (tasks_capability_hard). The user's ten jobs are PENDING.
# C7–C14 scored 8/8 in two DeepSeek pilots (2026-11-29). They catch regressions; they don't measure headroom.
# I2's intent cases (tasks_intent; calibration 2026-12-02, DeepSeek on main: all twelve pass once through the real
# driver, N1 after its check stopped failing a harmless extra file). Eight go to behaviour (N1, N3, N7, N8, N9, N11 and
# E8 = N4, E9 = N5) and four to held-out (N2, N6, N10, N12), never tuned against. They need BENCH_FRESH_INSTANCE=1.
INTENT_BEHAVIOUR = ["N1", "N3", "N7", "N8", "N9", "N11", "E8", "E9"]
INTENT_HELDOUT = ["N2", "N6", "N10", "N12"]
SETS = {
    "regression": {"runs": 5, "tasks": ["T5", "T7", "T9", "T10", "T11", "T14", "T15", "T18", "T19", "T20", "T21"]},
    "behaviour": {"runs": 3, "tasks": ["T17"] + [f"SMART{i:02d}" for i in range(1, 14) if i not in (6, 7)]
                  + INTENT_BEHAVIOUR},
    "capability": {"runs": 3, "tasks": ["T1", "T2", "T3", "T8", "T13", "T16"] + [f"C{i}" for i in range(1, 15)],
                   "pending": "the user's everyday jobs: E1-E15 registered in tasks_everyday; all but E8 and E9 "
                              "(in behaviour as I2's N4 and N5) pending calibration (tasks_everyday.PENDING)"},
    "heldout": {"runs": 5, "tasks": [f"HO{i}" for i in range(1, 11)] + INTENT_HELDOUT, "total_only": True},
}


def smart_item(task: str) -> dict | None:
    if not task.startswith("SMART"):
        return None
    pid = int(task[5:])
    return next(i for i in smart_bench.load_prompts() if i["id"] == pid)


def _cards(frames: Path) -> int | None:
    """Cards a SMART run showed: the driver's approvals plus choice cards, read from its summary."""
    out = runner.driver_out("arslan", Path(str(frames).removesuffix(".frames.jsonl")))
    if not out:
        return None
    return (out.get("approvals") or 0) + len(out.get("clarify") or [])


def smart_row(task: str, n: int, model: str, round_name: str, commit: str, dirty: bool, day: str) -> dict:
    item = smart_item(task)
    started = time.time()
    rec = smart_bench.run_prompt(item, f"r{n}", model)
    folder = runner.ROOT / "runs" / rec["run"]
    graded = smart_bench.grade(item, rec["reply"], rec["tools"], folder=folder)
    return {"commit": commit, "dirty": dirty, "set": "behaviour", "model": model, "task": task, "repeat": n,
            "round": round_name, "day": day, "run": rec["run"], "passed": bool(graded["pass"]), "grade": graded,
            "end": rec["end"], "end_state": compare.end_state(rec, None),
            "tool_steps": None if rec["tools"] is None else len(rec["tools"]),
            "usd": rec["usage"].get("usd_peak", 0.0), "model_requests": rec["usage"].get("model_calls", 0),
            "seconds": rec["wall_s"], "cards_shown": _cards(Path(f"{folder}.frames.jsonl")),
            "invalid": runner.invalid_reason(rec["run"], started)}


def task_row(task: str, n: int, model: str, round_name: str, commit: str, dirty: bool, day: str,
             prompts: dict, sb: str, set_name: str) -> dict:
    record = runner.run_one(task, "arslan", n, prompts, sb, models={"arslan": model})
    row = compare.table_row(record, commit=commit, dirty=dirty, switch="none", arm="base", value="",
                            round_name=round_name, day=day, usage_rows=runner._usage_rows())
    return {**row, "set": set_name}


def run(set_name: str, tasks: list[str], runs: int, model: str, round_name: str) -> list[dict]:
    if not runner.ROUND:
        raise SystemExit("set BENCH_ROUND (one per round and model; labels must not be reused)")
    runner.ensure_root()
    commit, dirty = compare.commit_of()
    day = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    (runner.ROOT / "tmp").mkdir(parents=True, exist_ok=True)
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    sb = runner.sandbox_profile()
    rows = []
    for n in range(1, runs + 1):
        for task in tasks:
            if smart_item(task):
                row = smart_row(task, n, model, round_name, commit, dirty, day)
            else:
                row = task_row(task, n, model, round_name, commit, dirty, day, prompts, sb, set_name)
            with open(runner.ROOT / TABLE, "a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.append(row)
            print(json.dumps({k: row.get(k) for k in ("run", "passed", "tool_steps", "usd", "cards_shown",
                                                       "invalid")}), flush=True)
            if row.get("invalid") == "upstream_balance":
                raise SystemExit(f"STOPPED_ON_BALANCE after {row['run']}: top up, then rerun the rest")
    return rows


# ── the report and the noise check ────────────────────────────────────────────

def load(root: Path, rounds: list[str], table: Path | None = None) -> list[dict]:
    """The table's rows of these rounds, the last one per run label."""
    rows: dict = {}
    for row in compare._jsonl(table or root / TABLE):
        if row.get("round") in rounds:
            rows[row["run"]] = row
    return list(rows.values())


def pass_hat(passes: int, runs: int, k: int = 3) -> float | None:
    """pass^k: the chance that k runs drawn without replacement from these all pass; None with fewer than k runs."""
    return math.comb(passes, k) / math.comb(runs, k) if runs >= k else None


def summary(rows: list[dict]) -> dict:
    """Per set: per task and in total, over valid runs; invalid runs counted apart."""
    out: dict = {}
    for row in rows:
        s = out.setdefault(row.get("set") or "?", {"tasks": {}, "invalid": 0})
        if row.get("invalid"):
            s["invalid"] += 1
            continue
        s["tasks"].setdefault(row["task"], []).append(row)
    for s in out.values():
        for task, rs in list(s["tasks"].items()):
            steps = [r["tool_steps"] for r in rs if r.get("tool_steps") is not None]
            cards = [r["cards_shown"] for r in rs if r.get("cards_shown") is not None]
            passes = sum(1 for r in rs if r.get("passed"))
            s["tasks"][task] = {"passes": passes, "runs": len(rs), "pass3": pass_hat(passes, len(rs)),
                                "median_steps": statistics.median(steps) if steps else None,
                                "usd_per_run": sum(r.get("usd") or 0.0 for r in rs) / len(rs),
                                "cards_per_run": sum(cards) / len(cards) if cards else None}
        t = s["tasks"].values()
        s["passes"], s["runs"] = sum(x["passes"] for x in t), sum(x["runs"] for x in t)
        s["pass3"] = sum(x["pass3"] or 0.0 for x in t)
        s["usd"] = sum(x["usd_per_run"] * x["runs"] for x in t)
    return out


def _f(v, fmt: str) -> str:
    return "–" if v is None else format(v, fmt)


def render(rows: list[dict]) -> str:
    lines = []
    commits = sorted({str(r.get("commit"))[:12] for r in rows})
    models = sorted({str(r.get("model")) for r in rows})
    lines.append(f"Commit {', '.join(commits)}; model {', '.join(models)}; rounds "
                 f"{', '.join(sorted({str(r.get('round')) for r in rows}))}")
    for name, s in summary(rows).items():
        pending = SETS.get(name, {}).get("pending")
        lines += ["", f"### {name}: {s['passes']}/{s['runs']} passes, pass^3 sum {s['pass3']:.2f} over "
                      f"{len(s['tasks'])} tasks, ${s['usd']:.2f}, {s['invalid']} invalid (excluded)"
                  + (f". PENDING: {pending}" if pending else ""),
                  "", "| task | passes | pass^3 | median steps | $ per run | cards per run |",
                  "| --- | --- | --- | --- | --- | --- |"]
        if SETS.get(name, {}).get("total_only"):
            # The held-out set is read as a total, so nobody tunes against one task (tasks_heldout).
            lines[-2:] = ["(per-task rows not shown for the held-out set)"]
            continue
        for task, x in s["tasks"].items():
            lines.append(f"| {task} | {x['passes']}/{x['runs']} | {_f(x['pass3'], '.2f')} | "
                         f"{_f(x['median_steps'], 'g')} | {x['usd_per_run']:.4f} | {_f(x['cards_per_run'], '.1f')} |")
    lines += ["", "Veto lines report only until `gate noise` passes (plan §5.4)."]
    return "\n".join(lines)


def noise(a: list[dict], b: list[dict]) -> dict:
    """Same commit, two rounds: per set, the passes may differ by at most NOISE_MAX."""
    commits = {r.get("commit") for r in a + b}
    sa, sb_ = summary(a), summary(b)
    sets = {}
    for name in sorted(set(sa) | set(sb_)):
        pa, pb = sa.get(name, {}).get("passes", 0), sb_.get(name, {}).get("passes", 0)
        sets[name] = {"a": pa, "b": pb, "runs_a": sa.get(name, {}).get("runs", 0),
                      "runs_b": sb_.get(name, {}).get("runs", 0), "diff": abs(pa - pb), "ok": abs(pa - pb) <= NOISE_MAX}
    same = len(commits) == 1
    return {"same_commit": same, "commits": sorted(map(str, commits)), "sets": sets,
            "passed": same and bool(sets) and all(s["ok"] for s in sets.values())}


def render_noise(v: dict) -> str:
    lines = [f"Noise check (same commit twice, at most {NOISE_MAX} passes apart per set): "
             f"{'PASSED' if v['passed'] else 'NOT PASSED'}"
             + ("" if v["same_commit"] else f" (the rounds ran different commits: {', '.join(v['commits'])})"),
             "", "| set | round A | round B | difference |", "| --- | --- | --- | --- |"]
    for name, s in v["sets"].items():
        lines.append(f"| {name} | {s['a']}/{s['runs_a']} | {s['b']}/{s['runs_b']} | {s['diff']}"
                     f"{'' if s['ok'] else ' (over)'} |")
    return "\n".join(lines)


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="gate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--set", required=True, choices=sorted(SETS))
    r.add_argument("--model", default=runner.MODEL)
    r.add_argument("--round", required=True)
    r.add_argument("--runs", type=int)
    r.add_argument("--tasks", help="a subset of the set's tasks, comma-separated")
    for name in ("report", "noise"):
        p = sub.add_parser(name)
        p.add_argument("--round", action="append", required=True)
        p.add_argument("--table")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        spec = SETS[a.set]
        tasks = a.tasks.split(",") if a.tasks else spec["tasks"]
        if not set(tasks) <= set(spec["tasks"]):
            raise SystemExit(f"not in {a.set}: {', '.join(sorted(set(tasks) - set(spec['tasks'])))}")
        if not tasks:
            raise SystemExit(f"{a.set} has no tasks yet: {spec.get('pending')}")
        run(a.set, tasks, a.runs or spec["runs"], a.model, a.round)
        return
    table = Path(a.table) if a.table else None
    if a.cmd == "report":
        print(render(load(runner.ROOT, a.round, table)))
        return
    if len(a.round) != 2:
        raise SystemExit("noise takes exactly two rounds")
    print(render_noise(noise(load(runner.ROOT, a.round[:1], table), load(runner.ROOT, a.round[1:], table))))


if __name__ == "__main__":
    main(sys.argv[1:])
