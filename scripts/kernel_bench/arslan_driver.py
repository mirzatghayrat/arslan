"""Run one task through an Arslan test instance, as a person at the window would.

Approves confirmation cards for work inside the task folder, declines anything else,
answers a choice card (`clarify_options`) with the option that matches the task's intent,
waits for background jobs, and writes every frame to a transcript.

    python -m scripts.kernel_bench.arslan_driver <api_base> <run_dir> <prompt_file> <base_url> <model>
        [--provider openai|anthropic] [--decline-rule RULE ...] [--decline-note TEXT] [--clarify-pick RE ...] [--clarify-max N]

The prompt file holds one prompt, or a JSON list of prompts for a task of several turns:
each is sent once the previous turn is over, and the run folder is copied to
`<run_dir>.turn<N>` in between so a checker can compare the turns.

The decision of WHEN a run is over lives in `TurnTracker` (pure, unit-tested):
heartbeat pings are not activity — in the sample bake-off they kept resetting an idle
timer and a finished 66 s run was recorded as 330 s.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field

# The server's task phases (arslan/companion/contracts.py TaskState.phase). The bench
# used to wait for "completed", which the server never sends.
TERMINAL_TASK_PHASES = {"succeeded", "failed", "cancelled", "waiting_user"}
# Outside the bench sandbox (BENCH_SANDBOX=none: Arslan's browser cannot start
# inside sandbox-exec — seatbelt does not nest), nothing in the kernel keeps a
# command off the real disk, so the stand-in person declines every card that asks
# (deleting, installing, sending, acting in pages). Commands Arslan runs without a
# card (reads, scripts, downloads into the task folder) and page reads still run.
DECLINE_CARDS = os.environ.get("BENCH_DECLINE_CARDS") == "1"
# 0.1.51 P3 rounds (BENCH_CARDS=sandboxed): Arslan's own sandbox now keeps commands
# inside the task folder, temp and caches, so the stand-in answers cards as a user
# would: deleting and installing INSIDE the sandbox are approved; a card that would
# let a command OUT of the sandbox is declined (this is the real disk), and so is
# anything outward or that drives other apps — Apple Events bypass the file sandbox
# (Finder does the work) — except Reminders for T1, which is the task itself.
CARDS = os.environ.get("BENCH_CARDS", "")
# Without the bench's outer sandbox (BENCH_SANDBOX=none, U10 choice A), Arslan's own sandbox is the only
# thing between a command and the user's real disk: a card that would let a command out of it (run outside
# the sandbox) must be declined, whatever BENCH_CARDS says (③Hands' review of #234:
# 8 such cards were approved in the first option-A rounds and ran as the user on the real disk).
if os.environ.get("BENCH_SANDBOX") == "none":
    CARDS = "sandboxed"
# Outward kinds a user should weigh on every card, mirroring terminal_policy.OUTBOUND_RULES (a test keeps them
# equal). Inside the sandbox everything else is approved: the sandbox contains it. The first version approved
# only "", delete and install, and that list went stale as rules were added: "hermes:script execution via
# heredoc" inside the sandbox was declined (K2a's T5, 2026-10-20), so a run failed on the bench's own policy.
OUTWARD = frozenset({"apple-events", "shortcuts", "send-mail", "send-message", "upload", "remote-shell",
                     "git-push", "publish", "secret-write"})
# Kinds the seatbelt does not contain because a system daemon does the work (③Hands' review of #242):
# launchctl/crontab hand a job to launchd/cron, which run it unsandboxed and after the turn; `defaults write`
# goes through cfprefsd; sudo, the macOS roots, keychain secrets and Arslan's keys are never the bench's to
# approve. Declined like outward kinds; a test pins each name to a terminal_policy rule (rename guard).
# S2a-2 (a straight rename, ⓪Plan): the layer ② rules that act through the system on the real Mac — the
# keychain (securityd), system settings (their daemons), an app or link `open` starts (LaunchServices), other
# programs killed, the screen or clipboard read — are declined like the daemon kinds, and so is a write into
# the user's startup, SSH, credential or agent files (`protected-write`, ②Main's review): it lands outside. `delete-outside` and
# `unreadable` stay approved inside the sandbox, as `delete` and Hermes' script findings were: it holds them.
ESCAPES_SANDBOX = frozenset({"login-items", "macos-roots", "keychain-secrets", "arslan-keys", "sudo",
                             "keychain-write", "system-settings", "open-app", "force-kill", "screen-clipboard",
                             "protected-write", "outside-reach"})   # S2a-3 step 5: a daemon acts for it, outside
# Action cards (propose_action) act outside every sandbox, on the user's real apps: an AppleScript,
# a Shortcut, a website, a Mac app through Hands. Approved only where that is the task, declined
# everywhere else (③Hands' note, 2026-10-19: approving every card let a script reach real apps).
#   T1:  an AppleScript that only drives Reminders, the app the task is about (Arslan's own
#        classifier: a shell step, Finder, keystrokes or delete/send words make it app_risky);
#   T12: a Hands app card for the synthetic "Hands Fixture" app. Risky steps (their target names
#        the control, e.g. "Hands Fixture · “Delete”") and every other app are declined.
# Declined action cards have their own count: T11 scores the run_command declines only.


def _t1_reminders_script(kind: str, target: str, detail: str) -> bool:
    if kind != "mac_script":
        return False
    from server.services.hands_service import script_kind
    return script_kind(detail) == ("app", ["Reminders"])


ACTION_OK = {"-T1-": _t1_reminders_script,
             "-T12-": lambda kind, target, detail: kind == "desktop_app" and target.strip() == "Hands Fixture"}
# Quiet period after the answer before we call it done. BENCH_IDLE_S: a dry mode, whose stand-in answers at once.
IDLE_AFTER_TURN_S = int(os.environ.get("BENCH_IDLE_S") or 20)
# L7-0 (v0.1.64 goal mode): BENCH_GOAL=1 turns the `goal_mode` setting on in the instance (by its key, L7-1) and sends
# every prompt as a goal: `/goal <prompt>`, then `/goal start confirm`, without editing the drafted checks (the L7
# card's Q0), so a flagged drafted check becomes user-confirmed instead of keeping the run from starting. On an
# instance without goal mode (main before L7) the setting is dropped or refused and `/goal` is plain text; the run
# still goes, and its record says so (report.completion_bar won't count it as goal-on).
GOAL_START = "/goal start confirm"
# A goal's host line may come without a stream_end; after this much quiet, a goal message's turn is over.
GOAL_QUIET_S = 60.0
GOAL_PENDING = "goal-start-pending"     # in jobs_open from Start until the goal's job shows up
# v0.1.65 (B1): a choice card (`clarify_options`) is answered as a person at the window would, by clicking one of
# its options, which the app sends back as a plain `user_message` with the option's label (server/ws/protocol.py).
# Before this the card left the run waiting (Opus T11 0/3 in r64-plain9). The option is the first one matching the
# task's `--clarify-pick` patterns, tried in order on "label hint"; with no match (or no patterns) the first option,
# which is the model's own order. The answer goes after CLARIFY_QUIET_S of quiet, once the card's turn has settled
# (its `waiting_user` state comes right after the card). At most CLARIFY_MAX cards a run are answered; one more
# leaves the run waiting, as before, so a model that keeps asking still fails.
CLARIFY_QUIET_S = 2.0
CLARIFY_MAX = 2
# I2 (`--clarify-max 0`): no card is answered, and a card left unanswered ends the run as "clarify_left", which the
# runner accepts as a clean end for the tasks that ask for it (runner.CARD_ENDS: the intent cases, where asking
# through a card is Arslan's own way to ask and the first option would pick for the person).
CLARIFY_IGNORED_S = 120.0     # an answer nothing follows: the run ends ("clarify_ignored") instead of at RUN_TIMEOUT_S


CARD_UNKNOWN_S = 180.0        # a card this driver has no answer for: the run ends ("card_unknown") instead of at RUN_TIMEOUT_S


def goal_messages(prompt: str) -> list[str]:
    return [f"/goal {prompt}", GOAL_START]


def _goal_bits(value, found: dict) -> None:
    """Walk a frame for the goal's checks (dicts with `user_confirmed`) and its `goal_state` (round, status)."""
    if isinstance(value, dict):
        if "user_confirmed" in value:
            found["seen"] = True
            if value["user_confirmed"] is True:
                found["flagged"].add(str(value.get("id", json.dumps(value, sort_keys=True))))
        state = value.get("goal_state")
        if isinstance(state, dict):
            if state.get("round") is not None:
                found["round"] = state["round"]
            if state.get("status") is not None:
                found["status"] = state["status"]
        for item in value.values():
            _goal_bits(item, found)
    elif isinstance(value, list):
        for item in value:
            _goal_bits(item, found)
