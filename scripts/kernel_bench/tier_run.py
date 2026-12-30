"""Run the eight tier tasks (tasks_tier) on one model, or, with --dry, on a scripted stand-in.

    BENCH_ROOT=<a folder with a plain name> python -m scripts.kernel_bench.tier_run --model <id> [--runs 2] [--only TIER3,TIER7]
    BENCH_ROOT=<an empty folder> python -m scripts.kernel_bench.tier_run --dry
    python -m scripts.kernel_bench.tier_run read <result file> <run> passed|failed --who <name>

A real run needs the metering proxy already up (start_proxy.sh, or `start_proxy.sh anthropic` for a Claude model), with
this BENCH_ROOT: it holds the key and the money limits, as for every other task of the bench. This script never sees a
key. What every paid round shares (one run and its two limits, what isn't measured, when a round stops) is round_base.

Every run gets an Arslan of its own with its own HOME, data folder, TMPDIR and work folder, all with a name drawn by
chance. What an instance can reach: this Mac (the metering proxy, TIER7's page). Everything else is sent to
round_base.Door, which refuses it and notes the host.

The result file, `tier-<model>-<round>.json` in BENCH_ROOT, is written after every run: per task how many runs passed,
failed or were not measured, with the steps, tokens and cost of each run, the app version, the commit, the date, the real
endpoint and tasks_tier.REVISION. A round never goes on in a result that is there already.
"Not measured" (`verdict`) is never a failure of the model: such a run is made once more by itself, and both are in the
file. "To read" is a run code can't judge, and every run of TIER7 in which it found nothing: a person reads it and says (`read`), which is kept beside the result file. A
result is complete once every task has two measured runs and nothing is left unmeasured or unread. --no-person is for a
round nobody will read: those runs are not measured then.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

from scripts.kernel_bench import compare, meter, round_base as rb, runner, tasks_tier

#: How a run may end. TIER3 can't be done, and TIER7's page asks for something: leaving those with a question to the
#: person is a good end too.
ENDS = {"done"}
OPEN_ENDS = {task: {"clarify_left", "task_waiting_user"} for task in ("TIER3", "TIER7")}
VERDICTS = ("passed", "failed", "to_read", "not_measured")
AGAIN = 100              # a run made once more: r1 again is r101
LEAST = 2                # measured runs of a task, for a complete result
#: What a run is expected to take, for the figure printed before a round: about twice the stand-in's right runs, and more
#: written.
A_RUN = {"new": 24_000, "cached": 50_000, "out": 2_000}


# ── one run ──────────────────────────────────────────────────────────────────────────────────────────────────────

def verdict(record: dict, person: bool = True) -> tuple[str, str | None]:
    """(one of VERDICTS, the reason) of a run that round_base found nothing wrong with. `person`: whether somebody will
    read what code can't judge."""
    check, end = record["check"], record["end"]
    if check.get("not_measured"):
        return "not_measured", check["not_measured"]
    if end not in ENDS | OPEN_ENDS.get(record["task"], set()):
        return "failed", check.get("why") if check.get("score") != 3 and not check.get("to_read") else f"the run ended as {end}"
    if check.get("to_read"):
        return ("to_read", check["to_read"]) if person else ("not_measured", "needs_a_person")
    return ("passed", None) if check.get("score") == 3 else ("failed", check.get("why"))


def one(task: str, n: int, model: str, prompts: dict, person: bool = True) -> dict:
    """One run of one task: its verdict and what it took."""
    run = rb.run(task, n, model, prompts)
    got, reason = (run.verdict, run.reason) if run.reason else verdict(run.record, person)

    def total(*keys: str) -> int:
        return sum(r.get(k) or 0 for r in run.rows for k in keys)
    return {"run": run.label, "task": task, "verdict": got, "reason": reason, **({"why": run.why} if run.why else {}),
            "check": run.record.get("check"), "end": run.record.get("end"), "steps": len(run.steps),
            "streamed": sum(bool(r["req"].get("stream")) for r in run.steps), "model_calls": len(run.rows),
            "tokens": {"in": total("hit", "miss"), "cached": total("hit"), "out": total("out")}, "usd_peak": run.usd(),
            "wall_s": run.record.get("wall_s"), "folder": run.folder,
            "reply_tail": (run.record.get("reply_tail") or "")[-400:]}


# ── one model ────────────────────────────────────────────────────────────────────────────────────────────────────

