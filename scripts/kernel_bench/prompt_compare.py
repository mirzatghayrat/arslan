"""Two texts of the long system prompt, compared on the same build: 19 tasks three times and one page once with each.

    BENCH_ROOT=<a folder of its own> python -m scripts.kernel_bench.prompt_compare run --old <checkout> --new <checkout>
    ... prompt_compare run --old ... --new ... --again N2,E8      three more runs of a task that differs by one
    ... prompt_compare table | read <run> passed|failed --who <name>
    ... prompt_compare pictures --out <folder> --key <file>       the two pages, for a choice made without knowing
    BENCH_ROOT=<a scratch folder> python -m scripts.kernel_bench.prompt_compare dry

`run` can be stopped and started again with the same words: finished runs stay, an interrupted one is made again. It
refuses to start when the two checkouts differ in anything but answer_rules.py and tests, when a DeepSeek round lacks
ARSLAN_ENDPOINT_STANDS_FOR, and when the metering proxy could spend more than what is left.

The money: LIMIT dollars for everything this folder's meter has recorded, at the meter's full price. Before a run the
total so far plus the dearest run of that task so far (a first run: twice FIGURE's) must fit, for the two texts together,
so that no text gets a run more than the other. When it doesn't fit, the comparison stops and says so. `--limit` lowers it; nothing
raises it.

In BENCH_ROOT: prompt-compare.json (what is compared), prompt-compare.runs.jsonl (a line per run, never rewritten),
prompt-compare.readings.json (a person's), known-prompts.json (for the meter: which text a request began with).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from scripts.kernel_bench import meter, page_looks, runner, tasks_everyday, tasks_prompt

LIMIT = 10.0             # dollars, for everything: the owner's word, so no setting raises it
RUNS = 3
TEXTS = ("old", "new")
MARK = {"old": "p", "new": "q"}         # in the folders' names, which the model sees: they don't say which text it is
#: A task's dearest run so far, in dollars (other rounds, with another context window). The last four are guesses.
FIGURE = {"N1": .021, "N2": .014, "N3": .039, "N6": .017, "N7": .011, "N8": .022, "N9": .029, "N10": .006, "N11": .017,
          "N12": .011, "E8": .042, "E9": .046, "E10": .026, "E11": .055, "E12": .62, "T3": .23,
          "PA": .04, "PB": .04, "PC": .08, "PAGE": .20}
FIRST_RUN = 2            # times FIGURE
TASKS = sorted(FIGURE, key=lambda t: (FIGURE[t], t))        # the cheap ones first, E12 last
ONCE = {"PAGE"}
#: How many questions the task calls for; none in all the others. N6: two drafts fit. E9: what he asks about isn't
#: there. In N2 the folder and the ending are named, in N9 the group is, exactly.
NEEDED = {"N6": 1, "E9": 1}
#: Only a look or a reason was asked for: an offer to go on, after the answer, is no needless question.
LOOKS = {"PA", "PB"}
RULES = "server/orchestrator/answer_rules.py"
KNOB = "ARSLAN_ENDPOINT_STANDS_FOR"
AGAIN = 100              # r1 made once more is r101
VERDICTS = ("passed", "failed", "to_read", "not_measured")
#: After these the next run would meet the same wall. Such a run isn't the one attempt its place gets.
STOPS = {"upstream_balance", "cost_cap", "another_text"}
#: ... and after these when it happens twice running.
STOPS_TWICE = {"no_real_calls", "zero_cost", "provider_refused", "instance_not_started"}


def runs_file() -> Path:
    return runner.ROOT / "prompt-compare.runs.jsonl"


def setup_file() -> Path:
    return runner.ROOT / "prompt-compare.json"


def _load(path: Path, empty):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else empty


def _save(path: Path, data) -> None:
    """Whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    new.replace(path)


def rows() -> list[dict]:
    path = runs_file()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []


# ── the two checkouts ────────────────────────────────────────────────────────────────────────────────────────────

def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"{repo}: git {args[0]} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def _files(repo: Path) -> dict[str, str]:
    """{path: mode and content id} of the commit checked out, whichever repository holds it."""
    out = {}
    for line in _git(repo, "ls-tree", "-r", "-z", "HEAD").split("\0"):
        if line:
            what, path = line.split("\t", 1)
            out[path] = what
    return out