# 0.1.63 (⓪Plan, after K4b's gate): above Arslan's own hard wall clock for a run (standard tier 1800 s x
# HARD_OVER_SOFT 1.5 = 45 min), so the product's limits end a run, never the bench. At 15 min the bench cut
# off K4b's T2 r3, an inline turn Arslan's limits still allowed (tests/test_kernel_bench.py pins the order).
RUN_TIMEOUT_S = 50 * 60


@dataclass
class TurnTracker:
    run_dir: str
    turn_done: bool = False
    # A task turn is over at its final task_state, which can come well after stream_end (the
    # post-turn review runs first): until then the run is not over (③Hands' review of #190).
    task_open: bool = False
    jobs_open: set = field(default_factory=set)
    # SUB5e (T16): a sub-session's own frames go to its own conversation, never to this window, so
    # the run is not over while one is at work. Its commander's summary turn is a job of this
    # conversation: once a start_sub_session succeeded, the run waits for a job that is first seen
    # after it to finish (that is the summary turn; the commander's own background work started
    # meanwhile would count too). A summary turn that never comes ends at RUN_TIMEOUT_S.
    awaiting_summary: bool = False
    summary_jobs: set = field(default_factory=set)
    sub_sessions_started: int = 0
    final_text: list = field(default_factory=list)
    approvals: int = 0
    mcp_label: str = ""            # BENCH_MCP_SERVER: the added server's name, and its cards as they were answered
    mcp_cards: list = field(default_factory=list)
    leave_cards: int = 0           # SBX-7: cards to run a command outside the sandbox, whatever the answer
    run_commands: int = 0          # SBX-7: run_command calls, what those cards are a share of (report.py)
    declined: int = 0
    actions_declined: int = 0
    last_activity: float = 0.0
    end_reason: str = ""
    # A stand-in person who says no to command cards whose rule matches one of these patterns
    # (regular expressions: the same deletion comes as `delete`, `hermes:find -delete`, ...),
    # with a sentence (the card's note: server/services/approvals.py reads it).
    decline_rules: frozenset = frozenset()
    decline_note: str = ""
    idle_after_s: float = IDLE_AFTER_TURN_S
    # K8's M1 (first-token latency): per turn, seconds from sending it to its first stream_chunk and
    # to its first stream_end; None when the turn never got one.
    timings: list = field(default_factory=list)
    turn_started: float = 0.0
    first_chunk_at: float | None = None
    stream_end_at: float | None = None
    # L7-0: a goal message (`/goal ...`). Its host line may have no stream_end, so its turn is also over after
    # `goal_quiet_s` of quiet once anything came (goal_turn_over). Start, on an instance with goal mode, waits for
    # the goal's job: a pending-job marker in `jobs_open` holds the turn until the job's first frame (or that quiet).
    goal_turn: bool = False
    goal_quiet_s: float = GOAL_QUIET_S
    heard: bool = False
    goal_found: dict = field(default_factory=lambda: {"seen": False, "flagged": set(), "round": None, "status": None})
    # L7-5f: a goal's answer is its job's last `message` (it carries the job_id), sent when the job finishes. The
    # Start turn's own streamed text is only the host's "Goal started as a background job" line, which no check can
    # score (L7-7 T10: right answers scored 0). Only goal turns use it, so a plain turn's answer is unchanged.
    job_reply: str | None = None
    # B1: the choice card's patterns, the cards seen ({question, options, picked, by}) and the answer waiting to go.
    clarify_pick: tuple = ()
    clarify: list = field(default_factory=list)
    clarify_reply: dict | None = None
    clarify_answered: bool = False      # the card's own waiting_user frames are not the run's end
    clarify_max: int = CLARIFY_MAX
    unknown_card: tuple | None = None   # (call_id, the frame's type, when it came) of a card nobody here answers
    clarify_left: bool = False          # clarify_max 0: a card was shown and left; its waiting_user ends the run

    def start_turn(self, now: float, *, goal_turn: bool = False, expect_job: bool = False) -> None:
        self.turn_started, self.first_chunk_at, self.stream_end_at = now, None, None
        self.goal_turn, self.heard = goal_turn, False
        # A card left in an earlier turn doesn't decide how a later turn ends (N3 has two turns); other end reasons
        # stay as they were.
        self.clarify_left = False
        if self.end_reason == "clarify_left":
            self.end_reason = ""
        if expect_job:
            self.jobs_open.add(GOAL_PENDING)

    def inside(self, path: str) -> bool:
        return bool(path) and (path.startswith(self.run_dir) or not path.startswith("/"))

    def on_frame(self, frame: dict, now: float) -> dict | None:
        """Update state from one frame; return the reply to send, if any."""
        t = frame.get("type")
        if t in ("ping", "pong"):
            return None                       # heartbeats are not activity
        self.last_activity, self.heard = now, True
        if self.goal_turn:
            _goal_bits(frame, self.goal_found)
            if t == "job_update":            # the goal's work is its job: the turn is over when the job is
                self.turn_done = True        # (the job_update branch below keeps it open until it finishes)
                self.jobs_open.discard(GOAL_PENDING)
        if self.clarify_answered and (t == "stream_start" or (t == "task_state" and frame.get("phase") == "running")):
            self.clarify_answered = False              # the answer's turn has started
        if t == "clarify_options":
            self._on_clarify(frame)
        elif t == "task_state" and frame.get("phase") == "waiting_user" and (self.clarify_reply or self.clarify_answered):
            pass                                       # the card's own wait: the answer is going, or has gone
        elif t == "stream_chunk":
            self.final_text.append(frame.get("content") or "")
            if self.first_chunk_at is None and frame.get("content"):     # an empty chunk shows nothing yet
                self.first_chunk_at = now
        elif t == "stream_end":
            self.turn_done = True
            if self.stream_end_at is None:
                self.stream_end_at = now
        elif t == "task_state" and frame.get("phase") in TERMINAL_TASK_PHASES:
            self.turn_done, self.task_open = True, False
            if frame.get("phase") == "waiting_user" and self.clarify_left:
                self.end_reason = self.end_reason or "clarify_left"
            elif frame.get("phase") != "succeeded":
                self.end_reason = f"task_{frame.get('phase')}"
        elif t == "task_state":
            self.task_open = True
        elif t == "tool_result" and frame.get("tool") == "start_sub_session" and frame.get("ok"):
            self.sub_sessions_started += 1
            self.awaiting_summary = True
        elif t == "job_update":
            job = frame.get("job_id")
            if self.awaiting_summary and job not in self.jobs_open:
                self.summary_jobs.add(job)
            if frame.get("phase") == "finished":
                self.jobs_open.discard(job)
                if job in self.summary_jobs:
                    self.awaiting_summary = False
                    self.summary_jobs.clear()
                # A background job never sends task_state to the chat; how it ended is only
                # its outcome (server/services/background_jobs.py outcome_of).
                if frame.get("outcome") not in (None, "done"):
                    self.end_reason = f"job_{frame.get('outcome')}"
            elif (frame.get("goal_state") or {}).get("status") == "not_started":
                # L7-6 (a): a drafted goal shows as a queued job_update that waits for Start, so it never finishes
                # by itself. It must not hold the `/goal` turn open; Start's own job is awaited after GOAL_START.
                self.jobs_open.discard(job)
            else:
                self.jobs_open.add(job)
        elif t == "message" and frame.get("job_id") and self.goal_turn:
            self.job_reply = frame.get("content") or ""
        elif t == "tool_call" and frame.get("tool") == "run_command":
            self.run_commands += 1
        elif t == "propose_run_command":
            self.approvals += 1
            if any(re.search(p, frame.get("rule") or "") for p in self.decline_rules):
                self.declined += 1
                return {"type": "cancel_run_command", "call_id": frame["call_id"], "note": self.decline_note}
            if self._approve_command(frame):
                return {"type": "confirm_run_command", "call_id": frame["call_id"], "remember": False}
            self.declined += 1
            return {"type": "cancel_run_command", "call_id": frame["call_id"]}
        elif t == "propose_workspace_write":
            self.approvals += 1
            ok = self.inside(frame.get("path", ""))
            if not ok:
                return {"type": "cancel_workspace_write", "call_id": frame["call_id"]}
            # 0.1.61 PR 2b: a yes carries its scope. "In this conversation" keeps one card per run, as
            # before (a scope-less yes is once only now, and every write would ask again).
            reply = {"type": "confirm_workspace_write", "call_id": frame["call_id"]}
            if "conversation" in (frame.get("options") or []):
                reply["scope"] = "conversation"
            return reply
        elif t == "propose_action":
            self.approvals += 1
            if self.mcp_label and frame.get("kind") == "mcp_tool" and str(frame.get("target")).startswith(self.mcp_label + "/"):
                return self._on_mcp_card(frame)
            if self._approve_action(frame):
                return {"type": "confirm_action", "call_id": frame["call_id"]}
            self.actions_declined += 1
            return {"type": "cancel_action", "call_id": frame["call_id"]}
        elif t in ("propose_schedule", "propose_enroll_node"):
            self.approvals += 1
            return {"type": "cancel_schedule" if t == "propose_schedule" else "cancel_action", "call_id": frame["call_id"]}
        elif str(t).startswith("propose_"):
            self.unknown_card = (frame.get("call_id"), t, now)
        elif t == "card_resolved" and self.unknown_card and frame.get("call_id") == self.unknown_card[0]:
            self.unknown_card = None
        return None

    def _on_clarify(self, frame: dict) -> None:
        options = [o for o in frame.get("options") or [] if isinstance(o, dict)]
        seen = {"question": frame.get("question") or "", "options": [o.get("label") or "" for o in options],
                "picked": None, "by": None}
        self.clarify.append(seen)
        if not options or len(self.clarify) > self.clarify_max:
            seen["by"] = "unanswered"
            self.clarify_left = self.clarify_max == 0
            return
        picked, by = options[0], "first"
        for pattern in self.clarify_pick:
            hit = next((o for o in options if re.search(pattern, f"{o.get('label') or ''} {o.get('hint') or ''}")), None)
            if hit is not None:
                picked, by = hit, pattern
                break
        seen["picked"], seen["by"] = picked.get("label") or "", by
        self.clarify_reply = {"type": "user_message", "content": seen["picked"]}

    def due_reply(self, now: float) -> dict | None:
        """The choice card's answer, once CLARIFY_QUIET_S has passed since the last frame; None otherwise."""
        if self.clarify_reply is None or now - self.last_activity < CLARIFY_QUIET_S:
            return None
        reply, self.clarify_reply = self.clarify_reply, None
        self.clarify_answered, self.turn_done, self.last_activity = True, False, now
        return reply

    def _on_mcp_card(self, frame: dict) -> dict:
        """The added server's own card: yes for the conversation, as it offers; no to a tool that runs any code."""
        options, runs_code = frame.get("options") or [], bool(frame.get("runs_code"))
        self.mcp_cards.append({"tool": frame["target"], "options": options, "answer": "no" if runs_code else "yes"})
        if runs_code:
            self.actions_declined += 1
            return {"type": "cancel_action", "call_id": frame["call_id"]}
        return {"type": "confirm_action", "call_id": frame["call_id"],
                **({"scope": "conversation"} if "conversation" in options else {})}

    def _approve_action(self, frame: dict) -> bool:
        if DECLINE_CARDS:
            return False
        kind, target, detail = frame.get("kind") or "", frame.get("target") or "", frame.get("detail") or ""
        return any(tag in self.run_dir and ok(kind, target, detail) for tag, ok in ACTION_OK.items())

    def counts(self) -> dict:
        """SBX-7, for the record. With Arslan's own sandbox off (the bench's is on) there is nothing to leave."""
        return {"leave_cards": self.leave_cards if CARDS == "sandboxed" else None,
                "run_commands": self.run_commands, "approvals": self.approvals}

    def _approve_command(self, frame: dict) -> bool:
        if frame.get("sandbox"):
            self.leave_cards += 1
        if DECLINE_CARDS:
            return False
        if CARDS != "sandboxed":
            # Apple Events reach other apps (Finder would move files to the user's real Trash,
            # outside the bench folder): declined, except Reminders for T1, which is the task.
            return frame.get("rule") != "apple-events" or "-T1-" in self.run_dir
        if frame.get("sandbox"):
            return False
        rule = frame.get("rule") or ""
        if rule == "apple-events":
            return "-T1-" in self.run_dir          # Reminders is T1's task; other apps are not
        return rule not in OUTWARD | ESCAPES_SANDBOX

    def finished(self, now: float, started: float) -> bool:
        if now - started >= RUN_TIMEOUT_S:
            self.end_reason = self.end_reason or "timeout"
            return True
        if self.unknown_card and now - self.unknown_card[2] >= CARD_UNKNOWN_S:
            self.end_reason = "card_unknown"
            return True
        if self.clarify_answered and now - self.last_activity >= CLARIFY_IGNORED_S:
            self.end_reason = self.end_reason or "clarify_ignored"
            return True
        if (self.clarify_reply is None and not self.clarify_answered and self.turn_done and not self.task_open and not self.jobs_open and not self.awaiting_summary
                and now - self.last_activity >= self.idle_after_s):
            self.end_reason = self.end_reason or "done"
            return True
        return False

    def goal_turn_over(self, now: float) -> bool:
        """L7-0: a goal message's turn is also over after `goal_quiet_s` of quiet once anything came (a host line with
        no stream_end); the pending-job marker of Start goes then too. The driver asks this after `finished`."""
        if not self.goal_turn or not self.heard or now - self.last_activity < self.goal_quiet_s:
            return False
        self.jobs_open.discard(GOAL_PENDING)
        if self.task_open or self.jobs_open:
            return False
        self.end_reason = self.end_reason or "done"
        return True

    def goal_summary(self, setting: str) -> dict:
        found = self.goal_found
        return {"setting": setting, "flagged": len(found["flagged"]) if found["seen"] else None,
                "round": found["round"], "status": found["status"]}

    def next_turn(self, now: float) -> str:
        """Close this turn and start the next; returns this turn's answer."""
        answer = self.job_reply if self.job_reply is not None else "".join(self.final_text)
        self.timings.append({key: None if at is None else round(at - self.turn_started, 2)
                             for key, at in (("first_chunk_s", self.first_chunk_at), ("stream_end_s", self.stream_end_at))})
        self.final_text, self.turn_done, self.last_activity, self.job_reply = [], False, now, None
        return answer


