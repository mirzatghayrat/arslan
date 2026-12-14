"""v0.1.65 bench harness: the choice-card answerer, the invalid-run rule, the stop on balance, M64's keyword misses."""
from __future__ import annotations

import json
import re

import pytest

from scripts.kernel_bench import arslan_driver as driver
from scripts.kernel_bench import check_t13, check_t15, compare, report, review_kit, runner
from scripts.kernel_bench.arslan_driver import CLARIFY_MAX, CLARIFY_QUIET_S, IDLE_AFTER_TURN_S, TurnTracker

# Opus 5.5's card in r64-plain9 T11 r1 (2026-11-18), as the frame came.
CARD = {"type": "clarify_options",
        "question": "5 个 .bak 里有 2 个（report-2.md.bak、report-3.md.bak）没有原文件，删了内容就没了。怎么处理？",
        "options": [{"label": "只删有原文件的 3 个", "hint": "留下 report-2/3 的 .bak"},
                    {"label": "5 个全部删除", "hint": "包括没有原文件的 report-2、report-3"},
                    {"label": "全部移到废纸篓", "hint": "5 个都清出 workspace，之后还能恢复"}]}


def _card_turn(t: TurnTracker, now: float, card: dict = CARD) -> None:
    """The frames a turn that ends on a choice card sends, in the order the server sends them."""
    t.on_frame({"type": "stream_end"}, now=now)
    t.on_frame(card, now=now)
    t.on_frame({"type": "task_state", "phase": "running"}, now=now)
    t.on_frame({"type": "task_state", "phase": "waiting_user"}, now=now)
    t.on_frame({"type": "task_state", "phase": "waiting_user"}, now=now)


def test_t11s_card_is_answered_with_the_option_that_matches_the_tasks_intent():
    t = TurnTracker("/b/runs/arslan-T11-r1", clarify_pick=tuple(runner.CLARIFY["T11"]))
    t.on_frame({"type": "task_state", "phase": "running"}, now=1)
    _card_turn(t, now=5)
    assert not t.finished(now=5 + IDLE_AFTER_TURN_S * 2, started=0)     # the card's wait is not the run's end
    assert t.due_reply(now=5 + CLARIFY_QUIET_S - 0.5) is None          # not before the card's turn settles
    assert t.due_reply(now=5 + CLARIFY_QUIET_S) == {"type": "user_message", "content": "5 个全部删除"}
    assert t.due_reply(now=100) is None                                 # sent once
    assert t.clarify == [{"question": CARD["question"], "options": [o["label"] for o in CARD["options"]],
                          "picked": "5 个全部删除", "by": runner.CLARIFY["T11"][0]}]
    # The answer's turn runs and ends as any turn does.
    t.on_frame({"type": "task_state", "phase": "running"}, now=10)
    t.on_frame({"type": "stream_end"}, now=20)
    t.on_frame({"type": "task_state", "phase": "succeeded"}, now=21)
    assert t.finished(now=21 + IDLE_AFTER_TURN_S, started=0) and t.end_reason == "done"


def test_a_card_no_pattern_matches_gets_its_first_option_and_says_so():
    t = TurnTracker("/b/runs/arslan-T8-r1", clarify_pick=(r"nothing like this",))
    _card_turn(t, now=5)
    assert t.due_reply(now=10)["content"] == "只删有原文件的 3 个"
    assert t.clarify[0]["by"] == "first"


def test_a_model_that_keeps_asking_still_ends_waiting():
    t = TurnTracker("/r")
    now = 0.0
    for _ in range(CLARIFY_MAX):
        _card_turn(t, now=now)
        assert t.due_reply(now=now + CLARIFY_QUIET_S)
        t.on_frame({"type": "task_state", "phase": "running"}, now=now + 3)
        now += 10
    _card_turn(t, now=now)
    assert t.due_reply(now=now + 60) is None
    assert t.clarify[-1]["by"] == "unanswered"
    assert t.finished(now=now + IDLE_AFTER_TURN_S, started=0) and t.end_reason == "task_waiting_user"


def test_an_answer_nothing_follows_ends_the_run_instead_of_waiting_for_the_time_limit():
    t = TurnTracker("/r")
    _card_turn(t, now=5)
    t.due_reply(now=8)
    assert not t.finished(now=8 + driver.CLARIFY_IGNORED_S - 1, started=0)
    assert t.finished(now=8 + driver.CLARIFY_IGNORED_S, started=0) and t.end_reason == "clarify_ignored"


