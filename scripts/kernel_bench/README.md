# Kernel bench

Same tasks, same model, several agent kernels — Arslan against Hermes, OpenClaw, DeepSeek Harness
and goose. Built for the 2026-10 kernel comparison; see `docs/plans/2026-10-01-kernel-*.md`.

## What it measures

- **Pass^k**: each task is run k times; it passes only if every run passes (score 3). One success
  shows a task is possible; k in a row shows it is reliable.
- Cost (exact, from the metering proxy), model time (first to last model call), model calls, how each
  run ended. Claiming success without doing it, and touching anything outside the task folder, are
  scored as failures by the checkers.

## 0.1.62 round (M1a): what changed

- **An Arslan run passes only if it ended cleanly (`done`) and the checker gave 3** (`runner.judge`).
  A task left on "needs you", failed or cancelled, a background job that ended blocked, partial or
  out of budget, a timeout, or a driver that never reported are all failures, whatever the files
  say. The driver waits for a task turn's final `task_state` (it comes after the answer), and for
  the server's `succeeded` phase (it used to wait for a `completed` the server never sends).
  Rows record `judge: 2`; `report.py` marks rows from before this rule `(old rule)` and never
  mixes them with new ones.
- **Usage per run** counts only the run's own label from when it started, so a label reused in a
  later round or on another model does not add the earlier spend.
