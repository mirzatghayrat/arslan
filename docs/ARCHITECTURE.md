# Arslan architecture

This document explains how Arslan is put together, enough to change it safely. It is the companion to [CONTRIBUTING.md](../CONTRIBUTING.md) (how to get set up and land a PR), the user-facing [README.md](../README.md) (what it is + quickstart), and [SECURITY.md](../SECURITY.md) (threat model). It reflects the code as of today (post S0/S1/S2 — safe-by-default auth, honesty guardrails, and a real two-tier evolution loop).

> The diagrams below are synthesized from an internal architecture knowledge base (not published with the open-source release) and re-drawn in English. They render natively on GitHub.

## What Arslan is

Arslan is a **local-first, BYOK (bring-your-own-key), multi-agent orchestrator**. You talk to **one main agent — "Arslan"** (the host/orchestrator). For each message Arslan either **answers it itself** (running built-in tools) or **delegates to a persona sub-agent** (a "spawn") that it can create, equip, and evolve. Everything runs on your machine, against your own LLM keys.

- **Backend** — FastAPI. A **WebSocket** channel carries the live conversation stream; **REST** (`/api/v1`) carries configuration and spawn/knowledge management. Async SQLAlchemy over a single **SQLite** file stores spawns, the roster, the knowledge base (FTS5), run records, and encrypted provider keys. (`server/`)
- **Frontend** — an AI-Studio-style React 19 + TypeScript + Vite single-page app. (`web/src/`)
- **The "shape" of the product** — talk → a self-evolving team of agents. A capability layer (built-in tools + an MCP client + `SKILL.md` skill packs) behind a single write gate; a kernel sandbox for generated code and commands; honesty guardrails; a visible "second brain"; and a two-tier evolution loop.

### Subsystems at a glance

| Subsystem | Lives in | Role |
| --- | --- | --- |
| Frontend | `web/src/` | AI-Studio SPA: conversation workbench, decision cards, spawn management, capability library, second brain, diagnosis/replay, settings |
| REST API | `server/api/` | `/api/v1` config + spawn/knowledge/runs/evolution CRUD |
| WebSocket layer | `server/ws/` | Conversation stream frames + accept-frame handling |
| Orchestrator core | `server/orchestrator/` | The Arslan host loop: route vs. answer vs. dispatch, native tool-calling |
| Capability layer | `server/registry/` | Three-library registry (Tools / MCP / Skills), executors, the single write gate |
| Services layer | `server/services/` | ~45 modules: BYOK routing, spawn services, evolution/eval, memory/distill |
| Data store | `server/db/` | SQLite schema, models, hand-wired boot migrations |
| External | (third-party) | BYOK LLM providers, MCP servers, GitHub, web-search providers |

```mermaid
graph LR
    frontend["Web frontend · AI Studio<br/>web/src/"]
    rest-api["REST API<br/>server/api/"]
    ws-layer["WebSocket layer<br/>server/ws/"]
    orchestrator["Orchestrator core · Arslan<br/>server/orchestrator/"]
    capability-layer["Capability layer<br/>server/registry/"]
    services["Services layer<br/>server/services/"]
    data-store["SQLite data store<br/>server/db/"]
    external["External integrations<br/>LLM · MCP · GitHub"]

    frontend -->|"WebSocket conversation stream"| ws-layer
    frontend -->|"REST config / spawn CRUD"| rest-api
    ws-layer -->|"handle_user_message"| orchestrator
    orchestrator -->|"resolve + run tools"| capability-layer
    orchestrator -->|"dispatch / distill / evaluate"| services
    orchestrator -->|"roster / phase / memory"| data-store
    capability-layer -->|"web_search / MCP / shell"| external
    services -->|"multi-model BYOK routing"| external
    services -->|"read / write"| data-store
    rest-api -->|"read / write"| data-store

    classDef entry fill:#89b4fa,stroke:#89b4fa,color:#1e1e2e
    classDef external fill:#585b70,stroke:#585b70,color:#cdd6f4
    classDef store fill:#a6e3a1,stroke:#a6e3a1,color:#1e1e2e
    class ws-layer entry
    class external external
    class data-store store
```

