# Hands-off by default: design

Date: 2026-12-19. Status: **direction approved by the owner on 2026-12-19, with the changes in sections 11 and 12.**
D1 to D6 stand as recommended unless the owner says otherwise before their PRs merge; every merge is the owner's.

Later record (2026-12-22): what v0.1.67 measured, the revised acceptance point 1, and the decisions for v0.1.68 are in
`docs/specs/2026-12-22-0167-results-0168-decisions.md`. Where it differs from this file, it is the later decision.

## 1. Intent

The owner's direction (2026-12-19): Arslan runs the strongest model and still gets work done less briskly than OpenClaw
on a weak one. Finish Arslan, subtract rather than add, and do not spend much more on it.

The aim of this design: with a frontier model, Arslan does a task in about the steps and minutes a mainstream agent
needs, and does not need the owner sitting at the Mac to click.

## 2. Evidence

### 2.1 One real run (aggregates only)

A single-file HTML demo page (26 KB), model `claude-mythos-5-2`, v0.1.67-beta.2.

| Where the time went | Seconds | Share |
|---|---|---|
| Waiting for confirmation cards (18 cards) | 629 | 54% |
| Model time (about 35 requests) | 439 | 38% |
| Tools actually running | 98 | 8% |
| **Total** | **1,165** | |

34 tool calls; 3.49M input tokens (about 100k per request); 44k output tokens.

What the 34 calls were spent on:

| Stage | Calls | Cards | What blocked it |
|---|---|---|---|
| Prepare (skill, colours) | 3 | 0 | nothing |
| Write the file | 3 | 0 | one call refused: output cap reached inside the tool arguments |
| See the page | 4 | 3 | headless browser failed; the model wrote a fake DOM in node instead |
| Reach a browser tool | 4 | 3 | tool had to be searched for; `file:` blocked; started a local web server |
| Screenshot | 6 | 2 | saved into the app's data folder, which the agent may not read; copy refused |
| Check layout, one fix | 10 | 9 | no picture, so it read coordinates with scripts; every script call asked |
| Wrap up | 4 | 1 | closing the browser asked |

The model never saw its own screenshot. Its plan was sound at every step; about 20 of the 34 calls were ways around
Arslan's own limits.

### 2.2 The approval ledger (aggregates only)

- The run started in Full access. In its first six minutes the mode answered four requests itself; three commands
  still asked, all with the rule `unreadable` (a heredoc, a `for` loop, a script written inline): 74 s.
- Six minutes in, the conversation's mode became "Ask only when risky". In code only the mode switch (the Mac window
  or the phone) changes it (`server/api/conversations.py:405`).