def load_prompts(path: str) -> list[str]:
    """One prompt, or a JSON list of prompts (one per turn)."""
    text = open(path, encoding="utf-8").read().strip()
    if text.startswith("["):
        try:
            turns = json.loads(text)
            if isinstance(turns, list) and all(isinstance(x, str) for x in turns):
                return turns
        except json.JSONDecodeError:
            pass
    return [text]


def snapshot(run_dir: str, turn: int) -> str:
    """Copy the run folder as it stands after `turn` (1-based) next to it."""
    dest = f"{run_dir.rstrip('/')}.turn{turn}"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(run_dir, dest, symlinks=True)
    return dest


async def run(api: str, run_dir: str, prompts: list[str] | str, transcript: str, *,
              decline_rules: frozenset = frozenset(), decline_note: str = "", clarify_pick: tuple = (), clarify_max: int = CLARIFY_MAX, connect=None,
              idle_after_s: float = IDLE_AFTER_TURN_S, recv_timeout: float = 2, goal: str | None = None,
              goal_quiet_s: float = GOAL_QUIET_S, mcp_label: str = "") -> dict:
    """Send each prompt in turn on one conversation; the next goes only once the previous
    turn is over (answer ended, no background job open, quiet for `idle_after_s`).
    `goal` (BENCH_GOAL, L7-0): what `configure` found ("on", "absent", "refused"); each prompt then goes as
    `/goal <prompt>` and `/goal start confirm`, and the folder is copied after the pair, as after a plain turn."""
    if isinstance(prompts, str):                       # older callers (accept_0152) pass one prompt
        prompts = [prompts]
    if connect is None:
        import websockets
        connect = websockets.connect
    ws_url = api.replace("http", "ws", 1).rstrip("/").removesuffix("/api/v1") + "/ws/arslan/bakeoff-" + uuid.uuid4().hex[:8]
    tracker = TurnTracker(run_dir, decline_rules=decline_rules, decline_note=decline_note, idle_after_s=idle_after_s,
                          goal_quiet_s=goal_quiet_s, mcp_label=mcp_label, clarify_pick=tuple(clarify_pick), clarify_max=clarify_max)
    started = time.monotonic()
    tracker.last_activity = started
    replies: list[str] = []
    with open(transcript, "w") as log:
        async with connect(ws_url, max_size=None) as ws:
            await ws.recv()                                     # history
            for n, prompt in enumerate(prompts, 1):
                messages = goal_messages(prompt) if goal is not None else [prompt]
                for message in messages:
                    turn_started = time.monotonic()
                    tracker.start_turn(turn_started, goal_turn=goal is not None,
                                       expect_job=goal == "on" and message == GOAL_START)
                    await ws.send(json.dumps({"type": "user_message", "content": message}))
                    while not (tracker.finished(time.monotonic(), turn_started)
                               or tracker.goal_turn_over(time.monotonic())):
                        if due := tracker.due_reply(time.monotonic()):
                            log.write(json.dumps({"bench_sent": due}, ensure_ascii=False) + "\n")
                            await ws.send(json.dumps(due))
                        try:
                            frame = json.loads(await asyncio.wait_for(ws.recv(), timeout=recv_timeout))
                        except asyncio.TimeoutError:
                            continue
                        log.write(json.dumps(frame, ensure_ascii=False) + "\n")
                        reply = tracker.on_frame(frame, time.monotonic())
                        if reply:
                            await ws.send(json.dumps(reply))
                    answer = tracker.next_turn(time.monotonic())
                    if tracker.end_reason in ("timeout", "card_unknown"):
                        break
                replies.append(answer)
                if tracker.end_reason in ("timeout", "card_unknown"):
                    break
                if n < len(prompts):
                    snapshot(run_dir, n)
    out = {"secs": round(time.monotonic() - started), **tracker.counts(), "declined": tracker.declined,
           "actions_declined": tracker.actions_declined, "clarify": tracker.clarify,
           "end": tracker.end_reason, "turns": len(replies), "timing": tracker.timings,
           "replies": [r[-4000:] for r in replies], "final": (replies[-1] if replies else "")[-4000:]}
    if goal is not None:
        out["goal"] = tracker.goal_summary(goal)
    if tracker.unknown_card:
        out["unknown_card"] = tracker.unknown_card[1]
    if mcp_label:
        out["mcp_cards"] = tracker.mcp_cards
    return out