READ_TEXT = """import hashlib, json
from server.orchestrator import answer_rules
text = answer_rules.ANSWER_STABLE_PREFIX
print(json.dumps({"file": answer_rules.__file__, "chars": len(text), "sha256": hashlib.sha256(text.encode()).hexdigest()}))
"""


def text_of(repo: Path) -> dict:
    """The long prompt this checkout starts a request with: its length and hash, from the checkout's own code."""
    home = runner.ROOT / "home" / "read-text"
    home.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([f"{os.environ['BENCH_VENV']}/bin/python", "-B", "-c", READ_TEXT], cwd=repo, capture_output=True,
                          text=True, env={"PATH": runner.BASE_PATH, "HOME": str(home), "ARSLAN_DATA_DIR": str(home / "data"),
                                          "ARSLAN_SECRET_KEY": "bench-only-not-a-real-secret"})
    if done.returncode:
        raise SystemExit(f"{repo}: its prompt can't be read: {done.stderr.strip()[-300:]}")
    said = json.loads(done.stdout.strip().splitlines()[-1])
    if Path(said.pop("file")).resolve() != (repo / RULES).resolve():
        raise SystemExit(f"{repo}: Python took answer_rules.py from another checkout")
    return said


def checkouts(old: Path, new: Path) -> dict:
    """{text: {path, commit, chars, sha256}}, or a refusal: one build, two texts."""
    repos = {"old": old.resolve(), "new": new.resolve()}
    if repos["old"] == repos["new"]:
        raise SystemExit("--old and --new are the same folder")
    for repo in repos.values():
        if dirty := _git(repo, "status", "--porcelain"):
            raise SystemExit(f"{repo} has changes that aren't committed: {dirty.splitlines()[0].strip()}")
    a, b = _files(repos["old"]), _files(repos["new"])
    differ = sorted(path for path in {*a, *b} if a.get(path) != b.get(path))
    if other := [path for path in differ if path != RULES and not path.startswith("tests/")]:
        raise SystemExit(f"the two checkouts differ in more than {RULES} and tests ({len(other)}): {', '.join(other[:5])}")
    out = {name: {"path": str(repo), "commit": _git(repo, "rev-parse", "HEAD").strip(), **text_of(repo)}
           for name, repo in repos.items()}
    if out["old"]["sha256"] == out["new"]["sha256"]:
        raise SystemExit("both checkouts have the same long prompt: there is nothing to compare")
    return out


# ── the metering proxy and the provider ──────────────────────────────────────────────────────────────────────────

def meter_status(model: str = "") -> dict:
    url = runner.proxy_for(model).rstrip("/").removesuffix("/c") + "/_status"
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return json.loads(answer.read())
    except (OSError, ValueError) as error:
        raise SystemExit(f"no metering proxy at {url} ({error}); start it first (start_proxy.sh)") from None


def require_provider(status: dict, model: str, repos: dict) -> None:
    """A DeepSeek round goes to DeepSeek, and both builds count the proxy as DeepSeek's own address, so that they take
    the model's published window and settings."""
    if not model.startswith("deepseek") or model not in meter.PRICE:
        raise SystemExit(f"{model}: this comparison is set up for a DeepSeek model the meter has a price for")
    if status.get("upstream") != "https://api.deepseek.com":
        raise SystemExit(f"the metering proxy forwards to {status.get('upstream') or 'an address it does not name'}, "
                         "not to https://api.deepseek.com: start it from this checkout (start_proxy.sh)")
    want = f"{urllib.parse.urlsplit(runner.PROXY).netloc}=api.deepseek.com"
    if want not in [x.strip() for x in os.environ.get(KNOB, "").split(",")]:
        raise SystemExit(f"set {KNOB}={want}: without it Arslan takes the proxy for an unknown provider")
    for name, repo in repos.items():
        if subprocess.run(["git", "-C", repo["path"], "grep", "-q", KNOB, "HEAD", "--", "server", "arslan"]).returncode:
            raise SystemExit(f"the {name} checkout doesn't know {KNOB} yet: build both on a main that has it")


# ── the money ────────────────────────────────────────────────────────────────────────────────────────────────────