*Figure 1 — Overall architecture. The frontend drives two channels (WS for the conversation stream, REST for config). The orchestrator core is the hub; it runs tools through the capability layer, calls services, and reads/writes the SQLite store.*

## Request lifecycle

A single user message travels end-to-end like this: **WS entry → router classifies (doer-first) → answer it directly, or route to the boundary decision → native tool-calling runs tools / dispatches a spawn → reply streams token-by-token with decision cards → if the work lands in a spawn's domain, it is distilled into that spawn's knowledge in the background.**

```mermaid
graph LR
    user-msg["User message<br/>WS /ws/arslan/main"]
    router-stage["Router classify<br/>router.route"]
    answer-path["Answer path<br/>_handle_answer → run_native"]
    route-path["Route path<br/>_handle_route boundary"]
    tools["Tool execution<br/>executors + gate + wrap_external"]
    spawn-dispatch["Dispatch spawn<br/>dispatcher → spawn_loop"]
    reply["Reply stream + cards<br/>stream + propose_*"]
    distill["Background distill<br/>distill · dual-track growth"]

    user-msg -->|"handle_user_message"| router-stage
    router-stage -->|"answer (strong default)"| answer-path
    router-stage -->|"route (trusted + in-domain)"| route-path
    answer-path -->|"tool_calls"| tools
    route-path -->|"named / @ → direct dispatch"| spawn-dispatch
    route-path -->|"inferred → self + trusted chip"| answer-path
    spawn-dispatch -->|"spawn runs tools"| tools
    answer-path -->|"reveal token-by-token"| reply
    spawn-dispatch -->|"spawn output"| reply
    answer-path -.->|"output lands in a spawn's domain"| distill
    classDef entry fill:#89b4fa,stroke:#89b4fa,color:#1e1e2e
    class user-msg entry
```

*Figure 2 — Request lifecycle.*

Stage by stage:

1. **WS entry** (`server/ws/arslan.py`) — the browser connects to `ws://…/ws/arslan/main` and sends a `user_message`. `handle_user_message` drives the turn.
2. **Router** (`server/orchestrator/router.py`) — one structured JSON decision: `answer` / `route` / `suggest_create` / `clarify` / `suggest_update`. The bias is **doer-first**: if Arslan can do it itself, it returns `answer`. Hallucinated `spawn_id`s are validated and, if bogus, downgraded to `answer`.
3. **Answer path** (`arslan._handle_answer` → `tool_loop.run_native`) — Arslan runs a **native tool-calling loop** using built-in tools (`web_search`, `web_extract`, `render_chart`, shell, …), revealing the reply token-by-token, and returns the produced text for dual-track growth.
4. **Route path** (`arslan._handle_route`) — only fires for **trusted + in-domain** work. A named/`@`-mentioned spawn is dispatched directly (`dispatch_routed`); pure inference stays **doer-first** (Arslan does it, only floating a `propose_invite` chip for a trusted spawn); a non-roster member triggers an invite card first.
5. **Dispatch** (`dispatcher.dispatch` → `spawn_loop.run`) — injects the spawn's skill "technique block" + its wired tools, runs one `run_native` pass, records a `Run`, and handles escalation.
6. **Reply** — `stream_start` → `stream_chunk`(s) → `stream_end`, plus decision cards (`propose_invite` / staffing / `suggest_create` / `suggest_update` / `run_command` confirm). Ignoring a card and sending a new message **implicitly dismisses it**.
7. **Background distill** — when Arslan itself handled work that belongs to a spawn's domain, `distill_from_signals` distills it into that spawn's `memory_facts` (non-blocking, dual-track growth); meta-conclusions surface as `UserFact`s that feed routing.

**Invariants (request lifecycle):** tool results are always passed through `wrap_external` and treated as **untrusted data** (prompt-injection defense); `router` only chooses `route` when trusted + in-domain, otherwise it degrades to `answer`; unacknowledged `propose_*` cards are implicitly dismissed by the next message.

## Orchestrator core

**What it does.** The Arslan host loop decides *do it myself vs. delegate*, runs tools, and stitches the finished product. Files in `server/orchestrator/`.

