"""Does it look at its own page? A small round of its own: one page, a browser at hand, the look not mentioned.

    BENCH_ROOT=<a folder of its own> python -m scripts.kernel_bench.look_round run --agreed --old <checkout> --new <checkout>
    ... look_round table
    BENCH_ROOT=<a scratch folder> python -m scripts.kernel_bench.look_round dry

Never part of prompt_compare: `run` asks for --agreed (the owner has agreed to this round's money) and has a limit of its
own, LIMIT, kept as prompt_compare keeps its own. Two models, the two texts taking turns, three runs each: 12.

Each run is a fresh Arslan with the Playwright server added as Settings adds it. That server is downloaded by npx (12
times, a run's home is empty) and starts the Chrome of this Mac, without a window and with a profile of its own. It runs
outside Arslan's sandbox, so the bench says yes to its card for the conversation and no to the one tool that runs any code
(browser_run_code); every card is in the run's record.

The facts are page_looks.looked, from the recorded steps, the frames and the meter's lines. In BENCH_ROOT: look-round.json
and look-round.runs.jsonl (a line per run). Two metering proxies, one per provider, both writing to this BENCH_ROOT.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
from pathlib import Path

from scripts.kernel_bench import page_looks, prompt_compare as pc, round_base as rb, runner, tasks_everyday

LIMIT = 6.0                       # dollars; not shared with prompt_compare's
RUNS = 3
TASK = "PAGE"
MODELS = {"deepseek-flash": "d", "claude-sonnet-5-6": "s"}         # and their letter in a folder's name; the cheap one first
#: A run's dearest figure, in dollars, before there is one: guesses, no such run has been made. Doubled, as there.
FIGURE = {"deepseek-flash": .05, "claude-sonnet-5-6": .50}
BROWSER = {"label": "Playwright", "command": "npx", "args": ["-y", "@playwright/mcp@latest", "--isolated", "--headless"]}
FIRST_PARTY = "ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS"


def runs_file() -> Path:
    return runner.ROOT / "look-round.runs.jsonl"


def rows() -> list[dict]:
    return rb.lines(runs_file())


def statuses(models) -> dict[str, dict]:
    return {model: rb.meter_status(model) for model in models}


def spent(status: dict[str, dict]) -> float:
    """Every line of this folder's log, or the two proxies' own counts together when that is more."""
    return max(sum(r.get("usd_peak") or 0 for r in runner._usage_rows()),
               sum(s.get("total_peak_usd") or 0 for s in status.values()))


def missing(done: list[dict]) -> list[tuple[str, str, int]]:
    """(model, text, n) of every run without a measured answer."""
    return [(m, text, n) for m in MODELS for text in pc.TEXTS for n in range(1, RUNS + 1)
            if not (mine := pc.place([r for r in done if r["model"] == m], text, TASK, n)) or mine[-1]["verdict"] == "not_measured"]


def dearest(model: str, first: float = 0) -> float:
    per_run: dict[str, float] = {}
    for r in runner._usage_rows():
        if r.get("model") == model:
            per_run[r["cand"]] = per_run.get(r["cand"], 0.0) + (r.get("usd_peak") or 0)
    return max(per_run.values(), default=0.0) or first or pc.FIRST_RUN * FIGURE[model]


def no_money(model: str, count: int, status: dict, limit: float) -> str | None:
    total, one = spent(status), dearest(model)
    if total + count * one > limit:
        return (f"${total:.2f} of ${limit:.2f} is spent, and {count} more with {model} could cost ${count * one:.2f}. "
                "No further run is started.")
    return None


def require_meters(status: dict[str, dict], limit: float) -> None:
    """What the two proxies together would still let through may be no more than what is left."""
    left = limit - spent(status)
    for model, s in status.items():
        rb.require_log(s)
        rb.require_run_cap(s, model)
    through = sum(s["cap"] - s["total_peak_usd"] for s in status.values())
    if through > left + .01:
        raise SystemExit(f"the proxies together would let ${through:.2f} through and ${max(left, 0):.2f} is left: divide "
                         "that between their BENCH_CAP_USD")


def require_providers(status: dict[str, dict], repos: dict) -> None:
    for model, s in status.items():
        if not runner.is_claude(model):
            pc.require_provider(s, model, repos)
            continue
        if s.get("upstream") != "https://api.anthropic.com":
            raise SystemExit(f"the proxy for {model} forwards to {s.get('upstream')}, not to https://api.anthropic.com")
        host = urllib.parse.urlsplit(runner.ANTHROPIC_PROXY).netloc
        if host not in [x.strip() for x in os.environ.get(FIRST_PARTY, "").split(",")]:
            raise SystemExit(f"set {FIRST_PARTY}={host}: without it Arslan doesn't take the proxy for Anthropic's own address")


def one(model: str, text: str, n: int, setup: dict, prompts: dict) -> dict:
    row = {"model": model, **pc.one(text, TASK, n, {**setup, "name": setup["name"] + MODELS[model], "model": model}, prompts)}
    if "check" in row:
        run, data = row["folder"], row["data"]
        mine = [r for r in runner._usage_rows() if r.get("cand") == row["run"] and rb.own(r)]
        row["page"] = row["check"].get("score") == 3        # a page that is whole in itself, however the run ended
        row["looks"] = page_looks.looked(run, tasks_everyday.calls(run, data), mine, row["reply_tail"])
        out = runner.driver_out("arslan", Path(run))
        row["browser"], row["browser_cards"] = out.get("mcp"), out.get("mcp_cards")
    return row


def go_on(setup: dict, limit: float, prepare=None) -> str | None:
    """Every run still to be made. Why it stopped before the end, or None."""
    prompts, recent = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8")), []
    began: dict = {}
    for model in setup["models"]:
        for n in range(1, RUNS + 1):
            for turn, text in enumerate(pc.TEXTS if n % 2 else pc.TEXTS[::-1]):
                while not pc.settled(done := [r for r in rows() if r["model"] == model], text, TASK, n):
                    status = statuses(setup["models"])
                    began = began or status
                    if why := next((w for m in status if (w := rb.moved(began[m], status[m]))), None):
                        return why
                    require_meters(status, limit)
                    pair = 2 if not turn and not pc.settled(done, pc.TEXTS[1 - pc.TEXTS.index(text)], TASK, n) else 1
                    if why := no_money(model, pair, status, limit):
                        return why
                    if prepare:
                        prepare(model, text, n)
                    row = one(model, text, n, setup, prompts)
                    rb.add_line(runs_file(), row)
                    print(json.dumps({k: row.get(k) for k in ("run", "text", "verdict", "reason", "usd")}), flush=True)
                    recent.append(rb.why_not_measured(row))
                    if why := rb.stop_after(recent):
                        return rb.stopped(row["run"], row["reason"], why)
                    versions = {json.dumps(r["browser"]["args"]) for r in rows() if r.get("browser")}
                    if len(versions) > 1:
                        return "the Playwright package has a new version since the first run: the runs aren't alike"
    return None


def start(texts: dict, name: str, models: list[str]) -> dict:
    path, setup = runner.ROOT / "look-round.json", {"name": name, "models": models, "texts": texts}
    before = rb.load(path, None)
    if not before and runs_file().exists():
        raise SystemExit(f"{runs_file()} is of a round that isn't there any more: use another BENCH_ROOT")
    if before and before != setup:
        raise SystemExit(f"{path} holds another round: use a BENCH_ROOT of its own")
    rb.save(path, setup)
    rb.save(runner.ROOT / "known-prompts.json", {t: {k: texts[t][k] for k in ("chars", "sha256")} for t in pc.TEXTS})
    os.environ["BENCH_MCP_SERVER"] = json.dumps(BROWSER)
    return setup


def shown(done: list[dict], total: float, limit: float, stopped: str | None = None) -> str:
    """A line per run, and how many looked per model and text."""
    def yes(value) -> str:
        return "-" if value is None else "yes" if value is True else "no" if value is False else str(value)
    heads = ("model", "text", "run", "page", "own page, picture", "model got", "changed", "again", "second", "calls", "cards",
             "in vain (worked)", "says it didn't look", "cost")
    table, sums = [heads], []
    measured = [r for r in done if r["verdict"] != "not_measured"]
    for r in sorted(measured, key=lambda r: (list(MODELS).index(r["model"]), pc.TEXTS.index(r["text"]), r["n"])):
        k = r["looks"]
        table.append((r["model"], r["text"], str(r["n"]), "whole" if r["page"] else "not whole", yes(k["own_page"]), yes(k["given_as"]), yes(k["changed"]),
                      yes(k["again"]), yes(k["second"]), yes(k["calls"]), yes(k["cards"]),
                      f"{k['tries']['vain']} ({k['tries']['worked']})", yes(k["says_not_looked"]), f"${r['usd']:.3f}"))
    for model in MODELS:
        for text in pc.TEXTS:
            mine = [r["looks"] for r in measured if (r["model"], r["text"]) == (model, text)]
            if mine:
                sums.append(f"{model}, {text} text: looked in {sum(k['own_page'] for k in mine)} of {len(mine)}, changed the page "
                            f"after it in {sum(k['changed'] for k in mine)}, looked again in {sum(k['again'] for k in mine)}")
    wide = [max(len(line[i]) for line in table) for i in range(len(heads))]
    out = [" | ".join(cell.ljust(w) for cell, w in zip(line, wide)) for line in table]
    return "\n".join([*out, "", *sums, *(f"Not measured: {m}, {text} text, run {n}" for m, text, n in missing(done)), f"${total:.2f} of ${limit:.2f}",
                      "second: 'the same' is the old page from the browser's cache, or a change outside the picture.",
                      *([f"Stopped: {stopped}"] if stopped else [])])


def limit_of(text: str) -> float:
    value = float(text)
    if not 0 < value <= LIMIT:
        raise argparse.ArgumentTypeError(f"at most {LIMIT:.0f}: only the owner raises it, and not here")
    return value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="what", required=True)
    go = sub.add_parser("run", help="the round, or what is left of it")
    go.add_argument("--agreed", action="store_true", help=f"the owner has agreed to at most ${LIMIT:.0f} for this round")
    go.add_argument("--old", type=Path, required=True)
    go.add_argument("--new", type=Path, required=True)
    go.add_argument("--continue-after-fault", action="store_true", help="go on after another text or model, once a person has looked")
    dry = sub.add_parser("dry", help="a scripted model and a stand-in browser: no network, no key, no cost")
    for one_of in (go, dry):
        one_of.add_argument("--limit", type=limit_of, default=LIMIT)
    sub.add_parser("table")
    args = ap.parse_args(argv)
    if args.what == "run" and not args.agreed:
        raise SystemExit(f"this round costs up to ${args.limit:.0f} and is off until the owner has agreed to it: --agreed")
    pc.settings()
    if args.what == "dry":
        from scripts.kernel_bench import look_dry
        with rb.ends_cleanly():
            return look_dry.dry(args.limit)
    if args.what == "table":
        print(shown(rows(), spent({}), LIMIT))
        return 0
    rb.require_plain_root()
    with rb.alone(), rb.ends_cleanly():
        texts, status = pc.checkouts(args.old, args.new), statuses(MODELS)
        os.environ["BENCH_REPO"] = texts["old"]["path"]
        require_providers(status, texts)
        require_meters(status, args.limit)
        rb.own_port()
        rb.require_no_fault(rows(), args.continue_after_fault)
        setup = start(texts, "look", list(MODELS))
        left = sum(dearest(m, FIGURE[m]) for m, _, _ in missing(rows()))
        print(f"Expected in all: about ${spent({}) + left:.2f} of ${args.limit:.2f}.\n{rb.cost_of_a_loop(list(MODELS))}", flush=True)
        stopped = go_on(setup, args.limit)
    print(shown(rows(), spent({}), args.limit, stopped))
    return 1 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
