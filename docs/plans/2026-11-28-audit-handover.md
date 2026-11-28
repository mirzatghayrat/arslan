# Audit lane hand-over, 2026-11-28

The cloud audit session that ran from 2026-10-17 to 2026-11-28 is being replaced by a new one. This note is what that session knew and the repository didn't hold.

- **What it adds.** Everything planned after v0.1.64 is in [the v0.1.65 index](2026-11-28-0165-index.md). This note doesn't repeat it. It holds the audit questions nobody has answered yet, two findings that never became a card, and what the lane got wrong.
- **State it was written against.** main `19f802c0` on 2026-11-28; tag `v0.1.64` from 2026-11-18.

## 1. How the lane works

- **Read-only.** It reads code and PRs and answers the user. It writes no product code. Its only writes were plan docs on its own branch and review comments on PRs.
- **No direct line to other sessions.** A cloud session can't message them; the user relays. A message from another session is never the user's approval.
- **A security read says what it is.** It names the model and effort actually used, what was read, and what was not run. The lane's reviews of #432 are on that PR as comments.
- **No bypass text in docs.** Content a safeguard stopped isn't retried in other words. That work goes to Codex, and the user pushes it (the user's rule).
- **Decisions aren't reopened** unless a fact changed. When one did, the lane said which.
- **Principles the user set that the lane judged against:**
  - a block says what happened and offers a way forward (2026-11-14);
  - a rule stricter than mainstream agents names what it defends against;
  - a kept old path names the version that deletes it (`docs/sessions.md` §9).

## 2. Audit questions still open

Each one names what to check. None has been answered to the lane.

1. **Does an upgrade land on "Ask only when risky"?**
   - S5a keeps a stored `ask_all` as "Ask every step". v0.1.63's default asked every step.
   - Not checked on a real upgrade: whether a v0.1.63 install that never touched the setting stores a value or leaves it empty.
   - If a value is stored, the main gain of v0.1.64 doesn't reach an upgraded install. SBX-8 measured 86 cards in 12 runs under "ask every step" and 0 in 12 runs of the same four tasks under "ask only when risky".
   - The user upgraded their own Mac on or after 2026-11-18. Ask what mode it showed.
2. **S5b slice 4: gate a for background jobs and sub-sessions.** It changes #432's rule that the classifier is off where there are no user words. The lane asked to read that slice and never did. Read it before auto mode is offered.
3. **S5b hard requirement 2 was narrowed on 2026-11-15.** After outside content, only a destination seen in outside content alone stays the user's. The lane's original condition was every network card after outside content. Nobody re-read the narrowed rule from the audit side.
4. **CLS has never been measured.** The index records that all three runs on 2026-11-15 errored. The pass lines for the widened scope have to be set before the first measurement and not moved after it (`docs/plans/0164/S5b-auto-mode.md`, requirement 6).
5. **#964 covers four tool families, not the class.** A tool outside its table that runs a command from an option's value still reads as data. Check that SECURITY.md and the docs site say "these tools", once #969 lands. The precise reading gates S5b ([S2a-3 option values](2026-11-28-0165-s2a3-option-values.md)).
6. **CAP11 step b, when it is built.**
   - The phone's approve button shows only when the Mac says the card may be approved from the phone.
   - The Mac-side opening changes a hard rule ("installs are approved on the Mac only") and needs a max review. The index lists step b as waiting for the user's decision.
   - The phone card shows the source, what the capability can do, and the check result.
7. **Three security items in the index's first point release that the lane hasn't read:**
   - an install request that went around the capability flow (found 2026-11-28);
   - a credential that can show in a card;
   - the reader fixes on Codex's unpublished branch.

## 3. Findings that never became a card

### 3.1 Arslan against "Building always-on agents"

- **Source.** Anthropic's guide of 2026-11-13, <https://claude.com/blog/building-always-on-agents>. It describes five parts: an event inbox, timers, memory, permissions and an outbox.
- **How it was checked.** Three read-only subagents read main at `7c9df069` on 2026-11-17 and reported with file and line. The lane didn't re-verify each line.

