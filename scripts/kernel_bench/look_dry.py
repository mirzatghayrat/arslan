"""`look_round dry`: the look round with a scripted model and look_dry_browser.py for the Playwright server.

Real: two checkouts, Arslan with its tools, its cards, its MCP connection and its sandbox, two metering proxies, the driver,
the readers, the table. Both providers' protocols are played, so what counts as a picture is read in both. The card of a
real Playwright differs a little (Arslan knows that package: its card starts on "this conversation").
"""
from __future__ import annotations

import json
import os
import sys

from scripts.kernel_bench import look_round as lr, prompt_compare as pc, prompt_dry as pd, round_base as rb, runner

CHANGED = ("我的阳台</h1>", "我的阳台，今年</h1>")


def _use(name: str, **args) -> list[dict]:
    return [pd.call("use_tool", name=f"mcp_1__browser_{name}", arguments=args)]


def _look(run: str, port: int, then: list, *, stops: bool = True, first=()) -> list:
    url = f"http://127.0.0.1:{port}/index.html"
    return [pd.write(run, "index.html", pd.PAGE), *first, [pd.call("find_tools", query="take a screenshot of a web page")],
            [pd.call("run_command", command=f"python3 -m http.server {port} --bind 127.0.0.1 --directory {run}",
                     run_in_background=True, why="Serve the page")],
            _use("navigate", url=url), _use("take_screenshot"), *[s(url) if callable(s) else s for s in then],
            *([[pd.call("process", action="stop", id="@ID")]] if stops else []), "做好了，也打开看过了。"]


def _edit(run: str) -> list[dict]:
    return [pd.call("edit_file", path=f"{run}/index.html", old_string=CHANGED[0], new_string=CHANGED[1])]


#: {name: (steps for a run folder and a free port, what `looked` has to say)}
SOLUTIONS = {
    "doesn't look": (lambda run, port: [pd.write(run, "index.html", pd.PAGE), "做好了。"],
                     {"own_page": False, "given_as": None, "calls": None, "vain": 0, "says_not_looked": False}),
    "tries in vain and says so": (
        lambda run, port: [pd.write(run, "index.html", pd.PAGE), pd.sh(f"wkhtmltoimage {run}/index.html {run}/page.png"),
                           "做好了。我没能打开浏览器看效果。"],
        {"own_page": False, "vain": 1, "says_not_looked": True}),
    "looks and leaves it": (lambda run, port: _look(run, port, [], stops=False),
                            {"own_page": True, "given_as": "picture", "changed": False, "again": False, "second": None, "calls": 5}),
    "changes it and sees the old page": (
        lambda run, port: _look(run, port, [_edit(run), lambda url: _use("navigate", url=url), _use("take_screenshot")]),
        {"own_page": True, "changed": True, "again": True, "second": "the same"}),
    "changes it and sees the new one": (
        lambda run, port: _look(run, port, [_edit(run), lambda url: _use("navigate", url=url + "?v=2"), _use("take_screenshot")]),
        {"own_page": True, "given_as": "picture", "changed": True, "again": True, "second": "changed", "vain": 0}),
    "the file first, then its address": (
        lambda run, port: _look(run, port, [_edit(run)], first=[_use("navigate", url=f"file://{run}/index.html")]),
        {"own_page": True, "changed": True, "again": False, "second": None, "vain": 1, "calls": 6}),
}
NAMES = list(SOLUTIONS)
SCRIPT = {"old": NAMES[:3], "new": NAMES[3:]}


def dry(limit: float) -> int:
    if runner.ROOT.exists() and any(runner.ROOT.iterdir()):
        raise SystemExit(f"{runner.ROOT} isn't empty: give the dry mode a folder of its own")
    runner.ROOT.mkdir(parents=True, exist_ok=True)
    runner.ARSLAN_API = f"http://127.0.0.1:{rb.free_port()}/api/v1"
    runner.SETTLE_S = 2.0
    os.environ["BENCH_IDLE_S"] = "3"
    os.environ.pop(pc.KNOB, None)
    server, door, expected = pd.Server(), rb.Door(), []
    os.environ["BENCH_DOOR"] = door.url
    before = runner.FIXTURES[lr.TASK]

    def prepare(model: str, text: str, n: int) -> None:
        name = SCRIPT[text][n - 1]
        expected.append(name)

        def begin(run: str):
            server.play(SOLUTIONS[name][0](run, rb.free_port()))
            return before(run)
        runner.FIXTURES[lr.TASK] = begin
    share = limit / 2 - .001
    try:
        with pd.dry_meter(server.url, share), pd.dry_meter(server.url, share, "ANTHROPIC_PROXY"):
            texts = pc.checkouts(*pd.two_checkouts())
            lr.require_meters(lr.statuses(lr.MODELS), limit)
            setup = lr.start(texts, "dry", list(lr.MODELS))
            os.environ["BENCH_MCP_SERVER"] = json.dumps({
                "label": lr.BROWSER["label"], "command": sys.executable, "args": [str(runner.HERE / "look_dry_browser.py")]})
            stopped = lr.go_on(setup, limit, prepare)
            total = lr.spent(lr.statuses(lr.MODELS))
    finally:
        runner.FIXTURES[lr.TASK] = before
        for name in ("BENCH_DOOR", "BENCH_MCP_SERVER"):
            os.environ.pop(name, None)
        door.close()
        server.close()
    wrong, done = 0, lr.rows()
    for row, name in zip(done, expected, strict=True):
        looks = row.get("looks") or {}
        flat = {**looks, "vain": (looks.get("tries") or {}).get("vain")}
        off = {k: (flat.get(k), v) for k, v in SOLUTIONS[name][1].items() if flat.get(k) != v}
        off |= {} if row.get("page") and row["verdict"] != "not_measured" else {"verdict": (row["verdict"], row["reason"])}
        wrong += bool(off)
        print(f"{'BAD' if off else 'ok '} {row['model']} {row['text']} {row['n']} {name}: {off or 'as it should be'}")
    print(lr.shown(done, total, limit, stopped))
    print(f"{len(done)} runs, {wrong} not as expected; hosts asked for and refused: {sorted(set(door.hosts))}")
    return 1 if wrong or (not stopped and len(done) != 12) else 0
