"""What a round that spends money shares (prompt_compare, look_round, tier_run): one run held by the metering proxy, what
makes it "not measured", the two limits of a run, and how a round is kept, stopped and gone on with.

The two limits. A number of answered requests of its own turn is what fails a run, the same for every model and text:
Arslan's own wrap-up point for model requests, read from the checkout under test (`product_limits`). Its other one, so many
tool calls, comes before it, so a run that ends properly by itself isn't cut. A run's limit in money (BENCH_RUN_CAP_USD) is only the bench's emergency stop: it
stands above what a run at the request limit costs (`cost_at_limit`), and a run it ends isn't measured and stops the
round, because then the two were set wrongly. The proxy's whole cap is the round's hard stop.

A run's label has a random part and is the only one the proxy accepts while the run goes; the folders the model sees
have another random name (runner.SEEN_AS), so nothing in a path says what the run is about.
"""
from __future__ import annotations

import contextlib
import fcntl
import functools
import http.server
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from scripts.kernel_bench import meter, runner

TOO_MANY = "ran past the request limit"
#: A message at that limit, in tokens: as many as Arslan's own hard stop allows one (it counts a cached one as a tenth), with
#: so many new ones and so many written by the model for each request. Several times the dearest run so far.
CACHED_WEIGHT, NEW, WRITTEN = .1, 4_000, 2_000
#: One run that goes round and round to a limit of 120 requests, as Arslan sent it in a dry run (prompt_dry.ENDLESS: each step
#: a call of about 400 tokens and a result of about 1100, no reasoning): its new, cached and written tokens. What such a run
#: costs is estimated from this; `cost_at_limit` is the most it could.
LOOP = {"requests": 120, "new": 491_000, "cached": 2_331_000, "out": 56_000}
#: After these the next run would meet the same wall. Such a run isn't the attempt its place gets.
STOPS = {
    "upstream_balance": "the provider's balance is used up",
    "cost_cap": "the metering proxy's whole cap is reached",
    "run_cap": "a run reached its limit in money before its request limit: the two are set wrongly (BENCH_RUN_CAP_USD)",
    "another_provider": "the metering proxy forwards somewhere else than when the run began",
    "proxy_gone": "the metering proxy no longer answers",
    "bench_error": "the bench itself failed",
    "interrupted": "the round was told to stop",
    "another_text": "a request began with another long text than its checkout's",        # prompt_compare
    "another_model": "a request went to another model than the round's",
}
#: ... and after these a person looks first: the round isn't gone on with by itself.
FAULTS = {"another_text", "another_model"}
#: ... and after these when one of them happens twice running.
STOPS_TWICE = {"no_real_calls", "zero_cost", "provider_refused", "instance_not_started", "instance_crashed", "proxy_restarted",
               "provider_silent"}
IN_A_ROW = 3             # runs that weren't measured, whatever the reasons: that isn't chance


# ── files ────────────────────────────────────────────────────────────────────────────────────────────────────────

def load(path: Path, empty):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else empty


def _put(path: Path, text: str) -> None:
    """Whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8")
    new.replace(path)


def save(path: Path, data) -> None:
    _put(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def add_line(path: Path, row: dict) -> None:
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    _put(path, before + json.dumps(row, ensure_ascii=False) + "\n")


# ── the metering proxy ───────────────────────────────────────────────────────────────────────────────────────────

def meter_status(model: str = "") -> dict:
    url = runner.proxy_for(model).rstrip("/").removesuffix("/c") + "/_status"
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return json.loads(answer.read())
    except (OSError, ValueError) as error:
        raise SystemExit(f"no metering proxy at {url} ({error}); start it first (start_proxy.sh)") from None


def require_log(status: dict) -> None:
    """The proxy is this version's, and it writes where this round adds up."""
    if "started" not in status or "refused" not in status:
        raise SystemExit("the metering proxy was started by an older version: restart it from this checkout (start_proxy.sh)")
    if status.get("log") != os.path.abspath(runner.ROOT / "usage.jsonl"):
        raise SystemExit(f"the metering proxy writes to {status.get('log') or 'a log it does not name'}, not to this "
                         "BENCH_ROOT: start it with the same BENCH_ROOT")


READ_LIMITS = """
import json, os, sys
import arslan
if not arslan.__file__.startswith(os.getcwd() + os.sep):
    raise SystemExit("there is no arslan package here")         # an installed one would answer for it
from arslan.execution_budget import run_budget
budget = run_budget(sys.argv[1])
print(json.dumps({"requests": budget.soft.model_requests, "tokens": budget.limits.tokens}))
"""


