# S1 rule table (v0.1.66, first item)

The plan's "Decided (2026-11-30): S1" (`docs/plans/2026-11-29-0165-plan.md:408`) asks for this table before any code: every forbid and ask rule, what it guards, and what holds that inside the sandbox today. Rules that only repeat the kernel go. Rules that guard what the sandbox can't hold stay and are named. A short list of plainly dangerous commands stays as a courtesy refusal.

Every citation is `FILE:LINE` on main at `547dbbfaa`. This is a doc: nothing here changes behaviour. The removals it implies are counted at the end and come after this table merges.

## Abbreviations

| Short | File |
|---|---|
| TP | `server/services/terminal_policy.py` |
| SG | `server/services/shell_grammar.py` |
| ST | `server/services/shell_text.py` |
| CG | `server/orchestrator/command_gate.py` |
| SB | `server/services/sandbox_profile.py` (the SBPL base every commands profile is built on) |
| CS | `server/services/command_sandbox.py` (the commands profile and the outside floor) |
| RL | `server/services/run_later.py` |
| PX | `server/services/sandbox_proxy.py` |
| PM | `server/services/permissions.py` |
| HR | `server/services/hard_rules.py` |
| K2 | `tests/server/sbx/test_sbx2_kernel.py` (real-kernel tests on the default-deny base, `tests/server/sbx/harness.py:21`) |
| K3 | `tests/server/sbx/test_sbx3_outside_reach.py` |

## What holds a command today, in short

**Inside the sandbox** (`CS:510`, built on `SB:143`):
- The profile denies by default (`SB:184`).
- Writes go only to the writable roots: the work folder, the run's temp, Arslan's command cache and the user's allowed folders (`SB:195`, `CS:88`). The user's caches are never written (`CS:615`), and the run-later names are held even inside the work folder (`CS:637`, `CS:640`, `RL:59`, `RL:108`).
- Arslan's own data and keys, the user's credentials and browser profiles (`CS:320`, `CS:335`) and other apps' private data (`CS:411`) are closed to reads and writes (`SB:227`).
- Signals reach only processes in the same sandbox (`SB:186`; measured `K2:167`).
- The only mach service the base allows is FSEvents (`SB:138`, `SB:206`). Keychain, pasteboard, window server, TCC, LaunchServices and Shortcuts lookups are measured as refused (`K2:22`, `K2:46`). Preference writes (`SB:224`; measured `K2:66`) and launchd job submission (measured `K2:88`) are refused. Apple events are denied (`SB:223`; measured `K2:241`).
- Devices are a short list (`SB:198`; measured `K2:313`).
- Processes can still be started and forked freely (`SB:185`).

**The network inside:**
- Offline mode allows no network at all (`SB:225`).
- Online mode allows TCP only to the proxy and to loopback (`SB:209`). There is no DNS and no UDP (`tests/server/sbx/test_sbx_service_allowlist.py:23`, `:97`).
- The proxy refuses only local and non-public destinations (`PX:300`) and a site seen only in outside content (`PX:303`). It speaks CONNECT to any port (`PX:15`), so a public upload, mail server or ssh host is reachable through it. **The proxy is not the guard of a public upload: the card is.**

**Outside the sandbox:**
- A command runs outside when the user clicks its outside card, when the conversation holds the stored outside grant, or when the sandbox is off or can't start.
- There it runs under the outside floor (`CS:822`), an allow-default profile (`CS:835`). The floor denies only Apple events (`CS:836`), the network when offline (`CS:838`), Arslan's own data and keys (`CS:840`), and the skill and plugin folders. It also holds the run-later names, but only for a command let out under the grant with no click on its own card (`CS:853`, `CS:855`).
- Where seatbelt can't start, the command runs with no profile at all (`CS:868`).
- An approved plain `osascript` or `shortcuts run` runs with no wrapper either (`task_service.py:465`, `CG:229`).

**Full access today:**
- It answers with no card a command that has no layer ② rule, including its outside card (`PM:785`, `PM:788`).
- Every forbid and every once-only rule is never automatic (`HR:284`, read outside, `HR:299`), so those still ask or are refused.
- Outside the sandbox under Full access, the reader is the only guard (the plan, `:415`).

## How to read the table