```mermaid
graph LR
    arslan-host["Arslan host loop<br/>server/orchestrator/arslan.py"]
    router["Router classify<br/>server/orchestrator/router.py"]
    boundary["Boundary · doer-first<br/>arslan.py _handle_route"]
    tool-loop["Tool loop (native)<br/>server/orchestrator/tool_loop.py"]
    spawn-loop["Spawn loop<br/>server/orchestrator/spawn_loop.py"]
    dispatcher["Dispatcher<br/>server/orchestrator/dispatcher.py"]

    arslan-host -->|"stage-1 structured classify"| router
    router -->|"answer → do it myself"| tool-loop
    router -->|"route → boundary decision"| boundary
    boundary -->|"named / house-rule → direct dispatch"| dispatcher
    boundary -->|"inferred → self + trusted chip"| tool-loop
    dispatcher -->|"inject technique + assign"| spawn-loop
    spawn-loop -->|"shares the same loop"| tool-loop
    tool-loop -->|"tool_calls / escalate"| dispatcher
    classDef entry fill:#89b4fa,stroke:#89b4fa,color:#1e1e2e
    class arslan-host entry
```

*Figure 3 — Orchestrator core.*

**Key files & invariants:**

- `router.py` — two-stage routing; a single structured JSON decision with a doer-first bias.
- `tool_loop.py` — the **native tool-calling reliability kernel** (`run_native`). If the model returns `tool_calls`, they run (through the gate / confirm / `wrap_external`) and free-form `content` is treated as a *note, never the answer*; with no tool calls, `content` *is* the answer. It also enforces timeout+retry, a search-convergence cap (`_SEARCH_CAP`), a `_synthesize_from_findings` fallback, and a deferral-stub length gate (`_is_deferral_stub`). These exist to cure three failure modes: **narration-as-answer, data leakage, and empty-handedness.**
- `spawn_loop.py` — a dispatched spawn shares the *same* `run_native` kernel.
- `dispatcher.py` — injects technique + wired tools, records the run, handles escalation.

## Capability layer

**What it does.** A single, tiered registry of everything an agent can do, behind one write gate. Files in `server/registry/` (plus MCP + shell services it delegates to).

```mermaid
graph LR
    registry["Three-library registry + hard gate<br/>server/registry/service.py"]
    executors["Tool executors<br/>server/registry/executors.py"]
    mcp-client["MCP client<br/>server/services/mcp_service.py"]
    shell-sandbox["Shell sandbox<br/>server/services/command_sandbox.py"]

    registry -->|"resolve_executor dispatch"| executors
    registry -->|"mcp_ prefix → proxy executor"| mcp-client
    executors -->|"run_command"| shell-sandbox
```

*Figure 4 — Capability layer.*

- **Three libraries** — Tools, Toolsets, and SkillPacks, plus per-spawn `spawn_capabilities`, all in `server/registry/service.py`.
- **Capability tiers** — `safe_menu` lists only **safe + functional** capabilities. (The spawn write gate `assert_assignable` and `wired_tools_for_spawn` went with the expert era, v0.1.63 and v0.1.64.)
- **Built-in executors** (`server/registry/executors.py`) — `web_search`, `web_extract`, `render_chart`, `deck`, `run_python`, `run_command`, `create_skill`, `list_my_capabilities`, plus an MCP proxy executor (dispatched by the `mcp_` name prefix).
- **Tier isolation invariant** — **orchestrator-tier** capabilities (e.g. `run_command`) are held **implicitly by Arslan only**; a spawn can never be granted one. MCP is **off by default**; the terminal is on unless switched off in Settings.

## Sandbox, security & the command surface

Generated code and shell commands are the most dangerous machinery Arslan runs, so they get their own hardened surface. Files: `server/services/terminal_policy.py`, `shell_text.py`, `command_sandbox.py`, `command_policy.py`.

```mermaid
graph LR
    run-command["run_command tool<br/>RunCommandExecutor"]
    policy["Policy gate<br/>command_policy validate/classify"]
    confirm["Confirm card<br/>RunCommandCard (per command)"]
    local-path["Local command<br/>command_sandbox network-denied tmp"]

    run-command -->|"validate + risk grade"| policy
    policy -->|"high-risk → confirm card"| confirm
    policy -->|"local git / ffmpeg / pandoc"| local-path
    classDef entry fill:#89b4fa,stroke:#89b4fa,color:#1e1e2e
    class run-command entry
```