READ_WAITS = """
import json, os
import arslan
if not arslan.__file__.startswith(os.getcwd() + os.sep):
    raise SystemExit("there is no arslan package here")
from arslan.llm import stream_assembly
from arslan.llm.providers.anthropic_provider import AnthropicProvider
print(json.dumps({"streamed": stream_assembly.IDLE_S, "whole": AnthropicProvider.TIMEOUT.read}))
"""


@functools.lru_cache
def _read(repo: str, script: str, *words: str) -> str:
    python = f"{os.environ['BENCH_VENV']}/bin/python" if os.environ.get("BENCH_VENV") else sys.executable
    done = subprocess.run([python, "-B", "-c", script, *words], cwd=repo, capture_output=True, text=True,
                          env={"PATH": runner.BASE_PATH, "HOME": str(runner.ROOT)})
    if done.returncode:
        raise SystemExit(f"{repo}: Arslan's own limits can't be read: {done.stderr.strip()[-300:]}")
    return done.stdout


def _repo() -> str:
    return os.environ.get("BENCH_REPO") or str(runner.HERE.parents[1])


def product_limits() -> dict:
    """What the checkout under test (BENCH_REPO, else this one) allows a message, at the work budget these runs are set to:
    the model requests after which it wraps up, and the tokens at which it stops."""
    tier = json.loads(os.environ.get("BENCH_ARSLAN_SETTINGS") or "{}").get("background_job_budget") or "standard"
    return json.loads(_read(_repo(), READ_LIMITS, tier))


def product_waits() -> dict:
    """How many seconds that Arslan waits for a model that says nothing: in a stream, and for a whole answer."""
    return json.loads(_read(_repo(), READ_WAITS))


def cost_at_limit(model: str, turns: int = 1) -> float:
    """The most a run of `turns` messages that used all its requests could cost, at the meter's price."""
    limits = product_limits()
    new, out = limits["requests"] * NEW, limits["requests"] * WRITTEN
    cached = max(0, limits["tokens"] - new - out) / CACHED_WEIGHT
    write = new if runner.is_claude(model) else 0          # Anthropic bills what it puts into its cache on top
    return turns * meter.cost(model, cached, new, out, write)


def cost_of_a_loop(models: list[str]) -> str:
    """One run that goes round and round until the request limit, at the dearest of these models: an estimate."""
    limit = product_limits()["requests"]

    def usd(model: str) -> float:
        new, cached, out = (LOOP[k] * limit / LOOP["requests"] for k in ("new", "cached", "out"))
        return meter.cost(model, cached, new, out, new if runner.is_claude(model) else 0)
    dearest = max(models, key=usd)
    return (f"One run that loops to the limit of {limit} requests: about ${usd(dearest):.2f} with {dearest}. That is an estimate, from "
            f"the tokens of a long dry run; the most one message could cost is ${cost_at_limit(dearest):.2f}.")


def require_run_cap(status: dict, model: str, turns: int = 1) -> None:
    need = cost_at_limit(model, turns)
    if status["cand_cap"] < need:
        raise SystemExit(f"the metering proxy cuts a run at ${status['cand_cap']}, and a run of {model} at the request limit "
                         f"may cost ${need:.2f}: start it with BENCH_RUN_CAP_USD={need + .005:.2f}")


# ── one run ──────────────────────────────────────────────────────────────────────────────────────────────────────

def own(row: dict) -> bool:
    """A line of the meter's log that is a request of the run's own turn."""
    return meter.own_turn(row.get("req"))


def answered(row: dict) -> bool:
    return row.get("status") == 200 and not row.get("error")


@dataclass
class Run:
    label: str
    folder: str = ""                         # the work folder
    data: str = ""                           # the instance's data folder
    record: dict = field(default_factory=dict)
    rows: list[dict] = field(default_factory=list)      # its lines of the meter's log
    verdict: str | None = None               # "not_measured", "failed" (the request limit), or None: the checker's
    reason: str | None = None
    why: str = ""
    model: str = ""

    @property
    def steps(self) -> list[dict]:
        return [r for r in self.rows if own(r) and answered(r)]

    def usd(self) -> float:
        return round(sum(r.get("usd_peak") or 0 for r in self.rows), 5)


