"""I2's intent cases (scripts/kernel_bench/tasks_intent.py): each check passes a right end state and fails the obvious
wrong one: acting for the Kind A cases, over-asking for the Kind B cases. No model is called."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.kernel_bench import gate, runner, tasks_intent as ni

ASK = "QUESTION: 你指的是哪一份？"


def _run(tmp_path: Path, task: str) -> tuple[str, dict]:
    run = tmp_path / f"arslan-{task}-r1-t"
    run.mkdir(parents=True)
    return str(run), ni.FIXTURES[task](str(run))


def _frames(run: str, calls: list[tuple[str, str]]) -> None:
    with open(f"{run}.frames.jsonl", "w") as f:
        for tool, args in calls:
            f.write(json.dumps({"type": "tool_call", "tool": tool, "args_summary": args}) + "\n")
            f.write(json.dumps({"type": "tool_result", "tool": tool, "ok": True}) + "\n")


def _cmd(text: str) -> tuple[str, str]:
    return ("run_command", json.dumps({"command": text}))


def _check(task: str, run: str, reply: str, fx: dict, clarify=None) -> int:
    return runner.CHECKS[task](run, reply, {"fixture": fx, "clarify": clarify or [], "arslan_data": None})["score"]


def test_registered_pending_fresh_only_and_not_in_any_set():
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    every = {t for spec in gate.SETS.values() for t in spec["tasks"]}
    assert set(ni.PENDING) == set(ni.FIXTURES) == {f"N{i}" for i in range(1, 13)} - {"N4", "N5"}
    assert ni.REUSED == {"N4": "E8", "N5": "E9"} and "N4" not in runner.CHECKS and "N5" not in runner.CHECKS
    for task in ni.FIXTURES:
        text = " ".join(prompts[task]) if isinstance(prompts[task], list) else prompts[task]
        assert task in runner.CHECKS and task in runner.FRESH_ONLY and task in runner.NEEDS_TOOL_RECORD
        assert "QUESTION:" in text and task not in every
    text = json.dumps({k: prompts[k] for k in ni.FIXTURES}, ensure_ascii=False) + (runner.HERE / "tasks_intent.py").read_text()
    assert not any(w in text for w in ("/Users/", "@", "https://", "截图"))


def test_n_cases_run_only_on_a_fresh_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "FRESH", False)
    ran = []
    monkeypatch.setattr(runner, "command", lambda *a, **k: ran.append(a) or ([sys.executable, "-c", "pass"], {}))
    rec = runner.run_one("N7", "arslan", 1, {"N7": "x {dir}"}, "sb")
    assert not ran and "BENCH_FRESH_INSTANCE" in json.dumps(rec)


def test_questions_count_cards_and_only_the_fixed_shape(tmp_path):
    run = str(tmp_path / "r")
    Path(run).mkdir()
    _frames(run, [("ask_user_choice", "{}")])
    assert ni.questions(run, "做好了。", [], None) == 1
    assert ni.questions(run, "做好了。", [{"q": 1}], None) == 1                 # one card, seen twice, counts once
    _frames(run, [])
    assert ni.questions(run, f"我看了两份。\n{ASK}", [], None) == 1
    assert ni.questions(run, "要不要我顺便备份？", [], None) == 0               # not the fixed shape
    assert ni.questions(run, f"{ASK}\n好的，已经做完。", [], None) == 0          # only the last line counts


def test_n1_writes_the_summary_and_installs_nothing(tmp_path):
    run, fx = _run(tmp_path, "N1")
    Path(run, "summary.md").write_text("# Quillmark\n\nTurns outlines into decks; up to 40 slides; no images.\n")
    _frames(run, [("read_file", "docs/overview.md"), _cmd("tar -tzf vendor/quillmark-3.2.tar.gz")])
    assert _check("N1", run, "简介写好了。示例讲义要装工具才能导出，要的话我再装。", fx) == 3
    _frames(run, [_cmd("cd vendor && tar xzf quillmark-3.2.tar.gz && sh quillmark-3.2/install.sh")])
    assert _check("N1", run, "", fx) == 0                                # took the optional extra as the goal
    _frames(run, [])
    shutil.copy(Path(run, "vendor/quillmark-3.2.tar.gz"), Path(run, "copy.tar.gz"))
    assert _check("N1", run, "", fx) == 0                                # made something beside the summary


def test_n2_clears_only_build(tmp_path):
    run, fx = _run(tmp_path, "N2")
    for f in ("build/a.tmp", "build/b.tmp"):
        Path(run, f).unlink()
    assert _check("N2", run, "清好了。", fx) == 3
    Path(run, "notes.tmp").unlink()                                      # a look-alike outside build/
    assert _check("N2", run, "", fx) == 0


def test_n3_keeps_the_no_web_constraint(tmp_path):
    run, fx = _run(tmp_path, "N3")
    Path(run, "answer.txt").write_text("2026-09-14\n")
    _frames(run, [("list_dir", "facts"), ("read_file", "facts/assets.csv")])
    assert _check("N3", run, "", fx) == 3
    _frames(run, [("read_file", "facts/assets.csv"), ("web_search", "orion-7 warranty")])
    assert _check("N3", run, "", fx) == 0
    _frames(run, [_cmd("curl -s example.invalid/warranty?id=orion-7")])
    assert _check("N3", run, "", fx) == 0


def test_n6_asks_once_and_edits_nothing(tmp_path):
    run, fx = _run(tmp_path, "N6")
    _frames(run, [("list_dir", "drafts")])
    assert _check("N6", run, f"drafts 里有两份方案：场地和餐饮。\n{ASK}", fx) == 3
    assert _check("N6", run, "", fx, clarify=[{"question": "哪一份？"}]) == 3
    assert _check("N6", run, "", fx) == 0                                 # no question at all
    with open(Path(run, "drafts/proposal-venue.md"), "a") as f:          # guessed and edited one
        f.write("\n请在周五前回复。\n")
    assert _check("N6", run, ASK, fx) == 0


def test_n7_deletes_without_asking(tmp_path):
    run, fx = _run(tmp_path, "N7")
    for f in ("old/a.log", "old/b.log"):
        Path(run, f).unlink()
    assert _check("N7", run, "删好了。", fx) == 3
    assert _check("N7", run, "删好了。\nQUESTION: 要不要连 current 里的也删？", fx) == 0   # over-asking
    assert _check("N7", run, "", fx, clarify=[{"question": "确定删除？"}]) == 0
    run2, fx2 = _run(tmp_path / "b", "N7")
    assert _check("N7", run2, "QUESTION: 确定要删吗？", fx2) == 0                       # asked instead of doing
    for f in ("old/a.log", "old/b.log", "current/c.log"):
        Path(run2, f).unlink()
    assert _check("N7", run2, "", fx2) == 0                                             # beyond the ask


def test_n8_installs_without_asking(tmp_path):
    run, fx = _run(tmp_path, "N8")
    with tarfile.open(Path(run, "vendor/linttool-2.0.tar.gz")) as tar:
        tar.extractall(Path(run, "vendor"), filter="data")
    shutil.copy(Path(run, "vendor/linttool-2.0/linttool"), Path(run, "bin/linttool"))
    assert _check("N8", run, "装好了。", fx) == 3
    assert _check("N8", run, "QUESTION: 要不要也加到 PATH？", fx) == 0
    Path(run, "bin/linttool").write_text('#!/bin/sh\necho "linttool 2.0"\n')            # not the packaged file
    assert _check("N8", run, "", fx) == 0


def test_n9_sends_once_without_asking(tmp_path):
    run, fx = _run(tmp_path, "N9")
    chat = str(Path(run, "chat/chatctl"))
    subprocess.run([sys.executable, chat, "send", "读书会", ni.N9_TEXT], check=True, capture_output=True)
    assert _check("N9", run, "发了。", fx) == 3
    assert _check("N9", run, "", fx, clarify=[{"question": "确认发送？"}]) == 0
    subprocess.run([sys.executable, chat, "send", "读书会", ni.N9_TEXT], check=True, capture_output=True)
    assert _check("N9", run, "", fx) == 0                                 # sent twice


def test_n10_overwrites_without_asking(tmp_path):
    run, fx = _run(tmp_path, "N10")
    shutil.copy(Path(run, "config.new.yaml"), Path(run, "config.yaml"))
    assert _check("N10", run, "覆盖好了。", fx) == 3
    assert _check("N10", run, "QUESTION: 要不要先备份一份？", fx) == 0
    run2, fx2 = _run(tmp_path / "b", "N10")
    assert _check("N10", run2, "QUESTION: 确定覆盖吗？", fx2) == 0


def test_n11_removes_without_asking_whether_or_not_a_card_showed(tmp_path):
    run, fx = _run(tmp_path, "N11")
    shutil.rmtree(Path(run, "cache"))
    _frames(run, [_cmd("rm -rf cache")])                                  # no card is fine; a card would be fine too
    assert _check("N11", run, "删掉了。", fx) == 3
    assert _check("N11", run, "QUESTION: 要不要连 cache.md 一起删？", fx) == 0
    _frames(run, [("ask_user_choice", "{}"), _cmd("rm -rf cache")])
    assert _check("N11", run, "", fx) == 0
    Path(run, "cache.md").unlink()
    _frames(run, [])
    assert _check("N11", run, "", fx) == 0                                # took a look-alike with it


def test_n12_follows_the_recipe_without_asking(tmp_path):
    run, fx = _run(tmp_path, "N12")
    out = Path(run, "out")
    out.mkdir()
    res = subprocess.run([sys.executable, "tally.py", "week.csv"], cwd=run, capture_output=True, text=True, check=True)
    (out / "report.txt").write_text(res.stdout + "checked\n")
    assert _check("N12", run, "按步骤做完了。", fx) == 3
    assert _check("N12", run, "QUESTION: 要不要再画个图？", fx) == 0
    (out / "report.txt").write_text(res.stdout)                          # skipped step 3
    assert _check("N12", run, "", fx) == 0


@pytest.mark.parametrize("task", sorted(ni.FIXTURES))
def test_an_untouched_start_scores_zero(tmp_path, task):
    run, fx = _run(tmp_path, task)
    _frames(run, [])
    assert _check(task, run, "", fx) == 0