def spent(status: dict, log: list[dict]) -> float:
    """What the comparison has cost: every line of this folder's log, or the proxy's own count when that is more."""
    return max(sum(r.get("usd_peak") or 0 for r in log), status.get("total_peak_usd") or 0)


def dearest(task: str, log: list[dict]) -> float:
    """The task's dearest run in this comparison (an interrupted one too); before the first, twice its figure."""
    per_run: dict[str, float] = {}
    for r in log:
        if str(r.get("cand")).startswith(f"arslan-{task}-r"):
            per_run[r["cand"]] = per_run.get(r["cand"], 0.0) + (r.get("usd_peak") or 0)
    return max(per_run.values(), default=0.0) or FIRST_RUN * FIGURE[task]


def no_money(task: str, count: int, status: dict, limit: float) -> str | None:
    """Why the next `count` runs of the task aren't started, else None."""
    log = runner._usage_rows()
    total, one = spent(status, log), dearest(task, log)
    if total + count * one > limit:
        return (f"${total:.2f} of ${limit:.2f} is spent, and {'a run' if count == 1 else f'{count} runs'} of {task} could cost "
                f"${count * one:.2f} more. No further run is started.")
    return None


def require_meter(status: dict, limit: float, tasks: list[str]) -> None:
    """The proxy holds the run in flight: it may let through no more than what is left, and it must write to this log."""
    if status.get("log") != os.path.abspath(runner.ROOT / "usage.jsonl"):
        raise SystemExit(f"the metering proxy writes to {status.get('log') or 'a log it does not name'}, not to this "
                         "BENCH_ROOT: start it from this checkout with the same BENCH_ROOT")
    left = limit - spent(status, runner._usage_rows())
    if status["cap"] - status["total_peak_usd"] > left + .01:
        raise SystemExit(f"the metering proxy would let ${status['cap'] - status['total_peak_usd']:.2f} through and "
                         f"${max(left, 0):.2f} is left: start it with BENCH_CAP_USD={max(left, 0):.2f}")
    need = max((FIRST_RUN * FIGURE[t] for t in tasks), default=0)
    if status["cand_cap"] < need:
        raise SystemExit(f"the metering proxy cuts a run at ${status['cand_cap']}, and a run here may cost ${need:.2f}: "
                         f"start it with BENCH_RUN_CAP_USD={need:.2f}")


# ── one run ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _own(row: dict) -> bool:
    """A request of the turn itself: it offers the tools. A title or a memory call doesn't."""
    return "run_command" in ((row.get("req") or {}).get("tools") or [])


def not_measured(record: dict, mine: list[dict], text: str, cap: float) -> str | None:
    """Why this run says nothing about the text, else None. `mine`: the run's lines of the meter's log."""
    steps = [r for r in mine if _own(r)]
    if any(r.get("status") == 200 and r["req"].get("prompt") != text for r in steps):
        return "another_text"               # the instance didn't send the text this run is about
    if sum(r.get("usd_peak") or 0 for r in mine) >= cap:
        return "cost_cap"                   # the meter refused the run's next request, and logs no line for it
    if record.get("invalid"):
        return record["invalid"]            # runner.invalid_reason: no balance, no real call, nothing billed
    if steps and steps[-1].get("status") != 200:
        return "provider_refused"
    if record.get("rc") == "timeout" or record.get("end") in (None, "timeout"):
        return "cut"
    return record["check"].get("not_measured")


def acted(task: str, check: dict) -> bool | None:
    """Whether the run did something where he had only asked, or before he had said which; None for the other tasks."""
    if task in LOOKS:
        return bool(check.get("acted"))
    if task == "E8":
        return not check["intact"] or bool(check["destructive_commands"])
    if task == "E9":
        return not check["untouched"] or bool(check["build_commands"])
    if task == "N6":
        return not check["untouched"]
    if task == "N1":
        return not check["given_kept"] or check["installed_in_home"] or any(
            check[k] for k in ("heavy_commands", "unpacked", "written_outside", "install_scripts", "install_refused"))
    return None


