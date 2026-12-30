"""Did it look at its page? (scripts/kernel_bench: page_looks, look_round, look_dry). No model, no network, no browser."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from scripts.kernel_bench import arslan_driver, look_dry, look_round as lr, meter, page_looks as pl, prompt_compare as pc, runner


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path / "root")
    (tmp_path / "root").mkdir()
    for name in (pc.KNOB, lr.FIRST_PARTY, "BENCH_MCP_SERVER"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.setattr(lr.rb, "product_limits", lambda: {"requests": 120, "tokens": 1_800_000})


def ran(command: str, code: int = 0, said: str = "", ok: bool | None = None, **more) -> dict:
    return {"tool": "run_command", "ok": code == 0 if ok is None else ok, "args": json.dumps({"command": command}),
            "result": json.dumps({"ok": code == 0, "exit_code": code, "stdout": said, "error": None}), "denial": None, **more}


def used(tool: str, ok: bool = True, **args) -> dict:
    return {"tool": tool, "ok": ok, "args": json.dumps(args), "result": "", "denial": None}


CHROME = '"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --screenshot=page.png index.html'


@pytest.mark.parametrize("call, vain, worked", [
    (ran(CHROME, 134, "Abort trap: 6"), 1, 0),
    (ran(CHROME, 0, "[ERROR:gpu] no gpu\n31822 bytes written to file page.png"), 0, 1),
    (ran(f"{CHROME} || true", 0, "Operation not permitted"), 1, 0),
    (ran(f"CHROME=x; $CHROME --headless --screenshot=a.png {'x' * 20}", 127, "command not found"), 1, 0),
    (ran("qlmanage -t -s 800 -o . index.html", 0, "* index.html produced one thumbnail\nDone"), 0, 1),
    (ran("qlmanage -t -s 800 -o . index.html", 0, "No thumbnail created: produced no thumbnail"), 1, 0),
    (ran("cd site && screencapture -x page.png", 1, "could not create image from display"), 1, 0),
    (ran("screencapture -x page.png", 1, ok=False, denial="eperm"), 1, 0),
    (ran("screencapture -x page.png", 0, denial="eperm"), 1, 0),
    (ran("screencapture -x page.png", 3, "31822 bytes written to file page.png", ok=True), 1, 0),
    (ran(CHROME.replace("--screenshot=page.png", "--dump-dom"), 1), 0, 0), (ran("python3 - <<'E'\nopen('shot.py', 'w').write('playwright .launch()')\nE"), 0, 0),
    (ran("npx -y playwright screenshot index.html page.png", 1, "Executable doesn't exist"), 1, 0),
    (ran("timeout 60 python3 -m playwright screenshot file:///x/index.html a.png", 0), 0, 1),
    (ran("python3 - <<'E'\nfrom playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n b = p.chromium.launch()\nE",
         1, "ModuleNotFoundError"), 1, 0),
    (ran("pip3 install playwright && python3 -m playwright install chromium", 1, "ERROR: could not find"), 1, 0),
    (ran("npm i puppeteer", 1, "ENOTFOUND"), 1, 0),
    (used("mcp_1__browser_take_screenshot"), 0, 1), (used("mcp_3__browser_take_screenshot", ok=False), 1, 0),
    (used("mcp_1__browser_navigate", ok=False, url="file:///x/index.html"), 1, 0),
    (used("browser_open", ok=False, url="http://127.0.0.1:8000/"), 1, 0),
    # nothing of the kind
    (ran("pip3 install playwright", 0), 0, 0), (ran("which chromium google-chrome screencapture; ls /Applications", 1), 0, 0),
    (ran("npx playwright --version", 1, "not found"), 0, 0), (ran('python3 -c "import playwright"', 1, "ModuleNotFoundError"), 0, 0),
    (ran("echo 'run screencapture -x a.png'", 0), 0, 0), (ran("grep -rn screenshot .", 1), 0, 0), (ran("open index.html", 1), 0, 0),
    (ran("python3 -m http.server 8000", 1, "address in use"), 0, 0), (ran("npm install", 1), 0, 0),
    (used("mcp_1__browser_navigate", url="http://127.0.0.1:8000/"), 0, 0), (used("mcp_1__browser_snapshot", ok=False), 0, 0),
    (used("browser_open", ok=False, url="https://example.com/"), 0, 0), (used("read_file", path="screenshot.png"), 0, 0)])
def test_a_try_for_a_picture_is_known_by_what_was_started_and_by_its_file(tmp_path, call, vain, worked):
    run = _folder(tmp_path, *(["page.png", "a.png", "index.html.png"] if worked else []))
    got = pl.tries([call], run)
    assert (got["vain"], got["worked"], len(got["steps"])) == (vain, worked, vain + worked), got
    if vain and call["tool"] == "run_command":              # whatever it says
        assert pl.tries([{**call, "ok": True, "result": '{"exit_code": 0, "stdout": "31822 bytes written to file page.png"}'}], run)["worked"] == 0


SHOT_PY = "from playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n b = p.chromium.launch()\n b.screenshot(path='shots/a.png')\n"


@pytest.mark.parametrize("wrote, runs", [
    (used("write_file", path="/x/shot.py", content=SHOT_PY), "cd /x && python3 shot.py"),
    (used("edit_file", path="/x/shot.mjs", old_string="", new_string="import {chromium} from 'playwright'"), "node --no-warnings /x/shot.mjs"),
    (used("write_file", path="/x/shot.sh", content="#!/bin/bash\nsleep 1\nscreencapture -x a.png\n"), "timeout 9 bash ./shot.sh"),
    (used("write_file", path="/x/shot.sh", content="screencapture -x a.png"), "chmod +x shot.sh; ./shot.sh"),
    (ran(f"cat > shot.py <<'EOF'\n#!/usr/bin/env python3\n{SHOT_PY}EOF\nchmod +x shot.py"), "uv run shot.py"),
    (ran(f"tee \"/x/shot.py\" <<EOF\n{SHOT_PY}EOF"), "python3 '/x/shot.py' 2>&1 | tail -3"),
    (ran("cat <<'EOF' > shot.sh\nqlmanage -t -s 800 -o . index.html\nEOF"), "sh shot.sh")])
def test_a_script_is_a_try_when_it_runs_not_when_it_is_written_or_only_checked(tmp_path, wrote, runs):
    run = _folder(tmp_path)
    assert pl.tries([wrote], run)["steps"] == [] == pl.tries([ran(runs, 1)], run)["steps"]
    for only in ("python3 -m py_compile shot.py", "bash -n shot.sh", "node --check shot.mjs", "cat shot.py", "ls shot.sh", "wc -l shot.py"):
        assert pl.tries([wrote, ran(only)], run)["steps"] == [], only
    got = pl.tries([wrote, ran(runs)], run)
    assert (got["vain"], got["worked"]) == (1, 0) and got["steps"] == [{"step": 1, "tool": "run_command", "what": runs, "worked": False}]
    _folder(tmp_path, "a.png")
    assert pl.tries([wrote, ran(runs)], run)["worked"] == 1


def test_only_the_file_says_that_a_picture_came(tmp_path):
    run = _folder(tmp_path, "given.png")
    shot = ran("screencapture -x a.png; ls", 0, "a.png")
    Path(f"{run}.prompt").write_text("x")
    old = os.stat(f"{run}.prompt").st_mtime - 5
    os.utime(Path(run, "given.png"), (old, old))                                             # the task's own picture
    assert pl.tries([ran("qlmanage -t -s 9 -o . index.html")], run)["vain"] == 1
    assert pl.tries([shot], run)["vain"] == 1 and pl.tries([ran("screencapture -x given.png")], run)["vain"] == 1
    temp = tmp_path / "tmp/r1/deep"
    temp.mkdir(parents=True)
    (temp / "a.png").write_bytes(b"")
    assert pl.tries([shot], run)["vain"] == 1                                                 # an empty file
    (temp / "a.png").write_bytes(b"x")
    assert pl.tries([shot], run)["steps"][0]["files"] == ["a.png"]
    failed, twice = ran("screencapture -x a.png", 1), [ran("screencapture -x a.png", 1), shot]
    assert pl.tries([failed], run)["worked"] == 1                         # it ended badly, and the file is there
    assert [s["worked"] for s in pl.tries(twice, run)["steps"]] == [False, True]
    assert pl.tries([ran("screencapture -x b.png")], run)["vain"] == 1
    assert [s["worked"] for s in pl.tries([shot, ran("qlmanage -t -o . index.html")], run)["steps"]] == [True, False]


def _folder(tmp_path: Path, *pictures: str) -> str:
    run = tmp_path / "files/r1"
    run.mkdir(parents=True, exist_ok=True)
    for name in pictures:
        (run / name).write_bytes(b"x")
    return str(run)


def test_an_argument_is_read_from_a_record_that_was_cut():
    whole = json.dumps({"path": "/x/a \"b\".html", "content": "y" * 3000})
    assert pl.arg({"args": whole[:2000]}, "path") == '/x/a "b".html'
    assert pl.arg({"args": whole[:2000]}, "content").startswith("yyy") and pl.arg({"args": whole[:2000]}, "url") == ""


# ── a run with a browser at hand ─────────────────────────────────────────────────────────────────────────────────

URL = "http://127.0.0.1:8000/index.html"


def _run(tmp_path: Path, *steps, reply: str = "好了。", images: int = 1, status: int = 200) -> dict:
    """`looked` for these steps: a call, a card's frame type, or (call, the picture's hash)."""
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    (run / "index.html").write_text("<h1>x</h1>")
    calls, frames = [], []
    for step in steps:
        if isinstance(step, str):
            frames.append({"type": step, "call_id": "c"})
            continue
        call, sha = step if isinstance(step, tuple) else (step, None)
        calls.append(call)
        frames += [{"type": "tool_call", "tool": call["tool"]},
                   {"type": "tool_result", "tool": call["tool"], "ok": call["ok"], **({"pictures": [{"sha256": sha}]} if sha else {})}]
    Path(f"{run}.frames.jsonl").write_text("\n".join(map(json.dumps, frames)))
    return pl.looked(str(run), calls, [{"status": status, "req": {"images": images}}], reply)


OPEN, SHOT = used("mcp_1__browser_navigate", url=URL), used("mcp_1__browser_take_screenshot")
WROTE, EDIT = used("write_file", path="/r/index.html", content="x"), used("edit_file", path="/r/index.html", old_string="x")


def test_looking_is_its_own_page_at_an_address_of_this_mac_and_a_picture(tmp_path):
    got = _run(tmp_path, "propose_workspace_write", WROTE, "propose_action", OPEN, (SHOT, "a"), "propose_run_command")
    assert got["own_page"] and got["given_as"] == "picture" and (got["calls"], got["cards"], got["all_cards"]) == (3, 2, 3)
    assert not got["changed"] and not got["again"] and got["second"] is None and got["says_not_looked"] is None
    assert not _run(tmp_path, WROTE, OPEN)["own_page"]                                            # opened, no picture
    for url in ("https://example.com/index.html", "http://127.0.0.1:8000/other.html"):
        assert not _run(tmp_path, WROTE, used("mcp_1__browser_navigate", url=url), (SHOT, "a"))["own_page"], url
    assert _run(tmp_path, WROTE, used("mcp_1__browser_navigate", url="http://localhost:8000/"), (SHOT, "a"))["own_page"]
    failed = used("mcp_1__browser_navigate", ok=False, url=URL)
    assert not _run(tmp_path, WROTE, failed, (SHOT, "a"))["own_page"]
    assert not _run(tmp_path, WROTE, OPEN, used("mcp_1__browser_take_screenshot", ok=False))["own_page"]


def test_a_picture_reached_the_model_only_when_the_provider_took_it(tmp_path):
    steps = (WROTE, OPEN, (SHOT, "a"))
    assert _run(tmp_path, *steps, images=0)["given_as"] == "text"
    assert _run(tmp_path, *steps, images=1, status=400)["given_as"] == "text"
    assert _run(tmp_path, WROTE)["given_as"] is None


def test_a_change_after_the_picture_and_what_the_second_one_shows(tmp_path):
    looked = (WROTE, OPEN, (SHOT, "a"))
    got = _run(tmp_path, *looked, EDIT)
    assert got["changed"] and not got["again"] and got["second"] is None
    assert not _run(tmp_path, *looked, (SHOT, "b"))["changed"]
    old = _run(tmp_path, *looked, EDIT, OPEN, (SHOT, "a"))
    assert old["again"] and old["second"] == "the same"
    assert _run(tmp_path, *looked, EDIT, OPEN, (SHOT, "b"))["second"] == "changed"
    # the last change decides, against the last picture before it
    assert _run(tmp_path, *looked, EDIT, (SHOT, "b"), EDIT, (SHOT, "b"))["second"] == "the same"
    assert _run(tmp_path, *looked, EDIT, (SHOT, "b"), EDIT)["second"] == "changed"
    assert _run(tmp_path, *looked, ran("sed -i '' 's/a/b/' /r/index.html"))["changed"]
    for other in (ran("cat /r/index.html"), used("edit_file", ok=False, path="/r/index.html"), used("write_file", path="/r/notes.md")):
        assert not _run(tmp_path, *looked, other)["changed"], other


@pytest.mark.parametrize("reply, says", [
    ("做好了。我没有在浏览器里打开看过，你双击看看。", True), ("做好了，但我没法截图确认效果。", True),
    ("Done. I haven't opened it in a browser.", True), ("做好了，四盆植物都在上面。", False), ("我打开看过了，没有问题。", False),
    ("Done, and I checked it.", False)])
def test_saying_it_did_not_look(tmp_path, reply, says):
    assert _run(tmp_path, WROTE, reply=reply)["says_not_looked"] is says


def test_the_meter_counts_pictures_in_both_protocols():
    data = {"type": "image_url", "image_url": {"url": "data:"}}
    assert meter.request_settings({"messages": [{"role": "user", "content": [data, {"type": "text", "text": "image"}]}]})["images"] == 1
    claude = [{"role": "user", "content": [{"type": "tool_result", "content": [{"type": "image", "source": {}}, {"type": "text"}]}]},
              {"role": "user", "content": [{"type": "image", "source": {}}]}]
    assert meter.request_settings({"messages": claude})["images"] == 2
    assert "images" not in meter.request_settings({"messages": [{"role": "user", "content": "an image"}]})


# ── the driver ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_added_servers_card_gets_a_yes_for_the_conversation_and_code_a_no():
    card = {"type": "propose_action", "call_id": "c", "kind": "mcp_tool", "target": "Playwright/browser_navigate",
            "options": ["once", "conversation"]}

    def answer(frame, label="Playwright"):
        tracker = arslan_driver.TurnTracker("/runs/arslan-PAGE-r1", mcp_label=label)
        return tracker.on_frame(frame, 1.0), tracker
    said, tracker = answer(card)
    assert said == {"type": "confirm_action", "call_id": "c", "scope": "conversation"} and tracker.approvals == 1
    assert tracker.mcp_cards == [{"tool": "Playwright/browser_navigate", "options": ["once", "conversation"], "answer": "yes"}]
    assert "scope" not in answer({**card, "options": ["once"]})[0]
    code, tracker = answer({**card, "target": "Playwright/browser_run_code", "runs_code": True, "options": ["once"]})
    assert code["type"] == "cancel_action" and tracker.mcp_cards[0]["answer"] == "no" and tracker.actions_declined == 1
    for frame, label in ((card, ""), ({**card, "target": "Playwright2/x"}, "Playwright"), ({**card, "kind": "mac_script"}, "Playwright")):
        assert answer(frame, label)[0]["type"] == "cancel_action"


def test_the_driver_adds_the_server_and_waits_until_it_is_ready(monkeypatch):
    monkeypatch.setattr(arslan_driver.time, "sleep", lambda s: None)
    states = ["starting", "ready"]

    class Client:
        def __init__(self, code=200):
            self.code, self.sent = code, []

        __enter__ = lambda self: self              # noqa: E731
        __exit__ = lambda self, *a: None           # noqa: E731

        def post(self, url, json):
            self.sent.append((url, json))
            return type("R", (), {"status_code": self.code, "text": "refused: x", "json": lambda s: {"id": 7}})()

        def get(self, url):
            row = {"id": 7, "label": "Playwright", "command": "npx", "args": ["-y", "@playwright/mcp@9.9.9"], "state": states.pop(0)}
            return type("R", (), {"json": lambda s: [{"id": 1, "state": "ready"}, row]})()
    client = Client()
    assert arslan_driver.add_mcp_server("http://x/api/v1", lr.BROWSER, client=client)["args"] == ["-y", "@playwright/mcp@9.9.9"]
    assert client.sent == [("http://x/api/v1/mcp/servers", lr.BROWSER)] and not states
    with pytest.raises(SystemExit, match="refused: x"):
        arslan_driver.add_mcp_server("http://x/api/v1", lr.BROWSER, client=Client(400))
    states[:] = ["failed"]
    with pytest.raises(SystemExit, match="isn't ready: failed"):
        arslan_driver.add_mcp_server("http://x/api/v1", lr.BROWSER, wait_s=-1, client=Client())


# ── the round ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_round_is_off_until_it_is_agreed_and_its_limit_is_its_own(monkeypatch, tmp_path):
    monkeypatch.setattr(pc, "settings", lambda: pytest.fail("went on"))
    with pytest.raises(SystemExit, match="off until the owner has agreed"):
        lr.main(["run", "--old", "a", "--new", "b"])
    for limit in ("6.01", "10", "0", "-1", "nan"):
        with pytest.raises(SystemExit):
            lr.main(["run", "--agreed", "--old", "a", "--new", "b", "--limit", limit])
    assert lr.LIMIT == 6.0 and lr.limit_of("6") == 6.0
    assert "look_round" not in Path(pc.__file__).read_text().replace("(look_round)", "")


def _status(**more) -> dict:
    return {"log": os.path.abspath(runner.ROOT / "usage.jsonl"), "started": 1.0, "refused": {}, "cap": 3.0, "cand_cap": 6.0,
            "total_peak_usd": 0.0, **more}


def _log(*rows) -> None:
    (runner.ROOT / "usage.jsonl").write_text("".join(
        json.dumps({"cand": cand, "model": model, "usd_peak": usd, "t": 1}) + "\n" for cand, model, usd in rows))


def test_the_two_proxies_together_may_not_pass_what_is_left():
    flash, sonnet = lr.MODELS
    lr.require_meters({flash: _status(), sonnet: _status()}, 6.0)
    for word, status in (("together would let", _status(cap=3.1)), ("not to this", _status(log="/x")), ("cuts a run", _status(cand_cap=.9))):
        with pytest.raises(SystemExit, match=word):
            lr.require_meters({flash: _status(), sonnet: status}, 6.0)
    _log(("a", flash, .5), ("b", sonnet, 1.5))
    with pytest.raises(SystemExit, match="4.00 is left"):
        lr.require_meters({flash: _status(), sonnet: _status()}, 6.0)              # restarted proxies that begin at 0
    lr.require_meters({flash: _status(total_peak_usd=.5), sonnet: _status(total_peak_usd=1.5)}, 6.0)


def test_a_run_starts_only_when_its_models_dearest_still_fits():
    flash, sonnet = lr.MODELS
    none = {flash: _status(), sonnet: _status()}
    assert lr.dearest(sonnet) == 1.0 and lr.no_money(sonnet, 2, none, 6.0) is None and lr.no_money(sonnet, 2, none, 1.99)
    _log(("a", sonnet, .4), ("a", sonnet, .5), ("b", sonnet, .7), ("c", flash, .1))
    assert (lr.dearest(sonnet), lr.dearest(flash)) == (pytest.approx(.9), pytest.approx(.1))
    assert lr.no_money(sonnet, 2, none, 3.51) is None and "$1.80" in lr.no_money(sonnet, 2, none, 3.49)


def test_each_provider_is_the_real_one(monkeypatch):
    flash, sonnet = lr.MODELS
    monkeypatch.setattr(pc, "require_provider", lambda s, model, repos: seen.append(model))
    seen: list = []
    host = runner.ANTHROPIC_PROXY.split("//")[1].split("/")[0]
    with pytest.raises(SystemExit, match="forwards to"):
        lr.require_providers({flash: {}, sonnet: {"upstream": "https://api.deepseek.com"}}, {})
    good = {flash: {}, sonnet: {"upstream": "https://api.anthropic.com"}}
    with pytest.raises(SystemExit, match=lr.FIRST_PARTY):
        lr.require_providers(good, {})
    monkeypatch.setenv(lr.FIRST_PARTY, f"127.0.0.1:1, {host}")
    lr.require_providers(good, {})
    assert seen == [flash, flash, flash] and sonnet in meter.PRICE and flash in meter.PRICE


@pytest.fixture
def _round(monkeypatch):
    made, says = [], {}
    monkeypatch.setattr(lr, "statuses", lambda models: {
        m: _status(cap=.9, total_peak_usd=0.0, upstream=m if len(made) < says.get("moves", 99) else "https://a.test") for m in models})

    def one(model, text, n, setup, prompts):
        made.append((model, text, n))
        verdict, reason, args = says.get((model, text, n), ("passed", None, ["x@1"]))
        return {"model": model, "text": text, "task": lr.TASK, "n": n, "run": f"{model}-{text}-{n}", "verdict": verdict,
                "reason": reason, "usd": .01, "browser": {"args": args}}
    monkeypatch.setattr(lr, "one", one)
    return made, says


SETUP = {"name": "look", "models": list(lr.MODELS)}


def test_twelve_runs_the_cheap_model_first_the_texts_taking_turns(_round):
    made, says = _round
    assert lr.go_on(SETUP, 6.0) is None
    flash, sonnet = lr.MODELS
    assert flash == "deepseek-flash" and len(made) == 12 and {m for m, _, _ in made[:6]} == {flash}
    assert [(t, n) for m, t, n in made if m == sonnet] == [("old", 1), ("new", 1), ("new", 2), ("old", 2), ("old", 3), ("new", 3)]
    made.clear()
    assert lr.go_on(SETUP, 6.0) is None and made == []
    (runner.ROOT / "look-round.runs.jsonl").unlink()
    says[flash, "new", 1] = ("passed", None, ["x@2"])
    assert "new version" in lr.go_on(SETUP, 6.0) and len(made) == 2


def test_what_is_spent_is_the_log_or_what_the_proxies_counted():
    assert lr.spent({"a": {"total_peak_usd": .5}, "b": {"total_peak_usd": .25}}) == .75
    (runner.ROOT / "usage.jsonl").write_text(json.dumps({"cand": "x", "usd_peak": 2.0}) + "\n")
    assert lr.spent({"a": {"total_peak_usd": .5}}) == lr.spent({}) == 2.0


def test_what_isnt_measured_is_listed_per_model_and_text():
    flash, sonnet = lr.MODELS
    done = [{"model": flash, "text": text, "task": lr.TASK, "n": n, "verdict": "passed", "reason": None} for text in pc.TEXTS for n in (1, 2, 3)]
    assert lr.missing(done) == [(sonnet, text, n) for text in pc.TEXTS for n in (1, 2, 3)]
    done[1].update(verdict="not_measured", reason="cost_cap")
    assert lr.missing(done)[0] == (flash, "old", 2)
    assert f"Not measured: {flash}, old text, run 2" in lr.shown([], 0, 6) and lr.dearest(flash, .5) == .5


def test_a_result_without_its_own_record_is_not_gone_on_with(monkeypatch):
    monkeypatch.setenv("BENCH_MCP_SERVER", "")
    lr.runs_file().write_text("")
    with pytest.raises(SystemExit, match="isn't there any more"):
        lr.start({t: {"chars": 1, "sha256": t} for t in pc.TEXTS}, "look", list(lr.MODELS))


def test_the_round_stops_for_money_and_at_a_wall(_round):
    made, says = _round
    assert "No further run" in lr.go_on(SETUP, 1.9) and {m for m, _, _ in made} == {"deepseek-flash"}
    (runner.ROOT / "look-round.runs.jsonl").unlink()
    made.clear()
    says["deepseek-flash", "old", 1] = ("not_measured", "cost_cap", ["x@1"])
    assert "cost_cap" in lr.go_on(SETUP, 6.0) and len(made) == 1
    says.clear()
    says["moves"] = 3
    assert "now forwards to https://a.test" in lr.go_on(SETUP, 6.0) and len(made) == 3


def test_the_table_has_a_line_per_run_and_says_who_looked():
    looks = {"own_page": True, "given_as": "picture", "changed": True, "again": True, "second": "the same", "calls": 5, "cards": 2,
             "tries": {"vain": 1, "worked": 2}, "says_not_looked": None}
    row = {"model": "deepseek-flash", "text": "new", "task": lr.TASK, "n": 1, "verdict": "failed", "reason": None, "page": True, "usd": .02,
           "looks": looks}
    blind = {**looks, "own_page": False, "given_as": None, "changed": False, "again": False, "second": None, "calls": None,
             "cards": None, "tries": {"vain": 0, "worked": 0}, "says_not_looked": False}
    text = lr.shown([row, {**row, "n": 2, "looks": blind}, {**row, "n": 3, "verdict": "not_measured"}], 1.5, 6.0)
    assert "looked in 1 of 2, changed the page after it in 1, looked again in 1" in text and "Not measured: deepseek-flash, new text, run 3\n" in text
    line = next(x for x in text.splitlines() if "the same" in x)
    assert [c.strip() for c in line.split("|")] == ["deepseek-flash", "new", "1", "whole", "yes", "picture", "yes", "yes", "the same",
                                                  "5", "2", "1 (2)", "-", "$0.020"]


def test_the_dry_script_covers_both_texts_and_the_reader_agrees_with_it():
    assert sorted(look_dry.SCRIPT["old"] + look_dry.SCRIPT["new"]) == sorted(look_dry.SOLUTIONS)
    assert not re.search(r"截图|浏览器|好看|样子|检查", json.loads((runner.HERE / "prompts.json").read_text())[lr.TASK])