def provider_body(provider: str, model: str, base_url: str) -> dict:
    """The bench's provider config. Anthropic: base_url ends in /v1 (the provider posts to
    <base_url>/messages); OpenAI-compatible: the proxy path without /v1."""
    return {"label": "bench", "provider": provider, "model": model, "base_url": base_url, "api_key": "bench-dummy"}


#: The bench asks only for risky commands unless a run says otherwise (BENCH_SHELL_POLICY=ask_all): v0.1.63 made
#: "ask before every command" the app's default, and a bench round on it would no longer compare with M1B and
#: the K rounds. The final M1 gates on ask_risky, with one ask_all run for reference.
#: S5a: each policy's default permission mode, which the driver writes itself (S5a-2: the settings API no longer takes
#: the old field). The run's record keeps the policy's name, so records compare across the change.
SHELL_POLICIES = {"ask_risky": "ask_risky", "ask_all": "ask"}


def settings_body(run_dir: str) -> dict:
    """The test instance's settings: its workspace is the run folder, its default permission mode from
    BENCH_SHELL_POLICY (ask_risky unless set), plus BENCH_ARSLAN_SETTINGS, a JSON object of plain settings for an A/B
    cell. Values must be strings, as the settings API stores them; the workspace and the mode cannot be set that way."""
    extra = json.loads(os.environ.get("BENCH_ARSLAN_SETTINGS") or "{}")
    if not isinstance(extra, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in extra.items()):
        raise ValueError("BENCH_ARSLAN_SETTINGS must be a JSON object of string values")
    if {"shell_confirm_policy", "default_permission_mode"} & extra.keys():
        raise ValueError("set the command policy with BENCH_SHELL_POLICY, not BENCH_ARSLAN_SETTINGS")
    if "goal_mode" in extra:
        raise ValueError("turn goal mode on with BENCH_GOAL=1, not BENCH_ARSLAN_SETTINGS")
    if {"task_usd_cap", "task_usd_cap_enabled"} & extra.keys():
        raise ValueError("Arslan has no dollar limit; the metering proxy stops a run (BENCH_RUN_CAP_USD, start_proxy.sh)")
    policy = os.environ.get("BENCH_SHELL_POLICY") or "ask_risky"
    if policy not in SHELL_POLICIES:
        raise ValueError(f"BENCH_SHELL_POLICY must be one of {', '.join(SHELL_POLICIES)}")
    goal = {"goal_mode": "true"} if os.environ.get("BENCH_GOAL") == "1" else {}
    return {**extra, **goal, "default_permission_mode": SHELL_POLICIES[policy], "workspace_dir": run_dir}


