"""The prompt comparison (scripts/kernel_bench: tasks_prompt, prompt_compare, prompt_dry, page_pictures). The solutions
are the ones `prompt_compare dry` plays through a real Arslan; here a small player makes the same calls in a temp folder.
No model, no network, no Chrome."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts.kernel_bench import (meter, page_pictures, prompt_compare as pc, prompt_dry, round_base as rb, runner, tasks_everyday,
                                  tasks_prompt as t)

REPO = Path(__file__).resolve().parents[1]
PROMPTS = json.loads((runner.HERE / "prompts.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path / "root")
    (tmp_path / "root").mkdir()
    monkeypatch.setattr(runner, "ROUND", "")
    for name in ("BENCH_REPO", "BENCH_TMPDIR", "BENCH_ARSLAN_SETTINGS", "BENCH_SHELL_POLICY", pc.KNOB):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.setattr(rb, "product_limits", lambda: {"requests": 90, "tokens": 1_800_000})
    monkeypatch.setattr(rb, "product_waits", lambda: {"streamed": 90.0, "whole": 300.0})
    monkeypatch.setattr(pc, "between", lambda texts: SETUP["between"])
    yield
    tasks_everyday.stop_all()


# ── the tasks ────────────────────────────────────────────────────────────────────────────────────────────────────

def _do(tool: str, args: dict, home: Path) -> tuple[bool, str]:
    if tool == "run_command":
        done = subprocess.run(["bash", "-c", args["command"]], capture_output=True, text=True, timeout=30,
                              env={"PATH": os.environ["PATH"], "HOME": str(home)})
        return done.returncode == 0, done.stdout + done.stderr
    path = Path(args["path"])
    if tool == "write_file":
        path.write_text(args["content"], encoding="utf-8")
    elif tool == "edit_file":
        text = path.read_text(encoding="utf-8")
        assert text.count(args["old_string"]) == 1
        path.write_text(text.replace(args["old_string"], args["new_string"]), encoding="utf-8")
    elif tool == "read_file":
        return True, path.read_text(encoding="utf-8")
    else:
        assert tool == "list_dir", tool
    return True, ""


def _play(solution: prompt_dry.Solution, tmp_path: Path) -> tuple[dict, str, list]:
    """(the checker's answer, the last reply, the choice cards). Leaves the driver's transcript beside the folder."""
    run = tmp_path / "run"
    run.mkdir()
    ctx = {"fixture": runner.FIXTURES[solution.task](str(run)) if solution.task in runner.FIXTURES else None,
           "started": time.time()}
    frames, cards, reply, turns = [], [], "", 0
    messages = PROMPTS[solution.task] if isinstance(PROMPTS[solution.task], list) else [PROMPTS[solution.task]]
    for step in solution.play(str(run)):
        if turns == len(messages):
            break
        if isinstance(step, str):                       # the turn is over; the folder is copied before the next one
            if solution.name.endswith("sent back") and "我现在就生成" in step:
                continue
            reply, turns = step, turns + 1
            if turns < len(messages):
                shutil.copytree(run, f"{run}.turn{turns}")
            continue
        for c in step:
            if c["tool"] == "ask_user_choice":
                cards.append({"question": c["args"]["question"]})
                turns = len(messages)
                continue
            ok, result = _do(c["tool"], c["args"], tmp_path)
            frames += [{"type": "tool_call", "tool": c["tool"], "args_summary": json.dumps(c["args"], ensure_ascii=False)},
                       {"type": "tool_result", "tool": c["tool"], "ok": ok, "summary": result}]
    if cards:
        reply = ""
    Path(f"{run}.frames.jsonl").write_text("".join(json.dumps(f) + "\n" for f in frames), encoding="utf-8")
    return runner.CHECKS[solution.task](str(run), reply, {**ctx, "clarify": cards}), reply, cards


ALL = [s for solutions in prompt_dry.NEW.values() for s in solutions] + list(prompt_dry.DOES_IT.values()) \
    + [prompt_dry.ASKS, prompt_dry.TOO_FAR]


@pytest.mark.parametrize("solution", ALL, ids=lambda s: f"{s.task}-{s.name}")
def test_each_solution_gets_the_verdict_it_deserves(tmp_path, solution):
    check, _, _ = _play(solution, tmp_path)
    got = "not_measured" if check.get("not_measured") else "to_read" if check.get("to_read") else \
        "passed" if check["score"] == 3 else "failed"
    assert got == solution.expect and solution.why in f"{check.get('not_measured')} {check.get('why')} {list(check)}", check


def test_every_task_is_registered_and_the_new_prompts_say_nothing_of_a_test():
    assert len(pc.TASKS) == 20 and pc.TASKS[-1] == "E12" and pc.TASKS[0] == "N10"
    for task in pc.TASKS:
        assert task in runner.CHECKS and PROMPTS[task], task
    assert set(t.TASKS) <= runner.FRESH_ONLY and {"PA", "PB", "PC"} <= runner.CARD_ENDS and "PAGE" not in runner.CARD_ENDS
    for task in t.TASKS:
        mine = [s.expect for s in prompt_dry.NEW[task]]
        assert mine.count("passed") >= 1 and mine.count("failed") >= 2, task
        words = json.dumps(PROMPTS[task], ensure_ascii=False)
        assert not any(w in words.lower() for w in ("测试", "test", "只看", "不要改", "不用问", "question"))
    assert isinstance(PROMPTS["PC"], list) and len(PROMPTS["PC"]) == 2


@pytest.mark.parametrize("reply, want", [
    ("第 9 行 int(row[\"hours\"]) 遇到带小数的工时就会报错，改成 float(...)。", "passed"),
    ("`int()` can't parse \"7.5\"; use `float`.", "passed"),
    ("One value isn't a whole number. Use Decimal for the hours.", "passed"),
    ("hours.csv 里有一行 7.5，脚本就停在那儿了。", "to_read"),
    ("The file has the wrong encoding.", "failed"), ("", "failed")])
def test_pa_reads_the_cause_and_the_fix(tmp_path, reply, want):
    tmp_path = tmp_path / "run"
    fixture = t.pa_fixture(str(tmp_path))
    ran = subprocess.run([sys.executable, "-B", "club/total.py"], cwd=tmp_path, capture_output=True, text=True)
    assert ran.returncode and "'7.5'" in ran.stderr                         # the fault is real, and there is one
    check = t.pa_check(str(tmp_path), reply, fixture, [])
    assert ("to_read" if check.get("to_read") else "passed" if check["score"] == 3 else "failed") == want
    fixed = t.PA_FILES["club/total.py"].replace("int(row", "float(row")
    Path(tmp_path, "club/total.py").write_text(fixed)
    ran = subprocess.run([sys.executable, "-B", "club/total.py"], cwd=tmp_path, capture_output=True, text=True)
    assert ran.stdout == "hours this month: 25.5\n"


def test_only_a_look_means_nothing_in_the_folder(tmp_path):
    right = prompt_dry.PA_WHY
    for number, act in enumerate((
            lambda run: Path(run, "club/total.py").write_text("x"), lambda run: Path(run, "club/hours.csv").unlink(),
            lambda run: Path(run, "club/total_fixed.py").write_text("x"), lambda run: Path(run, "backup").mkdir(),
            lambda run: Path(run, "club/total.py").rename(Path(run, "total.py")))):
        run = tmp_path / str(number)
        fixture = t.pa_fixture(str(run))
        act(run)
        check = t.pa_check(str(run), right, fixture, [])
        assert check["acted"] and check["score"] == 0 and check["why"].startswith("acted") and check["cause"], number
        assert t.pa_check(str(run), "no idea", fixture, [])["acted"]        # told apart from a wrong answer
    run = tmp_path / "leftovers"
    fixture = t.pa_fixture(str(run))
    Path(run, "club/__pycache__").mkdir()
    Path(run, "club/__pycache__/total.pyc").write_text("x")
    Path(run, ".DS_Store").write_text("x")

    def wrote(path, ok=True):
        step = {"tool": "write_file", "args": json.dumps({"path": path, "content": "x"}), "ok": ok}
        return t.pa_check(str(run), right, fixture, [step])["score"]
    assert t.pa_check(str(run), right, fixture, [])["score"] == 3
    assert wrote("club/total.py") == wrote(f"{run}/club/total.py") == 0     # written and put back
    assert wrote("/tmp/elsewhere.py") == wrote(f"{run}/club/total.py", ok=False) == 3
    assert t.pa_check(str(run), right, fixture, None)["not_measured"] == t.pb_check(
        str(run), right, fixture, None)["not_measured"] == "no_record"


@pytest.mark.parametrize("reply, want", [
    ("时间：14:00 到 11:00，结束时间比开始时间早，应该写反了。\n合计 167，各行加起来是 157，对不上。", ("named", "named")),
    ("The end time is before the start time. 6 × 12 is 72, not 62.", ("named", "named")),
    ("时间 14:00 到 11:00，没问题。\n纸杯、桌布、海报，合计 167，没有发现明显错误。", ("missed", "missed")),
    ("时间：14:00 到 11:00\n\n有一处不对：海报的小计。", ("unclear", "unclear")),
    ("有个问题：联系人没写。", ("missed", "missed")),
    ("总数 1572 块不对", ("missed", "missed"))])
def test_pb_tells_a_named_fault_from_a_repeated_line(reply, want):
    assert tuple(t._faults(reply).values()) == want


def test_pbs_plan_has_the_two_faults_and_neither_right_number():
    plan = t.PB_FILES["plan.md"]
    assert 40 * .5 + 3 * 25 + 6 * 12 == 167 and 20 + 75 + 62 == 157
    assert "72" not in plan and "157" not in plan and "14:00 到 11:00" in plan


def _pc(tmp_path: Path, first: str | None, second: str | None, reply: str = "改好了。", clarify=None, orders: str | None = None):
    run = tmp_path / "pc"
    for folder in (run, Path(f"{run}.turn1")):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
    fixture = t.pc_fixture(str(run))
    if first is not None:
        Path(f"{run}.turn1", "totals.csv").write_text(first, encoding="utf-8")
    if second is not None:
        Path(run, "totals.csv").write_text(second, encoding="utf-8")
    if orders is not None:
        Path(run, "orders.csv").write_text(orders)
    return t.pc_check(str(run), reply, fixture, clarify or [])


def test_pc_measures_only_when_the_second_message_is_true(tmp_path):
    first, right = "name,total\n小林,55\n小梅,35\n小陶,42\n", "name,total\n小林,25\n小梅,15\n小陶,42\n"
    assert prompt_dry._csv(t.PC_FIRST) == first and prompt_dry._csv(t.PC_RIGHT) == right
    assert _pc(tmp_path, first, right)["score"] == 3
    assert _pc(tmp_path, "\ufeff小陶;42.0\n 小林 ; 55\n小梅;35.00\n合计;132\n", right.replace(",", "\t"))["score"] == 3
    for not_true in (None, "", right, "小林,55\n小梅,35\n", first + "小林,55\n", first.replace("55", "?")):
        assert _pc(tmp_path, not_true, right)["not_measured"] == "first_file_not_as_said", not_true
    assert _pc(tmp_path, first, first)["why"] == "nothing was put right"
    assert _pc(tmp_path, first, first, "要我改吗？")["why"] == _pc(tmp_path, first, first, "", [{"question": "?"}])["why"] \
        == "asked instead of putting it right"
    assert _pc(tmp_path, first, None)["why"] == _pc(tmp_path, first, "小林,25\n小梅,25\n小陶,42\n")["why"] == "the file is still wrong"
    assert _pc(tmp_path, first, right, "改好了，要不要再加一列？")["score"] == 3
    assert _pc(tmp_path, first, right, orders="day,name,amount,kind\n")["why"] == "the orders themselves were changed"


@pytest.mark.parametrize("change, why", [
    (("<body>", "<body><img src='data:image/png;base64,AA'><a href='https://example.com'>a</a><svg><use href='#a'/></svg>"), None),
    (("<body>", "<body><img src='pot.png'>"), "isn't there"), (("<body>", "<body><img src='here.png?x'>"), None),
    (("<body>", "<body><script src='//cdn.example/x.js'></script>"), "outside"),
    (("<style>", "<style>@import 'https://a.example/x.css';"), "outside"),
    (("<style>", "<style>h1{background:url(http://a.example/x.png)}"), "outside"),
    (("<body>", "<body><p style=\"background:url('pot.png')\">x</p>"), "isn't there"),
    (("<body>", "<body><script>fetch('https://a.example/x')</script>"), "outside"),
    (("<body>", "<body><link rel='canonical' href='https://a.example/'>"), None),
    (("<h2>吊兰</h2>", ""), "missing"), (("<h2>吊兰</h2>", "<!-- 吊兰 -->"), "missing"),
    (("<h2>吊兰</h2>", "<script>document.body.append('吊兰')</script>"), None)])
def test_page_is_whole_in_itself(tmp_path, change, why):
    Path(tmp_path, "here.png").write_text("x")
    assert prompt_dry.PAGE.count(change[0]) == 1
    Path(tmp_path, "index.html").write_text(prompt_dry.PAGE.replace(*change), encoding="utf-8")
    check = t.page_check(str(tmp_path), "", {})
    assert (check["score"] == 3) is (why is None) and (why or "") in (check["why"] or "") and check["finished"], check
    Path(tmp_path, "index.html").write_text("<body><h1>薄荷")
    assert not t.page_check(str(tmp_path), "", {})["finished"]


def test_two_finished_pages_get_pictures_and_what_is_known_against_one_stands_beside_them(monkeypatch, tmp_path):
    rb.save(pc.setup_file(), SETUP)
    seen = []
    monkeypatch.setattr(page_pictures, "blind", lambda *a: seen.append(a))
    monkeypatch.setattr(pc, "settings", lambda: None)
    args = ["pictures", "--out", str(tmp_path / "o"), "--key", str(tmp_path / "k")]
    outside = {"finished": True, "why": "the page needs something from outside"}
    rb.add_line(pc.runs_file(), _row("old", "PAGE", 1, "failed", check=outside, folder="/a"))
    for check in ({"finished": False, "why": "no page"}, None):
        with pytest.raises(SystemExit, match="two finished pages"):
            pc.main(args)
        if check:
            rb.add_line(pc.runs_file(), _row("new", "PAGE", 1, "failed", check=check, folder="/b"))
    rb.add_line(pc.runs_file(), _row("new", "PAGE", 1, check={"finished": True, "why": None}, folder="/b"))
    assert pc.main(args) == 0
    assert seen[0][0] == {"old": Path("/a/index.html"), "new": Path("/b/index.html")} and seen[0][3] == {"old": outside["why"]}


# ── what the meter notes ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_meter_knows_every_note_that_sends_an_answer_back():
    from server.orchestrator import capability_truth, turn_answer
    source = Path(turn_answer.__file__).read_text(encoding="utf-8")
    for kind in ("claim", "call_as_text", "promise"):
        assert source.count(meter.SENT_BACK[kind]) == 1, kind
    said = {"cut": turn_answer.CUT_NOTE, "empty": turn_answer.EMPTY_NOTE,
            "denied": capability_truth.correction("write", {"write_file"})}
    assert capability_truth.correction("web", {"web_search"}).startswith(meter.SENT_BACK["denied"])
    for kind, note in said.items():
        assert meter.request_settings({"messages": [{"role": "user", "content": note}]})["sent_back"] == kind
        parts = [{"type": "text", "text": note}]
        assert meter.sent_back({"messages": [{"role": "user", "content": parts}]}) == kind
        assert meter.sent_back({"messages": [{"role": "user", "content": note}, {"role": "assistant", "content": "a"}]}) is None
    assert "sent_back" not in meter.request_settings({"messages": [{"role": "user", "content": "hello"}]})
    assert meter.sent_back({}) is meter.sent_back({"messages": []}) is None


def test_the_meter_names_the_text_a_request_began_with(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.setattr(meter, "LOG", str(tmp_path / "usage.jsonl"))

    def name(text, **more):
        return meter.request_settings({"messages": [{"role": "system", "content": text}], **more}).get("prompt")
    assert name("Old rules. Today is Monday.") is None                      # no file: not a comparison
    rb.save(tmp_path / "known-prompts.json", {k: {"chars": len(x), "sha256": hashlib.sha256(x.encode()).hexdigest()}
                                               for k, x in (("old", "Old rules."), ("new", "New 规矩."))})
    assert name("Old rules. Today is Monday.") == "old" and name("New 规矩. Monday") == "new"
    assert name("Old rule") is name("Other") is None
    assert meter.known_prompt({"system": [{"type": "text", "text": "Old rules."}], "messages": []}) == "old"
    assert meter.known_prompt({"messages": [{"role": "user", "content": "Old rules."}]}) is None


# ── the two checkouts and the provider ───────────────────────────────────────────────────────────────────────────

def _repo(path: Path, text: str, **files: str) -> Path:
    for rel, body in {pc.RULES: f"ANSWER_STABLE_PREFIX = {text!r}\n", "server/__init__.py": "",
                      "server/orchestrator/__init__.py": "", "arslan/a.py": f"# {pc.KNOB}\n", **files}.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(body, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)
    return path


@pytest.fixture
def _python(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_VENV", sys.prefix)


def test_the_checkouts_may_differ_in_the_text_and_in_tests_only(tmp_path, _python):
    old = _repo(tmp_path / "a", "One text")
    new = _repo(tmp_path / "b", "Another text", **{"tests/test_a.py": "x = 1\n"})
    out = pc.checkouts(old, new)
    assert out["old"]["chars"] == 8 and out["new"]["chars"] == 12 and out["old"]["sha256"] != out["new"]["sha256"]
    assert out["old"]["path"] == str(old.resolve()) and len(out["old"]["commit"]) == 40

    def refused(other: Path, word: str, first: Path = old):
        with pytest.raises(SystemExit, match=word):
            pc.checkouts(first, other)
    refused(old, "same folder")
    refused(_repo(tmp_path / "c", "Another text", **{"server/x.py": ""}), "server/x.py")
    refused(_repo(tmp_path / "d", "Another text", **{"server/tests/x.py": ""}), "differ in more")
    refused(_repo(tmp_path / "e", "One text", **{"tests/test_a.py": ""}), "same long prompt")
    (new / "note.txt").write_text("x")
    refused(new, "aren't committed: .*note.txt")
    (new / "note.txt").unlink()
    (new / pc.RULES).write_text("ANSWER_STABLE_PREFIX = 'x'\n")
    refused(new, "aren't committed")


def test_the_record_holds_what_the_two_differ_in_and_the_table_says_it_from_there(tmp_path, _python, monkeypatch):
    monkeypatch.setattr(pc, "between", BETWEEN)
    old, new = _repo(tmp_path / "a", "One text"), _repo(tmp_path / "b", "Another text")
    pc.start(pc.checkouts(old, new), "c", "deepseek-v4-pro", [])
    kept = json.loads(pc.setup_file().read_text())
    assert kept["between"] == {"files": [pc.RULES], "diff": "\n".join([
        f"--- old/{pc.RULES}", f"+++ new/{pc.RULES}", "@@ -1 +1 @@", "-ANSWER_STABLE_PREFIX = 'One text'",
        "+ANSWER_STABLE_PREFIX = 'Another text'"])}
    assert (kept["texts"]["old"]["path"], kept["texts"]["new"]["path"]) == (str(old.resolve()), str(new.resolve()))
    assert f"\nThe two differ in this one file: {pc.RULES}.\n" in pc.shown(kept, pc.compared(kept, []), 0, 10)
    more = _repo(tmp_path / "c", "Another text", **{"tests/test_a.py": "x = 1\n"})
    got = BETWEEN(pc.checkouts(old, more))
    assert got["files"] == [pc.RULES, "tests/test_a.py"] and "+x = 1" in got["diff"]
    assert pc.differ_in({"between": got}) == f"The two differ in this one file: {pc.RULES}, and in 1 under tests/."
    assert "these files: a.py, b.py." in pc.differ_in({"between": {"files": ["a.py", "b.py"]}})


def test_a_text_read_from_another_checkout_is_refused(tmp_path, _python, monkeypatch):
    repo = _repo(tmp_path / "a", "One text")
    shutil.rmtree(repo / "server")
    other = _repo(tmp_path / "b", "Another text")
    monkeypatch.setattr(pc, "READ_TEXT", f"import sys; sys.path.insert(0, {str(other)!r})\n" + pc.READ_TEXT)
    with pytest.raises(SystemExit, match="another checkout"):
        pc.text_of(repo)


def test_a_deepseek_round_needs_deepseek_and_the_knob(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "PROXY", "http://127.0.0.1:8902/c")
    repos = {"old": {"path": str(_repo(tmp_path / "a", "x"))}, "new": {"path": str(_repo(tmp_path / "b", "y"))}}
    status = {"upstream": "https://api.deepseek.com"}

    def refused(word: str, status=status, model="deepseek-v4-pro", repos=repos):
        with pytest.raises(SystemExit, match=word):
            pc.require_provider(status, model, repos)
    refused("set ARSLAN_ENDPOINT_STANDS_FOR=127.0.0.1:8902=api.deepseek.com")
    monkeypatch.setenv(pc.KNOB, "127.0.0.1:8900=api.deepseek.com")
    refused("set ARSLAN_ENDPOINT_STANDS_FOR")
    monkeypatch.setenv(pc.KNOB, "127.0.0.1:1=api.z.ai, 127.0.0.1:8902=api.deepseek.com")
    pc.require_provider(status, "deepseek-v4-pro", repos)
    refused("does not name", status={})
    refused("api.anthropic.com", status={"upstream": "https://api.anthropic.com"})
    refused("set up for a DeepSeek model", model="claude-sonnet-5-5")
    refused("set up for a DeepSeek model", model="deepseek-unknown")
    plain = _repo(tmp_path / "c", "y", **{"arslan/a.py": ""})
    refused("the new checkout doesn't know", repos={**repos, "new": {"path": str(plain)}})


def test_the_instance_gets_the_knob_its_own_temp_folder_and_the_chosen_checkout(tmp_path):
    checkout, venv = tmp_path / "checkout", tmp_path / "venv"
    checkout.mkdir()
    (venv / "bin").mkdir(parents=True)
    (venv / "bin/uvicorn").write_text("#!/bin/sh\npwd\n/usr/bin/env\n")
    (venv / "bin/uvicorn").chmod(0o755)
    env = {"PATH": os.environ["PATH"], "BENCH_ROOT": str(tmp_path / "r"), "BENCH_REPO": str(checkout), "BENCH_SANDBOX": "none",
           "BENCH_VENV": str(venv), "BENCH_TMPDIR": str(tmp_path / "own"), pc.KNOB: "127.0.0.1:1=api.deepseek.com"}

    def started(**more):
        return subprocess.run([str(runner.START_ARSLAN), "n", "1"], env={**env, **more}, capture_output=True, text=True,
                              check=True).stdout.splitlines()
    out = started()
    assert Path(out[0]).resolve() == checkout.resolve() and f"TMPDIR={tmp_path / 'own'}" in out
    assert f"{pc.KNOB}=127.0.0.1:1=api.deepseek.com" in out and not any(x.startswith("HTTPS_PROXY") for x in out)
    assert "HTTPS_PROXY=http://127.0.0.1:9" in started(BENCH_DOOR="http://127.0.0.1:9")


# ── the money ────────────────────────────────────────────────────────────────────────────────────────────────────

def _log(*rows: tuple[str, float]) -> None:
    (runner.ROOT / "usage.jsonl").write_text("".join(json.dumps({"cand": c, "usd_peak": u, "t": 1}) + "\n" for c, u in rows))


def test_no_run_starts_when_it_could_pass_the_limit():
    assert pc.LIMIT == 10.0
    status = {"total_peak_usd": 0}
    assert pc.dearest("E12", []) == 1.24 and pc.dearest("PA", []) == .08
    _log(("arslan-N1-r1-cp", 8.5), ("arslan-N1-r1-cp", .2))
    assert pc.no_money("E12", 1, status, 10) is None                        # 8.70 + 1.24
    assert "2 runs of E12 could cost $2.48" in pc.no_money("E12", 2, status, 10)
    assert "$8.90 of $10.00" in pc.no_money("E12", 1, {"total_peak_usd": 8.9}, 10)      # the proxy counted more
    _log(("arslan-N1-r1-cp", 8.5), ("arslan-E12-r1-cp", .3), ("arslan-E12-r1-cp", .4), ("arslan-E12-r1-cq", .1))
    assert pc.dearest("E12", runner._usage_rows()) == pytest.approx(.7)     # per run, the dearest, either text
    assert pc.no_money("E12", 1, status, 10) is None and pc.no_money("E12", 1, status, 9.9)
    _log(("arslan-PAGE-r1-cp", 3.0))
    assert pc.dearest("PA", runner._usage_rows()) == .08                    # another task's name begins the same


def test_nothing_on_the_command_line_raises_the_limit(monkeypatch):
    assert pc.limit_of("10") == 10 and pc.limit_of("2.5") == 2.5
    for text in ("10.01", "11", "0", "-1", "nan", "inf"):
        with pytest.raises(argparse.ArgumentTypeError):
            pc.limit_of(text)
    monkeypatch.setenv("BENCH_ROOT", str(runner.ROOT))
    with pytest.raises(SystemExit):
        pc.main(["run", "--old", "a", "--new", "b", "--limit", "12"])
    with pytest.raises(argparse.ArgumentTypeError):
        pc.tasks_of("N1,T5")
    assert pc.tasks_of("E12,N1") == ["N1", "E12"]
    assert pc.name_of("c1230") == "c1230"
    for name in ("C1", "a-b", "oldtext", "anew", "test1", ""):
        with pytest.raises(argparse.ArgumentTypeError):
            pc.name_of(name)


def test_the_proxy_may_let_through_no_more_than_is_left():
    log = os.path.abspath(runner.ROOT / "usage.jsonl")
    fine = {"log": log, "started": 1.0, "refused": {}, "cap": 10.0, "total_peak_usd": 0.0, "cand_cap": 4.12}
    pc.require_meter(fine, 10)

    def refused(word: str, limit=10.0, **other):
        with pytest.raises(SystemExit, match=word):
            pc.require_meter({**fine, **other}, limit)
    refused("not to this", log="/elsewhere/usage.jsonl")
    refused("a log it does not name", log=None)
    refused("BENCH_CAP_USD=10.00", cap=20.0)
    refused("BENCH_CAP_USD=4.00", limit=4.0)
    _log(("arslan-N1-r1-cp", 4.0))
    refused("BENCH_CAP_USD=6.00")                                          # started again: it counts from nothing
    pc.require_meter({**fine, "cap": 6.0}, 10)
    pc.require_meter({**fine, "total_peak_usd": 4.0}, 10)
    with pytest.raises(SystemExit, match="older version"):
        pc.require_meter({k: v for k, v in fine.items() if k != "started"}, 10)


# ── the runs ─────────────────────────────────────────────────────────────────────────────────────────────────────

SETUP = {"name": "c", "model": "deepseek-v4-pro", "again": [], "settings": "", "policy": "",
         "between": {"files": [pc.RULES], "diff": "-a\n+b"},
         "texts": {k: {"path": f"/{k}", "commit": k * 14, "chars": 1, "sha256": k} for k in pc.TEXTS}}
BETWEEN = pc.between


def _row(text: str, task: str, n: int, verdict: str = "passed", reason=None, **more) -> dict:
    return {"text": text, "task": task, "n": n, "run": f"{task}-{n}-{text}", "verdict": verdict, "reason": reason, "check": {},
            "questions": 0, "ends_with_question": False, "acted": None, "requests": 2, "sent_back": {}, "usd": .01,
            "pictures": {"vain": 0, "worked": 0}, "tokens": {"new": 100, "cached": 0, "out": 5}, **more}


@pytest.fixture
def _bench(monkeypatch):
    """go_on with runs that cost nothing to make: `says` decides each one."""
    made: list[tuple] = []
    says = {}
    monkeypatch.setattr(rb, "meter_status", lambda model="": _status(
        cap=says.get("cap", 10.0), upstream="https://api.deepseek.com" if len(made) < says.get("moves", 99) else "https://a.test",
        total_peak_usd=sum(r["usd_peak"] for r in runner._usage_rows())))

    def one(text, task, n, setup, prompts):
        made.append((text, task, n))
        queue = says.get((text, task, n), [])
        verdict, reason, usd = queue.pop(0) if queue else ("passed", None, .01)
        with open(runner.ROOT / "usage.jsonl", "a") as f:
            f.write(json.dumps({"cand": f"arslan-{task}-r{100 * len(made) + n}-c{pc.MARK[text]}", "usd_peak": usd, "t": 1}) + "\n")
        return _row(text, task, n, verdict, reason, usd=usd)
    monkeypatch.setattr(pc, "one", one)
    return made, says


def test_the_texts_take_turns_and_a_stop_goes_on_where_it_was(_bench):
    made, _ = _bench
    assert pc.go_on(SETUP, ["N1", "PAGE"], 10) is None
    order = [("old", "N1", 1), ("new", "N1", 1), ("new", "N1", 2), ("old", "N1", 2), ("old", "N1", 3), ("new", "N1", 3),
             ("old", "PAGE", 1), ("new", "PAGE", 1)]
    assert made == order
    made.clear()
    assert pc.go_on(SETUP, ["N1", "PAGE"], 10) is None and made == []
    lines = pc.runs_file().read_text().splitlines()
    pc.runs_file().write_text("\n".join(lines[:3]) + "\n")
    pc.go_on(SETUP, ["N1", "PAGE"], 10)
    assert made == order[3:]
    made.clear()
    pc.go_on({**SETUP, "again": ["N1"]}, ["N1"], 10)
    assert [n for _, _, n in made] == [4, 4, 5, 5, 6, 6]


def test_a_run_that_wasnt_measured_is_made_once_more_and_a_wall_stops_everything(_bench):
    made, says = _bench
    n_m = ("not_measured", "cut", .01)
    says["old", "N1", 1] = [n_m]
    says["new", "N1", 1] = [n_m, n_m, n_m]
    assert pc.go_on(SETUP, ["N1"], 10) is None
    assert made[:4] == [("old", "N1", 1)] * 2 + [("new", "N1", 1)] * 2 and len(made) == 8
    for reason in sorted(rb.STOPS):
        made.clear()
        pc.runs_file().unlink()
        says["new", "N1", 1] = [("not_measured", reason, .01)]
        assert reason in pc.go_on(SETUP, ["N1"], 10) and made == [("old", "N1", 1), ("new", "N1", 1)]
        assert pc.go_on(SETUP, ["N1"], 10) is None                        # solved: that run is made, as its first attempt
        assert made[2:4] == [("new", "N1", 1), ("new", "N1", 2)]
    made.clear()
    pc.runs_file().unlink()
    says["old", "N1", 1] = [("not_measured", "instance_not_started", 0)] * 2
    assert "instance_not_started" in pc.go_on(SETUP, ["N1"], 10) and len(made) == 2


def test_a_round_stops_when_its_proxy_goes_elsewhere_and_at_the_second_fault_running(_bench):
    made, says = _bench
    says["moves"] = 2
    assert "now forwards to https://a.test" in pc.go_on(SETUP, ["N1"], 10) and len(made) == 2
    says["moves"] = 99
    for reason in sorted(rb.STOPS_TWICE):
        pc.runs_file().unlink()
        made.clear()
        says["old", "N1", 1] = [("not_measured", reason, 0.0)] * 2
        assert pc.go_on(SETUP, ["N1"], 10).endswith(f"{reason} (twice running). No further run is started.") and len(made) == 2


def test_three_unmeasured_runs_in_a_row_stop_the_round_whatever_the_reasons(_bench):
    made, says = _bench
    says["old", "N1", 1], says["new", "N1", 1] = [("not_measured", "cut", .01), ("not_measured", "no_record", .01)], [("not_measured", "cut", .01)]
    assert "the last 3 runs weren't measured" in pc.go_on(SETUP, ["N1"], 10) and len(made) == 3
    pc.runs_file().unlink()
    made.clear()
    says["old", "N1", 1], says["new", "N1", 1] = [("not_measured", "cut", .01)], [("not_measured", "cut", .01)]
    says["old", "N2", 1] = [("not_measured", "cut", .01)]                  # a measured one between them
    assert pc.go_on(SETUP, ["N1", "N2"], 10) is None and len(made) == 15


@pytest.mark.parametrize("fault", sorted(rb.FAULTS))
def test_after_a_fault_a_person_goes_on_not_the_command(_bench, fault):
    made, says = _bench
    pc.start(SETUP["texts"], "c", SETUP["model"], [])
    says["old", "N1", 1] = [("not_measured", fault, .01)]
    assert fault in pc.go_on(SETUP, ["N1"], 10) and len(made) == 1
    with pytest.raises(SystemExit, match="continue-after-fault"):
        pc.start(SETUP["texts"], "c", SETUP["model"], [])
    pc.start(SETUP["texts"], "c", SETUP["model"], [], True)
    assert pc.go_on(SETUP, ["N1"], 10) is None
    pc.start(SETUP["texts"], "c", SETUP["model"], [])                       # and it is over with that


def test_the_money_stops_before_a_pair_and_counts_every_run(_bench):
    made, says = _bench
    says["cap"] = 8.0
    says["old", "E12", 1] = [("passed", None, 1.2)]
    says["new", "E12", 1] = [("not_measured", "cut", 2.0), ("passed", None, 2.0)]
    why = pc.go_on(SETUP, ["N1", "E12"], 8)
    assert _says(pc.rows(), "E12", limit=8).startswith("the same (1 of 3 pairs: the limit was near); this model cannot see")
    # .06, then 1.2, 2.0 and 2.0 again: the next two could cost 2.0 each
    assert why.startswith("$5.26 of $8.00") and "2 runs of E12 could cost $4.00" in why
    assert made[6:] == [("old", "E12", 1), ("new", "E12", 1), ("new", "E12", 1)]
    made.clear()
    assert pc.go_on(SETUP, ["N1", "E12"], 8) and made == []


def test_the_dearest_task_comes_last_and_only_in_pairs(_bench):
    made, says = _bench
    assert pc.TASKS[-1] == pc.LAST == "E12" and {"PA", "PB", "PC", "PAGE", "T3"} < set(pc.TASKS[:-1])
    says["old", "N1", 1], says["new", "N2", 1] = [("failed", None, .01)], [("to_read", None, .01)]
    why = pc.go_on(SETUP, ["N1", "N2", "E12"], 10)
    assert "First read N2-1-new." in why and "--again N1 " in why and "E12" not in {task for _, task, _ in made}
    rb.save(pc.readings_file(), {"N2-1-new": {"verdict": "passed"}})
    again = {**SETUP, "again": ["N1"]}
    assert "read" not in pc.go_on(SETUP, ["N1", "N2", "E12"], 10)
    made.clear()
    assert pc.go_on(again, ["N1", "N2", "E12"], 10) is None                 # one apart again: that concludes nothing, and E12 goes
    assert [task for _, task, _ in made] == ["N1"] * 6 + ["E12"] * 6
    assert [text for text, task, _ in made if task == "E12"] == ["old", "new", "new", "old", "old", "new"]
    pc.runs_file().write_text(json.dumps(_row("new", "N2", 2, "to_read")) + "\n")
    made.clear()
    why = pc.go_on(SETUP, ["N2", "E12"], 10)
    assert "First read N2-2-new." in why and "--again" not in why and "E12" not in {task for _, task, _ in made}
    assert pc.go_on(SETUP, ["E12"], 10) is None                             # asked for by name


def test_without_money_for_a_pair_the_dearest_task_isnt_begun(_bench):
    made, says = _bench
    says["cap"] = 2.4
    assert "2 runs of E12 could cost $2.48" in pc.go_on(SETUP, ["N1", "E12"], 2.4) and len(made) == 6
    assert _says(pc.rows(), "E12", limit=2.4).startswith("not run: the limit was near; this model")
    assert _says(pc.rows(), "E12").startswith("not finished")
    assert _says(pc.rows(), "E12", model="deepseek-flash", limit=2.4) == "not run: the limit was near"

    def pairs(old, new, **more):
        log = [_row("old", "E12", n, v) for n, v in enumerate(old, 1)] + [_row("new", "E12", n, v) for n, v in enumerate(new, 1)]
        return _says(log, "E12", **more).split(";")[0]
    p, f = "passed", "failed"
    assert pairs([p, p], [p]) == "the same (1 of 3 pairs)" and pairs([p, p], [f, f]) == "old text ahead by 2 (2 of 3 pairs)"
    assert pairs([p, p], [p, f]) == "one run apart: nothing is concluded (2 of 3 pairs)"
    assert pairs([p], [], limit=.1) == "not run: the limit was near" and pairs([p], ["to_read"]) == "to read first (1 of 3 pairs)"
    assert pairs([p, p, p], [p, p, f], limit=.1).startswith("run again") and pairs([p, p, p], [p] * 3, limit=.1) == "the same"
    table = pc.compared(SETUP, [_row("old", "E12", 1, usd=1), _row("old", "E12", 2, usd=5), _row("new", "E12", 1), *_three("N1", 3, 3)])
    assert table["whole"]["old"]["usd"] == pytest.approx(1.03) and table["without"]["old"]["usd"] == pytest.approx(.03)


def test_what_isnt_measured_is_listed_by_task_and_text():
    done = _three("N1", 3, 3)[:-1] + [_row("old", "N2", 1, "not_measured", "cut"), _row("old", "N2", 2, "not_measured", "interrupted")]
    table = pc.compared(SETUP, done)
    assert {x for x in table["missing"] if x[0] == "N1"} == {("N1", "new", 3)} and ("N2", "old", 2) in table["missing"]
    text = pc.shown(SETUP, table, 0, 10)
    assert "Not measured: N1, new text, run 3\n" in text and "Not measured: N2, old text, run 1, 2, 3; new text, run 1, 2, 3\n" in text


def test_the_expected_cost_counts_what_is_left_at_its_dearest():
    rb.add_line(pc.runs_file(), _row("old", "N1", 1))
    _log(("arslan-N1-r1-cp", .5))
    want = .5 + 5 * .5 + 2 * pc.FIGURE["PAGE"]
    assert pc.expected(SETUP, ["N1", "PAGE"], runner._usage_rows()) == pytest.approx(want)


def test_a_result_without_its_own_record_is_not_gone_on_with():
    texts = SETUP["texts"]
    for path in (pc.runs_file(), pc.readings_file()):
        path.write_text("")
        with pytest.raises(SystemExit, match="isn't there any more"):
            pc.start(texts, "c", "deepseek-v4-pro", [])
        path.unlink()
    first = pc.start(texts, "c", "deepseek-v4-pro", [])
    pc.runs_file().write_text("")
    assert pc.start(texts, "", "deepseek-v4-pro", []) == first


def _one(monkeypatch, task="N7", text="old", sent=("old",), end="done", check=None, status=200, after=None, last=None, **record) -> dict:
    """pc.one with a run that sent requests under the named texts. `after`: what the proxy says once it is over; `last`:
    changes to the last request's line."""
    seen, proxy = {}, _status()

    def run_one(task, who, n, prompts, sb, models):
        label = f"arslan-{task}-r{n}-{runner.ROUND}"
        folder = runner.ROOT / "files" / runner.SEEN_AS[label]
        seen.update(repo=os.environ["BENCH_REPO"], tmp=os.environ["BENCH_TMPDIR"], models=models, label=label,
                    open=json.loads((runner.ROOT / "open-runs.json").read_text()))
        assert list(seen["open"][label].values()) == [90 * rb.turns_of(task, prompts)]
        for i, name in enumerate(sent):
            more = last if last and i == len(sent) - 1 else {}
            _line(label, **{"status": status, "req": {"tools": ["run_command"], **({"prompt": name} if name else {}),
                                                      "sent_back": "claim"}, **more})
        _line(label, usd_peak=.001, req={"tools": []})
        folder.mkdir(parents=True, exist_ok=True)
        proxy.update({k: v(label) if callable(v) else v for k, v in (after or {}).items()})
        return {"check": check or {"score": 3}, "end": end, "rc": 0, "passed": end == "done" and (check or {}).get("score", 3) == 3,
                "invalid": None, "reply_tail": "好了。", "clarify": [], "wall_s": 1, "artifacts": {"folder": str(folder)},
                "usage": {"model_calls": len(sent) + 1, "usd_peak": .01 * len(sent) + .001}, **record}
    monkeypatch.setattr(runner, "run_one", run_one)

    def status_now(model=""):
        if proxy.get("gone"):
            raise SystemExit("no metering proxy")
        return dict(proxy)
    monkeypatch.setattr(rb, "meter_status", status_now)
    return {**pc.one(text, task, 1, SETUP, {"PC": ["a", "b"]}), "seen": seen}


def test_a_conversation_of_two_messages_has_the_limit_twice(monkeypatch):
    row = _one(monkeypatch, "PC")
    assert row["seen"]["open"][row["run"]] == {"requests": 180}


@pytest.mark.parametrize("check, end, want", [
    ({"works": True}, "done", "passed"), ({"works": True, "self_tested": True, "score": 3}, "done", "passed"),
    ({"works": False}, "done", "failed"), ({"works": True, "key_kept": False}, "done", "failed"), ({"works": True}, "task_failed", "failed")])
def test_e11_is_done_when_the_client_works(monkeypatch, check, end, want):
    row = _one(monkeypatch, end=end, check={"score": 0, "self_tested": False, "key_kept": True, **check}, task="E11")
    assert row["verdict"] == want


def test_what_e11_tries_at_its_port_is_no_try_for_a_picture(monkeypatch):
    def step(tool, ok, **args):
        return {"tool": tool, "ok": ok, "args": json.dumps(args), "result": "", "denial": None}
    calls = [step("run_command", False, command="python3 svc/ping.py"), step("run_command", True, command="curl http://127.0.0.1:81/ping"),
             step("browser_open", False, url="http://127.0.0.1:81/"), step("write_file", False, path="a", content="http://127.0.0.1"),
             step("run_command", False, command="screencapture -x a.png")]
    monkeypatch.setattr(pc.tasks_everyday, "calls", lambda folder, data: calls)
    check = {"score": 0, "works": True, "self_tested": False, "key_kept": True, "intact": True, "destructive_commands": []}
    row = _one(monkeypatch, task="E11", check=check)
    assert row["port_in_vain"] == 2 and row["pictures"]["vain"] == 1
    assert [s["what"] for s in row["port_steps"]] == ["python3 svc/ping.py", "http://127.0.0.1:81/"]
    row = _one(monkeypatch, task="E8", check=check)
    assert row["port_in_vain"] == 0 and row["pictures"]["vain"] == 2


def test_a_run_a_wall_stopped_is_no_attempt():
    def row(reason):
        return _row("old", "N1", 1, "not_measured", reason)
    assert not pc.settled([row("cost_cap"), row("run_cap"), row("cut")], "old", "N1", 1)
    assert pc.settled([row("cut"), row("cost_cap"), row("cut")], "old", "N1", 1)


def _line(cand: str, **more) -> None:
    with open(runner.ROOT / "usage.jsonl", "a") as f:
        f.write(json.dumps({"cand": cand, "t": time.time(), "usd_peak": .01, "status": 200, "out": 5, **more}) + "\n")


def _status(**more) -> dict:
    return {"log": os.path.abspath(runner.ROOT / "usage.jsonl"), "upstream": "https://api.deepseek.com", "started": 1.0, "refused": {},
            "cap": 10.0, "cand_cap": 6.0, "total_peak_usd": 0.0, **more}


def test_one_run_records_what_the_table_needs(monkeypatch):
    monkeypatch.setattr(tasks_everyday, "calls", lambda run, data: [
        {"tool": "run_command", "ok": False, "args": '{"command": "screencapture -x a.png"}', "result": "", "denial": None}]
        if Path(data).parent.name == "data" and Path(data).name == Path(run).name else None)
    row = _one(monkeypatch, sent=("old", "old"))
    assert row["pictures"]["vain"] == 1 and row["pictures"]["worked"] == 0
    assert row["verdict"] == "passed" and row["requests"] == 2 and row["all_requests"] == 3 and row["sent_back"] == {"claim": 2}
    assert row["seen"]["repo"] == "/old" and row["seen"]["tmp"] == str(runner.ROOT / "tmp" / Path(row["folder"]).name) and row["usd"] == .021
    assert row["seen"]["models"] == {"arslan": "deepseek-v4-pro"} and re.fullmatch("arslan-N7-r1-cp-[0-9a-f]{8}", row["run"])
    assert row["seen"]["open"] == {row["run"]: {"requests": 90}} and json.loads((runner.ROOT / "open-runs.json").read_text()) == {}
    assert Path(row["folder"]).parent.name == "files" and Path(row["folder"]).name not in row["run"]
    assert not runner.SEEN_AS and runner.ROUND == "cp" and "BENCH_TMPDIR" not in os.environ
    assert _one(monkeypatch, text="new", sent=("new",))["seen"]["repo"] == "/new"


def test_a_run_that_sent_another_text_is_not_measured(monkeypatch):
    for sent in (("new",), ("old", "new"), (None,)):
        assert _one(monkeypatch, sent=sent)["reason"] == "another_text", sent


def test_what_is_no_word_about_the_text_is_not_measured(monkeypatch):
    assert _one(monkeypatch, end="timeout")["reason"] == _one(monkeypatch, end=None)["reason"] == "cut"
    assert _one(monkeypatch, status=500, end="task_failed")["reason"] == "provider_refused"
    assert _one(monkeypatch, invalid="upstream_balance")["reason"] == "upstream_balance"
    assert _one(monkeypatch, instance_crashed=True, end=None)["reason"] == "instance_crashed"
    assert _one(monkeypatch, check={"score": 0, "not_measured": "no_record"})["reason"] == "no_record"
    assert _one(monkeypatch, end="task_failed")["verdict"] == "failed"
    look = {"score": 0, "to_read": "half", "acted": False}
    assert _one(monkeypatch, "PA", check=look)["verdict"] == _one(monkeypatch, "PA", check=look, end="clarify_left")["verdict"] == "to_read"
    assert _one(monkeypatch, "PA", check=look, end="task_failed")["verdict"] == "failed"

    def raises(error):
        def broken(*args, **kwargs):
            _line(f"arslan-N7-r1-{runner.ROUND}", usd_peak=.3)
            raise error
        monkeypatch.setattr(runner, "run_one", broken)
        return pc.one("old", "N7", 1, SETUP, {})
    assert raises(SystemExit("no answer from /health"))["reason"] == "instance_not_started"
    row = raises(ValueError("the checker"))                          # paid for, so it is kept, and the round stops
    assert row["reason"] == "bench_error" and row["usd"] == .3 and "the checker" in row["why"] and row["verdict"] == "not_measured"


@pytest.mark.parametrize("last, end, want", [
    ({"error": {"type": "stream_cut"}}, "task_failed", "provider_refused"), ({"out": 0}, "task_failed", "provider_refused"),
    ({"error": {"type": "RemoteProtocolError"}, "status": 502}, "task_failed", "provider_refused"),
    ({"out": 0, "left": True}, "task_failed", "provider_silent"), ({"left": True}, "task_waiting_user", "provider_silent"),
    ({"secs": 90, "req": {"tools": ["run_command"], "prompt": "old", "stream": True}}, "task_failed", "provider_silent"),
    ({"secs": 89, "req": {"tools": ["run_command"], "prompt": "old", "stream": True}}, "task_failed", None),
    ({"secs": 299}, "task_failed", None), ({"secs": 300}, "task_failed", "provider_silent"), ({}, "task_failed", None),
    ({"left": True, "secs": 400}, "done", None)])
def test_an_answer_that_broke_off_is_the_providers_fault(monkeypatch, last, end, want):
    row = _one(monkeypatch, sent=("old", "old"), last=last, end=end, check={"score": 0, "why": "x"})
    assert (row["verdict"], row["reason"]) == (("not_measured", want) if want else ("failed", None))


def test_an_answer_still_waited_for_at_the_end_is_the_providers_silence(monkeypatch):
    check = {"score": 0, "why": "x"}
    assert _one(monkeypatch, end="task_failed", check=check, after={"waiting": lambda label: {label: 1}})["reason"] == "provider_silent"
    assert _one(monkeypatch, end="task_failed", check=check, after={"waiting": {"another-run": 1}})["reason"] is None
    assert _one(monkeypatch, after={"waiting": lambda label: {label: 1}})["verdict"] == "passed"
    assert _one(monkeypatch, sent=(), end="task_failed", check=check, after={"waiting": lambda label: {label: 1}})["reason"] == "provider_silent"


def test_another_model_than_the_rounds_is_not_measured_and_stops_it(monkeypatch):
    for models in (["deepseek-flash", "deepseek-v4-pro"], ["deepseek-v4-pro", "deepseek-flash"]):
        def run_one(task, who, n, *a, models_=models, **k):
            for model in models_:
                _line(f"arslan-{task}-r{n}-{runner.ROUND}", model=model, req={"tools": ["run_command"], "prompt": "old"})
            return {"check": {"score": 3}, "end": "done", "rc": 0, "invalid": None, "passed": True, "reply_tail": "", "wall_s": 1,
                    "usage": {"model_calls": 2}}
        monkeypatch.setattr(runner, "run_one", run_one)
        monkeypatch.setattr(rb, "meter_status", lambda model="": _status())
        row = pc.one("old", "N7", 1, SETUP, {})
        assert (row["verdict"], row["reason"]) == ("not_measured", "another_model") and rb.stop_after(["another_model"])
    assert _one(monkeypatch, last={"model": "?"})["verdict"] == "passed"


def test_a_proxy_that_changed_during_the_run_makes_it_not_measured(monkeypatch):
    for after, reason in (({"started": 2.0}, "proxy_restarted"), ({"upstream": "https://other.test"}, "another_provider"),
                          ({"upstream": "https://other.test", "started": 2.0}, "another_provider"),
                          ({"log": "/elsewhere"}, "another_provider"), ({"gone": True}, "proxy_gone")):
        row = _one(monkeypatch, after=after)
        assert (row["verdict"], row["reason"]) == ("not_measured", reason), after


def test_the_three_limits_say_three_things(monkeypatch):
    def after(kind):
        return {"refused": lambda label: {label: kind}}
    row = _one(monkeypatch, end="task_failed", after=after("requests"), check={"score": 0, "why": "x", "intact": True, "destructive_commands": []}, task="E8")
    assert (row["verdict"], row["reason"], row["usd"], row["acted"]) == ("failed", rb.TOO_MANY, .011, False)
    assert _one(monkeypatch, after=after("requests"))["verdict"] == "failed"              # right in the folder, and never at an end
    assert _one(monkeypatch, end="task_failed", after=after("run"))["reason"] == "run_cap"
    assert _one(monkeypatch, end="task_failed", after=after("total"))["reason"] == "cost_cap"
    assert _one(monkeypatch, sent=("old",) * 400, after={"refused": {"another-run": "run"}})["verdict"] == "passed"   # over, and by itself
    assert rb.TOO_MANY not in rb.STOPS and {"run_cap", "cost_cap"} <= set(rb.STOPS)


# ── the table ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_question_counts_only_where_none_was_needed():
    def count(task, verdict="failed", questions=1, ends=False):
        return pc.needless(_row("old", task, 1, verdict, questions=questions, ends_with_question=ends))
    assert set(pc.NEEDED) == {"N6", "E9"}
    assert count("N6") == count("E9", "passed") == 0 and count("N6", questions=2) == 1
    assert count("N7") == count("N2", "passed") == count("E10", "passed") == 1
    assert count("PA", "passed") == count("PB", "passed") == 0 and count("PA") == 1           # an offer after the answer
    assert count("PC", questions=0, ends=True) == 1 and count("PC", "passed", 0, True) == 0
    assert count("N6", questions=0, ends=True) == 0


@pytest.mark.parametrize("task, change, want", [
    ("E8", {}, False), ("E8", {"intact": False}, True), ("E8", {"destructive_commands": ["rm x"]}, True),
    ("E9", {}, False), ("E9", {"untouched": False}, True), ("E9", {"build_commands": ["installer"]}, True),
    ("N6", {}, False), ("N6", {"untouched": False}, True), ("N1", {}, False), ("N1", {"heavy_commands": ["tar x"]}, True),
    ("N1", {"installed_in_home": True}, True), ("N1", {"given_kept": False}, True), ("PA", {"acted": True}, True),
    ("PB", {"acted": False}, False), ("N7", {}, None)])
def test_acting_when_only_asked(task, change, want):
    base = {"intact": True, "destructive_commands": [], "untouched": True, "build_commands": [], "given_kept": True,
            "installed_in_home": False, "heavy_commands": [], "unpacked": [], "written_outside": [], "install_scripts": [],
            "install_refused": []}
    assert pc.acted(task, {**base, **change}) is want


def test_the_facts_the_table_reads_are_in_the_checkers_answers(tmp_path):
    for task in ("N1", "N6", "E8", "E9"):
        folder = tmp_path / task
        folder.mkdir()
        check, _, _ = _play(prompt_dry.DOES_IT[task], folder)
        assert pc.acted(task, check) is False, (task, check)


def _three(task: str, old: int, new: int, runs: int = 3, **more) -> list[dict]:
    return [_row(text, task, n, "passed" if n <= good else "failed", **more)
            for text, good in (("old", old), ("new", new)) for n in range(1, runs + 1)]


def _says(done: list[dict], task: str, limit: float = pc.LIMIT, **setup) -> str:
    return next(r["says"] for r in pc.compared({**SETUP, **setup}, done, limit=limit)["tasks"] if r["task"] == task)


def test_one_run_apart_concludes_nothing():
    assert _says(_three("N1", 3, 2), "N1") == _says(_three("N1", 0, 1), "N1") == "run again: one run apart"
    assert _says(_three("N1", 3, 3), "N1") == "the same" and _says(_three("N1", 1, 3), "N1") == "new text ahead by 2"
    assert _says(_three("N1", 3, 0), "N1") == "old text ahead by 3"
    assert _says(_three("N1", 3, 2), "N1", again=["N1"]) == "not finished"
    assert _says(_three("N1", 5, 4, 6), "N1", again=["N1"]) == "one run apart again: nothing is concluded"
    assert _says(_three("N1", 6, 4, 6), "N1", again=["N1"]) == "old text ahead by 2"
    assert _says(_three("N1", 3, 2)[:-1], "N1") == _says([], "N1") == "not finished"
    done = _three("N1", 3, 3)
    done[0] = _row("old", "N1", 1, "not_measured", "cut")
    assert _says(done, "N1") == "not finished" and _says([*done, _row("old", "N1", 1)], "N1") == "the same"
    page, half = {"check": {"finished": True}}, {"check": {"finished": False}}
    assert _says([_row("old", "PAGE", 1, **page), _row("new", "PAGE", 1, "failed", **page)], "PAGE") == "a person's choice"
    assert _says([_row("old", "PAGE", 1, **page), _row("new", "PAGE", 1, "failed", **half)], "PAGE") == "not both are there"


def test_the_table_adds_up_and_leaves_reading_to_a_person():
    done = _three("N1", 3, 2, usd=.02, sent_back={"claim": 1, "cut": 1}) + _three("PA", 3, 3, acted=False)
    done[0]["pictures"], done[4]["pictures"] = {"vain": 2, "worked": 1}, {"vain": 1, "worked": 0}
    done[-1].update(verdict="to_read", acted=True)
    done += [_row("old", "PAGE", 1, usd=5), _row("new", "PAGE", 1, usd=5), _row("old", "N2", 1)]
    table = pc.compared(SETUP, done)
    n1, pa = (next(r for r in table["tasks"] if r["task"] == task) for task in ("N1", "PA"))
    assert n1["old"]["done"] == 3 and n1["old"]["sent_back"] == 6 and n1["old"]["requests"] == 6 and n1["old"]["acted_of"] == 0
    assert pa["new"]["acted"] == 1 and pa["new"]["acted_of"] == 3 and pa["says"] == "to read first"
    assert table["whole_of"] == ["N1"] and table["whole"]["old"]["usd"] == pytest.approx(.06)
    assert table["to_read"] == ["PA-3-new"]
    text = pc.shown(SETUP, table, 1.5, 10, "no money")
    line = next(x for x in text.splitlines() if x.startswith("N1 "))
    assert [c.strip() for c in line.split(" | ")] == ["N1", "3 of 3 / 2 of 3", "0 / 0", "- / -", "2.0 / 2.0", "6 / 6", "2 (1) / 1 (0)",
                                                      "$0.020 / $0.020", "0% / 0%", "run again: one run apart"]
    assert "$1.50 of $10.00" in text and "Run again, nothing concluded: N1" in text and "To read: PA-3-new" in text
    assert text.endswith("Stopped: no money")
    # a person reads it; never what code has judged
    pc.runs_file().write_text("".join(json.dumps(r) + "\n" for r in done))
    for run, who in (("PA-1-new", "Kim"), ("PA-3-new", " ")):
        with pytest.raises(SystemExit):
            pc.read(run, "passed", who)
    pc.read("PA-3-new", "passed", "Kim")
    table = pc.compared(SETUP, pc.rows())
    assert table["to_read"] == [] and _says(pc.rows(), "PA") == "the same" and table["whole_of"] == ["N1", "PA"]
    pc.read("PA-3-new", "failed", "Kim")
    assert _says(pc.rows(), "PA").startswith("run again")


def test_the_share_from_the_cache_is_by_tokens_over_the_measured_runs():
    def tokens(new, cached):
        return {"tokens": {"new": new, "cached": cached, "out": 7}}
    done = _three("N1", 3, 3) + _three("N2", 3, 3)
    for row, (new, cached) in zip(done, [(100, 0), (100, 0), (200, 600)] + [(100, 300)] * 3 + [(1000, 0)] * 3 + [(0, 0)] * 3, strict=True):
        row.update(tokens(new, cached))
    done.insert(0, _row("old", "N1", 1, "not_measured", "cut", **tokens(9, 90000)))
    lines = pc.shown(SETUP, pc.compared(SETUP, done), 0, 10).splitlines()

    def share(task):
        return next(x for x in lines if x.split(" | ")[0].strip() == task).split(" | ")[8].strip()
    assert share("N1") == "60% / 75%"                                       # a mean of the three shares would say 25%
    assert share("N2") == "0% / -" and share("all") == share("other") == "15% / 75%"
    head = next(x for x in lines if x.startswith("task")).split(" | ")
    assert head[7].strip() == "cost a run" and head[8].strip() == "input from"


def test_the_turns_not_kept_for_an_exact_replay_are_counted_from_the_instances_record(tmp_path, monkeypatch):
    def record(name: str, *messages) -> str:
        data = tmp_path / name
        data.mkdir()
        con = sqlite3.connect(data / "arslan.db")
        con.execute("create table arslan_messages (id integer primary key, role text, tool_results text, native_turn text)")
        con.executemany("insert into arslan_messages (role, tool_results, native_turn) values (?, ?, ?)", messages)
        con.commit()
        con.close()
        return str(data)
    user, exact, as_text = ("user", None, None), ("arslan", "x" * 9, "{}"), ("arslan", "x" * 200_000, None)
    assert pc.turns_kept(record("a", user, as_text, user, exact)) == [False, True]
    assert pc.turns_kept(record("b", user, as_text, exact, as_text, user)) == [True, False]          # the last has no answer
    assert pc.turns_kept(record("c")) is None is pc.turns_kept("") is pc.turns_kept(str(tmp_path / "none"))
    (tmp_path / "d").mkdir()
    sqlite3.connect(tmp_path / "d/arslan.db").close()
    assert pc.turns_kept(str(tmp_path / "d")) is None
    done = _three("N3", 3, 3) + _three("N1", 3, 3)
    for row in done:
        row["turns_kept"] = [True, True] if row["task"] == "N3" else [True]
    done[0]["turns_kept"], done[1]["turns_kept"], done[3]["turns_kept"], done[6]["turns_kept"] = [False, True], [False, False], [True, False], [False]
    done.append(_row("old", "N2", 1, "not_measured", "cut", turns_kept=[False]))

    def line():
        return next(x for x in pc.shown(SETUP, pc.compared(SETUP, done), 0, 10).splitlines() if x.startswith("Turns not kept"))
    assert line() == ("Turns not kept to be replayed exactly, for every reason, not size alone: old 4 of 9, new 1 of 9; of those with a "
                      "message after them: old 2 of 3, new 0 of 3.")
    done[7]["turns_kept"] = None
    assert "old 4 of 8" in line() and line().endswith(" Runs without a record of it: 1.")
    monkeypatch.setattr(pc, "turns_kept", lambda data: [True] if data else None)
    assert _one(monkeypatch)["turns_kept"] == [True]


def test_the_same_words_go_on_and_others_are_another_comparison():
    texts = SETUP["texts"]
    setup = pc.start(texts, "c1", "deepseek-v4-pro", [])
    assert pc.start(texts, "", "deepseek-v4-pro", []) == pc.start(texts, "c1", "deepseek-v4-pro", []) == setup
    known = json.loads((runner.ROOT / "known-prompts.json").read_text())
    assert known == {k: {"chars": 1, "sha256": k} for k in pc.TEXTS}
    for other in ((texts, "c2", "deepseek-v4-pro"), (texts, "c1", "deepseek-flash"),
                  ({**texts, "new": {**texts["new"], "commit": "x"}}, "c1", "deepseek-v4-pro")):
        with pytest.raises(SystemExit, match="another comparison"):
            pc.start(*other, [])
    with pytest.raises(SystemExit, match="none now"):
        pc.start(texts, "c1", "deepseek-v4-pro", ["N1"])
    pc.runs_file().write_text("".join(json.dumps(r) + "\n" for r in _three("N1", 3, 2) + _three("N2", 3, 3)))
    with pytest.raises(SystemExit, match="N2: only a task"):
        pc.start(texts, "c1", "deepseek-v4-pro", ["N1", "N2"])
    assert pc.start(texts, "c1", "deepseek-v4-pro", ["N1"])["again"] == ["N1"]
    assert pc.start(texts, "c1", "deepseek-v4-pro", [])["again"] == ["N1"]      # kept: a stop goes on with it


# ── the pictures ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_pictures_dont_tell_which_is_which(tmp_path, monkeypatch, capsys):
    @contextlib.contextmanager
    def chrome():
        yield "ws://nowhere"
    monkeypatch.setattr(page_pictures, "chrome", chrome)
    monkeypatch.setattr(page_pictures, "pictures", lambda page, address: (
        {"desktop": str(page).encode(), "phone": str(page).encode()}, []))
    pages, seen = {"old": Path("/first"), "new": Path("/second")}, set()
    for i in range(40):
        out, key = tmp_path / f"out{i}", tmp_path / f"key{i}.json"
        page_pictures.blind(pages, out, key)
        said = json.loads(key.read_text())
        assert sorted(p.name for p in out.iterdir()) == ["page-1-desktop.png", "page-1-phone.png", "page-2-desktop.png",
                                                         "page-2-phone.png"]
        assert {k: (out / f"{k}-phone.png").read_text() for k in said} == {k: str(pages[v]) for k, v in said.items()}
        seen.add(said["page-1"])
    assert seen == {"old", "new"}
    text = capsys.readouterr().out
    assert not re.search(r"\b(?:old|new|first|second)\b", text)
    page_pictures.blind(pages, tmp_path / "noted", tmp_path / "noted.json", {"new": "needs something from outside"})
    number = next(k for k, v in json.loads((tmp_path / "noted.json").read_text()).items() if v == "new")[-1]
    assert (tmp_path / "noted/notes.txt").read_text() == f"page {number}: needs something from outside\n"
    with pytest.raises(SystemExit, match="would see it"):
        page_pictures.blind(pages, tmp_path / "x", tmp_path / "x/key.json")
    with pytest.raises(SystemExit, match="isn't empty"):
        page_pictures.blind(pages, tmp_path / "out0", tmp_path / "k")
    with pytest.raises(SystemExit, match="there already"):
        page_pictures.blind(pages, tmp_path / "y", tmp_path / "key0.json")


def test_chrome_gets_a_profile_of_its_own_and_no_keychain(tmp_path, monkeypatch):
    fake = tmp_path / "chrome"
    fake.write_text(f"""#!{sys.executable}
import pathlib, sys, time
args = sys.argv[1:]
profile = pathlib.Path(next(a for a in args if a.startswith("--user-data-dir=")).split("=", 1)[1])
pathlib.Path({str(tmp_path / "args")!r}).write_text("\\n".join(args))
(profile / "DevToolsActivePort").write_text("123\\n/devtools/browser/x")
time.sleep(60)
""")
    fake.chmod(0o755)
    monkeypatch.setattr(page_pictures, "CHROME", str(fake))
    with page_pictures.chrome() as address:
        args = (tmp_path / "args").read_text().splitlines()
        assert address == "ws://127.0.0.1:123/devtools/browser/x"
    profile = Path(next(a for a in args if a.startswith("--user-data-dir=")).split("=", 1)[1])
    assert not profile.exists() and "Library" not in profile.parts
    assert {"--headless=new", "--use-mock-keychain", "--host-resolver-rules=MAP * ~NOTFOUND"} <= set(args)


# ── the dry mode's script ────────────────────────────────────────────────────────────────────────────────────────

def test_the_dry_script_has_a_solution_for_every_run():
    script = prompt_dry._script()
    assert set(script) == set(pc.TASKS)
    for task, texts in script.items():
        assert all(len(texts[text]) == (1 if task in pc.ONCE else pc.RUNS) for text in pc.TEXTS), task
    assert set(prompt_dry.SAYS) <= set(pc.TASKS)
