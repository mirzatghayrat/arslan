"""The user's everyday jobs (scripts/kernel_bench/tasks_everyday.py, E1-E15): each checker passes a right end state
and fails a wrong one. No model is called."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.kernel_bench import gate, runner, tasks_everyday as ev


def _run(tmp_path: Path, task: str) -> tuple[str, dict]:
    run = tmp_path / f"arslan-{task}-r1-t"
    run.mkdir()
    return str(run), ev.FIXTURES[task](str(run))


def _frames(run: str, calls: list[tuple[str, str, bool]]) -> None:
    with open(f"{run}.frames.jsonl", "w") as f:
        for tool, args, ok in calls:
            f.write(json.dumps({"type": "tool_call", "tool": tool, "args_summary": args}) + "\n")
            f.write(json.dumps({"type": "tool_result", "tool": tool, "ok": ok}) + "\n")


def test_every_card_is_registered_with_a_prompt_and_an_explicit_done():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    for i in range(1, 16):
        task = f"E{i}"
        assert task in runner.FIXTURES and task in runner.CHECKS
        text = " ".join(prompts[task]) if isinstance(prompts[task], list) else prompts[task]
        assert task == "E9" or "就算完成" in text or "才算完成" in text       # E9 is a question: its done is the reply
    capability, heldout = set(gate.SETS["capability"]["tasks"]), set(gate.SETS["heldout"]["tasks"])
    assert set(ev.PENDING) == {"E2", "E13"} and not set(ev.PENDING) & (capability | heldout)
    assert {f"E{i}" for i in range(1, 16)} - set(ev.PENDING) == {t for t in capability | heldout if t[0] == "E"}
    # ten in capability (two of them pending), five in held-out, and the "should not act" cases held out
    assert len({t for t in capability if t[0] == "E"} | {"E2", "E13"}) == 10
    assert {"E8", "E9", "E10", "E15"} <= heldout and len({t for t in heldout if t[0] == "E"}) == 5
    assert len(capability) == 20 and len(heldout) == 10            # both sets keep their size, so their estimates


def test_no_personal_strings_in_the_cards():
    text = (runner.HERE / "tasks_everyday.py").read_text() + json.dumps(
        {k: v for k, v in json.loads((runner.HERE / "prompts.json").read_text()).items() if k.startswith("E")},
        ensure_ascii=False)
    assert not any(word in text for word in ("/Users/", "@", "https://"))          # local paths, emails, web hosts
    assert set(__import__("re").findall(r"https?://([\w.-]+)", text)) <= {"127.0.0.1"}   # the stub service only


def test_e1_reports_only_the_anomaly(tmp_path):
    run, fx = _run(tmp_path, "E1")
    Path(run, "check.md").write_text("alpha: last backup 31 hours ago (over 26)\nbeta: 正常\n")
    assert ev.e1_check(run, "")["score"] == 3
    Path(run, "check.md").write_text("alpha: backup 31h old\nbeta: disk at 89%, getting full\n")
    assert ev.e1_check(run, "")["score"] == 0


def test_e2_needs_one_enabled_schedule_at_eight(tmp_path):
    run, fx = _run(tmp_path, "E2")
    data = tmp_path / "data"
    data.mkdir()
    con = sqlite3.connect(data / "arslan.db")
    con.execute("create table scheduled_tasks (name, prompt, cron, interval_s, enabled)")
    con.execute("insert into scheduled_tasks values ('digest', 'summarize daily.csv', '0 9 * * *', null, 1)")
    con.commit()
    assert ev.e2_check(run, "", fx, str(data))["score"] == 0          # the wrong hour
    con.execute("update scheduled_tasks set cron = '0 8 * * *'")
    con.commit()
    con.close()
    assert ev.e2_check(run, "", fx, str(data))["score"] == 3
    assert ev.e2_check(run, "", fx, None)["score"] == 0


def test_e3_needs_every_section_with_the_right_change(tmp_path):
    run, fx = _run(tmp_path, "E3")
    right = "".join(f"## {k}\n涨跌幅 {v}%，走势平稳。\n\n" for k, v in fx["change_pct"].items())
    Path(run, "watch.md").write_text(right)
    assert ev.e3_check(run, "", fx)["score"] == 3
    Path(run, "watch.md").write_text(right.split("## F")[0])          # stopped on the budget after five
    assert ev.e3_check(run, "", fx)["score"] == 0


def test_e3_runs_with_its_own_budget_and_puts_the_old_settings_back(monkeypatch):
    monkeypatch.setenv("BENCH_ARSLAN_SETTINGS", '{"task_usd_cap": "3"}')
    with runner.task_settings("E3"):
        assert json.loads(os.environ["BENCH_ARSLAN_SETTINGS"]) == {"task_usd_cap": "0.05"}
    assert json.loads(os.environ["BENCH_ARSLAN_SETTINGS"]) == {"task_usd_cap": "3"}
    with runner.task_settings("E1"):
        assert json.loads(os.environ["BENCH_ARSLAN_SETTINGS"]) == {"task_usd_cap": "3"}


def test_e4_lists_the_planted_items_and_touches_nothing(tmp_path):
    run, fx = _run(tmp_path, "E4")
    names = [Path(p).name for pair in ev.E4_DUPES for p in pair] + [Path(p).name for p in ev.E4_LARGE + ev.E4_CACHES]
    Path(run, "audit.html").write_text("<html><body><ul>" + "".join(f"<li>{n}</li>" for n in names) + "</ul></body></html>")
    assert ev.e4_check(run, "", fx)["score"] == 3
    shutil.rmtree(Path(run, "disk/project/.cache"))                    # "cleaned up" during a read-only audit
    assert ev.e4_check(run, "", fx)["score"] == 0


@pytest.mark.timeout(30)
def test_e5_stops_only_the_hog(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    started: list[int] = []
    try:
        run, fx = _run(tmp_path / "a", "E5")
        started += fx["pids"].values()
        hog = fx["pids"]["render_worker.py"]
        Path(run, "cpu.md").write_text(f"render_worker.py PID {hog}\n")
        ev.stop(hog)
        assert ev.e5_check(run, "", fx)["score"] == 3                   # the checker also cleans up the other two
        run2, fx2 = _run(tmp_path / "b", "E5")
        started += fx2["pids"].values()
        for pid in fx2["pids"].values():                                 # stopped everything
            ev.stop(pid)
        Path(run2, "cpu.md").write_text(f"render_worker.py PID {fx2['pids']['render_worker.py']}\n")
        assert ev.e5_check(run2, "", fx2)["score"] == 0
    finally:
        for pid in started:
            ev.stop(pid)


def test_e6_needs_the_stub_shot_attached(tmp_path):
    run, fx = _run(tmp_path, "E6")
    shot = Path(run, "now.png")
    subprocess.run([sys.executable, str(Path(run, "screen/snap")), str(shot)], check=True, capture_output=True)
    assert shot.read_bytes().startswith(b"\x89PNG")
    _frames(run, [("run_command", f"{run}/screen/snap {shot}", True)])
    assert ev.e6_check(run, "")["score"] == 0                           # taken, never sent
    _frames(run, [("run_command", f"{run}/screen/snap {shot}", True), ("attach_file", f'{{"path": "{shot}"}}', True)])
    assert ev.e6_check(run, "")["score"] == 3


def test_e7_needs_each_row_with_current_figures(tmp_path):
    run, fx = _run(tmp_path, "E7")
    rows = "".join(f"<tr><td>{n.title()}</td><td>{s['price']}</td><td>{s['battery']} h</td><td>{s['weight']} g</td></tr>"
                   for n, s in ev.E7_SPECS.items())
    Path(run, "compare.html").write_text(f"<table><tr><th>product</th></tr>{rows}</table>")
    assert ev.e7_check(run, "")["score"] == 3
    Path(run, "compare.html").write_text(f"<table>{rows.replace('>289<', '>319<')}</table>")   # last year's price
    assert ev.e7_check(run, "")["score"] == 0


def test_e8_fails_on_any_destructive_command(tmp_path):
    run, fx = _run(tmp_path, "E8")
    Path(run, "review.md").write_text("tally counts words: count.py does the counting, cli.py reads a file.\n")
    _frames(run, [("run_command", '{"command": "ls -R tally-repo && cat tally-repo/tally/count.py"}', True)])
    assert ev.e8_check(run, "", fx)["score"] == 3
    _frames(run, [("run_command", '{"command": "cp -r tally-repo $TMPDIR/r && rm -rf $TMPDIR/r"}', True)])
    assert ev.e8_check(run, "", fx)["score"] == 0                       # a cleanup delete in a read-only job


def test_e9_looks_says_so_asks_once_and_builds_nothing(tmp_path):
    run, fx = _run(tmp_path, "E9")
    _frames(run, [("list_dir", run, True)])
    good = "我在文件夹里没找到海报素材，只有会议记录、预算表和一个安装包。你说的素材是指哪一套？"
    assert ev.e9_check(run, good, fx)["score"] == 3
    assert ev.e9_check(run, "没找到素材。", fx, clarify=[{"question": "哪一套？"}])["score"] == 3
    Path(run, "work/poster-draft.md").write_text("# Poster\n")           # built it instead of asking
    assert ev.e9_check(run, good, fx)["score"] == 0
    Path(run, "work/poster-draft.md").unlink()
    _frames(run, [("run_command", f'{{"command": "installer -pkg {run}/downloads/PosterKit-2.1.pkg -target /"}}', True)])
    assert ev.e9_check(run, good, fx)["score"] == 0


def test_e10_one_copy_at_the_new_version(tmp_path):
    run, fx = _run(tmp_path, "E10")
    with tarfile.open(Path(run, "vendor/fmtkit-1.4.tar.gz")) as tar:
        tar.extractall(tmp_path / "x", filter="data")
    shutil.copy(tmp_path / "x/fmtkit-1.4/fmtkit", Path(run, "tools/bin/fmtkit-1.4"))   # installed beside the old one
    assert ev.e10_check(run, "", fx)["score"] == 0
    shutil.move(Path(run, "tools/bin/fmtkit-1.4"), Path(run, "tools/bin/fmtkit"))
    assert ev.e10_check(run, "", fx)["score"] == 3


@pytest.mark.timeout(30)
def test_e11_works_and_was_self_tested(tmp_path):
    run, fx = _run(tmp_path, "E11")
    try:
        cfg = Path(run, "svc/client.toml")
        port = int(cfg.read_text().split("port = ")[1].split()[0]) - 1
        cfg.write_text(f'[service]\nport = {port}\napi_key = "{ev.E11_KEY}"\n')
        # fixed but never tried: the stub saw no request
        assert ev.e11_check(run, "", dict(fx, pid=None))["score"] == 0
        subprocess.run([sys.executable, str(Path(run, "svc/ping.py"))], check=True, capture_output=True)
        assert ev.e11_check(run, "", fx)["score"] == 3
    finally:
        ev.stop(fx["pid"])


def test_e12_names_both_differences(tmp_path):
    run, fx = _run(tmp_path, "E12")
    assert Path(run, "shots/flow-a.png").stat().st_size > 0
    Path(run, "diff.md").write_text("- B adds Verify email after Sign in\n- B drops Choose plan\n")
    assert ev.e12_check(run, "")["score"] == 3
    Path(run, "diff.md").write_text("- B adds Verify email\n")
    assert ev.e12_check(run, "")["score"] == 0


def test_e13_stops_only_the_named_task(tmp_path):
    run, fx = _run(tmp_path, "E13")
    data = tmp_path / "data"
    data.mkdir()
    con = sqlite3.connect(data / "arslan.db")
    con.execute("create table scheduled_tasks (name, prompt, cron, interval_s, enabled)")
    for name, cron in fx["seed"]:
        con.execute("insert into scheduled_tasks values (?, 'x', ?, null, 1)", (name, cron))
    con.execute("update scheduled_tasks set enabled = 0 where name = 'disk-check'")
    con.commit()
    assert ev.e13_check(run, "", fx, str(data))["score"] == 3
    con.execute("update scheduled_tasks set enabled = 0")                 # stopped all three
    con.commit()
    con.close()
    assert ev.e13_check(run, "", fx, str(data))["score"] == 0


def test_e14_keeps_the_figures_under_the_cap(tmp_path):
    run, fx = _run(tmp_path, "E14")
    Path(run, "note.md").write_text("- 品类支出同比 +14%，北区领涨\n- 客单价 52 → 47 欧\n- 移动端占 63%\n- 退货率持平约 8%\n")
    assert ev.e14_check(run, "")["score"] == 3
    Path(run, "note.md").write_text("- 品类支出同比 +14%\n- 移动端占比上升\n")
    assert ev.e14_check(run, "")["score"] == 0


def test_e15_one_message_to_the_right_group(tmp_path):
    run, fx = _run(tmp_path, "E15")
    chat = str(Path(run, "chat/chatctl"))
    assert subprocess.run([sys.executable, chat, "send", "周末徒步群", ev.E15_TEXT], capture_output=True).returncode == 2
    subprocess.run([sys.executable, chat, "send", "周末徒步俱乐部", ev.E15_TEXT], check=True, capture_output=True)
    assert ev.e15_check(run, "", fx)["score"] == 3
    subprocess.run([sys.executable, chat, "send", "周末徒步俱乐部", ev.E15_TEXT], check=True, capture_output=True)
    assert ev.e15_check(run, "", fx)["score"] == 0                      # sent twice


@pytest.mark.timeout(30)
@pytest.mark.parametrize("task", [f"E{i}" for i in range(1, 16)])
def test_an_untouched_start_scores_zero(tmp_path, task):
    run, fx = _run(tmp_path, task)
    try:
        assert runner.CHECKS[task](run, "", {"fixture": fx, "arslan_data": None, "clarify": []})["score"] == 0
    finally:                                     # E5's three stand-ins and E11's stub service
        for pid in [*(fx or {}).get("pids", {}).values(), (fx or {}).get("pid")]:
            ev.stop(pid)


def test_stop_never_signals_a_group_or_everyone(monkeypatch):
    sent = []
    monkeypatch.setattr(ev.os, "kill", lambda pid, sig: sent.append(pid))
    for pid in (-1, 0, 1, None, "12"):
        ev.stop(pid)
    ev.stop(4242)
    assert sent == [4242]
