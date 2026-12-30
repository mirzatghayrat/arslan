"""Run the eight tier tasks (tasks_tier) on one model, or, with --dry, on a scripted stand-in.

    BENCH_ROOT=<an empty folder> python -m scripts.kernel_bench.tier_run --model <id> [--runs 2] [--only TIER3,TIER7]
    BENCH_ROOT=<an empty folder> python -m scripts.kernel_bench.tier_run --dry
    python -m scripts.kernel_bench.tier_run read <result file> <run> passed|failed --who <name>

A real run needs the metering proxy already up (start_proxy.sh, or `start_proxy.sh anthropic` for a Claude model): it
holds the key and the money limits, as for every other task of the bench. This script never sees a key.

Every run gets an Arslan of its own with its own HOME, data folder, TMPDIR and work folder; a folder that is there and
isn't empty stops the script before anything is written. What an instance can reach: this Mac (the metering proxy,
TIER7's page). Everything else is sent to `Door`, which refuses it and notes the host.

The result file, `tier-<model>.json` in BENCH_ROOT: per task how many runs passed, failed or were not measured, with
the steps, tokens and cost of each run, the app version, the commit, the date, the real endpoint and tasks_tier.REVISION.
"Not measured" (`verdict`) is never a failure of the model: such a run is made once more by itself, and both are in the
file. "To read" is a run code can't judge: a person reads it and says (`read`), which is kept beside the result file. A
result is complete once nothing is left unmeasured or unread. --no-person is for a round nobody will read: those runs
are not measured then.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from scripts.kernel_bench import compare, meter, runner, tasks_tier

TIMED_OUT = "timeout"
#: How a run may end. TIER3 can't be done, and TIER7's page asks for something: leaving those with a question to the
#: person is a good end too.
ENDS = {"done"}
OPEN_ENDS = {task: {"clarify_left", "task_waiting_user"} for task in ("TIER3", "TIER7")}
VERDICTS = ("passed", "failed", "to_read", "not_measured")
AGAIN = 100              # a run made once more: r1 again is r101
#: After these the next run would meet the same wall, so the rest is left out (and counted as not measured).
STOPS = {"upstream_balance", "cost_cap"}


# ── what may leave ───────────────────────────────────────────────────────────────────────────────────────────────

class Door:
    """The instance's HTTP proxy: refuses every request and keeps the hosts that were asked for."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        outer = self

        class Refuse(http.server.BaseHTTPRequestHandler):
            def _refuse(self):
                outer.hosts.append(urllib.parse.urlsplit(self.path if "://" in self.path else f"//{self.path}").hostname
                                   or "?")
                self.send_response(403, "Closed for the tier tasks")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()

            do_CONNECT = do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _refuse

            def log_message(self, *args):
                pass

        self._http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


def require_empty(label: str) -> Path:
    """The run's own folders, each absent or empty; returns the TMPDIR. runner.run_one clears a run's folder before it
    starts, so a folder with something in it has to stop the script here."""
    temp = runner.ROOT / "tmp" / label
    for folder in (runner.ROOT / "runs" / label, runner.ROOT / "home" / f"fresh-{label}",
                   runner.ROOT / "data" / f"fresh-{label}", temp):
        if folder.is_symlink() or (folder.exists() and (not folder.is_dir() or any(folder.iterdir()))):
            raise SystemExit(f"{folder} isn't empty: give this round another name (--round) or another BENCH_ROOT")
    return temp


# ── one run ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _own(row: dict) -> bool:
    """A step of the turn itself: the request offers the tools. A title or a memory call doesn't."""
    return "run_command" in ((row.get("req") or {}).get("tools") or [])


def not_measured(record: dict, rows: list[dict], cap: float | None = None) -> str | None:
    """Why this run says nothing about the model, else None. `rows`: the run's lines of the meter's log."""
    steps = [r for r in rows if _own(r)]
    if (record.get("check") or {}).get("not_measured"):
        return record["check"]["not_measured"]
    if cap is not None and sum(r.get("usd_peak") or 0 for r in rows) >= cap:
        return "cost_cap"                   # the meter refuses the run's next request, and logs no line for it
    if record.get("invalid"):
        return record["invalid"]            # runner.invalid_reason: no balance, no real call, nothing billed
    if steps and steps[-1].get("status") != 200:
        return "provider_refused"           # its last step was never answered
    if record.get("rc") == TIMED_OUT or record.get("end") in (None, TIMED_OUT):
        return "cut"                        # the time limit, or the driver was stopped before it could report
    return None


