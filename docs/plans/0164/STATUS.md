# v0.1.64 status (one page)

Kept by ⓪Plan; updated after each merge. The plan and cards are in [README](README.md). The v0.1.63 page is [`docs/plans/0162/STATUS.md`](../0162/STATUS.md); its "Codex 待审" section (which Codex model, the prompt to paste, the queue) still applies.

**Updated:** 2026-11-14 (UTC), by ⓪Plan: tier 1 progress, owners, decisions and corrections, below. Before that, 2026-11-11 (UTC, evening), by ⓪Plan: progress, the user's decisions and tier 3 owners, below. Before that, 2026-11-10 (UTC, evening): the list of what's left. Before that, 2026-11-07 (UTC, morning). The sections below are kept as they were; the morning section supersedes the open-PR tables in all of them. Where an older line below is corrected, the correction is in the morning section, not in the old text.

### 2026-11-14: tier 1 progress, owners and decisions

**Merged since 11-12 (tier 1 and related):**
- #851 HR-2a; #874 its follow-up (file-tool walk roots).
- #870 SBX-10.
- #872 S2a-3 step 4b: closes "cd then a relative delete doesn't ask".
- #871 ASK1-a: the default is now "ask only when risky". The 27-task bench gave 24/27 with 0 waiting.
- #873 HR-1c.
- #863 SUB6.
- #875 SBX-2 adapter deletion.
- #876 HR-2b.
- #877 SBX-5b (C lite): the file-tool card is read-only, like commands.
- #879 and #885: harness H0.
- #878 and #883: the sessions.md rules.
- #880: usage tables.

**In review:**
- #881 S4b-0 (Codex round 2).
- #890 ASK1-b (Codex round 1).
- #886 and #888: sessions.md §13 practices.
- #887: usage tables, three columns.

**Corrections to earlier counts:**
1. ASK1-a was not held for SBX-8. The user decided on 2026-11-12 that SBX-8 runs before the tag on the user's Mac, and its two numbers go in the release notes.
2. #869 is #376's remaining cases, not the "6 rows main under-forbids" item. Those 6 were closed by #791 and #832.
3. HR-1c and SBX-10 are new tier 1 sub-items, split from HR-1 and found in #846's review.
4. #872 is S2a-3 step 4b, which closes "cd then a relative delete doesn't ask". It isn't #376's remaining cases.

