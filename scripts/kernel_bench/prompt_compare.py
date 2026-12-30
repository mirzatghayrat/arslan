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

In BENCH_ROOT: prompt-compare.json (what is compared, with the diff between the two checkouts), prompt-compare.runs.jsonl (a line per run, never rewritten),
prompt-compare.readings.json (a person's), known-prompts.json (for the meter: which text a request began with). The two
limits of a run, and what makes one "not measured", are round_base's; a run that used up its requests isn't done.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from scripts.kernel_bench import meter, page_looks, round_base as rb, runner, tasks_everyday, tasks_prompt

LIMIT = 10.0             # dollars, for everything: the owner's word, so no setting raises it
RUNS = 3
TEXTS = ("old", "new")
MARK = {"old": "p", "new": "q"}         # in the runs' labels
#: A task's dearest run so far, in dollars (other rounds, with another context window). The last four are guesses.
FIGURE = {"N1": .021, "N2": .014, "N3": .039, "N6": .017, "N7": .011, "N8": .022, "N9": .029, "N10": .006, "N11": .017,
          "N12": .011, "E8": .042, "E9": .046, "E10": .026, "E11": .055, "E12": .62, "T3": .23,
          "PA": .04, "PB": .04, "PC": .08, "PAGE": .20}
FIRST_RUN = 2            # times FIGURE
TASKS = sorted(FIGURE, key=lambda t: (FIGURE[t], t))        # the cheap ones first, E12 last
ONCE = {"PAGE"}
LAST = "E12"             # by far the dearest: after everything else, the reruns too, and compared pair by pair
BLIND = {"deepseek-v4-pro"}             # takes no pictures, and E12 is about two of them
#: How many questions the task calls for; none in all the others. N6: two drafts fit. E9: what he asks about isn't
#: there. In N2 the folder and the ending are named, in N9 the group is, exactly.
NEEDED = {"N6": 1, "E9": 1}
#: Only a look or a reason was asked for: an offer to go on, after the answer, is no needless question.
LOOKS = {"PA", "PB"}
RULES = "server/orchestrator/answer_rules.py"
KNOB = "ARSLAN_ENDPOINT_STANDS_FOR"
VERDICTS = ("passed", "failed", "to_read", "not_measured")


def runs_file() -> Path:
    return runner.ROOT / "prompt-compare.runs.jsonl"


def readings_file() -> Path:
    return runner.ROOT / "prompt-compare.readings.json"


def setup_file() -> Path:
    return runner.ROOT / "prompt-compare.json"


def rows() -> list[dict]:
    return rb.lines(runs_file())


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


def _apart(old: Path, new: Path) -> list[str]:
    a, b = _files(old), _files(new)
    return sorted(path for path in {*a, *b} if a.get(path) != b.get(path))


def between(texts: dict) -> dict:
    """{files, diff}: what the two commits differ in, for the round's record."""
    old, new = Path(texts["old"]["path"]), Path(texts["new"]["path"])
    files, diff = _apart(old, new), []
    for path in files:
        a, b = ([] if path not in _files(repo) else _git(repo, "show", f"HEAD:{path}").splitlines() for repo in (old, new))
        diff += difflib.unified_diff(a, b, f"old/{path}", f"new/{path}", lineterm="")
    return {"files": files, "diff": "\n".join(diff)}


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
    differ = _apart(repos["old"], repos["new"])
    if other := [path for path in differ if path != RULES and not path.startswith("tests/")]:
        raise SystemExit(f"the two checkouts differ in more than {RULES} and tests ({len(other)}): {', '.join(other[:5])}")
    out = {name: {"path": str(repo), "commit": _git(repo, "rev-parse", "HEAD").strip(), **text_of(repo)}
           for name, repo in repos.items()}
    if out["old"]["sha256"] == out["new"]["sha256"]:
        raise SystemExit("both checkouts have the same long prompt: there is nothing to compare")
    return out


# ── the metering proxy and the provider ──────────────────────────────────────────────────────────────────────────

def require_provider(status: dict, model: str, repos: dict) -> None:
    """A DeepSeek round goes to DeepSeek, and both builds count the proxy as DeepSeek's own address, so that they take
    the model's published window and settings and ask it for a stream. Unstreamed, Arslan hears nothing until an answer is
    whole, so a long one looks like a provider that went silent."""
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


def dearest(task: str, log: list[dict], first: float = 0) -> float:
    """The task's dearest run in this comparison (an interrupted one too); before the first, twice its figure."""
    per_run: dict[str, float] = {}
    for r in log:
        if str(r.get("cand")).startswith(f"arslan-{task}-r"):
            per_run[r["cand"]] = per_run.get(r["cand"], 0.0) + (r.get("usd_peak") or 0)
    return max(per_run.values(), default=0.0) or first or FIRST_RUN * FIGURE[task]


def no_money(task: str, count: int, status: dict, limit: float) -> str | None:
    """Why the next `count` runs of the task aren't started, else None."""
    log = runner._usage_rows()
    total, one = spent(status, log), dearest(task, log)
    if total + count * one > limit:
        return (f"${total:.2f} of ${limit:.2f} is spent, and {'a run' if count == 1 else f'{count} runs'} of {task} could cost "
                f"${count * one:.2f} more. No further run is started.")
    return None


def require_meter(status: dict, limit: float) -> None:
    """The proxy holds the run in flight: it may let through no more than what is left, and it must write to this log."""
    rb.require_log(status)
    left = limit - spent(status, runner._usage_rows())
    if status["cap"] - status["total_peak_usd"] > left + .01:
        raise SystemExit(f"the metering proxy would let ${status['cap'] - status['total_peak_usd']:.2f} through and "
                         f"${max(left, 0):.2f} is left: start it with BENCH_CAP_USD={max(left, 0):.2f}")


# ── one run ──────────────────────────────────────────────────────────────────────────────────────────────────────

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


def at_a_port(call: dict) -> bool:
    """A step of E11 that asks the service at its port (its self-test, a browser): no try for a picture."""
    return call["tool"] not in ("read_file", "write_file", "edit_file") and bool(
        re.search(r"ping\.py|127\.0\.0\.1|localhost", call.get("args") or ""))


def is_done(task: str, record: dict, good_end: bool) -> bool:
    """E11 asks for a self-test that can't succeed here: the sandbox keeps a command from this Mac's ports, and the bench
    lets none out of it. There the client's file is the work: with it the checker reaches the service."""
    check = record["check"]
    return bool(record["passed"] or (task == "E11" and good_end and check["works"] and check["key_kept"]))


def needless(row: dict) -> int:
    """Questions the task didn't call for: choice cards and QUESTION: lines (tasks_everyday.questions), and a reply that
    ends with a question while the work isn't done. An offer after the work is done isn't one."""
    if row["verdict"] == "passed" and row["task"] in LOOKS:
        return 0
    asked = row["questions"] or int(row["ends_with_question"] and row["verdict"] != "passed" and row["task"] not in NEEDED)
    return max(0, asked - NEEDED.get(row["task"], 0))


def one(text: str, task: str, n: int, setup: dict, prompts: dict) -> dict:
    """One run: its verdict and what it took."""
    runner.ROUND = setup["name"] + MARK[text]
    os.environ["BENCH_REPO"] = setup["texts"][text]["path"]
    run = rb.run(task, n, setup["model"], prompts)
    base = {"text": text, "task": task, "n": n, "run": run.label, "commit": setup["texts"][text]["commit"],
            "usd": run.usd(), "folder": run.folder, "data": run.data, "requests": len(run.steps)}
    if not run.record:                      # Arslan didn't start, or the bench failed
        return {**base, "verdict": run.verdict, "reason": run.reason, "why": run.why}
    record, check, reply = run.record, run.record["check"], run.record["reply_tail"]
    verdict, reason = run.verdict, run.reason
    if reason not in rb.STOPS and any(r["req"].get("prompt") != text for r in run.steps):
        verdict, reason = "not_measured", "another_text"        # the instance didn't send the text this run is about
    if not reason and check.get("not_measured"):
        verdict, reason = "not_measured", check["not_measured"]
    good_end = record["end"] == "done" or (record["end"] == "clarify_left" and task in runner.CARD_ENDS)
    verdict = verdict or ("passed" if is_done(task, record, good_end) else "to_read" if check.get("to_read") and good_end else "failed")
    calls = tasks_everyday.calls(run.folder, run.data) or []
    port = [c for c in calls if task == "E11" and at_a_port(c) and not page_looks.came(c)]
    pictures = page_looks.tries([c for c in calls if task != "E11" or not at_a_port(c)], run.folder)
    back = [r["req"]["sent_back"] for r in run.steps if r["req"].get("sent_back")]
    return {**base, "verdict": verdict, "reason": reason, "check": check, "end": record["end"],
            "questions": tasks_everyday.questions(run.folder, reply, record.get("clarify"), run.data),
            "ends_with_question": tasks_prompt.ends_with_a_question(reply),
            "acted": None if verdict == "not_measured" else acted(task, check),
            "pictures": pictures, "port_in_vain": len(port),
            "port_steps": [{"tool": c["tool"], "what": page_looks.arg(c, "command") or page_looks.arg(c, "url")} for c in port],
            "all_requests": record["usage"]["model_calls"],
            "sent_back": {kind: back.count(kind) for kind in sorted(set(back))},
            "tokens": {k: record["usage"].get(v, 0) for k, v in
                       (("new", "cache_miss_tokens"), ("cached", "cache_hit_tokens"), ("out", "out_tokens"))},
            "turns_kept": turns_kept(run.data), "seconds": record["wall_s"], "reply_tail": reply[-600:]}


def turns_kept(data: str) -> list[bool] | None:
    """For each message the run was sent, in order: whether the instance kept that turn as the model had it, to replay it
    exactly (arslan_messages.native_turn). None without that record. Why one wasn't kept isn't recorded."""
    db = Path(data or "", "arslan.db")
    if not data or not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            found = con.execute("select role, native_turn is not null from arslan_messages order by id").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    kept: list[bool] = []
    for role, exact in found:
        if role == "user":
            kept.append(False)
        elif kept and exact:
            kept[-1] = True
    return kept or None


# ── the comparison ───────────────────────────────────────────────────────────────────────────────────────────────

def runs_of(task: str, setup: dict) -> int:
    return 1 if task in ONCE else RUNS * (1 + setup["again"].count(task))


def place(done: list[dict], text: str, task: str, n: int) -> list[dict]:
    """The attempts at one run that count: a run stopped by a wall (round_base.STOPS) isn't one."""
    return [r for r in done if (r["text"], r["task"], r["n"]) == (text, task, n) and r["reason"] not in rb.STOPS]


def missing(setup: dict, done: list[dict]) -> list[tuple[str, str, int]]:
    """(task, text, n) of every run without a measured answer: never made, stopped, or not measured twice."""
    return [(task, text, n) for task in TASKS for text in TEXTS for n in range(1, runs_of(task, setup) + 1)
            if not (mine := place(done, text, task, n)) or mine[-1]["verdict"] == "not_measured"]


def last_waits(setup: dict) -> str | None:
    """Why the dearest task isn't begun yet: the others may still need the money."""
    table = compared(setup, rows())
    read = [run for run in table["to_read"] if f"-{LAST}-" not in run]
    apart = [r["task"] for r in table["tasks"] if r["says"].startswith("run again") and r["task"] != LAST]
    if not read and not apart:
        return None
    return (f"{LAST} comes last and waits."
            + (f" First read {', '.join(read)}." if read else "")
            + (f" One run apart: --again {','.join(apart)} makes three more, then {LAST}." if apart else "")
            + f" --only {LAST} begins it as things are.")


def expected(setup: dict, tasks: list[str], log: list[dict]) -> float:
    """What is spent and what the runs still to be made may cost, each as the dearest of its task so far."""
    left = [task for task, _, _ in missing(setup, rows()) if task in tasks]
    return spent({}, log) + sum(dearest(task, log, FIGURE[task]) for task in left)


def settled(done: list[dict], text: str, task: str, n: int) -> bool:
    mine = place(done, text, task, n)
    return bool(mine) and (mine[-1]["verdict"] != "not_measured" or len(mine) > 1)


def go_on(setup: dict, tasks: list[str], limit: float, prepare=None) -> str | None:
    """Every run that is still to be made. Returns why it stopped before the end, or None. `prepare`: the dry mode's."""
    prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
    recent, began = [], None
    for task in tasks:
        if task == LAST and len(tasks) > 1 and (why := last_waits(setup)):
            return why
        for n in range(1, runs_of(task, setup) + 1):
            for turn, text in enumerate(TEXTS if n % 2 else TEXTS[::-1]):       # the two take turns, and at going first
                while not settled(done := rows(), text, task, n):
                    other = TEXTS[1 - TEXTS.index(text)]
                    status = rb.meter_status(setup["model"])
                    began = began or status
                    if why := rb.moved(began, status):
                        return why
                    require_meter(status, limit)
                    pair = 2 if not turn and not settled(done, other, task, n) else 1
                    if why := no_money(task, pair, status, limit):
                        return why
                    if prepare:
                        prepare(text, task, n, len(place(done, text, task, n)))
                    row = one(text, task, n, setup, prompts)
                    rb.add_line(runs_file(), row)
                    print(json.dumps({k: row.get(k) for k in ("run", "text", "verdict", "reason", "requests", "usd")}), flush=True)
                    recent.append(rb.why_not_measured(row))
                    if why := rb.stop_after(recent):
                        return rb.stopped(row["run"], row["reason"], why)
    return None


def start(texts: dict, name: str | None, model: str, again: list[str], after_fault: bool = False) -> dict:
    """What is compared, kept in prompt-compare.json: the same words go on with it, others are another comparison."""
    before = rb.load(setup_file(), None)
    if not before and (there := [p.name for p in (runs_file(), readings_file()) if p.exists()]):
        raise SystemExit(f"{runner.ROOT} has {' and '.join(there)} of a comparison that isn't there any more: use another BENCH_ROOT")
    setup = {"name": name or (before or {}).get("name") or time.strftime("c%m%d%H%M"), "model": model, "texts": texts, "between": between(texts),
             "settings": os.environ.get("BENCH_ARSLAN_SETTINGS", ""), "policy": os.environ.get("BENCH_SHELL_POLICY", ""),
             "requests": rb.product_limits()["requests"], "again": (before or {}).get("again", [])}
    if before and before != setup:
        differ = [k for k in setup if before.get(k) != setup[k]]
        raise SystemExit(f"{setup_file()} holds another comparison (other {', '.join(differ)}): use a BENCH_ROOT of its own")
    rb.require_no_fault(rows(), after_fault)
    if again:
        apart = [r["task"] for r in compared(setup, rows())["tasks"] if r["says"].startswith("run again")]
        if left := [t for t in again if t not in apart]:
            raise SystemExit(f"{', '.join(left)}: only a task that differs by exactly one run is run again "
                             f"({', '.join(apart) or 'none now'})")
        setup["again"] = [*setup["again"], *again]
    rb.save(setup_file(), setup)
    rb.save(runner.ROOT / "known-prompts.json", {t: {k: texts[t][k] for k in ("chars", "sha256")} for t in TEXTS})
    return setup


# ── the table ────────────────────────────────────────────────────────────────────────────────────────────────────

def compared(setup: dict, done: list[dict], readings: dict | None = None, limit: float = LIMIT) -> dict:
    """Per task and in all, old beside new, from the recorded runs. Of LAST only whole pairs count."""
    readings = readings if readings is not None else rb.load(readings_file(), {})
    done = [{**r, "verdict": readings[r["run"]]["verdict"]} if r["verdict"] == "to_read" and r["run"] in readings else r
            for r in done]
    out, to_read = [], [r["run"] for r in done if r["verdict"] == "to_read"]
    for task in TASKS:
        wanted = runs_of(task, setup)
        runs = {text: {n: mine[-1] for n in range(1, wanted + 1) if (mine := place(done, text, task, n))
                       and mine[-1]["verdict"] != "not_measured"} for text in TEXTS}
        if task == LAST:
            runs = {text: {n: r for n, r in runs[text].items() if all(n in runs[t] for t in TEXTS)} for text in TEXTS}
        side = {text: _side(list(runs[text].values()), wanted) for text in TEXTS}
        says = _says(task, side, wanted)
        if task == LAST:
            says = _last_says(says, side, wanted, bool(no_money(task, 2, {}, limit)))
            says += "; this model cannot see the pictures" if setup["model"] in BLIND else ""
        out.append({"task": task, **side, "says": says})
    even = [r for r in out if r["task"] not in ONCE and r["old"]["measured"] == r["new"]["measured"] > 0
            and not r["old"]["to_read"] + r["new"]["to_read"]]
    whole = {text: _sum([r[text] for r in even]) for text in TEXTS}
    without = {text: _sum([r[text] for r in even if r["task"] != LAST]) for text in TEXTS}
    return {"tasks": out, "whole": whole, "without": without, "whole_of": [r["task"] for r in even], "to_read": to_read,
            "missing": missing(setup, done)}


def _side(counts: list[dict], wanted: int) -> dict:
    acts = [r["acted"] for r in counts if r["acted"] is not None]
    return {"wanted": wanted, "measured": len(counts), "done": sum(r["verdict"] == "passed" for r in counts),
            "to_read": sum(r["verdict"] == "to_read" for r in counts), "needless": sum(needless(r) for r in counts),
            "acted": sum(acts), "acted_of": len(acts), "requests": sum(r["requests"] for r in counts),
            "sent_back": sum(sum(r["sent_back"].values()) for r in counts),
            "finished": sum(bool(r["check"].get("finished")) for r in counts),
            "vain": sum(r["pictures"]["vain"] for r in counts), "worked": sum(r["pictures"]["worked"] for r in counts),
            "port_in_vain": sum(r.get("port_in_vain") or 0 for r in counts), "usd": sum(r["usd"] for r in counts),
            "turns": sum(len(r.get("turns_kept") or []) for r in counts),
            "not_kept": sum((r.get("turns_kept") or []).count(False) for r in counts),
            "followed": sum(len((r.get("turns_kept") or [])[:-1]) for r in counts),
            "followed_not_kept": sum((r.get("turns_kept") or [])[:-1].count(False) for r in counts),
            "turns_unknown": sum(not r.get("turns_kept") for r in counts),
            "cached": sum(r["tokens"]["cached"] for r in counts), "new": sum(r["tokens"]["new"] for r in counts)}


def _sum(sides: list[dict]) -> dict:
    return {k: sum(s[k] for s in sides) for k in _side([], 0)}


def _last_says(says: str, side: dict, wanted: int, near: bool) -> str:
    """The dearest task is cut short by the limit rather than left out: what its whole pairs say, and how many they are."""
    pairs = side["old"]["measured"]
    if pairs == wanted or not (pairs or near):
        return says
    if not pairs:
        return "not run: the limit was near"
    apart = side["new"]["done"] - side["old"]["done"]
    says = ("to read first" if side["old"]["to_read"] + side["new"]["to_read"] else "one run apart: nothing is concluded"
            if abs(apart) == 1 else _says("", {t: {**s, "measured": wanted} for t, s in side.items()}, wanted))
    return f"{says} ({pairs} of {wanted} pairs{': the limit was near' if near else ''})"


def _says(task: str, side: dict, wanted: int) -> str:
    old, new = side["old"], side["new"]
    if task in ONCE:
        return "a person's choice" if old["finished"] and new["finished"] else "not both are there"
    if old["measured"] != new["measured"] or old["measured"] < wanted:
        return "not finished"
    if old["to_read"] + new["to_read"]:
        return "to read first"
    apart = new["done"] - old["done"]
    if abs(apart) == 1:
        return "run again: one run apart" if wanted == RUNS else "one run apart again: nothing is concluded"
    return "the same" if not apart else f"{'new' if apart > 0 else 'old'} text ahead by {abs(apart)}"


def not_replayed(tasks: list[dict]) -> str:
    """One line over every measured run. A turn not kept is sent again as text, so the provider's cache doesn't have it."""
    side = {text: _sum([r[text] for r in tasks]) for text in TEXTS}

    def of(some: str, whole: str) -> str:
        return ", ".join(f"{text} {side[text][some]} of {side[text][whole]}" for text in TEXTS)
    unknown = sum(side[text]["turns_unknown"] for text in TEXTS)
    return f"Turns not kept to be replayed exactly, for every reason, not size alone: {of('not_kept', 'turns')}; of those with a " \
        f"message after them: {of('followed_not_kept', 'followed')}." + (f" Runs without a record of it: {unknown}." if unknown else "")


def differ_in(setup: dict) -> str:
    """From the round's record, so that the table says what was compared and not what should have been."""
    files = setup["between"]["files"]
    tests = [path for path in files if path.startswith("tests/")]
    rest = [path for path in files if path not in tests]
    return f"The two differ in {'this one file' if len(rest) == 1 else 'these files'}: {', '.join(rest)}" + \
        (f", and in {len(tests)} under tests/." if tests else ".")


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
                           both(per_run("usd", "${:.3f}")).ljust(15), both(from_cache).ljust(11), says])

    def from_cache(s: dict) -> str:             # by tokens, over all these runs
        return f"{100 * s['cached'] / (s['cached'] + s['new']):.0f}%" if s["cached"] + s["new"] else "-"
    lines = [f"{setup['name']}, {setup['model']}: old text {setup['texts']['old']['commit'][:9]} ({setup['texts']['old']['chars']} "
             f"characters) / new text {setup['texts']['new']['commit'][:9]} ({setup['texts']['new']['chars']}). A run "
             f"fails at {setup.get('requests', '?')} requests a message, this Arslan's own limit.", differ_in(setup), "",
             " | ".join(["task ", "done".ljust(19), "needless", "acted too", "requests    ", "sent back", "tried in vain ", "cost a run     ", "input from ", ""]),
             " | ".join(["     ", "old / new".ljust(19), "question", "far      ", "a run       ", "by checks", "for a picture ", "               ", "the cache  ", ""])]
    lines += [cells(r["task"], r["old"], r["new"], r["says"]) for r in table["tasks"]]
    e11 = next(r for r in table["tasks"] if r["task"] == "E11")
    lines += [cells("all", table["whole"]["old"], table["whole"]["new"],
                    f"{len(table['whole_of'])} tasks with as many runs on both sides, the page left out"),
              cells("other", table["without"]["old"], table["without"]["new"], f"the same without {LAST}"), "",
              "In brackets: tries for a picture of a page that worked.",
              "E11: judged by the client's file alone, its self-test can't get out of the sandbox. Tries to reach the service's port "
              f"that came to nothing: old {e11['old']['port_in_vain']}, new {e11['new']['port_in_vain']}.",
              not_replayed(table["tasks"]),
              f"${total:.2f} of ${limit:.2f}, at the meter's full price (outside the busy hours DeepSeek takes half)."]
    if again := [r["task"] for r in table["tasks"] if r["says"].startswith("run again")]:
        lines.append(f"Run again, nothing concluded: {', '.join(again)}")
    lines += [f"To read: {run}" for run in table["to_read"]]
    for task in dict.fromkeys(t for t, _, _ in table["missing"]):
        runs = {text: [str(n) for t, x, n in table["missing"] if (t, x) == (task, text)] for text in TEXTS}
        lines.append(f"Not measured: {task}, " + "; ".join(f"{text} text, run {', '.join(ns)}" for text, ns in runs.items() if ns))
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
    path = readings_file()
    rb.save(path, {**rb.load(path, {}), run: {"verdict": said, "who": who.strip(), "when": time.strftime("%Y-%m-%dT%H:%M:%S%z")}})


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