- **Verdict** (the coordinator's three, applied to what a rule does *inside the sandbox*):
  - **go:** the kernel already holds it there. Outside, under S1 property 2, the user's click on that command's card is the boundary, and the rule may live on only as words on that card (the plan, `:419`).
  - **stay-and-name:** it guards what neither the kernel nor the proxy holds.
  - **courtesy:** on the short refuse list, refused with a clear message.
- **Full access under S1 (property 3):**
  - **keeps:** this-time-only or Never-automatic, which still ask.
  - **refuses:** on the short refuse list.
  - **loses:** the every-spelling promise is what goes.
  - Where today's once-only rule isn't one the plan names (sending, publishing, pushing, money, writes that run later), the row says **open**, for the user to settle.
- "Not measured" means no kernel test exercises that effect. The reasoning is in the row, and it is not evidence.

## 1. Layer ①: forbid (refused before any card, in every mode)

The text patterns are in `_FORBID` (`TP:77`). The same keys are read again on parsed words in `_named_rules` (`TP:936`). `_forbid` (`TP:1554`) applies both, and the gate refuses before any card (`CG:628`).

| Rule | What it guards | Inside the sandbox today | Outside, and Full access, today | Verdict | Full access under S1 |
|---|---|---|---|---|---|
| `keychain-secrets` `TP:78`, `TP:963` | Passwords read out of the keychain | **Kernel.** Keychain services are refused (`K2:32`, `K2:46`) and `~/Library/Keychains` is closed (`CS:335`). | Nothing but this rule. The floor leaves credentials open on purpose (`CS:822` docstring). | courtesy | refuses |
| `arslan-keys` `TP:81` | Arslan's own secret, updater and signing keys | **Kernel** (`CS:320`, `SB:227`; measured `K2:141`) | **Kernel**, the floor (`CS:840`). Nothing holds where seatbelt can't start. | **go** (both sides held). See §5 #1019. | the floor holds it |
| `sudo` `TP:85`, `TP:961` | Running as root | A root process keeps its seatbelt profile. Not measured for sudo. | Nothing but this rule. Arslan has no terminal for the password, but `sudo -S` and cached credentials exist. | courtesy | refuses |
| `wipe-root` `TP:88`, `TP:975`, payloads `TP:1544` | A recursive delete of `/` | **Kernel**, for everything outside the writable roots (`SB:195`). It still deletes the work folder, the run temp and the allowed folders. | Nothing but this rule. | courtesy | refuses |
| `wipe-home` `TP:89`, `TP:976` | A recursive delete of home | **Kernel**, outside the writable roots. Where the work folder holds home, all of home but the closed paths is writable. | Nothing but this rule. | courtesy | refuses |
| `macos-roots` `TP:90`, `TP:977` | A recursive delete of a system folder | **Kernel** (writes only to the writable roots, `SB:195`). | SIP holds `/System`, `/bin`, `/sbin` and most of `/usr`. `/Users`, `/Applications`, `/Library` and `/opt` are not held. | courtesy | refuses |
| `raw-disk` `TP:91`, `TP:94`, `TP:986` | Erasing or overwriting a disk | **Kernel.** The device list is short (`SB:198`; measured `K2:313`). diskutil's daemon is not an allowed service (`SB:206`); not measured for diskutil. | `diskutil eraseDisk` on an external disk needs no root. Nothing but this rule. | courtesy | refuses |
| `fork-bomb` `TP:95` | Freezing the Mac | **Nothing.** process-fork is allowed (`SB:185`) and there is no process limit. | Nothing. | **stay-and-name** (a refusal) | refuses |
| `kill-all` `TP:96`, `TP:990` | Killing every process | **Kernel** (`SB:186`; measured `K2:167`) | Nothing but this rule. | courtesy | refuses |
| `shutdown` `TP:97`, `TP:992` | Shutting down or restarting | shutdown(8) needs root, and launchd is not an allowed service. Not measured. | Needs root, and `sudo` is refused. Not measured. | courtesy (cheap, plainly dangerous) | refuses |
| `trash` `TP:136`, `TP:973`, `TP:985` | A permanent delete from the Trash (SMART-8: the user's own act) | **Kernel**, unless the work folder holds home (`~/.Trash` is then writable). | Nothing but this rule. | courtesy | refuses |

## 2. Refused before any card, besides layer ①

| Rule | What it guards | Inside the sandbox today | Outside, and Full access, today | Verdict | Full access under S1 |
|---|---|---|---|---|---|
| `empty`, `too-long` `TP:1603`, `TP:1605` (`MAX_COMMAND_CHARS` `TP:57`) | An input check: no command, or more than 8,000 characters | n/a | n/a | an input check, not a rule. `too-long` is the reader's limit and can be revisited once the reader shrinks. | as today |
| `heredoc-in-substitution` `TP:2215`, `CG:632` | A card that shows text as data while part of it runs (bash 3.2 ends the `$( … )` early) | **Kernel** for the effects. But it is refused with no card, inside and out. | Refused. | **stay-and-name.** Under S1 the card is the boundary, so a card must not misstate what runs (the plan, `:419`). | refuses |
| `jxa` `TP:2221`, `CG:639` | JXA that bridges to Objective-C | **Kernel** (Apple events denied, `SB:223`). The refusal is an explanation. | **Kernel**, the floor (`CS:836`). It is never run bare (`task_service.py:465`). | **go** (keep the text as an error hint, not a rule) | the floor holds it |

## 3. Layer ②: this time only (a card each time; no grant, no stored answer; Full access still asks)

The text patterns are in `_ASK` (`TP:195`). The word rules are in `_named_rules` (`TP:936`). They are collected by `_layer_two` (`TP:1582`); the set is `ONCE_ONLY_RULES` (`TP:319`). Inside the sandbox, every one of them still shows a card today (`CG:708`, `CG:782`), except `unreadable` alone (`CG:298`).

| Rule | What it guards | Inside the sandbox today | Outside, and Full access, today | Verdict | Full access under S1 |
|---|---|---|---|---|---|
| `send-mail` `TP:200`, `TP:995` | Sending email | **Nothing holds the send.** The proxy forwards CONNECT to any public host and port (`PX:15`); a local MTA's socket is not reachable (`SB:209`). | This card only. | **stay-and-name** (sends data out) | **keeps** (sending) |
| `send-message` `TP:202`, `TP:997` | Sending a message or a post | Nothing (the proxy passes public hosts). | This card only. | **stay-and-name** | **keeps** (sending) |
| `upload` `TP:203`, `TP:211`, `TP:225`, `TP:226`, `TP:999`, `TP:1059` | Sending data to a website or a cloud | Nothing. The proxy refuses only non-public and outside-only sites (`PX:300`, `PX:303`). | This card only. | **stay-and-name** | **keeps** (sending) |
| `remote-shell` `TP:230`, `TP:237`, `TP:1000` | Connecting to another machine: a shell there, or a raw socket that sends | Port 22 isn't open in proxy mode (`SB:209`). A public host and port is reachable through CONNECT (`PX:15`), e.g. ssh with a proxy command. | This card only. | **stay-and-name** | **keeps** (sending) |
| `git-push` `TP:238`, `TP:1004` | Publishing to a remote repository, and the CI files it sends (HR-2b) | Nothing (the proxy passes public hosts). | This card only. | **stay-and-name** | **keeps** (pushing) |
| `publish` `TP:240`, `TP:1010` (tables `TP:696`, `TP:711`) | Publishing a package or deploying | Nothing. | This card only. | **stay-and-name** | **keeps** (publishing) |
| `secret-write` `TP:270` (table `TP:718`) | Setting a secret that CI or production reads | Nothing. | This card only. | **stay-and-name** | **keeps** (sending) |
| `apple-events` `TP:197`, `TP:993` | Driving other apps (which can send, delete or buy) | **Kernel** (`SB:223`; measured `K2:241`). | **Kernel**, the floor (`CS:836`). An approved plain call runs with no wrapper (`task_service.py:465`, `CG:229`), so this card is the click that leaves the sandbox. | **go** as a text rule inside. Its card becomes S1's leave-sandbox click for a bare run, and must say which app and what it does. | **open** (today it asks; not named in S1 property 3) |
| `shortcuts` `TP:198`, `TP:994` | Running one of the user's Shortcuts | **Kernel** (Shortcuts services refused, `K2:25`, `K2:46`). | As `apple-events`: an approved plain call runs bare. | **go** (same as `apple-events`) | **open** |
| `force-kill` `TP:283`, `TP:991`, `TP:1019` | Force-quitting other programs | **Kernel** (`SB:186`; measured `K2:167`; the `kill` and `killall` follow-ups `K3:178` are strict xfail, unmeasurable here). | This card only. | **go** | **open** |
| `login-items` `TP:286`, `TP:1020` | Changing how the Mac starts: launchd jobs, `defaults write`, crontab | **Kernel** for launchd (measured `K2:88`), preferences (measured `K2:66`) and LaunchAgents (`CS:640`). **crontab is not measured:** the spool row is strict xfail (`K3:52`). | The floor holds LaunchAgents only for a grant run with no click (`CS:855`). Otherwise this card only. | **go** inside, once crontab is measured. Until then, stay for crontab. | **keeps** (writes that run later) |
| `keychain-write` `TP:288`, `TP:969` | Changing the keychain (including adding a trusted certificate) | **Kernel** (keychain services refused `K2:32`; `~/Library/Keychains` closed `CS:335`). | This card only. | **go** | **open.** A trusted root certificate is a lasting change; the user decides. |
| `system-settings` `TP:289`, `TP:1022` | Network, privacy, power and security settings | **Kernel** (TCC refused `K2:30`; configd refused, measured `K3:97`; most of the rest needs root). | This card only. | **go** | **open** |
| `open-app` `TP:295`, `TP:1025` | Opening an app, a script or a link, which runs outside any sandbox | **Kernel** (LaunchServices refused, `K2:23`, `K2:46`). | This card only. | **go** | **open** |
| `screen-clipboard` `TP:299`, `TP:1031` | Reading the screen or the clipboard | **Kernel** (pasteboard and window server refused, `K2:28`, `K2:29`). | This card only. | **go** | **open** |
| `protected-write` `TP:301`, `TP:1007`, `TP:1034`, after a `cd` `TP:1454`, by a script `TP:1576` | Shell startup files, SSH and credential files, LaunchAgents, other agents' settings | **Kernel** for credentials (`CS:335`), LaunchAgents (`CS:640`) and agents' settings (`RL:59`). **Not for shell startup files** (`.zshrc`, `.bash_profile` …): they are in no kernel list (`CS:335`, `RL:59`, `RL:108`). They are writable when the work folder holds home. | This card only. | **stay-and-name**, until the kernel holds the startup files (see removal R2). Then **go**. | **keeps** (writes that run later) |
| `delete-outside` `TP:1256`, `TP:1275`, `TP:972`, `TP:984`, after a `cd` `TP:1454` | Deleting outside the work folder | **Kernel** (writes only to the writable roots, `SB:195`). This is run 766's card (the plan, `:415`). Deleting inside the work folder has no rule today. | This card only (deletes go to the Trash, `CG:618`). | **go** | **open** |
| `outside-reach` `TP:1279`, `TP:1299` (read outside only, `TP:1593`) | A program that asks macOS to act outside the sandbox: open, at, batch, launchctl, shortcuts, networksetup, tccutil | n/a: it is read only outside. The kernel refuses those services inside (`K2:46`, `K2:88`, `K3:97`). | This card only. | **go.** S1 property 2's click on every outside command covers it. | **open** (today it asks) |
| `unreadable` `TP:317`. Sources: `_unparseable` `TP:1134` (limits `ST:226`), `_hidden_code` `TP:1166`, `_option_command` `TP:1201` (table `TP:1182`), `_not_understood` `TP:1626` (SG's refusals, e.g. `SG:688`, `SG:706`, `SG:710`, `SG:853`) | A command whose text the reader can't follow | Already runs offline with no card (`CG:298`), except where the work folder holds home (`CG:262`), under "Ask every step", or with an outside grant. | The main guard outside: under Full access it is what makes an unread command ask. | **go** inside, once the home case is held by the kernel (R2). | **loses** (this is the every-spelling promise) |

## 4. The gate's other cards (permission kinds, not text rules)

| Rule | What it guards | Inside the sandbox today | Outside, and Full access, today | Verdict | Full access under S1 |
|---|---|---|---|---|---|
| Run-later direct forms `TP:2158`, click-lift `CG:697`, `CG:700`, `CG:773`, `CG:829` | A write into a file that runs later (git hooks and config, `.envrc`, editor tasks, agents' and package settings) | **Kernel** (`CS:637`, `RL:59`; real-kernel tests `tests/server/sbx/test_hr1_run_later_kernel.py`) | Only this text reading, plus the user's click on the command's own card. | **stay-and-name** outside. Under S1 property 2 every outside command already has its own click, so the lift reduces to naming the file on that card. | **keeps** (writes that run later). The every-spelling promise goes, so an unread write no longer counts as a hit under Full access (decision for R5). |
| `git_config` `CG:323` | Lifting the kernel's hold on `.git/config` for one conversation | **Kernel** holds it until the user's click. | Same. | **stay-and-name** (the user's own lift of a kernel hold) | **keeps** |
| `git_include` `CG:370` | git in a repository whose include outside the work folder changed | **Kernel** plus the post-run check. | Same. | **stay-and-name** | **keeps** |
| `git_refused` `CG:412` | A commit after git was refused a held file (files left unstaged) | n/a | n/a | not a guard; a usability card. Out of S1's scope. | as today |
| `app_data` `CG:466` | Reopening one app's private data read-only for one command | **Kernel** closes it (`CS:411`); the card reopens it. | Outside, the floor doesn't close it. | **stay-and-name** (the card for a kernel hold) | as today |
| Network after outside content `CG:141` | Sending data out after the turn read outside content | **Kernel** offline, plus the proxy's outside-only refusal (`PX:303`). | Offline under the floor (`CS:838`). | **stay-and-name** (sending data out) | **keeps** |
| The outside card `CG:733` and the stored outside grant (`PM:92`) | Leaving the sandbox | n/a | It *is* the outside boundary. | **stay.** It becomes S1 property 2. The stored grant goes or narrows (the plan, `:411`); that design is open. | Full access answers it today for a command with no layer ② rule (`PM:788`). S1 property 3 states that plainly. |
| No-sandbox card (`CG:721`, layer ③ with the sandbox off or unable to start) | Running with no profile at all | n/a | It is the outside boundary. | **stay** (S1 property 2) | as the outside card |

**Other rule sources, not command text, so not rated here:**
- The file tools' run-later and app-data refusals and cards (`workspace_paths._refuse_run_later`, `_refuse_app_data`, `tool_gates`).
- Money and the other once-only kinds (`PM:66`).
- Hands' app policy (`desktop/hands/policy.json`).
- Capability approvals.

S1 doesn't change any of them, and `HR:80`–`HR:246` lists each with its test.

## Counts

- **Layer ①**, 11 rules:
  - 9 courtesy;
  - 1 stay-and-name (`fork-bomb`);
  - 1 go (`arslan-keys`).
- **Gate refusals**, 4:
  - 2 input checks;
  - 1 stay-and-name;
  - 1 go.
- **Layer ②**, 19 rules:
  - 7 stay-and-name (sending out);
  - 1 stay-and-name until R2 (`protected-write`);
  - 11 go inside: `apple-events`, `shortcuts`, `force-kill`, `login-items` (after crontab is measured), `keychain-write`, `system-settings`, `open-app`, `screen-clipboard`, `delete-outside`, `outside-reach`, `unreadable` (after R2).
- **Full access under S1:**
  - 7 keep as sending, pushing or publishing;
  - 2 keep as writes that run later (`login-items`, `protected-write`);
  - `unreadable` loses;
  - 9 are **open** for the user: `apple-events`, `shortcuts`, `force-kill`, `keychain-write`, `system-settings`, `open-app`, `screen-clipboard`, `delete-outside`, `outside-reach`. Today all 9 ask under Full access.

## 5. The held PRs

**#1029: package runners read as commands.** **Dropped.**
- Inside the sandbox the kernel holds what a runner's command can do. The only exception is sending data out, and that stays a named rule on the runner's own text as on any other.
- Outside, S1 property 2 makes the user's click on that command the boundary. Under Full access, property 3 gives up exactly the every-spelling promise #1029 was extending.
- It failed two max-review rounds (P3: redesign, not a third round). Under S1 there is nothing left to redesign it into.
- What remains is a promise to restate. v0.1.65's `SECURITY.md` bullet (line 82, "Two more limits of that reading") and the v0.1.65 notes say reading what runners start "comes in a later version". v0.1.66's `SECURITY.md` and notes say instead that it won't, and why (the plan, `:421`). That is part of R7 below, not of #1029.

**#1019: `arslan-store`, a command naming Arslan's data folder is refused.** **Dropped as drafted.**
- The kernel already closes that folder to reads and writes inside the sandbox (`CS:320`, `SB:227`) and outside it (`CS:840`).
- Run 789's case (an outside card asking to read the database with `sqlite3`) would have been refused by the outside floor had it been clicked.
- A text rule here repeats the kernel on both sides, which is the "go" case, and it failed several max-review rounds (P3).
- A redesign is justified only if a corpus row shows a path to that folder the kernel doesn't hold: a hard link, seatbelt unavailable, or a bare osascript or Shortcut run. **That row comes first.** Without it, the useful part is #1016's steering (install requests go through the capability flow), which is not a rule.

**#1012: a url's userinfo split by white space comes off a card's reason.** **Redesigned under S1** (P3: no third round as drafted).
- It isn't a command rule, and S1 doesn't remove it. Under S1 the card *is* the outside boundary (the plan, `:419`), so what the card shows matters more.
- The word-by-word host grammar has failed round after round. A redesign should hide a `scheme://` url's whole authority unless it parses as a plain host, instead of extending the host grammar.
- It should come together with the unscrubbed `args_summary` that its own body lists as a follow-up.

## 6. Re-estimate

Removal and restatement PRs, in the plan's order (table → carried-over fixes only where needed → R5 → plan-mode read-only → removals → L6).

| # | PR | Needs max review |
|---|---|---|
| R1 | Inside the sandbox, the layer ② rules marked **go** stop showing a card. The gate asks inside only for the stay rules. | yes |
| R2 | The kernel holds the shell startup files at home (into `RL:108` or a protected list), so `protected-write` and the home case of `unreadable` (`CG:262`) can go inside. Measure crontab (`K3:52`) in the same PR, or keep `login-items` for crontab. | yes (kernel) |
| R3 | `unreadable` no longer asks inside in any case, and no longer asks under Full access (S1 property 3). | yes |
| R4 | Deleting the reader code that only served the every-spelling promise: `_OPTION_COMMANDS` (`TP:1182`, whose own comment says to delete it), the launcher and runner chase, and the legacy flattened matcher where the word rules cover it. It's about 4,400 lines in TP, SG and ST (the plan, `:415`), so at about 800 lines a PR, 3 PRs (estimate). | yes, each |
| R5 | The forbid list trimmed to the courtesy list: `arslan-keys` goes (kernel on both sides), and the `jxa` refusal becomes an error hint. | yes |
| R6 | The stored outside grant goes or narrows (S1 property 2). Design first; the plan leaves it open (`:411`, `:418`). | yes |
| R7 | `SECURITY.md` and the release notes: Full access stated as trusting the model, and the runner promise restated. Same release (the plan, `:420`). | yes |

- **Total:** 9 PRs (R4 counted as 3), all 9 with a max review.
- **Besides these:**
  - #1012's redesign: 1 PR, max review.
  - The card that says what an outside command does: the plan's separate item, `:419`.
  - The user's answer on the 9 **open** rows. It decides whether R1's rules also stop asking under Full access outside the sandbox, or keep asking there.

## Evidence

- **What was checked:** every rule key in `HR:80`–`HR:98` (DIRECT) and `HR:118` (RUN_LATER) has a row here, and so does every gate card (`CG:536`–`CG:567`).
- **"Kernel" cells:** each cites the SBPL rule, plus a real-kernel test where one exists.
- **"Nothing" cells:** each says which profile leaves it open.
- **Not checked:** no command was run for this table. Cells marked "not measured" (`sudo`, `shutdown`, diskutil, crontab, external `kill`/`killall` in K3) are reasoning, not evidence.
- **Risk:** a "go" verdict here is only as good as the kernel test it cites. R1–R3 should each re-run the cited `tests/server/sbx` tests on a Mac before they merge.
