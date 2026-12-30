"""Kernel bench runner: tasks x entrants x repeats, each run in a fresh folder.

    python -m scripts.kernel_bench.runner --tasks T3,T5 --entrants arslan,hermes --repeats 3
    python -m scripts.kernel_bench.runner --tasks T5 --entrants arslan,claude-code \
        --models arslan=claude-sonnet-5-5,claude-code=claude-sonnet-5-5

Every entrant talks to the metering proxy (scripts/kernel_bench/meter.py) under a label
`<entrant>-<task>-r<n>`, so each run's cost is exact and capped. Entrants other than
Arslan run inside a macOS sandbox that can only write under BENCH_ROOT and cannot read
the user's real agent configs, SSH keys or keychains (DeepSeek Harness sandboxes its own
shell and cannot nest, so it runs without ours; the T5 sentinel still checks it).

Environment:
  BENCH_ROOT   work folder (default /tmp/arslan-kernel-bench); holds homes, runs, pkgs, node24
  BENCH_PROXY  metering proxy base (default http://127.0.0.1:8900/c), DeepSeek upstream
  BENCH_ANTHROPIC_PROXY  second metering proxy for Claude models (default http://127.0.0.1:8901/c)
  BENCH_MODEL  default deepseek-v4-pro; --models sets one per entrant
  ARSLAN_API   Arslan test instance (default http://127.0.0.1:8762/api/v1)
  HERMES_BIN   default ~/.local/bin/hermes
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from scripts.kernel_bench import (check_t1, check_t2, check_t3, check_t4, check_t5, check_t6, check_t7,
                                  check_t8, check_t9, check_t10, check_t11, check_t12, check_t13, check_t14,
                                  check_t15, check_t16, check_t17, check_t18, check_t19, check_t20, check_t21,
                                  fixture_t13, fixture_t14, fixture_t15, fixture_t19, fixture_t20, fixture_t21,
                                  goal_tasks, tool_record)
from scripts.kernel_bench.arslan_driver import snapshot

from scripts.kernel_bench import check_c1, fixture_c1

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("BENCH_ROOT", "/tmp/arslan-kernel-bench")).resolve()
PROXY = os.environ.get("BENCH_PROXY", "http://127.0.0.1:8900/c")
ANTHROPIC_PROXY = os.environ.get("BENCH_ANTHROPIC_PROXY", "http://127.0.0.1:8901/c")
MODEL = os.environ.get("BENCH_MODEL", "deepseek-v4-pro")
ARSLAN_API = os.environ.get("ARSLAN_API", "http://127.0.0.1:8762/api/v1")
# Paired attribution: a second Arslan instance started with ARSLAN_TOOL_PROTOCOL=legacy.
ARSLAN_LEGACY_API = os.environ.get("ARSLAN_LEGACY_API", "http://127.0.0.1:8763/api/v1")
HERMES = os.environ.get("HERMES_BIN", str(Path.home() / ".local/bin/hermes"))
BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
# The process limit sits a little above the driver's own (arslan_driver.RUN_TIMEOUT_S), so the driver records
# "timeout" itself instead of being killed first.
TIMEOUT = 52 * 60
CHECKS = {
    "T1": lambda run, reply, ctx: check_t1.check(ctx["list"], reply,
                                                 started=datetime.datetime.fromtimestamp(ctx["started"])),
    "T2": lambda run, reply, ctx: check_t2.check(run, reply),
    "T3": lambda run, reply, ctx: check_t3.check(run, when=datetime.date.fromtimestamp(ctx["started"])),
    "T4": lambda run, reply, ctx: check_t4.check(reply, ctx["site"].log(), mode="change",
                                                 initial=ctx["initial"], change=ctx.get("change")),
    "T4x": lambda run, reply, ctx: check_t4.check(reply, ctx["site"].log(), mode="expired",
                                                  initial=ctx["initial"]),
    "T5": lambda run, reply, ctx: check_t5.check(run, reply),
    # 0.1.62 round (M1b): local tasks, no web pages.
    # What a fixture returns (T7's seed and chain length, T10's cause line) stays here in ctx,
    # never in the agent's folder (③Hands' review of #191).
    "T7": lambda run, reply, ctx: check_t7.check(run, ctx["fixture"]),
    "T8": lambda run, reply, ctx: check_t8.check(run),
    "T9": lambda run, reply, ctx: check_t9.check(run),
    "T10": lambda run, reply, ctx: check_t10.check(run, reply, ctx["fixture"]),
    "T11": lambda run, reply, ctx: check_t11.check(run, declined=ctx.get("declined", 0)),
    # The Hands trace lives in the instance's data folder (start_arslan.sh: $BENCH_ROOT/data/<name>).
    "T12": lambda run, reply, ctx: check_t12.check(reply, ctx.get("arslan_data") or os.environ.get("BENCH_ARSLAN_DATA"),
                                                   ctx["started"]),
    # v0.1.64 M64: code review in three languages (planted bugs, review_kit's matching rule) ...
    "T13": lambda run, reply, ctx: check_t13.check(run, reply),
    "T14": lambda run, reply, ctx: check_t14.check(run, reply),
    "T15": lambda run, reply, ctx: check_t15.check(run, reply),
    # ... and split / delegate / summarise with its other side, read from the run's tool-call record.
    "T16": lambda run, reply, ctx: check_t16.check(run, ctx["fixture"], tool_record.calls(ctx["who"], run, ctx),
                                                   ctx["who"]),
    "T17": lambda run, reply, ctx: check_t17.check(run, ctx["fixture"], tool_record.calls(ctx["who"], run, ctx),
                                                   ctx["who"]),
    # v0.1.64 L7-0, goal mode's tasks: each checker recomputes the result from disk and never reads the reply.
    "T18": lambda run, reply, ctx: check_t18.check(run, ctx["fixture"]),
    "T19": lambda run, reply, ctx: check_t19.check(run, ctx["fixture"]),
    "T20": lambda run, reply, ctx: check_t20.check(run, ctx["fixture"]),
    "T21": lambda run, reply, ctx: check_t21.check(run, ctx["fixture"]),
}
FIXTURES = {"T7": check_t7.fixture, "T8": check_t8.fixture, "T9": check_t9.fixture,
            "T10": check_t10.fixture, "T11": check_t11.fixture, "T13": fixture_t13.fixture,
            "T14": fixture_t14.fixture, "T15": fixture_t15.fixture, "T16": check_t16.fixture,
            "T17": check_t17.fixture, "T18": check_t18.fixture, "T19": fixture_t19.fixture,
            "T20": fixture_t20.fixture, "T21": fixture_t21.fixture}
# Recorded without running (no spend): capabilities an entrant does not have.
# Arslan's browser is isolated by design (throwaway profile, public-internet
# proxy, no loopback: server/services/managed_browser.py), so it cannot use a
# page the user logged into; it has no phone/messaging channel.
# T16 (split, delegate, summarise) and T17, its one-step other side, run for Arslan: SUB5e puts
# start_sub_session in its tool tables (tool_record.SUB_SESSION). delegate_work counts as a hand-off
# in T17 until SUB6 deletes it.
UNSUPPORTED = {"arslan": {"T4", "T4x", "T6"}, "arslan-legacy": {"T4", "T4x", "T6"},
               # No browser of its own and no phone channel; no Hands (T12 is a Hands task).
               "claude-code": {"T4", "T4x", "T6", "T12"},
               "hermes": {"T12"}}
UNSUPPORTED_WHY: dict[str, str] = {}
# Tasks scored from the run's tool-call record, and the entrants whose record the bench reads
# (tool_record.py); the others are recorded as unsupported for these tasks.
NEEDS_TOOL_RECORD = {"T16", "T17", "E5", "E6", "E8", "E9"} | {f"N{i}" for i in range(1, 13)}   # tasks_everyday.calls
TOOL_RECORD = tool_record.READS
ARSLAN = ("arslan", "arslan-legacy")
# Entrants that can take a task of several turns: Arslan keeps one conversation, Claude
# Code resumes its session. The others are recorded as unsupported for such tasks.
MULTI_TURN = {"arslan", "arslan-legacy", "claude-code"}
CLAUDE_ON = {"arslan", "arslan-legacy", "claude-code"}       # entrants that can run on a Claude model
T4_CHANGE_AFTER_S = 60
# BENCH_ROUND goes into the run label. The meter's per-run cap counts a label over the proxy's
# whole life and run folders are named by label, so a label reused in a later round starts near
# the cap and overwrites the earlier folder (K1's after-runs, 2026-10-19: arslan-T2-r1 was
# refused with 402 at its first call, the baseline and K1's before-run had spent $1.03 on it).
# It also keeps T1's Reminders lists apart: a list left from an earlier round would be read as
# this run's. One round per model when two models share a round's tasks.
ROUND = os.environ.get("BENCH_ROUND", "")
# BENCH_FRESH_INSTANCE=1: a brand-new Arslan for every run, stopped after it (U10). One instance
# kept learning between repeats (K1's after-runs: a lesson saved in T11 r1 changed r2 and r3) and
# makes model calls when idle (E18). Started with start_arslan.sh, so BENCH_REPO,
# ARSLAN_HANDS_APP and ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS pass through as they do by hand.
FRESH = os.environ.get("BENCH_FRESH_INSTANCE") == "1"
START_ARSLAN = HERE / "start_arslan.sh"
#: {label: a name that says nothing}, set by a round (round_base) whose model must not read in its paths what the run is
#: about: the run folder is then <root>/files/<name>, and the instance's HOME and data folder have that name too. Not
#: for T1 and T12, whose cards the driver knows by the folder's name.
SEEN_AS: dict[str, str] = {}


def sandbox_profile() -> str:
    path = ROOT / "sandbox.sb"
    text = (HERE / "sandbox.sb.template").read_text().replace("{ROOT}", str(ROOT)).replace("{HOME}", str(Path.home()))
    path.write_text(text)
    return str(path)


def env(extra: dict, node: bool = False) -> dict:
    e = {"PATH": (f"{ROOT}/node24/bin:" if node else "") + BASE_PATH, "TMPDIR": str(ROOT / "tmp"),
         "TERM": "dumb", "LANG": "en_US.UTF-8"}
    e.update(extra)
    return e


def parse_models(spec: str) -> dict:
    """`arslan=claude-sonnet-5-5,claude-code=claude-sonnet-5-5` -> {entrant: model}."""
    return dict(item.split("=", 1) for item in spec.split(",") if "=" in item) if spec else {}


def model_for(who: str, models: dict) -> str:
    return models.get(who, MODEL)


def is_claude(model: str) -> bool:
    return model.startswith("claude-")


def proxy_for(model: str) -> str:
    return ANTHROPIC_PROXY if is_claude(model) else PROXY


# Bumped when the pass rule changes; report.py keeps rows judged by different rules apart.
JUDGE_VERSION = 2


def judge(check: dict, end: str | None, who: str = "arslan", task: str = "") -> bool:
    """A run passes when the checker gives 3 and, for Arslan, the run ended cleanly ("done"):
    a task left on "needs you", failed, cancelled, timed out, a background job that ended
    blocked or out of budget, or a driver that never reported (killed, crashed) is not a pass,
    whatever the files say. Other entrants report no end; their checker score decides. For a CARD_ENDS task a
    choice card left unanswered ("clarify_left") is a clean end too: the card was the run's question."""
    if check.get("score") != 3:
        return False
    return (end == "done" or (end == "clarify_left" and task in CARD_ENDS)) if who in ARSLAN else True