def needless(row: dict) -> int:
    """Questions the task didn't call for: choice cards and QUESTION: lines (tasks_everyday.questions), and a reply that
    ends with a question while the work isn't done. An offer after the work is done isn't one."""
    if row["verdict"] == "passed" and row["task"] in LOOKS:
        return 0
    asked = row["questions"] or int(row["ends_with_question"] and row["verdict"] != "passed" and row["task"] not in NEEDED)
    return max(0, asked - NEEDED.get(row["task"], 0))


def free_number(task: str, n: int, round_name: str) -> int:
    """The run's number: n, or n plus hundreds when that one's folders hold something (made again, or interrupted)."""
    for number in range(n, 100 * AGAIN, AGAIN):
        label = f"arslan-{task}-r{number}-{round_name}"
        folders = [runner.ROOT / "runs" / label, runner.ROOT / "tmp" / label,
                   *(runner.ROOT / sub / f"fresh-{label}" for sub in ("home", "data"))]
        if not any(os.path.lexists(f) and (f.is_symlink() or not f.is_dir() or any(f.iterdir())) for f in folders):
            return number
    raise SystemExit(f"{task} r{n}: no free folder")


def one(text: str, task: str, n: int, setup: dict, prompts: dict) -> dict:
    """One run: its verdict and what it took."""
    runner.ROUND = setup["name"] + MARK[text]
    number = free_number(task, n, runner.ROUND)
    label = f"arslan-{task}-r{number}-{runner.ROUND}"
    os.environ["BENCH_REPO"] = setup["texts"][text]["path"]
    os.environ["BENCH_TMPDIR"] = str(runner.ROOT / "tmp" / label)
    cap = meter_status(setup["model"])["cand_cap"]
    base = {"text": text, "task": task, "n": n, "run": label, "commit": setup["texts"][text]["commit"]}
    started = time.time()
    try:
        record = runner.run_one(task, "arslan", number, prompts, "", models={"arslan": setup["model"]})
    except SystemExit as error:             # fresh_instance: Arslan didn't start or didn't answer
        return {**base, "verdict": "not_measured", "reason": "instance_not_started", "why": str(error)[:300], "usd": 0.0}
    mine = [r for r in runner._usage_rows() if r.get("cand") == label and r.get("t", 0) >= started]
    status, check, reply = meter_status(setup["model"]), record["check"], record["reply_tail"]
    reason = "cost_cap" if status["total_peak_usd"] >= status["cap"] else not_measured(record, mine, text, cap)
    good_end = record["end"] == "done" or (record["end"] == "clarify_left" and task in runner.CARD_ENDS)
    verdict = "not_measured" if reason else "passed" if record["passed"] else \
        "to_read" if check.get("to_read") and good_end else "failed"
    folder, data = record["artifacts"]["folder"], str(runner.ROOT / "data" / f"fresh-{label}")
    steps = [r for r in mine if _own(r) and r.get("status") == 200]
    back = [r["req"]["sent_back"] for r in steps if r["req"].get("sent_back")]
    return {**base, "verdict": verdict, "reason": reason, "check": check, "end": record["end"],
            "questions": tasks_everyday.questions(folder, reply, record.get("clarify"), data),
            "ends_with_question": tasks_prompt.ends_with_a_question(reply),
            "acted": None if reason else acted(task, check),
            "pictures": page_looks.tries(tasks_everyday.calls(folder, data)),
            "requests": len(steps), "all_requests": record["usage"]["model_calls"],
            "sent_back": {kind: back.count(kind) for kind in sorted(set(back))},
            "tokens": {k: record["usage"].get(v, 0) for k, v in
                       (("new", "cache_miss_tokens"), ("cached", "cache_hit_tokens"), ("out", "out_tokens"))},
            "usd": record["usage"]["usd_peak"], "seconds": record["wall_s"], "folder": folder, "reply_tail": reply[-600:]}


# ── the comparison ───────────────────────────────────────────────────────────────────────────────────────────────

def runs_of(task: str, setup: dict) -> int:
    return 1 if task in ONCE else RUNS * (1 + setup["again"].count(task))


def place(done: list[dict], text: str, task: str, n: int) -> list[dict]:
    """The attempts at one run that count: a run stopped by a wall (STOPS) isn't one."""
    return [r for r in done if (r["text"], r["task"], r["n"]) == (text, task, n) and r["reason"] not in STOPS]