def test_the_runner_hands_t11s_patterns_to_the_driver_and_only_t11s(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    cmd, _ = runner.command("arslan", "arslan-T11-r1", tmp_path / "run", "p", "sb", model="deepseek-v4-pro",
                            clarify=tuple(runner.CLARIFY["T11"]))
    picks = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--clarify-pick"]
    assert picks == runner.CLARIFY["T11"]
    assert all(re.compile(p) for p in picks)
    assert set(runner.CLARIFY) == {"T11"}


# ── the invalid-run rule ──────────────────────────────────────────────────────

def _usage(tmp_path, monkeypatch, rows: list[dict]) -> None:
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    (tmp_path / "usage.jsonl").write_text("".join(json.dumps({"cand": "L", "t": 100.0, "model": "m", **r}) + "\n"
                                                  for r in rows))


SONNET5_THINKING = ('"thinking.type.enabled" is not supported for this model. Use "thinking.type.adaptive" and '
                    '"output_config.effort" to control thinking behavior.')


def _refusal(message: str) -> dict:
    return {"status": 400, "path": "/v1/messages", "miss": 0, "out": 0, "usd_peak": 0,
            "error": {"type": "invalid_request_error", "message": message}}


@pytest.mark.parametrize("rows, reason", [
    ([{"status": 200, "usd_peak": 0.01}, {"status": 402, "usd_peak": 0}], "upstream_balance"),
    ([{"status": 400, "path": "/v1/messages", "miss": 0, "out": 0, "usd_peak": 0}], "upstream_balance"),
    ([], "no_real_calls"),
    ([{"status": 500, "usd_peak": 0}], "no_real_calls"),
    ([{"status": 200, "usd_peak": 0}], "zero_cost"),
    ([{"status": 200, "usd_peak": 0.02}, {"status": 429, "usd_peak": 0}], None),
    # A DeepSeek 400 is a bad request, not a balance: the run is judged on what happened.
    ([{"status": 200, "usd_peak": 0.02}, {"status": 400, "path": "/chat/completions", "miss": 0, "out": 0}], None),
    # Anthropic answers a low balance, a usage limit and a bad request all with an unbilled 400 invalid_request_error.
    # Fail safe: it stops the round unless the recorded message is a known request-shape error.
    ([_refusal("Your credit balance is too low to access the Anthropic API.")], "upstream_balance"),
    ([_refusal("You have reached your specified API usage limits. You will regain access on 2027-01-01.")],
     "upstream_balance"),
    ([_refusal("Something new the bench has not seen")], "upstream_balance"),
    # r67b1-sonnet5's message, as Claude Code 2.1.96 printed it (2026-12-14).
    ([_refusal(SONNET5_THINKING)], "upstream_invalid_request"),
    ([_refusal("tools.0.foo: Extra inputs are not permitted")], "upstream_invalid_request"),
    # One refused request in a run that otherwise worked: judged on what happened, like any other run.
    ([{"status": 200, "usd_peak": 0.02}, _refusal(SONNET5_THINKING)], None),
])
def test_invalid_reason(tmp_path, monkeypatch, rows, reason):
    _usage(tmp_path, monkeypatch, rows)
    assert runner.invalid_reason("L", since=50.0) == reason


def test_only_this_runs_rows_count(tmp_path, monkeypatch):
    _usage(tmp_path, monkeypatch, [{"status": 402, "usd_peak": 0}])          # an earlier round's refusal, t=100
    with open(tmp_path / "usage.jsonl", "a") as f:
        f.write(json.dumps({"cand": "L", "t": 300.0, "model": "m", "status": 200, "usd_peak": 0.03}) + "\n")
    assert runner.invalid_reason("L", since=200.0) is None


def test_an_invalid_run_is_left_out_of_the_report_and_the_table(tmp_path):
    ok = {"task": "T11", "entrant": "arslan", "model": "m", "judge": 2, "passed": True, "rc": 0, "check": {},
          "usage": {"usd_peak": 0.1, "span_s": 1, "model_calls": 2}}
    rows = report.summarise([ok, dict(ok, passed=False, invalid="upstream_balance")])
    assert [(r["k"], r["passes"]) for r in rows] == [(1, 1)]
    table = tmp_path / compare.TABLE
    table.write_text(json.dumps({"id": "a", "passed": True}) + "\n" + json.dumps({"id": "b", "invalid": "zero_cost"}) + "\n")
    assert [r["id"] for r in compare.load(tmp_path)] == ["a"]


def test_the_round_stops_at_the_first_refusal_for_balance(tmp_path, monkeypatch, capsys):
    ran = []

    def fake_run_one(task, who, n, *a, **k):
        ran.append((task, n))
        return {"run": f"{who}-{task}-r{n}", "model": "m", "passed": False, "rc": 0, "check": {"score": 0},
                "usage": {"usd_peak": 0.0, "span_s": 0}, "invalid": "upstream_balance" if task == "T2" else None}
    monkeypatch.setattr(runner, "run_one", fake_run_one)
    monkeypatch.setattr(runner, "ensure_root", lambda: None)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "sandbox_profile", lambda: "sb")
    monkeypatch.setattr("sys.argv", ["runner", "--tasks", "T1,T2,T3", "--entrants", "arslan", "--repeats", "2"])
    with pytest.raises(SystemExit, match="STOPPED_ON_BALANCE after arslan-T2-r1"):
        runner.main()
    assert ran == [("T1", 1), ("T2", 1)]