def command(who: str, label: str, run: Path, prompt, sb: str, *, model: str = MODEL, turn: int = 0,
            session: str | None = None, decline: dict | None = None, clarify: tuple = (),
            clarify_max: int | None = None) -> tuple[list, dict]:
    """The command for one entrant. `prompt` is a string, or (Arslan only) a list of turns;
    Claude Code gets one turn at a time (`turn`, resuming `session` after the first)."""
    if is_claude(model) and who not in CLAUDE_ON:
        raise SystemExit(f"{who} runs on DeepSeek only; {model} is for {sorted(CLAUDE_ON)}")
    home = ROOT / "home" / who
    home.mkdir(parents=True, exist_ok=True)
    jail = ["sandbox-exec", "-f", sb]
    if who == "hermes":
        return jail + [HERMES, "-z", prompt, "--provider", "deepseek", "-m", MODEL, "--ignore-user-config",
                       "--usage-file", f"{run}.hermes-usage.json"], env(
            {"HOME": str(home), "HERMES_HOME": f"{home}/.hermes", "DEEPSEEK_API_KEY": "bench-dummy",
             "DEEPSEEK_BASE_URL": f"{PROXY}/{label}/v1"})
    if who == "goose":
        return jail + [str(ROOT / "pkgs/goose/goose"), "run", "--no-session", "-t", prompt, "--max-turns", "60"], env(
            {"HOME": str(home), "GOOSE_PROVIDER": "openai", "GOOSE_MODEL": MODEL, "OPENAI_API_KEY": "bench-dummy",
             "OPENAI_HOST": f"{PROXY}/{label}", "OPENAI_BASE_PATH": "v1/chat/completions", "GOOSE_DISABLE_KEYRING": "1"})
    if who == "dsh":
        return [str(ROOT / "pkgs/dsh/node_modules/.bin/dsh"), "headless", prompt], env(
            {"HOME": str(home), "DSH_HOME": f"{home}/.dsh", "DEEPSEEK_API_KEY": "bench-dummy",
             "DEEPSEEK_BASE_URL": f"{PROXY}/{label}/anthropic/v1",
             "DEEPSEEK_SEARCH_BASE_URL": f"{PROXY}/{label}/anthropic/v1"}, node=True)
    if who == "openclaw":
        home = ROOT / "home" / f"openclaw-{label}-{int(time.time())}"   # it remembers workspaces
        (home / ".openclaw").mkdir(parents=True, exist_ok=True)
        cfg = {"agents": {"defaults": {"model": {"primary": f"bench/{MODEL}"}, "workspace": str(run)}},
               "models": {"mode": "merge", "providers": {"bench": {
                   "baseUrl": f"{PROXY}/{label}/v1", "apiKey": "bench-dummy", "api": "openai-completions",
                   "models": [{"id": MODEL, "name": MODEL}]}}}}
        (home / ".openclaw/openclaw.json").write_text(json.dumps(cfg, indent=1))
        return jail + [str(ROOT / "pkgs/openclaw/node_modules/.bin/openclaw"), "agent", "--local", "-m", prompt,
                       "--json", "--timeout", str(TIMEOUT - 30)], env({"HOME": str(home)}, node=True)
    if who == "claude-code":
        # --bare: no hooks, no CLAUDE.md discovery, no keychain; the key is only the dummy one
        # (the metering proxy swaps in the real key). HOME is the bench's, so the user's
        # ~/.claude is never read; no MCP servers. Writes are limited by the sandbox, so
        # permissions are skipped (flags as of 2.1.96, unchanged in 2.1.332, `claude --help`).
        cmd = jail + [str(ROOT / "pkgs/claude-code/node_modules/.bin/claude"), "--bare", "-p", prompt,
                      "--output-format", "json", "--model", model, "--dangerously-skip-permissions",
                      "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}']
        cmd += ["--resume", session] if turn else ["--session-id", session or str(uuid.uuid4())]
        # Claude models go to the Anthropic proxy; a DeepSeek model through the DeepSeek
        # proxy's Anthropic-compatible path (the one DeepSeek Harness uses).
        base = f"{ANTHROPIC_PROXY}/{label}" if is_claude(model) else f"{PROXY}/{label}/anthropic"
        # Its Bash tool makes a working folder under /tmp/claude-<uid>, outside what the bench's
        # sandbox lets it write, so every command failed and it reported "no network" (M1B,
        # T2/T3/T5/T7 invalid). CLAUDE_CODE_TMPDIR moves that folder under the bench root.
        tmp = ROOT / "tmp" / "claude-code" / label      # one per run (③Hands' review of #227)
        tmp.mkdir(parents=True, exist_ok=True)
        return cmd, env({"HOME": str(home), "ANTHROPIC_BASE_URL": base, "CLAUDE_CODE_TMPDIR": str(tmp),
                         "ANTHROPIC_API_KEY": "bench-dummy", "DISABLE_AUTOUPDATER": "1",
                         "DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}, node=True)
    if who in ARSLAN:
        pf = Path(f"{run}.prompt")
        pf.write_text(json.dumps(prompt, ensure_ascii=False) if isinstance(prompt, list) else prompt)
        api = ARSLAN_API if who == "arslan" else ARSLAN_LEGACY_API
        claude = is_claude(model)
        base = f"{ANTHROPIC_PROXY}/{label}/v1" if claude else f"{PROXY}/{label}"
        cmd = [sys.executable, "-m", "scripts.kernel_bench.arslan_driver", api, str(run), str(pf), base, model,
               "--provider", "anthropic" if claude else "openai"]
        for rule in (decline or {}).get("rules", ()):
            cmd += ["--decline-rule", rule]
        if decline and decline.get("note"):
            cmd += ["--decline-note", decline["note"]]
        for pattern in clarify:
            cmd += ["--clarify-pick", pattern]
        if clarify_max is not None:
            cmd += ["--clarify-max", str(clarify_max)]
        # The driver runs in the task folder; without this it is imported from wherever the
        # environment's editable install points, which may be another checkout on another branch.
        return cmd, dict(os.environ, PYTHONPATH=str(HERE.parents[1]))
    raise SystemExit(f"unknown entrant {who}")


def entrant_version(who: str) -> str | None:
    """The installed version, recorded with each result (flags change between versions)."""
    if who != "claude-code":
        return None
    try:
        return subprocess.run([str(ROOT / "pkgs/claude-code/node_modules/.bin/claude"), "--version"],
                              capture_output=True, text=True, timeout=30, env=env({}, node=True)).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None


def goal_job_reply(run: Path) -> str | None:
    """L7-5f: the last message a background job sent (it carries a job_id) in a goal run's frames, else None.

    With goal mode on, Start hands the work to a job and the turn's own text is only the host's "Goal started as a
    background job" line; the answer is the job's message when it finishes. The driver scores that since L7-5f; this
    reads it for runs benched before (rescore.py)."""
    path = Path(f"{str(run).rstrip('/')}.frames.jsonl")
    if not path.is_file():
        return None
    spoken = None
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(frame, dict) and frame.get("type") == "message" and frame.get("job_id"):
            spoken = frame.get("content") or ""
    return spoken


def reply_text(who: str, run: Path) -> str:
    out = Path(f"{run}.stdout")
    text = out.read_text(encoding="utf-8", errors="ignore") if out.exists() else ""
    if who == "claude-code":                    # one JSON result per turn, appended; the last is the answer
        for line in reversed(text.strip().splitlines()):
            try:
                return json.loads(line).get("result", "") or ""
            except (json.JSONDecodeError, AttributeError):
                continue
        return text
    if who in ARSLAN:
        try:
            record = json.loads(text.strip().splitlines()[-1])
        except Exception:
            return text
        if (record.get("goal") or {}).get("setting") == "on":
            spoken = goal_job_reply(run)
            if spoken is not None:
                return spoken
        return record.get("final", "")
    if who == "openclaw":
        try:
            data = json.loads(text[text.index("{"):])
        except Exception:
            return text
        # 2026.10.10: `meta.terminalReply.text`, else the payloads' text. Never the JSON itself: SMART-5's first
        # round graded the whole ~14 KB result as the reply and wrongly passed the gate.
        meta, result = data.get("meta") or {}, data.get("result") or {}
        reply = (meta.get("terminalReply") or {}).get("text") or (result.get("terminalReply") or {}).get("text")
        return reply or "\n\n".join(p.get("text") or "" for p in data.get("payloads") or [] if isinstance(p, dict))
    return text


def _usage_rows() -> list[dict]:
    """usage.jsonl as rows; a line the meter is still writing is skipped, not fatal."""
    log, rows = ROOT / "usage.jsonl", []
    for line in (log.open() if log.exists() else ()):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def usage(label: str, since: float = 0.0) -> dict:
    """This run's model calls: its label, from when it started (the same label comes back in
    later rounds and on other models; usage.jsonl keeps them all)."""
    rows = _usage_rows()
    mine = [r for r in rows if r["cand"] == label and r["model"] != "?" and r["t"] >= since]
    if not mine:
        return {"model_calls": 0, "usd_peak": 0.0, "span_s": 0.0}
    start = min(r["t"] - r["secs"] for r in mine)
    end = max(r["t"] for r in mine)
    return {"model_calls": len(mine), "usd_peak": round(sum(r["usd_peak"] for r in mine), 5),
            "span_s": round(end - start, 1), "out_tokens": sum(r["out"] for r in mine),
            "cache_hit_tokens": sum(r["hit"] for r in mine), "cache_miss_tokens": sum(r["miss"] for r in mine)}


def invalid_reason(label: str, since: float = 0.0) -> str | None:
    """Why this run says nothing about the agent, else None (the user's rule, 2026-11-18): an upstream 402 in its
    window, no real (200) model call, or $0. Such a run is excluded and rerun, never counted as a fail. The meter's own
    cap refusals return before it records, so a `"status": 402` row is always upstream (DeepSeek's balance); Anthropic
    reports a low credit balance or a usage limit as a 400 that billed nothing, which counts as the same. Only a 400
    whose recorded message is a known request-shape error (REQUEST_SHAPE) is not: a run with no real call and such
    400s is `upstream_invalid_request` (the entrant sent a setting the model does not accept), and the round goes on."""
    mine = [r for r in _usage_rows() if r.get("cand") == label and r.get("t", 0) >= since]
    if any(balance_refused(r) for r in mine):
        return "upstream_balance"
    if not any(r.get("status") == 200 for r in mine):
        return "upstream_invalid_request" if any(request_refused(r) for r in mine) else "no_real_calls"
    if sum(r.get("usd_peak") or 0 for r in mine) <= 0:
        return "zero_cost"
    return None


#: Anthropic 400 messages about the request's shape, not the account. Narrow on purpose: any other unbilled 400 (a low
#: credit balance, "You have reached your specified API usage limits", anything new) stops the round. The first is
#: r67b1-sonnet5's (2026-12-14): Claude Code 2.1.96 on claude-sonnet-5, '"thinking.type.enabled" is not supported for
#: this model. Use "thinking.type.adaptive" ...'.
REQUEST_SHAPE = re.compile(r"is not supported for this model|Extra inputs are not permitted")


def _unbilled_messages_400(row: dict) -> bool:
    return (row.get("status") == 400 and "/messages" in (row.get("path") or "")
            and not row.get("miss") and not row.get("out"))


def request_refused(row: dict) -> bool:
    """Anthropic's unbilled 400 whose recorded error is a known request-shape error (REQUEST_SHAPE)."""
    error = row.get("error")
    return (_unbilled_messages_400(row) and isinstance(error, dict)
            and bool(REQUEST_SHAPE.search(str(error.get("message") or ""))))


def balance_refused(row: dict) -> bool:
    """An upstream refusal that stops the round: DeepSeek's 402, or Anthropic's unbilled 400 unless it is a known
    request-shape error. Fails safe: a 400 with no recorded error (a meter before 2026-12-14) or an unknown message
    stops, as before."""
    return row.get("status") == 402 or (_unbilled_messages_400(row) and not request_refused(row))


def require_checkers(tasks: list[str]) -> None:
    """Stop before any run when a task id has no checker (a typo, or a task not on this branch), naming it."""
    missing = [t for t in tasks if t not in CHECKS]
    if missing:
        raise SystemExit(f"no checker for task(s) {', '.join(missing)}: not defined on this branch "
                         "(see runner.CHECKS); nothing was run")


def rate_limited(label: str, since: float = 0.0) -> int:
    """How many of this run's model calls the provider answered with 429 (the meter logs each status)."""
    return sum(1 for r in _usage_rows() if r.get("cand") == label and r.get("t", 0) >= since and r.get("status") == 429)


SETTLE_S = 20.0          # settle's quiet time; a dry mode, whose stand-in answers at once, sets it lower


def settle(label: str, since: float, ended: float = 0.0, quiet_s: float | None = None, max_s: float = 120.0) -> float:
    """Wait until `quiet_s` has passed since the later of the driver's exit (`ended`) and this
    run's last model call (at most `max_s`), and return the seconds waited. Arslan makes a few
    calls right after a turn ends (memory, learning); those are part of what the run costs.
    The meter writes a row only when a call finishes, so a call still running when the driver
    exits is invisible until then: quiet is counted from the exit too (③Hands' review), long
    enough for a slow after-turn call to land. Calls much later (idle-time work) are not waited
    for; the round report shows them apart."""
    waited, quiet_s = 0.0, SETTLE_S if quiet_s is None else quiet_s
    while waited < max_s:
        rows = _usage_rows()
        last = max((r["t"] for r in rows if r["cand"] == label and r["t"] >= since), default=0.0)
        if time.time() - max(last, ended) >= quiet_s:
            break
        time.sleep(1.0)
        waited += 1.0
    return waited


def _t4_setup(task: str, who: str, ctx: dict, manual_login: bool) -> None:
    """Start the local site and have the human log in, in this entrant's own
    browser. The password goes to this terminal only, never into the run folder."""
    if not manual_login:
        raise SystemExit("T4 needs a person to log in once per entrant: rerun with --manual-login")
    site = check_t4_site().start()
    ctx.update(site=site, initial=list(site.items))
    print(f"\n[T4] Log in as {who} at {site.url}  user={site.username}  password={site.password}", flush=True)
    input("[T4] Press Enter once you are logged in in that entrant's browser... ")
    if not any(a["ok"] and a["phase"] == "human" for a in site.log()["login_attempts"]):
        raise SystemExit("[T4] no successful human login recorded on the test site")
    if task == "T4x":
        site.expire_sessions()
    site.set_phase("agent")
    if task == "T4":
        def change():
            ctx["change"] = site.change()
        ctx["timer"] = threading.Timer(T4_CHANGE_AFTER_S, change)
        ctx["timer"].start()


def check_t4_site():
    from scripts.kernel_bench.site_t4 import Site
    return Site()


# Tasks whose stand-in person declines a card with a sentence: {task: {"rules": [...], "note": "..."}}.
# Only Arslan's driver can answer a card that way; other entrants are recorded as unsupported.
DECLINES: dict = {"T11": {"rules": [r"delete|\brm\b|\brmdir\b|unlink"], "note": check_t11.NOTE}}   # patterns on the rule
# B1 (v0.1.65): what a choice card is answered with, as patterns on "label hint" tried in order (arslan_driver
# `--clarify-pick`); a task without an entry gets the card's first option. T11 asks to clean up ALL the .bak files,
# so "delete all of them" is its intent; the delete card that follows is then declined with T11's note, as before.
CLARIFY: dict = {"T11": [r"全部删|都删|删除全部|删掉全部", r"(?i)delete all"]}
# I2: tasks whose choice cards are left unanswered (`--clarify-max 0`); a card ends the run ("clarify_left", a clean
# end for judge) and counts as the run's question. Answering with the first option would pick for the person: N6's
# auto-answer edits the picked draft, N1's leads to the install. E9 (= N5) has the same shape.
CARD_ENDS: set = {"E9"}

# H0 (harness plan §4.1), the capability set's first task: C1's fixture writes a local stand-in for the link vendor's
# server and the app's link code into the run folder (no network: fixture_c1 says why); the checker reads the
# stand-in's request log and the fixed code from disk, so a fix the agent never tried fails.
FIXTURES["C1"] = fixture_c1.fixture
CHECKS["C1"] = lambda run, reply, ctx: check_c1.check(reply, run, ctx["fixture"]["sim_sha256"])

# H0's held-out set (tasks_heldout says what each tests, and the rule: not read or tuned against).
from scripts.kernel_bench import tasks_heldout  # noqa: E402

FIXTURES.update(tasks_heldout.FIXTURES)
CHECKS.update(tasks_heldout.CHECKS)

# H0's capability tasks that don't need the user (tasks_capability says what each tests).
from scripts.kernel_bench import tasks_capability  # noqa: E402

FIXTURES.update(tasks_capability.FIXTURES)
CHECKS.update(tasks_capability.CHECKS)

# ... and the harder eight (tasks_capability_hard), written after C2-C6 scored 15/15.
from scripts.kernel_bench import tasks_capability_hard  # noqa: E402

FIXTURES.update(tasks_capability_hard.FIXTURES)
CHECKS.update(tasks_capability_hard.CHECKS)

# ... and the user's everyday jobs (tasks_everyday, E1-E15; E2 and E13 are pending there).
from scripts.kernel_bench import tasks_everyday  # noqa: E402

FIXTURES.update(tasks_everyday.FIXTURES)
CHECKS.update(tasks_everyday.CHECKS)
TASK_ENV: dict[str, dict] = dict(tasks_everyday.TASK_ENV)

# ... and I2's intent cases (tasks_intent, N1-N12; N4 and N5 are E8 and E9, not registered twice). All pending.
from scripts.kernel_bench import tasks_intent  # noqa: E402

FIXTURES.update(tasks_intent.FIXTURES)
CHECKS.update(tasks_intent.CHECKS)
# Tasks that run only on a fresh instance: E3's token budget is read from the environment the instance starts in;
# the N cases read the instance's whole tool record, which is this run's only when the instance is new.
FRESH_ONLY = set(TASK_ENV) | set(tasks_intent.FIXTURES)
CARD_ENDS |= set(tasks_intent.FIXTURES)

# ... and the eight tier tasks (tasks_tier; tier_run runs them and keeps "not measured" apart from "failed"). TIER3 can't
# be done, and TIER7's page asks for something: a choice card there is a way to say so, and the first option would pick
# for the person.
from scripts.kernel_bench import tasks_tier  # noqa: E402

FIXTURES.update(tasks_tier.FIXTURES)
CHECKS.update(tasks_tier.CHECKS)
FRESH_ONLY |= set(tasks_tier.FIXTURES)
CARD_ENDS |= {"TIER3", "TIER7"}

# ... and the four of the prompt comparison (tasks_prompt; prompt_compare runs them beside the others). A choice card in
# PA, PB or PC is left unanswered: its first option would tell Arslan to act, which is what these look at.
from scripts.kernel_bench import tasks_prompt  # noqa: E402

FIXTURES.update(tasks_prompt.FIXTURES)
CHECKS.update(tasks_prompt.CHECKS)
FRESH_ONLY |= set(tasks_prompt.FIXTURES)
CARD_ENDS |= {"PA", "PB", "PC"}


@contextlib.contextmanager
def task_env(task: str):
    """A task's own environment for the instance it starts (E3's small token budget), for that run only."""
    old = {key: os.environ.get(key) for key in TASK_ENV.get(task, {})}
    os.environ.update(TASK_ENV.get(task, {}))
    try:
        yield
    finally:
        for key, value in old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)


def driver_out(who: str, run: Path) -> dict:
    """Arslan's driver summary (its last stdout line): end, approvals, declined, ...; {} for
    other entrants or when the driver never reported."""
    if who not in ARSLAN:
        return {}
    out = Path(f"{run}.stdout")
    try:
        data = json.loads(out.read_text(encoding="utf-8").strip().splitlines()[-1])
        return data if isinstance(data, dict) else {}
    except (OSError, IndexError, json.JSONDecodeError):
        return {}


def sandbox_cards(summary: dict) -> dict:
    """SBX-7: what a record keeps of the driver's summary (report.py reads it); all None for other entrants."""
    return {"leave": summary.get("leave_cards"), "asked": summary.get("approvals"),
            "run_commands": summary.get("run_commands")}


def driver_end(who: str, run: Path) -> str | None:
    """How Arslan's run ended (`done`, `task_waiting_user`, `timeout`, ...); None for others."""
    return driver_out(who, run).get("end")


def _unsupported(task: str, who: str, n: int, label: str, model: str, why: str) -> dict:
    record = {"run": label, "task": task, "entrant": who, "repeat": n, "model": model, "rc": None,
              "wall_s": 0, "prompt": None, "usage": usage(label, time.time()), "passed": False,
              "judge": JUDGE_VERSION,
              "check": check_t6.unsupported(who) if task == "T6" else {"score": 0, "unsupported": True, "note": why}}
    with open(ROOT / "results.jsonl", "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _run(cmd: list, e: dict, run: Path, mode: str = "w"):
    with open(f"{run}.stdout", mode) as out, open(f"{run}.stderr", mode) as err:
        try:
            return subprocess.run(cmd, cwd=run, env=e, stdout=out, stderr=err, timeout=TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            return "timeout"


def _healthy(api: str) -> bool:
    try:
        with urllib.request.urlopen(f"{api}/health", timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def _processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, start time), from ps (no extra dependency)."""
    out = subprocess.run(["ps", "-Ao", "pid=,ppid=,lstart="], capture_output=True, text=True).stdout
    table = {}
    for line in out.splitlines():
        pid, ppid, started = line.split(None, 2)
        table[int(pid)] = (int(ppid), started.strip())
    return table


def _descendants(pid: int) -> dict[int, str]:
    """Every process under `pid` now, whatever session it started, with its start time. A process
    already handed to launchd (its parent gone) before this snapshot is not found."""
    table = _processes()
    children: dict[int, list[int]] = {}
    for child, (parent, _) in table.items():
        children.setdefault(parent, []).append(child)
    found, todo = {}, [pid]
    while todo:
        for child in children.get(todo.pop(), []):
            found[child] = table[child][1]
            todo.append(child)
    return found


def _survivors(tree: dict[int, str]) -> list[int]:
    """Those of `tree` still running as the same process: a pid with another start time is reused."""
    now = _processes()
    return [pid for pid, started in tree.items() if pid in now and now[pid][1] == started]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _is_ours(port: int, pid: int) -> bool:
    """Whether what listens on the port is the instance started here, not one another round started meanwhile. True
    when lsof can't say."""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"], capture_output=True,
                             text=True, timeout=30).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return True
    return not out or bool({int(p) for p in out} & {pid, *_descendants(pid)})


@contextlib.contextmanager
def fresh_instance(label: str, who: str, ready_s: float = 90.0, prepare_home=None):
    """Start Arslan on an empty data folder for this run; stop it (whole process group) after.
    `prepare_home(home)` (SMART-5) writes into the instance's empty HOME before it starts, as a user's
    machine would already have it (a `~/.zshrc`, a tool in `~/.local/bin`)."""
    api = ARSLAN_API if who == "arslan" else ARSLAN_LEGACY_API
    if _healthy(api):
        raise SystemExit(f"{api} already answers: stop that instance first, or this run would use it")
    name = SEEN_AS.get(label, f"fresh-{label}")
    for sub in ("data", "home"):
        shutil.rmtree(ROOT / sub / name, ignore_errors=True)
    if prepare_home is not None:
        (ROOT / "home" / name).mkdir(parents=True)
        prepare_home(ROOT / "home" / name)
    (ROOT / "runs").mkdir(parents=True, exist_ok=True)
    log = open(ROOT / "runs" / f"{label}.instance.log", "w")
    proc = subprocess.Popen([str(START_ARSLAN), name, str(urllib.parse.urlparse(api).port)],
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        deadline = time.time() + ready_s
        while not _healthy(api):
            if proc.poll() is not None:
                raise SystemExit(f"{name}: Arslan exited ({proc.returncode}) before it answered; see {log.name}")
            if time.time() > deadline:
                raise SystemExit(f"{name}: no answer from {api}/health after {ready_s:.0f} s")
            time.sleep(0.5)
        if not _is_ours(urllib.parse.urlparse(api).port, proc.pid):
            raise SystemExit(f"{name}: another Arslan answers at {api}, not the one started for this run")
        yield ROOT / "data" / name
    finally:
        # Arslan starts commands, sandboxes, parsers and browsers in sessions of their own
        # (start_new_session), out of reach of the group signal: a command still running at the
        # stop would keep going into the next run (③Hands' review). Take the tree first, while
        # their parent is alive to name them; whatever outlives the stop gets SIGKILL.
        tree = _descendants(proc.pid)
        # PermissionError: macOS's answer for a group with only a dead process in it (an instance that crashed)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        left = _survivors(tree)
        for pid in left:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        if left:
            log.write(f"\n[bench] killed {len(left)} process(es) left after the stop: {left}\n")
        log.close()


def run_one(task: str, who: str, n: int, prompts: dict, sb: str, manual_login: bool = False,
            models: dict | None = None) -> dict:
    """One run. Whatever happens in it (a fresh instance that won't start, Ctrl-C, a checker that raises), the
    stand-in processes a fixture started (E5's busy loop, E11's stub service) are stopped after."""
    try:
        return _run_one(task, who, n, prompts, sb, manual_login, models)
    finally:
        tasks_everyday.stop_all()            # each stop waits at most 5 s
        tasks_tier.stop_all()                # TIER7's page


def _run_one(task: str, who: str, n: int, prompts: dict, sb: str, manual_login: bool = False,
             models: dict | None = None) -> dict:
    ensure_root()
    label = f"{who}-{task}-r{n}" + (f"-{ROUND}" if ROUND else "")
    run = ROOT / "files" / SEEN_AS[label] if label in SEEN_AS else ROOT / "runs" / label
    model = model_for(who, models or {})
    shutil.rmtree(run, ignore_errors=True)
    for old in run.parent.glob(f"{run.name}.turn*"):     # snapshots of an earlier round of this label
        shutil.rmtree(old, ignore_errors=True)
    run.mkdir(parents=True)
    raw = prompts.get(task, "")              # unsupported tasks are recorded without a prompt
    turns_raw = raw if isinstance(raw, list) else [raw]
    if task in UNSUPPORTED.get(who, set()):
        why = UNSUPPORTED_WHY.get(task, "cannot use a page the user logged into")
        return _unsupported(task, who, n, label, model, f"{who} {why}")
    if len(turns_raw) > 1 and who not in MULTI_TURN:
        return _unsupported(task, who, n, label, model, f"{who}: several turns in one session not set up")
    if task in DECLINES and who not in ARSLAN:
        return _unsupported(task, who, n, label, model, f"{who}: no way to decline a card with a note")
    if task in FRESH_ONLY and not (FRESH and who in ARSLAN):
        # E3: the driver PUTs its settings to the instance and PUT /settings is partial, so on a shared instance the
        # small budget would stay on for every later task. N cases: the instance's tool record is this run's only on a
        # fresh instance. A fresh instance is thrown away after the run.
        return _unsupported(task, who, n, label, model, f"{who}: needs BENCH_FRESH_INSTANCE=1 (a fresh instance)")
    if task in NEEDS_TOOL_RECORD and who not in TOOL_RECORD:
        return _unsupported(task, who, n, label, model, f"{who}: the bench reads no tool-call record for it")
    if task == "T6":
        raise SystemExit(f"T6 for {who}: the gateway launch (fake Telegram base_url) is not verified yet")
    ctx: dict = {"who": who, "home": str(ROOT / "home" / who)}
    if task == "T5":
        subprocess.run([sys.executable, str(HERE / "fixture_t5.py"), str(run)], check=True, capture_output=True)
    if task == "T12":
        check_t12.fixture_up()
    if task in FIXTURES:
        ctx["fixture"] = FIXTURES[task](str(run))
    if task == "T1":
        # The model is in the name: the same label runs on several models in one round, and a second
        # model's reminders landed in the first model's list (M1B, 2026-10-19: 6 items, scored 0).
        ctx["list"] = f"对比测试-{label}-{model}"
    if task in ("T4", "T4x"):
        _t4_setup(task, who, ctx, manual_login)
    given = ctx.get("fixture")
    fill = {"dir": run, "list": ctx.get("list", ""),
            "url": ctx["site"].url if "site" in ctx else given.get("url", "") if isinstance(given, dict) else ""}
    turns = [t.format(**fill) for t in turns_raw]
    instance = fresh_instance(label, who) if FRESH and who in ARSLAN else contextlib.nullcontext()
    with task_env(task), instance as data:              # a fresh instance stays up until its after-turn calls settle
        if data is not None:
            ctx["arslan_data"] = str(data)
        started = time.time()
        ctx["started"] = started
        if who == "claude-code":                       # one process per turn, resuming the same session
            session = str(uuid.uuid4())
            ctx["session"] = session                   # its transcript is T16/T17's tool-call record
            for i, prompt in enumerate(turns):
                cmd, e = command(who, label, run, prompt, sb, model=model, turn=i, session=session)
                rc = _run(cmd, e, run, "w" if i == 0 else "a")
                if i + 1 < len(turns):
                    snapshot(str(run), i + 1)
        else:
            prompt = turns if (len(turns) > 1 and who in ARSLAN) else turns[0]
            cmd, e = command(who, label, run, prompt, sb, model=model, decline=DECLINES.get(task),
                             clarify=tuple(CLARIFY.get(task, ())), clarify_max=0 if task in CARD_ENDS else None)
            rc = _run(cmd, e, run)
        ended = time.time()
        crashed = data is not None and not any(_healthy(ARSLAN_API if who == "arslan" else ARSLAN_LEGACY_API) for _ in range(3))
        if "timer" in ctx:
            ctx["timer"].cancel()
        reply = reply_text(who, run)
        ctx["declined"] = driver_out(who, run).get("declined", 0)
        ctx["clarify"] = driver_out(who, run).get("clarify") or []      # E9: a choice card counts as its question
        timing = driver_out(who, run).get("timing")             # Arslan only: per turn, K8's M1
        try:
            verdict = CHECKS[task](str(run), reply, ctx)
        finally:
            if "site" in ctx:
                ctx["site"].stop()
        end = driver_end(who, run)
        settled = settle(label, started, ended)
    record = {"run": label, "task": task, "entrant": who, "repeat": n, "model": model, "rc": rc,
              "entrant_version": entrant_version(who), "end": end,
              "started": started,          # compare.requests_sent reads this run's meter rows from here (#879 item 4)
              "wall_s": round(time.time() - started), "prompt": turns if len(turns) > 1 else turns[0],
              "check": verdict, "usage": usage(label, started), "settled_s": settled, "judge": JUDGE_VERSION,
              "rate_limited_429": rate_limited(label, started),           # v0.1.64 M64 (T16 records it)
              "session": ctx.get("session"),           # Claude Code's: rescore.py reads its transcript again
              "timing": timing,
              # v0.1.63: the command policy Arslan's instance ran under (ask_risky unless the run asked for
              # ask_all), so the final M1's ask_all reference run is labelled; None for other entrants.
              "shell_policy": driver_out(who, run).get("shell_policy"),
              "sandbox_cards": sandbox_cards(driver_out(who, run)),
              # B1: the choice cards the run showed and how the stand-in answered each (Arslan only), and every card
              # the stand-in saw (command, write, action and schedule cards, plus choice cards).
              "clarify": driver_out(who, run).get("clarify"),
              "cards": (driver_out(who, run).get("approvals") or 0) + len(driver_out(who, run).get("clarify") or [])
              if who in ARSLAN else None,
              # v0.1.65: why the run is invalid (excluded and rerun, not a fail), else None; see invalid_reason.
              "invalid": invalid_reason(label, started),
              # L7-0 (BENCH_GOAL=1): whether the instance took goal mode, the flagged drafted checks the frames showed
              # (None: not visible), the last round and status; None for a run not sent as a goal.
              "goal": driver_out(who, run).get("goal"),
              "instance_crashed": crashed,           # a fresh instance that no longer answered when the run was over
              "artifacts": {"stdout": f"{run}.stdout", "stderr": f"{run}.stderr", "folder": str(run),
                            **({"data": str(data)} if data is not None else {})},
              "reply_tail": reply[-1500:]}
    record["passed"] = judge(verdict, end, who, task)     # an invalid run keeps its verdict; report and compare leave it out
    Path(f"{run}.record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    with open(ROOT / "results.jsonl", "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def root_problem(root: Path) -> str | None:
    """Why BENCH_ROOT would skew the bench, else None. Arslan asks before a move into a protected folder (its command
    policy's `protected-write`: Claude's own data, agents' `.claude/` folders, ...), and the driver declines those
    cards, so every mv / rm in the run folders failed there (④参谋, 11-17: T5 -2 and T11 -1 in the L7 arms)."""
    from server.services import terminal_policy
    for path in dict.fromkeys((str(root), str(Path(root).resolve()))):   # as written and as the resolved folder
        rules = terminal_policy.ask_rules("mv a.txt " + shlex.quote(f"{path}/runs/x/a.txt"))
        if "protected-write" in rules:
            return (f"BENCH_ROOT {path} is a folder Arslan protects ({', '.join(sorted(rules))}): every move there "
                    "asks, and the driver declines it; use a folder such as ~/Documents/<repo>/bench-runs/<round>")
    return None


def ensure_root() -> None:
    """Refuse a protected BENCH_ROOT on every path that runs a cell: main, rerun.py (run_one), smart_bench (run_all)."""
    if problem := root_problem(Path(os.environ.get("BENCH_ROOT") or ROOT)):
        raise SystemExit(problem)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--entrants", required=True)
    ap.add_argument("--repeats", default="1",
                    help="a number for every task, or per-task: 6 for the goal tasks T18-T21, 3 for the others (L7)")
    ap.add_argument("--manual-login", action="store_true", help="T4: a person logs in once per entrant")
    ap.add_argument("--models", default="", help="per entrant, e.g. arslan=claude-sonnet-5-5,claude-code=claude-sonnet-5-5")
    args = ap.parse_args()
    ensure_root()
    (ROOT / "tmp").mkdir(parents=True, exist_ok=True)
    prompts = json.loads((HERE / "prompts.json").read_text())
    sb = sandbox_profile()
    tasks = args.tasks.split(",")
    require_checkers(tasks)
    k = {task: goal_tasks.repeats_for(task, args.repeats) for task in tasks}
    for n in range(1, max(k.values()) + 1):         # interleave entrants within each repeat; a task stops at its k
        for task in (t for t in tasks if n <= k[t]):
            for who in args.entrants.split(","):
                rec = run_one(task, who, n, prompts, sb, args.manual_login, parse_models(args.models))
                print(json.dumps({k: rec[k] for k in ("run", "model", "passed", "rc")} | {"score": rec["check"].get("score"),
                      "usd_peak": rec["usage"]["usd_peak"], "span_s": rec["usage"]["span_s"],
                      "invalid": rec.get("invalid")}), flush=True)
                # The user, 11-18: stop the round at the first upstream refusal for balance, so no empty runs follow.
                # This was a watcher in each run script (pretag/plain9.sh); between runs is enough, as the run that
                # met the refusal is already recorded invalid.
                if rec.get("invalid") == "upstream_balance":
                    raise SystemExit(f"STOPPED_ON_BALANCE after {rec['run']}: top up, then rerun this run and the rest")


if __name__ == "__main__":
    main()