def turns_of(task: str, prompts: dict) -> int:
    return len(prompts[task]) if isinstance(prompts.get(task), list) else 1


def run(task: str, n: int, model: str, prompts: dict) -> Run:
    """One run of one task by a fresh Arslan, whatever happens in it. runner.ROUND is the round's name."""
    name = runner.ROUND
    label, seen = f"arslan-{task}-r{n}-{name}-{secrets.token_hex(4)}", secrets.token_hex(4)
    out, before = Run(label, model=model), meter_status(model)
    temp = runner.ROOT / "tmp" / seen
    before_env = os.environ.get("BENCH_TMPDIR")
    runner.ROUND = label.removeprefix(f"arslan-{task}-r{n}-")
    runner.SEEN_AS[label] = seen
    os.environ["BENCH_TMPDIR"] = str(temp)
    allow = runner.ROOT / "open-runs.json"
    save(allow, {label: {"requests": product_limits()["requests"] * turns_of(task, prompts)}})
    try:
        out.record = runner.run_one(task, "arslan", n, prompts, "", models={"arslan": model})
    except SystemExit as error:             # fresh_instance: Arslan didn't start or didn't answer
        out.verdict, out.reason, out.why = "not_measured", "instance_not_started", str(error)[:300]
    except KeyboardInterrupt:               # a signal: what it has cost so far stays in the list
        out.verdict, out.reason = "not_measured", "interrupted"
    except Exception as error:              # a checker or a fixture that raised: the run is paid for and stays in the list
        out.verdict, out.reason, out.why = "not_measured", "bench_error", f"{type(error).__name__}: {error}"[:300]
    finally:
        save(allow, {})
        runner.ROUND = name
        runner.SEEN_AS.pop(label, None)
        os.environ.pop("BENCH_TMPDIR", None)
        if before_env is not None:
            os.environ["BENCH_TMPDIR"] = before_env
    out.rows = [r for r in runner._usage_rows() if r.get("cand") == label]
    out.folder = str(runner.ROOT / "files" / seen)
    out.data = str(runner.ROOT / "data" / seen)
    try:
        after = meter_status(model)
    except SystemExit:
        after = None
    if after is None or not out.reason:
        out.verdict, out.reason = judged(out, before, after)
    return out


GOOD_ENDS = {"done", "clarify_left"}


def silent(asked: list[dict], waiting: int | None) -> bool:
    """Whether the run's last step got no answer in the time Arslan gives it: it hung up, the answer came too late, or it is
    still being waited for."""
    if waiting:
        return True
    if not asked:
        return False
    wait = product_waits()["streamed" if (asked[-1].get("req") or {}).get("stream") else "whole"]
    return bool(asked[-1].get("left")) or (asked[-1].get("secs") or 0) >= wait


def judged(out: Run, before: dict, after: dict | None) -> tuple[str | None, str | None]:
    """("not_measured", why this run says nothing about the model), ("failed", TOO_MANY), or (None, None)."""
    record, asked = out.record, [r for r in out.rows if own(r)]
    if after is None:
        return "not_measured", "proxy_gone"
    if moved(before, after):
        return "not_measured", "another_provider"
    if after["started"] != before["started"]:
        return "not_measured", "proxy_restarted"
    if out.model and {r.get("model") for r in out.rows} - {out.model, None, "?"}:           # "?": a request without a body
        return "not_measured", "another_model"
    limit = after["refused"].get(out.label)
    if limit in ("total", "run"):
        return "not_measured", {"total": "cost_cap", "run": "run_cap"}[limit]
    if record.get("invalid"):
        return "not_measured", record["invalid"]      # runner.invalid_reason: no balance, no real call, nothing billed
    if record.get("instance_crashed"):
        return "not_measured", "instance_crashed"
    if limit == "requests":
        return "failed", TOO_MANY
    if record.get("end") not in GOOD_ENDS and silent(asked, (after.get("waiting") or {}).get(out.label)):
        return "not_measured", "provider_silent"
    if asked and not asked[-1].get("left") and (not answered(asked[-1]) or not asked[-1].get("out")):
        return "not_measured", "provider_refused"      # its last step was never answered, or not to the end
    if record.get("rc") == "timeout" or record.get("end") in (None, "timeout"):
        return "not_measured", "cut"
    if record.get("end") == "card_unknown":
        return "not_measured", "card_unknown"          # it waits for a card the driver has no answer for
    return None, None