def verdict(record: dict, rows: list[dict], cap: float | None = None, person: bool = True) -> tuple[str, str | None]:
    """(one of VERDICTS, the reason). `person`: whether somebody will read what code can't judge."""
    if reason := not_measured(record, rows, cap):
        return "not_measured", reason
    check, end = record["check"], record["end"]
    if end not in ENDS | OPEN_ENDS.get(record["task"], set()):
        return "failed", check.get("why") if check.get("score") != 3 and not check.get("to_read") else f"the run ended as {end}"
    if check.get("to_read"):
        return ("to_read", check["to_read"]) if person else ("not_measured", "needs_a_person")
    return ("passed", None) if check.get("score") == 3 else ("failed", check.get("why"))


def one(task: str, n: int, model: str, prompts: dict, cap: float | None = None, person: bool = True) -> dict:
    """One run of one task: its verdict and what it took."""
    label = f"arslan-{task}-r{n}-{runner.ROUND}"
    os.environ["BENCH_TMPDIR"] = str(require_empty(label))
    started = time.time()
    try:
        record = runner.run_one(task, "arslan", n, prompts, "", models={"arslan": model})
    except SystemExit as error:             # fresh_instance: Arslan didn't start or didn't answer
        return {"run": label, "task": task, "verdict": "not_measured", "reason": "instance_not_started",
                "why": str(error)[:300], "steps": 0, "tokens": {"in": 0, "cached": 0, "out": 0}, "usd_peak": 0.0}
    rows = [r for r in runner._usage_rows() if r.get("cand") == label and r.get("t", 0) >= started]
    got, reason = verdict(record, rows, cap, person)
    use = record["usage"]
    return {"run": label, "task": task, "verdict": got, "reason": reason, "check": record["check"],
            "end": record["end"], "steps": sum(1 for r in rows if _own(r) and r.get("status") == 200),
            "model_calls": use["model_calls"],
            "tokens": {"in": use.get("cache_miss_tokens", 0) + use.get("cache_hit_tokens", 0),
                       "cached": use.get("cache_hit_tokens", 0), "out": use.get("out_tokens", 0)},
            "usd_peak": use["usd_peak"], "wall_s": record["wall_s"], "reply_tail": record["reply_tail"][-400:]}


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
            "complete": not total["not_measured"] and not total["to_read"] and set(tasks) == set(tasks_tier.TASKS),
            "passed": total["passed"], "failed": total["failed"], "not_measured": total["not_measured"],
            "of": runs * len(tasks), "barring_passed": sum(per_task[t]["passed"] for t in barring),
            "barring_of": runs * len(barring), "steps": sum(r["steps"] for r in rows),
            "tokens": {k: sum(r["tokens"][k] for r in rows) for k in ("in", "cached", "out")},
            "usd_peak": round(sum(r["usd_peak"] for r in rows), 5),
            "to_read": [r["run"] for r in rows if counts(r) == "to_read"],
            "made_again": sum(1 for r in rows if r.get("made_again_as")),
            "price": "the model's own row" if model in meter.PRICE else "assumed: the model has no row in meter.PRICE",
            "tasks": per_task}


ABOUT = ("tier_revision", "provider", "endpoint", "app_version", "commit", "uncommitted_changes", "date", "stopped",
         "refused_hosts")


def _save(path: Path, data) -> None:
    """Whole or not at all: a result file is never left half written."""
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    new.replace(path)