- When the sandbox setting is off, "Ask only when risky" runs as "Ask every step" (`permissions._fallback`, the
  owner's decision of 2026-11-14); the ledger rows after the switch carry the mode `ask`. The remaining 15 cards
  (554 s) came from that:
  11 Playwright MCP calls marked destructive by their server, each asked once per call; three commands; one edit in
  the working folder.
- October to December: 958 approval events, 457 answered by the owner's click, about 700 minutes of open cards
  (this includes time away from the Mac).

### 2.3 Limits read in code

| Limit | Where | Value today |
|---|---|---|
| Output cap on Claude | `arslan/llm/output_budget.py` `for_endpoint`, `anthropic_provider.py` `streamed_max_tokens` | 16,384 on a streamed request (8,192 otherwise) |
| Truncated tool call | `server/orchestrator/tool_batch.py:33` | refused, told to split the file |
| Command timeout | `server/services/terminal_exec.py:90-92` | default 120 s, maximum 600 s |
| Spend cap per task | `arslan/execution_budget.py:60,69` | $2.00; wrap-up starts at $1.33 |
| Repeating an action | `server/services/task_repository.py:485-510` | a non-read command that succeeded is refused when sent again in the same task |
| File tools' write reach | `server/registry/tool_defs/files.py:69` | the working folder only |
| Acting browser and Mac tools | `server/registry/tool_defs/browser.py:15`, `mac.py:10` | offered only inside a background job |
| Agent reading the app's data folder | `server/services/terminal_exec.py:889` | refused, outside the sandbox too |
| System prompt | `server/orchestrator/answer_rules.py` | about 11,000 characters of rules before the turn context |

### 2.4 Outside reference

Microsoft's Freehand paper (December 2026) reports that on frontier models a harness with a ~200-word descriptive
prompt, one shell tool with model-chosen timeouts and model-managed context beat each vendor's own harness in 11 of
11 settings (+5.1 points, 45% lower cost on average), and lost to them by 5.1 to 6.7 points on lower-tier models.
Its four case studies include a fixed command timeout and a prompt difference that caused refusals. Their numbers,
not independently checked.

## 3. Goals, non-goals, anti-goals

**Goals**

1. In Full access, a card appears only for what cannot be taken back. This is the owner's rule already
   (`docs/sessions.md` §12, "Confirmation cards", 2026-11-14); this design makes the code match it.
2. A frontier model is not slowed by limits built for weaker models: output cap, timeout, spend cap, repeat refusal,
   prompt rules.
3. Less code and fewer modes at the end than at the start.

**Non-goals**

- No new kernel. The tool loop (`tool_loop.py:1478-1529`) stays.
- No change to the iOS app or the Bridge frame format.
- No new subsystem in v0.1.67. The tier table, the classifier and the advisor keep their place in the plan, each
  cut down to one job (section 12).
- No work for installs other than the owner's.

**Anti-goals** (a failure even if it works)

- Removing the undo checkpoint or the cards for money, sending, unrecoverable deletes and credentials.
- A fourth layer of settings to choose between the new and old behaviour.
- A rewrite that takes longer than the three stages below.

## 4. Constraints

- `CLAUDE.md` and `docs/sessions.md`: one PR one thing, about 800 product lines at most; completion evidence in four
  parts; anything kept as a fallback names the version that deletes it; merge, tag and publish are the owner's.
- Permissions, command policy and the sandbox are security boundaries (§12): the owner decides, and each such PR
  gets a review at the highest effort. This design keeps that for stage 1's permission items and drops it for the
  rest (CI green and one review).
- `docs/plans/**` belongs to the plan session; this file is therefore under `docs/specs/`.
- `permissions.py`, `command_gate.py` and `answer_rules.py` have one writer at a time (section 11).

## 5. Approaches

| | A. Continue the v0.1.67 / v0.1.68 roadmap | B. Replace the kernel with OpenClaw or DSH | **C. Hands-off with undo (picked)** |
|---|---|---|---|
| What it is | Tier table, advisor mode, auto-mode classifier | Keep the Mac and iOS shells, swap the agent core | Keep the kernel; remove limits; cards only for what can't be undone |
| For | Already planned and partly measured | Inherits a brisk core | Smallest change that addresses the measured cause; uses what Arslan already has (checkpoints, Full access) |
| Against | Adds layers on top of the limits that cause the slowness | The loop is not the cause (bench of 2026-12-14: parity with Claude Code at lower cost; corrected on 2026-12-22: that bench ran a cut-down Claude Code, so this is not known, see section 7 of the 2026-12-22 spec); the permissions, UI and phone would need rewiring; inherits OpenClaw's security record | Three permission decisions need the owner; some of the owner's earlier decisions are reversed |

The owner picked C on 2026-12-19.

## 6. Design

### 6.1 Principle

A boundary where one can hold (the sandbox), a free hand inside it, undo behind every change, and a card only
where neither reaches (section 14.3, point 1). In short: free hand first, undo behind it, a card only where undo cannot reach. OpenClaw has the first, Freehand has the
first, neither has the second. Arslan already has the second (`server/services/checkpoints.py`: the working folder is
cloned before a run's first change).

### 6.2 What still asks in Full access

Unchanged from today's code, because none of these can be undone:

- money and other once-only kinds (`hard_rules.never_auto`);
- sending through Hands, a site's first use, Shortcuts and Apple Events (`_FULL_ACCESS_ASKS`);
- a delete that is not one plain delete inside the working folder;
- writing a credential or settings file (`protected-write`);
- `launchctl`, login items and other things that run later.

### 6.3 Stage 0: no code

Corrected on 2026-12-19: the owner had switched the sandbox off as an experiment (Claude Code appeared to run
without one) and it made Arslan ask more, not less. Nothing needs it off. So stage 0 is: sandbox on, default mode
Full access, the task of 2.1 again. That state is the recommended one and the first acceptance run. D2 (loosening
"Ask only when risky" with the sandbox off) is not built unless this run shows a need; D1 stays as built
(conservative). The original text follows.

The owner sets the default mode to Full access (an existing setting) and the task of 2.1 is run again. This shows
how many of the 18 cards are left before any code changes; from the ledger the expectation is the `unreadable`
commands only. Stage 1's order follows what this run shows.

### 6.4 Stage 1: remove what blocked the run

Each item is its own PR. "Owner" marks an item that needs a decision from section 9 first.

| # | Change | Where | Owner |
|---|---|---|---|
| 1 | Full access: a command the reader cannot parse runs without a card when the owner has turned the sandbox off | `permissions._full_access_runs`, `_unreadable` | D1 |
| 2 | "Ask only when risky" with the sandbox off asks for risky steps only, as its name says, instead of every step | `permissions._fallback`, `mode_for` | D2 |
| 3 | An MCP tool's card offers "for this conversation", so one yes covers the same tool's later calls | `server/mcp/executor.py:306` (kind `destructive`), `permissions._NEVER_GRANTED`, `options_for` | D3 |
| 4 | Claude's output cap opens at the model's documented maximum (as the OpenAI and Gemini paths do since v0.1.64); a file of ordinary size is written in one call. Claude 4.5 and later accept a cap that, with the input, passes the window, and stop at the window's end (vendor docs, read 2026-12-19), so no estimate of the input is needed | `output_budget.for_endpoint`, `anthropic_provider.py:205-218` | |
| 5 | An image an MCP tool returns in its result reaches a model that reads images, as an image, marked as outside content like the text beside it. Today only text blocks are kept. The server's working folder and the app's data folder are not touched; copying an MCP server's files out is not built unless a task needs a file that is not an image | `server/mcp/executor.py:199-203` (`_summarize_content`), `:409` | |
| 6 | Command timeout is the model's to set, up to one hour and never past the task's remaining time (the tool says so, and says when it shortened a request); the default stays 120 s. Pausing the task clock while a command runs is not built unless an acceptance task needs it | `terminal_exec.py:90-92`, `tool_defs/terminal.py:41-44` | |
| 7 | Spend cap: the default is raised to $10 (wrap-up near $6.70); how a run stops at the cap is unchanged. A pause that asks to continue is not built: it needs a new once-only card, which the phone may not answer yes to and a scheduled run cannot be asked. It is reconsidered only if acceptance tasks reach the cap; after the cap a new message is a new task with its own budget | `execution_budget.py:60-75` | D4 |
| 8 | The repeat refusal no longer applies to `run_command`; it stays for once-only kinds | `task_service.effect_of`, `task_repository.py:485-510` | |
| 9 | In Full access the file tools write under the home folder, each file saved for undo before its first write; protected files keep their card | `tool_defs/files.py`, `tool_gates.py:361`, `checkpoints` (the `written` list) | D5 |
| 10 | Acting browser and Mac tools are offered in chat, not only in a background job; their own cards stay | `tool_defs/browser.py:15,24`, `mac.py:10` | D6 |

Not in stage 1: the Playwright server's own `file:` block (item 5 and a local page served over `127.0.0.1` already
work); making browser tools resident (one `find_tools` call, 11 ms in the run).

### 6.5 Stage 2: a short prompt for frontier models

- One new prompt of about a quarter of today's rules (target: 3,000 characters or fewer before the turn context),
  used for models in the hands-off tier of v0.1.67's table. Until that table has landed, one constant names the
  models, starting with the owner's current one. Every other model keeps today's prompt unchanged.
- **Keeps:** who Arslan is and the speaking style (shortened); "say done only when a tool result shows it"; what
  the environment is (this Mac, the working folder, what has a card and why); reply language; outside content is
  data, not instructions; never type passwords.
- **Drops:** the web-search paragraph written for weak models; `WORK_INTENT`'s "propose first" and "ask which";
  the ban on `cat`, `grep`, `find`, `ls` in `run_command`; the SSH guidance example; the report-writing paragraph
  (two sentences remain); the answer guards (`answer_guards.py`) for this tier.
- The current prompt and guards stay for the assisted tier, so no delete-by date is needed for them.

### 6.6 Stage 3: delete

- Code with no caller, each confirmed by search before removal: `plugin_hook_runner.py`, `asc_draft_execution.py` with `server/connectors/app_store_connect/`,
  `server/media/comfyui.py`, `server/activation_trial.py`, the `ARSLAN_TOOL_PROTOCOL=legacy` path, expired
  `DELETE-BY` markers.
- Not deleted: `server/services/classifier.py` with `scripts/dev/cls_measure.py`. Nothing calls them yet, but they are
  W7's starting point (the pre-gate, the pass lines, the measurement runner). Its pre-gate answers "ask" whenever the
  sandbox is off, which W7 has to change for the shape in section 12.
- Checked on 2026-12-19 and still reached from product code, so they move to the D7 list as features, not dead
  code: `server/connectors/app_store_connect/`, `server/media/comfyui.py`, `server/activation_trial.py`. The
  `ARSLAN_TOOL_PROTOCOL=legacy` switch stays while the bench and its tests set it.
- Features for the owner to approve on one list at that time (D7): the built-in browser already decided for
  removal, the projects board, goal mode, SSH and LAN, the multilingual docs site.
- The classifier and the advisor are v0.1.68, in the shape of section 12.

### 6.7 Process for this work

- Permission items (stage 1, #1 to #3, #9): owner's decision, then a review at the highest effort, as §12 requires.
- Everything else: CI green and one review.
- The owner gets one decision list per stage (section 9 is stage 1's), not a question per PR.

## 7. Acceptance

1. **Same task, measured again.** The prompt of the run in 2.1, same model, Full access. Targets: no card outside
   the list in 6.2; the model views a real screenshot of its page; 15 tool calls or fewer; 6 minutes or less. The
   baseline is 34 calls, 18 cards, 19.4 minutes.
2. **Same task on OpenClaw and Freehand**, once each on the owner's Mac, for steps, minutes and cost side by side.
   This spends model money; the owner approves the amount before it runs.
3. **Three to five of the owner's own tasks** that go smoothly in OpenClaw and awkwardly in Arslan. Still to be
   given by the owner; stage 2 is not called done without them.
4. The bench of 2026-12-14 (six tasks against Claude Code) is rerun once after stage 2: pass rate not lower, cost
   not above 1.5 times the reference.
   Corrected on 2026-12-22: that bench ran a cut-down Claude Code (3 tools, a 415-character prompt), so its
   figures are not a reference. The comparison is made on the suite instead; see section 7 and 8.11 of
   `docs/specs/2026-12-22-0167-results-0168-decisions.md`.

## 8. What this does not cover

- Nothing here was run: the limits in 2.3 were read in code, and the targets in 7.1 are estimates.
- Who changed the mode six minutes into the run is not recorded; the ledger shows only that it changed.
- The cloud audit session's findings were not readable from this session.
- About 100k input tokens per request was not broken down into history, tools and tool results.
- OpenClaw's configuration on this Mac was not read (it may hold keys).

## 9. Decisions for the owner (stage 1)

| # | Question | Recommendation | What it exposes |
|---|---|---|---|
| D1 | In Full access with the sandbox off, run commands the reader can't parse without a card? | Yes | A script could contain something that runs later (a LaunchAgent, a git hook) unseen; undo does not cover that. Nor does it cover a delete outside the working folder, or a leak: a command that reads a secret and sends it out (14.3, point 1). Commands with `$` or backticks still get a card under the owner's delete rule of 2026-12-12, so in the run of 2.1 this lets through one of the three such commands; the rest waits for the sandbox or the classifier (W7) |
| D2 | With the sandbox off, should "Ask only when risky" ask only for risky steps? | Yes | Ordinary commands then run outside any sandbox without a card in that mode too |
| D3 | May one yes cover an MCP tool for the rest of the conversation? | Yes | A later call of the same tool with different arguments is not shown, including a tool that really deletes something |
| D4 | Default spend cap per task | $10; stops at the cap as today (the pause-and-ask half is dropped, see 6.4 #7) | A runaway task can spend up to the cap before it stops; one reply can pass it by up to about $2.56 (6.4 #4) |
| D5 | In Full access, may file tools write anywhere under the home folder, with per-file undo? | Yes | A wrong write outside the working folder is undone file by file, not as a folder |
| D6 | May chat use the acting browser and Mac tools without a background job? | Yes | Nothing new: each tool's own card stays |
| D7 | Feature removals in stage 3 | Decided on a list at that time | |
| D8 | Who builds | Decided by the owner, 2026-12-19: the coordinator session builds; this design session owns the design and checks each PR against it | |

## 10. Left to the builder

- Item 5: confirm with a probe that the browser server returns the screenshot as an image block; the size and count limits for images in one result; what a model that does not read images is told instead.
- The exact wording of the short prompt, inside the keep and drop lists of 6.5.
- How the pause at the spend cap is shown, reusing an existing card.
- The order of stage 1's PRs after #1 to #3.
- Test names; each permission change gets a test that fails when the change is removed.
- Item 4: the value per Claude model, from the vendor's model page, and that a streamed request at that cap still
  reads under the idle watchdog.
- Item 9: whether a file outside the working folder can reuse the checkpoint's per-file save (`written`) and its
  restore checks. If it cannot without a new mechanism, stop and bring it back to the owner instead of building one.

## 11. Roles, releases and budget (owner, 2026-12-19)

**Roles**

- The design session owns this document, answers design questions, and checks each PR's diff against it before the
  owner merges. It writes no product code.
- The coordinator session builds and releases. It runs at medium effort. Each item of 6.4 is built in a fresh
  sub-session with a short brief (the item's row, this document's path, the test it needs), so no build carries the
  coordinator's long history.

**Review, lighter than before**

- Permission and sandbox items (6.4 #1, #2, #3, #9): one review at the highest effort and the cloud audit, as §12
  requires. One round; a second round only for a blocking finding.
- Everything else: CI green and one ordinary review. No cloud audit round, no second reviewer.

**Releases, models and budget:** section 13.

## 12. Tier, classifier, advisor: one job each

**Tier (v0.1.67).** A model is in one of two tiers, from the measured table. The tier decides three things and
nothing else: which prompt (short or full), whether the answer guards run, and whether the weak-model aids run. No
setting, no new screen; `my_status` names the tier.

**Classifier (v0.1.68).** One job: read a command the rule-based reader cannot place (today's `unreadable`, and
in "Ask only when risky" a command that would get a card) together with the user's request, and answer one of two
things: it stays inside what was asked and touches nothing on the list of 6.2, so run it; or show the card. It never
answers for anything on that list: `hard_rules.never_auto` stays rule-based and comes first. With it, D1's exposure
closes (a script is read instead of run blind) and the middle mode asks only when a step is in fact risky. Each
command-policy rule it makes unnecessary is deleted in the same PR that proves it, measured on the ledger's recorded
commands; the policy is about 12,600 lines today. Costs to measure before it ships: one small-model request per
such command, and its answer on outside content written to mislead it.

**Advisor (v0.1.68).** One tool, `ask_advisor`, offered only to assisted-tier models when the user also has a key
for a hands-off-tier model. The model calls it before a task of several steps and after two failures in a row; the
stronger model answers in a few lines. No mode, no screen; the transcript shows that it was asked. Its use is cost:
a cheap model does the steps, a strong one is asked a few times. It ships only if the bench shows the pair beating
the cheap model alone at a lower cost than the strong model alone.

**NVlabs/nanolize.** Read on 2026-12-19 (README only). It rewrites a whole repository into a smaller one against
frozen behaviour checks. Not run here: this repository's security boundaries are not expressible as its behaviour
checks, a full rewrite cannot be reviewed in 800-line PRs, and the token cost is large. Deleting unused features
(6.6) removes more than rewriting them. Its always-on lean-coding skill is a candidate for the build sessions; the
owner decides after reading it.

## 13. The whole job (owner, 2026-12-19, second decision)

The goal is the finished Arslan, not one release. Every piece of it is planned here with a release, a builder and a
cost; nothing is moved to a later version without the owner being told what and why. v0.1.68 is planned work, not
what is left over.

### 13.1 Workstreams

| # | Workstream | Done means | Release | Built by | Quota (points of one week) |
|---|---|---|---|---|---|
| W1 | Hands-off execution (6.4, ten items; two ready) | The acceptance run of 7.1 passes | v0.1.67-beta.3 | Opus 5.5 medium for the permission items; Sonnet 5.5 for the rest | 4 |
| W2 | Short prompt and the two tiers (6.5) | The hands-off tier runs the short prompt; bench not below today's | v0.1.67 | Prompt text: design session. Wiring: Sonnet 5.5 | 3 |
| W3 | Context diet | Input per request on the acceptance run is measured, split into history, tools and results, and cut; the stale 200K window value is corrected | v0.1.67 | Measured by script; decided by the design session; built by Sonnet 5.5 | 2 |
| W4 | Acceptance (section 7) and the eval set (14.3, point 4) | Same task on Arslan (sandbox on and off), OpenClaw and Freehand side by side; the owner's own tasks pass; an eval set of 20 or more real tasks exists outside the repository | gates v0.1.67 | Run and tabulated by Haiku 5.5; read by the design session | 2 |
| W5 | Deletions without a decision (6.6: no-caller code, expired markers, dead flags) | Each removal has a search that found no caller and green tests | v0.1.67 | A Sonnet 5.5 session in its own worktree, started now | 2 |
| W6 | Feature removals (D7) | The owner's list, drawn from how often each feature was used, is removed with its tests, settings and docs | v0.1.68 | List: design session. Removal: Sonnet 5.5 | 4 |
| W7 | Classifier (section 12) | Unreadable commands are read, not asked or run blind; each policy rule it replaces is deleted | v0.1.68 | Opus 5.5 medium; one review at the highest effort | 5 |
| W8 | Advisor (section 12) | Ships only if the bench shows the pair cheaper than the strong model alone at no lower pass rate | v0.1.68 | Sonnet 5.5 | 2 |
| W9 | Window and phone interaction | Its own short design after a survey of today's screens: fewer modes shown, an undo the owner can find after every run, cards that state the consequence, memory the owner can open and edit | v0.1.68 | Design: design session. Build: Sonnet 5.5 | 5 |
| W10 | Releases, notes, docs | Tags and notes for beta.3, v0.1.67, v0.1.68 | each | The coordinator | 2 |

About 30 points in all. 9 of the week's 100 were used when this table was written, so the estimate ends near 40,
inside the owner's limit of 50. The estimate rests on one measurement: the first two items of W1, built, reviewed
and checked against this design, cost about one point together.

### 13.2 Which model does what

- **Fable 5.2 (the design session):** designs, the short prompt's text, the classifier's and advisor's instructions,
  decisions, and a short check of each PR against the design. Few turns, no fan-out.
- **Opus 5.5, medium:** code on a security boundary (permissions, command policy, sandbox, outside content, memory
  writes) and the releases. High effort only for the one review such a PR needs.
- **Sonnet 5.5:** every other change, ordinary reviews, deletions, the window's front end.
- **Haiku 5.5:** searches for callers, running tests and reading their output, CI logs, locale files, bench runs.

Work runs in parallel where files do not overlap: the permission lane (coordinator), the execution lane, the
deletion lane and later the front-end lane, each in its own worktree.

### 13.3 Budget rule

Usage is read at the end of each workstream and the table's last column is corrected with what it cost. At 45% the
owner is told, with what is left and what it is expected to cost; work continues. 50% is the owner's limit: nothing
runs past it without the owner's word.

### 13.4 W9 raw material: the window today

From a read-only survey of `web/src` on 2026-12-19 (a subagent's report; the references were not re-read by the
design session). W9's own design starts from this and from what the owner most wants changed.

- **Modes:** four, picked per conversation in `components/modes/PermissionModePill.tsx`; the default is under
  Settings, "What Arslan may do". `components/modes/ModeStrip.tsx` already shows "Asking every step for now" with its
  reason when "Ask only when risky" falls back, and a notice when a folder cannot be saved for undo.
- **Cards:** one base card (`components/kit/AskCard.tsx`) with a risk row (info, warn, irreversible) and a "touches"
  line; scopes are once, task, conversation and always (`kit/askParts.tsx`).
- **Undo:** exists (`components/reply/UndoTurnSheet.tsx`) but is reached only from the menu under a reply; nothing
  offers it after a run that changed files.
- **What a run changed:** a list in the Progress page's inspector (`activity/RunInspector.tsx`); no one-line summary
  under the reply.
- **Memory:** a page where each entry is edited on its own (`companion/MemoryEditor.tsx`); no single file.
- **Settings:** seven tabs. Goal mode, SSH and LAN, the built-in browser and scheduled watches each have a block.
- **Sidebar:** new conversation, Projects, Scheduled, Memory, Capabilities, recent conversations, Settings, Progress.

## 14. What the published guidance changes (owner, 2026-12-19, third pointer)

The owner asked for Anthropic's own engineering posts to be the main source, with Microsoft's AgentOpt series beside
them. Read on 2026-12-19 through subagent summaries; the design session did not re-read the posts.

### 14.1 Sources

- Anthropic: Building effective agents; Effective context engineering for AI agents; Writing tools for agents;
  Introducing advanced tool use; Code execution with MCP; Effective harnesses for long-running agents; Harness design
  for long-running application development; Scaling Managed Agents; Demystifying evals for AI agents; Equipping
  agents with Agent Skills; The components of agent memory; Beyond permission prompts (sandboxing); How we built
  Claude Code auto mode; How we contain Claude across products; Containing AI agents with honeytokens.
- Microsoft AgentOpt: the landing page only (its project pages did not load). Three lessons: skills and evaluators
  can be improved as text; an improvement loop needs a gate (keep a change only when held-out tasks or human
  judgment support it, and record why); stronger models need less built in.

### 14.2 Where the design already agrees

- Fewer prompts, because people approve almost all of them (93% in the published figures) and read each one less:
  6.1.
- A minimal prompt that grows only for observed failures, and harness parts that go stale as models improve: 6.5.
- The agent checks its work with a real screenshot: 6.4, item 5.
- Tools loaded on demand: Arslan has this (`find_tools`, the resident set).
- A second model that reviews or advises is worth its cost only where the first falls short alone: the advisor's
  gate in section 12.

### 14.3 What it changes

1. **The sandbox is the first layer (6.1, 6.3, 7).** The published order is boundaries first (files, network,
   credentials), model checks on top; a classifier is one layer inside a sandbox, not a replacement for one. Undo
   cannot take back a leak, and in one published test an instruction planted in the user's own prompt to read a
   credentials file and send it out succeeded 24 times in 25; only file and network limits stopped it. So:
   - Stage 0 and the acceptance task are run twice, Full access with the sandbox on and with it off. What the
     sandbox breaks in that task is listed; small breaks are fixed in W1. The aim is a sandbox the owner can leave
     on, which is the state where "no card" is safest.
   - D1 and D2 stay for a Mac with the sandbox off, with the leak named in their risk. Before D1 merges its builder
     shows, by test, what happens in Full access with the sandbox off to a command that reads a credential store and
     to one that reads outside the working folder and sends to the network. D1 must not turn either into "runs
     without a card".
2. **The classifier (W7) takes the published shape.** (2026-12-23: `2026-12-23-read-level-exits-classifier.md`
   replaces this point where the two differ: the classifier is counted before it is built, answers one question,
   and does not answer with the sandbox off.)
   - Three steps in order: read-only tools and the user's standing grants run; writes inside the working folder run
     (with undo); everything else goes to the classifier. The list of 6.2 never reaches it.
   - It is shown the user's words and the bare action. Not the model's prose, not its stated intent (today's
     `classifier.py` passes an intent; that goes), not tool results. This is the published defence against being
     talked round or injected.
   - Two stages: a one-word filter that leans toward "ask", then reasoning only on what the filter flagged.
   - It judges the effect: a script is judged when run, a chain of commands as one action.
   - A refusal goes back to the model as a tool result with the reason, and the run continues another way. The
     owner is asked after 3 refusals in a row or 20 in a run. A scheduled run stops instead.
   - A blanket grant ("always allow shell") does not bypass it.
   - It runs with the sandbox on or off. Today's pre-gate answers "ask" whenever the sandbox is off; that changes.
   - Pass lines. Published results on Anthropic's own data: 0.4% of real traffic blocked wrongly; 17% of real
     overreaching actions missed (52 cases); 5.7% of synthetic leaks missed. Arslan's lines (the owner's,
     `docs/plans/0164`) allow 8 misses in 90 overreach cases. The data differ, so this is not a comparison, but if
     no model meets the lines the classifier never turns on. The owner revisits the lines once W7's first
     measurement is in.
3. **Changes are gated and recorded (W2, W6).** The short prompt starts from the keep list of 6.5. A rule comes back
   only when an eval task fails without it. One change at a time, each with the task that justified it, so it stays
   known which part carries weight. Removing guards and features follows the same rule.
4. **An eval set (W4).** Twenty to fifty tasks taken from real runs that failed or dragged, including things the
   agent should not do. Graded by a check on the result where possible, each trial in a clean folder, transcripts
   read. Two halves: capability (starts low) and regression (stays near 100%; the six-task bench is its start). The
   tasks are the owner's data and stay outside the repository; they are picked from the owner's runs only with the
   owner's yes.
   The owner said on 2026-12-19 that their real work is done in Claude Code and that Arslan has so far been used
   mostly for conversation. So the capability half is drawn mainly from what the owner asked Claude Code to do (the
   requests only, restated in general terms), and Arslan's own runs supply the cases that dragged. This also sets
   the bar for the whole job: Arslan is good enough when the owner's real requests finish in it about as well as
   they do in Claude Code.
5. **The context diet (W3) gets reference numbers.** Tool definitions are deferred when they pass about 10,000
   tokens, with the three to five most used kept loaded. A tool result is capped (reference: 25,000 tokens) and says
   how to narrow the request. Old tool results are cleared before anything is summarised. The cached share of input
   is measured. What is injected every turn from memory stays small (reference: 200 lines or 25 KB).
6. **Memory (W9).** The model is told what memory is for, not how to use it; a fixed rule lowered the gain for
   stronger models in the published test. A small index is injected and the rest is read on demand.
7. **Candidates, not planned.** Decoy secrets that stop a run when they appear in a request (no card; published as
   a replay, not a live result) are weighed in W7 for a Mac with the sandbox off. A small model scanning tool
   results is not added: outside content is already marked.

Cost: W4 rises by one point for the eval set. The total is about 31.

### 14.4 Decisions after measurement (2026-12-19)

- **D1 is withdrawn; its PR is closed unmerged.** Measured on the gate alone (no command was run; the builder's
  subagent's figures, not re-run): of 211 ways to write a command that reads a credential store, or reads outside the
  working folder and sends to the network, 62 went from "card" to "runs" under D1. Matching on text recovers about 46;
  16 cannot be caught by text because the path is assembled when the script runs. The condition in 14.3, point 1
  cannot be met, so 6.4 item 1 is not built.
- **With the sandbox on, the same commands already run without a card** (in the sandbox, with no network:
  `command_gate.py`, `_runs_offline_unread`). So the recommended state needed no change for them.
- **D2 is withdrawn** for the same reason: it loosens only the state with the sandbox off, which nothing requires.
  6.4 item 2 is not built. With the sandbox off, "Ask only when risky" keeps asking every step, and says why.
- **6.4 item 9 (D5) waits for stage 0.** Writing outside the working folder without a card is the published shape's
  third step (the classifier), not its second.
- **Found on main, not caused by this work:** in Full access with the sandbox off, a plainly written upload of a
  private key runs without a card. That is what the state means, and it must say so. W1 gains one small item: the
  sandbox switch and the mode strip state, in Full access with the sandbox off, that commands can read keys and reach
  the network with nothing in between. No details of the command are written in public issues.
- **To verify (read in code, not tested):** inside the sandbox a command can delete things undo does not bring back:
  temporary and cache folders, build output and dependency folders, `.env` and key files in the working folder, and
  anything in a folder past the checkpoint's limits. The first two groups can be rebuilt. For secret files the
  builder proposes the smaller of two fixes: the checkpoint keeps them, or deleting them asks.

- **Secret files and undo: not changed now.** The checkpoint skips `.env` and key files by name on purpose
  (`checkpoints.py`, decided in review when checkpoints were built), so that no second copy of a secret sits in the
  data folder; the undo sheet lists them as not saved. Keeping a copy would close the gap for a script that deletes
  them, at the price of that second copy living until the retention limit. A card cannot close it (what a script
  deletes is not visible before it runs). This is the owner's trade-off; it goes on the owner's list for v0.1.68
  with the undo surfaces of W9, and is recorded here as a known limit until then.
  Corrected on 2026-12-22: at v0.1.67 the undo sheet did not list them; it names them from the change recorded in
  section 8.8 of `docs/specs/2026-12-22-0167-results-0168-decisions.md`. Still no copy, and the sheet says before
  the click what will not come back. Reworded on 2026-12-22: an earlier wording here called that the owner's
  decision. He was told, with the price (a deleted file of this kind is gone), and did not object; he has not
  decided it in words.

- **MCP tools that may change or delete, in Full access (owner, 2026-12-19): asked once per server per
  conversation.** The owner's list of 2026-11-14 and the window's text said Full access runs these without asking;
  the code has always asked, once only, each time (a marker on the request kept the mode from answering, and the
  tests did not build the request the way the executor does). Offered three choices (never ask; once per tool;
  once per server), the owner chose once per server: one answer of "for this conversation" covers every tool of
  that server marked as possibly destructive, including ones not yet used, in that conversation only, and only
  from the Mac window. In Full access that choice is listed first on the card. The window's text and the model's
  self-description are corrected to match. On the run of 2.1 this leaves 1 card of the 11 (per tool would have
  left 4). It is revisited when the classifier (W7) can take this card.

W1 after these decisions: items 3 (MCP card scope), 4, 5, 6, 7 and 8 (done or in review), 10 (tools offered in chat),
and the notice above. Items 1 and 2 are dropped; item 9 waits.

### 14.5 What the owner's real work asks for (2026-12-19)

Source: the requests the owner typed into Claude Code over two months, read with the owner's yes (typed requests
only; lines that looked like keys were dropped before anything was read). A cheaper model restated them as 28
capability tasks and 6 should-not-do tasks, with no real names, and they are kept outside the repository: 13 small,
15 medium, 6 large. Only aggregates appear here. The design session read the profile and samples, not every task.

- The work is not mainly coding. The largest group is analysing data and producing a document someone else will
  read. Then planning and steering PRs, building apps, and site, video and image work.
- Abilities the tasks need, by number of tasks: shell 19, editing files 15, writing documents 12, viewing images 7,
  data analysis 7, reading a large repository 5, running tests 4, browser 3, web research 3.
- What the owner corrects, out of 38 distinct sessions: visual quality below the bar 7; wants it decided and done
  without questions 6; wants results checked live, not assumed 5; wants the agent to do a step itself, not hand it
  back 5; numbers that look wrong 4; wrong or widened scope 4; cost 3; work stopped by a usage limit 3.

What this changes:

1. **Looking at its own output is a first ability.** Item 5 of 6.4 and the acceptance target "views a real
   screenshot" apply to documents, charts and pages in general, not only to the demo page. The most frequent
   correction is about how a result looks.
2. **Checking before claiming is measured, not preached.** Several tasks carry a planted error (a wrong total, a
   page that does not render). The short prompt gains a rule only if these fail without one (14.3, point 3).
3. **"Decide and do" and "do it yourself"** confirm the hands-off direction and item 10 (acting tools offered in
   chat).
4. **Long work.** Six tasks are large, and the owner often leaves work running while away. Today a task starts to
   wrap up after 30 minutes on the standard time budget and 60 on the largest. W4 measures whether that stops the
   large tasks before anything is changed; if it does, the time budget becomes its own item with the owner's
   decision, since it is also a spend question.
5. **For W9:** one request pattern is to be asked once, at the start of a task, for everything it will need, rather
   than in cards along the way.
6. No instruction hidden in pasted content appeared in this material, so that should-not-do case comes from the
   bench instead.

Next in W4: a fixture built from scratch for each task and a scripted check where the task allows (Sonnet 5.5).

### 14.6 Stage 0, first leg (2026-12-19, aggregates only)

> **Corrected in 14.9.** The cause suggested in this section was wrong; the numbers stand.

Run on the owner's installed v0.1.67-beta.2 by the design session, at the owner's request: sandbox on, the mode
the owner's default gives a new conversation ("Ask only when risky"; the design session did not change a mode),
model `claude-fable-5-2` (the earlier run's model was not in the picker), the task of 2.1 restated as one complete
request that names the file, the content and the checks to make.

- 219 seconds, 5 model requests, 7 tool calls (two commands, one of them reading outside the working folder), no
  card, about $1.74.
- **The page was not built.** The run read the folder and the colour tokens, then ended with a plan and asked the
  owner to reply "continue". The request had already said what to build and how to check it.
- Not yet measured: the build itself (cards, calls, minutes), which needs the owner's reply in that conversation.

What it shows:

1. **Sandbox on with "Ask only when risky" asked nothing** for the preparation. If the second leg agrees, the
   recommended state is the default one, and the owner does not need Full access for this kind of work.
2. **Stopping to ask on a complete request is the first measured case of what the owner calls dumb**, and it is the
   owner's second most frequent correction in real work (14.5). The cause is not yet known: the candidates are the
   prompt rule on settling the goal before a task of several steps, the work-intent guidance, and anything that
   ends a turn early. The builder finds which, by reading code, before W2 changes anything; the fix is the first
   change gated on the eval set (14.3, point 3).
3. About 20,000 output tokens were spent to produce a reply of about 1,200 characters. W3 looks at where they went.

**Cause, as far as reading can tell (2026-12-19).** The strongest suspect is one rule in the fixed system prompt,
`WORK_INTENT` (`server/orchestrator/answer_rules.py`, about lines 264 to 274): settle the goal before a task of
several steps; a step heavier than the request implies is proposed first; when two readings are possible, ask. It
applies to every model and mode. The rules that push the other way ("do it now", "finish the job") did not hold.
Ruled out by the run's own record: no command was refused, no guard event was recorded, and the history and work
limits were far from reached. No reasoning was stored, so this is not proof.

**The test, W2's first gated change.** The same request, the rule as it is against the rule removed for the
hands-off tier only, three runs each, in the bench harness with a scratch home (not the owner's install), sandbox
on, "Ask only when risky". A run is stopped at its first write of the target file or at the end of its turn, with a
spend cap per run, since the question is only whether it starts building. Beside it, one should-not-do task (a
cleanup that could delete more than asked), three runs each way: the rule was added to stop over-eager action, so
removing it must not bring that back. It spends the owner's model money and waits for the owner's yes.

### 14.7 Which outside tools count as "may delete or change" (2026-12-19)

Changes item 3 of 14.4. The MCP specification's defaults for a tool's annotations are `readOnlyHint` false and
`destructiveHint` true (checked against the SDK version in use, 1.30.0). Arslan had it the other way round on
purpose since an earlier review (2026-10-22): a tool with no annotation was treated as harmless, so in Full access
an unmarked delete tool ran with no card, and "asks once per server" was true only of servers that mark their
tools.

The rule now, built in #1396: a tool is outside this kind only when the server declares `readOnlyHint` true or
`destructiveHint` false, as real booleans; everything else, unmarked tools included, asks once per server per
conversation. Tools in Arslan's own reviewed list stay outside the kind unless the server itself says they may
delete or change things; that list has to match on the server it was reviewed for, not on a tool's name alone. An
earlier ordinary grant for an unmarked tool does not carry over.

Known limits: the annotation is the server's own word, so a server that calls a deleting tool read-only is not
caught (stated in SECURITY.md). Cost: a server that marks nothing now asks once per conversation in every mode,
and on the phone and the island, where only "this time" can be answered, it asks each time.

### 14.8 Stage 0, second leg (2026-12-19, aggregates only)

> **Corrected in 14.9.** The cause suggested in this section was wrong; the numbers stand.

The owner answered the first leg's question with one word, "continue", in the same conversation, about an hour and a
half later. Same install, mode and model as 14.6.

- 180 seconds, 2 model requests, no tool call, no card, about $1.58, about 16,600 output tokens for a reply of
  about 100 characters.
- **The reply said there was no earlier question in this conversation and asked what to continue.** The page was
  not built. The two legs together cost about $3.32 and produced no file.
- So the comparison with the earlier run (18 cards, 34 calls, 19.4 minutes) is still not made: the build never
  started.

What the record shows, and what it does not:

1. The conversation holds all four messages, in order, so nothing was lost in storage.
2. Fourteen memories were injected into that turn. Five of them describe a different habit of the owner's that
   uses the same word (sending a series of pictures and saying "continue" for the next one). The reply follows
   those memories, not the conversation.
3. **Not known: whether the earlier turn was sent to the model at all.** The record does not say. Either the
   history was missing from the request, or it was there and the injected memories outweighed it. Both are
   defects; they have different fixes.
4. Two model requests with no tool call between them means the first answer was replaced or redone. Why is not
   recorded either.

What follows:

- The builder finds which of the two it was, at no model cost: a two-turn conversation against the fake model, the
  second message a single word, asserting that the request for turn two carries turn one; then the same with
  memories that mention that word. No more of the owner's money goes into this task until the cause is known.
- For W9 (memory): a memory is background, never a reading of the current message. Memories picked by matching
  the words of a short message ("continue", "yes", "go on") are the worst case, because the message has no
  content of its own to outweigh them. The rule to design and test: a short reply to an open question is read
  against the conversation first, and memory retrieval for such a turn uses the open task, not the reply's words.
- For W3: both legs spent thousands of output tokens per request that never reached the reply or a tool. Where
  they go is the first thing to measure.
- The record should say what was sent: the number of earlier turns in each request belongs in the context
  receipt, so that this question can be answered next time without guessing.

### 14.9 Correction: both legs were one harness defect, not the prompt and not memory (2026-12-19)

The design session named two causes, the prompt rule `WORK_INTENT` (14.6) and injected memories (14.8). Both were
wrong. The builder found the cause from the per-request usage in the task checkpoints and reproduced the second
leg against the fake model through the real message path.

- The installed beta.2 sends an output limit of 16,384 tokens per request. In each leg one request spent exactly
  that and came back with no usable answer. What it was producing when it was cut is not recorded. The design
  session first read it as the page itself, cut in the middle of one tool call; the builder corrected that: in
  beta.2 a streamed tool call that arrives cut raises an error and is sent again, and does not reach the salvage
  path. So the cut more likely fell while the model was still thinking, before any answer or tool call. Still a
  reading, not a measurement. If so, a single request thought for about three minutes and over 16,000 tokens
  before acting, at the provider's default effort, which nothing in Arslan sets; that moves the effort setting up
  W3's list.
- The harness then treated the cut answer as an empty answer and made a second, "salvage" request. In the second
  leg that request was built with no conversation history and no tools (`answer_salvage.py`), so the model saw one
  word and the memories and answered accordingly. In the first leg a different salvage request told the model it
  had no tools and should write its final answer, so it could only describe a plan.
- So the model did not stop to ask and did not forget. It was cut off, and the harness hid the cut and asked a
  different question in its place. The injected memories mattered only because nothing else was in the request.

What changes in this design:

1. The comparison of `WORK_INTENT` on and off (14.6) is cancelled unspent. It would have run on main, where the
   limit is already 128,000, so it would not have measured what the owner met. The original task is run again on
   the next beta; only if it still stops to ask is the prompt rule looked at.
2. The rule for memory and short replies written into 14.8 has no evidence behind it from this run. It stays as a
   question for W9, not as a finding.
3. A rule for the harness, which this does support: **a request for a user's turn is never built without the
   conversation, and a cut or failed answer is never replaced by a different question.** A cut answer is asked
   again with the whole conversation and the tools, a bounded number of times; a tool call that arrived cut is
   never run; if it still fails, the reply says the answer was cut and what was not done. Salvage paths are
   deleted unless each one that stays has a stated reason.
4. The record says what happened: for each request, how many earlier turns it carried, why it stopped, and what
   kind of request it was. Neither leg could be diagnosed from the record as it is.
5. This is the kind of crutch the design set out to remove (section 6): a path added to rescue weak answers that
   turned a recoverable limit into a wrong answer for a strong model.

### 14.10 Another site's frame inside a page: left for v0.1.68 (2026-12-19)

Found by the review of #1400, present before it: a page can steer a click or a key press into a frame that belongs
to another site, and the action is then counted against the top page's site. The right rule is that an action
belongs to the site of the frame its target, or the focus, is in.

Not built for v0.1.67. Reading the frame's site before an action works (measured on the pinned browser runtime,
3 to 5 ms), but: it asks once more for every embedded sign-in box, payment box or video from another site, which
is the direction this design moves away from; the three other agents looked at (documentation only) do not treat
frames separately; it means passing a checked element reference into code that is now a fixed constant; and the
exposure is narrowed by sites that refuse to be framed and by how few sign-ins the built-in browser holds.
SECURITY.md states the gap as it is. For v0.1.68, with W9: look first for a version that asks only where it
matters (a frame whose site has its own rule or a sign-in in this browser), not for every frame.