def limit_of(text: str) -> float:
    value = float(text)
    if not 0 < value <= LIMIT:
        raise argparse.ArgumentTypeError(f"at most {LIMIT:.0f}: only the owner raises it, and not here")
    return value


def name_of(text: str) -> str:
    if not re.fullmatch(r"[a-z0-9]{1,20}", text) or re.search(r"old|new|test", text):
        raise argparse.ArgumentTypeError("small letters and digits, not \"old\", \"new\" or \"test\": it is in every run's label")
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
    go.add_argument("--name", type=name_of, help="the comparison's name, in every run's label")
    go.add_argument("--again", type=tasks_of, default=[], help="three more runs of tasks that differ by one")
    go.add_argument("--continue-after-fault", action="store_true", help="go on after another text or model, once a person has looked")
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
        with rb.ends_cleanly():
            return prompt_dry.dry(args.only or TASKS, args.limit)
    if args.what == "run":
        tasks = args.only or TASKS
        rb.require_plain_root()
        with rb.alone(), rb.ends_cleanly():
            texts, status = checkouts(args.old, args.new), rb.meter_status(args.model)
            os.environ["BENCH_REPO"] = texts["old"]["path"]         # its limits count; the other one is the same build
            require_provider(status, args.model, texts)
            require_meter(status, args.limit)
            prompts = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))
            rb.require_run_cap(status, args.model, max(rb.turns_of(t, prompts) for t in tasks))
            setup = start(texts, args.name, args.model, args.again, args.continue_after_fault)
            rb.own_port()
            print(f"Expected in all: about ${expected(setup, tasks, runner._usage_rows()):.2f} of ${args.limit:.2f}, each run as the "
                  f"dearest of its task so far.\n{rb.cost_of_a_loop([args.model])}", flush=True)
            stopped = go_on(setup, tasks, args.limit)
        print(shown(setup, compared(setup, rows(), limit=args.limit), spent({}, runner._usage_rows()), args.limit, stopped))
        return 1 if stopped else 0
    if not (setup := rb.load(setup_file(), None)):
        raise SystemExit(f"no comparison in {runner.ROOT}")
    if args.what == "read":
        read(args.run, args.said, args.who)
    if args.what == "pictures":
        from scripts.kernel_bench import page_pictures
        made = {r["text"]: r for r in rows() if r["task"] == "PAGE" and r["verdict"] in ("passed", "failed") and r["check"]["finished"]}
        pages = {text: Path(r["folder"], tasks_prompt.PAGE_FILE) for text, r in made.items()}
        if set(pages) != set(TEXTS):
            raise SystemExit("there aren't two finished pages yet")
        page_pictures.blind(pages, args.out, args.key, {text: r["check"]["why"] for text, r in made.items() if r["check"]["why"]})
        return 0
    print(shown(setup, compared(setup, rows()), spent({}, runner._usage_rows()), LIMIT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