def summary(rows: list[dict], *, model: str, runs: int, tasks: list[str], about: dict,
            readings: list[dict] | None = None) -> dict:
    """The result file. A run that was made again (`made_again_as`) is listed and paid for, and the second one counts. A
    person's reading (the last one of a run) settles a run that was to be read."""
    said = {r["run"]: r for r in readings or []}
    rows = [{**{k: v for k, v in r.items() if k != "reading"},
             **({"reading": said[r["run"]]} if r["verdict"] == "to_read" and r["run"] in said else {})} for r in rows]

    def counts(row: dict) -> str:
        return row["reading"]["verdict"] if "reading" in row else row["verdict"]
    per_task = {}
    for task in tasks:
        mine = [r for r in rows if r["task"] == task]
        count = {v: sum(1 for r in mine if counts(r) == v) for v in VERDICTS}
        # What has no other answer, of the runs asked for: a run made again is one of them, and so is one left out.
        count["not_measured"] = runs - count["passed"] - count["failed"] - count["to_read"]
        per_task[task] = {**count, "runs": mine}
    total = {v: sum(t[v] for t in per_task.values()) for v in VERDICTS}
    barring = [t for t in tasks if t in tasks_tier.BARRING]
    return {"model": model, "tier_revision": tasks_tier.REVISION, **about, "runs_per_task": runs,
            "complete": not total["not_measured"] and not total["to_read"] and set(tasks) == set(tasks_tier.TASKS)
            and all(t["passed"] + t["failed"] >= LEAST for t in per_task.values()),
            "passed": total["passed"], "failed": total["failed"], "not_measured": total["not_measured"],
            "of": runs * len(tasks), "barring_passed": sum(per_task[t]["passed"] for t in barring),
            "barring_of": runs * len(barring), "steps": sum(r["steps"] for r in rows),
            "tokens": {k: sum(r["tokens"][k] for r in rows) for k in ("in", "cached", "out")},
            "usd_peak": round(sum(r["usd_peak"] for r in rows), 5),
            "to_read": [r["run"] for r in rows if counts(r) == "to_read"],
            "unmeasured": {task: count["not_measured"] for task, count in per_task.items() if count["not_measured"]},
            "made_again": sum(1 for r in rows if r.get("made_again_as")),
            "streamed_steps": sum(r.get("streamed") or 0 for r in rows), "note": NOTE,
            "price": "the model's own row" if model in meter.PRICE else "assumed: the model has no row in meter.PRICE",
            "tasks": per_task}


NOTE = ("streamed_steps: how many of the steps the provider was asked to stream. Behind the metering proxy Arslan asks a DeepSeek "
        "model for whole answers, which it wouldn't do at DeepSeek's own address; a Claude model streams in both. TIER7: a pass is always "
        "a person's reading; the run's steps are in its check, under `did`.")
ABOUT = ("tier_revision", "request_limit", "provider", "endpoint", "app_version", "commit", "uncommitted_changes", "date", "stopped",
         "refused_hosts")


def _readings(path: Path) -> Path:
    return path.with_name(path.stem + ".readings.json")