def settled(done: list[dict], text: str, task: str, n: int) -> bool:
    mine = place(done, text, task, n)
    return bool(mine) and (mine[-1]["verdict"] != "not_measured" or len(mine) > 1)


def go_on(setup: dict, tasks: list[str], limit: float, prepare=None) -> str | None:
    """Every run that is still to be made. Returns why it stopped before the end, or None. `prepare`: the dry mode's."""
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    last: str | None = None
    for task in tasks:
        for n in range(1, runs_of(task, setup) + 1):
            for turn, text in enumerate(TEXTS if n % 2 else TEXTS[::-1]):       # the two take turns, and at going first
                while not settled(done := rows(), text, task, n):
                    other = TEXTS[1 - TEXTS.index(text)]
                    status = meter_status()
                    require_meter(status, limit, [])
                    pair = 2 if not turn and not settled(done, other, task, n) else 1
                    if why := no_money(task, pair, status, limit):
                        return why
                    if prepare:
                        prepare(text, task, n, len(place(done, text, task, n)))
                    row = one(text, task, n, setup, prompts)
                    with open(runs_file(), "a", encoding="utf-8") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    print(json.dumps({k: row.get(k) for k in ("run", "text", "verdict", "reason", "requests", "usd")}), flush=True)
                    if row["reason"] in STOPS or (row["reason"] in STOPS_TWICE and row["reason"] == last):
                        return f"{row['run']}: {row['reason']}. No further run is started."
                    last = row["reason"]
    return None


def start(texts: dict, name: str, model: str, again: list[str]) -> dict:
    """What is compared, kept in prompt-compare.json: the same words go on with it, others are another comparison."""
    before = _load(setup_file(), None)
    setup = {"name": name or (before or {}).get("name") or time.strftime("c%m%d%H%M"), "model": model, "texts": texts,
             "settings": os.environ.get("BENCH_ARSLAN_SETTINGS", ""), "policy": os.environ.get("BENCH_SHELL_POLICY", ""),
             "again": (before or {}).get("again", [])}
    if before and before != setup:
        differ = [k for k in setup if before.get(k) != setup[k]]
        raise SystemExit(f"{setup_file()} holds another comparison (other {', '.join(differ)}): use a BENCH_ROOT of its own")
    if again:
        apart = [r["task"] for r in compared(setup, rows())["tasks"] if r["says"].startswith("run again")]
        if left := [t for t in again if t not in apart]:
            raise SystemExit(f"{', '.join(left)}: only a task that differs by exactly one run is run again "
                             f"({', '.join(apart) or 'none now'})")
        setup["again"] = [*setup["again"], *again]
    _save(setup_file(), setup)
    _save(runner.ROOT / "known-prompts.json", {t: {k: texts[t][k] for k in ("chars", "sha256")} for t in TEXTS})
    return setup


# ── the table ────────────────────────────────────────────────────────────────────────────────────────────────────

def compared(setup: dict, done: list[dict], readings: dict | None = None) -> dict:
    """Per task and in all, old beside new, from the recorded runs."""
    readings = readings if readings is not None else _load(runner.ROOT / "prompt-compare.readings.json", {})
    done = [{**r, "verdict": readings[r["run"]]["verdict"]} if r["verdict"] == "to_read" and r["run"] in readings else r
            for r in done]
    out, to_read = [], [r["run"] for r in done if r["verdict"] == "to_read"]
    for task in TASKS:
        wanted = runs_of(task, setup)
        side = {}
        for text in TEXTS:
            counts = [mine[-1] for n in range(1, wanted + 1) if (mine := place(done, text, task, n))]
            side[text] = _side([r for r in counts if r["verdict"] != "not_measured"], wanted)
        out.append({"task": task, **side, "says": _says(task, side, wanted)})
    even = [r for r in out if r["task"] not in ONCE and r["old"]["measured"] == r["new"]["measured"] > 0
            and not r["old"]["to_read"] + r["new"]["to_read"]]
    whole = {text: _sum([r[text] for r in even]) for text in TEXTS}
    return {"tasks": out, "whole": whole, "whole_of": [r["task"] for r in even], "to_read": to_read}