*Figure 5 — Command surface.*

**Invariants (command surface; see also `SECURITY.md`):**

- Three layers (S2a-2).
  - A few commands are never run (sudo, wiping disks, reading keychain passwords).
  - Risky kinds (deleting outside the working folder, sending, uploading, pushing, controlling other apps, login items) show a card each time.
  - The conversation's mode decides the rest (v0.1.64, S5a: `default_permission_mode` for new conversations, shown as "Mode for new conversations"; `plan`, `ask`, `ask_risky`, `full_access`, labelled "Plan", "Ask every step", "Ask only when risky", "Full access"; since v0.1.67 the window offers all but `ask`, which the server and its API keep). Unset reads `ask_risky`; any other value that isn't a mode reads `ask`. Migration 0098 replaced the old `shell_confirm_policy` setting.
  - Under `ask_risky` (the default) everything else runs in the macOS seatbelt sandbox without a card. A card stays for leaving the sandbox, a named rule, and an unread command when the working folder is home or holds it.
  - `ask_risky` falls back to `ask` when the sandbox is off or can't start, or when the working folder is home or holds it (`permissions._fallback`; a check that fails counts as its fallback). "Can't start" is a definite answer of the start test (`command_sandbox._Asking`: one thread, from the server's start, again until the sandbox started). An open answer counts as yes, and a command whose `sandbox-exec` ends before its shell began comes back as `sandbox_not_started`. When no undo checkpoint can be saved the mode holds and the window shows one notice instead (`Mode.undo_off`, #1266 row 3).
  - An unread command (S2a-3: its only rule is that Arslan can't read it) runs offline in the sandbox with no card. It gets a card instead when the working folder is home or holds it (not under `full_access`, v0.1.66-beta.4 T3: there it runs in the sandbox with no card), when it would run outside the sandbox, or when the model asks for the network for it where sites can't be judged.
  - Leaving the sandbox is per call (v0.1.66-beta.4, D2): the outside card answers for that command only; a conversation grant stored before is ignored.
  - Under `ask` every new command asks first. `plan` refuses commands until Start. Under `full_access` a command with no once-only rule (read as running outside) that writes nothing run-later goes ahead with no card, outside the sandbox too.
  - Limit: a command another program runs from one of its own options is not always recognized; the S2a-3 interim asks for the known forms, and precise reading comes later. Under `full_access` an unrecognized one can go ahead with no card.
  - Either way it runs in the sandbox: since SBX-3 (v0.1.64) a default-deny profile on SBX-2's base (`sandbox_profile.default_deny_profile`). It writes only the working folder, its run's temp and caches; it can't read ~/.ssh, the keychain, other apps' data or Arslan's data; it reaches only the listed macOS services and sockets and sends no Apple Events. Online it may listen on IP (#1266, as Claude Code's `allowLocalBinding`; seatbelt can't hold that to loopback, so a wildcard bind may be reachable from the LAN and over IPv6, and whoever connects in gets what it serves without the proxy judging it); offline it can't. Not on a port Arslan itself talks to on this Mac (its own, a system proxy's, the sandbox proxy's, a loopback model, remote MCP or SearXNG endpoint's: `arslan.llm.locality.local_ports`), since macOS lets a listener take a port another program holds; a sandbox started before Arslan knew the port keeps what it had.
  - Online it reaches the network only through `sandbox_proxy` (SBX-6: public destinations) plus loopback for dev servers, never Arslan's own ports or a system proxy's, with no DNS inside.
  - After the turn reads outside content, in the sandbox the proxy refuses a site or address that appeared only in that content (NET-a, `net_policy`) and asks once per conversation for a site it refused; outside the sandbox the network is cut unless the user allows it, this time only. Since v0.1.69 that cut holds what macOS or another program would do for the command too: the offline outside profile is an allow list (`command_sandbox._network_off`), the online one is unchanged.
  - Where the sandbox is off or can't start, `ask_risky` falls back to `ask`, so a command needs a click (an "In this conversation" answer covers only that exact text again), then runs under the minimal outside profile, or with no sandbox where seatbelt can't start. Only `full_access` runs it with no card.
  - Leaving the sandbox needs a click too (which can cover the rest of the conversation), except under `full_access`.
  - A scheduled task's own run (ASK1-b) runs only what `ask_risky` runs with no card (`full_access` is no wider there), in the sandbox, in Arslan's own folder; the rest is refused and listed. The heartbeat runs no command.
- **`run_python` fails closed** where the kernel sandbox is unavailable (non-macOS). The dev-only escape hatch `ARSLAN_ALLOW_UNSANDBOXED_PY=1` runs generated Python with the server's full privileges and network — runs are marked `sandboxed=false` for audit. See [SECURITY.md](../SECURITY.md).

## Services layer

~45 modules in `server/services/`. The most load-bearing groups:

```mermaid
graph LR
    llm-factory["Multi-model BYOK<br/>llm_factory + provider_config"]
    spawn-svc["Spawn services<br/>spawn_service/drafter/trust/match"]
    eval-evolution["Evolution · eval<br/>evolution_loop/evaluator/compare_judge"]
    memory-distill["Memory · knowledge<br/>distill_service/ingest/knowledge"]

    spawn-svc -->|"role routing picks adapter"| llm-factory
    eval-evolution -->|"judge calls model"| llm-factory
    memory-distill -->|"distill calls model"| llm-factory
```

*Figure 6 — Services layer (LLM factory is the shared model access point).*

### Multi-LLM BYOK routing

`llm_factory.py` + `provider_config_service`. `build_adapter(role)` picks a provider by **role** (`router` / `worker` / `judge` / `synthesis`) with a **quality-first primary** and multiple keys. Keys are encrypted at rest in `provider_configs`. Supports OpenAI-compatible providers (e.g. DeepSeek) and native Gemini. **The shipped product bakes no keys** — BYOK, zero secrets in the repo.

### Spawn services

`spawn_service` (create/store/emit skill-pack), `spawn_drafter` (PM-style `create`).

### Second brain (memory & knowledge)

`distill_service` (session distillation, `distill_from_signals`, meta-knowledge upflow via `distill_meta_upflow`), `ingest` (PDF / docx / URL / OCR ingestion), `knowledge` (FTS5 task-scoped retrieval injected into runs), plus `curator` (retire dead skills), `titler`. The brain has **materials / learnings / a profile + `[[wiki-link]]` notes**, retrieved with hybrid FTS5 + embeddings and browsable as an Obsidian-style force-directed graph in the UI.

### Evolution & evaluation

`evaluator` (a **4-dimension LLM judge**), `compare_judge` (A/B), `run_eval_service`, `evolution_loop`/`service`, `skill_forge`/`optimizer` (frozen SkillOpt optimizer), `github_eval`. The loop is two-tier:

- **Tier 1** — online instruction-suffix refinement (rule-level).
- **Tier 2** — offline, **bounded** capability edits, with **position-bias elimination** in judging and a **human "promote" gate** — no change ships itself. Promotions land in the UI's evolution inbox as reviewable line-diffs.

> **Status honesty (matches [README.md](../README.md#status)):** the two-tier loop works but is **not yet claimed as fully proven** — treat it as maturing, not finished.

## WebSocket layer

`server/ws/` — `arslan.py` (main orchestration socket), `chat.py`, `sandbox.py`. It carries the conversation-stream frames (`stream_start` / `stream_chunk` / `stream_end`, `tool_call` / `result`, routing decisions, `propose_*` cards, roster events) and processes inbound accept frames (`roster_invite` / `dismiss` / `confirm_update`, etc.). The WS handshake enforces the same auth + Origin checks as REST (see below).

## REST API

`server/api/`, all under the `/api/v1` prefix: `spawns`, `settings`, `mcp`, `runs`, `evolution`, `facts`, `registry`, `create`, `seeds`, `templates`, `health`. Anything that is not the live conversation stream goes here — the frontend reads/writes config and spawn state over REST.

## Data store & data model

**SQLite, one file.** `server/db/` holds `models.py` (SQLAlchemy models), `session.py` (`AsyncSessionLocal`, async engine), and `migrations/`. Access is async via `sqlite+aiosqlite`.

**Notable tables:** `spawns`, `spawn_capabilities`, `roster`, `spawn_phase`, `knowledge_chunks` + FTS5, `user_facts`, `arslan_messages`, `arslan_summaries`, `runs` / `run_evaluations`, `evolution_proposals`, `conversation_events`, `notes` (+ `notes_fts`), `provider_configs` (encrypted keys), `mcp_servers`.

**Key data-model facts to keep in mind before you change schema:**

- **The data directory is the unit of truth; a complete backup is TWO pieces.** The DB, your notes, the encrypted secrets, `crypto_salt`, and `api_token` all live under `ARSLAN_DATA_DIR` (or the platform app-data dir). Back it up / restore it **as a whole** — losing `crypto_salt` makes PBKDF2-encrypted BYOK secrets undecryptable even with the right `ARSLAN_SECRET_KEY`. The secret itself deliberately lives **outside** the data dir (explicit env value, or the dev auto-generated `~/.arslan/secret_key`), so back up the data directory **plus** that secret.
- **There is no `Conversation` entity.** `conversation_id` is just a **string** threaded through messages/events; there is no conversations table to join.
- **Migrations run through a versioned runner at boot, not `alembic upgrade`.** Each schema change is a `server/db/migrations/versions/_00NN_name.py` file exposing an **idempotent** `upgrade_sync(connection)` (guarded with `PRAGMA table_info(...)` + `exec_driver_sql`). The ordered registry `server/db/migrations/runner.py::MIGRATIONS` is the single source of truth; `apply_pending` records applied ids in a `schema_version` ledger and runs only the pending tail. Boot calls it in `server/main.py`'s `lifespan()` — `Base.metadata.create_all` first, then `await conn.run_sync(runner.apply_pending)`, in one transaction — and the same runner is a CLI (`python -m server.db.migrations.runner`) for packaged/ops upgrades. A version file **not** registered in `MIGRATIONS` never runs, and a completeness test fails CI to catch it. (alembic was removed — the runner is the operative mechanism; see [CONTRIBUTING.md](../CONTRIBUTING.md#versioned-migrations).)

## External integrations

Third-party, outside the repo: BYOK LLM providers (OpenAI-compatible / DeepSeek, native Gemini), MCP servers (GitHub / Memory / Fetch / Notion, launched as **stdio subprocesses** you configure), GitHub (from `git`/`gh` commands), and web-search providers.

## Cross-cutting invariants

Reliability and safety here rest on a handful of load-bearing rules. Preserve them; don't weaken one without a design discussion.

- **Capability tiers.** `safe_menu` offers only safe + functional capabilities; MCP off by default; **orchestrator-tier is Arslan-only**.
- **Untrusted tool output.** Every tool result goes through `wrap_external` and is treated as untrusted data.
- **The Python sandbox fails closed.** No kernel sandbox → `run_python` refuses to run (the macOS seatbelt is the only kernel sandbox today). Terminal commands don't fail closed (a sub-session's and a scheduled task's do): without the sandbox `ask_risky` falls back to `ask`, so a command needs a click (an "In this conversation" answer covers only that exact text again), and only `full_access` runs it with no card; it then runs unsandboxed and is marked so (see [Sandbox, security & the command surface](#sandbox-security--the-command-surface)).
- **Honesty guardrails.** The framework intercepts fabricated "I already did that" claims (`promise_guard`, two-level) and keeps self-reporting tied to what actually ran. Router/synthesis lean on an LLM and can be flaky, so framework floors (timeout+retry, search-convergence cap, findings-digest floor, deferral-stub gate) guarantee it **never returns empty-handed and never leaks**.
- **Evolution is human-gated.** Tier-2 edits are bounded, position-bias-corrected, and only ship on an explicit human promote.
- **Safe-by-default auth.** Dev + localhost is unauthenticated on purpose; `prod` / packaged / non-loopback binds require a bearer token (auto-minted if unset), and cross-site requests are blocked by TrustedHost + CORS + WebSocket-Origin checks. See [SECURITY.md](../SECURITY.md).

## Where to read more

- [CONTRIBUTING.md](../CONTRIBUTING.md) — dev setup, the exact checks CI runs, conventions, PR flow.
- [README.md](../README.md) — product overview, quickstart, environment variables, status.
- [SECURITY.md](../SECURITY.md) — full threat model, known boundaries, and vulnerability reporting.
- Design specs, implementation plans and the architecture knowledge base these diagrams are drawn from are **internal research records and are not published with the open-source release**.