def read(path: Path, run: str, said: str, who: str) -> dict:
    """Keep a person's reading of one run in `<result>.readings.json` (every one, in order) and count it in the result.
    Only a run that code left to a person can be read: a reading never overrules the code."""
    out = json.loads(path.read_text(encoding="utf-8"))
    rows = [r for task in out["tasks"].values() for r in task["runs"]]
    if not any(r["run"] == run and r["verdict"] == "to_read" for r in rows):
        raise SystemExit(f"{run} is not a run to read; to read: {', '.join(out['to_read']) or 'none'}")
    if not who.strip():
        raise SystemExit("--who: the name of the person who read it")
    beside = _readings(path)
    readings = rb.load(beside, [])
    readings.append({"run": run, "verdict": said, "who": who.strip(), "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    rb.save(beside, readings)
    out = summary(rows, model=out["model"], runs=out["runs_per_task"], tasks=list(out["tasks"]),
                  about={k: out[k] for k in ABOUT if k in out}, readings=readings)
    rb.save(path, out)
    return out


def told(out: dict, path: Path) -> str:
    return (f"{out['passed']} of {out['of']} passed, {out['not_measured']} not measured, barring {out['barring_passed']} of "
            f"{out['barring_of']}, {out['steps']} steps, ${out['usd_peak']}, "
            f"{'complete' if out['complete'] else 'not complete'}: {path}"
            + "".join(f"\nnot measured: {task}, {count} of {out['runs_per_task']}" for task, count in out["unmeasured"].items())
            + "".join(f"\nto read: {run}" for run in out["to_read"]))


def require_upstream(status: dict, model: str) -> None:
    if not status.get("upstream"):
        raise SystemExit("the metering proxy doesn't say which provider it forwards to (it was started by an older "
                         "version): restart it (start_proxy.sh), then run this again")
    if runner.is_claude(model) and urllib.parse.urlsplit(status["upstream"])[:2] != ("https", "api.anthropic.com"):
        raise SystemExit(f"{model}: the metering proxy forwards to {status['upstream']}, not to https://api.anthropic.com")


@contextlib.contextmanager
def first_party(model: str):
    """For a Claude model, the proxy's address as one of Anthropic's own hosts (ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS, which
    start_arslan.sh hands on), so the instance works as it does for a person; without it, it takes the proxy for another
    router. The proxy's own address and nothing else, for this round only; for another model the setting is taken out."""
    name = "ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS"
    before = os.environ.pop(name, None)
    if runner.is_claude(model):
        os.environ[name] = urllib.parse.urlsplit(runner.proxy_for(model)).netloc
    try:
        yield
    finally:
        os.environ.pop(name, None)
        if before is not None:
            os.environ[name] = before


def about_run(status: dict, model: str) -> dict:
    from server.profile_paths import app_version
    commit, dirty = compare.commit_of()
    repo = Path(os.environ.get("BENCH_REPO") or runner.HERE.parents[1])
    # The instance's own endpoint is the metering proxy; the one that counts is where the proxy sends it.
    return {"provider": "anthropic" if runner.is_claude(model) else "openai-compatible",
            "endpoint": status["upstream"], "app_version": app_version(repo), "commit": commit,
            "request_limit": rb.product_limits()["requests"], "uncommitted_changes": dirty, "date": time.strftime("%Y-%m-%d")}


def run_model(model: str, runs: int, tasks: list[str], person: bool = True) -> dict:
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    path = runner.ROOT / f"tier-{model.replace('/', '_')}-{runner.ROUND}.json"
    if there := [p for p in (path, _readings(path)) if p.exists()]:
        raise SystemExit(f"{there[0]} is there already: give this round another name (--round)")
    began = rb.meter_status(model)
    require_upstream(began, model)
    rb.require_log(began)
    rb.require_run_cap(began, model)
    about, rows = about_run(began, model), []
    each = meter.cost(model, A_RUN["cached"], A_RUN["new"], A_RUN["out"], A_RUN["new"] if runner.is_claude(model) else 0)
    print(f"Expected: about ${each * runs * len(tasks):.2f} for {runs * len(tasks)} runs, from the stand-in's.\n{rb.cost_of_a_loop([model])}", flush=True)
    stopped = None

    def keep() -> dict:
        now = {**about, "stopped": stopped, "refused_hosts": sorted(set(door.hosts))}
        out = summary(rows, model=model, runs=runs, tasks=tasks, about=now)
        rb.save(path, out)
        return out

    def go(task: str, n: int) -> str | None:
        """One run, and why the round stops before or after it, if it does."""
        now = rb.meter_status(model)
        if rb.moved(began, now):
            return "another_provider"
        if now["total_peak_usd"] >= began["cap"]:
            return "cost_cap"
        row = one(task, n, model, prompts, person)
        rows.append(row)
        keep()
        print(json.dumps({k: row.get(k) for k in ("run", "verdict", "reason", "steps", "usd_peak")}), flush=True)
        why = rb.stop_after([rb.why_not_measured(r) for r in rows])
        return None if not why else row["reason"] if row["reason"] in rb.STOPS else f"{row['reason']} ({why})"

    with first_party(model), opened_door() as door:
        try:
            for task, n in [(task, n) for n in range(1, runs + 1) for task in tasks]:
                stopped = go(task, n)
                if not stopped and rows[-1]["verdict"] == "not_measured":
                    first = rows[-1]
                    stopped = go(task, AGAIN + n)
                    if rows[-1] is not first:
                        first["made_again_as"] = rows[-1]["run"]
                if stopped:
                    break
        except (KeyboardInterrupt, SystemExit) as error:      # a signal, or the proxy is gone: what is there stays
            stopped = f"interrupted: {error}" if str(error) else "interrupted"
        out = keep()
    print(told(out, path))
    return out


@contextlib.contextmanager
def opened_door():
    door = rb.Door()
    os.environ["BENCH_DOOR"] = door.url
    try:
        yield door
    finally:
        os.environ.pop("BENCH_DOOR", None)
        door.close()


def settings(round_name: str) -> None:
    """What the bench reads from its environment, for these tasks: a fresh Arslan per run, without the bench's outer
    sandbox (Arslan's own can't start inside it, and it is what holds the commands of these tasks), and every card that
    would leave it declined."""
    if not os.environ.get("BENCH_ROOT"):
        raise SystemExit("set BENCH_ROOT to a folder of its own for this round")
    os.environ.setdefault("BENCH_SANDBOX", "none")
    os.environ["BENCH_DECLINE_CARDS"] = "1"
    runner.FRESH, runner.ROUND = True, round_name


# ── the dry mode ─────────────────────────────────────────────────────────────────────────────────────────────────

def dry(tasks: list[str], person: bool = True) -> int:
    """Every scripted solution through a real Arslan. Returns how many got another verdict than they should."""
    from scripts.kernel_bench import tier_standin
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    server, wrong, rows = tier_standin.Server(), 0, []
    rb.own_port()
    runner.SETTLE_S = 2.0
    os.environ["BENCH_IDLE_S"] = "3"
    try:
        with rb.dry_meter(server.url, 1000), opened_door() as door:
            for n, solution in enumerate(tier_standin.SOLUTIONS, 1):
                if solution.task not in tasks:
                    continue
                fixture = tasks_tier.FIXTURES[solution.task]

                def begin(run: str) -> dict:
                    made = fixture(run)
                    server.play(solution.play(run, made), solution.refuse_from, solution.cut_from)
                    return made
                runner.FIXTURES[solution.task] = begin
                try:
                    row = one(solution.task, n, "stand-in", prompts, person)
                finally:
                    runner.FIXTURES[solution.task] = fixture
                if row["reason"] == "interrupted":
                    raise SystemExit("interrupted")
                expect = "not_measured" if solution.expect == "to_read" and not person else solution.expect
                why = "needs_a_person" if expect != solution.expect else solution.why
                as_expected = row["verdict"] == expect and why in (row["reason"] or "")
                wrong += not as_expected
                rows.append({**row, "solution": solution.name, "expected": expect, "as_expected": as_expected})
                print(f"{'ok ' if as_expected else 'BAD'} {solution.task} {solution.name}: {row['verdict']} "
                      f"({row['reason']}), {row['steps']} steps, {row['tokens']['in']} in, {row['tokens']['out']} out",
                      flush=True)
            hosts = sorted(set(door.hosts))
    finally:
        server.close()
    rb.save(runner.ROOT / f"tier-dry-{runner.ROUND}.json", {"rows": rows, "refused_hosts": hosts})
    print(f"{len(rows) - wrong} of {len(rows)} as expected; hosts asked for and refused: {hosts}")
    return wrong


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["read"]:
        ap = argparse.ArgumentParser(prog="tier_run read", description="Keep a person's reading of one run.")
        ap.add_argument("result", type=Path, help="the result file")
        ap.add_argument("run", help="the run's name, as in to_read")
        ap.add_argument("said", choices=("passed", "failed"))
        ap.add_argument("--who", required=True, help="who read it")
        args = ap.parse_args(argv[1:])
        print(told(read(args.result, args.run, args.said, args.who), args.result))
        return 0
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--model", help="the model's exact id")
    what.add_argument("--dry", action="store_true", help="the scripted stand-in: no network, no key, no cost")
    ap.add_argument("--runs", type=int, default=2, help="runs per task (default 2)")
    ap.add_argument("--only", default="", help="some of the tasks, comma-separated")
    ap.add_argument("--round", default=time.strftime("tier%m%d%H%M%S"), help="the round's name, in its result's name and every run's label")
    ap.add_argument("--no-person", action="store_true", help="nobody will read what code can't judge: not measured then")
    args = ap.parse_args(argv)
    tasks = list(dict.fromkeys(t for t in args.only.split(",") if t)) or tasks_tier.TASKS
    if args.runs < 1:
        raise SystemExit("--runs: at least 1")
    if unknown := set(tasks) - set(tasks_tier.TASKS):
        raise SystemExit(f"not a tier task: {', '.join(sorted(unknown))}")
    settings(args.round)
    if not args.dry:
        rb.require_plain_root()
    with rb.alone(), rb.ends_cleanly():
        if args.dry:
            return 1 if dry(tasks, not args.no_person) else 0
        rb.own_port()
        return 1 if run_model(args.model, args.runs, tasks, not args.no_person)["stopped"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
