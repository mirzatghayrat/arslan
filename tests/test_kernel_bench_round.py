"""What every paid round of the bench shares (scripts/kernel_bench: round_base, meter, runner). No model, no key: the
"provider" is a small server here, and what a round does with it goes through the real metering proxy."""
from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from arslan import execution_budget
from arslan.llm import usage_weight
from scripts.kernel_bench import arslan_driver, look_round, meter, prompt_compare as pc, round_base as rb, runner

REPO = Path(__file__).resolve().parents[1]
OWN = [{"type": "function", "function": {"name": "run_command"}}]
USAGE = {"prompt_tokens": 1000, "completion_tokens": 10}


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ROOT", tmp_path / "root")
    (tmp_path / "root").mkdir()
    monkeypatch.setattr(runner, "ROUND", "x")


# ── the metering proxy, for real, in front of a provider that fails in every way ─────────────────────────────────

class Provider(http.server.BaseHTTPRequestHandler):
    """The model's name says how the answer goes wrong; a "claude-" name is answered in Anthropic's words."""
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        kind, claude = body["model"].split("/")[-1], self.path.endswith("/messages")
        if not body.get("stream"):
            data = json.dumps({"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}], "usage": USAGE}).encode()
            self._head("application/json", len(data) + (50 if kind == "cut" else 0))
            self.wfile.write(data)
            self.close_connection = True
            return
        self._head("text/event-stream")
        events = [{"type": "message_start", "message": {"usage": {"input_tokens": 1000, "output_tokens": 1}}},
                  {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 10}}, {"type": "message_stop"}] if claude else [
            {"choices": [{"index": 0, "delta": {"content": "x"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}, {"choices": [], "usage": USAGE}]
        if kind == "slow":
            self._event(events[0])
            time.sleep(1.5)
        if kind == "error":
            events[1:] = [{"type": "error", "error": {"type": "overloaded_error", "message": "sk-secret"}}]
        for event in events[:1] if kind in ("cut", "ends") else events:
            with contextlib.suppress(OSError):
                self._event(event)
        if kind != "cut":                       # "ends": a stream that is closed as if it were whole
            with contextlib.suppress(OSError):
                self.wfile.write(b"0\r\n\r\n")
        self.close_connection = True

    def _head(self, kind: str, length: int | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header(*(("Transfer-Encoding", "chunked") if length is None else ("Content-Length", str(length))))
        self.end_headers()

    def _event(self, event: dict) -> None:
        data = f"data: {json.dumps(event)}\n\n".encode()
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def _proxy(**env):
    provider = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    port = rb.free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "scripts.kernel_bench.meter:app", "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "critical"], cwd=REPO, stderr=subprocess.DEVNULL,
        env={"PATH": runner.BASE_PATH, "HOME": str(runner.ROOT), "BENCH_REAL_KEY": "a-word", "BENCH_LOG": str(runner.ROOT / "usage.jsonl"),
             "BENCH_UPSTREAM": f"http://127.0.0.1:{provider.server_port}", **env})
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(f"{base}/_status", timeout=2).close()
                break
            time.sleep(.1)
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=20)
        provider.shutdown()
        provider.server_close()


def _ask(base: str, run: str, kind: str = "fine", *, stream=False, claude=False, tools=True, timeout=20) -> int | str:
    """The status, or the name of the error the caller sees while it reads."""
    path = "v1/messages" if claude else "v1/chat/completions"
    body = {"model": f"{'claude-sonnet-5-6' if claude else 'deepseek-v4-pro'}/{kind}", "messages": [], "stream": stream,
            **({"tools": [{"name": "run_command"}] if claude else OWN} if tools else {})}
    request = urllib.request.Request(f"{base}/c/{run}/{path}", json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            answer.read()
            return answer.status
    except urllib.error.HTTPError as error:
        return error.code
    except (OSError, http.client.HTTPException) as error:
        return type(error).__name__


def _rows(count: int) -> list[dict]:
    for _ in range(100):
        if len(rows := runner._usage_rows()) >= count:
            return rows
        time.sleep(.1)
    raise AssertionError(f"{len(rows)} lines, not {count}")


def test_an_answer_that_breaks_off_keeps_its_line_and_its_error():
    ways = [("fine", False), ("fine", True), ("cut", False), ("cut", True), ("ends", True), ("error", True)]
    with _proxy() as base:
        said = [_ask(base, f"{kind}-{stream}-{claude}", kind, stream=stream, claude=claude)
                for claude in (False, True) for kind, stream in ways]
        rows = _rows(12)
    assert said[0:2] == [200, 200] == said[6:8] and said[2] == said[8] == 502 and "IncompleteRead" in said[3] + said[9]
    got = {r["cand"]: (r["status"], (r.get("error") or {}).get("type")) for r in rows}
    for claude in ("False", "True"):
        assert got[f"fine-False-{claude}"] == got[f"fine-True-{claude}"] == (200, None)
        assert got[f"cut-False-{claude}"] == (502, "RemoteProtocolError") and got[f"cut-True-{claude}"] == (200, "RemoteProtocolError")
        assert got[f"ends-True-{claude}"] == (200, "stream_cut") and got[f"error-True-{claude}"] == (200, "overloaded_error")
    assert "secret" not in (runner.ROOT / "usage.jsonl").read_text() and not any(r.get("left") for r in rows)
    assert all(rb.answered(r) == r["cand"].startswith("fine") for r in rows)
    assert all(str(bool(r["req"]["stream"])) in r["cand"] for r in rows)


def test_a_run_that_hangs_up_is_still_billed_and_isnt_the_providers_fault():
    with _proxy() as base:
        assert _ask(base, "a", "slow", stream=True, claude=True, timeout=.4) == "TimeoutError"
        row = _rows(1)[0]
    assert row["left"] and row["usd_peak"] > 0 and "error" not in row


def test_the_proxy_accepts_only_this_rounds_labels_and_holds_the_request_limit():
    rb.save(runner.ROOT / "open-runs.json", {"mine": {"requests": 2}})
    with _proxy() as base:
        assert _ask(base, "mine", "ends", stream=True) == 200                                 # broke off under a 200
        assert _ask(base, "other") == 403 and _ask(base, "other", tools=False) == 403
        # a title, or an answer that broke off, doesn't use up a request
        assert [_ask(base, "mine", k, tools=t) for k, t in (("fine", False), ("cut", True), ("fine", True), ("fine", True))] == [
            200, 502, 200, 200]
        assert _ask(base, "mine") == 402 and _ask(base, "mine", tools=False) == 200
        said = json.loads(urllib.request.urlopen(f"{base}/_status").read())
        assert said["refused"] == {"mine": "requests"} and abs(said["started"] - time.time()) < 60
        assert said["log"] == str(runner.ROOT / "usage.jsonl") and len(_rows(6)) == 6
        rb.save(runner.ROOT / "open-runs.json", {})
        assert _ask(base, "mine", tools=False) == 403


def test_the_two_money_limits_say_which_one_it_was():
    with _proxy(BENCH_RUN_CAP_USD="0.001", BENCH_CAP_USD="0.002") as base:                # $.00136 a request
        assert [_ask(base, "a"), _ask(base, "a", tools=False), _ask(base, "b", tools=False)] == [200, 402, 200]
        assert json.loads(urllib.request.urlopen(f"{base}/_status").read())["refused"] == {}      # the run went on without it
        assert [_ask(base, "a"), _ask(base, "c")] == [402, 402]
        assert json.loads(urllib.request.urlopen(f"{base}/_status").read())["refused"] == {"a": "total", "c": "total"}
    with _proxy(BENCH_RUN_CAP_USD="0.001") as base:
        assert [_ask(base, "a"), _ask(base, "a")] == [200, 402]
        assert json.loads(urllib.request.urlopen(f"{base}/_status").read())["refused"] == {"a": "run"}


# ── the limits ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_request_limit_leaves_arslan_its_own_end():
    """Arslan wraps up at so many tool calls or requests, and by the hard number of tool calls it asks for text only."""
    tier = execution_budget.TIERS[execution_budget.DEFAULT_TIER]
    assert rb.REQUESTS >= tier["model_requests"] and rb.REQUESTS >= tier["tool_calls"] * execution_budget.HARD_OVER_SOFT
    assert rb.TOKENS >= tier["tokens"] * execution_budget.HARD_OVER_SOFT and rb.CACHED_WEIGHT == usage_weight.CACHED_WEIGHT


def test_the_runs_money_limit_stands_above_the_request_limit():
    prices = {m: rb.cost_at_limit(m) for m in ("deepseek-flash", "deepseek-v4-pro", "claude-sonnet-5-6")}
    assert prices == {"deepseek-flash": pytest.approx(.497, abs=.001), "deepseek-v4-pro": pytest.approx(2.059, abs=.001),
                      "claude-sonnet-5-6": pytest.approx(5.4, abs=.001)}
    assert all(rb.cost_at_limit("deepseek-v4-pro") > usd for usd in pc.FIGURE.values())
    prompts = json.loads((runner.HERE / "prompts.json").read_text())
    assert {t: rb.turns_of(t, prompts) for t in ("PC", "N3", "N7")} == {"PC": 2, "N3": 2, "N7": 1}
    rb.require_run_cap({"cand_cap": 4.12}, "deepseek-v4-pro", 2)
    with pytest.raises(SystemExit, match="BENCH_RUN_CAP_USD=4.12"):
        rb.require_run_cap({"cand_cap": 2.06}, "deepseek-v4-pro", 2)


# ── a round ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_line_is_added_whole_or_not_at_all(tmp_path, monkeypatch):
    path = tmp_path / "runs.jsonl"
    rb.add_line(path, {"a": 1})
    rb.add_line(path, {"a": "二"})
    assert rb.lines(path) == [{"a": 1}, {"a": "二"}] and rb.lines(tmp_path / "no") == []
    monkeypatch.setattr(Path, "replace", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        rb.add_line(path, {"a": 3})
    assert len(rb.lines(path)) == 2


@pytest.mark.parametrize("path, plain", [("/Users/a/Documents/desk/a1", True), ("/Users/bruno/Documents/x", True), ("/a/bench-x/1", False),
                                         ("/a/tier/1", False), ("/a/runs/1", False), ("/a/run/1", False), ("/a/prompt-x", False),
                                         ("/a/Tests/1", False)])
def test_the_folder_the_model_sees_says_nothing(monkeypatch, path, plain):
    monkeypatch.setattr(runner, "ROOT", Path(path))
    if plain:
        return rb.require_plain_root()
    with pytest.raises(SystemExit, match="plain name"):
        rb.require_plain_root()


def test_one_round_at_a_time_in_a_folder():
    with rb.alone():
        with pytest.raises(SystemExit, match="another round"), rb.alone():
            pass
    with rb.alone():
        pass


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_signal_ends_a_round_with_its_clean_up_and_a_second_one_doesnt_cut_it(tmp_path, number):
    script = ("import sys, time; from pathlib import Path; from scripts.kernel_bench import round_base as rb\n"
              "out = Path(sys.argv[1])\n"
              "with rb.ends_cleanly():\n"
              "    try:\n        (out / 'up').write_text(''); time.sleep(60)\n"
              "    finally:\n        (out / 'going').write_text(''); time.sleep(1.5); (out / 'down').write_text('')\n")
    proc = subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], cwd=REPO, stderr=subprocess.PIPE)
    for name in ("up", "going"):
        until = time.monotonic() + 60
        while not (tmp_path / name).exists():
            assert proc.poll() is None and time.monotonic() < until
            time.sleep(.05)
        proc.send_signal(number)
    assert proc.wait(timeout=30) != 0 and (tmp_path / "down").exists()
    proc.stderr.close()


def test_both_commands_are_held_by_the_round(monkeypatch):
    """`run` refuses a telling folder before anything else, and works alone, under the signals, on a port of its own."""
    seen = []
    for name in ("alone", "ends_cleanly"):
        real = getattr(rb, name)
        monkeypatch.setattr(rb, name, lambda real=real, name=name: seen.append(name) or real())
    monkeypatch.setattr(rb, "own_port", lambda: seen.append("port"))
    monkeypatch.setattr(pc, "settings", lambda: None)
    for module, words in ((pc, []), (look_round, ["--agreed"])):
        with pytest.raises(SystemExit, match="plain name"):
            monkeypatch.setattr(rb, "TELLS", re.compile("root"))
            module.main(["run", "--old", "a", "--new", "b", *words])
        monkeypatch.setattr(rb, "TELLS", re.compile("nothing"))
        monkeypatch.setattr(rb, "meter_status", lambda model="": {
            "log": os.path.abspath(runner.ROOT / "usage.jsonl"), "started": 1, "refused": {}, "cap": 3.0, "cand_cap": 6.0,
            "total_peak_usd": 0.0})
        monkeypatch.setattr(pc, "checkouts", lambda old, new: {})
        monkeypatch.setattr(pc, "require_provider", lambda *a: None)
        monkeypatch.setattr(look_round, "require_providers", lambda *a: None)
        monkeypatch.setattr(module, "start", lambda *a: {"name": "c"})
        monkeypatch.setattr(module, "go_on", lambda *a: seen.append("runs"))
        monkeypatch.setattr(module, "shown", lambda *a: "")
        monkeypatch.setattr(pc, "compared", lambda *a: {})
        seen.clear()
        assert module.main(["run", "--old", "a", "--new", "b", *words]) == 0
        assert seen == ["alone", "ends_cleanly", "port", "runs"]


def test_a_card_nobody_answers_ends_the_run_after_a_few_minutes():
    def tracked(*frames):
        t = arslan_driver.TurnTracker("/w")
        t.start_turn(0)
        for at, frame in frames:
            assert t.on_frame(frame, at) is None
        return t
    card = (10, {"type": "propose_capability", "call_id": "c"})
    running = (5, {"type": "task_state", "phase": "running"})
    t = tracked(running, card, (150, {"type": "tool_status"}))                    # other frames don't put it off
    assert not t.finished(189, 0) and t.finished(190, 0) and t.end_reason == "card_unknown"
    assert not tracked(running, card, (20, {"type": "card_resolved", "call_id": "c"})).finished(1000, 0)
    out = rb.Run("a", record={"end": "card_unknown", "check": {"score": 3}})
    same = {"started": 1, "refused": {}}
    assert rb.judged(out, same, same) == ("not_measured", "card_unknown")


# ── the instance ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def _arslan(tmp_path, monkeypatch):
    """Stands in for start_arslan.sh: a small server that answers /health. {delay} seconds before it listens."""
    (tmp_path / "site/api/v1").mkdir(parents=True)
    (tmp_path / "site/api/v1/health").write_text("ok")
    script = tmp_path / "start.sh"
    script.write_text(f"#!/bin/bash\nsleep $(cat {tmp_path}/delay)\nexec {sys.executable} -m http.server $2 --bind 127.0.0.1 "
                      f"--directory {tmp_path}/site\n")
    script.chmod(0o755)
    (tmp_path / "delay").write_text("0")
    monkeypatch.setattr(runner, "START_ARSLAN", script)
    monkeypatch.setattr(runner, "ARSLAN_API", "")
    rb.own_port()
    return tmp_path


def _kill_instance() -> None:
    """The one child of this process that leads a group of its own."""
    for pid in [p for p, (parent, _) in runner._processes().items() if parent == os.getpid()]:
        with contextlib.suppress(ProcessLookupError):
            if os.getpgid(pid) == pid:
                os.kill(pid, signal.SIGKILL)


@pytest.mark.skipif(not Path("/usr/sbin/lsof").exists(), reason="macOS's lsof")
def test_an_instance_of_another_round_on_the_same_port_is_not_taken(_arslan):
    port = rb.urllib.parse.urlsplit(runner.ARSLAN_API).port
    (_arslan / "delay").write_text("20")                                     # ours is slow, and another one comes first
    other = threading.Timer(1.0, lambda: procs.append(subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(_arslan / "site")],
        stderr=subprocess.DEVNULL)))
    procs: list = []
    other.start()
    try:
        with pytest.raises(SystemExit, match="another Arslan answers"), runner.fresh_instance("a", "arslan"):
            pass
    finally:
        other.join()
        procs[0].terminate()
        procs[0].wait(timeout=10)


def test_an_instance_that_crashed_is_told_and_doesnt_end_the_round(_arslan, monkeypatch):
    """macOS answers a signal to a group whose only process is dead with PermissionError."""
    def ran(cmd, env, run, mode="w"):
        _kill_instance()
        time.sleep(.5)
        Path(f"{run}.stdout").write_text("")
        return 1
    monkeypatch.setattr(runner, "_run", ran)
    monkeypatch.setattr(runner, "FRESH", True)
    monkeypatch.setattr(runner, "settle", lambda *a, **k: 0.0)
    monkeypatch.setitem(runner.CHECKS, "T9", lambda run, reply, ctx: {"score": 0})
    monkeypatch.setitem(runner.FIXTURES, "T9", lambda run: None)
    monkeypatch.setattr(rb, "meter_status", lambda model="": {"started": 1, "refused": {}})
    monkeypatch.setattr(runner, "invalid_reason", lambda *a: None)
    out = rb.run("T9", 1, "deepseek-v4-pro", {"T9": "edit {dir}"})
    assert out.reason == "instance_crashed" and out.verdict == "not_measured"
    prompt = out.record["prompt"]
    assert prompt == f"edit {out.folder}" and not rb.TELLS.search(prompt.replace(str(runner.ROOT), "")) and "T9" not in prompt
    assert out.data == out.record["artifacts"]["data"] and Path(out.data).name == Path(out.folder).name


def test_killpg_on_a_dead_group(monkeypatch, _arslan):
    monkeypatch.setattr(runner.os, "killpg", lambda *a: (_ for _ in ()).throw(PermissionError))
    with runner.fresh_instance("a", "arslan"):
        _kill_instance()


def test_the_readme_and_the_code_name_the_same_figures():
    readme = (runner.HERE / "README.md").read_text()
    assert f"BENCH_RUN_CAP_USD={rb.cost_at_limit('deepseek-v4-pro', 2) + .005:.2f}" in readme
    assert f"{rb.REQUESTS} answered requests" in readme and meter.LOG