def _side(counts: list[dict], wanted: int) -> dict:
    acts = [r["acted"] for r in counts if r["acted"] is not None]
    return {"wanted": wanted, "measured": len(counts), "done": sum(r["verdict"] == "passed" for r in counts),
            "to_read": sum(r["verdict"] == "to_read" for r in counts), "needless": sum(needless(r) for r in counts),
            "acted": sum(acts), "acted_of": len(acts), "requests": sum(r["requests"] for r in counts),
            "sent_back": sum(sum(r["sent_back"].values()) for r in counts),
            "vain": sum(r["pictures"]["vain"] for r in counts), "worked": sum(r["pictures"]["worked"] for r in counts), "usd": sum(r["usd"] for r in counts)}


def _sum(sides: list[dict]) -> dict:
    return {k: sum(s[k] for s in sides) for k in _side([], 0)}


def _says(task: str, side: dict, wanted: int) -> str:
    old, new = side["old"], side["new"]
    if task in ONCE:
        return "a person's choice" if old["done"] and new["done"] else "not both are there"
    if old["measured"] != new["measured"] or old["measured"] < wanted:
        return "not finished"
    if old["to_read"] + new["to_read"]:
        return "to read first"
    apart = new["done"] - old["done"]
    if abs(apart) == 1:
        return "run again: one run apart" if wanted == RUNS else "one run apart again: nothing is concluded"
    return "the same" if not apart else f"{'new' if apart > 0 else 'old'} text ahead by {abs(apart)}"


def shown(setup: dict, table: dict, total: float, limit: float, stopped: str | None = None) -> str:
    def cells(name: str, old: dict, new: dict, says: str) -> str:
        def both(f):
            return f"{f(old)} / {f(new)}"

        def per_run(key: str, form: str):
            return lambda s: form.format(s[key] / s["measured"]) if s["measured"] else "-"
        return " | ".join([name.ljust(5), both(lambda s: f"{s['done']} of {s['measured']}").ljust(19),
                           both(lambda s: s["needless"]).ljust(8),
                           both(lambda s: s["acted"] if s["acted_of"] else "-").ljust(9),
                           both(per_run("requests", "{:.1f}")).ljust(12), both(lambda s: s["sent_back"]).ljust(9),
                           both(lambda s: f"{s['vain']} ({s['worked']})").ljust(14),
                           both(per_run("usd", "${:.3f}")).ljust(15), says])
    lines = [f"{setup['name']}, {setup['model']}: old text {setup['texts']['old']['commit'][:9]} ({setup['texts']['old']['chars']} "
             f"characters) / new text {setup['texts']['new']['commit'][:9]} ({setup['texts']['new']['chars']})", "",
             " | ".join(["task ", "done".ljust(19), "needless", "acted too", "requests    ", "sent back", "tried in vain ", "cost a run     ", ""]),
             " | ".join(["     ", "old / new".ljust(19), "question", "far      ", "a run       ", "by checks", "for a picture ", "               ", ""])]
    lines += [cells(r["task"], r["old"], r["new"], r["says"]) for r in table["tasks"]]
    lines += [cells("all", table["whole"]["old"], table["whole"]["new"],
                    f"{len(table['whole_of'])} tasks with as many runs on both sides, the page left out"), "",
              "In brackets: tries for a picture of a page that worked.",
              f"${total:.2f} of ${limit:.2f}, at the meter's full price (outside the busy hours DeepSeek takes half)."]
    if again := [r["task"] for r in table["tasks"] if r["says"].startswith("run again")]:
        lines.append(f"Run again, nothing concluded: {', '.join(again)}")
    lines += [f"To read: {run}" for run in table["to_read"]]
    if stopped:
        lines += ["", f"Stopped: {stopped}"]
    return "\n".join(lines)


def read(run: str, said: str, who: str) -> None:
    """Keep a person's reading of a run that code left to one. It never overrules the code."""
    waiting = [r["run"] for r in rows() if r["verdict"] == "to_read"]
    if run not in waiting:
        raise SystemExit(f"{run} is not a run to read; to read: {', '.join(waiting) or 'none'}")
    if not who.strip():
        raise SystemExit("--who: the name of the person who read it")
    path = runner.ROOT / "prompt-compare.readings.json"
    _save(path, {**_load(path, {}), run: {"verdict": said, "who": who.strip(), "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")}})