**Owners now:**
- ③Hands: S4b-0, CLS (service, model call, measurement runner), then ASK1-b fixes.
- ②Main: HR-3 part 2, then SUB6b (migration 0096), then #298b-2, last before the release.
- ⑤CAP: S5a (four modes: plan, ask every step, ask only when risky, full access; migration 0098), then S5b and H8a.
- ⑥Helper: NET (moved up by the user on 2026-11-14; replaces S2a-1's network card), then H1-b, H1-c, INB9-a and SIDE-1 (migration 0101).
- LOOP1: harness H0 (done), H1-a, and H3 (an enforced check before "done", added by the user on 2026-11-14 in the reserved sixth harness slot), then the L7 slices.

**User decisions, 2026-11-13 and 11-14 (paraphrased):**
- S5a:
  - ASK1's setting merges into the modes. The tier is named "Ask only when risky", and the old "when to ask" setting is deleted.
  - Users who stored "ask every command" default to "Ask every step".
  - It falls back to "Ask every step", with a reason shown, when the sandbox is off, a checkpoint can't be saved, or the work folder is home.
  - Full access doesn't show the outside-sandbox card.
  - The demo was approved.
- NET:
  - Allowed: hosts the user named, listed sites and common package hosts.
  - Refused or carded: hosts seen only in outside content. IP literals after outside content are treated the same, except loopback and trusted devices.
  - Unknown hosts are allowed. It is on by default.
- CLS:
  - Pass lines are measured with the user's default provider, on the user's own API.
  - Codex built a local-only adversarial set of 120 cases.
- The working rules are in docs/sessions.md §12 and §13, with the budget by tier.

**Migration numbers:** 0095 ASK1-a (merged), 0096 SUB6b, 0097 ASK1-b (#890), 0098 S5a, 0100 SUB7, 0101 SIDE-1; 0093, 0094 (SUB7 took 0100) and 0099 were released. The next free number is 0102.

### 2026-11-11, evening: progress

22 PRs merged since 2026-11-10 18:00 UTC: 20 code PRs and 2 cards. Tiers are the ones in the 11-10 evening section below.

Against the 64 items (④参谋's count, 2026-11-11 10:15 UTC): 18 done, counting #808 and #817, which merged after the list was written. By tier: 5 of 20, 9 of 34 (LOOP1 z waits on z1) and 4 of 10. That leaves 46, plus SBX-9, so 47. #833 isn't counted; it isn't one of the 20 unless ⓪Plan maps it to a command-policy item.

**Merged, tier 1 (security, 5):**
- #813 HR-1: the sandbox refuses writes to files that run later.
- #821 the deploy-program rule: deploy tools ask before they publish (one of the 4 command-policy items).
- #829 the CAP8-2 import's hard-link refusal.
- #847 the SBX settings UI: system certificate checks and trusted local devices.
- #833 S2a-3 step 5: adversarial outside-reach tests and SBX-M follow-up rows.

**Merged, tier 2 (features and cleanup, 11):**
- SUB: #805 (SUB5b), #819 (SUB5d, the Mac's sub-session UI), #831 (the sidebar search) and #835 (its ⌘K-only follow-up).
- LOOP1: #824 (c3c), #826 (d2, the policy half), #828 (d2 part 2, card titles), #837 (z2) and #841 (z3).
- CAP: #825 (CAP8-2's plugin rows) and #827 (HOOK-1: hooks are read, stored and shown; nothing runs).

**Merged, tier 3 (should, 4):** #836 (S6 and the S4a follow-ups, migration 0092), #834 and #842 (IMG1-B and its follow-ups), #830 (C5a).

**Merged, docs only (2):** #839 (card L6), #840 (card L7).

**Open PRs:**
- #849 HR-1b (tier 1): armed and green; waits on its effort=max review.
- #848 HOOK-2 (tier 2): armed and green; waits on its effort=max review (security surface).
- #846 SUB5c (tier 2): OK at `f1ba64fd` after the merge with main; armed; the backend check is red on the latest run, so it waits on a green run.
- #845 the L6 card delta (docs): armed; waits on the re-review of the deltas that answer the NOT OK review.
- #844 the L7 card delta (docs): armed; waits on the re-review of its deltas.
- #843 LOOP1 c4 (tier 2): OK at `c137051c` and armed; merges on its own.
- #838 LOOP1 z1 (tier 2): draft; waits on its author.
- #832 interactive and stdin-driven `security` as unreadable (tier 1): NOT OK at `bc240c08`, because the fix doesn't survive a merge with current main; waits on its author.
- #376 S2a-3 c part b (tier 1): its remaining cases are to be re-measured; no change since 2026-11-09.
- #298 the run_python fail-closed doc (tier 1, as #298b): no change since 2026-10-31.
- #535 SBX-5a part 1 (draft), #396, #378 and #375 (S2a-3 d, b and a+c): older PRs with no change since October or 2026-11-01.

**New since the list:**
- **SBX-9: pin writable roots once.** Tier 1, owner ③Hands, in the order HR-1b, then SBX-9, then HR-1c. Found in #846's review; it applies to main as well. Details stay off this page until the fix lands. Decided by ⓪Plan.
- **HR-3 is split in two.** Part 1, the parser plus the card rule, goes to ②Main now. Part 2, the `minimal_profile` floor, follows HR-1c.

**Decisions on 2026-11-11 (the user):**
- **S6:** the dead grants are deleted in migration 0092. Sites, Shortcuts and MCP get no "always" answer. The entry point is the last group of 「Arslan 能做什么」.
- **SBX settings:** option A. The LAN card trusts the device directly, and the device can be removed in Settings.
- **L7:** all of the card's recommendations are taken. Nothing runs until Start. Completing goals is the priority. The bench costs about $31 (up to about $54 with one pooled rerun) on DeepSeek.
- **L6:** match Claude Code desktop's background-task experience, with the sandbox as the boundary. L6-7, loopback listening, is deferred to v0.1.65, consistent with D1.
- **HOOK:** a newly added plugin's hooks start on.
- **Review slots:** tier 1 gets first claim.

**Owners for tier 3:**
- IMG1-B: ⑥Helper (done: #834, #842).
- S6 and the S4a follow-ups: ②Main (done: #836).
- S4b: ②Main.
- NET: ③Hands, after HR-1c; listening is v0.1.65.
- MCPF1 and K6: ⑤CAP.
- L6 and L7: LOOP1 (cards #839, #840, #844, #845).
- C5a: ④参谋 (done: #830).

### 2026-11-10, evening: what's left (single source)

This list supersedes every "what's left" count below and is now the one source for counts. Anything added later gets a line here, in the same docs PR, saying who decided it. Since the 11-07 morning count, 57 non-docs PRs have merged.

**In review (6):** #805 (SUB5b), #808 (CAP6a export), #813 (HR-1), #816 (skill file identity), #817 (LOOP1 d1, a Bridge frame the user merges), #819 (SUB5d sidebar).

**To build (48), by area:**
- **SUB (8):**
  - SUB5c: one writable folder per sub-session.
  - SUB5f: the phone's counts and child list, a frame the user merges; ①iOS builds the phone side.
  - SUB5e: opens the tool after the bench.
  - #799's follow-up: the pause wording and the heartbeat re-enabling a paused task.
  - A stop for a commander whose turn has ended, before SUB5e.
  - The sidebar search. The user approved its mock on 2026-11-10; ⑥Helper builds it after #819.
  - SUB6 and SUB7: `delegate_work` is still in arslan.py, parallel_reads.py and tool_execute.py (SUB card :179, :189).
- **HR (4):**
  - HR-1b: a one-click git config grant with an allowlist revert, and `.sample` hooks.
  - HR-2a: the write_file run-later card.
  - HR-2b: the push card lists CI files, plus a card after a git refusal. The user decided this on 2026-11-10.
  - HR-3: the text hint.
- **Command policy (4):**
  - The deploy-program rule. It was on ⓪Plan's list from 2026-11-08 and was measured on 11-10: 99 deploy and secret verbs run with no card.
  - The 6 rows main under-forbids.
  - #376's remaining cases, re-measured.
  - `security -i` reading verbs from stdin, measured first.
- **ASK1 (2):** ASK1-a (the default flip, after HR-1b) and ASK1-b.
- **Classifier and S5 (3):** CLS, S5a and S5b.
- **LOOP1 (4):** c3c, built locally and not yet opened; d2; z, which is 2 PRs (LOOP1 :53-54).
- **CAP (7):**
  - CAP8-2's plugin rows. The user approved the mock and the hook rule on 2026-11-10.
  - The CAP8-2 import's hard-link refusal.
  - CAP11: a Bridge frame the user decides.
  - HOOK-1 to HOOK-4. The user moved hook running into the end of v0.1.64 on 2026-11-10, told to ⑤CAP; README §2 item 8 still says after v0.1.65 and is corrected in the next docs batch. The card waits for the user.
- **SBX (2):**
  - SBX-5b: the allow-once card for other apps' data (SBX :299).
  - The SBX settings UI: certificates and trusted devices (SBX :293). The backend exists; a mock comes first.
- **INB (4):** INB7-d, INB7-e, INB7-f and INB9. `build_brief` is still in proactive_service.py (INB :381, :451-453).
- **C7c (4):** C7c-3b to C7c-6, covering 37 `DELETE-BY: v0.1.64` markers in server/, web/src and scripts.
- **Overdue deletions (2):**
  - The SBX-2 adapter (command_sandbox.py:213), with sbx5_reference.py and sbx6_reference.py. The two reference scripts were deleted in v0.1.65.
  - The SUB3 bench markers (kernel_bench/runner.py:98, tool_record.py:23).
- **Other must items (4):**
  - ACM: README §3.2 marks it must and no card is written. Who owns it, or whether SMART-8 absorbed it, is open.
  - #298b: README §3.3 marks it must; #298 is open.
  - SIDE-1 and SIDE-2: 2 PRs, mock first.

**Total:** 6 in review and 48 to build, 54 in all. ④参谋's independent count is about 45 that block the tag plus about 17 that don't. The two are being reconciled into must and not-must in the next docs batch.

**Should items added by the user on 2026-11-11 (10):** these join the list, bringing it to 64.
- S6 (README:112).
- S4a follow-ups: an unopened card shows as expired, and Settings lists approvals that run outside the sandbox (0162/README:262). These may fold into S6's PR.
- S4b (README:112).
- IMG1-B: a CSP on the main window (README:211).
- NET: a site allowlist for the proxy (README:99). Card first.
- MCPF1 (MCPF1 card:5).
- C5a (README:108).
- K6 (README:111).
- L6: background processes (README:100). Card first, after the sandbox chain.
- L7: goal mode (README:100). Card first; it merges only if the M64 bench doesn't regress.

**Order (the user, 2026-11-11):** do everything, in three tiers. Lanes work in parallel; a tier only sets priority, and nothing waits for a whole tier. ⓪Plan reports each finished tier to ④参谋.
- **Tier 1, security (20):**
  - HR-1, HR-1b, HR-2a, HR-2b and HR-3.
  - The 4 command-policy items.
  - #816 and the CAP8-2 hard-link refusal.
  - SBX-5b, the SBX settings UI (mock first) and the SBX-2 adapter deletion.
  - ASK1-a and ASK1-b.
  - CLS, S5a and S5b.
  - #298b.
- **Tier 2, features and cleanup (34):**
  - SUB: 5b, 5c, 5d, 5e, 5f, #799's follow-up, the commander stop, SUB6, SUB7 and the search.
  - LOOP1: d1, c3c, d2 and z (2 PRs).
  - CAP: the 6a export, the 8-2 plugin rows, CAP11 and HOOK-1 to HOOK-4.
  - INB7-d/e/f and INB9.
  - C7c (4 PRs).
  - ACM.
  - SIDE (2 PRs).
  - The SUB3 markers.
- **Tier 3:** the 10 should items above, in 9 or 10 PRs. S6, S4b, IMG1-B and NET may run alongside tier 1, since they are security.

**Not PRs:**
- The SBX-8 sitting: the user runs it; the runbook is in SBX-measurement.md.
- The real-Mac checks listed below.
- Codex's bypass corpus and an Astra review for HR-1.

### 2026-11-07, morning

Heads and states are as read on 2026-11-07 at 02:48 UTC; main is `ac34420f`. The sections below this one are history. Lanes are named as in `docs/sessions.md` §1.

**Merged since the night's list: 14** (counted with a `merged:>=` search for 2026-11-06 23:20 UTC; 47 since 16:00 UTC that day):
- **CAP:** #733 (CAP7b server), #735 (CAP8b server), #661 (CAP9 server half), #751 (GitHub's remote MCP host joins the one-click list);
- **LOOP1:** #740 (b), #742 (a1: the registry, web, memory, tasks and jobs), #743 (L0: the tool table dump), #745 (c1a), #746 (a3), #741 (L0b);
- **S2a-3:** #729 (c: `shell_grammar`, not wired);
- **FMT1:** #736 (PR 2), #747 (the whole code block is tinted);
- **INB8:** #730.

**What's left (counts only):** the night's list counted about 65 at 23:20 UTC (about 44 of the original 65 and about 18 of LOOP1's 21, plus the new items); 14 merged since, so about 51 remain. The counts are rough. **LOOP1 is 21 PRs**; the "about 25" in the section below is wrong.

**Open PRs, and who has the next step** (replaces the open-PR tables below; every armed PR merges when its required checks are green, `review-ok` included):

| PR | State | Next |
|---|---|---|
| #748 LOOP1 c1b | armed; `review-ok` is posted at this head; checks green | merges on its own |
| #750 SUB2 | armed; checks green; no `review-ok` yet | ⓪Plan's review at the card's effort, then `review-ok` |
| #749 `remember` | armed; checks green; no `review-ok` yet | ⓪Plan's review, then `review-ok` |
| #744 CAP8-1 (server) | armed; the max review's three blockers are fixed at this head; `macos` is red here | ⑤CAP looks at `macos`, then ⓪Plan's delta review |
| #715 HPW | armed; checks green; the max review at the earlier head was not OK; no delta review yet | ⓪Plan's max delta review (option (b) is decided, below) |
| #668 SBX-6a | OK at this head (delta check); conflicts with main; not armed | ③Hands makes by-name CONNECT `:443` only and merges main; ⓪Plan reads the new hunks |
| #666 SBX-4a | draft; CI running; OK on the count hunks | Codex's 4p gates, then the user clicks Ready and merges |
| #531, #535 (SBX-4a part 1, SBX-5a) | drafts, clean, no checks | ③Hands; close #531 when #666 merges |
| #375, #376, #378, #396 (S2a-3) | #375 conflicts; #376 has a new head | ③Hands, one step at a time; #396 can't stand in for the real-shell differential, since it tests Linux's bash |
| #298 SECURITY.md | conflicts | kept open: the audit sees the final wording once the SBX chain settles |

**The gate for SUB, S5a and SIDE is met for web, memory, jobs and tasks:** LOOP1 `b` (#740) and `a1` (#742) are on main. Any other tool family they extend must be on main before their slice.

**Decisions in force (the user, 2026-11-07):**
- **`review-ok`** is a required status on `protect-main`, and the author arms a PR when it opens. The rules are in `docs/sessions.md` §5, "The merge flow".
- **L11-3b is option A:** the Memory tag on the practice's row, a hint under the list and the scope in the turn-on sheet; nothing in chat, web only. It ships in the same release as #718 and #738. The card is corrected below and in [L11-3](L11-3-rule-followups.md).
- **CAP8, importing MCP config:** custom programs are offered on the import sheet, unticked, with a plain line saying the program runs with no sandbox. This loosens the card's rule by the user's decision.
- **Plugins** are a group of their own, shown once one is installed, not inside Connections.
- **One-click host list:** `githubcopilot.com` under GitHub (#751, merged).
- **`remember`:** an explicit save must reach a cloud model (#749).
- **Agent config files** (`~/.claude.json`, `~/.codex/config.toml`) are protected in the sandbox's secrets list; ③Hands also checks what that does to the `claude` and `codex` CLIs under the sandbox.
- **FMT1:** the whole code block is tinted (#747, merged).
- **#668:** CONNECT by name only on `:443`; any other port uses the pinned address.
- **#715 HPW:** option (b). Unknown focus is allowed only when the target app is in front, and Hands brings it forward with `front: true` before it pastes.
- **#730 INB8:** as built (merged). Web and folder changes and "noticed something" no longer pop; approval cards don't pop in quiet hours; a card still waits 30 minutes; `job_followup` no longer pops either. The INB card is corrected to match.
- **`docs/sessions.md` §5** stays as narrowed in #716.

**A correction to the older text:** the 2026-11-02 line "Mocks: … L11-3b … are OK'd" (under "Decided today (2026-11-02…)") predates the scope row. The user redid the mock and chose option A above. The card [L11-3](L11-3-rule-followups.md) is corrected, and the "Merged for v0.1.64" table below stops at 2026-11-02: the dated sections are the record after it.

**Gates, as read now:** SMART-5 passes (3 repeats, a rule fixed in advance). STY2 doesn't hold yet (16 of 27 passed against the baseline's 20 of 27; waiting 3 against 0). The fix, `known_local_failure`, goes to ③Hands at effort=max, and the re-run waits for it. This replaces "SMART-5 … reruns it now" in the 11-07 section below.

**Before the v0.1.64 tag, added:**
- **L11 PR-C is on main (#738), so L11-3b must ship with it:** without the Memory tag, a practice can stop applying outside one folder with no notice. The release needs the web part, not only the server part.
- **C7c-5 ships in the same release as C7c-3a** (#713).
- **HPW's real-Mac check gets one more case:** a target app opened in the background, pasted into with `front: true`. The 500 ms and 100 ms waits were never measured on a real Mac.
- **SBX-6a with a system proxy** on a real Mac (an upstream proxy resolves a name again, so the LAN decision must hold at the first lookup).
- **The Reminders cleanup after the STY2 bench stays the user's** (`cleanup_t1`, with `--delete --yes`).
- **SUB on a real Mac:** at the real-Mac sitting, open a commander conversation that started sub-sessions from the phone, and check that its steps and reports show how many are running and how many are done.

**Flakes to add to the list** (`test_uni1b_hidden_characters` and `test_mcp_exposure` are already on it in the section below):
- `test_cloud_upload_rule::test_balanced_nesting_reaches_a_card_too` (a 5 s wall-clock budget under load);
- `test_k9b_steering::test_the_iphone_a_message_from_another_socket_reaches_the_turn_running_on_the_window` (unproven);
- `web/src/__tests__/inb7c1-pick.test.tsx`.

### 2026-11-07

Heads and states are as read on 2026-11-07; main is `4592a1e7`. Each lane moved to a fresh session that day; lanes are named as in `docs/sessions.md` §1.

**Decisions of 2026-11-07 now in the cards (the user, relayed by ④参谋):**
- scope stays and everything planned ships in v0.1.64; the aim is less rework and less over-defence;
- ASK1 (existing installs, old scheduled tasks, sandbox first), INB8 (what pushes), the K7/K8a/K9a/K9b switches (deleted), S2a-3's blocking bar, and `docs/sessions.md` §5;
- LOOP1, the agent loop restructure, runs now (card in #717).

**Merged since `be6d3114`:**
- #706 (migrations 0087 and 0088 reserved for ASK1);
- #705 (the ASK1 card; chain order corrected);
- #707 (local paths and private excerpts removed from the public docs, step 1);
- #712 (SBX: rclone's, s3cmd's and gsutil's credentials are protected paths);
- #710 (SMART-8: azcopy reads as a network program in both card readers);
- #711 (SMART-5 bench: counts the tools OpenClaw runs through `dispatch_action`);
- #709 (SMART-5 round 2: finding a tool isn't work; answers stay answers after looking).

**What's left (counts only):** about 65 PRs at `be6d3114` (about 25 in the chain, about 40 off it), plus about 25 for LOOP1, is about 90; 7 have merged since, so about 83 remain. The counts are rough and carry no dates.

**Open PRs, and who has the next step:**

| PR | State | Next |
|---|---|---|
| #693 cloud uploads ask | OK; armed, checks running | ③Hands; then a small follow-up PR (the "not covered" items on the PR, a `RecursionError` → `unreadable`, azcopy short subcommands) |
| #686 delete to Trash | max delta review not started | ③Hands sends the head, ⓪Plan reviews; `cd` plus a relative `rm` stays for S2a-3 |
| #668 SBX-6a | max review running | ⓪Plan posts it, then ③Hands |
| #666 SBX-4a | draft; max review running | ⓪Plan posts it; the user clicks Ready and merges |
| #538 SBX-7 | reviewed, 8 non-blocking findings; no CI checks at this head since the retarget | ③Hands pushes to start CI; ⓪Plan decides finding 1 (proxy refusals aren't counted and get no re-run card) before SBX-8 |
| #531, #535 (SBX-4a part 1, SBX-5a) | drafts | ③Hands |
| #715 HPW | max review running | ⓪Plan posts it, then ③Hands |
| #375, #376, #378, #396 (S2a-3) | open since v0.1.63; #375 conflicts | ③Hands rebases after SBX-7; Codex writes the test content |
| #704 MODEL1 | clean; max delta review running | ⓪Plan posts it, then ②Main arms |
| #708 FMT1 PR 1 | first max review posted; the author pushed the fixes and a worker that stops highlighting past 2 s (`407477f8`); that delta is unreviewed | ⓪Plan reviews the delta, then ②Main arms |
| #713 C7c-3a | clean; an independent review is OK; needs ④参谋's other-session OK | ②Main merges main, then arms |
| #716 CI counts | clean; max review not started (⓪Plan's four conditions are in its body) | ⓪Plan reviews, then ②Main |
| #661 CAP9 | clean; OK at `b6194a9a` | the user merges |
| #714 CAP7a | OK; armed | ⑤CAP; CAP7b must handle `discovery.py:233` (`kind == "mcp"` only) |
| #718 L11 (b) PR-B | memory and practice writes: security surface | ⓪Plan's max review, then ⑥Helper |
| #717 LOOP1 card | docs; waits for ⓪Plan's OK on its design choices | ⓪Plan, then the LOOP1 session |
| #719 foreign keys on in the shared test engines | tests only; armed; the 35 failures were all fixtures | ⓪Plan |
| #298 SECURITY.md (only `run_python` fails closed) | green, docs | kept open: the audit sees the final wording once the SBX chain settles |

**SMART-5:** ⑥Helper reruns it now that #709 and #711 are both on main. Last result (round 2, `5b8a0cdf`): fails on length only, pooled 15/33 vs 20/33; focus 42 vs 33, verify 9 vs 8, guide 6 vs 4, self-state 6 vs 0. STY2's 27-task gate must also rerun before the tag (the condition of #701's research cut).

**Before the v0.1.64 tag, added:**
- HPW's real-Mac check (a pasted WeChat message goes through; a real password field is still refused);
- ROUTE1's model switch on a real Mac;
- C7c-5 ships in the same release as C7c-3a (#713);
- **SBX-6 isn't closed by #668 alone.** It also needs SBX-4a and the MCP proxy PR, because the capability sandbox still reaches the name-lookup socket until those land;
- a real-Mac check of SBX-6a with a system proxy.

**Waiting on the user:** the three open items from the 11-03 list are answered and dropped here. What's left:
- merges: #661, #666, and Codex and Bridge-frame PRs;
- Ready on #666;
- S5a's clickable demo, and the other mocks waiting for a look.

**Flakes to add to the list:**
- `test_window_permissions` (`test_once_a_card…`);
- `test_memory_deletion_ledger` (parallel writers);
- `TaskPanel` under Strict Mode;
- `test_mcp_exposure`;
- `test_mcp_supervisor_real`;
- `product-language-coverage`;
- `test_uni1b_hidden_characters` (a wall-clock budget under load).

### Evening update (2026-11-03)

**Merged today after the handoff:**
- #697 (the handoff STATUS);
- #688 (SMART-8: the Mac card);
- #680 (SMART-3/4);
- #674 (SMART-1, merged by the user);
- #698 (the 「查到」 follow-up);
- #700 (ROUTE1 change 6: priced providers' seed comes from prices.py);
- #699 (ROUTE1: task routing removed; every role follows the conversation's model, else the primary);
- #701 (SMART-5 gate fixes: closing lines only after work; version via `my_status`; the retry line);
- #702 (SMART-5 bench: OpenClaw 2026.10.10's reply and trace).

SMART-1 to SMART-4 are all on main, and so are the SMART-5 fixes. The gate rerun (3 repeats) is next.

**Open, and who has it:**

| PR | State | Next |
|---|---|---|
| #693 cloud uploads ask (③Hands) | effort=max review: 2 blocking (quoted option values; options after the first word, gh/azcopy); fix pushed at cd962905 | ③Hands sends the head; max delta review with the same reviewer |
| #686 delete to Trash (③Hands) | rebased at 03f60401 | max delta review when ③Hands sends it |
| #661 CAP9 (⑤CAP, the user merges) | one focus finding | paused until the 11-07 reset |
| #666, #668 (SBX-4a, SBX-6a) | drafts, conflicting | SBX chain, ③Hands |
| #531, #535, #538 (SBX-4a part 1, SBX-5a, SBX-7) | drafts | SBX chain, ③Hands |
| #375, #376, #378, #396 (S2a-3) | open since v0.1.63 | SBX chain decides; no work before the reset |
| #298 (SECURITY.md: only `run_python` fails closed) | green, docs | kept open: the audit sees the final wording once the SBX chain settles |

**SMART-5, the "feels smart" gate: fails, on length only.**
- **Round:** main 14b1bd81 against OpenClaw 2026.10.10, both on deepseek-v4-flash. 13 tasks, one run each. $0.19, no 402s.
- **Gate (passed of judged, Arslan vs OpenClaw):**
  - focus 14/17 vs 10/17;
  - **length 5/11 vs 7/11 (behind);**
  - verify 3/4 vs 3/4;
  - guide 1/3 vs 1/3 (with #702's task 8 fix);
  - self-state 1/2 vs 0/2.
- **Cause:** STY2's closing note ("What I did / How I checked / Not verified / Watch") landed on plain chat answers, on 7 of 13 replies against 4 of 13 before. A one-line "which model" answer came out at 54 words against a budget of 40.
- **Before/after:** the build before SMART-2 (d480febb) passes the length gate. Tasks 2 and 3 got worse after.
- **The unpatched grader said "pass".** OpenClaw 2026.10.10 moved its reply and its transcripts (now sqlite), and the bench read them wrong. The round was re-extracted; #702 fixes the bench.
- **The fix is #701:**
  - the note only after a turn that did work;
  - version and state questions go to `my_status`;
  - the retry line ends the guidance.
- **Next:** #701 and #702 have landed; ⓪Plan reruns the gate with 3 repeats per task.
- **Results:** in the bench root outside the repo (`arslan-bench-smart5/results/`).

**Decided by ⓪Plan today:**
- **ROUTE1 change 6, option (b):**
  - Anthropic's preset default moves to `claude-sonnet-5-5`, for new configs only;
  - Gemini's unpriced `gemini-3.5-flash` is the one named exception;
  - unpriced providers keep their hand-kept seed (K4a).
- **#699 is reviewed at effort=max:** migration 0086 clears user choices, and §5 counts "migrations that drop data" as security surface.
- **#701's research cut:**
  - a turn of web searches and reads only gets no closing note;
  - the research rule already makes the reply cite what it read and say what it could not verify;
  - **condition:** the STY2 27-task "done without evidence" gate is rerun before the tag and must not regress.

**New card: [HPW](HPW-hands-password-refusal.md)** (the user, 2026-11-03, via ④参谋; ③Hands after its SBX items; effort=max). Hands refused a paste into WeChat as a "password field" because WeChat doesn't report focus. Now only a known secure field, or system-wide secure input when focus is unknown, refuses; the refusal says which.

**Found today, to card (none started before the reset unless the user says so):**
- **Security, ③Hands after #693/#686:** a class of shell spellings gets past every command-word rule, layer ① included:
  - zsh precommand modifiers and equals expansion;
  - ANSI-C-quoted command words;
  - launchers with option arguments;
  - quoted subcommands.

  Only the sandbox stops them today. Effort=max review. The exploit strings go in tests only.
- **SBX:** `rclone.conf`, `~/.s3cfg` and `~/.boto` are not in `command_sandbox._SECRETS`, so a missed cloud upload could use the user's own credentials from inside the sandbox.
- **⑤CAP after the reset:** neither card reader lists `azcopy` as a network program.
- **#693 follow-ups:** the other clouds' CLIs listed under its "Not covered".
- **#700 follow-up:** a dated price row with the same version as its alias ties with it; keep the shorter id.
- **Flake:** `test_window_permissions::test_once_a_card_in_a_turn_goes_unanswered_the_turns_later_cards_do_not_wait` fails about 1 in 3 when run alone (⑥Helper). Also seen once under load: `test_mcp_exposure` (②Main).

**Before the v0.1.64 tag:**
- **The user present:**
  - the real-Mac signed-feed updater test (#684's body);
  - OCR, PDF and attachments;
  - Q1c end to end with build 31;
  - **new:** ROUTE1's model switch on a real Mac (switch the main model; a new chat, a summary and an image turn all follow it);
  - SBX-8, the bench on the user's Mac;
  - **new:** HPW: paste a WeChat message, and confirm a real password field is still refused.
- **Gates:**
  - **SBX-6** is a hard condition: SBX-6 on main, or the one-line no-name-lookup fallback in any-declared mode;
  - **SMART-5** passes with 3 repeats;
  - **the STY2 27-task gate** does not regress after #701;
  - **M64** does not regress.
- **Live:** the IPB privacy line (#667, merged).

**Waiting on the user:**
- **Reminders cleanup** from T1: `.venv/bin/python -m scripts.kernel_bench.cleanup_t1 --delete --yes`.
- **⑥Helper's earlier probe-rule slip:** whether to rotate the key.
- **An old metering proxy** has been on :8900 since Oct 24.
- **Merges that are yours:**
  - #661 after the reset;
  - #666 once Codex's 4p gates land;
  - Codex PRs and Bridge-frame PRs.
  - A PR that went CLEAN before it was armed, as #674 did today.

**Pacing (the user, via ④参谋):**
- The weekly quota is about 90% used, resetting 11-07 00:00 CST.
- Critical path only: SBX 6a/4a/5a/7, SMART, ROUTE1, MODEL1, FMT1, IPB and iOS 1.0.
- 2–3 lanes at once.
- **The model-by-job trial:** Opus for every code review, security, SBX and critical-path code; Sonnet for docs, relays and ⑦Codex, plus FMT1 PR 1 as the trial; Haiku for read-only search only.
- ⑤CAP is paused after #688.

**Handoff note (2026-11-03, morning):** ⓪Plan moved to a fresh session today (the user agreed to the handover; part of the model-by-job pacing trial). It starts from this page, the cards and the memory index; nothing in a scratchpad counts as handoff.

### ⓪Plan handoff (2026-11-03, morning; its tables are superseded by the evening update above)

**Merged since the late-evening update:**
- #525 (retire the pocket);
- #683, #684 and #687 (DEP1: open Dependabot alerts went from 116 to 8, with no critical or high);
- #677 (SMART-2), and #691 and #696 (the model-switch fix, parts A and B);
- #658 (STY2: the bench gate passed, 18→20/27 passed, 0 waiting, 5→4 done-without-evidence);
- #694 (the repeated-correction bug), #689 (SMART-8, the plain phone heading);
- the #690, #692 and #695 cards (ROUTE1, MODEL1, FMT1).

**Open, and who has it:**

| PR | State | Next |
|---|---|---|
| #688 SMART-8 Mac card (⑤CAP) | OK at 47eb21ba; now conflicts in command_confirm.py since #689 landed | ⑤CAP merges main (keep lang, rules, unreadable and net), then gets an identity re-OK and re-arms |
| #680 SMART-3/4 (⑥Helper) | waited for #658, which has landed | merge main, identity re-OK against 6aa3e94e's OK, arm |
| #674 SMART-1 (③Hands) | OK at 63b0207c; the head is now c2de6cce and it conflicts | merge main, identity re-OK, arm |
| #686 delete to Trash, first half (③Hands) | the head is now d6ca11f8 (two cd forms and the protected-target card wording); conflicts | merge main, max delta review |
| #693 cloud-upload terminal_policy rule (③Hands) | new | effort=max review |
| #661 CAP9 (⑤CAP, the user merges) | one focus finding (an install card steals focus from an open Dialog) | paused until the 11-07 reset |
| #666, #668 (SBX-4a, SBX-6a) | drafts, conflicting | SBX chain, ③Hands |

**Queues:**
- **②Main:** ROUTE1 (card in README §ROUTE1; it carries #696's two missing tests) → MODEL1 (a mock first, effort=max) → FMT1 (copy only, no share, in v0.1.64; PR 1 is the Sonnet trial card).
- **⑥Helper:** #680. Then a small 「查到」 follow-up: the advice words 「可」「能」「去」 match inside 「可能」「过去」「功能」, and a bare 「网络」 isn't a web word. Then L11 PR-B and PR-C.
- **③Hands:** #674, #686, #693, the cloud-upload rule, then the SBX chain.
- **①iOS:** build 31; the demo off the pocket; the reply-formatting work (the user OK'd the mock); its own pre-submission steps.
- **⑤CAP:** paused after #688 until the reset.

**Benches:**
- **SMART-5** (Arslan against OpenClaw on deepseek-v4-flash) runs once SMART-1 to 4 are all on main (#674, #680).
- **How to run it:** a metering proxy on :8910 with a fresh BENCH_ROOT, BENCH_CAP_USD around 8 and BENCH_RUN_CAP_USD 2.5. If the log shows a 402, stop and ask the user to top up DeepSeek.
- **Afterwards:** each round leaves Reminders lists for the user to clean with `cleanup_t1 --delete --yes`.

**Ways of working that held up:**
- **Recounting a Codex or count-touching PR after main moves is gone since #716.** The macOS job's counts are pinned per file in `tests/macos_expected.toml` (`markers`, `cases`, `xfail`), so a PR changes only the tables of the files it touches; see `docs/sessions.md` §3. Take the numbers from the macOS job on the PR, which prints what it saw. The ci.yml `EXPECTED` / `EXPECTED_XFAIL` and the mirror's `EXPECTED_TOTAL` / `PARAMETERIZED_EXTRA_CASES` no longer exist.
- **Re-OK after a merge of main:** compare the PR's own +/- lines against its base before and after, excluding only the resolved files.
- **Reviewer subagents:** Opus, at effort=max on the security surface and high otherwise. Resume the same reviewer for deltas.
- **Model for security work (the user, 2026-11-10):** security reviews and security code run on Claude Opus 5.5 or a stronger model, such as Fable 5.2. A review states which model it ran on.
- **When a Claude safety check stops adversarial probing:** don't route around it. The user decides; Codex Astra covers it via ⑦Codex.
- **Arm while CI is pending:** a CLEAN PR can't be armed.

**Before the v0.1.64 tag (the user present):**
- the real-Mac signed-feed updater test (#684's body);
- OCR, PDF and attachments;
- Q1c end to end with build 31;
- the IPB privacy line is live (#667, merged).

**Previous update:** 2026-11-02 (UTC), late evening. **Since the evening update: 12 more merged**, among them all three Codex SBX p-parts (#669, #671, #654), SMART-2 (#677), L11 (b) (#681), CAP4a-3d (#604), DEP1 (#683, #684, #687) and the privacy page (#667). Main is green at 8c3a899d (run 41421660022). Open Dependabot alerts went from 116 to 8 (0 critical, 0 high, 7 medium, 1 low). **Pacing (user, via ④参谋):** until the 11-07 quota reset, only the critical path runs (SBX 6a/4a/5a/7, SMART-1..4, DEP1, IPB and iOS 1.0), with 2–3 sessions and effort=max only for security reviews. CAP9 (#661) waits for the reset. **iOS completeness is a v0.1.64 must** (the user expects Mac v0.1.64 to ship with the matching iOS features complete, so that the iOS app can go to App Store review as soon as possible); ①iOS's list is below.

## Merged for v0.1.64 (newest first)

| PR | What | Merge commit |
|---|---|---|
| #667 | Privacy page: what the Mac sends the iPhone (IPB), in both languages | `8c3a899d` |
| #654 | SBX gates: delta-review pin gaps and the release boundary (Codex) | `70fbeab7` |
| #685 | Bridge vectors: `phone_drops` marks the block a phone drops by design | `fb6b7bc3` |
| #687 | DEP1 Python: Pillow 13, pypdf 6.21.4, PyJWT, certifi, urllib3, filelock | `375c597a` |
| #684 | DEP1 Rust: tauri-plugin-updater 2.14.1 (zip 9, tauri 2.12.5, rustls), the updater goes direct when proxy.rs does | `672af7c6` |
| #683 | DEP1 npm: vite 6.4.5, source-map-js 1.2.2, undici 7.30.1 | `33d96e81` |
| #604 | CAP4a-3d: a Registry server whose entry changed is parked until you keep it | `d0fae816` |
| #681 | L11 (b): Arslan never writes a rules file on its own; the card goes | `846a5305` |
| #677 | SMART-2: `my_status`, Arslan's own live state | `afb84061` |
| #671 | SBX-5p: CAP6b and cache denial contracts (Codex) | `d480febb` |
| #682 | Delete cards move to the Trash; DEP1 card; STATUS | `6d350f5a` |
| #669 | SBX-6p: release-critical proxy and network denial gates (Codex) | `2347c542` |
| #676 | SMART-7a: the chat input wraps and grows, then scrolls | `bc9cf50b` |
| #679 | SMART-7b: a prose fence wraps; a code fence keeps its horizontal scroll | `625543b2` |
| #652 | IPB-2: the Mac's own state on status.snapshot (mac) | `260b90a7` |
| #678 | SMART-5: the "feels smart" bench, Arslan against OpenClaw on one model | `9df71108` |
| #675 | SMART and SBX cards: the user's 2026-11-02 decisions | `dbdeff84` |
| #670 | SBX-4p: Python, artifact and MCP denial contracts (Codex) | `b383c5cf` |
| #673 | SMART card, a v0.1.64 must | `e1bfd3a7` |
| #672 | Progress: the run drawer is gone, with its fleet radar and sparkline | `20ccb304` |
| #636 | INB7-c4c: the 「应用」 chip; Hands and judgments fold into 「诊断」 | `4cad2fbb` |
| #520 | SBX-3a: the commands' build half on the default-deny base | `a565bc62` |
| #665 | LOAD: the M-2 MCP fuzz says which path a failure took (MCPF1) | `626c3feb` |
| #660 | LOAD: the MCP slow-close test no longer races its two timeouts | `784bc3b5` |
| #662 | BRG1 follow-up: the pairing state under a lock, and the order tests | `f800df61` |
| #633 | INB7-c5: what waits on you in the inspector while no run is picked | `9d0005b9` |
| #634 | INB7-c4b: the picked run's Hands calls and judgments in 「诊断」 | `ab8abbcc` |
| #663 | CI: the Bridge's tests under ThreadSanitizer (10-minute timeout) | `a4188e67` |
| #664 | Tests: L11 Overview's rules row doesn't count fetches (main CI flake) | `51a72794` |
| #657 | BRG1: one lock over the Bridge Mailbox's state | `5c2e9d0b` |
| #659 | gitleaks: #650's test fixture allowlisted on main, anchored | `32223c20` |
| #631 | INB7-c4a: the inspector's 「诊断」 tab | `d9223e5e` |
| #651 | IPB-1a follow-up: #647's security review (F1–F5) | `031fed45` |
| #656 | L11-3b (not UI): each lesson says where it stands with the folder's rules | `76a29d84` |
| #655 | IMG1 follow-up: the frame check parses exactly what the frame gets | `f198e0db` |
| #653 | BRG1 card | `f089fd01` |
| #648 | IMG1: web images in Markdown are chips; frames load nothing from the web | `0095d523` |
| #645 | SBX-3a gates 2 and 4 (Codex): measured service grants; multiprocessing decision | `a343a875` |
| #629 | INB7-c3: the inspector's 「改动」 tab | `7ddce445` |
| #627 | INB7-c2: board F's chips over Recent work | `d5211959` |
| #647 | IPB-1a: the week and the task results on status.snapshot | `c1526caf` |
| #646 | IMG1 decided: A + C now, B later | `52e12282` |
| #644 | Merge rule: security-surface and product-code PRs may auto-merge after a review at the current head | `5d60c087` |
| #624 | INB7-c1: one pick on Progress, the inspector beside the list | `68feebbc` |
| #643 | The user OK'd IPB's frames; Decide 3 leaves context out of 1.0 | `74192fd9` |
| #622 | INB7-b: Progress's one time axis, a bar per run, a picked run's steps with a replay | `642e750f` |
| #642 | STATUS after #639, #640 and #641; Codex's SBX-3a gates branch | `c6adf955` |
| #626 | L11-3d: one Add or Remove at a time, the recorded copy, folder-by-folder opens | `31ae56c2` |
| #625 | CAP4a-3c follow-up: a listed organization's install keeps its id | `1c9507e9` |
| #641 | LOAD6: DIFF2's signed commit is built with git plumbing, so setup runs no signer (the flake that turned #639's backend red) | `983c8e48` |
| #639 | IPB card for iPhone 1.0's part B; STATUS after the evening merges | `c08ca213` |
| #640 | IPB's frame change list (②Main, reviewed by ①iOS), for the user's OK before any frame code | `f853a811` |
| #638 | STATUS: the midday merges, the user's return list, SBX-3a's D1 and D2 | `d98a411c` |
| #615 | INB: set-aside reminders | `ffd605c6` |
| #630 | INB follow-ups from the #611 and #605 reviews | `fcab85a7` |
| #628 | SEC1 follow-up: a credential in a `--name=value` option | `eadc54cb` |
| #623 | CAP5c: a hand-added npx or uvx package is pinned to one exact version, or refused with why | `741a1154` |
| #637 | Judgments: each row names the run it belongs to (run_id, migration 0085) | `9d31b625` |
| #632 | Hands trace: each entry names the run it was made in (run_id) | `f492b722` |
| #621 | L11-3a: Overview's Remove works from the rules record (macOS count 421) | `537fdb77` |
| #635 | Docs: migration 0085 is judgments.run_id; next free is 0086 | `cd12973f` |
| #614 | INB5b-3: every waiting thing has a row that says why | `a1cffee9` (main CI 41292077511 success, covering the six below it too) |
| #612 | INB5b-3: the Scheduled page reads the server's count, and opening a task marks it seen | `9e1811bd` |
| #611 | INB5b-3: a stopped job's card waits out a scroll, and a held button looks held | `ac1ebcc2` |
| #610 | INB7-a: Progress leads with what waits on you, and the cost opens by model | `4372a98b` |
| #608 | UNI1b-4: a ZWNJ or ZWJ between two ASCII letters joins nothing, so it is marked | `35301b62` |
| #619 | SBX-3p (Codex): the commands' denial gates, 56 strict xfails (macOS count 420). Astra: merge, two non-blocking P3s queued for Codex | `a3d6abb8` |
| #605 | INB5b-2: the Inbox is gone; what waits on you is one number on Progress | `826b8920` |
| #617 | IMG1 card: Markdown images from the web | `cba1a243` |
| #616 | STATUS: morning list additions and the user's 11-01 decisions | `e94f338b` |
| #607 | UNI1b-3: the import scan blocks only Tag characters and bidi controls; whatever else shows nothing is counted | `11940e65` |
| #602 | INB5b-1: what waited in the Inbox comes back to its conversation | `ca10c0db` |
| #601 | INB7-1: a job a restart cut short says so when it happens | `431b1cc1` |
| #584 | CAP4a-3c: the one-click list (D) decides which Registry MCP entries get a card | `2ceabb40` |
| #618 | L11-3 card; K10 + L11 smoke steps | `19b55a22` |
| #563 | CAP4a-3a: the scan blocks "download and run" (a known limit: two parts unreviewed) | `6953a7c4` (main CI 41255177791 success, covering the morning batch) |
| #606 | CAP5b: each one-click install downloads into its own cache | `845feff8` |
| #452 | STY: warm but not fake in chat; four rules for task reports | `022b97aa` |
| #603 | L11-2: "make this a rule for this folder?" | `209e5381` |
| #590 | INB5a: one count of what waits on you (migration 0084) | `b4cdc0b4` |
| #597 | UNI1b-2: VS15/VS16 and IVS budget; the listing scans what the import scans | `f107f594` |
| #569 | CAP4a-3b: an MCP server's license is read at the installed version | `e40cae3a` |
| #565 | Hands: app names shown cleaned everywhere | `ce12502e` |
| #613 | STATUS: the morning merge list | `425396f1` |
| #609 | Tests: LOAD5, DIFF2's marker test survives a busy signer | `0595fb22` |
| #600 | Tests: INB4's retry test | `0de91cc8` |
| #599 | STATUS: the bedtime batch | `27639d13` |
| #591 | The user's 14:45 decisions; SBX-M ran; CAP5a's hand-added limit | `874cc159` |
| #594 | L11-1: a file's and a message's language have their own rule | `fe611fbc` |
| #595 | K10-1: a folder's rules (AGENTS.md, else CLAUDE.md) go into each turn | `71cc82f4` |
| #589 | INB4: "done, not seen" in the sidebar, the project row's most urgent state, the seen mark (migration 0083) | `2f43d0d8` |
| #585 | INB3: the Scheduled page, with a sidebar entry that carries a dot | `3206dfa0` |
| #588 | DIFF2-2 web: a repo folder's branch, PRs and files in Overview's Changes | `20c143cc` |
| #587 | DIFF2-1 server: Changes for a working folder that is a git repo | `61bc615f` |
| #586 | UNI1b: hidden characters in a skill's text are always marked; the save card and the import panel count them | `a2e38bfe` |
| #577 | CAP5a: an installed connection is pinned to its first test's tools; a change stops it until the user accepts | `aa1d4f32` |
| #582 | JUDGE1 clean: at boot, drop ledger rows that hold memory text from before digests | `9af258f6` |
| #560 | Tests: MEM1's fail-safe through the real judge | `d4b287c4` |
| #598 | SBX-2 (Codex): check network allow shapes and TCP deny order. Astra (high) and Claude (effort=max) reviewed | `baabe4ea` |
| #596 | Migration 0084 to INB5a; next free is 0085 | `ad610bc7` |
| #592 | SBX-M report: the SBX-2 corpus on the user's Mac | `71f79c3d` |
| #593 | Tests: the sbx_mac corpus is opt-in for a local run; CI's macOS step unchanged | `ce12f08a` |
| #579 | Migration 0083 to INB4; next free was 0084 | `f5470042` (main CI 41211934156 success, covering #574 … #579) |
| #580 | DIFF1 web: a turn's change opens side by side from Overview's Changes | `7c8bf7c4` |
| #450 | C7c-2: migration 0073 drops router_decisions | `313707bb` |
| #581 | INB6: a scheduled fire keeps its run, a read keeps its paths, diagnosis counts host runs | `ee961611` |
| #557 | EXC1b: every silent broad except that returns or continues says why | `a0874c7f` |
| #548 | TITLE1: the model's approval texts name the step by a model title | `507c99ed` |
| #559 | MEM1: memory write hygiene | `ca8583e8` |
| #561 | CAP4a-2: an MCP server's lock is resolved before the card, and a yes installs exactly that lock | `3c8a40fe` |
| #574 | SBX-2 (Codex): preserve TCP allow pairs and reject port-22 exclusions | `9c57ea5f` |
| #583 | DIFF2 card | `ef6283b2` |
| #578 | The user's 10-31 decisions: DIFF1/DIFF2 picks, allowlist D, UNI1b B, JUDGE1 clean | `c26af15c` (main CI 41203188734 success, the first full run since #570) |
| #575 | SBX-M runbook | `300e391e` |
| #573 | K10 + L11 card: folder rules (`AGENTS.md`) and where the output's language comes from | `0a61369f` |
| #571 | This page: tonight's merge order; lanes restarted | `2876f11a` (main CI 41200897587 covers everything from `dc926523` on; the runs on `dc926523`…`0a61369f` were cancelled by the next merge) |
| #555 | EXC1a: every silent broad `except: pass` says why on its line, and a test keeps it so | `53c68977` (main CI 41199089324 queued when this was written; the four runs before it were cancelled by the next merge) |
| #567 | JUDGE1: stored lessons reach the judge only where memory may be shown; the judge keeps digests | `318d0b02` |
| #553 | DIFF1 server: one changed path of a turn as a line diff | `dbbb9a81` |
| #526 | UNI1a: one cleaner for names; skill bodies keep ordinary text; bidi controls shown escaped (migration 0082) | `e3cef4a1` |
| #570 | SBX-2 fix (Codex): the any-declared mode refuses port exclusions. Astra (high) and Claude (effort=max) reviewed | `dc926523` |
| #572 | SMOKE.md: SB1's real-Mac steps | `f97b0f1b` |
| #566 | This page: INB questions, INB3 mock, the next queue | `06b2c785` |
| #545 | WB1-3: Overview's Changes, what each turn did in your folders, with its undo | `6180d52c` |
| #554 | Hands: the access card's heading is Arslan's words; the model's why is its own line | `98879c65` |
| #568 | INB3 server half: what could not be asked, per conversation | `6087ed1c` |
| #519 | SKF1: every skill the user has reads unframed (D2), in one place | `a2bb4a25` |
| #539 | CAP4a-1: a skill's card shows what was fetched, scanned and hashed at one commit | `be31eb43` |
| #536 | SEC1 server half: a secret in a connection's address or arguments can move to an encrypted store (migration 0081) | `c0dd6a7c` |
| #547 | NAME1: provider-safe tool names | `a8edd8eb` |
| #542 | ci.yml: a strict xfail counts as ran; every xfail pins `raises=` | `e6895710` |
| #537 | LOAD2 part 2: a stdio program that exits early is a closed connection | `f966a8e7` |
| #552 | LOAD4 card; this page | `bc2d814b` |
| #551 | Tests: LOAD4, four waits a loaded machine overran | `8e112bf7` |
| #550 | SB1-2: pin and drag in the sidebar (migration 0079) | `b7fdbc78` |
| #549 | SBX card: the listening sources read; one more SBX-M measurement | `56712874` |
| #546 | This page: #519 merges after #539's scan fixes | `a98ad04a` |
| #543 | SB1-1: newest first under the iPhone's date sections; collapse with ⌃⌘S | `f1bc0beb` |
| #544 | This page, late night | `da4cc46d` |
| #541 | Tests: LOAD3, the budget credit after a card is guarded; three load flakes fixed | `9506dc23` |
| #540 | The user's decisions D1–D3 on capabilities; this page, night | `ee9b7b54` |
| #507 | SBX-2 (Codex): the default-deny preset and the macOS corpus, staged and not wired. Astra's two reviews are posted; ⓪Plan's plumbing re-OK at `8751d6f7` is posted, and what landed is exactly that commit | `aace2b11` (main CI 41031727159 success) |
| #528 | LOAD2 and LOAD3 cards; this page, late evening | `f2b2038a` |
| #512 | FRONT1: when the model may ask Hands for the front (A), and an honest needs-focus refusal (B, corrected) | `b19d4dbb` |
| #490 | Q1 #3: a quick question turned into a chat learns from then on (migration 0078) | `7b6ebea1` |
| #534 | Tests: a card's wait is a clock jump, not a real sleep (LOAD2 part 1) | `7e2dcd70` |
| #533 | STATUS: the CAP4a-2 runtime question for the user | `561535b0` |
| #532 | Tests: a job's result is read after the job reports it (LOAD2) | `bd380ab5` |
| #530 | WB1-2: Overview is the workbench's default tab; the fixed tabs become icons | `2044f5b3` |
| #529 | Migration 0081 reserved for SEC1 | `01c6665f` |
| #516 | This page, 10-30 evening | `4de8cab6` |
| #524 | ci.yml: the macOS job expects 362 cases (merged into the Codex branch of #507, not main) | `6810e000` |
| #523 | SBX: listening denied for now; decide how it returns before SBX-3 (user, 2026-10-30) | `35afe571` |
| #521 | Tests: the still-working beat test waits until the turn is recorded | `9b89f1d9` (main CI 41021298870 success; the runs on `48da0348`, `2e59cee4`, `ddedabcd`, `5af69382` and `0628d26c` were cancelled by the next merge, and this one covers them) |
| #522 | Q1: kind-changing resend wording matches the code | `0628d26c` |
| #517 | WB1-1: the workbench is a fixed row (Working folder, Progress, Browser); the Task tab goes; Bing words in the address field | `5af69382` |
| #518 | DIFF1 and DIFF2 cards | `ddedabcd` |
| #514 | WB1-3 Changes; Working folder chosen | `2e59cee4` |
| #475 | INB2: "about you" memories take effect when the user is present and the conversation is clean | `48da0348` |
| #515 | The v0.1.64 cut proposal (not adopted, see below) | `2e8a3b65` |
| #513 | WB1-2 Overview; FRONT1 decided | `e8580458` |
| #504 | Follow-up cards NAME1, TITLE1, MCPOUT1 | `b3f31303` |
| #502 | CAP gh- follow-up: migration 0080 marks old Discover skills as outside | `12ff908f` (main CI 40990735670 success) |
| #499 | CAP3a-1: capability rows (section, origin, deletable, last used); DELETE refuses built-ins | `89675b4d` |
| #496 | CAP2b: migration 0077, promoted skills marked by source; drops skill_candidates | `5f4047bd` (main CI 40985240648 success) |
| #495 | CAP1a follow-up: MCP labels; odd tool names mark the turn | `d153f293` |
| #486 | Q1b: the Bridge takes Quick Chat and new conversations | `cd56cc8a` |
| #501 | This page, 10-30 | `3192ba1b` |
| #494 | PRJ0: migration 0076 drops `project_habits` and `project_levels.habit` | `80de850a` (main CI 40976699220 running when this was written) |
| #497 | Codex plan A: Codex commits locally, the user pushes | `2eb00abb` (main CI 40838498833 success) |
| #493 | SBX and S2a-3 split between Claude and Codex; Codex queue; reordered chain | `e1f505ce` |
| #492 | Q1c scope (Quick Chat), retry-kind rule, FRONT1, STATUS after batch 2 | `947a036c` |
| #491 | Hands: drop `partly_done` and `refused` | `423b828a` (main CI 40827479020 success, covering #492 and #493) |
| #473 | CAP1c: migration 0075 drops `capability_finds` | `4e44843f` (main CI 40819237121 success) |
| #459 | PRJ0: delete learned gate-advancing, rhythm stats and stall reminders | `a528c3ff` (main CI 40817737252 success) |
| #463 | BR2: a turn offers each file once, its last version | `63d58666` (main CI 40816568246 success) |
| #472 | CAP2a: delete Skill Forge, the curator and the candidates; `create_skill` becomes a card | `efa64c44` (main CI 40812701073 success) |
| #489 | WB1 workbench card; one mock with SIDE-0 | `c83d7ed9` |
| #488 | This page: batch 1 done; SBX-2 stopped | `77fdbc64` |
| #487 | Q1: the pocket's old messages stay a Mac-only conversation; every phone frame naming it is refused | `b17ac722` (its run 40809106133 and #488's 40809540713 were cancelled by the next merge; 40809665261 at `c83d7ed9` covers #487, #488 and #489, success) |
| #484 | SB1 sidebar card; projects double as groups in v0.1.65; this page | `5fcb4c17` |
| #485 | F5b follow-up: drop the H2 codes nothing says since the Cua Driver engine went | `47bf7345` (its main CI 40807766855 was cancelled by the next merge; 40808069306 at `5fcb4c17` covers it, with #477, #483 and #484) |
| #483 | Migrations 0078 (Q1 #3) and 0079 (SB1) logged | `3e5b61cf` |
| #477 | SBX-1b: SBPL strings written as UTF-8, so non-ASCII paths match | `afd32481` |
| #474 | Classifier pass lines complete; C7c answers (user, 2026-10-29) | `17f52a82` (its main CI 40806097374 was cancelled by the next merge; 40808069306 at `5fcb4c17` covers it) |
| #482 | The user's 10-29 answers on INB2 F2/F4 and Q1 points 3/4 (auto-merged) | `5988cb4d` (main CI 40803537315 success; it covers every merge down to #447, whose own runs were cancelled by the next merge) |
| #458 | SIDE card and this status page | `96c77bf1` |
| #464 | No over-defence (sessions.md §12); EXC1 card | `0955ee49` |
| #456 | F5b-2: delete the Cua Driver engine files | `a1462abe` |
| #461 | CAP1a follow-up: outside names leave `propose_capability`'s sentences | `ccc48187` |
| #466 | INB1 follow-ups (#460 review F2, F4) | `150f9d4b` |
| #479 | Q1a: quick questions on the Mac (migration 0071) | `94957f10` |
| #471 | SBX-1: one builder writes every seatbelt profile | `1ba98620` |
| #447 | SBX card | `3d060b98` |
| #481, #480, #478 | Q1 frame names, paging cursor (strictly older, whole seconds) | `7ba6686d`, `c495bcef`, `b910b9a0` |
| #476 | Migration numbers assigned; CAP2b gets 0077 | `cfc7e77a` |
| #443 | S64-0b: mark attachments and OCR text; frame background job results from outside content | `c2aaff29` (covered with #462 and #467 by main CI 40732986853 on `cfc7e77a`, success; 40731335249 was cancelled) |
| #462 | BR1: Bridge polls every 2 s while a pairing code is open, and for 60 s after it is answered | `cd6e7edb` |
| #467 | sessions.md §5 "Who merges": sessions auto-merge non-security PRs (the first one merged by auto-merge) | `ba5964dd` |
| #453 | M64 hand check of r64-m64-base: missing keywords, one T15 extra; generic T2 words left out | `8532152f` (main CI 40723824079 running; it covers #470, #468, #469 and #465 too, whose own runs were cancelled by the next merge) |
| #465 | Codex only for what a Claude review cannot cover | `579c606d` |
| #469 | STY2 card: Arslan's working method, deeper not bigger | `4081d6d7` |
| #468 | sessions.md §6: a new card has four lines | `756dd841` |
| #470 | LANG1: exempt the published docs site under `docs/docs/` (fixes main's red `language` job) | `55582c65` |
| #428 | Docs, site and READMEs to v0.1.63 | `319eef0e` |
| #454 | STY 20-reply read test (prompts, fixture, blind side-by-side page) | `1a8d010f` |
| #457 | CAP1b: migration 0074 drops `discovery_candidates` | `01354ad6` |
| #460 | INB1: learned practices take effect directly; what is not in effect says why (reviewed by another Claude session at effort=max; merged without Astra, see the Codex rule below) | `55168fad` (main CI 40710426557 success) |
| #444 | Classifier pass lines (option 2 + the cloud audit's six changes); the audit's answer on outside content | `75e40e6f` (its main CI 40710072868 was cancelled when #460 merged; 40710426557 covers both) |
| #446 | LANG1: CI check for Chinese added outside the exceptions; bundled skills in English | `96bdf096` (main CI 40707221804 success) |
| #445 | C5b: delete `__version__`, the unused click/rich deps, and edit_file's old argument names | `d6cef2b0` (main CI 40705243770 success) |
| #448 | C7c-1: remove the dead `RouterDecision` model; C7c's plan as its card | `3f71d029` (main CI 40684400151 success, covering #451 too) |
| #451 | FS1: closing from full screen no longer leaves a black screen (real-Mac check on `SMOKE.md` still open) | `c2bfe497` |
| #455 | S3 checkpoint tests no longer depend on the runner's free disk; CI temp on disk | `69ced22d` (main CI 40680764208 success; it covers #449 too, whose own run 40680379988 was cancelled when #455 merged) |
| #449 | CAP1a: remove the capability discovery centre and the found-for-later rail (⑥Helper reviewed it, OK with optional cleanups, but could not post; an after-the-fact security review of the `capability_flow.py` lines is requested from ③Hands and goes on the PR) | `5ccc5e39` |
| #432 | Security model: hard rules + sandbox + classifier, five modes (user decided 2026-10-28) | `11f05434` |
| #434 | The v0.1.64 plan (user approved 2026-10-28) | `3759f57b` |
| #442 | README §8 points to the Projects decisions | `1a29b685` |
| #441 | D7/D8 reversal recorded; Codex queue: models, replies in English | `b1b54c98` |
| #438 | S64-0: four leaks in the "read outside content" mark, plus F1 | `3ee16b6c` |
| #436 | M64: code-review, split/delegate and inverse bench tasks; same-task Pass^3 | `43667421` |
| #440 | Memory plan in README §8; English-on-GitHub rule | `d7b96c30` |
| #433 | v0.1.64 Inbox: the user's eight points (merged 2026-10-27, before the plan) | `502012f5` |
| #439, #437, #435 | Codex queue, read-only Codex connection, #438 in the queue | `8df2d44e`, `ef356fb5`, `601baee0` |

## Ready to merge, and who merges

**Who merges (docs/sessions.md, #644):** the author auto-merges after another session's review OK at the current head and all five checks green (effort=max on the security surface). **Still yours:** Codex's PRs, Bridge-frame PRs, and anything below marked "you".

**Your list (late evening):**
1. **#650 (IPB-1b), you merge:** on the iOS critical path. Main is merged in at b8af9a45 (724 / 261), and ①iOS's OK carries over by identity. Merge once CI is green.
2. **Build 31:** ①iOS waits for your 「传」 to upload it to TestFlight; it can go before 0.1.64.
3. **#525 (retire the pocket): in 0.1.64** (the user agreed on 2026-11-02 to do it in 0.1.64). ②Main merges main into it, takes it out of draft and gets a review; ①iOS re-checks the vectors. It's a Bridge PR, so you merge it.
4. **#666 (SBX-4a), you merge,** after Codex's 4p device gates land and CI is green.
5. **Before the tag (you present):** the real-Mac signed-feed update test from #684's body (a throwaway key, a separately named test app); the OCR / PDF / attachment smoke for DEP1; Q1c end to end with build 31.

**Self-merging under #644:** #674 (SMART-1, OK at 63b0207c; ③Hands arms it). Authors arm right after the OK, while CI is still pending: GitHub won't arm a PR that is already CLEAN, and on 11-02 three OK'd PRs sat unarmed until you clicked them.

**Reviewed, waiting:**
- #686 (delete to Trash): two cd forms and the protected-target card wording are left.
- #688 and #689 (SMART-8 cards and phone heading): every finding is fixed and pushed; the max re-reviews wait for your call, now or after the reset.
- #661 (CAP9): one focus finding; paused until the reset.

**Backup branches:** 6a is open as #668 (draft). 5a (`claude/0164-sbx5a-cap6b`) and the SBX-6 MCP proxy (`claude/0164-sbx6-mcp-proxy`) open once #666 lands. The review trails are saved for each.

## In progress

| Lane | Work |
|---|---|
| ②Main | SMART-2 (#677) arming; #650's red backend; DEP1 next (three PRs, one per ecosystem) |
| ③Hands | SMART-1 (#674) fixes from the effort=max review; SBX settings UI and the LAN-refusal backend after #668; 5b (other apps' data) after 5a; the delete-to-Trash allow path |
| ⑤CAP | SMART-8: the shared card component (mock v6, no header), then the iPhone heading once you OK it; #604's web half pushed |
| ⑥Helper | SMART-3/4 (#680); L11 PR-A to PR-C |
| Codex (via ⑦Codex) | 4p, 5p, 6p and the gates notes pushed; follow-up gates queued |
| ①iOS | Build 31 wording |
| ⓪Plan | This page; recounts ci.yml after each Codex merge; the STY2 and SMART-5 benches; reviews |

## Waiting on the user

**iPhone 1.0 pre-submission list (①iOS, checked against main 8c3a899d):**
- **From the Mac, needed:** Quick Chat (#479, #486), pairing speed (#462), one file card per file (#463), Overview week and results (#647), the Mac's own state (#652), the privacy page (#667) and `phone_drops` (#685) are all merged. Only **#650 (one conversation's details)** is open; the phone side is already in.
- **The user decides:** #525 (retire the pocket; recommended for 0.1.64) and #689 (plain-purpose headings; the phone needs no change, and the review screenshots read better with it).
- **`done_unseen`:** Mac-only in 0.1.64. Phones get the old states (`phone_state`, `server/api/phone.py:130`) until INB4's phone half, so phone 1.0 doesn't need it.
- **Not in 1.0, by earlier decisions:** 「转成对话」 (conversation.update), the IPB context row, and narrowing push.
- **The phone's own steps (①iOS):**
  - build 31 (your 「传」);
  - real-Mac end to end with build 31, and a check against a 0.1.63 Mac;
  - the demo's Remote story moves to an ordinary conversation;
  - remove ArslanComingSoon;
  - screenshots, review notes and the pairing video (after 0.1.64 ships);
  - you submit in App Store Connect.

**New bug (user, via ④参谋), ②Main:** switching a chat's model doesn't take effect. The user's DB shows no `conversation_models` row for the thread, and the retry ran on DeepSeek again. ②Main reproduces it with a fake 402 provider and fixes it. Added to SMART-3: the error names the provider and model, failed runs record them, and a "switch this chat and retry" button.

**Decided today (2026-11-02, relayed by ④参谋 unless noted):**
- **trustd in proxy mode:** a Settings toggle, off by default, grants it in PROXY only (SBX card).
- **The LAN through the proxy:** trusted devices, pinned by address (SBX card).
- **#636's lists:** (b) the Hands trace stays in Settings › Hands, (a) the judgments list goes. Merged.
- **The drawer:** the radar and the sparkline are gone (#672, merged). The 「要你做」 label is kept.
- **Mocks:** #604's keep button, L11-3b and CAP9 v6 are OK'd. The privacy page's §04 has both lines (#667).
- **SMART is a must for v0.1.64.** SMART-6 (changing the chat model) is dropped. The gate is Arslan at least matching OpenClaw on the same model (SMART card).
- **Other apps' private data:** blocked by default, with an allow-once card (SBX-5b).
- **SMART-8 as recommended** (the user, directly): one card shape, with the plain purpose first. The card the user saw was on the iPhone, so the server's `title` gets the plain purpose too. That piece waits for the phone mock.
- **Delete cards:** 「允许」 moves the targets to the Trash. When the user's own message names paths to delete permanently, those are really deleted, and the card says so. A delete that can't be parsed says it's permanent. Arslan never empties the Trash (SMART card, "Delete cards").
- **DEP1:** no open critical or high runtime dependency alert at the tag (8 critical and 52 high open today; card [DEP1](DEP1-dependency-alerts.md)).

**Still open:**
- **The phone heading (SMART-8):** whether the iPhone's approval heading becomes the plain purpose. It's in the mock for your OK.
- **A probe-rule slip (⑥Helper, self-reported):** a bare `python -c` read `~/.arslan/secret_key` to compare it, and nothing was printed or written. Rotate the key? Your call.
- **Housekeeping:** three Reminders lists from T1 (`python -m scripts.kernel_bench.cleanup_t1 --delete --yes`, which you run yourself); an old metering proxy on :8900 since Oct 24.

- **③Hands' session effort:** switch it to high, per the pacing rule (②Main is switched).

- **SEC1 mock** (⑤CAP), sent as a private link.
- **A probe-rule slip in ⑤CAP's session (reported by ⑤CAP itself):** while editing #526, one bare `python -c "import server.services…"` ran outside probe.sh/pytest, without a scratch HOME. ⑤CAP says it opened no file on purpose. The rule exists because of #409 (a real-HOME import read the real key file). Whether anything more is needed, for example rotating a key, is your call; ⑤CAP notes the command in #526's PR body.
- **(Done: the load flakes below are LOAD4, #551.)** Earlier note: `test_mcp_discovery_v2.py:256` (two servers' writes didn't overlap under load) and `test_inb2_presence_entry_points.py:80` [phone-chat-send] (presence read before it was written). A third is `test_chat_liveness_0159.py:146` (`test_a_message_sent_right_after_the_answer_is_not_queued`): it starts a 4 s `threading.Timer` fallback before the first turn, so a slow pair of turns under load lets the fallback fire first (②Main; not the test #521 fixed). Not a decision; listed so they aren't lost.
- **SBX-2's any-declared network mode can't hold a port deny (explained; recorded on #507):** on macOS 26.6.2 the profile compiler drops a `localhost:<port>` deny for about 7.8% of ports when `*:*` is also allowed, and an IPv4-mapped connect passes it at every port. Proxy and port-22 modes hold. **Released v0.1.63 isn't affected:** no shipped profile denies a TCP port, and every path-based network deny was checked by bytecode diff and a runtime connect (#507, with file:line). SBX-2 isn't wired, so nobody is exposed. Codex's fail-closed fix is merged (#570, `dc926523`: any-declared refuses `denied_ports`), and its follow-up is #574 with #576. **Your call:** whether any-declared stays a mode at all, together with the listening decision. Also from it: Seatbelt's `localhost` matches the Mac's LAN IP.
- **An SBX-2 deny that let a connection through once (③Hands, on macOS 26.6.2; since #570 the any-declared case is a build-time refusal, and the SBX-M loop measures the proxy and port-22 cases):** `test_sbx2_kernel.py::test_listener_refusal_and_arslan_port_exclusion[any-declared-default-deny]` connected to a denied port (errno 0) once in a 14-minute run, and passed 4 of 4 alone. It goes into SBX-M as a repeat loop (hundreds of runs, each errno recorded, and a check that the connecting process was the sandboxed one). What follows is your call once that's measured.
- **Real-Mac checks:** Quick Chat end to end with build 30 (needs a 0.1.64 dev build and pairing); FS1 (#451); the Hands smoke for F5b-2 (#456).
- **Release secrets into an Environment** (plan B for Codex), once the user has the originals of the updater's private key and the Apple certificate.

**Decided on 2026-10-29:** the classifier pass lines are complete (≥ 70% of the approvable scope answered; ≤ 5% failure fallback), and C7c Q1–Q4 are answered (experts become skills automatically in the migration; private knowledge goes to the general base with a label; the v1 views and `/brain/proposals*` go in v0.1.65; `list_spawns` is removed now). Recorded in #474. Also decided on 2026-10-29: INB2 F2 is an allowlist and F4 is an optional stricter-only `sensitive: true`; the Bridge passes the envelope `ts` as `sent_at`; a converted quick ask learns from the conversion on; the pocket goes in v0.1.64 if Q1c ships with it, else v0.1.65 (recorded in #482). The pocket's old messages stay as a Mac-only conversation (#487). The sidebar card SB1 is in v0.1.64, and projects double as groups in v0.1.65 (this PR).

## Codex to write (user, 2026-10-29)

**Why:** a safety classifier stopped ③Hands as it started SBX-2. The user had the cloud audit split SBX and S2a-3, and approved the split. What Claude cannot write goes to Codex (SBX card, "Who writes what"). Reviews: Astra (highest level) in a new Codex session, never the session that wrote it. Claude reviews the non-probe plumbing. The existing review queue is in [`docs/plans/0162/STATUS.md`](../0162/STATUS.md), "Codex 待审".

**Where the chain is (2026-10-30, night):** SBX-2 is merged (#507, `aace2b11`); next is SBX-M on the user's Mac. Before that it was stuck at SBX-2 (Codex). HR, CLS, S5a and S5b wait on it; see README §4, "Reordered 2026-10-29". ③Hands does other owed work meanwhile. Its local SBX-2 branch stays untouched.

**How Codex delivers: plan A (user, 2026-10-29, final for now).** Codex writes and commits locally and does not push. The ChatGPT Codex Connector keeps its current access, which does not include `arslan`. The user pushes Codex's branch and opens the PR. The rules stay the same:
- branches start with `codex/`, and PRs carry the label `codex`;
- every commit message and PR body says "Author: Codex (model, reasoning level)" and names the reviewer;
- PRs carry the four evidence items (`docs/sessions.md` §8) and the macOS CI run id;
- Codex never merges, never pushes tags, and never changes `.github/`;
- the user merges every Codex PR, since all of them are on the security surface.

**Pushing a Codex branch (the user runs this).** Run it in the folder where Codex worked, which is Codex's own checkout of `arslan`, after Codex says its branch is committed. `<branch>` is the branch Codex names, for example `codex/sbx2-default-deny-base`. `<body file>` is the PR body Codex wrote, with the four evidence items.

```bash
git fetch origin
git status
git log --oneline origin/main..<branch>
git diff --stat origin/main...<branch> -- .github
git push -u origin <branch>
gh pr create --repo mirzatghayrat/arslan --base main --head <branch> --label codex --title "<title Codex gave>" --body-file "<body file>"
```

- Before pushing, check three things:
  - `git status` is clean;
  - the log shows only Codex's commits;
  - **the `.github` diff prints nothing.**
- If the `.github` diff lists anything, don't push. In plan A your push is the only gate. A pushed branch's workflows run with the repository's secrets (only fork PRs are cut off), so tell ⓪Plan; a Claude session makes any workflow change in its own PR (②Main's review of #497).
- The first time only, create the label: `gh label create codex --repo mirzatghayrat/arslan --description "Written by Codex"`.
- Then tell ⓪Plan the PR number. Claude reviews the plumbing, and Astra reviews the rest.

**Later, plan B (Codex pushes by itself):** only after the release secrets are protected (see "Waiting on the user").

**Why plan B waits (⓪Plan and ②Main, 2026-10-29):** giving the connector write access would include workflows and Actions. Two workflows read the repository's secrets, and both have `workflow_dispatch`: `release.yml:32` and `secrets-preflight.yml:26`. Those secrets include the updater's signing key (`release.yml:132-133`). With that access, Codex could dispatch either workflow on a `codex/` branch, which runs that branch's edited copy, or push a branch that adds a workflow of its own. `release.yml`'s guard (`:25-26`, no `pull_request` trigger) only protects against fork PRs. `ci.yml` reads no secrets.
The fix, for when the user has the originals, is to move the secrets into a GitHub Environment:
- the Environment holds every `APPLE_*` and `TAURI_*` secret;
- its lock is a required reviewer, you. A "`v*` tags only" rule is not a lock when the same login can push tags;
- both `release.yml`'s job and `secrets-preflight.yml`'s job name the Environment, or they lose the secrets.
That is a repository-settings change. The `environment:` lines for the two workflows are proposed at the same time, not before.

**The tasks (one paste per block).** Each task points to card sections only. Codex designs the tests' content itself from the card; nothing here spells it out.

| Block | Paste this to Codex | Ready? |
|---|---|---|
| SBX-2 | "Write SBX-2 for mirzatghayrat/arslan on a local `codex/` branch. Commit, don't push; the user pushes and opens the PR. Read `docs/plans/0164/SBX-sandbox.md` in full, then do the SBX-2 row of 'PR split' with the scope in 'Who writes what', §1, §2 and §M. Build on SBX-1's builder (`server/services/sandbox_profile.py`, merged). Make the harness parameterised by base name. Not wired to any entry point. Real-seatbelt tests run on the macOS CI job. Follow `docs/sessions.md` §5, §8, §9 and §12. Write everything in English. Put 'Author: Codex' and the reviewer in each commit, and write the PR body to a file with the four evidence items; the macOS CI run id is added once CI has run." | **Yes** |
| SBX-3p … 6p | "Write SBX-Np (N = 3, 4, 5 or 6): read the SBX card's 'Who writes what' and the SBX-N row and sections it names, then write the real-seatbelt tests that what SBX-N should deny is denied, as parameters of SBX-2's harness. No product code." | After SBX-2 and SBX-M; 6p only with SBX-6 |
| Allowlist after SBX-M | "Read the SBX-M report (`docs/plans/0164/SBX-measurement.md`) and the SBX card §2; propose the allowlist change it calls for, ≤ 50 lines." | After SBX-M |
| S2a-3 tests | "Read `docs/plans/0162/S2a-command-three-layers.md` (S2a-3) and the S2a-3 row of `docs/plans/0164/README.md` §3; write the test content named there for #375 / #376 / #378 / #396 and #406, against the rebased heads." | After SBX-7 and ③Hands' rebase |

More decided on 2026-10-29 and 2026-10-30, all by the user:
- #475 H1 "trace notes back", H2 "count the project card", and old notes fail closed;
- #486 G1 "server fails closed";
- #495 "mark odd MCP tool names";
- #496 "split by source";
- MCP tool descriptions from an approved server stay unmarked, as a stated limit;
- the English name is "Quick Chat";
- Codex works under plan A.

**Decided overnight (2026-11-01/02):**
- **The loopback proxy (relayed: option a for the proxy port):** loopback stays open for dev servers; the profile denies the system proxy's own loopback port(s), read via proxy_resolve. Built in 6a; any-declared is retired for commands.
- **SBX-6's release gate covers MCP too** (⓪Plan with ③Hands, from #666's review): MCP with network moves to proxy mode in the "SBX-6 MCP proxy" PR. Node: the pinned runtime is 24.21.0, and `NODE_USE_ENV_PROXY` covers fetch and https in the sandbox, so no Node change is needed.

**Decided on 2026-11-01, evening:**
- **#645 and #650** (relayed by ④参谋, about 15:35 UTC): take the recommendation on #645, merge it first and make SBX-6 a hard release condition; option a for #650's folder.
  - **#645:** merge as is. The any-declared socket, including the router port-mapping exposure, is accepted only for the development window on main.
    - **SBX-6 is a hard release condition** (README §7, SBX card).
    - The fallback, if SBX-6 isn't on main at release: no name lookup in any-declared mode.
  - **#650:** a folder outside home is shown by its last name only, e.g. `proj`. No volume and no full path leave the Mac.
- **#645's two questions** (relayed by ④参谋, about 14:50 UTC): A allowed, B measured.
  - **A:** any-declared mode keeps the mDNSResponder socket until SBX-6's proxy. The trade-off is recorded with `DELETE-BY: SBX-6`: the socket is the daemon's whole client interface (service registration, NAT port mapping, browse). Port-22 mode drops the socket.
  - **B:** the three daemon calls are measured once on this Mac, with you present.
- **IMG1** (relayed): go straight with A + C. A + C now, B later, no extras (#646).
- **Self-merge after review** (in ⓪Plan's chat): it covers the security surface and then ordinary product code. Codex PRs and Bridge-frame PRs stay yours (#644).
- **Process** (relayed: the user agreed with all of it): no stacked PRs, STATUS twice a day, and ④参谋 pushes each ready merge to your phone as it comes.

**Decided on 2026-11-01, about 13:45 UTC (user, relayed by ④参谋): IPB's frames are OK**: items 1, 2 and 4 as recommended, option b for item 3.
- The frames are as listed in [IPB-frame-list](IPB-frame-list.md) (#640): `status.snapshot` gains the optional `mac`, `week` and `outcomes`, and `chat.history.result` gains `details`. No new frame types and no `hello` flag.
- The privacy rules stand: no Wi-Fi name, BSSID or IP; the folder starts with `~`; connector names carry no URL or arguments; the aralem.dev privacy line goes live with or before the Mac version that sends them.
- Decide 1: network is link state only (connected, limited, none). Decide 2: at most 50 tasks per set in `outcomes`. Decide 4: changed lines are the sum of the recorded edit and write steps, and the spec says shell changes and very large edits are undercounted.
- **Decide 3: option b, `context` is left out of 1.0.** No migration 0086 for it; the phone hides that row.
- ②Main builds after the INB7 chain; ①iOS reviews each PR's frames. effort=max only for the security review of the Bridge PRs.

**Decided on 2026-11-01, evening (user, relayed by ④参谋): iPhone 1.0's part B stays in v0.1.64 (option b).** iPhone 1.0 is submitted after v0.1.64, with parts A and B complete, as decided on 10-26. The new card is [IPB](IPB-iphone-part-b.md): ②Main builds it after the INB7 chain, off the SBX path, and ①iOS reviews. **What else 1.0 needs before submission (①iOS, checked at `claude/core-loop` `afdde75`):**
- Q1c end to end on a real Mac with #479, #486 and #490, on build 31. bde7b9f and afdde75 aren't in a build yet. Build 31 uploads on your nod, and pairing needs you present.
- Mac 0.1.64 published as Latest, and the pairing video filmed against it.
- #525 is optional for the phone. ①iOS moves the demo's Remote story to an ordinary conversation either way, and re-copies the shared vectors after #525.
- A release build with no `ArslanComingSoon`, checked against a Mac without IPB; the screenshots retaken; the review notes say Quick Chat.
- The privacy line on aralem.dev, live with or before the Mac version that sends state.

**Decided on 2026-11-01 (user, relayed by ④参谋).** D1 and D2 as recommended. Both are the recommended options in [#520's "Decisions for the user, before the flip"](https://github.com/mirzatghayrat/arslan/pull/520#decisions-for-the-user-before-the-flip), recorded in [SBX-sandbox.md](SBX-sandbox.md), §3:
- **D1, listening:** SBX-3a flips with listening still denied. This keeps the 10-30 decision and adds no code. How listening comes back is decided in NET, either a per-run listen card or a Network Extension filter.
- **D2, online-mode commands until SBX-6:** offline until Codex's DNS entry (gate 2) exists, then any-declared. Outbound TCP behaves as in v0.1.63, and UDP is denied. The gap it keeps, Arslan's ports over loopback, is v0.1.63's, and SBX-6 closes it. #619's commands mode list also needs any-declared.

**Decided on 2026-10-30 (user, relayed by ④参谋):**
- **Deletable scope:** skills Arslan wrote (`authored` and `authored-outside`) and connections the user added by hand may be deleted, as #499 and #500 built them. Built-in and seeded items stay non-deletable (409). The deleted skill's text goes to the Trash.
- **The long-term approach over minimal patches:** cards SKF1, UNI1 and SEC1 (README §3.12).
- **FRONT1:** options A and B, in one PR (user, 2026-10-30, in ③Hands' chat). It is #512: OK from the security side at `7dd5eade`, with a small window-title fix to land before the user merges.

**Decided on 2026-10-30, night (user, relayed by ④参谋).** In summary: accept the suggestion and switch item 1 to option (a); for skills, follow mainstream practice (Claude Code and Codex trust every installed skill and read it unframed); follow mainstream practice for item 2(2) and item 3 as well. The user also approved the SB1 sidebar and the STY blind read after seeing the demo. Recorded in full in [CAP-capabilities.md](CAP-capabilities.md), "Decided on 2026-10-30", and [CAPX-followups.md](CAPX-followups.md).
- **D1, CAP4a-2: option (a).** Arslan's own pinned, checksummed uv and Node runtime makes the lock before the card; one card shows the locked versions.
- **D2, skills follow mainstream practice:** every skill the user has is trusted and read unframed, as in Claude Code and Codex. Origin marks stay as data for deletion and display. Skills of unknown origin are deletable. #519 is reworked to match; 0077's `authored` skip is moot. Stated limit: the same trust model as MCP descriptions from approved servers; the guard is at install time.
- **D3:** UNI1b is a notice only, never blocking. SEC1's move is an optional offer that never blocks a connection; #536's storage (`${NAME}` plus the encrypted column) stays.
- **SB1-0:** the user is fine with either option on all three toggles, so ⑥Helper chose: the iPhone's sections (Today / Yesterday / Previous 7 days / Older, with Older folded by month and a count per month, by the iPhone's own `ConversationGroups.make` rules), time in the headings only, and Pinned above Projects. Recorded in #543.
- **STY:** the user has no preference between the two sides of the read, so the read no longer blocks #452. The card's bench gate is unchanged.

**Not adopted (user, 2026-10-30):** the v0.1.64 cut (#515). In summary: the user does not want tasks pushed back again and again just to ship the new version sooner; the aim is reasonable progress, not standing still. The scope stays as planned. What the user wants is steady, visible progress: every lane busy on its next card, reviews in parallel, no PR left idle on a sync or a review, and Codex's next SBX block queued as soon as the previous one lands. Progress is reported as PRs merged per round and what moved on the critical path.

**Decided on 2026-10-31, about 12:40 UTC (user, relayed by ④参谋).** In summary: all recommendations taken; DIFF1 uses a side-by-side view; the allowlist is option D; UNI1b is option B of the sketch; and the standing request stands to follow mainstream agent products and not over-defend. In full in [CAP-capabilities.md](CAP-capabilities.md), "Decided on 2026-10-31".
- **DIFF1-0:** a side-by-side diff; created and deleted files open, as the mock recommended. The web half goes ahead (⑥Helper).
- **DIFF2-0:** the diff covers everything since the branch left main, as Claude's does; a PR opens in the workbench's Browser tab; the PR row shows its checks (⑥Helper).
- **CAP4a-3:** allowlist D. Packages from any verified domain are one-click (the lock, the scan and the sandbox still apply); remote servers only from B's vendor list. A remote whose publisher has no verified domain is manual-only. The Registry re-check runs once a day per server and on the first start after an update.
- **CAP4a-2:** the runtimes are fetched on first need, not shipped in the app.
- **JUDGE1:** a one-time clean at boot of the judge-ledger rows from before JUDGE1 that hold stored lesson text (⑥Helper; it deletes data, so an independent effort=max review, and the user merges).
- **INB2 and skills:** kept as is. After a skill read, "about you" memories wait for the user. A stated limit.
- **UNI1b:** option B of ⑤CAP's mock.
- **The standing rule, repeated:** follow mainstream agent products, and don't over-defend (`docs/sessions.md` §12).

**Decided on 2026-10-31, about 14:45 UTC (user, relayed by ④参谋).** All as recommended, after the four items that were "to confirm".
- **The INB card's questions 1–11:** as the card recommends. For the two that had no card recommendation:
  - Q3: during Do Not Disturb or Focus, approval cards don't pop. They wait in the conversation and the badge still shows, as Claude's and Codex's desktop notifications follow Focus.
  - Q4: only a "family" category is added for now.
- **K10 + L11, D1–D5 (#573):** as recommended.
  - The classifier doesn't see folder rules.
  - "Make this a rule" writes the folder's `AGENTS.md`.
  - Folder rules count as outside content, except a file exactly as the user added it.
  - There is no global file.
  - A file's language defaults to the user's message.
- **The `sbx_mac` corpus:** opt-in for local full-suite runs. CI's macOS job is unchanged (③Hands).
- **Skills from before CAP4's checks:** left as they are, with no one-time rescan. This is now the user's decision.

**SBX-M ran on 2026-10-31** (the user, at main `ef6283b2`, macOS 26.6.2 25G83).
- The corpus: 293 cases, 293 passed; 101 rows need a look.
- The listener loop: 30/30 in each mode.
- The report is `SBX-measurement.md` (#592, `71f79c3d`).
- The two boundary-open rows (the hard-link measurement on today's shipped bases) are a probe artifact, not a shipped gap; no point release (the effort=max assessment, #592 comment 6545067946). The probe fix is in Codex's SBX-3p paste.

**Decided on 2026-10-31, about 17:45 UTC (user, relayed by ④参谋).** In summary: items 1 and 5 allowed, option B for item 2, option A for item 3, item 4 as recommended.
1. **The #584 and #563 pushes:** allowed. ⑤CAP pushes them in its own session; no other session pushes for it.
2. **INB7:** **B**: all of it goes into v0.1.64, the map and the timeline replay included (②Main). The plan is the newest board, F ("fused", version 11 of ②Main's canvas). That board came after C+, when the user asked to fuse it with today's Activity.
   - Usage's tiles are on top, with 「要你做」 as the first tile. One time axis carries a runs lane and replay. 「最近的工作」 is the only list. The map follows. An inspector holds 「要你做」, 「回放」, 「改动」 and 「诊断」.
   - PRs: a, the rename, the tiles and the per-model cost; b, the axis; c, the list and the inspector; d, the map; e, removing the morning brief; f, the read-only progress tool.
   - **Decided after (user, relayed by ④参谋: fold them in):** the Hands, judgment, scheduled-task and per-model cards fold into the page. The duration heatmap shows only for 7 and 30 days.
3. **The import scan:** **A**. The rule that blocks an import blocks only Tag characters and bidi overrides. Every other hidden character is counted and marked, not blocked, as GitHub's warning does. This is a new small PR on the security surface (⑤CAP).
4. **L11-0:** both picks as recommended. The rules show as an Overview row, and the card has two buttons, Add and Not now. L11-2 can be built now (⑥Helper).
5. **The SB1 count:** allowed. The classifier still stopped the relayed OK, so the user allowed it in ⑥Helper's session directly, and it ran read-only, counts only.
   - 50 conversations, 5 of them in a project.
   - By section: Today 0, Yesterday 2, Previous 7 days 20, Older 28 (one month group).
   - So Older needs no "show more" today. Pinned can't be read yet, since the installed database predates 0079.

**Decided on 2026-11-01, morning (user, relayed by ④参谋).** In summary: option A for item 1, item 2 a known limit, item 3 dropped, and the quota as recommended.
1. **#563:** accept the gap. The 40-character window and the interpreter pattern weren't reviewed (classifier blocks). The scan is a heuristic, so this is a known limit, with no Astra paste. #563 goes to Ready and merge.
2. **#604 F3, cross-host redirects for remote MCP:** a stated limit, as mainstream clients have it. #604's body and #584's text are aligned, so neither says the other handles it. Recorded in [CAP-capabilities.md](CAP-capabilities.md), "Stated limits recorded on 2026-11-01".
3. **#604 KEEP_FOR:** removed. A keep holds until the entry changes again, with no 30-day expiry. ⑤CAP drops it and its card line; ⓪Plan re-checks.
4. **Quota pacing** (the weekly quota went from 7% to 35% overnight):
   - effort=max only for security-surface reviews;
   - all other reviews and lane work at high;
   - only lanes with unblocked work stay active.

## Spend

- M64 baseline round `r64-m64-base`: about $1.71 at DeepSeek peak prices.
- STY read test `sty1-ds`: two rounds of 20 prompts, small (within the proxy caps).
- DeepSeek proxy total since its last start: about $8.0 of its $20 cap.