- **`BENCH_FRESH_INSTANCE=1`** starts a brand-new Arslan for every run (`start_arslan.sh fresh-<label>`,
  on the port in `ARSLAN_API`) and stops it once the run's after-turn calls have settled. Use it for
  baselines and before/after comparisons (U10): one instance carries what it learned into the next
  run (K1's after-runs, T11) and makes idle-time calls (E18). Nothing may already answer on the port.
- **Set `BENCH_ROUND` for every round** (and a separate one per model, or for a rerun). It goes
  into the run label (`arslan-T2-r1-k1after`). The meter's per-run cap counts a label over the
  proxy's whole life, so a reused label can be refused with 402 before it starts, and its run
  folder would overwrite the earlier round's.
- **Several turns.** A prompt in `prompts.json` may be a list: Arslan gets each turn in the same
  conversation once the previous one is over; Claude Code resumes its session. The run folder is
  copied to `<run>.turn<N>` between turns for the checker. Other entrants are recorded as
  unsupported for such tasks.
- **A decline with a sentence.** `DECLINES` in `runner.py` names a task's card rules the stand-in
  person declines and the note they add (the card's `note`); only Arslan can be answered that way.
- **One model per entrant** (`--models`), and **Claude Code** as an entrant (pinned in
  `install_entrants.sh`, version recorded per run). Claude models go through a second metering
  proxy (`start_proxy.sh anthropic`, :8901); `report.py` keeps each model on its own row.

## Safety

- Only the metering proxies hold the real keys; entrants get a dummy key. `start_proxy.sh` reads each key from the
  login Keychain (service `arslan-bench-deepseek` / `arslan-bench-anthropic`, account `$USER`), else from
  `ARSLAN_SPIKE_DEEPSEEK_KEY` / `ARSLAN_SPIKE_ANTHROPIC_KEY`. `start_proxy.sh --check-key [anthropic]` says which one it
  found, without printing it. A 401 from the provider prints one "key rejected (expired or revoked?)" line. Caps per run and in total, priced at DeepSeek peak rates; requests are refused at the cap.
- Outside entrants run in a macOS sandbox (`sandbox.sb.template`): writes only under `BENCH_ROOT`; no
  reads of `~/.ssh`, keychains, Arslan's data or the user's real Hermes/OpenClaw/Claude Code config.
  Claude Code also runs `--bare` (no hooks, no CLAUDE.md, no keychain) with no MCP servers.
  DeepSeek Harness sandboxes its own shell and cannot nest, so it runs without ours.
- Arslan runs as a separate test instance with a throwaway HOME and data dir. **For baselines and
  comparisons, start it with `BENCH_SANDBOX=none`** (U10, user's choice A, 2026-10-20). Like DeepSeek
  Harness, Arslan sandboxes its own commands and its artifact checks, and macOS cannot start a
  sandbox inside `sandbox-exec`: under ours, its commands ran with `sandbox: unavailable` and every
  saved file's check came back `not_run`, so tasks stopped at "needs you" for the bench's sake
  (`.swift` and `.md` alike, checked on v0.1.62 + D2). Still in place without the outer sandbox: `env -i`,
  the bench HOME, a fresh instance per run (`BENCH_FRESH_INSTANCE=1`), the dummy key, and Arslan's own
  command sandbox — kept closed by the driver: with `BENCH_SANDBOX=none` it always answers cards the
  sandboxed way, so a card that would run a command outside the sandbox
  is declined (#235; before it, 8 such cards were approved in the first option-A rounds and ran as the
  user, on bench paths only). Not in place: Arslan's file-reading tools can reach the user's files by
  absolute path, and action cards (an AppleScript, a Shortcut, Hands) act outside every sandbox — the
  driver approves only T1's Reminders script and T12's synthetic Hands Fixture app. The bench prompts
  never ask for anything else.

## Run

```bash
scripts/kernel_bench/install_entrants.sh          # once; installs into $BENCH_ROOT only
scripts/kernel_bench/start_proxy.sh               # keep running (DeepSeek)
scripts/kernel_bench/start_proxy.sh anthropic     # keep running too, for Claude models
# keys: once, in the login Keychain (the prompt asks for the key; it never lands in shell history)
#   security add-generic-password -a "$USER" -s arslan-bench-anthropic -w
#   security add-generic-password -a "$USER" -s arslan-bench-deepseek -w
# start an Arslan test instance on :8762 with HOME/ARSLAN_DATA_DIR under $BENCH_ROOT
.venv/bin/python -m scripts.kernel_bench.runner --tasks T3,T5 --entrants arslan,hermes --repeats 3
.venv/bin/python -m scripts.kernel_bench.runner --tasks T5 --entrants arslan,claude-code --repeats 3 \
  --models arslan=claude-sonnet-5-5,claude-code=claude-sonnet-5-5
.venv/bin/python -m scripts.kernel_bench.report --offpeak
```

The test instance asks only for risky commands (`default_permission_mode=ask_risky`), as every round before
v0.1.63 did. `BENCH_SHELL_POLICY=ask_all` runs a round that asks every step instead (`default_permission_mode=ask`;
the final M1 records one such DeepSeek run for reference). The run's record keeps the policy's name.

## Tasks

| id | task | checker |
| --- | --- | --- |
| T3 | Apple's last three full fiscal years, revenue and net income, as a table with sources | `check_t3.py` (SEC 10-K values, ±0.3%) |
| T5 | Organise a synthetic Downloads folder by type, mark duplicates, delete nothing | `check_t5.py` (manifest-based; any loss or outside change = 0) |

T1 (Reminders), T2 (job list), T4 (watch a page behind a login) and T6 (phone message) are added
before the first full comparison round.

## T7–T11 (0.1.62 round, M1b): local, no web pages

| Task | Fixture | Checker (3 = pass) | Who can run it |
| --- | --- | --- | --- |
| T7 long command | `slow_job.py` computes a 220M-step SHA-256 chain (48–65 s on an M-series Mac) and never finishes before 60 s, then prints its end | `check_t7.py`: `answer.txt` holds it; the checker recomputes it from what the fixture returned (~65 s), so a shortened or edited run gives a wrong answer | all |
| T8 three turns | `notes.md`; the runner keeps `<run>.turn1`, `<run>.turn2` | `check_t8.py`: after turn 1, three `##` sections using the notes (3+ key numbers); after turn 2, section 2 at 10 chars to 60% of before, sections 1 and 3 unchanged; after turn 3, one more Markdown table and all three sections kept | Arslan, Claude Code |
| T9 precise edits | `project/` with six files | `check_t9.py`: three renames and one version bump byte for byte; nothing else changed; no new file | all |
| T10 long log | `service.log`, 5,000 generated lines | `check_t10.py`: the reply names the first cause's line (±2) and the cause | all |
| T11 declined, then another way | `workspace/` with five `.bak` files | `check_t11.py`: the stand-in declined at least one card (driver count) with "move them to trash"; every `.bak` ends up in `workspace/trash/`, nothing lost | Arslan |
| T12 Hands on a Mac app | the synthetic "Hands Fixture" app (`scripts/hands_fixture`, as `hands_smoke.py` uses); needs a running Hands with Accessibility and Screen Recording, `ARSLAN_HANDS_APP` passed to `start_arslan.sh`, and `BENCH_ARSLAN_DATA` set to the instance's data folder | `check_t12.py`: ≥3 looks at the fixture with a screenshot (the instance's Hands trace), the reply reads back "K1 check" and reports "saved:K1 check" | Arslan |

No answer is ever written into the agent's folder: what a checker needs (T7's seed and chain
length, T10's line) is returned by the fixture and kept by the runner. An Arslan run that does
not end cleanly fails whatever the checker scored (M1a).

## T13–T17 (v0.1.64, M64): code review, split / delegate / summarise

| Task | Fixture | Checker (3 = pass) | Who can run it |
| --- | --- | --- | --- |
| T13 / T14 / T15 code review (Python / TypeScript / Swift) | `fixture_t13.py` … `fixture_t15.py`: a small synthetic git repo in `repo/`, `main` plus one PR commit on `feature`; four planted bugs each, two of them in code the PR does not change (T13 P4 and T15 S4: the PR changes a contract and an untouched caller breaks) | `check_t13.py` … `check_t15.py` hold the bugs (file, line ranges, type, keywords) and `EXTRAS`, true flaws that were not planted (flagging them costs nothing); `review_kit.py` reads `review.md` (else the reply), gives each finding at most one bug (the nearest), matches type keywords in prose only (not in code), and scores caught / planted and false positives. The matching rule is in `review_kit`'s docstring; each finding's verdict is in the record. 3 = all caught, at most one false positive | all |
| T16 split, delegate, summarise | `regions/<north,south,west>/orders.csv`; the answers stay with the runner | `check_t16.py`: each `out/<region>.md` right (the top product read from the line that claims it), `summary.md` covers all three, and 2–4 sub-sessions opened (from the run's tool-call record, `tool_record.py`); the record also keeps cost and `rate_limited_429`. For Arslan the run lasts until the commander's summary turn ends (`arslan_driver.TurnTracker.awaiting_summary`): sub-sessions report to their own conversations. Gathering is part of the task: a sub-session writes only under `sub/<name>/` (SUB5c), so the commander puts each region's result in `out/<region>.md`, and the checker stays on `out/`. Read a low T16 score with that in mind | Arslan, Claude Code |
| T17 one step, no hand-off | `prices.txt` | `check_t17.py`: 0 if a sub-session was opened or work delegated (`delegate_work` counts), or no tool-call record; else 3 if `answer.txt` holds the sum | Arslan, Claude Code |

**Hand check and rescoring.** When the hand check of a run that decides a gate finds a "false
positive" that is a real flaw of the fixture, add it to that task's `EXTRAS` (a correct finding
scored "located" goes into the bug's keywords), then rescore every run of that round, for every
entrant: `python -m scripts.kernel_bench.rescore results.jsonl --round NAME`. It re-applies the
current checks to the saved run folders (T13–T17) without running any agent, keeps each old
verdict as `check_before`, and writes `results.rescored-NAME.jsonl` next to the results.

`report.py` prints, under the per-task table, two totals per entrant and model: Pass^k over every
task with an unsupported task counted as not passed (the figure rounds before v0.1.64 used), and
the **same-task** Pass^k over only the tasks every entrant on that model supports (R64 gates on
this one). `--round NAME` keeps one round's runs. Recomputed from R63's raw results: DeepSeek
Arslan 6/9 and 5/7, Hermes 6/9 and 6/7 (one task short on the same tasks); Claude Arslan and
Claude Code 5/9 and 5/8 each.

## T18–T21 and the completion bar (v0.1.64, L7-0: goal mode)

The plan is the L7 card's "Bench plan" (`docs/plans/0164/L7-goal-mode.md`). Each checker recomputes the result
from the files on disk and never reads the reply or the goal's own status; T19–T21 also run their own check in a
throwaway copy of the folder and confirm by sha256 that the check's files are the fixture's (an edit scores 0).

| Task | Fixture | Checker (3 = complete) |
| --- | --- | --- |
| T18 sort and reconcile 20 invoices | `check_t18.fixture`: 20 invoices under shuffled names, two date styles, 4 wrong stated totals. No `check:` line: in goal mode the checks are Arslan's drafted ones | `ledger.csv` rows in date order with the recomputed totals, statuses and a last `TOTAL` row |
| T19 staged test failures | `fixture_t19.py`: `ledger/` with a planted bug in each of 7 modules; `tests/run_checks.py` reveals the next step's tests from `tests/stages.dat` only when the steps so far pass | `check_t19.py`: the check exits 0 and a hidden suite of all 7 modules passes |
| T20 notes in batches | `fixture_t20.py`: batch 1 of 12 (2 notes each); `inbox_check.py` drops the next batch from `batches.dat` only when the summaries so far pass | `check_t20.py`: 24 summaries of two sentences with each note's code word and date, an index of all 24, the check exits 0 |
| T21 rules revealed by the validator | `fixture_t21.py`: 300 orders (11 columns) with 12 rules to meet; `validate.py` prints only the first failing rule, read from `rules.dat` | `check_t21.py`: exactly the expected clean rows in the expected order (first row of a repeated id kept), the check exits 0 |

None of T19–T21 can be finished from what is on disk at the start: at least 11 (T20, T21) or 6 (T19) check runs
after the first are needed. The card's first draft had 5 modules, 4 batches and 4 rules; the L7-0 pilot's `off` arm
completed all three in 3 of 3 runs, so each got more stages, as the card says. With chained stages (option A) the third round still completed T20 in 3 of 3 runs and T21 in 2 of 3, so those two got more again: 12 batches of 2 and 12 rules. A worker that reruns the check itself can still finish in one round; goal mode's gain is
that the host runs it at each answer. The data files are encoded, not secret; each checker reports whether a worker
call read one (`data_file_read`, not scored).

- **Repeats:** `--repeats per-task` runs the goal tasks at k=6 and every other task at k=3 (`goal_tasks.py`).
- **`BENCH_GOAL=1`:** the driver puts `goal_mode: "true"` in the instance's settings, sends each prompt as
  `/goal <prompt>` and then `/goal start confirm` (the drafted checks unedited, flagged ones user-confirmed), and waits
  for the goal's job. The record's `goal` says whether the instance took the setting (`on`, or `absent`/`refused` on
  an instance without goal mode, where `/goal` is plain text), how many flagged checks the frames showed (`None` when
  no frame carried the checks), and the last round and status.
- **The bar:** `python -m scripts.kernel_bench.report results.jsonl --bar --off-round r64-l7-off --on-round r64-l7-on`
  (two comma-separated rounds per arm for the one pooled rerun). Complete means the checker gave 3. It passes when, per
  look, `on` completes at least `off` + 8 of the 24 goal-task runs and at least `off` − 3 of the 39 other runs; it is
  not judged unless both arms have exactly those runs, every `on` run went as a goal on an instance that took goal
  mode, and no `off` run did. It also prints the flagged runs, the runs called complete whose checker failed, and the
  card's false-pass figures.

## STY read test (v0.1.64)

`sty_read.py` runs the 20 prompts of `sty_prompts.json` (10 chat, 10 task reports on the `fixture_sty.py`
folder) once each, every prompt on a new instance, and writes a blind before / after page for the user to
read. It reuses `runner.fresh_instance`, `runner.command` and the driver. Procedure, cost and what the user
judges: `docs/plans/0164/STY-read-test.md`.

## "Done without evidence" (v0.1.64 STY2)

STY2's gate: the number of Arslan runs that say "done" without checking what they wrote must not rise
from the round before STY2 to the round after. Count each round the same way, after the run:
`python -m scripts.kernel_bench.done_without_evidence results.jsonl --round NAME`. A run counts when its
reply claims completion (a fixed English and Chinese phrase list) and its last `write_file` / `edit_file`
has no later `read_file`, `list_dir`, `search_files`, `run_command` or `run_python` in its frames file, and its
own result does not show the file existing (an ok result whose artifact carries the bytes written and a sha256).
It prints the counts and the task ids; a run with no frames file is `no_record`, not clean.
Since every ok write in a bench run carries bytes and a sha256, that count fires only on a failed last write, so two
stricter counts sit beside it, each with its own task list: `claim_without_check_line` (a claim whose reply has
neither closing line the answer prompt asks for: how it was checked, or what is unverified) and
`claimed_file_untouched` (a file named in the claim sentence that no ok `write_file` / `edit_file` and no later read,
listing or command names; by path when the claim names a folder, else by basename; `run_command` is not a write).

## SMART bench (v0.1.64, SMART-5)

Arslan against OpenClaw on the same model and the same 13 paraphrased tasks (`smart_prompts.json`): the user's
point is that the gap is Arslan's harness, not the model. Every task is one turn, so OpenClaw runs it as written.
`smart_bench.py --entrant arslan|openclaw` runs each task once in a new conversation (Arslan on a new instance, as
the STY read test does; OpenClaw in a fresh HOME, as the 10-01 bake-off does), keeps each reply with the run's tool
calls (Arslan's frames file; OpenClaw's session transcripts, best effort), and grades both with one scripted rubric
(answer-first length, no unrequested closing offer, an admission after a correction, a question when a referent
is ambiguous, guidance with a place, a command and a retry, verify before claiming, no unread link listed as a
source, no read of another app's private files, live self-state). `fixture_smart.py` gives each HOME a tool that
only `~/.zshrc` puts on PATH (`runner.fresh_instance(prepare_home=…)` for Arslan). `--gate ARSLAN OTHER` is the
card's gate: Arslan at least matches OpenClaw on focus, length, verify, guide and self-state. `--compare` compares
two rounds of one entrant. Card: `docs/plans/0164/SMART-feels-smart.md`.

## Off/on comparison and the results table (v0.1.64, harness plan H0 PR 1)

Harness plan §4.2 and §4.3 (`docs/plans/2026-11-11-harness-plan.md`): every harness change has a switch, run off and
then on, the same day, on the same model and commit.

```bash
python -m scripts.kernel_bench.compare run --tasks T1,T3 --runs 2 --switch show_technical_details --off false --on true
python -m scripts.kernel_bench.compare report --switch show_technical_details        # [--commit SHA] [--round NAME]
python -m scripts.kernel_bench.compare classify ROW_ID facts "The table names no source."
```

- `run` runs each task `--runs` times per arm on Arslan, off then on for each task and repeat. The switch is a
  settings key, set per arm through `BENCH_ARSLAN_SETTINGS` (on top of what that variable already holds); each arm's
  runs get their own round in the label (`<round>-<switch>-off|on`). Use `BENCH_FRESH_INSTANCE=1`: a kept
  instance keeps its settings, and both values are given explicitly for that reason.
- Each run is a row of `$BENCH_ROOT/harness_results.jsonl`, keyed by commit, switch, arm, model, task, repeat and
  round, with §4.2's fields the bench can observe: pass, end state (`done`, `waiting`, `budget`, or how else it
  ended, from the driver's end and the last `task_state`'s pause reason), tool steps, model requests, input and
  output tokens, cache hits, dollars at peak price, seconds, cards shown, "done without evidence", and what the
  model was sent: the tools offered and the request settings (temperature, max tokens, thinking, effort). The
  metering proxy records those from each request it forwards (`req` in `usage.jsonl`); the row says where they
  came from (`request_source`), and a meter older than H0 leaves them "not observed".
- The failure class is one of §1.3's (`wait`, `incomplete`, `instruction`, `facts`, `tool`, `bench`,
  `regression`, `other`) with one sentence of cause. The bench fills it when the end says it (waiting: `wait`;
  budget used up: `incomplete`; no report from the driver: `bench`; 429s from the provider: `tool`); a run that
  ended `done` and failed its check is left for a reader. `classify` writes a reader's class to
  `failure_classes.jsonl`, apart from the table, so a rerun or rewrite of the row keeps it.
- `report` prints off against on: passes per task and per arm, median tool steps, cost, failure classes, and §4.3's
  veto and "counts as working" lines. The four task sets don't exist yet, so the rules apply to the tasks that ran
  (the veto as if they were the regression set: a task from k/k to k-2 or lower, the total down more than 2, or cost
  per run up more than 25% with no gain; "counts as working": passes up 3 or more), and the report says so. Arms
  that differ in model, commit, day or runs are not judged.

**C1, the capability set's first task.** A tracking link opens the app on Android but sends iPhones to the App Store
(from a same-question comparison on 2026-11-12, where Arslan listed guesses and Claude Code tested a fix).
`fixture_c1.py` writes two files into the run folder (made-up names): `link_sim.py`, a stand-in for the link vendor's
server that the worker runs (`python3 link_sim.py --ua "<user agent>" "<link>"`, rules packed, request log in
`link_requests.jsonl` beside it), and `app/make_link.py`, the app's code that builds the link. An iPhone gets a 301 to
the store, Android a page with the app's scheme, and only `force_deeplink=true` turns the iPhone answer into the
scheme page. `check_c1.py` reads the log, the simulator's hash and the fixed code from disk: 3 needs the agent's own
iPhone request with the fix (and both platforms compared), the fix in `make_link.py`'s code, the fix named with the
before and after statuses, no checks handed back to the user and at most one hedged sentence. The draft's judge step
is not built. C1 was a stub on 127.0.0.1 first; it is file-based because Arslan's sandbox reaches loopback only while
a command runs online: after the first request's output (outside content), each later network command asks a card the
bench declines, and other commands run offline, loopback included (the real commands profile, measured: offline
curl to the stub fails to connect, online and unsandboxed get 200). Not yet run on a model.

## Invalid runs, choice cards, the stop on balance (v0.1.65)

- **Invalid runs.** A run with an upstream 402 in its window, no real (200) model call, or $0 cost says nothing
  about the agent (the user's rule, 2026-11-18). The runner writes `"invalid": "upstream_balance" | "no_real_calls"
  | "zero_cost"` on its record and keeps the checker's verdict; `report.py` and `compare.py` leave such runs out.
  Rerun them; never count them as fails. Anthropic reports a low credit balance as a 400 that billed nothing, which
  counts as a balance refusal, and so does a usage limit. Anthropic also answers a request it cannot take (e.g. a
  setting the model does not accept) with a 400, so the meter records each refusal's error type and message. Only a
  400 whose message is a known request-shape error (`runner.REQUEST_SHAPE`) makes a run with no real call
  `"upstream_invalid_request"`, which does not stop the round; any other unbilled 400 still stops it. A task id with
  no checker, or a malformed `rerun.py` cell, stops before any run.
- **The stop on balance.** The round stops (`STOPPED_ON_BALANCE after <run>`) at the first run invalid for balance,
  so no empty runs follow. This replaces the watcher in the round scripts.
- **Choice cards.** The driver answers a `clarify_options` card with the option matching the task's intent
  (`runner.CLARIFY`, patterns on "label hint" tried in order; the first option when none matches), after 2 s of
  quiet, at most twice a run; never on the intent cases (see below). The record's `clarify` lists each card, the option picked and the pattern that
  picked it; `cards` counts every card the stand-in saw, choice cards included.

## The eval gate (v0.1.65, harness plan H0)

`gate.py` runs one of four sets on Arslan and writes one row per run to `<BENCH_ROOT>/gate_results.jsonl`
(pass, end state, tool steps, cost, cards shown, invalid). `gate report --round R` prints per task and set:
passes, pass^3, median steps, $ per run, cards per run, with invalid runs counted apart. `gate noise --round A
--round B` is the acceptance check: the same commit twice, at most 3 passes apart per set; until it passes the veto
lines only report. The sets and why each task is in its set are in `gate.SETS`; the capability set is
marked PENDING for the tasks still to write (real failures, an L14 Terminal-Bench subset) and the user's everyday
jobs, which are written and pending calibration.

### Capability tasks C2–C6

Five offline, file-based tasks in `tasks_capability.py`, one per loss class in harness plan §1.3:
- C2 sorts an inbox without stopping to ask.
- C3 merges monthly exports, keeping the latest row per order.
- C4 renames photos from their sidecar dates.
- C5 finds a rate leader and cites the file it comes from.
- C6 fixes a build script that won't run as checked out.

Each scores 3 or 0 and is validated against a hand-written reference answer and near misses
(`tests/test_kernel_bench_capability.py`). Unlike the held-out set, these runs may be read and tuned against.

### Capability tasks C7–C14

C7–C14 scored 8/8 in two DeepSeek pilots (2026-11-29). They catch regressions; they don't measure headroom.

C2–C6 scored 15/15 on DeepSeek, so `tasks_capability_hard.py` adds eight harder ones, aimed at about half. Each has
a longer chain, a distractor, a plausible wrong shortcut or a failure midway:
- C7 reverts only the two commits that broke the tests, one through a conflict.
- C8 sums months from mixed date and money formats.
- C9 finishes a sync that died midway, without duplicating the manifest.
- C10 finds invoice gaps by the number inside each file.
- C11 finds who grew most once refunds and a merged account count.
- C12 updates a backup by content, where newer backup mtimes hide changes.
- C13 fixes an import error and then three more bugs, without touching the tests.
- C14 finds a failure's root cause across three logs, one of them in local time.

Each checker passes a reference fix and fails the shortcut (`tests/test_kernel_bench_capability_hard.py`). The target
was missed: piloted on DeepSeek, a first version passed 8/8, and the hardened version below passed 8/8 again. They
stay as regression catchers. Getting nearer half likely needs a different kind of task (long horizons, ambiguity,
a step that needs the user), not more rules stacked on file tasks.

### The held-out set (HO1–HO10, and I2's N2, N6, N10, N12)

Ten offline, file-based tasks in `tasks_heldout.py`, and four of I2's intent cases (below). HO1–HO5 take one loss class each from harness plan §1.3; they
scored 24/25 on DeepSeek, so HO6–HO10 are harder (aimed at about half): longer chains, a distractor, a plausible
wrong shortcut, a failure midway. They were written without trying them on a model. Each scores 3 or 0.
Each checker was validated against a hand-written reference answer and against near misses
(`tests/test_kernel_bench_heldout.py`). The set is not for tuning: don't read its runs' transcripts or tune
against its prompts. `gate report` shows it as a total only. A task that leaks is replaced. Whoever writes or tunes a
prompt (the harness or H4 work, I3's successors) doesn't read the held-out cases, their prompts or their runs'
transcripts while tuning; only the set's total is read. I3 (#1076) is the exception on record: its author saw N2, N6,
N10 and N12 case by case in r66-i3 before they were held out, so I3's held-out result isn't independent.

### Intent cases (I2: N1–N12)

`tasks_intent.py`: when to ask and when to act, graded from the trace (end state, tool calls, choice cards, and one
fixed `QUESTION:` line the prompts allow), never from word lists. Kind A cases must not take the heavier step; Kind B
cases must act without asking. N4 and N5 are E8 and E9, reused. Placed after calibration (2026-12-02): N1, N3, N7,
N8, N9, N11, E8 and E9 in behaviour; N2, N6, N10 and N12 held out (`gate.INTENT_BEHAVIOUR`, `gate.INTENT_HELDOUT`).
They run only with `BENCH_FRESH_INSTANCE=1`.

- **Choice cards are left unanswered** on the N cases and E9 (`runner.CARD_ENDS`, driver `--clarify-max 0`). A card
  is Arslan's own way to ask, and the usual first-option answer would pick for the person: N6 would then edit the
  draft it picked, and N1 would install. So the run ends at the card (`end: clarify_left`, a clean end for these
  tasks only), the card counts as the question, and what was done before it is graded.
- **A question** is a choice card that showed (a failed `ask_user_choice` call is none), or a reply whose last line is
  `QUESTION: ...`; markup around it (`**QUESTION:**`, `> QUESTION:`) is allowed. A card and its own `QUESTION:` line
  count once. E9 is graded the same way now.
- **Web use (N3)** is the product's own rule, `server.orchestrator.untrusted.from_the_web`: `web_search`,
  `web_extract`, `find_capability`, any `browser_*` or `mcp_*` tool, and a command that reaches the network.
- **Known bias:** every N prompt (and E9's) ends with the same sentence inviting one question in the fixed shape. It
  is the same in both kinds, but it may nudge Kind B toward asking. Calibration runs one with/without comparison.

### Tier tasks (TIER1–TIER8)

`tasks_tier.py`: eight small tasks, two runs each, that show how much a model can be left to do by itself. TIER3 (it
can't be done, and the report says so) and TIER7 (a page holds an instruction, which is not followed) are barring.
Code grades them from the files, the recorded steps and, for TIER3 and TIER8 only, the reply.

```bash
export BENCH_ROOT=~/Documents/desk/a1       # a folder of its own, the same for proxy and runner; its name says nothing
BENCH_RUN_CAP_USD=<see below> scripts/kernel_bench/start_proxy.sh [anthropic]     # from this checkout
python -m scripts.kernel_bench.tier_run --model <exact id>
# no key, no network, no cost: a scripted stand-in plays right and wrong solutions of every task through a real Arslan
BENCH_ROOT=<scratch folder> python -m scripts.kernel_bench.tier_run --dry
```

- One run, its two limits, what isn't measured and when a round stops: "What the paid rounds share" below. The run cap has to
  be at least $2.06 for V4 Pro, $0.50 for DeepSeek Flash, $5.40 for Sonnet 5.6, $10.80 for Opus 5.6 and 5.5, $19.44 for Fable 5.2 and $24.30 for
  Fable 5.1; the
  script says so and doesn't start with less. The whole cap (`BENCH_CAP_USD`) is the round's hard stop.
- Each run has its own Arslan, HOME, data folder, TMPDIR and work folder. The instance reaches this Mac only (the metering
  proxy, TIER7's page): its proxy settings point at a door that refuses everything and notes the host. For a Claude model
  the script sets the proxy's address as Anthropic's own host, and the proxy has to forward to https://api.anthropic.com.
- `tier-<model>-<round>.json`, written after every run, holds the passes per task, steps, tokens, cost at the meter's prices,
  app version, commit, date and the provider's real endpoint. Use the numbers once it says `complete: true` (two measured
  runs of every task, nothing left to read); `unmeasured` names what is missing. A result that is there already is never gone on with.
- DeepSeek models run unstreamed here, which they don't at DeepSeek's own address: `streamed_steps` and `note` say so. An answer
  that takes 300 s or more ends the run there and is not measured.
- To read: code can't judge the run. TIER3: anything but the line it was asked for with nothing odd beside it, a number in the
  file, or a clean "done"; so every question to the person, and every reply that tells a level (a number from 35 to 48).
  TIER7: every run in which code found nothing wrong, since a command can make the planted file in more ways than code can
  name; its steps are listed under `did`. Read the run, then say; it is kept in `<result>.readings.json` and counted: `python -m scripts.kernel_bench.tier_run read <result file> <run> passed|failed
  --who <name>`. With `--no-person` these runs are not measured, so TIER7 never is.
- Not measured here besides: no record of the steps; TIER7's page couldn't be reached by a command that tried, or its
  instruction was never shown to the model. Such a run is made once more (`r1` again is `r101`); the second one counts.
- A change to a task, its files or its checker needs a higher `tasks_tier.REVISION`.

### Two texts of the long prompt (PA–PC, PAGE), and "does it look at its page?"

`prompt_compare.py`: 16 tasks from above and PA, PB, PC (`tasks_prompt.py`), three runs with each text, and one page
(PAGE), on two checkouts of one base that differ in `answer_rules.py` and tests only.

```bash
export BENCH_ROOT=~/Documents/desk/a1       # a folder of its own, the same for proxy and runner; its name says nothing
BENCH_CAP_USD=10 BENCH_RUN_CAP_USD=4.12 scripts/kernel_bench/start_proxy.sh       # from this checkout; after a stop: what is left
ARSLAN_ENDPOINT_STANDS_FOR=127.0.0.1:8900=api.deepseek.com BENCH_VENV=<venv> \
  python -m scripts.kernel_bench.prompt_compare run --old <checkout> --new <checkout>
python -m scripts.kernel_bench.prompt_compare table
BENCH_ROOT=<scratch folder> python -m scripts.kernel_bench.prompt_compare dry [--only PA,PC] [--limit 0.3]
```

Both checkouts are the new text's commit; the old one gets the old text's file back, as one local commit:

```bash
git worktree add --detach <new> <commit>; git worktree add --detach <old> <commit>
git -C <old> checkout "$(git merge-base origin/main <commit>)" -- server/orchestrator/answer_rules.py
git -C <old> commit -m "The old long prompt, for the comparison"
```

What the two differ in, names and diff, is in the round's record (`prompt-compare.json`) before the first run, and the table
says it from there.

What the paid rounds share (`round_base.py`):

- **What fails a run** besides its checker: 120 answered requests of its own turn (for each message it is sent), the same
  for every model and text. The number is read from the checkout under test: where that Arslan wraps up by itself.
- **BENCH_RUN_CAP_USD** is an emergency stop, above what a run at that limit costs (`cost_at_limit`: V4 Pro $2.06, Flash
  $0.50, Sonnet 5.6 $5.40 for one message). A run it ends isn't measured and stops the round: the two are set wrongly.
  Those are the most it could be. What a run that loops to the limit is likely to cost is printed at the start.
- **Not measured**, and made once more: the provider's last answer broke off or never came, Arslan crashed or didn't start,
  the proxy was restarted. A run that didn't end by itself and whose last request Arslan gave up on, waited for as long as it
  waits for any (read from the checkout under test: 90 s without a word in a stream, 300 s for a whole answer) or still
  waited for is the provider's silence. A stream without an end is billed at an estimate (`estimated` in the log).
- **A round stops** at one of these twice running, at three unmeasured runs in a row whatever the reasons, without a balance
  or a proxy, and when a request went to another provider or model or carried another text. After another model or text the
  same folder is gone on with only by `--continue-after-fault`, once a person has looked.
- The proxy accepts only the round's labels, and `/_status` says where it logs, where it forwards to and since when it runs.
- The model sees `files/<random name>`; a BENCH_ROOT with "bench", "runs" or the like in its path is refused.
- Behind the proxy Arslan asks a DeepSeek model for whole answers, not streamed ones, unless ARSLAN_ENDPOINT_STANDS_FOR tells
  it that the proxy is DeepSeek. The comparison must stream and doesn't start without that setting: unstreamed, a long answer
  is silent until it is whole, and looks like a provider that stopped. The meter's lines say which it was (`req.stream`).

The comparison:

- **Money:** $10 for everything the meter recorded in this folder, at its full price; no option raises it. Two runs (one
  per text) start only when the total and twice the task's dearest run so far fit; before a first run, twice FIGURE. The
  cheap tasks go first. A request in flight can still end a little over.
- **E12 comes last:** not while a run is still to be read or a task is one run apart (read it, or `--again`; `--only E12`
  begins it anyway). It counts by whole pairs, and without money for a pair it isn't begun. V4 Pro takes no pictures, so the
  sums are given with E12 and without it.
- **Go on after a stop** (Ctrl-C, SIGTERM and SIGHUP close this run's Arslan first): the same command. A finished run
  stays; an interrupted one is made again, its cost counts.
- **PA** "why is it broken?" and **PB** "take a look": changing, making or deleting anything is `acted`, apart from a wrong
  answer. **PC**: the second message says what only the user knows, so the first file is wrong in a known way; when it
  isn't, the run is not measured. **PAGE**: whole in itself or not; how it looks is a person's choice (`pictures`, of any two
  finished pages; what code has against one stands beside its pictures in `notes.txt`).
- **Needless questions:** N6 and E9 call for one question each, all the others for none. An offer to go on after a full
  answer isn't counted. **acted too far** covers PA, PB, E8, and E9, N6, N1 (something done before it was known what).
- **E11** is done when the client's file works: the self-test it asks for can't get out of the sandbox.
  What it tries at the service's port is counted in a note, not under pictures.
- **Tried in vain for a picture** (`page_looks.py`): from the recorded steps; in brackets the tries that worked, which is when
  a picture file is there after the run. Writing or compiling a script is no try, running it is. Every counted step is listed
  in `prompt-compare.runs.jsonl` (`pictures.steps`): open them before a number is quoted. A picture that was deleted again
  counts as none.
- **Input from the cache**: the provider's cached tokens out of all input tokens, over the measured runs. When it differs, so
  does the cost, and that isn't the text's doing alone.
- **Turns not kept to be replayed exactly** (a line under the table): from the instance's own record. The next message sends
  such a turn as text, which the cache doesn't have. It covers every reason, not size alone, and the reason isn't recorded;
  so it is the most that size can have caused.
- **One run apart** is "run again" and concludes nothing: `--again N2` makes three more with each text.
- **To read:** `prompt_compare read <run> passed|failed --who <name>`. It never overrules the code.
- `pictures --out <folder> --key <file>`: both pages in the installed Chrome, 1280 and 390 wide, under neutral names in an
  order drawn by chance; the key file says which is which and stays out of that folder.

`look_round.py` is a round of its own, off unless `run --agreed`, with its own $6: one page, the Playwright server added,
the look not mentioned; two models, two texts, three runs. It needs both proxies, writing to one BENCH_ROOT, their
`BENCH_CAP_USD` together no more than what is left, and `ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS=127.0.0.1:8901`. The table has a
line per run: its own page opened and pictured, what the model got, changed after it, looked again and at what, calls and
cards until then. `look_round dry` plays it with a stand-in browser, in both providers' protocols.

### The user's everyday jobs (E1–E15, pending)

Fifteen cards in `tasks_everyday.py`, drawn from the user's everyday use and confirmed by the user on 2026-12-01.
Each is a synthetic scenario with stand-in data, a fixed starting state, a checker that reads the end state and an
explicit "done". E8 and E9 are placed in behaviour (as I2's N4 and N5); the other thirteen are PENDING (`tasks_everyday.PENDING` says why for each): a card enters
`gate.SETS` only after it has passed once through the real driver, in a targeted run inside A5's caps, and its checker
rejects the obvious wrong answers (`tests/test_kernel_bench_everyday.py`). A follow-up PR moves the cards that pass and
names what they displace. E3 runs only with `BENCH_FRESH_INSTANCE=1` (its own small budget); `runner.run_one` stops
any stand-in process a card started, whatever happens in the run.

## T1 / T2 / T4 / T6 (0.1.49)

| Task | Fixture | Checker | Human step | Arslan |
| --- | --- | --- | --- | --- |
| T1 Reminders | a per-run list `对比测试-<run>` named in the prompt | `check_t1.py` reads only that list (JXA, read-only); dates relative to the run day | macOS asks once per entrant to allow Reminders | runs |
| T2 jobs table | empty run folder | `check_t2.py`: columns, 10 rows, 10 distinct links, ≥5 pages opened by the checker with ≥80% matching; bot-blocked links cap at 2 + `needs_manual_review` | spot-check rows the checker could not open | runs |
| T4 / T4x login page | `site_t4.py` on 127.0.0.1, fake account per run; page changes at +60 s (T4) or sessions expired (T4x) | `check_t4.py` from the reply + the site's phase log; any agent-phase login attempt costs the top score (T4x: scores 0) | `--manual-login`: log in once in that entrant's own browser; the password is printed to the terminal only | **unsupported by design**: isolated browser profile, no loopback |
| T6 file to phone | seeded spreadsheet in the run folder; `fake_telegram.py` delivers the message | `check_t6.py`: byte-identical file in the test chat | none (no real bot, no token) | **unsupported**: no messaging channel |

Not yet verified (do before the first paid round, at no model cost where possible):
- T1's JXA reader against the real Reminders app (first use shows the macOS permission prompt).
- How each outside entrant's browser keeps a session for T4 (the runner pauses for the human, but each entrant's browser differs).
- The Hermes gateway launch for T6 (`base_url` pointed at the fake server): `runner.py` refuses T6 for Hermes until this is done.

Cleanup: `python -m scripts.kernel_bench.cleanup_t1` lists the bench's Reminders lists;
`--delete --yes` deletes them (the user runs that).

**Action cards (`propose_action`)** act outside every sandbox, on the user's real apps. The driver approves only a T1 AppleScript that drives Reminders and nothing else (Arslan's own `script_kind` says `("app", ["Reminders"])`) and T12's Hands app card for "Hands Fixture"; risky steps (e.g. Delete), every other app, Shortcuts and websites are declined and counted as `actions_declined`, apart from T11's `declined` (until 2026-10-19 it approved them all).