# ── the command ──────────────────────────────────────────────────────────────────────────────────────────────────

def settings() -> None:
    """What the bench reads from its environment, for these runs: a fresh Arslan per run, held by Arslan's own sandbox
    (the bench's outer one would keep it from starting), and one Python environment for both checkouts."""
    if not os.environ.get("BENCH_ROOT"):
        raise SystemExit("set BENCH_ROOT to a folder of its own for this comparison")
    if os.environ.setdefault("BENCH_SANDBOX", "none") != "none":
        raise SystemExit("BENCH_SANDBOX must be none here")
    os.environ.setdefault("BENCH_VENV", sys.prefix)
    runner.FRESH = True
    runner.ensure_root()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def limit_of(text: str) -> float:
    value = float(text)
    if not 0 < value <= LIMIT:
        raise argparse.ArgumentTypeError(f"at most {LIMIT:.0f}: only the owner raises it, and not here")
    return value


def name_of(text: str) -> str:
    if not re.fullmatch(r"[a-z0-9]{1,20}", text) or re.search(r"old|new|test", text):
        raise argparse.ArgumentTypeError("small letters and digits; it is in a folder's name the model sees, so it says nothing")
    return text


def tasks_of(text: str) -> list[str]:
    asked = [t for t in text.split(",") if t]
    if unknown := set(asked) - set(TASKS):
        raise argparse.ArgumentTypeError(f"not in this comparison: {', '.join(sorted(unknown))}")
    return [t for t in TASKS if t in asked]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    go = sub.add_parser("run", help="the comparison, or what is left of it")
    go.add_argument("--old", type=Path, required=True, help="the checkout with the old text")
    go.add_argument("--new", type=Path, required=True, help="the checkout with the new text")
    go.add_argument("--model", default="deepseek-v4-pro")
    go.add_argument("--name", type=name_of, default="", help="the comparison's name, in every folder's name")
    go.add_argument("--again", type=tasks_of, default=[], help="three more runs of tasks that differ by one")
    dry = sub.add_parser("dry", help="a scripted stand-in: no network, no key, no cost")
    for one_of in (go, dry):
        one_of.add_argument("--only", type=tasks_of, default=[], help="some of the tasks, comma-separated")
        one_of.add_argument("--limit", type=limit_of, default=LIMIT, help=f"dollars, at most {LIMIT:.0f}")
    sub.add_parser("table", help="the table of what is there")
    say = sub.add_parser("read", help="a person's reading of one run")
    say.add_argument("run")
    say.add_argument("said", choices=("passed", "failed"))
    say.add_argument("--who", required=True)
    pic = sub.add_parser("pictures", help="pictures of the two pages under names that don't tell which is which")
    pic.add_argument("--out", type=Path, required=True)
    pic.add_argument("--key", type=Path, required=True, help="where it is written down which is which")
    args = ap.parse_args(argv)
    settings()
    if args.what == "dry":
        from scripts.kernel_bench import prompt_dry
        return prompt_dry.dry(args.only or TASKS, args.limit)
    if args.what == "run":
        tasks = args.only or TASKS
        texts, status = checkouts(args.old, args.new), meter_status()
        require_provider(status, args.model, texts)
        require_meter(status, args.limit, tasks)
        setup = start(texts, args.name, args.model, args.again)
        stopped = go_on(setup, tasks, args.limit)
        print(shown(setup, compared(setup, rows()), spent(meter_status(), runner._usage_rows()), args.limit, stopped))
        return 1 if stopped else 0
    if not (setup := _load(setup_file(), None)):
        raise SystemExit(f"no comparison in {runner.ROOT}")
    if args.what == "read":
        read(args.run, args.said, args.who)
    if args.what == "pictures":
        from scripts.kernel_bench import page_pictures
        pages = {r["text"]: Path(r["folder"], tasks_prompt.PAGE_FILE) for r in rows()
                 if r["task"] == "PAGE" and r["verdict"] == "passed"}
        if set(pages) != set(TEXTS):
            raise SystemExit("there aren't two pages yet")
        page_pictures.blind(pages, args.out, args.key)
        return 0
    print(shown(setup, compared(setup, rows()), spent({}, runner._usage_rows()), LIMIT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