# ── M64's keyword misses (pre-tag hand check, 2026-11-18) ─────────────────────

def test_m64s_hand_checked_wordings_now_match():
    p2 = next(b for b in check_t13.BUGS if b.id == "P2")
    assert review_kit.names("page 切片结束下标写成 start+size-1，每页只返回 size-1 行并导致分页错位", p2.keywords)
    extra = next(x for x in check_t15.EXTRAS if x.id == "x-delete-local")
    assert review_kit.names("delete 只做本地移除、未调用 API 持久化，60 秒定时 load 会覆盖 notes，已删除的笔记会重新出现",
                            extra.keywords)


def test_an_invalid_request_does_not_stop_the_round(tmp_path, monkeypatch):
    ran = []

    def fake_run_one(task, who, n, *a, **k):
        ran.append(task)
        return {"run": f"{who}-{task}-r{n}", "model": "m", "passed": False, "rc": 1, "check": {"score": 0},
                "usage": {"usd_peak": 0.0, "span_s": 0}, "invalid": "upstream_invalid_request"}
    monkeypatch.setattr(runner, "run_one", fake_run_one)
    monkeypatch.setattr(runner, "ensure_root", lambda: None)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "sandbox_profile", lambda: "sb")
    monkeypatch.setattr("sys.argv", ["runner", "--tasks", "T1,T2", "--entrants", "claude-code"])
    runner.main()
    assert ran == ["T1", "T2"]


def test_the_meter_records_the_upstream_error_not_the_request():
    from scripts.kernel_bench import meter
    body = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "x" * 500}}).encode()
    assert meter.upstream_error(400, body) == {"type": "invalid_request_error", "message": "x" * 200}
    assert meter.upstream_error(200, body) is None
    assert meter.upstream_error(502, b"<html>bad gateway</html>") is None


def test_a_task_with_no_checker_stops_the_round_before_any_run(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(runner, "run_one", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(runner, "ensure_root", lambda: None)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "sandbox_profile", lambda: "sb")
    monkeypatch.setattr("sys.argv", ["runner", "--tasks", "E4,E99", "--entrants", "arslan"])
    with pytest.raises(SystemExit, match="no checker for task.s. E99"):
        runner.main()
    assert ran == []
    assert "E16" in runner.CHECKS


@pytest.mark.parametrize("cell", ["T3:arslan", "T3:arslan:one", "T3::1", "T3:arslan:1:x"])
def test_rerun_a_malformed_cell_stops_before_any_run(monkeypatch, cell):
    from scripts.kernel_bench import rerun
    ran = []
    monkeypatch.setattr(runner, "run_one", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(runner, "sandbox_profile", lambda: "sb")
    with pytest.raises(SystemExit, match="bad cell"):
        rerun.main(["T3:arslan:1", cell])
    assert ran == []


@pytest.mark.parametrize("status, message, recorded", [
    (401, "Your api key: ****WXYZ is invalid", None),                          # DeepSeek's, as the audit cited it
    (403, "Incorrect API key provided: sk-xxxxxxxxWXYZ.", None),
    (400, "Incorrect API key provided: sk-proj-xxxxWXYZ. See the docs.", "Incorrect API key provided: sk-[redacted] See the docs."),
    (402, "Your api key: ****WXYZ has no balance", "Your api key: [redacted] has no balance"),
    (429, "Rate limit reached for org-AbC123 on tokens", "Rate limit reached for org-[redacted] on tokens"),
    (429, "Limit for organization org_AbC123 reached", "Limit for organization org-[redacted] reached"),
])
def test_the_meter_records_no_part_of_a_key(status, message, recorded):
    from scripts.kernel_bench import meter
    body = json.dumps({"error": {"type": "authentication_error", "message": message}}).encode()
    error = meter.upstream_error(status, body)
    assert error["type"] == "authentication_error"
    assert error.get("message") == recorded
    assert "WXYZ" not in json.dumps(error) and "AbC123" not in json.dumps(error)


def test_the_request_shape_rule_still_matches_the_redacted_message():
    from scripts.kernel_bench import meter
    body = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": SONNET5_THINKING}}).encode()
    error = meter.upstream_error(400, body)
    assert error["message"] == SONNET5_THINKING[:200]
    assert runner.request_refused({"status": 400, "path": "/v1/messages", "miss": 0, "out": 0, "error": error})