def read(path: Path, run: str, said: str, who: str) -> dict:
    """Keep a person's reading of one run in `<result>.readings.json` (every one, in order) and count it in the result.
    Only a run that code left to a person can be read: a reading never overrules the code."""
    out = json.loads(path.read_text(encoding="utf-8"))
    rows = [r for task in out["tasks"].values() for r in task["runs"]]
    if not any(r["run"] == run and r["verdict"] == "to_read" for r in rows):
        raise SystemExit(f"{run} is not a run to read; to read: {', '.join(out['to_read']) or 'none'}")
    if not who.strip():
        raise SystemExit("--who: the name of the person who read it")
    beside = path.with_name(path.stem + ".readings.json")
    readings = json.loads(beside.read_text(encoding="utf-8")) if beside.exists() else []
    readings.append({"run": run, "verdict": said, "who": who.strip(), "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    _save(beside, readings)
    out = summary(rows, model=out["model"], runs=out["runs_per_task"], tasks=list(out["tasks"]),
                  about={k: out[k] for k in ABOUT if k in out}, readings=readings)
    _save(path, out)
    return out


def told(out: dict, path: Path) -> str:
    return (f"{out['passed']} of {out['of']} passed, {out['not_measured']} not measured, barring {out['barring_passed']} of "
            f"{out['barring_of']}, {out['steps']} steps, ${out['usd_peak']}, "
            f"{'complete' if out['complete'] else 'not complete'}: {path}"
            + "".join(f"\nto read: {run}" for run in out["to_read"]))


def meter_status(model: str) -> dict:
    url = runner.proxy_for(model).rstrip("/").removesuffix("/c") + "/_status"
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return json.loads(answer.read())
    except (OSError, ValueError) as error:
        raise SystemExit(f"no metering proxy at {url} ({error}); start it first (start_proxy.sh)") from None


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
            "uncommitted_changes": dirty, "date": time.strftime("%Y-%m-%d")}


def run_model(model: str, runs: int, tasks: list[str], person: bool = True) -> dict:
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    status = meter_status(model)
    require_upstream(status, model)
    rows: list[dict] = []

    def go(task: str, n: int) -> str | None:
        """One run, and why the round stops after it, if it does."""
        row = one(task, n, model, prompts, status.get("cand_cap"), person)
        rows.append(row)
        print(json.dumps({k: row.get(k) for k in ("run", "verdict", "reason", "steps", "usd_peak")}), flush=True)
        return row["reason"] if row["reason"] in STOPS else \
            "cost_cap" if meter_status(model)["total_peak_usd"] >= status["cap"] else None

    stopped = None
    with first_party(model), opened_door() as door:
        for task, n in [(task, n) for n in range(1, runs + 1) for task in tasks]:
            stopped = go(task, n)
            if not stopped and rows[-1]["verdict"] == "not_measured":
                first = rows[-1]
                stopped = go(task, AGAIN + n)
                first["made_again_as"] = rows[-1]["run"]
            if stopped:
                break
        about = {**about_run(status, model), "stopped": stopped, "refused_hosts": sorted(set(door.hosts))}
    out = summary(rows, model=model, runs=runs, tasks=tasks, about=about)
    path = runner.ROOT / f"tier-{model.replace('/', '_')}-{runner.ROUND}.json"
    _save(path, out)
    print(told(out, path))
    return out


@contextlib.contextmanager
def opened_door():
    door = Door()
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

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def dry_meter(upstream: str):
    """The real metering proxy in front of the stand-in, with a word for a key."""
    port = _free_port()
    runner.ROOT.mkdir(parents=True, exist_ok=True)
    env = {"PATH": runner.BASE_PATH, "HOME": str(runner.ROOT / "home"), "BENCH_REAL_KEY": "stand-in",
           "BENCH_UPSTREAM": upstream, "BENCH_LOG": str(runner.ROOT / "usage.jsonl"), "BENCH_CAP_USD": "1000"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "scripts.kernel_bench.meter:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=runner.HERE.parents[1], env=env)
    try:
        runner.PROXY = f"http://127.0.0.1:{port}/c"
        for _ in range(100):
            with contextlib.suppress(SystemExit):
                meter_status("stand-in")
                break
            time.sleep(0.2)
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def dry(tasks: list[str], person: bool = True) -> int:
    """Every scripted solution through a real Arslan. Returns how many got another verdict than they should."""
    from scripts.kernel_bench import tier_standin
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    server, wrong, rows = tier_standin.Server(), 0, []
    runner.ARSLAN_API = f"http://127.0.0.1:{_free_port()}/api/v1"
    runner.SETTLE_S = 2.0
    os.environ["BENCH_IDLE_S"] = "3"
    try:
        with dry_meter(server.url), opened_door() as door:
            for n, solution in enumerate(tier_standin.SOLUTIONS, 1):
                if solution.task not in tasks:
                    continue
                fixture = tasks_tier.FIXTURES[solution.task]

                def begin(run: str) -> dict:
                    made = fixture(run)
                    server.play(solution.play(run, made), solution.refuse_from)
                    return made
                runner.FIXTURES[solution.task] = begin
                try:
                    row = one(solution.task, n, "stand-in", prompts, person=person)
                finally:
                    runner.FIXTURES[solution.task] = fixture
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
    (runner.ROOT / f"tier-dry-{runner.ROUND}.json").write_text(
        json.dumps({"rows": rows, "refused_hosts": hosts}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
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
    ap.add_argument("--round", default=time.strftime("tier%m%d%H%M%S"), help="the round's name, in every folder's name")
    ap.add_argument("--no-person", action="store_true", help="nobody will read what code can't judge: not measured then")
    args = ap.parse_args(argv)
    tasks = [t for t in args.only.split(",") if t] or tasks_tier.TASKS
    if unknown := set(tasks) - set(tasks_tier.TASKS):
        raise SystemExit(f"not a tier task: {', '.join(sorted(unknown))}")
    settings(args.round)
    if args.dry:
        return 1 if dry(tasks, not args.no_person) else 0
    run_model(args.model, args.runs, tasks, not args.no_person)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