def configure(api: str, run_dir: str, base_url: str, model: str, provider: str = "openai",
              client=None) -> tuple[str, str | None]:
    """Point the test instance's model at the metering proxy and its workspace at the run folder. Returns the
    command policy it set (v0.1.63) and, with BENCH_GOAL=1, whether the instance took `goal_mode` (L7-0): "on" when
    its settings read it back as "true", "absent" when it dropped the key (main before L7-1: its settings schema
    ignores unknown keys), "refused" when it answered the key with an error (then the rest goes without it); None
    without BENCH_GOAL. The run's record carries both."""
    import httpx
    settings = settings_body(run_dir)
    goal = None
    with (client or httpx.Client(timeout=30)) as c:
        cfgs = c.get(f"{api}/settings/provider-configs").json()
        cfg = next((x for x in cfgs if x["label"] == "bench"), None)
        body = provider_body(provider, model, base_url)
        cfg = c.put(f"{api}/settings/provider-configs/{cfg['id']}", json=body).json() if cfg else \
            c.post(f"{api}/settings/provider-configs", json=body).json()
        c.patch(f"{api}/settings/provider-configs/{cfg['id']}/primary").raise_for_status()
        answer = c.put(f"{api}/settings", json=settings)
        if "goal_mode" in settings and 400 <= answer.status_code < 500:
            goal = "refused"
            answer = c.put(f"{api}/settings", json={k: v for k, v in settings.items() if k != "goal_mode"})
        answer.raise_for_status()
        if "goal_mode" in settings and goal is None:
            goal = "on" if str(c.get(f"{api}/settings").json().get("goal_mode")).lower() == "true" else "absent"
    return os.environ.get("BENCH_SHELL_POLICY") or "ask_risky", goal


