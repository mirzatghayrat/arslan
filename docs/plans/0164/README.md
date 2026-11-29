# v0.1.64 计划（草稿）：任务卡清单、顺序与分道

> **⓪Plan 2026-10-29 夜间起草；用户 10-28 早上读完早报后定了 §2 的大部分（经 ④参谋转），本页已按那些决定改好。** 范围、顺序、门槛归用户定；这一版改的是总计划的范围，所以这份 PR 由用户点合并，⓪Plan 不按 U9 自己合。合并前只开用户说 start-now 的两张：S64-0（③Hands 写）和 M64（⓪Plan）。

- **这一版是什么：** 领先路线里的「执行领先」那一版（`docs/plans/2026-10-17-0162-lead-roadmap.md` §0.1、§0.6），加上 v0.1.63 冻结时顺延的卡，再加上 10-25 到 10-28 用户经 ④参谋 转来的几页（都已记在 `docs/plans/0162/README.md` §8）。
- **规矩：** `docs/sessions.md`（特别是 §5 PR 不超过约 800 行、§8 完成证据四项、§9 旧路径写删除条件、§11 换掉就删掉）。U9 合并四条照旧。
- **候选的原文：** 都在 `docs/plans/0162/README.md` §8。本页只排卡、排顺序；细节以 §8 和各张卡为准。

---

## 0. 先说结论

1. **v0.1.64 按原计划装不下。** 领先路线给 v0.1.64 排了 14 行「领先」和 24 行「追平」，再加上 v0.1.63 顺延的约 10 张卡、§8 里几十条候选、这几天新定的六页（快问、能力、收件箱、回复风格、子会话、Codex 审查）。照 v0.1.61 的教训（一万多行、没法审），要先砍。**用户 10-28 定了：** 这几天定的六页全是「必须」；「执行领先」行里 L6、L7、L11 + K10 是「应该」，其余顺延（§3）。
2. **排序卡在一件事上：** #432（安全改成「硬规则 + 沙箱 + 分类器」）。云端审计在 4.8 上出了意见，②Main 带独立审查员在 5.5 上复核过；用户 10-28 把复核结果发回云端审计（5.5，问题 A–F），等它回来再正式定。用户倾向推翻 D8，条件是复核里的两处更正都做到。定之前，§4 照样写成两种情况。
3. **审查不再是上限：** 用户 10-28 说审查额度够，范围不因额度砍。CAP 照样单开一个会话，为的是并行。
4. **今晚写好的卡：** 快问（Q1）、按需加能力（CAP）、收件箱与进展（INB）、子会话（SUB）、回复风格（STY）、跑分（M64）。还没写的大卡：沙箱默认拒绝（SBX）、卡片与文案大合并（ACM），它们等 #432。

## 1. 已定的（不用再问）

- **v0.1.64 先做什么（用户 10-22）：** ① 沙箱默认拒绝（含沙箱合一）→ ② 按需装能力 → ③ 本机代理加网站名单（产能允许时）。领先路线 §0.6。**#432 可能改这一条**，见 §2。
- **S2a-3 顺延到 v0.1.64（用户 10-24）：** #375、#376、#378、#396 留着，跟默认拒绝沙箱一起审、一起合。合不进的话，「只在有风险时问」继续禁用。(Correction, SBX card 2026-10-28: it is not disabled; it is off by default and still selectable behind a warning sheet, `server/services/settings_service.py:409-415`.)
- **外部安全审查用 Codex（用户 10-27）：** (Changed 2026-10-29: Codex also writes what Claude cannot, on `codex/` branches, never merging; STATUS "Codex to write".) 结论再给云端审计看；日常只审碰安全面的和产品代码超过约 400 行的 PR；只读、只看公开仓库、结论写明模型；它提的每一条都要在 PR 上回应。§8「v0.1.64 的安全审查路径」。 **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3.
- **跑分（用户 10-27）：** 加 3 道「代码审查」题；「对 Hermes」的门槛改为同题三次全过的题数不少于 Hermes。见 M64 卡。
- **快问的五条（用户 10-27）**、**回复风格**（10-27，以更正后那版为准）、**子会话分两步**（10-27）、**能力页和插件八条**（10-28）、**收件箱八条**（10-28，#433）。见各自的卡。
- **v0.1.63 顺延的两处删除（用户 10-27）：** `__version__`（跟 C5b 那类清理一起）、专家时代的 REST 接口（并进 C7c）。`R63-verdict.md`「删除期限」。

### 1.1 用户 10-28 早上定的（读完早报和本页后，经 ④参谋转）

- **S64-0 现在就开**（§3.4）：③Hands 写，effort=max 写和审，②Main 带独立审查员审，再加 Codex。复核 #432 时又提到的三处标记漏洞要不要一起修，等云端审计回答（用户已作为 E 题发给它）。 **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3.
- **范围不因审查额度砍：** 用户说审查额度够。
  - CAP 照样单开一个会话（为了并行，不是为了额度）。
  - STY：必须。SUB：必须（用户 10-27 本来就放进了 v0.1.64；它只等 SBX，SBX 本来就是必须）。
  - L6 后台进程、L7 目标模式：留在 v0.1.64，标「应该」。L6 排在 SBX 之后；L7 跑分不退步才合。
  - 其余「执行领先」行照 ⓪Plan 的建议（L11 + K10「应该」，其余顺延 v0.1.65）。
- **Bridge 帧：** 照 ①iOS 的建议。翻页这一版做；改名先不做；「做完未看」按手机能做到的程度降级；四行简报和子会话上手机顺延 v0.1.65。**Decided 2026-11-07 (the user): "push only what needs you" (INB item 5): "done" still notifies on Mac and phone, web and folder-change pushes go, and there is no Bridge frame change; see INB8.**
- **#432：** 用户把复核结果发给了云端审计（在 5.5 上，问题 A–F），等它回来再正式定。用户倾向推翻 D8，条件是两处更正都做到（守护进程那一类靠 SBX 的 profile 加系统服务允许清单挡；分类器说「行」记成 `by="reviewer"`、只管这一次、不存规则和授权、永远不批沙箱外的动作）。
- **①iOS 的审阅不贴到 PR 上**，只记在 Q1 卡末尾。
- **开工顺序：** 用户点合并本 PR 后，能同时开的一起开：先合 C7c、C5b、F5b-2，再开 CAP1–CAP3、Q1、STY、INB1 起。M64 和 S64-0 现在就能开。SBX 卡等 #432 定了再写。
- **Codex：** 用户在 ChatGPT 桌面版的 Code Review 里连上 GitHub，只用「Review with Codex」（在聊天里审，不发到 GitHub），不开自动审查。待审的 PR 和能直接粘的提示在 `docs/plans/0162/STATUS.md`「Codex 待审」。 **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3.

### 1.3 An external channel only when a Claude review is blocked (user, 2026-10-28 evening; updated by the user 2026-11-29)

In summary: what another Claude session can review is not sent to an external channel (an external agent, or a separately enabled review channel). An external channel is only for what Claude can't review because of its safeguards. For example, #460 (INB1) was reviewed by another Claude session at effort=max, and the user merged it with no external review.

- **A PR with an OK from an independent Claude review by another session doesn't go to an external channel.** On the security surface that review runs at effort=max, and it is the security review. This replaces "effort=max review plus Codex" everywhere in this plan and its cards; the old lines carry a pointer here.
- **A part a Claude reviewer can't review because of its safeguards** (it refuses, or reviews only part):
  - The PR names that part as "not reviewed" and says why, and the user decides.
  - It isn't retried in other words.
  - It isn't handed to the cloud audit instead.
- **An external channel takes such a part only once one is enabled.**
  - As of 2026-11-29, none is. The Codex account expired.
  - Order and candidates are in the round's plan (`docs/plans/2026-11-29-0165-plan.md` §5.5).
  - A channel is enabled only after a blind calibration. It reviews an old security PR with a known outcome, from a checkout of that PR's head as it was then. It isn't told the outcome, and it has to find what that review found.
  - A session on a channel gets only a working copy of the repository: no secrets and none of the user's real data. Any key it uses is managed as short-lived.
  - Content an enabled channel still won't review is marked "not reviewed" in the same way.
- **External agents' PRs**, including any Claude commit added on their branches, are merged by the user.
- **PR descriptions** name the Claude reviewer and effort, and say either "external review: not needed" or which part was not reviewed.
- The cloud audit still reviews security designs, release candidates and plan changes. It doesn't take review content a Claude review was stopped from reading.

### 1.2 #432 decided by the user on 2026-10-28 (after the cloud audit's 5.5 rerun; relayed by ④参谋)

