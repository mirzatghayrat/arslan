<div align="center">

<a href="https://aralem.dev/arslan/">
  <img src="docs/assets/readme/banner.jpg" alt="Arslan — does the work, asks before it acts. The Arslan Island in the Mac notch, waiting for approval to move files." width="100%">
</a>

<br/><br/>

**An open-source AI agent that lives on your Mac — and answers to your iPhone.**<br/>
**It runs your terminal, uses your apps and keeps working while you talk.**<br/>
**Anything that acts in your name waits for *your* click.**

<br/>

[![Release](https://img.shields.io/github/v/release/mirzatghayrat/arslan?style=flat-square&color=34d399&label=release)](https://github.com/mirzatghayrat/arslan/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-4c72e0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/macOS_11+-Apple_Silicon-111?style=flat-square)](#status--honest-about-whats-proven)
[![Status](https://img.shields.io/badge/status-pre--v1-orange?style=flat-square)](#status--honest-about-whats-proven)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?style=flat-square)](CONTRIBUTING.md)

<br/>

<a href="https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg"><img src="docs/assets/btn/en-download.png" alt="Download for macOS" height="28"></a>&nbsp;&nbsp;<a href="https://aralem.dev/arslan/"><img src="docs/assets/btn/en-website.png" alt="Website" height="28"></a>&nbsp;&nbsp;<a href="docs/QUICKSTART.md"><img src="docs/assets/btn/en-quickstart.png" alt="Quickstart" height="28"></a>&nbsp;&nbsp;<a href="SECURITY.md"><img src="docs/assets/btn/en-security.png" alt="Security" height="28"></a>&nbsp;&nbsp;<a href="CONTRIBUTING.md"><img src="docs/assets/btn/en-contributing.png" alt="Contributing" height="28"></a>

<a href="https://aralem.dev/arslan/docs/"><b>📖 Technical docs</b></a> <sub>(English · <a href="https://aralem.dev/arslan/docs/zh/">中文</a>)</sub>

<img src="docs/assets/btn/lang-en-on.png" alt="English" height="22">&nbsp;<a href="README.zh-CN.md"><img src="docs/assets/btn/lang-zh.png" alt="简体中文" height="22"></a>&nbsp;<a href="README.de.md"><img src="docs/assets/btn/lang-de.png" alt="Deutsch" height="22"></a>&nbsp;<a href="README.ja.md"><img src="docs/assets/btn/lang-ja.png" alt="日本語" height="22"></a>&nbsp;<a href="README.es.md"><img src="docs/assets/btn/lang-es.png" alt="Español" height="22"></a>&nbsp;<a href="README.tr.md"><img src="docs/assets/btn/lang-tr.png" alt="Türkçe" height="22"></a>

</div>

---

<div align="center">
  <img src="docs/assets/readme/island.gif" alt="The Arslan Island in the notch: a background job gathers invoices, stops to ask before moving files, then reports it's done" width="760">
  <br/>
  <sub>A background job, live in the notch: it works, <b>stops to ask</b> before it moves your files, then tells you what it found.</sub>
</div>

## Try asking it

> *“Gather this year's invoices from Downloads into one folder, and tell me which months are missing.”*<br/>
> *“How many duplicate files are in Downloads? Move the copies to the Trash, keep the newest.”*<br/>
> *“Turn sales_q3.csv into a one-page report with a chart.”*<br/>
> *“Make a note in Notes with the three points from this meeting.”*<br/>
> *“Every morning at 9, check this page and tell me if the price changed.”*

You keep talking while it works. Anything that sends, publishes, installs a capability or touches another app **asks you first** — on your Mac or your iPhone. A delete outside the working folder isn't run at all: Arslan names the paths for you to delete yourself.

## Get started in a minute

1. **[Download Arslan for macOS](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)** (Apple Silicon, macOS 11+) — signed, notarized, updates itself.
2. Drag it into **Applications** and open it.
3. Paste a model API key in Settings — OpenAI, Anthropic, Gemini, DeepSeek, Qwen, Kimi, OpenRouter and more — or point it at a local model through **Ollama**.

That's it. No account, no sign-up, no Arslan server.

## What's new in 0.1.66 — the sandbox is the boundary, Claude Code's defaults, tool results and pictures kept across turns

0.1.66 changes how Arslan asks. Inside the sandbox, where macOS itself holds what a command can do, Arslan follows Claude Code's defaults and asks less: a long command keeps running in the background instead of being stopped, a command may run a dev server, a file write in your working folder asks no card where undo covers it, and “Full access” asks only for what its yes can't hold. Leaving the sandbox is asked for each command, on a card that leads with what the command does. Tools are called as Claude Code calls them, what they returned and the pictures you paste stay for later turns, and undo puts back by default only what the turn certainly wrote. A delete outside the working folder isn't run: the step names each path for you to delete yourself. Cards sit in the conversation at the step that asked, and a card is approved only where it is shown whole. Security fixes keep the server's secrets, the Trash, each run's temp folder and each work folder's download cache away from other commands, and Arslan's SSH key is never written to disk. Your memories now live in one store. Among the gaps still open: a process a command leaves running can act after the command's checks, and a command in the sandbox can reach any port a local program listens on. [Full release notes →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.66)

Recently:
- **[0.1.65](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.65)** — a hotfix on 0.1.64: one more option that makes a program run another program is read as a command, a never-list (**forbid**) command behind more launcher forms is refused, a request to add an MCP server, skill or plugin is steered to the install card, and a scheduled task that fires into a busy conversation waits for the next tick.
- **[0.1.64](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.64)** — asks only when it matters: "Ask only when risky" is the default again; each conversation has its own mode (Plan, Ask every step, Ask only when risky, Full access); terminal commands, Python and the MCP servers Arslan installs run in a default-deny sandbox whose only network is Arslan's own proxy; scheduled tasks run commands again, inside the sandbox; side chats, sub-sessions, quick questions from the iPhone and a Scheduled page arrive; the Inbox and the morning brief are removed; goal mode ships off by default.

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Arslan on a Mac — a background job gathering invoices — and Arslan for iPhone showing an approval waiting" width="100%">
</div>

<p align="center"><sub>Mac: from the 0.1.52 launch film, interface rebuilt from source, scenario staged. iPhone: a real screen recording. <a href="https://aralem.dev/arslan/#film">▶ The whole system in 60 seconds</a></sub></p>

## Why Arslan

| | |
|---|---|
| **One loop, every action behind a gate** | A message enters one native tool-calling loop. The model proposes; a fixed policy function — not another model — answers **run**, **ask** or **forbid** for every shell command before it runs. Results come back wrapped as untrusted data, so instructions hidden in a web page are read, not obeyed. |
| **It keeps working while you talk** | Long work becomes a background job and the turn ends. A job ends **done**, **partial**, **blocked** or **stopped** — never silently. Schedules run at most every 15 minutes (up to 10), and a schedule your Mac slept through is not replayed. |
| **Status in the notch** | The **Arslan Island** shows what it's doing, asks when it needs you, and tells you when it's done. Menu bar, push-to-talk, and a Stop button for anything in flight. |
| **Hands, asked not assumed** | Mac apps through Arslan Hands, Arslan's own browser, your Shortcuts, AppleScript. It never types into a password field, and never touches Keychain Access, password managers, System Settings, macOS security prompts, Notification Center or itself. |
| **Your Mac in your pocket** | Arslan for iPhone (coming to the App Store) talks to your Mac through **your own private iCloud**, end-to-end encrypted. The same approval card shows on both; the first answer wins. Since 0.1.66 a card is approved only where it is shown whole: the iPhone approves a command card whose one line is the whole command, and other cards are view-only there. An unanswered card waits 30 minutes, and running out is not a no (since 0.1.61; earlier versions declined it after 300 s). |
| **Local-first, bring your own key** | Memory lives in SQLite on your Mac; your model provider sees only the turns you send, on your key. **Arslan runs no servers.** Correct it once and it remembers the practice — with Undo. |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **Credentials stay yours** | Arslan never fetches or injects your account credentials. Authenticated connectors (App Store Connect and the like) remain disabled until an isolated credential broker passes security review — see [W11](docs/companion/W11-security-boundary.md). A command you approve outside the sandbox runs with your own permissions. |

## One turn, end to end

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="The loop: Message, Loop, Policy, Sandbox, Result — each step names the file that enforces it" width="100%">
</div>

| Step | What happens | Enforced in |
|---|---|---|
| **Message** | From the window, your iPhone or your voice — one conversation, one loop | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **Loop** | Native tool calls; the plan is kept by the host; a cut-off reply continues instead of guessing; 75 s per model call | `server/orchestrator/tool_loop.py` |
| **Policy** | `run` · `ask` · `forbid`, a pure function of the command text | `server/services/terminal_policy.py` (command reading and the hard floor adapted from Hermes Agent, MIT) |
| **Sandbox** | macOS seatbelt, default-deny since 0.1.64: a command writes only to the working folder, temp folders and its work folder's own tool cache; SSH keys, keychain, other apps' data, the Trash and Arslan's data stay closed; it reaches the network only through Arslan's own proxy; model keys and the server's secrets never reach a command; a command still running at its limit (2 min by default, 10 at most) moves to the background | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
| **Result** | Wrapped as untrusted data and checked before it reaches you; claims of work that never ran are caught by a deterministic guard | `server/orchestrator/untrusted.py`, `promise_guard.py` |

## The gate

<div align="center">
  <img src="docs/assets/readme/gate.jpg" alt="The gate on the project site: type a command and see Arslan's real answer — forbid for reading keychain passwords" width="100%">
</div>

| Answer | When | Examples (each is `terminal_policy.assess()`'s real answer) |
|---|---|---|
| **run** | Reading, listing, converting, building, fetching a page, changing files in the working folder | `ls -la ~/Downloads` · `ffmpeg -i talk.mov talk.mp4` · `npm run build` · `curl -s https://example.com` · `rm -rf build/` |
| **ask** | Acting outward in your name, reaching outside the working folder or into the system, or a command Arslan can't read | `git push --force` · `npm publish` · `mail -s …` · `scp … mac-mini:` · `osascript …` · `rm -rf ~/Documents/old` · `kill -9 4242` · `curl … \| sh` |
| **forbid** | Never, in any mode; no card is shown | `security find-generic-password … -w` · `cat ~/.arslan/secret_key` · `rm -rf ~` · `sudo …` · `shutdown` |

The table is what the command's text alone decides. Since 0.1.64 the conversation's mode, picked next to the input box, decides what happens next: “Plan”, “Ask every step”, “Ask only when risky” (the default) or “Full access”. Under “Ask only when risky” a **run** command runs inside the sandbox with no card, and an **ask** command shows a card that answers for this time only. A command that is **ask** only because Arslan can't read it (`curl … | sh`) runs inside the sandbox with no card, and since 0.1.66 it reaches only sites you approved. “Ask every step” asks before every new command; “Ask only when risky” falls back to it, and says why, while the sandbox is off or can't start, or the working folder is your home folder. When Arslan can't save an undo checkpoint, commands still run and the window says once that changes in this folder can't be undone. Since 0.1.66 a delete outside the working folder isn't run at all: the step names each path for you to delete yourself. A command leaves the sandbox only with your click on its card (for that one command) or under “Full access”, which answers a command's card whatever this-time-only rules it matched, and still asks for paying, `launchctl`, `open`, `at` and `batch` outside the sandbox, crontab and login items, AppleScript and Shortcuts, a write into a credential or settings file, outside the sandbox a write into a file that runs later and a command Arslan can't read, and a delete it can't place inside the working folder. A **forbid** command never runs. What you told Arslan to remember is listed in Settings › What Arslan may do › Remembered answers, and you can take each answer back there. The gate guards against mistakes and smuggled instructions — it is not a cage: a command you let out of the sandbox runs with your permissions. Try 64 commands on the [project site](https://aralem.dev/arslan/#gate).

## Hands, background work and the iPhone

<div align="center">
  <img src="docs/assets/readme/hands.jpg" alt="Hands: Mac apps through Arslan Hands, the browser, Shortcuts and AppleScript; seen and stoppable; apps that are never touched" width="100%">
</div>

<div align="center">
  <img src="docs/assets/readme/iphone.jpg" alt="Mac and iPhone: end-to-end encryption through your private iCloud (X25519, HKDF-SHA256, ChaCha20-Poly1305, Ed25519), first answer wins, the Island face" width="100%">
</div>

The iPhone link has no Arslan server and no relay: messages travel through a CloudKit zone in your private iCloud database — X25519 key agreement, HKDF-SHA256, ChaCha20-Poly1305, Ed25519 signatures. Delivered messages are deleted; anything left over is deleted by Arslan for Mac once it is more than 7 days old — the Mac checks about once a day while it is running and online, and catches up when it is back.

## Privacy

<div align="center">
  <img src="docs/assets/readme/privacy.jpg" alt="Who sees what: this Mac sees everything, your model provider the turns you send, iCloud ciphertext and routing, Arslan's servers nothing because none exist" width="100%">
</div>

## Install

The desktop app is the way to use Arslan — see [Get started in a minute](#get-started-in-a-minute). Running from source (contributors): see **[docs/QUICKSTART.md](docs/QUICKSTART.md)**.

### Reading text in images and scanned PDFs

Mixed PDFs with native-text pages and separate scanned pages retain the native
text and original page numbers. Pages with drawing content but no text layer
are read with local OCR, within the page budget; unread pages are identified and
chat attachments are marked as partially read. Pages containing both native
text and image resources also receive a bounded local OCR pass. Original text
is retained separately from whole-page OCR, which may repeat some native text;
Arslan does not guess which near-matching passages to delete. Local OCR
availability and language support still depend on the host as described below.

A model with vision reads your pictures directly. When the model you configured
cannot — many cheaper models cannot — Arslan falls back to the operating
system's own text recognition. What that gives you depends on the platform, so
here it is per platform rather than as a blanket "supports OCR":

| Platform | Text in images / scanned PDFs | What it needs |
|---|---|---|
| **macOS** (the `.dmg`) | ✅ Works out of the box | **Nothing.** It uses macOS's built-in Vision framework — no download, no Homebrew, nothing borrowed from your machine |
| **Windows** | Planned — the intent is the same capability through the OS | — |
| **Linux** (from source) | ❌ Not available by default | Install `tesseract` yourself and the optional `ocr` extra |

Two honest caveats:

- **Text is read in your interface language (plus English).** This is a real
  limitation, not a default: system text recognition only finds what it is
  asked to look for, and asking for more makes it *worse* — measured, widening
  the request from Chinese+English to all thirty supported languages loses the
  Chinese text entirely. So if your interface is in English and you feed a
  Chinese screenshot, the writing is not read, and Arslan tells you which
  language it looked for rather than claiming the image was blank. Switch the
  interface language to read that image.
- **The available languages are whatever your macOS recognises**, and that set
  grows with the OS version — Arslan asks the system at runtime instead of
  promising a list. If your language is not among them, Arslan says so and
  reads nothing, rather than returning plausible-looking nonsense. **Uyghur is
  not supported by macOS text recognition**; we verified that asking anyway
  produces convincing gibberish, which is why Arslan refuses instead.
- Verified on macOS 26. **On macOS 11 and 12 the recognised-language set is
  smaller and has not been tested by us**; the runtime check means you will be
  told, not silently given wrong text.

## Security posture

<div align="center">
  <a href="docs/companion/W11-security-boundary.md">W11 — Security boundary / verification limits</a>
</div>

Arslan is **safe by default**:

- **Localhost-only by default.** Dev + localhost runs unauthenticated on purpose (local convenience). Cross-site drive-by requests are blocked by TrustedHost + CORS + WebSocket-Origin checks; non-localhost / prod deploys must set the allowlists below.
- **Tokens where they matter.** `prod`, packaged builds, and non-loopback binds require a bearer token — auto-generated, persisted, and rotatable from Settings so you can't lock yourself out.
- **Secrets refuse the public key.** BYOK secrets are Fernet-encrypted with a PBKDF2-HMAC-SHA256 key derived from `ARSLAN_SECRET_KEY` over a per-install salt; the app refuses to write secrets under the built-in public dev key.
- **One default-deny sandbox base, a preset for each kind of code (0.1.64).** Generated Python (`run_python`) runs under a default-deny macOS `sandbox-exec` profile with the network denied and a scrubbed environment, and is refused where that isolation is unavailable. Shell commands (`run_command`) run under a default-deny profile too: they write only to the working folder, temp folders and their work folder's own tool cache, and SSH keys, keychain files, other apps' data, the Trash and Arslan's own data are closed; since 0.1.66 each run's temp folder and each work folder's tool cache are closed to other commands, and no command gets the server's secrets. Online, a command reaches the network only through Arslan's own local proxy, which refuses a site that appeared only in outside content (a web page, an attachment). An MCP server Arslan installs for you runs in the same sandbox; one you add by hand runs outside it, as you configured it. Running a command outside the sandbox takes your click on its card, or “Full access”. Where seatbelt itself cannot start, a shell command asks first, unless the conversation is in “Full access”, then runs with no sandbox, and its result says `sandbox: unavailable`; a sub-session's or a scheduled task's command is refused instead, and so is a command that has to run without network.
- **Hands holds no permission itself.** Accessibility is granted to the separate **Arslan Hands** helper, never to Arslan; it accepts only the signed Arslan backend as its peer.

**Do not expose the server to an untrusted network without a token and host/origin allowlists.** Full threat model and reporting policy: [SECURITY.md](SECURITY.md).

<details>
<summary><b>Environment variables (full reference)</b></summary>
<br/>

| Env var | Default | Purpose |
| --- | --- | --- |
| `ARSLAN_SECRET_KEY` | *(auto-generated in dev)* | Derives the Fernet key that encrypts stored BYOK secrets at rest. Dev: unset → auto-generated on the first boot, persisted to `~/.arslan/secret_key`, and reused thereafter; an explicit value always wins (a mismatch vs the persisted file logs a warning). The desktop app does the same and refuses to start if it cannot create or read the file. |
| `ARSLAN_SECRET_KEY_FILE` | `~/.arslan/secret_key` | Where the auto-generated secret persists — kept **outside** the data dir on purpose (backup = data dir **+** this file). Set **empty** to disable auto-generation entirely. Any dev entry point that loads server config (server, migration CLI, diagnostics) may mint it on first use; generation always prints one line saying where. |
| `ARSLAN_API_TOKEN` | *(empty)* | API/WS bearer token. **Empty in dev + localhost = no auth** (zero-friction local). For the desktop app and non-loopback binds a token is auto-generated on first run (see below). |
| `ARSLAN_DATA_DIR` | platform app-data dir | Where the DB, notes, and secrets live. Unset → macOS `~/Library/Application Support/Arslan`, Linux `~/.local/share/Arslan`, Windows `%APPDATA%/Arslan`. **This directory plus your secret are the backup unit** (see [Data & backup](#data--backup)). |
| `ARSLAN_ALLOWED_HOSTS` | localhost only | Comma-separated TrustedHost allowlist for a non-localhost dev bind. The desktop app ignores it. |
| `ARSLAN_ALLOWED_ORIGINS` | localhost only | Comma-separated CORS + WebSocket-Origin allowlist for a non-localhost dev bind. The desktop app ignores it and allows no other origin. |
| `ARSLAN_ALLOW_INSECURE_SECRETS` | *(off)* | Dev-only escape hatch: permits writing secrets under the public default key; ignored by the desktop app. **Never use for real keys.** |
| `ARSLAN_ALLOW_UNSANDBOXED_PY` | *(off)* | Dev-only escape hatch: lets generated Python run **without** a sandbox where none is available. Arbitrary code then runs with the server's privileges and network access; runs are marked `sandboxed=false` for audit. Only enable on a machine you fully trust. |

For prod / packaged (`ARSLAN_PACKAGED=1`) / non-loopback binds, if `ARSLAN_API_TOKEN` is empty the app **auto-generates** a token on first run, persists it to `<data_dir>/api_token` (owner-only), prints it once at boot, and lets you view/reset it in Settings.

</details>

<details>
<summary><b>Data &amp; backup</b></summary>
<br/>

The database, notes, encrypted provider credentials and durable outputs live under `ARSLAN_DATA_DIR` (unless paths were explicitly overridden). The per-install encryption salt is **inside the database**, not a separate active `crypto_salt` file. Stop Arslan before backup; use the checksummed backup/restore commands in [Recovery and execution contracts](docs/RELIABILITY.md). Restore targets a new directory and never overwrites the running app's data. Keep your encryption secret separately; access tokens can be re-created.

One deliberate exception: the secret itself lives **outside** that directory. If you never set `ARSLAN_SECRET_KEY` yourself, the dev auto-generated value sits at `~/.arslan/secret_key` — so a copied data dir alone can't decrypt your stored provider keys (lock and box travel separately). A complete backup is therefore **two pieces**: the data dir **and** the secret (your env value or that file).

</details>

## Status — honest about what's proven

**Pre-v1.** We'd rather under-claim than over-sell:

- **macOS 11+ on Apple Silicon only, for now.** The sandboxes are macOS seatbelt; elsewhere generated Python is refused, and a shell command asks first, unless the conversation is in “Full access”, then runs with no sandbox, marked as such.
- **Bring your own model key.** Arslan runs against your account; your provider bills you. Native tool transport is implemented and wire-tested for OpenAI-compatible, Anthropic and Gemini paths — that is not live certification of every model or endpoint.
- **Hands can't click at a screen position or drag yet.** A window on another desktop is reached by going there for a moment (while borrowing the front is on). A key typed in the ~50 ms while an app jumps forward goes to that app, and a large window (Notes with many notes) can take 10–20 seconds to read.
- **Arslan for iPhone is coming to the App Store.** The Mac side ships in 0.1.53.
- **Spending has a default limit, not a guarantee.** Each reply and each background task stops at $2 of model spend (Settings › Background), counting only models with a known price; keep a hard limit in your provider's billing dashboard.
- **“Ask only when risky” is the default again (0.1.64).** A command runs with no card unless a rule flags it, inside a default-deny sandbox whose only network is Arslan's own proxy. Only the MCP servers Arslan installs run in that sandbox; one you add by hand, or import from Claude Code or Codex, runs outside it. A scheduled task's own run runs, inside the sandbox, only the commands that mode would run with no card; the rest are refused and listed under the task on the Scheduled page.
- **Some commands are still read as another program's own (0.1.65).** A never-list (**forbid**) command started through a package runner, or through a program that starts commands and that Arslan doesn't list, can run with no card: inside the sandbox, and outside it after your click on its card or under “Full access”, and it can send data. The fix planned for 0.1.66 won't come: inside the sandbox macOS holds what such a command can do, except what it sends; [SECURITY.md](SECURITY.md) has the details.
- **A process a command leaves running can act after the command's checks (0.1.66).** For example, it can write a git hook into a bare repository in the work folder, as with Claude Code's sandbox. Arslan says on the step when a command leaves a process running; look at a repository's hooks and config before you use git there.
- APIs, schemas and defaults may change before v1.

## Community

- <img src="docs/assets/icons/bug.svg" width="14" height="14"> Found a bug or have an idea? [Open an issue](https://github.com/mirzatghayrat/arslan/issues).
- <img src="docs/assets/icons/heart-handshake.svg" width="14" height="14"> Want to help? Start with [CONTRIBUTING.md](CONTRIBUTING.md).
- <img src="docs/assets/icons/globe.svg" width="14" height="14"> The project site lives in [`docs/index.html`](docs/index.html) (served via GitHub Pages). The images in this README are captures of that site.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party dependency notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Icons: [Lucide](https://lucide.dev) (ISC).
## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party notices — including Hermes Agent (MIT) and agent-desktop (Apache-2.0, built into Arslan Hands from a fork that carries one change by Arslan) — are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Icons: [Lucide](https://lucide.dev) (ISC).

---

<div align="center">
<sub>If Arslan resonates with you, <a href="https://github.com/mirzatghayrat/arslan/stargazers">a <img src="docs/assets/icons/star.svg" width="12" height="12"> helps other people find it</a>.</sub>
</div>