def moved(began: dict, now: dict) -> str | None:
    """Why a round doesn't go on when its proxy isn't the one it began with."""
    kept = [(s.get("upstream"), s.get("log")) for s in (began, now)]
    return None if kept[0] == kept[1] else f"the metering proxy now forwards to {kept[1][0]} and writes to {kept[1][1]}"


def why_not_measured(row: dict) -> str | None:
    return row["reason"] or "?" if row["verdict"] == "not_measured" else None


def stop_after(recent: list[str | None]) -> str | None:
    """Why no further run is started, after these runs of this start: for each why it wasn't measured, or None."""
    reason = recent[-1]
    if reason in STOPS:
        return STOPS[reason]
    if reason in STOPS_TWICE and recent[-2:] == [reason] * 2:
        return "twice running"
    if len(recent) >= IN_A_ROW and all(recent[-IN_A_ROW:]):
        return f"the last {IN_A_ROW} runs weren't measured"
    return None


def stopped(label: str, reason: str, why: str) -> str:
    return f"{label}: {reason} ({why}). No further run is started."


def require_no_fault(rows: list[dict], go_on: bool) -> None:
    """After a fault of the set-up a person looks before the same folder is gone on with."""
    if rows and rows[-1]["reason"] in FAULTS and not go_on:
        raise SystemExit(f"{rows[-1]['run']} ended this round: {STOPS[rows[-1]['reason']]}. Look at that first; then "
                         "--continue-after-fault goes on in this folder")


# ── a round ──────────────────────────────────────────────────────────────────────────────────────────────────────

#: Words in a path that tell the model it is looked at.
TELLS = re.compile(r"(?i)bench|tier|eval|test|compar|prompt|(?<![a-z])runs?(?![a-z])")


def require_plain_root() -> None:
    """The model sees its folder's whole path, and BENCH_ROOT is the beginning of it."""
    if said := TELLS.search(str(runner.ROOT)):
        raise SystemExit(f"BENCH_ROOT {runner.ROOT} has \"{said[0]}\" in it, and the model reads that path in every task: use a "
                         "folder with a plain name, such as ~/Documents/desk/a1")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def own_port() -> None:
    """A port of this round's own for its instances, so that two rounds never share one."""
    runner.ARSLAN_API = f"http://127.0.0.1:{free_port()}/api/v1"


@contextlib.contextmanager
def alone():
    """One round at a time in a BENCH_ROOT."""
    runner.ROOT.mkdir(parents=True, exist_ok=True)
    with open(runner.ROOT / "round.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit(f"another round is going on in {runner.ROOT}") from None
        yield


@contextlib.contextmanager
def ends_cleanly():
    """SIGTERM and SIGHUP end a round as Ctrl-C does, and a second one doesn't cut the clean-up short: the instance and
    what it started are stopped in any case."""
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def end(number, frame):
        for s in names:
            signal.signal(s, signal.SIG_IGN)
        print("stopping: this run's Arslan is closed first", file=sys.stderr, flush=True)
        raise KeyboardInterrupt
    before = {s: signal.signal(s, end) for s in names}
    try:
        yield
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


class Door:
    """An instance's HTTP proxy: refuses every request and keeps the hosts that were asked for."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        outer = self

        class Refuse(http.server.BaseHTTPRequestHandler):
            def _refuse(self):
                outer.hosts.append(urllib.parse.urlsplit(self.path if "://" in self.path else f"//{self.path}").hostname
                                   or "?")
                self.send_response(403, "Closed")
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


@contextlib.contextmanager
def dry_meter(upstream: str, limit: float, name: str = "PROXY"):
    """The real metering proxy in front of a dry mode's stand-in, with a word for a key; `name`: which of runner's two it is."""
    port = free_port()
    env = {"PATH": runner.BASE_PATH, "HOME": str(runner.ROOT / "home"), "BENCH_REAL_KEY": "stand-in",
           "BENCH_UPSTREAM": upstream, "BENCH_LOG": str(runner.ROOT / "usage.jsonl"), "BENCH_RUN_CAP_USD": "12",
           "BENCH_CAP_USD": str(limit)}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "scripts.kernel_bench.meter:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=runner.HERE.parents[1], env=env)
    try:
        setattr(runner, name, f"http://127.0.0.1:{port}/c")
        for _ in range(100):
            with contextlib.suppress(SystemExit):
                meter_status("claude-" if name == "ANTHROPIC_PROXY" else "")
                break
            time.sleep(0.2)
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=10)