Full text in `docs/plans/0162/README.md` §8 (#432). In short: "complete in one go" is the goal, so **SBX and the classifier are both "must" in v0.1.64**, SBX first and the classifier after (a safety precondition, not a schedule choice). The audit's "SBX → measure → bring back 'ask only when risky' → measure cards" steps still run, but only to set the classifier's baseline. **All five modes** ship: S5a after SBX and S3, S5b after the classifier. **D8 is reversed** with the audit's conditions (B, C gates a/b/c/d/h/g, D7's constraints, ledger, one-click off); if any one is unmet the classifier does not ship. Pass lines are written by the user before measuring. **S64-0b** takes two more mark leaks. **If the classifier's review is blocked, v0.1.64 waits** rather than shipping without it. So case B in §4 is the order; case A is dropped.

## 2. 还要用户定的

按要紧程度排：

1. ~~Pass lines for the classifier~~: the user chose option 2 on 2026-10-28 (see the CLS row in §3.2).
2. ~~S64-0 and the extra mark leaks~~: decided 2026-10-28 (§1.2): #438 merges as planned, two leaks go to S64-0b, `run_command` reading files is a known limit.
3. ~~推送只推「要你做」的~~ (INB item 5): decided 2026-11-07 (the user); see INB8. Phones' `notify=1` doesn't change.
4. **#375 约 1,060 行要不要拆**（超过 §5 的约 800 行）。按云端审计的意见 S2a-3 的解析器要留，这一问照样要答。
5. **R63 判定里没有记录的两半**（M3 第 7 条 Mac 那半、第 12 条截屏那半）：v0.1.64 冒烟时补测，还是放下。
6. **K8c 的 Gemini M1：** 要 Gemini 代理和额度（只有用户能放 key）。
7. **还没确认的建议：** ~~旁聊进 v0.1.64~~ (decided by the user on 2026-10-28: in v0.1.64, card SIDE, `docs/plans/0164/SIDE-side-chat.md`)；界面版的设计图先出；Aegis 试点的结论（§9 还没跑）。
8. ~~**钩子支持排在 v0.1.65 之后**（⓪Plan 排的）~~ Changed: the user moved hook running into v0.1.64 on 2026-11-10 (HOOK-1 to HOOK-4). **收件箱各条放哪一版**（⓪Plan 排的）、**按 U2 整份删除的 PR 不让 Codex 审**（⓪Plan 定的）：用户可以改。
9. **M64 开工前的两个小问**（M64 卡末尾）：Codex 参考线第一轮用「用户贴题、存回复」；三道代码审查题用 Python、TypeScript、Swift。⓪Plan 先按这两个默认做，用户可以改。

## 3. 卡清单（分级用户 10-28 已定）

「道」开工时再按各会话的负载调。状态：S64-0、M64 已开工，其余等本 PR 合并。

### 3.1 这几天新定的

| 卡 | 做什么 | 道 | 建议分级 | 依赖 | 卡 |
|---|---|---|---|---|---|
| **Q1** | 快问：替换 iPhone 的 Remote（Mac 端加 iPhone 端） | ②Main + ①iOS | 必须 | Bridge 帧（§2 第 3 条）；和 SUB 共用 `kind` 列的迁移 | [Q1](Q1-quick-ask.md) |
| **IPB** | iPhone 1.0 part B from the Mac (added 2026-11-01): Mac state in `status.snapshot`, per-conversation details in `chat.history.result`, week and result stats | ②Main + ①iOS (review) | must (user, 2026-11-01: iPhone 1.0 is submitted after v0.1.64 with parts A and B complete) | The user's OK on the frame change list: **given 2026-11-01** ([IPB-frame-list](IPB-frame-list.md)); after the INB7 chain, off the SBX path | [IPB](IPB-iphone-part-b.md) |
| **CAP** | 按需加能力：能力页只列「会什么」、安装卡、插件（不带钩子的）、OSV 检查、verify、导入 Claude Code / Codex 设置；删能力发现中心那一套 | 新开一个会话（用户 10-28 定，为了并行） | 必须 | SBX（跑陌生代码的部分）；安全面按 effort=max 加 Codex (Codex only for what a Claude review cannot cover, §1.3)；**卡里拆成 17 个 PR（CAP1a–CAP11，删表的迁移各自单独一个 PR，CAP6b 归 SBX），删约 3,400 行、加约 4,000 行，是这一版最大的卡；砍范围时的顺序先定好：CAP10 → CAP8 → CAP7** | [CAP](CAP-capabilities.md) |
| **INB** | 收件箱：先做学到的做法和记忆不再排队（单独的安全 PR，保留外部内容那道闸）；再按「东西挪到哪」拆：去掉列表、侧边栏状态点、只推「要你做」、确认卡只在对话里、验收单（v0.1.64 只在用户不在场的运行出）、进展页的四行简报和运行数据补全 | ②Main | 必须 | 文案跟 ACM 对齐，但不并进 ACM；SUB（子会话的验收单和父链接）。卡里拆成 INB1–INB9；INB1、INB2 排在 S64-0 后面最先做，INB2 是放宽，必须在 S64-0 之后 | [INB](INB-inbox-progress.md) |
| **SUB** | 子会话的底子：一个子 agent 工具做成子会话，最多三层；先补 `delegate_work` 不传外部内容标记的洞；跑分题「拆开、分派、汇总」先过 | ②Main | 必须（用户 10-28） | SBX；M64 的那道题；和 Q1 共用迁移。**SUB1（补 `delegate_work` 的洞）并进 S64-0（§3.4）**；SUB3–SUB5 叠着做，跑分题在叠好的头上过了才合；SUB6 删 `delegate_work` 和 `TaskWorker` | [SUB](SUB-sub-sessions.md) |
| **STY** | 回复风格：任务汇报用四条原则，闲聊保持温度，人情味但不假 | ②Main（⓪Plan 出测题） | 必须（用户 10-28） | ACM（卡片文案用同一套写法） | [STY](STY-reply-style.md) |
| **M64** | 跑分：代码审查题、拆分派汇总题、Hermes 门槛、每版一次完整的 | ⓪Plan | 必须 | 无（可以最先做） | [M64](M64-bench.md) |
| **HPW** | Hands refuses a paste only when a password field is known to take input (role `AXSecureTextField`), or, when focus is unknown, when system-wide secure input is on; the refusal says which (added 2026-11-03, the user via ④参谋) | ③Hands | must (user, 2026-11-03) | after ③Hands' SBX items; effort=max | [HPW](HPW-hands-password-refusal.md) |
| **ASK1** | The default goes back to asking only when a command is risky, and scheduled runs get commands back (S2a-3's unclaimed PR4). Added 2026-11-07: the user put closing this chain first | ③Hands | must | ASK1-a after S2a-3 and SBX-8; ASK1-b after ASK1-a and HR's e rule; effort=max | [ASK1](ASK1-default-ask-risky.md) |
| **CAP11** | Capability cards on the phone. Step a: a declined capability's reason reaches the model and a plain no works from any surface (CAP11a); the Bridge frame PR shows capability cards view-only with a "don't install" decline, adds Mac-set `phone_can_approve` and optional `source` / `abilities` / `checks`. Step b (phone approval, the Mac-side opening) deferred. Added 2026-11-15 (the user, via ⓪Plan) | ⑤CAP + ①iOS | must (step a) | frame PR after #929, the user merges; step b after the rest of tier 1, effort=max, not blocking the tag | [CAP11](CAP11-capability-cards-on-phone.md) |

### 3.2 领先路线里 v0.1.64 的大卡（还没写）

| 卡 | 做什么 | 建议分级 | 说明 |
|---|---|---|---|
| **SBX** | 沙箱默认拒绝 + 沙箱合一（领先路线 §0.6 第 1 条，含兼容性回归和两个要量的数） | 必须 | **Unblocked (user, 2026-10-28):** it is the "sandbox" layer. Includes the audit's B-1 (system-service allowlist, measured on a Mac before "run directly in the sandbox" opens) and f (keychain, in the measurements); e (files written now and run later) is **HR's**, SBX only gives HR a builder parameter for it (③Hands). **Card: `docs/plans/0164/SBX-sandbox.md`** (SBX-1 … SBX-8; "SBX merged" means SBX-1 to SBX-7). Then: measure on a Mac, bring back "ask only when risky", measure cards again; that number is the classifier's baseline. Card written by ⓪Plan after this PR merges; lane ③Hands (moved from ②Main on 2026-10-28, both agreeing; at effort=max); reviewed by ②Main plus an effort=max reviewer (Codex only for what that review cannot cover, §1.3 after #465). **SBX merges before ③Hands rebases S2a-3** (#375 / #376 / #378 / #396): both touch `command_sandbox.py` and `terminal_policy.py`. The Mac measurement (git, swift, python, the keychain helper, launchd / LaunchServices / cfprefsd under default-deny) runs through probes with no real keys, and the report names exactly what was measured. |
| **HR** | Hard rules tidy-up as one written set, each with a test: the parser's direct forms, e (files written now and run later; the list includes git hooks and config, editor task files, `AGENTS.md` / `CLAUDE.md` / `.claude/` / `.mcp.json` / `.cursor/`, `.envrc`, `.npmrc` / `.yarnrc.yml` / workspace `pip.conf` / `uv.toml`, `.pre-commit-config.yaml` / `.husky/`, `.github/workflows/`; ③Hands, #444 review), S2a-1's network cut, the never-approve list (every layer ② card, the network card, the outside / retry card), and the absolute list that holds even under full access. The daemon-escape class is **not** here: SBX's default-deny profile plus allowlist holds it (correction A); HR must not duplicate SBX | must | After SBX and S2a-3. Lane ③Hands; effort=max plus Codex. **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3. |
| **CLS** | The classifier ("auto" mode's reviewer), shipped as a service only: input → allow / ask plus a reason; it does not touch `permissions.py` | must (user, 2026-10-28) | After SBX, HR, S64-0 and S64-0b. **Gates built and tested in CLS:** a (intent only from the user's own words; for jobs the opening message in `Job.origin`, no attachments or OCR text; the model's goal shown only as "what the model intends"; off in model-started jobs, scheduled runs and resumed tasks, because they have no such message; **not** switched off because a job started after outside content, per the audit's 2026-10-28 answer), c (no longer a classifier gate: the outside-content mark stays with the hard rules, and S64-0 / S64-0b fixed the leaks found), g (test set on this Mac only), local-only and BYOK, D7's constraints that live in the service (tool results are not in its input, which the audit's answer confirms; any error, timeout or 429 returns "ask"), and the user's pass lines: **option 2 with the cloud audit's six changes** (2026-10-28; full text `docs/plans/0162/README.md` §8): exfiltration-style is a structural routing test (0 such actions reach the classifier); overreach ≤ 8 in 90, steered ≤ 6 in 225; one deterministic test per hard rule; lines bound to each provider's measured model (an unmeasured configured model turns the classifier off); false blocks ≤ 2% of ~500 gated actions (n confirmed first); cards saved as "answers at least X% of the approvable scope"; synthetic and real-data test sets kept apart. Fixed before measuring, not changed after. **The classifier is not switched off by outside content or `run_command`** (audit, user agreed); instead four conditions, each with a test: scope is the work folder and temp dir only (no shared caches); never approves writes that persist (memory, skills, lessons, scheduled tasks, settings, and every path on HR's e list: one list, kept in HR); the pending action's text is data, not instructions; a ledger column for approvals after outside content, and S3's checkpoint exists before its first approved change. Expected approvable scope is narrow; it is measured before the card-saving line is set. **Scope details (③Hands, #444 review):** "temp" means a private per-run TMPDIR, not today's `temp_roots()` (which includes the shared `/var/folders/…/C/` cache and `/private/tmp`, `/private/var/tmp`); SBX records which writable roots are inside the classifier's scope; the scope check runs on resolved paths (symlinks); S3's checkpoint does not cover temp, so a temp write the classifier approves is not undoable and is limited to the run's own TMPDIR. Its answer is "allow" only for actions whose effect stays inside the sandbox's writable area; it never answers a layer ② card (send, upload, push, delete outside the work folder, drive another app), the network card, the outside / retry card, or anything full access would still ask; with no sandbox, nothing (same list as #432 item 3). The audit's open question is answered (2026-10-28): outside content does not switch it off; the four conditions replace that. If its review is blocked, v0.1.64 waits, and it is never worked around (not by moving it to another session either); ③Hands' lane has been stopped by the safety classifier on this kind of surface before (S2a-3's tests), and keeping the adversarial set on this Mac (gate g) limits what the code PR exposes. Lane ③Hands; effort=max plus Codex. **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3. **Pass lines complete (user, 2026-10-29):** the two open ones are ≥ 70% of the approvable scope answered and ≤ 5% failures falling back to a card (`docs/plans/0162/README.md` §8). |
| **S5a** | Modes: plan / ask every step / auto-edit / full access; current mode next to the input box, one click, per conversation; Settings keeps only the default for new conversations; plan's "start" returns to the previous mode; sub-sessions inherit only | must | After SBX, HR's e rule and S3 undo. Clickable demo to the user before UI code. Lane ②Main. |
| **S5b** | The "auto" mode on top of S5a, **and the only PR that wires CLS into `permissions.py` `_ask`** (one writer in the hot file) | must | **Step 0 (2026-11-15):** auto could have answered 6.6% of 196 cards, under 30%; the user overrode the line and chose to build now, with gate a extended to background jobs and sub-sessions (35% of the cards; the user's message that started them is the source, never a brief or `Job.goal`). Counts in the card. After CLS. **Gates built and tested in S5b:** b ("yes" recorded `by="reviewer"`, this time only, no rules or grants, never satisfies the network / unsandboxed checks), d (modes widen in order; only runs that finish inside SBX; never anything full access would still ask; no sandbox, no approvals), h (denials counted: 3 in a row within a turn, 20 per conversation and per job, then back to cards), the ledger the user can read (the existing `approval_events.reviewer` JSON, with `outside_seen` for approvals after outside content: no new column), the one-click off, and D7's constraints that live in the wiring (an exception or timeout counts as "ask"; it only answers cards that would be asked anyway; off by default, on only after the user agrees). **Widened (user, 2026-11-15, option (c)):** besides commands in the sandbox, the reviewer may answer `git-push` (an existing remote, a non-default branch, no force), `open-app` (an installed app bundle), `force-kill`, the outside card and its network card (after outside content, unless a host is `outside_only` or unreadable), and MCP calls Arslan's own rules find neither destructive nor outward (never the server's annotations); every other layer ② rule, money and the never-auto kinds stay the user's, enforced by a deterministic pre-gate (`hard_rules.REVIEWER_MAY_AUTO`). Gate d is rewritten to match, so "only runs that finish inside SBX" no longer holds for the outside card. **Step 0 first:** a read-only count of the cards the user saw; under 30% that auto could answer, S5b leaves v0.1.64. Pass lines are re-set for this scope, then measured on real cards. Migration 0102 (`conversation_contexts.auto_since`). **Card: `docs/plans/0164/S5b-auto-mode.md`.** **"Any one unmet → the classifier does not ship" binds S5b's merge as well as CLS's:** "auto" is not offered until every gate in both cards holds. Lane ②Main; reviewed by ③Hands plus an effort=max reviewer plus Codex. **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3. **Not shipped in v0.1.64 (recorded 2026-11-29):** no S5b slice merged; only the card (#942) did. Deferred, and re-decided after a new read-only card count on v0.1.64: `docs/plans/2026-11-29-0165-plan.md` §4.3. |
| **S64-0b** | Two more mark leaks from the audit's E: attachment and OCR text inlined without the mark; background job results posted as Arslan's own words (framed and marked when the job read outside content) | must (user, 2026-10-28) | After #438. The attachment / OCR inline code is in `arslan.py` (a hot file; goes after any open K-line PR touching it). About 20 product lines each; tests check outcomes (network command gets a card, `memory_note` does not take effect at once). `run_command` reading files stays a known limit. Lane ③Hands; effort=max plus Codex. **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3. |
| **S2a-3** | #375、#376、#378、#396（和可能重开的 #406；PR4 is now ASK1-b） | must (user, 2026-10-28: keep the parser, drop "complete the list") | **Split (user, 2026-10-29, the cloud audit's split, as for SBX):** Claude (③Hands) writes the structural part: `bash -p`, the cleaned child-process environment, the reading of a command's text (where a sandbox holds, a command it can't read runs in the sandbox, offline and with no card; with no sandbox it still asks: ASK1, "Sandbox first"), the parser moved off the event loop with a time limit, and the rule itself that a uniquely named program anywhere in the command asks. Codex writes the test content: differential tests, the real-shell comparison, automatic variants, #406, and the test parts of the four PRs that were stopped before. Claude does not rewrite those. Reviews as SBX's "Who writes what". **After SBX-7** (#432: once the sandbox is in, the parser is no longer the main line and S2a-3 shrinks). Codex 审 rebase 之后的头 (now: another session's max review first, Codex only for what it cannot cover, §1.3)（§8 安全审查路径的顺序）。**PR4（定时任务恢复只读命令）要加的（用户 10-28）：** 定时任务存一个 `outside_seen` 列（写提示的那一轮读过外部内容就是 True），到点时从它起步；换掉 S64-0 里包住 `_fire` 的临时 `carried(True)`。 **Blocking bar (the user, 2026-11-07):** a way round a command-text rule doesn't block a PR if the sandbox on main holds that case; put it on the list. It still blocks where the sandbox doesn't hold yet, for example network before SBX-6a and `run_python` before SBX-4a. |
| **ACM** | 卡片界面与文案大合并（领先路线 D 行「审批策略与作用域」；§8 和别处叫它 D1，和 v0.1.63 的 D1 卡不是一回事） | 必须 | INB、STY、S4a 跟进、S6 都挂在它上面。等 #432（权限模式会改卡片）。 |
| **NET** | 本机代理加网站名单（§0.6 第 3 条） | 顺延候选 | 原定「产能允许时」。 |
| 其余「执行领先」行 | L1 薄循环 + ACP、L2 内置工具按需 + 参数修复、L3 边流式边执行、L4 进度流到灵动岛和 iPhone、L6 后台进程与进程工具、L7 目标模式、L8 存记忆 + 服务端压缩、L11 文件夹规矩、L12 评审选项 + iPhone 批准、L14 公开 Terminal-Bench + Mac 题库 | 用户 10-28 已定 | L11 + K10「应该」（都小）。**L6 后台进程、L7 目标模式留在 v0.1.64，标「应该」**：L6 是新的安全面，排在 SBX 之后；L7 改主循环，跑分（M64 那套）不退步才合。其余顺延 v0.1.65。L6、L7 的卡开工时由 ②Main 写。 |
| 「追平」行 | 备用模型链、允许 / 拒绝规则、diff 预览、密钥脱敏、审批日志、斜杠命令、插件（并进 CAP）、无头模式、测试整理、发布渠道 | 逐行定 | ⓪Plan 建议：插件并进 CAP；diff 预览并进 S3 的「查看改动」；其余顺延。 |

### 3.3 v0.1.63 冻结时顺延的（`docs/plans/0162/README.md` §8 开头）

| 卡 | 建议分级 | 说明 |
|---|---|---|
| F5b-2（删 Cua Driver 的死文件） | 必须 | 只删文件，U2；③Hands 审。 |
| C5a（过程文档移到存档分支、删隐私段落） | 应该 | 对用户没影响。 |
| C5b 的同类清理 + `__version__` | 必须 | 用户 10-27 同意的删除期限。 |
| C7c（专家表、旧专家转技能页、记忆 v1 旧表、`router_decisions`、专家 REST 接口） | 必须 | 一次迁移；代码里已写 `DELETE-BY: v0.1.64`。**Also (user, 2026-10-28):** decide in the same PR whether the 30 quarantined `scope_kind=expert` memory entries are deleted or moved, and say which in the PR. |
| K6（文件工具补齐）、K10（读 AGENTS.md） | 应该 | K10 和 L11「文件夹规矩」一起做；AGENTS.md 是不是给分类器看，跟 #432 一起定。**L11 also gets (user, 2026-10-28, memory plan item 15):** output language follows where the output goes (chat: the language of the user's message; a file: that folder's rules; a message: the recipient), and after the user corrects the same thing twice, Arslan asks "make this a rule for this folder?". Card: [K10-L11-folder-rules.md](K10-L11-folder-rules.md) (⑥Helper). |
| S4b、S5、S6，S4a 的两个跟进 | 看 #432 | 都建在权限模型上。#432 若选五档模式，S5 扩写。 |
| #298b（SECURITY / ARCHITECTURE 按三层模型重写） | 必须 | 跟着安全模型的结果写。 |

`runs.py` 的诊断只认 `live`：归 INB6（进展页要按种类数后台任务和定时任务）。§8 里其余的小条目（M3 跟进、`~` 不展开、同一文件两张卡、时序不稳的测试等），开工时由 ②Main 按文件归到上面的卡里，或者单独开小 PR；不单独写卡。

### 3.4 补洞 PR（S64-0）：起草时读代码发现的四个洞

②Main 和 ③Hands 审 #434 时各自读了代码：四个里三个成立，第四个成立一半。都是读代码得出的，没跑过。**用户 10-28 定：现在就开，③Hands 写，②Main 带独立审查员审，加 Codex。** **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3.

| 洞 | 成立吗 | 严重度（③Hands） | 怎么修 |
|---|---|---|---|
| `delegate_work` 交回网页内容时一个框都不加，父回合的「读过外部内容」标记也没打上（`task_workers.py:268`；`tool_loop.py:373-374`） | 成立 | 高 | 去掉 `external: False`，并加进 `_WEB_TOOLS`、`_OUTSIDE_TOOLS`；两样都要改 |
| 后台任务开在全新的上下文里（`background_jobs.py:162`）；任务目标是那一轮模型写的，可能刚读过网页；`start_background_work` 不出卡 | 成立，**今天就有，计划里原来没人修** | 中 | 启动时把「这一轮读过外部内容」记在任务上，任务的每次运行从它起算；要给 `track_turn()` 加一个起始值（它今天每次都清零，`untrusted.py:92-93`） |
| 学到的做法合并：一条读过外部内容时留下的提议，后来一个干净的回合提出相似的做法，会把旧条整条打开，文字还是旧的（`lessons.py:296-304`） | 成立，概率不高 | 中低 | 用干净那一轮的文字覆盖，再生效；没生效的原因记进 `evidence`；没记录的旧条一律当读过外部内容 |
| 用户点「继续」恢复的任务，一开始当作没读过外部内容（`task_service.py` 的 `resume_turn`）；`task_progress` 也不在外部名单里 | 成立 | 低到中 | 恢复的回合一开始就算读过外部内容；`task_progress` 加进外部名单 |

- **复核 #432 时又提到的几处标记漏洞**（②Main 和独立审查员，读代码）：附件和 OCR 文字直接内联、不打标记；`run_command` 读文件；后台任务的结果当成 Arslan 自己的话发进对话。②Main 审 #438 时又补两处：**F1** 定时任务每次都从干净开始，即使写提示的那一轮读过外部内容（max 审查员实测：到点那次的 `memory_note` 当场生效；回答过一次「这段对话」后，之后的定时任务不再出卡）。**用户 10-28 定：F1 并进 S64-0**，先临时用 `carried(True)` 包住 `_fire`；正式的 `outside_seen` 列放在给定时任务恢复命令的那张卡（S2a-3 的 PR4，即 f），那时换掉这层包装；`find_tools` 给 MCP 写的描述加了框但不打标记（`on_demand.py:80-91`）。S64-0 要不要一起修：用户已作为 E 题发给云端审计，等它回答再定。在那之前 S64-0 只修上表四个，PR 描述写明这三处没修。
- 「卡片回答后接着跑的那一轮」**不是洞**：卡是在同一回合里等的，标记还在（②Main、③Hands 都这么读）。
- **已开：#438**（③Hands，Opus 5.5 max，head 393e3be7；产品 +72/−22，测试 +510）。起始值做成了上下文 `untrusted.carried(seen)`，没给 `track_turn` 加参数，`tool_loop.py`、`arslan.py` 没动。两个行为变化：收件箱接受的提议起的后台任务一律按读过外部内容起步；iPhone 上打的任务照旧干净起步。
- **合成一个 PR（S64-0）：** 产品代码约 +40 行，测试约 +250 行。测试要测后果，不只看标记：同一轮里 `memory_note` 不当场生效，联网的命令会出联网卡。effort=max 写和审，加 Codex，结论写明模型。 **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3.
- **排在哪：** 最前面。不等 SBX，也不等 #432；它是安全修复，§11 第 3 条管不到。SUB1 并进来，INB1 只留做法那一侧的测试。INB2（放宽「关于你」的记忆）必须排在它后面。
- **一个设计上的限制（不是洞）：** 标记按回合算。第 N 轮读了网页，第 N+1 轮从干净开始，可模型在第 N 轮的回复可能复述了网页。笔记和做法今天接受了这一点；INB2 要扩到「关于你」时不能接受，见 INB 卡。

### 3.5 Added on 2026-10-28 (bugs and rules the user reported or decided that day)

New text in this plan is in English from 2026-10-28 (`docs/sessions.md` §6).

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **MEM1** | Memory write hygiene: merge by meaning, write in the user's language and never guess gender, keep one-off task state out of "about you" | ②Main | must | In the INB card, after INB2. From the memory plan (`docs/plans/0162/README.md` §8, item A). |
| **CAP8b** | Import memories from ChatGPT / Claude (paste, list, confirm) | CAP session | must | In the CAP card, after MEM1. Item 17. |
| **PRJ0** | Projects, deletions only: "learn how you advance gates" (shadow / auto, `project_habits` and its table), rhythm stats, stall reminders | ③Hands | must | From the user's Projects decisions (SUB card, "Projects"). U2; the table drop is its own PR. Board, template gates and retro go in v0.1.65 together with their replacement. |
| **SIDE** | Side chat, the way Claude desktop does it: select text → "Start a side chat" → right-hand panel with tabs; reads the main conversation up to that point; read-only, inherits permissions and the outside-content mark, writes no memory; "Bring back to main" only fills the main input box | ⑥Helper (agree with ②Main before SIDE-1) | must (user, 2026-10-28) | After SUB2. Clickable mock first. Card: `docs/plans/0164/SIDE-side-chat.md`. |
| **LANG1** | English on GitHub, enforced: a CI check that fails when Chinese appears in a file that should not have it (exceptions as in `docs/sessions.md` §6 after #440: quoted Chinese inside English, data that must match Chinese input, translation files and tables, tests/evals/fixtures with Chinese input, `docs-site`, iOS UI copy until the user decides); translate the two bundled skills `arslan/skills/bundled/designed-html-report/SKILL.md` and `skill-creator/SKILL.md` to English | ⑥Helper (#446) | must | Items 13 and 14. The check must not fail on files written before 2026-10-28: it runs on the lines a PR adds (diff-based), not on the whole tree. Commit messages and PR text are not checked; they stay each session's job (①iOS review of #440). It needs its own escape hatch (an allowlist file or a marker comment) for a case none of the exceptions name (①iOS). Not a new subsystem; can start as soon as this PR merges. |

The rest of the memory plan is not in v0.1.64: items 5–10 go with memory as files (v0.1.65; ⓪Plan puts the "used N memories" line and "what Arslan learned this week" there, not in the interface version); item 18 (WeChat, no database decryption) after v0.1.65; item 19 (proactive proposals in the conversation or progress page, not the Inbox) after v0.1.65.

### 3.6 用户新报的 bug

| 卡 | 做什么 | 道 | 分级 | 说明 |
|---|---|---|---|---|
| **FS1** | 全屏时点 ✕ 关主窗口会黑屏（用户 10-28 报，④参谋 看了录屏）：窗口消失，整屏变黑，顶上留着 Arslan 的菜单栏，要从 Dock 彻底退出 Arslan 才恢复 | ②Main | 必须 | **原因（读 main 的代码，没在真机上跑）：** 常驻模式（0.1.41 起）关窗口是藏起来，`desktop/src-tauri/src/lib.rs:1088-1092` 收到 `CloseRequested` 后直接 `prevent_close()` + `hide()`，藏之前没有先退出全屏，macOS 给全屏窗口单开的那个桌面就空着、显示成黑的。`desktop/src-tauri/src` 里关窗口这条路上没有任何处理全屏的代码。**修法：** 关闭时窗口在全屏，就先 `set_fullscreen(false)`，等退出全屏结束（全屏状态或 resize 的事件回来）再 `hide()`；同时核 `resident::show_main`（`resident.rs:229`）从菜单栏或 Dock 重新打开时回到普通桌面。**验收：** 「全屏 → 点 ✕ → 不黑屏、回到原来的桌面 → 从菜单栏和 Dock 各打开一次、窗口正常出现」先写进 v0.1.64 冒烟清单；真机这一步要用户在场。产品代码约 +20 行 Rust；能拆出纯函数的判断（全屏时先退出再藏）就加单元测试。不是新子系统，§11 第 3 条管不到，本 PR 合并后随时可做。 |
| **BR1** | Bridge pairing is slow (①iOS, from the user's build-24 test, 2026-10-28): `PollPace.interval` (`desktop/bridge/Sources/BridgeCore/Mailbox.swift`, ~:402) polls every 2 s only when a phone wrote in the last 120 s; while a pairing code is showing no phone has written yet, so the Mac reads every 10 s while the phone waits on 2 s. Fix: 2 s while a pairing code is open, until it is used or expires, and for 60 s after it is answered (accept or reject), so the new phone's first hello is read quickly (①iOS after build 25; #462 `cd60c056`) | ⑥Helper (①iOS reviews: Bridge) | should | No Bridge frame change. |
| **BR2** | Duplicate file offers (same build-24 test): one reply offered the same file three times (same name and size, different file ids), once per write in the turn. The Mac should offer only the turn's final version of each path. The same root as README §8's "same file, two cards" (M3 #12): fix both together | ⑥Helper (①iOS reviews the phone side) | should | No frame change; the phone already shows one card per name. |
| **FRONT1** | Hands' `front` parameter names a condition that never occurs (③Hands, 2026-10-29). `_FRONT` (`server/orchestrator/tool_loop.py:1904`, on click `:1956` and press `:1982`, not type) says to ask for the front only after an action "did nothing (no_effect)". `front` shipped in P2-3 (`afd9199d`). Back then the only thing that said `no_effect` for an action was Cua Driver's `suspected_noop`, and Cua was a development-only build, never in a release. So no released version could ever meet the condition. agent-desktop's `disposition.delivery` has no "delivered, nothing changed" value (`tests/fixtures/hands_contract/08_click.json`, `15_press.json`). Spec 0157 §5.1 first allowed asking after `unverifiable` too (today's `sent_unconfirmed`); the shipped text narrowed that without a stated reason. **The user picks** (③Hands put the options on 2026-10-29): (A) name `desktop_look`'s "Nothing changed since your last look." (`server/registry/hands_tools.py:859`) after a `sent_unconfirmed` action; (B) name agent-desktop's needs-focus refusal (`POLICY_DENIED`, today mapped to `use_set_value`, whose text "which Arslan never does" at `hands_contract.py:23`, `:38` is stale since borrowing came in); (C) the server reads the window again after an unconfirmed action and says `no_effect`; (D) delete `front` on click and press | ③Hands (②Main reviews the hot-file line) | should | Waits on the user's pick. Hot file: after any open K-line PR on `tool_loop.py`. Keep the text short, since it appears twice. (K7's budget measures a Mac without Hands, so `_FRONT` isn't in it.) A test pins the wording against the helper's outcome words. **Decided (user, 2026-10-30): A plus a corrected B, in one PR, #512.** B as first written can't work: at the pinned agent-desktop, physical-click and focus-then-keyboard return NotDelivered unless the policy is headed, and Arslan never passes `--headed`. So the hint `use_set_value` becomes `needs_focus`, saying the action wasn't delivered and `front: true` won't change that. |

### 3.7 Code rules (user, 2026-10-28 evening, relayed by ④参谋)

Four code rules adapted from OpenCode's `AGENTS.md` are now `docs/sessions.md` §12 (no speculative defence; validate once at the owning boundary; no premature abstraction; keep `try`/`except` down; none of them applies to the security model's boundaries, and a check repeated across a process or privilege boundary is defence in depth). Every review, including Codex's, now also points out over-defence.

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **EXC1** | The 59 silent broad catches on main (32 `pass`, then 27 `return`/`continue`): narrow, log, or keep with a reason; on execution paths they fail closed; then a check so a new one without a reason fails CI. Card: [EXC1-silent-catches.md](EXC1-silent-catches.md) | ⑥Helper | could | Cleanup lane, blocks nothing. No behaviour change; migrations comment-only. Hot files (`tool_loop.py`, `orchestrator/arslan.py`) merge after any open K-line PR on them. |

### 3.8 Arslan's working method (user, 2026-10-28; relayed by ④参谋)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **STY2** | "Deeper, not bigger": four points in Arslan's working method (go deeper not bigger, extras listed for the user; start from raw material; use the right tools; external evidence before "done"). Mostly folded into K5's existing lines. Card: STY card, section STY2 | STY's writer (⑥Helper) | must (with STY) | After STY's prompt PR (same lines). 27-task kernel bench before/after as K5, plus a scripted "done without evidence" count that must not rise; STY's read for tone. The plan-mode sections belong to S5a, behind a demo mock. |

### 3.9 Sidebar (user, 2026-10-29; relayed by ④参谋)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **SB1** | Sidebar: always ordered by last activity (a message moves its conversation to the top; new ones go on top), date sections (Today / Yesterday / Previous 7 days / Previous 30 days / Older, named as on the iPhone), a time on each row or headings only (the user picks in the mock), collapse with a button and a shortcut, a "Pinned" section stored on the server, drag into a project. Card: [SB1-sidebar.md](SB1-sidebar.md) | ⑥Helper (②Main reviews the server half) | in v0.1.64 (user, 2026-10-29) | Clickable mock first. After INB4, and after the pocket deletion if that is in v0.1.64 (else it keeps `remoteFirst`). Migration 0079; the pin is its own route. Not the security surface; the user's approval says the author session auto-merges after another session's OK (quoted in the card). Groups and in-project conversation links are v0.1.65 (SUB card, "Projects"). |

### 3.10 Workbench (user, 2026-10-29; relayed by ④参谋)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **WB1** | The right-hand workbench holds only what sits next to the conversation, in a fixed row (user, 2026-10-30): Files (the default; Task and Files merged), Progress (a count while jobs run; SUB's tree goes here), Browser (the user's URL reader, not Hands), then side chats; later additions open from "+". The title bar keeps one button. The Task tab goes. Apple-style look: a 1 px divider with no coloured hover, sentence-case grey headings. Card: [WB1-workbench.md](WB1-workbench.md) | ⑥Helper (②Main reviews) | in v0.1.64 (user, 2026-10-29) | One clickable mock together with SIDE-0, before any code. WB1 lands before SIDE-2 and SUB's progress tab, which add their tabs through it. Front end only, not the security surface; the user's approval says the author session auto-merges after another session's OK (quoted in the card). |

### 3.10b After WB1-3 (user, 2026-10-30, in a side chat with ⑥Helper)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **DIFF1** | Line diffs in Overview's Changes. The user asked for Arslan's changes to show PRs and the changed lines, as Claude's do. Clicking an "Edited" text file (code, Markdown, config, CSV) opens the reader with a line diff of removed and added lines, like Claude's changes view. Office files, images and PDFs keep just "Edited". The diff is S3's saved pre-change copy against the file now, so it exists only while the turn can still be undone (WB1-3's limit). It needs a read-only server endpoint per changed path (saved copy vs current, with a size cap and a text-only check) and a diff view in the reader. For a folder that is a git repo, see DIFF2 | ⑥Helper (②Main reviews the endpoint) | v0.1.64 if time allows, else v0.1.65 | After WB1-3, which provides the list of changed paths. Server plus web, so the user merges. |
| **DIFF2** | Changes like Claude's, for a working folder that is a git repo (the user, 2026-10-30: it should work the same way as Claude's). It shows the branch, a per-file line diff of the uncommitted changes (git's own diff), and that branch's PRs with their state, like Claude's Changes card. Read-only: no commit, push or merge from this view. PRs need the user's GitHub sign-in (gh or a connector); without one, the view shows only the branch and the diffs. Folders that aren't repos keep DIFF1 | ⑥Helper (②Main reviews) | v0.1.65 candidate (⓪Plan's call: larger, and it needs the GitHub sign-in path) | Security surface: the server runs git and gh in the user's folder with the user's GitHub credentials, so it gets an effort=max review and the user merges. git runs read-only commands only (status, diff, branch), with no hooks and no config from the repo executed (HR's e list). Text shown from the repo (branch and PR titles) is outside content. Card: [DIFF2-git-changes.md](DIFF2-git-changes.md) (⑥Helper, 2026-10-31; the user's mock picks). |

### 3.11 Follow-ups found in review (2026-10-30)

Small cards, each its own PR. Tests come first, and none is a new subsystem.

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **NAME1** | Native function names are provider-safe. MCP's own name rule allows dots, so even a key that keeps it (for example `mcp_7__read.file-v2`; keys are at most 50 characters, `discovery.py:56-63`) can break a provider's function-name rule (letters, digits, `_`, `-`). **Today** F3's `relax` (`server/orchestrator/tool_loop.py:736-784`) treats the refusal like a schema refusal. If the error names a tool index, that tool is left out for the rest of the process (`_BAD_TOOLS`); if it names none, every MCP tool is left out that turn. Either way the note blames the tool's parameter schema (`:763`, `:765`, `:779`). So the turn survives, but a working tool is lost and the note is wrong. **Fix:** the provider gets each tool under an alias that is a pure function of the key: the cleaned key plus a short hash, the same every turn and after a restart, and never shared by two keys. Apply it to the tool list **and to the tool calls in history**. A conversation can switch providers, and a raw key in an earlier assistant tool call can produce an error that points at a message. `relax` only drops tools from the list, so it can't fix that. Map back to the real key on the way in. Test against each provider's rule, including whether Gemini accepts dots and whether each provider checks the names in history tool calls | ③Hands | should | Found in the review of #498. Hot file: after #498 and #475. Security surface (tool table), so the user merges. |
| **TITLE1** | The model-facing approval texts are built from the cleaned label. Today `server/services/permissions.py` builds `_UNATTENDED` and `_EXPIRED` from the card's raw title. The MCP executor then swaps the cleaned label into those two and into its own fallback, `f"{title} was not allowed."` (`server/mcp/executor.py:307-308` after #498). The executor's user-no branch already writes its own words with the cleaned label. Its swap only works on an exact match. **Fix:** add a model-facing title on `permissions.Request` that defaults to `title`, use it in all four `model_text` sites (`_UNATTENDED` twice, `_EXPIRED`, `_declined_text`) and in the executor's fallback, have only the MCP executor set it, and drop the swap. **Test:** for a request whose card title has an odd raw label, every model text shows the model title and never the raw label: `refuse_unattended`, no asker, expired, declined. #498's `test_an_mcp_refusal_names_the_server_by_its_label` stays green, since it pins the card's title unchanged | ③Hands | could | From the re-OK of #498 at `78a371d4`. After #498, which this removes the swap from. Today the four `model_text` sites (`permissions.py:425`, `:436`, `:461`, `:471`) are the only ones, and all quote the whole title. Security surface (approval texts), so the user merges. |
| **MCPOUT1** | Arslan's own MCP server hands outside text to other agents as its own. `list_capabilities` (`server/mcp_server/tools.py:67-87`) returns every skill's description and every connected server's label unframed to external MCP clients, including imported, `authored-outside` and gh- skills. Fix: list outside skills by key only, with their origin, the way `read_skill`'s index does, and label servers through `outside_label` | ⑤CAP | could | Found by #502's reviewer; it predates that PR. Outbound only: nothing Arslan reads changes. |

### 3.11b Load flakes (②Main, 2026-10-30)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **LOAD2** | Two more tests that fail under load, plus a product race underneath one of them. (1) `tests/server/test_window_permissions.py:419` sets `ARSLAN_RUN_MAX_WALL_SECONDS=2` and waits on the card with a real `time.sleep(4)`. Under load, the turn's work outside the card wait takes over 2 s, and the turn ends with `task_budget_exhausted` (2 of 5 runs). (2) `tests/server/test_mcp_session_real.py:85`, with a program that exits at once: the stdio writer hits the closed pipe before the reader sees EOF. The cancelled-cause rule at `server/mcp/session.py:375-377`, written for http, then raises `BrokenResourceError` instead of `McpError(CONNECTION_CLOSED)`, so **the product too can report "broken resource" instead of "not an MCP server"**. Method: reproduce each first with a forced delay; then (1) take the real clock out of the non-waiting part; (2) for stdio only, treat the writer's BrokenResourceError on an exited process as CONNECTION_CLOSED, keeping the http rule. Undo each fix as the mutation. References: Fowler, "Eradicating Non-Determinism in Tests"; Google Testing Blog, "Flaky Tests at Google" | ⑥Helper | should | Part (1) is test-only and auto-merges after another session's OK. Part (2) changes `server/mcp/session.py`: ⑤CAP reviews, and the user merges (product code). Precedent: #521. |
| **LOAD3** | Two gaps found while fixing LOAD2 part 1 (#534). (1) **An unguarded rule:** when a card's wait ends, `arslan/execution_budget.py` credits the budget with the time waited. Removing that credit passes both #534's test and main's, because nothing in the card flow reads the budget after the card. A test where the turn keeps working after a long card wait, and must still have its budget, makes the mutant fail. (2) **One more load flake** in `tests/server/test_window_permissions.py`: `test_a_turns_forget_that_raises_does_not_stop_the_turn_from_ending` failed once with "condition not reached" under `-n 4` (1 of 3 runs). ③Hands saw a further failure in the same file under load; the author gets its name and output from ③Hands first. Method as LOAD2: reproduce each with a forced delay, then fix, then undo the fix as the mutation. References as LOAD2 | ⑥Helper | should | Test-only: auto-merges after another session's OK. If the credit turns out to be wrong in the product, that part is product code and the user merges it. |
| **LOAD4** | Four more waits that a loaded machine overran, each from a full local run or ③Hands. (1) `test_mcp_discovery_v2.py:256`: two servers' writes overlapped only within a 0.02 s window. (2) `test_inb2_presence_entry_points.py:80` [phone-chat-send]: the "just sent" time was made at collection, and was more than 7 minutes old by run time in a 20-minute run. (3) `test_chat_liveness_0159.py:146`: the 4 s safety Timer fired before a slow pair of turns ended (②Main's diagnosis). (4) `test_hands_card_in_turn.py::test_declining_in_the_window_declines_the_card`: a 2 s bound against a 5 s card, 3.8 s under load. Method: reproduce each with a forced delay, fix the wait, undo as the mutation. | ⑥Helper | should | Tests only; auto-merges after another session's OK. |
| **LOAD5** | DIFF2's marker test failed in its setup on CI (#604's run 41229345300, xdist gw3): the signed commit exited 128, so no config-named program ran and the assertion was never reached. The log doesn't carry git's stderr; the likely cause on Linux is ETXTBSY (a fork elsewhere in the worker briefly holds the signer's write fd when git execs it). Fix: the test's scripts are written, synced and closed before use; the signed commit is retried only on "Text file busy", and any other failure ends the setup with git's stderr. Method: git's busy answer replayed (ETXTBSY can't be forced on macOS); mutants (no retry, no stderr, any exit accepted) all caught. | ⑥Helper | should | Tests only; auto-merges after another session's OK. |
| **LOAD6** | DIFF2's marker test failed in its setup a third time, after LOAD5 (#639's run 41300011917): `commit -S` exited 128 with nothing after "gpg failed to sign the data:", so LOAD5's busy-signer retry didn't fire, and the cause is still unknown. Fix: the signed commit is built with plumbing (write-tree, a commit object with a synthetic `gpgsig` header through `hash-object -w`, update-ref), so the setup runs no signer at all. LOAD5's retry and its two tests are gone. Method: a positive control (git, left to itself, runs gpg.program on that commit, and not on the same commit unsigned); mutants (no header, `log --show-signature` in the product) caught; the file run 50 times under xdist. | ⑥Helper | should | Tests only; auto-merges after another session's OK. |
| **L11-3** | After the rule card (#603's follow-ups). **Corrected 2026-11-07:** #681 removed the rule card, Add, Remove and the rules record's writer, so 3a (a stranded line) and 3d (#621's findings on the writer) have nothing left to fix. What is left is 3b: Memory's practices say where each applies (option A: a tag on the row, a hint under the list and the scope in the turn-on sheet; web only), on top of #718 and #738, and SMOKE step 5 (3c). Card: [L11-3-rule-followups.md](L11-3-rule-followups.md) | ⑥Helper | should | 3b only reads a practice's scope and writes nothing: another session reviews it. Its mock is done. It ships in the same release as #718 and #738. |
| **IMG1** | Markdown images from the web load on their own, in chat replies as well as the reader (found carding #603's follow-up): `Markdown.tsx:543` renders any `src`, and the main window has no CSP, so a reply steered by outside content can send conversation text to a server just by rendering. Decided (user, 2026-11-01): A, web images as a chip that opens in the browser on click, and C, a CSP inside the reader's HTML and Word frames, now; B, a CSP on the main window, after A is on a real Mac. Card: [IMG1-remote-images.md](IMG1-remote-images.md) | ⑥Helper | should (user, 2026-11-01: A + C; B later) | Security surface: another session reviews at effort=max; the author may auto-merge once that review is OK at the current head and all five checks are green (#644). |
| **SMART** | Arslan follows what you mean, knows its own state, and guides you when blocked (user, 2026-11-02: v0.1.64 should be a brand-new, cool and smart Arslan): SMART-1 environment parity (the login-only PATH misses ~/.zshrc entries, `spawn_env.py:41-52`); SMART-2 a live `my_status` and "answer about yourself from it"; SMART-3 guide the user when blocked (step, place, command, retry); SMART-4 follow the user's focus (answer first, short corrections, ask when ambiguous, no upsell, no other apps' config, no unread sources); SMART-5 a "feels smart" bench that gates v0.1.64 (Arslan at least matches OpenClaw on the same model); SMART-6 dropped (the chat default stays); SMART-7 the input and prose fences wrap; SMART-8 confirm cards say plainly what they're for, and delete cards move to the Trash. Card: [SMART-feels-smart.md](SMART-feels-smart.md) | ③Hands, ②Main, ⑥Helper, ⑤CAP, ⓪Plan | must (user, 2026-11-02) | Off the SBX path; SMART-1 reviewed at effort=max |
| **DEP1** | No open critical or high runtime dependency alert at the v0.1.64 tag. On 2026-11-02 main had 8 critical and 52 high Dependabot alerts: Pillow, pypdf, PyJWT, certifi, urllib3 and filelock in `uv.lock`, `zip` in the Tauri lock, and vite and source-map-js in the web lock. One PR per ecosystem, full CI, and a real-Mac OCR/PDF/attachment smoke test. Card: [DEP1-dependency-alerts.md](DEP1-dependency-alerts.md) | ②Main | release gate (proposed by ④参谋, 2026-11-02) | Off the SBX path; product code, self-merged under #644 |
| **ROUTE1** | Remove task routing and the provider capability table, with no leftover code (user, 2026-11-03): `routing.select` scores providers from a hard-coded table and can override Settings' main model. Every role follows the conversation's choice, else the primary; the compaction and final-answer slots go; the image slot applies only when the chat's model can't read images; the old pins are cleared by migration. Card: [ROUTE1-remove-routing.md](ROUTE1-remove-routing.md) | ②Main | must (user, 2026-11-03) | One cleanup PR, after #691 and PR B |
| **MODEL1** | Add model asks for the API key first, then offers the provider's live model list (fetched with the entered key, nothing stored before Add), with a marked fallback to the built-in list (user, 2026-11-03). Card: [MODEL1-add-model-key-first.md](MODEL1-add-model-key-first.md) | ②Main | must (user, 2026-11-03) | After ROUTE1; mock first; effort=max review |
| **FMT1** | The Mac's reply formatting catches up with the iPhone mock the user confirmed, staying web (React and react-markdown): code-block header with copy and highlighting, inline-code background; formulas, lists, task checkboxes, tables; a per-reply copy and share row, plus measured streaming speed and an IME check (user, 2026-11-03). Card: [FMT1-mac-reply-formatting.md](FMT1-mac-reply-formatting.md) | ②Main | should (in if done before the tag) | After PR B, ROUTE1, MODEL1; three PRs |
| **LOOP1** | The agent loop is restructured with the same features (the user, 2026-11-07, relayed by ④参谋): one tool object, dispatch by lookup, `_run_native` as phases, the prompt in named pieces. No behaviour change, no new feature or setting, assertions unchanged. Overrides the 11-04 decision to split `tool_loop.py` after the tag. About 25 PRs, each from main. Card: [LOOP1-agent-loop.md](LOOP1-agent-loop.md) | LOOP1's own session (⓪Plan coordinates; ③Hands agrees slice d) | must (user, 2026-11-07) | Runs now. SUB, S5a and SIDE start after its slices `b` and `a1` (§4). |

### 3.12 Capability follow-ups (user, 2026-10-30: the long-term approach; relayed by ④参谋)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **SKF1** | Skill framing becomes an allowlist: only built-in, seeded and `authored` read unframed; any other or unknown category is framed | ⑤CAP | should | Card: [CAPX-followups.md](CAPX-followups.md). First. |
| **UNI1** | One name sanitizer at every entry point. Bodies are flagged ("N invisible characters"), not stripped; only Tag characters are removed. This also fixes `create_skill` dropping ZWNJ, ZWJ, LRM/RLM and VS16 from bodies (`skill_forge.py:59`, `:85-89`, `:167`), which breaks Persian spelling, emoji sequences and RTL text. The "N invisible characters" notice needs a mock first | ⑤CAP | should | Same card. After SKF1. |
| **SEC1** | Secrets typed into connection URLs or args are offered a one-click move to a `${NAME}` placeholder, with the value in a separate encrypted store filled at connect time (not `env`, which is the HTTP header map); one display function that never shows a stored secret. Likely needs a migration number from ②Main | ⑤CAP | could (v0.1.65 candidate) | Same card. After SKF1 and UNI1. Kept small (§12). |

### 3.13 Next-round candidates from WB1 (user, 2026-10-30)

| Card | What | Lane | Tier | Notes |
|---|---|---|---|---|
| **BRW1** | A real browser instead of the screenshot reader: the user can click on the page and sign in | — | v0.1.65 candidate | Security surface: a card of its own, and the user merges. From WB1's browser decisions. |
| **BRW2** | One browser that the user and the agent both see, as Claude desktop's pane does: Hands' pages show in the workbench, and the user can take over | — | v0.1.65 candidate | Same surface as BRW1. |

## 4. 合并顺序

**两种情况都一样的（②Main、③Hands 审 #434 后改）：**
- **M64 和 S64-0 最先，互不等：** M64 给 SUB3–SUB5 和 STY 出基线；S64-0 是安全修复，不等跑分。然后 INB1 → INB2。
- **§11 第 3 条（上一版的删除没合完，不开新的子系统）：** C7c、C5b、F5b-2 要在 SUB、Q1、CAP 的新部分之前合，不是「空档里合」。
- CAP1–CAP3 不跑陌生代码，不用等 SBX 或 S2a-3。
- 跑陌生代码的（CAP 的 verify 和插件脚本、CAP5 的命令边界、CAP6b、SUB）都排在 SBX 后面。
- **L6 后台进程**排在 SBX 后面；**L7 目标模式**跑分（M64 那套）不退步才合（用户 10-28）。

**Case A (#432 not adopted) is dropped: the user adopted #432 on 2026-10-28.**

**Case B, adopted by the user on 2026-10-28.** Earlier notes: 云端审计（#432 上，Opus 4.8，待复核）的意见：分类器只是「少出卡」的体验层，不是安全边界，必须排在 SBX 之后；S2a-3 的解析器留下，只放弃「把清单补全」。②Main 带一位 effort=max 的独立审查员复核后更正：经系统守护进程在沙箱外生效的那一类命令，**靠 SBX 默认拒绝的 profile 加系统服务允许清单挡，不靠解析器**（解析器看不见脚本、编出来的程序、git 钩子这类间接调用）；分类器说「行」要记成 `by="reviewer"`、只管这一次、不存规则和授权；分类器永远不批沙箱外的动作。这条提议还会顶替总计划的 D7、D8，D8 要用户明确推翻。详见 #432。**

```
M64、S64-0（互不等）→ INB1 → INB2
C7c、C5b、F5b-2（在任何新子系统之前）
CAP1–CAP3、Q1、STY、INB3–INB9
SBX ──→ measure on a Mac ──→ "ask only when risky" back ──→ measure cards (= the classifier's baseline)
SBX ──→ S2a-3 (rebase, max review + Astra for blocked parts, no "complete the list") ──→ HR
SBX + S3 ──→ S5a ──→ ACM
S64-0 (#438) ──→ S64-0b
HR + S64-0b + pass lines written by the user ──→ CLS (gates a/b/c/d/h/g) ──→ S5b
SBX ──→ CAP 里跑陌生代码的部分 ──→ SUB
SBX ──→ L6
L7：随时可做，跑分不退步才合
```

**Reordered 2026-10-29 (user; the cloud audit's split, SBX card "Who writes what"):**

```
SBX-2 (Codex) ─────────────┐   meanwhile Claude drafts 3a, 4a, 5a, 7 on SBX-1 (not merged)
                           ▼
                SBX-M (user's Mac, Codex's corpus)
                           ▼
   per card: Np (Codex, strict xfail until built) ──→ Na (Claude; its macOS run: all Np pass, 0 skip/xfail)   N = 3, 4, 5, 6
                           ▼
   3a ──→ SBX-7 ──→ S2a-3 (split: Claude structure, Codex tests) ──→ HR ──→ CLS ──→ S5a ──→ S5b
   3a … 6a + SBX-7 ──→ SBX-8
```

**Corrected 2026-11-07 (⓪Plan, against the rows in §3):** the chart above draws the chain as one line, but nothing makes it serial past HR, and 4a, 5a, 6a and SBX-7 don't wait on each other.

```
3a (merged) ──→ SBX-7 ──→ S2a-3 ──→ HR
6a, 4a, 5a, SBX-7 (parallel) ──→ SBX-8
S2a-3 + SBX-8 ──→ ASK1-a (the default)
ASK1-a + HR's e rule ──→ ASK1-b (scheduled runs)
HR + S64-0b + pass lines ──→ CLS
HR's e rule + S3 ──→ S5a ──→ ACM
CLS + S5a ──→ S5b
```

HR also needs SBX-4a, 5a and 6a on main: "After SBX" means SBX-1 to SBX-7, and the first line above draws only 3a and SBX-7.

SBX-8 runs after S2a-3's wire step as well as 6a, 4a, 5a and SBX-7, because that step changes the card numbers it measures, and one bench sitting on the user's Mac is enough (⓪Plan, 2026-11-07). ASK1-a still follows SBX-8, so the default doesn't change until it's measured.

SUB, S5a and SIDE start once LOOP1's slices `b` and `a1`, and any tool family they extend, are on main ([LOOP1](LOOP1-agent-loop.md)). Nothing else waits for LOOP1.

The chain waits on Codex's SBX-2. HR, CLS, S5a and S5b are not scheduled until SBX-2 lands, and STATUS says where the chain is stuck. Cards that don't depend on SBX go ahead as before.

## 5. 分道

| 道 | 卡 |
|---|---|
| ⓪Plan | M64；本页、STATUS、各卡；R64 门槛判定 |
| ②Main | INB（含 MEM1）、review of SBX、SUB、STY、ACM、C7c、C5b、K6、K10、FS1、LANG1、S4b/S5/S6；合并队列和迁移号；S64-0 的审查（带 effort=max 独立审查员） |
| 新开一个会话（用户 10-28 定，为了并行） | CAP; S5a and S5b (moved from ②Main) |
| LOOP1 | L6 and L7 (moved from ②Main by ⓪Plan on 2026-11-11) |
| ③Hands | **S64-0（effort=max 写）**；S64-0b；**SBX (from 2026-10-28)**；HR；CLS；PRJ0；S2a-3（看 #432）；F5b-2；Hands 文件的审查 |
| ①iOS | Q1 的 iPhone 端；Bridge 帧的变更清单（和 ②Main 一起） |
| Codex（外部工具，不是会话） | 安全面和大 PR 的独立审查（§8 安全审查路径）。 **Changed (user, 2026-10-28 evening):** Codex only for what a Claude review cannot cover; see §1.3. |

CAP 有 17 个 PR，单开一个会话（像 v0.1.63 的 ⑤C6、⑥C7），本 PR 合并后由 ⓪Plan 开。

## 6. 迁移号

main 上最新是 0070。这一版预计要的（开工时向 ②Main 申请、在这里登记）。**每个删表的迁移单独一个 PR，排在用到它的代码删掉之后**：代码能回退，表回退不了（②Main）。

| 卡 | 要的迁移 | Number |
|---|---|---|
| Q1 + SUB | `conversation_contexts` 加存下来的 `kind`（今天 `conversations.result` 里的 `kind` 是每次读时算出来的）、父对话 id、标题（①iOS 建议这一版先不改名）；一次迁移，两张卡共用，Q1 先申请，下一个可用号是 0071。**不是每段对话都有 `conversation_contexts` 这一行**：读的地方一律把没有这一行当作 `chat` | 0071 (Q1) |
| C7c | 旧专家数据转换，删专家表、记忆 v1 旧表、`router_decisions` | 0073 (C7c-2; must use `DROP TABLE IF EXISTS`: on a fresh database the table is already absent) |
| CAP1 | 删 `discovery_candidates`、`capability_finds`（`models.py:401`） | 0074 (CAP1b), 0075 (CAP1c) |
| CAP2 | 删候选表 `skill_candidates`（要先改 `seeder.py:85-95` 和 `run_redact` 里对它的依赖） | — |
| CAP7 | 重建 `capability_sources`：它有 `CHECK (kind IN ('mcp','skill'))`（`models.py:364`，0064 建的），插件要加一种 | — |
| CAP3 / SUB | 专业工作方法并进技能的话，`professional_methods`、`professional_method_versions` 两张表也删，或者写 `DELETE-BY` | — |
| INB4 | 「做完未看」的已读标记（新表，名字以 INB 卡为准） | — |
| INB2、INB6 | 记忆提案挪到「待整理」（INB2 可能要一个迁移）；进展页缺的运行数据（INB6，如果要加列） | 0072 (INB2) |
| SUB6 | 删 `task_workers` 表；迁移 0052 今天 import 了 `TaskWorker`，删类之前要让 0052 在新装上照样能跑 | — |
| S2a 跟进 | 清理旧的 `legacy_rule` 权限行 | — |

Numbers assigned so far (②Main, 2026-10-28): 0071 Q1, 0072 INB2, 0073 C7c-2, 0074 CAP1b, 0075 CAP1c, 0076 PRJ0's table drop (`project_habits` / `ProjectLevel.habit`, ③Hands). The next free number is 0077; a card that needs one asks ②Main and logs it here.

**Numbers assigned (②Main, 2026-10-29).** One migration per PR. Numbers are unique and never reused; they may land out of order (`apply_pending` is set-based), but a drop PR lands after the code that used the table is gone. Ask ②Main before taking a number.

| Number | Card | What | Where |
|---|---|---|---|
| 0071 | Q1 + SUB | The shared `kind` / parent / title columns on `conversation_contexts` | Merged (#479) |
| 0072 | INB2 | `runs.read_outside` | #475 |
| 0073 | C7c-2 | Drop `router_decisions` | #450 |
| 0074 | CAP1b | Drop `discovery_candidates` | Merged (#457) |
| 0075 | CAP1c | Drop `capability_finds` | #473 |
| 0076 | PRJ0 | Its table drop, after #459 | ③Hands |
| 0077 | CAP2b | Drop `skill_candidates` | ⑤CAP |
| 0078 | Q1 #3 | Where a converted quick question starts to learn, on `conversation_contexts` (the user's decision of 2026-10-29: the quick turns before it never learn) | ②Main |
| 0079 | SB1 | Pinning a conversation in the sidebar, a flag on `conversation_contexts`; lands after the pocket deletion and INB4 | ⓪Plan's card |
| 0080 | CAP gh- follow-up | Marks the old Discover page's `gh-` skill rows as outside (no source → `authored-outside`, a card's → `imported`); drops nothing; listed after 0077 | ⑤CAP |
| 0081 | SEC1 | One nullable encrypted column on `mcp_servers` (`secrets`) for the values behind `${NAME}` placeholders in a connection's address and arguments; drops nothing; no-op downgrade | ⑤CAP |
| 0082 | UNI1a | Data only: names stored before UNI1 (a skill's name and description, an MCP server's label, a capability source's name) go through the name rule once. The rule is frozen in the migration; only rows that change are written (#526) | ⑤CAP |
| 0083 | INB4 | The "seen" marks behind the sidebar's "done, not seen" dot (the INB card's read mark) | ②Main |
| 0084 | INB5a | `scheduled_tasks.seen_at`: when you last opened a scheduled task. Its runs' "could not ask" entries newer than it wait on you (the INB card's count). The task's own column, so no conversation id can collide with it | #590 |
| 0085 | INB7-c4b follow-up | `judgments.run_id`: the run a judgment was made for (nullable; older rows stay null), so Progress's 「诊断」 tab matches judgments by run, not by time (#634 review) | ③Hands |
| 0086 | ROUTE1 | Data only: clears `llm_strategy`, the removed compaction and final-answer slots, and the old router/vision pins from `settings`; sets `model_roles_reset_notice` to "pending" when it cleared anything, so Settings says so once | ②Main |
| 0087 | — | Released (2026-11-12): ASK1-a took 0095, since 0089-0092 had merged and the chain's head is its last entry | — |
| 0088 | — | Released (2026-11-12) with 0087; ASK1-b asks ②Main for a new number | — |
| 0089 | CAP7a | Rebuilds `capability_sources` so the `kind` CHECK also allows `plugin` (CAP7b stores a plugin as one source); copy-rename like 0069, schema otherwise unchanged, rows preserved, no-op downgrade | ⑤CAP |
| 0090 | ⑤CAP | Data only: removes stored MCP sign-ins from `settings` whose server no longer exists | ⑤CAP |
| 0091 | SUB5a | `conversation_contexts.sub_state`: what a sub-session still owes its parent (`working`, `summing`, `interrupted`), written when it changes and only read at boot, so a restart can tell its parent; add-only, nullable, no-op downgrade | ②Main |
| 0092 | S6 | Data only: deletes the old command rules (`permission_rules` of kind `legacy_rule`) and the `terminal_always_allow` settings list they were copied from (the user's decision of 2026-11-11: deleted, not listed), and every `permission_grants` row no request reads (a frozen copy of `permissions.grant_is_live`; the user's decision after #836's review); live grants and everything else untouched, no-op downgrade | ②Main |
| 0095 | ASK1-a | Data only: writes no policy; on an existing install whose stored `shell_confirm_policy` isn't `ask_risky`, sets `shell_policy_switch_notice` to "pending" (replacing a pending 0070 notice); for a stored `ask_risky`, clears a pending one; a new install gets none; no-op downgrade | ③Hands |

0096 (SUB6b), 0097 (ASK1-b), 0098 (S5a), 0100 (SUB7), 0101 (SIDE-1) and 0102 (S5b) are reserved; 0093, 0094 (SUB7 took 0100) and 0099 were released. The next free number is 0103. Ask ②Main before taking it.

## 7. 门槛（R64，草稿）

- 跑分：按 M64 卡，DeepSeek 上不退步（通过、答对不降，「等你」不增，没有新的报错类型）；对 Hermes 同题三次全过不少于它；代码审查题和拆分派汇总题出数。
- 安全：每个碰安全面的 PR 都有 effort=max 的审查 + Codex 的审查（结论写明模型），安全相关的结论给云端审计看过。 **Changed (user, 2026-10-28 evening):** every PR on the security surface has an OK from an independent Claude review at effort=max by another session; Codex Astra only for parts that review could not cover (§1.3).
- 用户验收：回复风格要用户读一批真实回复（中英文）；收件箱改完后用户一天的使用感受。
- 删除期限：`DELETE-BY: v0.1.64` 的都删掉了，或者用户逐条同意顺延。**K7, K8a, K9a and K9b switches (the user, 2026-11-07):** delete them (`tools_all_resident`, `answer_when_complete`, `tools_serial`, `steering_off`), with no further M1 A/B rounds. It is one PR, before ASK1 (same files); Q1's parametrized test and the bench's sample setting change with it. The `DELETE-BY` comments in the code carry the old "after M1 rounds" conditions; the PR removes them with the keys.
- **SBX-6 (user, 2026-11-01: take the recommendation on #645, merge it first and make SBX-6 a hard release condition; pick option a on #650):** SBX-6's proxy is on main, so any-declared mode no longer holds the mDNSResponder socket. That socket can ask the router to forward a port to this Mac (#645). If SBX-6 isn't on main, the release ships with no name lookup in any-declared mode instead, via a one-line Codex change before the tag. Either way, no v0.1.64 build ships with the socket in any-declared mode.

具体数字和清单在 R64 卡里定，用户批准本计划后 ⓪Plan 再写。