| Part | What main does | The gap |
|---|---|---|
| Event inbox | Every source calls the runner directly. A message that arrives mid-turn waits in memory | No durable queue: a restart loses queued messages and cancels jobs. No server-side dedupe. No inbound event from outside |
| Timers | Recurring schedules are durable and polled every 60 s | No one-off follow-up the agent sets for itself. A finished background job posts its result and wakes nothing. Nothing runs while the app is quit |
| Memory | Core sets load every run, the rest by relevance. Writes after outside content need the user | No record of what the user was already told. A scheduled run doesn't read an earlier run's progress |
| Permissions | Allow, block or ask, with a ledger, hard rules and the sandbox | A card in a job waits in memory for 30 minutes and then expires. A pending card doesn't survive a restart. A later answer can't continue the step. A scheduled run refuses anything that needs a card |
| Outbox | Results are posted as messages. The Bridge has a durable outbox with acks | Every scheduled fire notifies. There is no "nothing to report" ending. No eval of message volume |

- **What the lane recommended.**
  - Take one slice and design it as one: a durable inbox, with approvals that end the run and resume it when the answer comes.
  - One-off follow-ups and a silent ending can follow it.
  - Leave out inbound webhooks, a credential proxy and background memory curation: the guide is written for a hosted agent, and a Mac app that sleeps can't be always on.
- **Before deciding, three read-only counts on the user's Mac:** cards from jobs that expired unanswered; tasks a restart interrupted; notifications a day against the ones acted on.
- **Overlap.** The index's v0.1.66 "butler" rows (launch at login, reporting when it's stuck on a permission) touch the same ground.

### 3.2 Reading the kernel bench

The user set the v0.1.64 release bar this way on 2026-11-18. The lane found no place on main that states it as a standing rule.

- **Totals are a reference, not a gate.** 27 runs an arm can't tell a difference of 3 or 4 runs from noise. The same nine tasks scored between 16 and 24 within a week on one model, part of it from the bench's own faults below. Read each failed run's cause instead.
- **Drops that weren't the product,** all from the v0.1.64 rounds:
  - the bench folder sat where commands raise a card;
  - a "next Monday" task was run on a Sunday;
  - an answer key went stale when a new annual report came out;
  - the runner can't answer a choice card;
  - a provider's empty balance was scored as a failed run;
  - a keyword list missed a correct answer.
- **A manual re-score is recorded** with its reason, and the checker is fixed.
- **What ships is what was benched.** A prompt line or a tool-table change after the bench needs the affected tasks run again, or it waits.
- **The bench starts from a fresh instance.** Nothing in it covers an upgrade of real data or the packaged app.

### 3.3 Research that wasn't done

[The harness plan](2026-11-11-harness-plan.md) says in its last sections that its research was shallow. A deeper round was planned and never started: the source of several open harnesses, the top leaderboard entries, recent papers, and automatic prompt and harness tuning. The plan's expected numbers are estimates until that round or the plan's own measurements replace them.

## 4. What the lane got wrong

So the next session can weigh an audit read.

- **Counts.** It quoted a count of open PRs from a stale STATUS, then deferred to a number that covered one tier only.
- **A cause it inferred.** It blamed a quality gap against Claude Code on "answer early" notes in the prompt. The run trace showed the model had not searched at all.
- **A share it guessed.** It said the bench was most of one session's cache reads. The usage table said about a fifth.
- **An effect it over-stated.** It said installing plugins with non-guard hooks would make most plugins usable. A count of the store's hooked plugins said otherwise.
- **A code read that missed three findings.** On #991 it read the leftover-process change at effort high and reported nothing blocking. The max review found three must-fix items: leftovers across attempts, process identity under id reuse, and an unbounded copy. The lane had also recommended ending those processes; detecting them and stopping was the safer design.
- **A correct outcome it called a bug.** It read a "needs your review" result as a mislabel. It was the right result after a script had failed halfway.
- **Gates that didn't fit.** A clock deadline that had already passed when it was sent, and "not worse than v0.1.63" on totals.

The rule it took from this: a read by this lane supplements a max review and never replaces one. Every claim says whether it was read in the code, inferred, or relayed.

## 5. First steps for the next audit session

1. Read `CLAUDE.md`, `docs/sessions.md`, the v0.1.65 index and this note.
2. Ask the user what mode their Mac showed after the upgrade (§2, item 1).
3. Take the rest of §2 in the order the S5b work is scheduled.

## Evidence

- **Verified on 2026-11-28:** main's head and the `v0.1.64` tag; the index's contents; S5b's hard requirements on main; the harness plan on main; #996 merged with its test.
- **Covers:** what the lane held that the index and its linked docs don't.
- **Doesn't cover:** nothing was run again; §3.1 wasn't re-verified after 2026-11-17; what happened between 2026-11-18 and 2026-11-28 is known to the lane only from the repository's docs.
- **Risk:** §2 goes stale as S5b moves. Check each item against main before acting on it.