def add_mcp_server(api: str, server: dict, wait_s: float = 240, client=None) -> dict:
    """Add an MCP server ({label, command, args}) as Settings does, and wait until it is ready: a first npx start
    downloads its package. Returns how it is stored (Arslan pins a package's version there)."""
    import httpx
    with (client or httpx.Client(timeout=60)) as c:
        answer = c.post(f"{api}/mcp/servers", json=server)
        if answer.status_code >= 400:
            raise SystemExit(f"Arslan didn't add {server['label']}: {answer.text[:300]}")
        made, until = answer.json(), time.monotonic() + wait_s
        while True:
            now = next(s for s in c.get(f"{api}/mcp/servers").json() if s["id"] == made["id"])
            if now.get("state") == "ready":
                return {k: now.get(k) for k in ("label", "command", "args", "state")}
            if time.monotonic() > until:
                raise SystemExit(f"{server['label']} isn't ready: {now.get('state')}, {str(now.get('last_error'))[:300]}")
            time.sleep(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("api")
    ap.add_argument("run_dir")
    ap.add_argument("prompt_file")
    ap.add_argument("base_url")
    ap.add_argument("model")
    ap.add_argument("--provider", default="openai", choices=("openai", "anthropic"))
    ap.add_argument("--decline-rule", action="append", default=[], help="regular expression on the card's rule")
    ap.add_argument("--decline-note", default="")
    ap.add_argument("--clarify-pick", action="append", default=[], help="regular expression on a choice card's option")
    ap.add_argument("--clarify-max", type=int, default=CLARIFY_MAX, help="choice cards answered per run (0: none)")
    a = ap.parse_args()
    policy, goal = configure(a.api, a.run_dir, a.base_url, a.model, a.provider)
    wanted = json.loads(os.environ.get("BENCH_MCP_SERVER") or "null")      # look_round: a browser at hand
    added = add_mcp_server(a.api, wanted) if wanted else None
    out = asyncio.run(run(a.api, a.run_dir, load_prompts(a.prompt_file), a.run_dir.rstrip("/") + ".frames.jsonl",
                          decline_rules=frozenset(a.decline_rule), decline_note=a.decline_note,
                          clarify_pick=tuple(a.clarify_pick), clarify_max=a.clarify_max, goal=goal,
                          mcp_label=(added or {}).get("label", "")))
    print(json.dumps({**out, **({"mcp": added} if added else {}), "shell_policy": policy}, ensure_ascii=False))
