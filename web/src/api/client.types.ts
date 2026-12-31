import type { AttachedFile, HtmlArtifact, MessageAttachment } from "../types";

export interface RegistryTool { key: string; description: string; tier: string; status: string; }
export interface RegistryToolset {
  key: string; name: string; description: string; tier: string; status: string;
  name_key?: string | null; description_key?: string | null;
  assignable: boolean; tools: RegistryTool[];
  /** P0-1 决定①b: run-time degradation (e.g. run_python running UNSANDBOXED via the escape
   * valve). When true, the capability page badges the toolset with `warning`. */
  degraded?: boolean; warning?: string | null; warning_code?: string | null;
}
export interface RegistrySkill {
  key: string; name: string; category: string; description: string;
  name_key?: string | null; description_key?: string | null;
  tier: string; status: string; assignable: boolean;
  /** PC-4: honest sandbox-compatibility class — "full" | "partial" | "text". */
  compatibility?: "full" | "partial" | "text";
}
export interface RegistryCatalog { toolsets: RegistryToolset[]; skills: RegistrySkill[]; }

/** PC-5 per-skill health report (POST /registry/skills/{key}/health). Mirrors the PB-4
 * MCP health shape: a structured storage/scripts/references breakdown + an honest roll-up.
 * `sandbox_available` is the read-only backend probe — a script is never "runnable" when
 * it is false. */
export interface SkillHealth {
  key: string;
  status: "ok" | "degraded";
  ok: boolean;
  sandbox_available: boolean;
  sandbox_backend: string;
  compatibility?: "full" | "partial" | "text";
  storage: {
    ok: boolean;
    body_present: boolean;
    declared_scripts: string[];
    declared_references: string[];
    disk_scripts: string[];
    disk_references: string[];
    missing: string[];
    orphaned: string[];
  };
  scripts: Array<{ name: string; runnable: boolean; reason: string }>;
  references: Array<{ name: string; readable: boolean; reason: string }>;
  timed_out?: boolean;
  error?: string;
}

/* ── S3-M3 cost visibility ─────────────────────────────────────────────────────
 * Honesty invariant (backend server/api/usage.py): usd is null whenever the cost
 * can't be known — unknown-price model or estimated tokens. $0 is reserved for
 * genuinely free (local) models; the UI must never render null as $0. */

/** Per-turn usage riding a terminal stream_end frame (backend _usage_frame).
 *  Only the /ws/arslan channel carries it — the direct spawn-chat channel's
 *  stream_end (protocol.stream_end) stays usage-free; its tokens are ledgered
 *  server-side under scope "direct_chat" instead. */
export interface StreamUsage {
  tokens_in: number | null;
  tokens_out: number | null;
  tokens_total: number;
  estimated: boolean;
  usd: number | null;
  /** Which model(s) answered this turn, busiest first. Empty when none ran.
   *  More than one entry means the turn used more than one model — the event that
   *  must not be silent now that per-task slots can route work elsewhere. */
  /** OPTIONAL on purpose: a frame recorded before this shipped genuinely does not
   *  carry it, and declaring it required would be the type asserting something
   *  about the wire that is not true. */
  models?: { model: string; provider: string | null }[];
  /** 0.1.58: how many model calls the turn made (why a short answer carries a large input). */
  calls?: number;
  /** 0.1.58 §6: the last call's input tokens — how full the context is (the composer's ring).
   *  0.1.63 K3: the whole input, cache reads and writes included. */
  last_input?: number | null;
  /** 0.1.63 K3: input tokens read from the provider's cache this turn; null when it reported none. */
  cache_read?: number | null;
  /** 0.1.63 K3: the turn's whole input (on Claude, uncached + cache read + cache write). */
  input_total?: number | null;
  /** 0.1.63 K4b: what the last request was made of, estimated by the server (the ring's breakdown;
   *  its total stays last_input). Null when no request was measured. */
  context_parts?: ContextParts | null;
}

/** 0.1.63 K4b: estimated tokens of each part of a request. */
export interface ContextParts {
  system: number;
  tools: number;
  context: number;
  history: number;
  turn: number;
}

import type { ChangeBy } from "../components/changes/ChangeTie";

/** One path the undo sheet lists. */
export interface ListedChange {
  folder: string; path: string; kind: "made" | "edited" | "deleted"; by: ChangeBy;
  /** A change of several paths (a move, the repository): one tick, back whole or not at all. */
  unit?: string; unit_kind?: "repository" | "move" | "unsorted";
  /** A large folder made during the turn (a fresh clone), one row: `path` is `dir/`, `count` its new files. */
  count?: number;
}

/** 0.1.58 §1: GET /runs/{id}/process. */
/** 0.1.63 S3: what undoing a turn covers (GET /runs/{id}/checkpoint); S3b adds the conversation. */
export interface RunCheckpoint {
  exists: boolean;
  changed?: number;
  created?: number;
  /** Whether any of the turn's folders was saved; without one there are no files to undo. Older servers omit it. */
  saved?: boolean;
  /** `wrote`: the turn may have written into it, as far as its record tells. */
  skipped?: { path: string; reason: string; wrote?: boolean }[];
  excluded?: string[];
  later?: number[];
  /** #1258: how many of `later` ran in another conversation (a scheduled task's included). */
  later_elsewhere?: number;
  running?: boolean;
  restored_at?: number | null;
  /** When the saved copy goes (UTC, no zone: lib/localeFormatting reads it so). */
  expires_at?: string;
  /** What the undo can't bring back, by why, names only, cut and counted as `listed` is. `secret`: secret-shaped files
   *  that changed or were deleted (never copied); `maybe`: the record can't tell whether they did; `other`: couldn't be
   *  read or copied; `unreadable`: couldn't be read when the folder was saved. `gone`: deleted, or else changed; absent
   *  when the record doesn't tell. */
  unsaved?: Record<"secret" | "maybe" | "other" | "unreadable", { folder: string; path: string; gone?: boolean }[]>;
  unsaved_counts?: Record<"secret" | "maybe" | "other" | "unreadable", number>;
  /** What else the sheet names, cut and counted as `listed` is. Files with no saved copy that have another name now,
   *  `from` the old one, which an undo leaves: `renamed`, unchanged, and `maybe`, changed too. `over`: saved files that
   *  not only Arslan's own tools changed; the older version goes back and this one to the Trash (`later`: a later
   *  run's; `waits`: only once it is ticked, or `tick`, the path of the box that does it, so not counted). */
  kept?: Record<"renamed" | "maybe" | "over",
    { folder: string; path: string; from: string | null; later?: boolean; waits?: boolean; tick?: string }[]>;
  kept_counts?: Record<"renamed" | "maybe" | "over", number>;
  /** What the delete tool moved to the Trash, in this turn and in the later ones that go back with it. */
  to_trash?: TrashedItem[];
  /** v0.1.69: commands of what goes back that still run. The undo stops those it is sent (by `id`) first, and refuses
   *  (`commands`) while another one runs. */
  commands?: { id: string; command: string }[];
  conversation: boolean;
  /** Why the conversation can't be undone: none | job | not_own_turn | already | summarised | running | finishing. */
  reason: string | null;
  /** The newest message the undo would take back: sent with it, so it is held to what was shown. */
  last_message_id?: number;
  messages_after?: number;
  later_turns?: number;
  facts?: number;
  /** D1 (2026-12-12): `changed`/`created` count what "Undo this turn" puts back by default: what the turn certainly
   *  changed. `listed` names the paths by group (at most 200 rows of each; `counts` has the totals), each row one tick, a
   *  move or `.git` one row with its `unit`, a large new folder one row (`dir/`, `count`). `legacy`: recorded before
   *  v0.1.66 (no list, undo takes all). `new`: new files that aren't as Arslan's file tools left them; they can't be
   *  ticked, the server refuses them too. Older servers list them under `changed`. */
  legacy?: boolean;
  /** v0.1.66: an earlier undo of this turn left some paths; the counts and lists are what's still undoable. */
  partly?: boolean;
  listed?: Record<"certain" | "changed", ListedChange[]> & { new?: ListedChange[] };
  counts?: Record<"certain" | "changed", number> & { new?: number };
}

/** POST /runs/{id}/checkpoint/restore {what: "conversation" | "both"}: `history` is the conversation now. */
export interface TurnUndone {
  conversation?: { conversation_id: string; messages: number; later_turns: number; facts: number;
    history: ArslanHistoryRow[] };
  files?: { later: number[]; runs?: UndoneRun[] };
  /** what "files" alone answers: the runs put back, each with `trash` (path → its version's name in the Trash). */
  runs?: UndoneRun[];
}

/** One item the delete tool moved to the Trash, by its whole path. `in_trash`: whether it is there now. `undo`: how much of it
 *  the saved copy brings back; "older": an earlier version of it, and the newest is in the Trash. */
export interface TrashedItem { path: string; trash: string; is_folder: boolean; at: string;
  in_trash: "there" | "gone" | "unknown"; undo: "whole" | "older" | "part" | "none" }

/** v0.1.66: one run an undo put back. `trash`: every version it moved to the Trash, by its name there. */
export interface UndoneRun { run_id: number; trash?: Record<string, string>; left?: string[]; failed?: string[];
  /** a version that couldn't come back: its place in the Trash */
  in_trash?: Record<string, string>; unconfirmed?: Record<string, string>; no_trash?: string[];
  git?: string | null;
  restored?: string[]; trashed?: string[];
  /** left as they are: changed since the run; not in the saved copy; one change that goes back whole or not at all */
  user_changed?: string[]; not_saved?: string[];
  /** those of `not_saved` that the turn deleted */
  gone?: string[];
  /** left, because it is (`renamed`) or may be the only copy of `from`, which wasn't saved */
  held?: { path: string; from: string; renamed: boolean }[];
  /** those of `user_changed` whose version from before the run is still saved: another undo can bring it back */
  again?: string[];
  /** a version in the Trash (by its name there) that may be the only copy of a file that wasn't saved */
  only_copy?: Record<string, string | null>;
  /** what the delete tool moved in it */
  to_trash?: TrashedItem[];
  kept_whole?: { paths: string[]; changed_since: string[]; copy_changed: string[] }[] }

/** INB7-c3: what one run changed, as Progress reads it. `state`: running (not ended), finishing (ended, not recorded yet), kept
 *  (`paths` an undo can still take back), none (nothing to list), expired (its copy is gone), not_saved (no folder could be saved)
 *  or interrupted (ended while no process held it, so it will never be recorded). */
export interface RunChangesOut {
  state: "running" | "finishing" | "interrupted" | "kept" | "none" | "expired" | "not_saved";
  undone: boolean;
  /** HR-2b: `ci`, a CI file (it runs on the CI service after a push). */
  paths: { folder: string; path: string; kind: "made" | "edited" | "deleted"; ci?: boolean; by?: ChangeBy; undone?: boolean }[];
  /** v0.1.66: recorded before v0.1.66: `paths` is everything that changed in the folder while the run went. */
  legacy?: boolean;
  conversation_id: string;
}

export interface RunProcessOut extends Partial<ProcessSummary> {
  run_id: number;
  status: string;
  /** v0.1.66: how the run ended (phone_reads.run_state). Older backends omit it. */
  ended?: "working" | "done" | "stopped" | "failed";
  /** INB7-b: when the run started and ended (UTC, "Z"); ended_at is null while it runs. Older backends omit both. */
  started_at?: string | null;
  ended_at?: string | null;
  /** INB7-c3: the run's conversation, whose changes the inspector reads. Older backends omit it. */
  conversation_id?: string;
  entries: {
    kind: "note" | "tool";
    text?: string;
    tool?: string;
    ok?: boolean;
    ms?: number | null;
    /** INB7-b: when the step started (UTC, "Z"); null for a step recorded before steps kept their time. */
    at?: string | null;
    args_summary?: string;
    summary?: string;
    /** RL1: refused before it ran, with the refusal's code. Older backends omit it. */
    refused?: string;
    /** v0.1.66: a command's own run time and the time its step waited for a click (only with its `ran` window). */
    run_ms?: number;
    /** v0.1.66 reply area: Arslan's serial for this call (run_trace), the key of the step's row. Older runs omit it. */
    call?: number;
    wait_ms?: number;
    detail?: { view: string; error?: string | null; [key: string]: unknown };
    raw?: { args: string; result: string };
  }[];
}

/** 0.1.58 §1: a reply's footer row — steps, how many did not work, time, usage. */
export interface ProcessSummary {
  steps: number;
  failed: number;
  ms: number | null;
  /** v0.1.66: the turn kept a plan (update_plan), so its reply opens with the plan card showing. */
  plan?: boolean;
  usage?: StreamUsage | null;
  /** v0.1.66 reply area: each tool the turn used, once, in order of first use (the pill's icons); and how many of
   *  its failed steps the sandbox stopped (named apart: "1 步被沙盒拦下"). Older backends omit both. */
  tools?: { tool: string; failed: boolean; sandbox: boolean }[];
  sandboxed?: number;
  /** v0.1.69: the turn's commands that still run, or were stopped before they ended by themselves. */
  commands?: UnfinishedCommand[];
}

/** v0.1.69 (slow commands, rule 6): a command its turn's reply can't be complete without (server
 *  `background_tasks.fact`): what the app's own line under the reply says, from what the server stored. */
export interface UnfinishedCommand {
  id: string;
  command: string;
  state: "running" | BackgroundEnd["state"];
  stopped_by: BackgroundEnd["stopped_by"];
  exit_code: null;
  /** Seconds since the epoch. */
  started: number;
  /** null: it still runs, or nobody saw when it ended. */
  ran_s: number | null;
  /** A capability being added, not a command. */
  adding?: boolean;
}

/** One scope's slice of a conversation's cumulative usage (spawn/answer/router/…). */
export interface ScopeUsage {
  scope: string;
  tokens_total: number;
  usd: number | null;
}

/** GET /conversations/{id}/usage — cumulative usage for ONE conversation.
 *  usd_total is null when NOTHING was priceable (unknown ≠ free); usd_partial
 *  says some tokens carry no USD figure. */
export interface ConversationUsage {
  tokens_total: number;
  usd_total: number | null;
  usd_partial: boolean;
  estimated_any: boolean;
  by_scope: ScopeUsage[];
}

/** When a task runs, as it is stored: on a task's row and on the card that asks for one (`lib/scheduleWords` words it). */
export interface ScheduleParts {
  schedule_kind: "interval" | "cron" | "once" | string;
  interval_s: number | null;
  cron: string | null;
  /** A cron line that is one time of day on some days of the week: the days, Monday first, in cron's numbers (0 = Sunday; all
   *  seven: every day), and "HH:MM" on this Mac's clock. Null: only the line itself says it. */
  cron_days: number[] | null;
  cron_time: string | null;
  /** Once: its instant, UTC. */
  run_at: string | null;
  next_due_at: string | null;
}

/** One row of GET /scheduled-tasks (S3-M4). Mirrors ScheduledTaskOut. */
export interface ScheduledTaskDto extends ScheduleParts {
  id: number;
  name: string;
  prompt: string;
  spawn_id: number | null;
  /** Joined display name; null when the spawn was deleted. */
  spawn_name: string | null;
  conversation_id: string | null;
  enabled: boolean;
  /** Once: where it stands; a finished one is no pause (resume refuses it, a new `run_at` makes it wait again). Null: it repeats. */
  once_state: "waiting" | "running" | "finished" | "paused" | null;
  /** Once, finished: since when. How it went is `last_outcome`. */
  finished_at: string | null;
  /** Once: its run began more than five minutes after its time (the Mac slept, or Arslan was closed). */
  ran_late: boolean;
  last_fired_at: string | null;
  consecutive_failures: number;
  /** Non-null ONLY on the 3-fail auto-pause (manual pause leaves it null). */
  paused_reason: string | null;
  created_at: string | null;
  /** The list only: the conversation its runs wrote into was deleted, so there is nothing to open. */
  conversation_deleted?: boolean;
  /** Latest run outcome ("ok"|"error"|"skipped_overlap"); null = no runs yet OR in flight. */
  last_outcome: string | null;
}

/** One row of GET /scheduled-tasks/{id}/runs — execution history. */
export interface ScheduledTaskRunDto {
  id: number;
  started_at: string | null;
  finished_at: string | null;
  /** "ok" | "error" | "skipped_overlap"; null = in flight. */
  outcome: string | null;
  /** runs.id — links to RunReplay. */
  run_id: number | null;
  reason: string | null;
}

/** POST /scheduled-tasks body (ScheduledTaskCreateIn). Server validates the
 *  schedule (interval floor 900s / cron grammar) — client mirrors loosely. */
export interface ScheduledTaskCreateBody {
  name: string;
  prompt: string;
  /** 0.1.44: omitted = Arslan runs it. */
  spawn_id?: number | null;
  schedule_kind: "interval" | "cron" | "once";
  interval_s?: number | null;
  cron?: string | null;
  /** Once: with a zone (`toISOString()`), or UTC without one. */
  run_at?: string | null;
  /** null/empty = the task's own conversation: on create the server stores a new `scheduled-<uuid>`, and on save a task keeps
   *  its own (a row made before v0.1.64 writes into `scheduled-{id}`). */
  conversation_id?: string | null;
}

/** PUT /scheduled-tasks/{id} body — partial patch of the create fields. */
export type ScheduledTaskUpdateBody = Partial<ScheduledTaskCreateBody>;

/** One step of a spawn's tool loop, paired from tool_call/tool_result frames. */
export interface ToolStep {
  artifacts?: StoredArtifact[];
  /** Pictures a connected server's tool returned (its frame's `pictures`): shown, never deliverables. */
  pictures?: StoredArtifact[];
  /** 0.1.58 §1: "note" = what Arslan said before its next tool call (the tool loop's
   *  narration frame) — shown between steps, never part of the answer. */
  kind?: "note";
  text?: string;
  /** Client clock: when the call went out, and how long it took. */
  startedAt?: number;
  ms?: number;
  tool: string;
  argsSummary: string;
  status: "running" | "ok" | "error";
  resultSummary?: string;
  /** v0.1.66 plan card: an accepted update_plan's whole list, from its tool_result frame. */
  plan?: { text: string; status: "pending" | "in_progress" | "done" }[];
  /** v0.1.66 reply area: Arslan's serial for this call (the frames' `call`), the key of the step's row. */
  call?: number;
  /** v0.1.66 reply area: a command's own reason (its tool_call frame's `why`, cleaned by the server): the running
   *  block's top line while it runs (owner, 2026-12-13). */
  why?: string;
  /** v0.1.66 reply area: the sandbox stopped this command (its tool_result frame's `sandbox_denied`). */
  sandboxDenied?: boolean;
  refused?: string;   // it never ran (its tool_result frame's `refused`): the refusal's code
  /** v0.1.66 reply area: a command's exit code (its tool_result frame's `exit_code`): it ran. */
  exitCode?: number;
  /** v0.1.66 reply area: a card for this step was answered yes (set by the card's code): "你确认过" on its row. */
  confirmed?: boolean;
  /** SVG markup from a backend render_chart tool_result artifact. NEVER from LLM message text. */
  artifactSvg?: string;
  /** ECharts option object from a backend render_chart tool_result artifact (kind: "echarts"). NEVER from LLM message text. */
  artifactChart?: Record<string, unknown>;
  /** Downloadable .pptx from a backend render_deck tool_result artifact (kind: "pptx"). NEVER from LLM message text. */
  artifactPptx?: { filename: string; bytesB64: string; slides: number };
}

/** A web page Arslan opened for a reply and got text from (server: services/opened_pages.py), in the order opened.
 *  `title` is the page's own words: text to show, never markup. `partial`: only the beginning of its text was read. */
export interface OpenedPage {
  url: string;
  title: string | null;
  partial?: true;
}

export interface StoredArtifact {
  kind: "file";
  run_id: number;
  filename: string;
  title: string;
  bytes: number;
  sha256: string;
  media_type: string;
  url: string;
  /** One file's identity across a run's versions (server artifact_store; BR2). */
  logical_key?: string;
  /** A picture a connected server's tool returned (server mcp/pictures.keep): where it came from. */
  from_tool?: { server: string; tool: string };
}

export interface AppSettings {
  llm_provider: string;
  llm_model: string;
  llm_base_url: string;
  llm_api_key: string; // masked on read
  language: string;
  first_run_seen?: boolean;
  search_provider: string;
  search_base_url: string;
  search_api_key: string; // masked on read
  github_token: string; // masked on read
  orchestrator_shell_enabled?: string; // "true" | "false"
  default_permission_mode?: string; // S5a: plan | ask | ask_risky | full_access, as the server reads it
  default_permission_mode_unread?: boolean; // the stored one isn't a known mode, so it reads "ask"
  model_roles_reset_notice?: string; // v0.1.64 ROUTE1: "pending" after migration 0086 cleared the old model roles, then "seen"
  background_job_budget?: string; // "lean" | "standard" | "ample" (0.1.43)
  workspace_dir?: string;   // "" = unset = file tools not offered
  workspace_other_volume?: boolean; // S3b: on another volume than Arslan's data: its changes can't be undone
  heartbeat_enabled?: string;     // "true" | "false"
  heartbeat_checklist?: string;
  show_technical_details?: string; // "true" | "false" (0.1.58)
  heartbeat_interval_s?: string;
  lan_discovery_enabled?: string; // "true" | "false"
  ssh_enabled?: string; // "true" | "false"
  default_read_enabled?: string; // "true" | "false" (default-ON: absent = on)
  goal_mode?: string; // L7: "true" turns /goal on (default off)
  folder_rules_enabled?: string; // K10-1: "true" | "false" (default-ON: absent = on)
  sandbox_system_certificates?: string; // SBX settings: "true" | "false" (default off)
  sandbox_allowed_sites?: string; // NET-b: a JSON list of host strings ("" = none); the server refuses a public suffix
  voice_input_locale?: string;   // BCP-47, "" = follow the UI language
  voice_mode?: string;            // "off" hides the sound button; anything else shows it
  voice_endpoint_silence_ms?: string; // integer ms as a string (default "900")
  call_language?: string; // the one language of a call, BCP-47; "" = the app's
  voice_english?: string; // which of the English voices made on this Mac; "" = the first
  voice_google_config_id?: string; // the Gemini key Google's voice uses in a call; "" = this Mac's own voice
  voice_google_voice?: string;
  tool_timeout_s?: string; // v0.1.66 (7): seconds a tool may run when it declares no limit (default "20"; 10-120)
  router_model?: string;
  vision_model?: string;
  router_config_id?: string;
  vision_config_id?: string;
  keep_awake_enabled?: boolean;
  desktop_notifications_enabled?: boolean;
  island_enabled?: boolean;
  terminal_sandbox_enabled?: boolean;
  memory_in_conversations?: boolean;
  sensitive_memory_in_conversations?: boolean;
  learned_practices_take_effect?: boolean;
  phone_bridge_enabled?: boolean;
  /** Comma-separated BCP-47 tags for image text recognition. Empty = follow
   *  the interface language plus English. */
  ocr_languages?: string;
  /** Days a run's sensitive/bulky debug detail is kept before the boot sweep redacts it. Default 30. */
  run_debug_retention_days?: number;
  /** S4.1-C: whether the inbound MCP server (exposing Arslan's read-only tools
   *  to external MCP clients like Claude Code/Codex) is enabled. Default off. */
  mcp_server_enabled?: boolean;
}

export interface ProviderOption {
  key: string;
  label: string;
  base_url: string;
  default_model: string;
  native: boolean;
  models: string[];
}

/** GET /settings/access-token — whether the server gates on a bearer token, and
 *  (only when the caller is localhost) the bootstrapped token itself so the local
 *  operator can see/copy it. `token` is null for non-localhost callers. */
export interface AccessTokenInfo {
  token_required: boolean;
  token: string | null;
}

export interface ProviderConfig {
  id: number;
  label: string;
  provider: string;
  model: string;
  base_url: string;
  api_key: string;     // masked on read
  /** Honest key state from the backend so the UI can tell a genuinely-absent key
   *  from one that is STORED but undecryptable (encrypted under a now-changed
   *  ARSLAN_SECRET_KEY). Absent on legacy payloads → treated as 'unset'. */
  key_status?: 'set' | 'unset' | 'undecryptable';
  is_primary: boolean;
  /** Verdict of the last real chat test — the only evidence that means anything.
   *  "ok" | "failed", or null/absent when never tested. A build predating
   *  migration 0043 may still carry a retired probe word here; anything
   *  unrecognised reads as "never tested" rather than as broken. */
  last_health?: 'ok' | 'failed' | string | null;
  /** Naive-UTC ISO of that test (no timezone suffix — append "Z" before parsing). */
  last_health_at?: string | null;
  /** Human-readable reason when it failed, persisted so it survives a remount. */
  last_health_detail?: string | null;
}

/** One model from GET /settings/provider-configs/{id}/models. */
export interface ModelInfo {
  id: string;
  display_name: string | null;
  context_window: number | null;
  /** Subset of ["tools", "vision", "reasoning"]. */
  capabilities: string[];
  source: string;
  /** 0.1.58 §6: USD per million tokens, when the provider says (OpenRouter does). */
  price_in?: number;
  price_out?: number;
}

/** GET /settings/provider-configs/{id}/models — dynamic model catalog.
 *  `fetched_at` is naive-UTC ISO (no timezone suffix); append "Z" before parsing. */
export interface ModelListResult {
  models: ModelInfo[];
  fetched_at: string | null;
  stale: boolean;
  error: string | null;
  source: string;
}

// WebSocket wire messages (server -> client)
export type ServerMessage =
  | { type: "question"; node_id: string; text: string; options: string[] | null; multi_select: boolean; hint: string }
  | { type: "progress"; step: number; total: number; node_id: string }
  | { type: "build_complete"; spawn_id: number; spawn_name: string }
  | { type: "history"; messages: { message_id: number; role: string; content: string }[] }
  // run_id (S3-M1): present only on recorded runs — the cancel target for POST /runs/{id}/cancel.
  | { type: "stream_start"; message_id: number; run_id?: number }
  | { type: "stream_chunk"; content: string }
  | { type: "stream_end"; message_id: number }
  | { type: "message"; message_id: number; content: string; role: string }
  | { type: "error"; code: string; message: string; recoverable?: boolean; message_i18n?: Record<string, string>; call?: ModelCall;
      /** The `client_id` of the user's message whose turn failed; null: one no window of the Mac sent. */
      answers?: string | null }
  | { type: "ping"; ts: number };

export interface SuggestDraft {
  name: string;
  domain: string;
  capabilities: string[];
  persona_role?: string | null;
  persona_tone?: string | null;
  reason?: string | null;
  tools?: string[];
  skills?: string[];
  mcps?: string[];
  gaps?: string[];
  seed_refs?: string[];
  task_brief?: string | null;
}

export interface OverlapInfo {
  spawn_id: number;
  name: string;
  axes: string[];
}

/** Proposed changes to an existing spawn (from a `suggest_update` frame; wire snake_case). */
export interface SpawnUpdateChanges {
  persona_role?: string;
  persona_tone?: string;
  capabilities?: string[];
  add_toolsets?: string[];
  remove_toolsets?: string[];
  add_skills?: string[];
  remove_skills?: string[];
}

/** The spawn's config at proposal time (before side of the suggest_update card). */
export interface SpawnUpdateCurrent {
  persona_role: string;
  persona_tone: string;
  capabilities: string[];
  toolsets: string[];
  skills: string[];
}

/** One candidate from a `propose_staffing` frame (wire shape: snake_case). */
export interface StaffingCandidate {
  spawn_id: number;
  name: string | null;
  score: number;
  why: string;
}

/** One option of a `clarify_options` frame (PA-3 structured clarification card). */
export interface ClarifyOption {
  label: string;
  hint?: string;
}

/** A renderable item in the unified Arslan thread. */
/** 0.1.42 background job, as the `job_update` frame describes it. */
export type JobOutcome = "done" | "partial" | "blocked" | "stopped" | "interrupted" | "out_of_budget";
/** 0.1.43: which limit ended a job, when one did. */
export interface JobBudgetStop { reason: string; used: number | null; limit: number | null; tier?: string }
export interface JobCriterion { id: string; description: string; status: string }
/** L7-6: a goal's card state, the `goal_state` key on a goal's `job_update` only (docs/plans/0164/L7-goal-mode.md,
 *  UI, "The frame"). Absent from every other job's frame. */
export type GoalStatus = "not_started" | "active" | "paused" | "blocked" | "budget_limited" | "interrupted" | "review"
  | "complete" | "cleared";
export interface GoalReceipt { code: string; path: string | null; exit_code: number | null; count: number | null }
export interface GoalCheckState {
  id: string; description: string; kind: "file_saved" | "file_contains" | "sources_read" | "judgement" | "check";
  status: string; receipt: GoalReceipt | null; flagged: boolean; user_confirmed: boolean; outputs: string[];
}
export interface GoalState {
  status: GoalStatus; round: number; met: number; total: number;
  // L7-5h: a newer goal took over from this one while it waited; it is kept as it was, and its buttons name its id.
  left?: boolean;
  spend_usd: number | null; tier: "lean" | "standard" | "ample";
  blocker: { code: "no_progress" | "sandbox_not_started" | "protected_changed" | "unprotected" | "user_checks" | "budget"; files: string[] } | null;
  step: string | null; unprotected: boolean; missing_files: string[]; checks: GoalCheckState[];
}
export interface JobCard {
  jobId: string;
  goal: string;
  phase: "queued" | "running" | "finished";
  step: string;
  outcome: JobOutcome | null;
  detail: string;
  budget?: JobBudgetStop | null;
  criteria: JobCriterion[];
  goalState?: GoalState;
  /** A sub-session's own turn (`CHILD_PREFIX` in server/services/sub_sessions.py): its window shows its steps. */
  ownTurn?: boolean;
}

/** D1 (0.1.55): one thing Arslan noticed and remembered (or wants to) after a turn. */
export interface RememberedFact {
  content: string;
  sensitive: boolean;
  entryId?: string | null;
  version?: number | null;
  /** It took an older note's place: Undo puts that one back. */
  replaced?: boolean;
  /** They asked for it, but no conversation has it in view by itself: the line says how it gets there. */
  outOfView?: boolean;
  /** They asked to take it out of what every conversation sees: said of it instead of "Remembered". */
  takenOut?: boolean;
  /** "active" took effect (undoable); "proposed" waits for the user in Memory. */
  status: "active" | "proposed";
  /** INB2: a waiting one names its proposal and why it waits (sensitive, external_seen, not_present or
   *  confirmation_required). Only a "sensitive" one is asked about in the chat, bound to this proposal. */
  proposalId?: number | null;
  reason?: string | null;
  /** v0.1.66 duplicates review: why it would have waited anyway, beside `reason` "contradicts" / "same_as_existing". */
  waitsBecause?: string | null;
}

/** What the install-and-retry card shows (server/services/capability_flow.card_for). */
export interface CapabilityCard {
  kind: "mcp" | "skill" | "plugin"; name: string; summary: string; source_url: string | null; repo: string | null;
  version: string | null; license: { spdx: string | null; read_from: string | null };
  stars: number | null; pushed_days: number | null; runtime: "uv" | "node" | "mcpb" | "remote" | "skill" | "plugin";
  runtime_download: { name: string; size_mb: number } | null; remote_host: string | null; network: boolean;
  folders: string[]; keys: { name: string; secret: boolean; required: boolean; description: string }[];
  why: string; retry: string;
  /** UNI1b (#586 review F2): a skill's characters that show nothing, in its text and references. */
  hidden?: { count: number; runs: string[]; more: number };
  /** CAP9: what OSV.dev knows of every locked package (server/services/osv_check.py). Absent on a skill's card. */
  vulns?: Vulns;
  /** Who published it, as a fact (CAP4a-1). A plugin's is its own repository's account, never a package's. */
  publisher?: { kind: "domain" | "github"; value: string } | null;
  /** CAP6a: a skill installs into ~/.agents/skills, which several tools share; the card says so. */
  shared_folder?: boolean;
  /** CAP7b: a plugin's card adds the commit read and every part (server/services/plugin_package.card_fields). */
  commit?: string;
  skills?: PluginSkill[];
  connections?: PluginConnection[];
  /** CAP8-2's hook rule: one event per hook that won't run (a skill's frontmatter hooks, a plugin's skills' too). */
  hooks?: string[];
  /** HOOK-1: each hook as stored (server/services/plugin_hooks.card_rows). */
  hook_rows?: HookRow[];
}
/** One hook as its card and its plugin's row show it (server/services/plugin_hooks.card_rows). `matches`: Arslan's tool
 *  keys, "mcp:<server>:<tool>", "startup" or "*"; `matches_note` set: the matcher can't be told, so every tool. Only a
 *  `supported` hook runs, and only one can be switched on (HOOK-3 makes hooks supported). */
export interface HookRow {
  id: string; event: string; when: string | null; matcher: string | null; matches: string[]; matches_note: string | null;
  command: string | null; args: string[] | null; if: string | null; timeout: number;
  kind: "supported" | "wont_run" | "matches_nothing" | "not_yet"; on: boolean; note: string | null;
  /** HOOK-3's slot: what the hook did lately. Nothing records it yet, so no server sends it. */
  last?: HookActivity | null;
}
/** HOOK-3's slot: today's runs and stops, and a write or connection the sandbox refused it (rule 1). */
export interface HookActivity { ran_today: number; stopped_today: number; blocked: "network" | "write" | null }
/** A skill inside a plugin, as its card shows it. */
export interface PluginSkill {
  key: string; name: string; summary: string; scripts: string[]; references: string[];
  hidden?: { count: number; runs: string[]; more: number };
}
/** A connection inside a plugin, with what it is started with. A fixed credential's value comes masked (●●●●) from the
 *  server; `keys` are the names it gets from what the user types on the card. */
export interface PluginConnection {
  name: string; runtime: "uv" | "node" | "remote"; package: { identifier: string; version: string } | null;
  version: string | null; remote_host: string | null; network: boolean; arguments: string[];
  env: Record<string, string>; headers: Record<string, string>; keys: string[]; vulns: Vulns;
}
export type Severity = "CRITICAL" | "HIGH" | "MODERATE" | "LOW" | "UNKNOWN";
/** `loaded` false: no record of it answered, so its severity, summary and fixes are unknown, not none. `fixed` lists
 *  only versions above the installed one. */
export interface Advisory { id: string; ids: string[]; severity: Severity; summary: string | null; loaded: boolean; fixed: string[] }
/** `packages` counts the lock's distinct packages, `asked` those sent (the package itself first); `own_more` and
 *  `deps_more` what the lists leave out; `own_highest` and `deps_highest` are told apart (#661 max review). */
export type Vulns =
  | { state: "checked"; source: string; packages: number; asked: number; complete: boolean; count: number;
      highest: Severity | null; own_highest: Severity | null; deps_highest: Severity | null;
      own: Advisory[]; own_more: number; deps_more: number;
      deps: { name: string; alias: string | null; version: string; more: number; advisories: Advisory[] }[] }
  | { state: "not_checked"; why: string }
  | { state: "skipped"; why: string };
/** The save-a-skill card (v0.1.64 CAP2a, server/services/skill_forge.propose): the SKILL.md the model wrote, shown
 *  whole before anything is saved. Same frame and answers as the install card; told apart by `kind`. */
export interface AuthoredSkillCard {
  kind: "authored"; key: string; name: string; description: string; body: string; why: string;
  /** This conversation read a page, a file or another tool's result: the text may carry what that said. The
   *  saved skill is marked so (#472 F1, F2); since the user's D2 it is read unframed like every skill, so the
   *  card is the check. */
  outside: boolean;
}
/** The memory-import card (v0.1.64 CAP8b, server/services/memory_import.propose): the lines of what the user pasted. Same
 *  frame and answers as the install card, told apart by `kind`; a yes names the ids it keeps (`kept`). `same_as`: what a
 *  stored memory says, when this line says the same. `too_many`: lines past one card's limit, counted and not read. */
export interface MemoryImportLeftOut {
  /** null: the line held a key, so it isn't shown again. */
  text: string | null;
  reason: "gender" | "one_off" | "credential" | "too_long" | "stored" | "deleted";
}
export interface MemoryImportCard {
  kind: "memory_import"; name: string; why: string; lines: number; too_many: number;
  entries: { id: string; text: string; ticked: boolean; same_as: string | null }[];
  left_out: MemoryImportLeftOut[];
}
/** `refused` (CAP7b): a plugin that couldn't be added, with no card; `code` says why, `detail` names the part. `stopped`:
 *  a plugin whose connection changed its tools while it went in, installed with every part off. */
export interface CapabilityResult { state: "on" | "failed" | "blocked" | "needs_sign_in" | "refused" | "stopped"; name: string; tools: number;
  sourceId: string | null; stage?: string; code?: string; detail?: string }

/** CAP8-1: one server on the import sheet (server/services/connection_import.py, `Found.view`). Never holds a key.
 *  `id` and `same_as` aren't cleaned by the server: they are opaque, sent back or compared, and never shown. */
export interface ImportRow {
  id: string; tool: "claude_code" | "codex"; name: string; digest: string;
  kind: "package" | "remote" | "program" | "unreadable";
  /** What it runs, keys masked, or the host it opens. */
  command: string | null; arguments: string[]; address: string | null;
  /** What the sandbox will give it; a program runs outside it. */
  network: boolean;
  /** Setting names it starts with (a remote's are headers); `asks` are the variables `add` must be given. */
  env: string[]; keys: number; asks: string[];
  on_there: boolean; tool_limits: boolean; here: boolean; same_as: string | null;
  refused: string | null; refused_part: string | null;
  /** Whether it starts ticked. */
  tick: boolean;
}
/** CAP8-2: one of Claude Code's skills on the import sheet (server/services/tool_import.py, `Item.view`). `id` and
 *  `same_as` are opaque, as a server row's are. `hooks`: the events of its frontmatter hooks, which never run. */
export interface ImportSkillRow {
  id: string; tool: "claude_code"; kind: "skill"; name: string; digest: string; key: string | null;
  description: string | null; scripts: string[]; references: string[];
  /** Files in its folder that don't come along. */
  left: number;
  scan: "clean" | "warn" | "blocked" | null;
  here: boolean; same_as: string | null; refused: string | null; refused_part: string | null; tick: boolean;
  hooks?: string[];
}
/** CAP8-2's plugin follow-up: one of Claude Code's plugins. `hooks`: one event per hook, none of which Arslan runs;
 *  `from`: the marketplace it was installed from (null: Claude Code's skills folder). Its card comes before it is added. */
export interface ImportPluginRow {
  id: string; tool: "claude_code"; kind: "plugin"; name: string; digest: string; skills: string[]; connections: string[];
  hooks: string[]; from: string | null;
  here: boolean; same_as: string | null; refused: string | null; refused_part: string | null; tick: boolean;
}
/** The card a plugin's first add answers with: CAP7b's parts (`plugin_package.card_fields`), what it says it does, where
 *  Claude Code got it, and its hooks' events. */
export interface ImportPluginCard {
  name: string; summary: string; from: string | null; hooks: string[]; commit: string;
  license: { spdx: string | null; read_from: string | null }; skills: PluginSkill[]; connections: PluginConnection[];
  keys: CapabilityCard["keys"]; folders: string[]; publisher: CapabilityCard["publisher"]; hook_rows?: HookRow[];
}
export interface ImportScan {
  tools: { tool: ImportRow["tool"]; state: "read" | "missing" | "malformed"; count: number }[];
  servers: ImportRow[];
  skills?: ImportSkillRow[];
  plugins?: ImportPluginRow[];
}
/** `card`: a plugin's yes to exactly the card it was shown. */
export interface ImportTick { id: string; digest: string; keys: Record<string, string>; card?: string }
export interface ImportResult {
  id: string;
  /** `card`: a plugin's card, shown before it is added; `skipped`: the sheet's own, for a card the user skipped. */
  state: "on" | "added" | "needs_sign_in" | "failed" | "blocked" | "refused" | "here" | "needs_keys" | "gone" | "changed"
    | "stopped" | "card" | "skipped";
  code?: string; stage?: string; detail?: string; keys?: string[]; tools?: number; source_id?: string; server_id?: number;
  key?: string; card?: ImportPluginCard; card_digest?: string;
}

/** K8a: text a reply showed and then replaced, with the server's label for it. */
export interface EarlierDraft {
  label: string;
  text: string;
}

export interface ArslanThreadItem {
  /** Sent from this window before the conversation's history came: not in that history, so it is kept when it arrives. */
  aheadOfHistory?: boolean;
  id: number;
  kind: "message" | "fact" | "system" | "job" | "lesson" | "plan" | "capability" | "sandbox";
  /** kind === "sandbox" (SBX settings): a card for a command the sandbox stopped. Live only, like a clarify card. */
  sandboxCard?: SandboxCardItem;
  /** kind === "capability" (0.1.57): how an install the user approved ended. */
  capabilityResult?: CapabilityResult;
  /** A background command's end notice (0110): one quiet line, not a message. */
  backgroundEnd?: BackgroundEnd;
  /** kind === "plan" (0.1.56 §7): Arslan's proposed new plan for this conversation's project. */
  planProposal?: import("./projects").PlanProposal & { projectId: string };
  /** kind === "job": the background job whose live card sits at this point in the
   *  thread; the card's state lives in the store's `jobs` map. On a message, the
   *  job this result came from. */
  jobId?: string;
  /** A job's result message: the outcome the server checked it against. */
  jobOutcome?: JobOutcome | null;
  role: "user" | "arslan" | "spawn";
  content: string;
  spawnId?: number | null;
  spawnName?: string | null;
  sensitive?: boolean; // kind === "fact"
  /** kind === "fact" (D1, 0.1.55): everything remembered in this turn, shown as one quiet line. */
  facts?: RememberedFact[];
  /** kind === "fact" (K2b): the reply its turn ended with (the frame's `reply_message_id`). Facts
   *  are looked for after the turn, so one may arrive once the next message is in; it still goes
   *  under that reply. */
  replyMessageId?: number | null;
  /** A user message forwarded from a paired iPhone (history row source "phone"). */
  fromPhone?: boolean;
  turnFailed?: import("../types").TurnFailure;
  /** kind === "lesson" (0.1.52 S5): the practice just learned. */
  lesson?: { id: number; status: string; notInEffect?: string | null };
  runId?: number | null; // trace+eval replay id (stream_end / history row)
  toolSteps?: ToolStep[]; // replies: folded tool activity
  /** K8a (2026-11-03): text this reply showed and then replaced (stream_restart), in order. Live only: the
   *  stored message is the final answer. */
  drafts?: EarlierDraft[];
  /** HTML deliverable from the stream_end frame's kind:"html" artifact (HX-2 channel).
   *  🔒 Populated ONLY from the backend frame, NEVER from LLM message text. */
  artifactHtml?: HtmlArtifact;
  /** S3-M1: this item is what a turn that was cut short had said and done (a run_cancelled frame, or a history row's
   *  `turn_stopped`): true when it was stopped, "interrupted" when its time limit or Arslan quitting ended it. */
  cancelled?: boolean | "interrupted";
  textCut?: boolean;
  /** S3-M3: the turn's usage from the terminal stream_end frame — drives the
   *  bubble's usage chip. Absent on cancelled/usage-free turns. */
  usage?: StreamUsage;
  /** 0.1.58 §1: how long the turn took (client clock, live turns). */
  elapsedMs?: number;
  /** 0.1.58 §1: the footer row from a history row (a reloaded conversation). */
  processSummary?: ProcessSummary;
  /** 0.1.58 §2: the files the turn produced, from a history row. */
  files?: StoredArtifact[];
  /** The pictures connected servers' tools returned in the turn, from a history row. */
  pictures?: StoredArtifact[];
  /** The web pages opened for the reply. Absent when there are none, and after "Erase details". */
  openedPages?: OpenedPage[];
  /** role === "user": its attached files, from a history row (`ArslanHistoryRow.attached`). */
  attached?: AttachedFile[];
  /** role === "user": its picture lines' saved pictures, from a history row (`ArslanHistoryRow.pasted`). */
  pasted?: PastedPicture[];
  /** role === "user": attachments sent with this message (session-only display echo —
   *  set client-side on send, never present on history-restored items). */
  attachments?: MessageAttachment[];
  /** PA-3 structured clarification card (from a `clarify_options` frame): question +
   *  2-4 one-click options. `answered` flips true once the user picks (disables the
   *  card). Session-only — a history reload shows the persisted compact text instead. */
  clarifyOptions?: { question: string; options: ClarifyOption[]; answered?: boolean };
}

/** 0110: the program's own record of a background command that ended (server `background_tasks.ended_record`), kept on
 *  the notice of its end and sent with it live and in the history: the window draws one quiet line from it. */
export interface AddedCapability { state: CapabilityResult["state"]; source_id?: string | null; name: string; tools: number;
  stage?: string; code?: string; detail?: string }

export interface BackgroundEnd {
  id: string;
  command: string;
  state: "running" | "exited" | "failed" | "stopped" | "time_limit";
  exit_code: number | null;
  /** `running`, after the user's Stop of its turn: a command kept because it listens on a port; a process one of them
   *  left outside its group (`command` names the program), or how many more it left; or that this couldn't be read. */
  left?: "listens" | "outside" | "more" | "unknown";
  more?: number;
  /** next_start, app_gone: found at Arslan's next start, still running then, or gone with nobody having seen its end. */
  stopped_by: "user" | "model" | "conversation" | "undo" | "run_end" | "app_quit" | "next_start" | "app_gone" | null;
  /** Seconds since the epoch; none on a notice from before v0.1.69. */
  started?: number;
  /** null: nobody saw when it ended. */
  ran_s: number | null;
  /** Where its output was saved; null: nothing was saved. */
  log: string | null;
  /** A capability that was being added, not a command. */
  adding?: boolean;
  /** How adding a capability ended (`capability_result`'s fields); absent for a command, and where nothing was added. */
  capability?: AddedCapability;
}

/** A row from the server `history` frame. */
export interface ArslanHistoryRow {
  message_id: number;
  role: "user" | "arslan" | "spawn_summary";
  content: string;
  spawn_id: number | null;
  /** S3-M2: run linkage (ArslanMessage.run_id, set at finalize) — restores the
   *  RunReplay entry point after a reload. Always emitted; null when unlinked. */
  run_id?: number | null;
  /** 0.1.42: set on a background job's result — its checked outcome. */
  job_outcome?: JobOutcome | null;
  /** Mobile bridge: "phone" when a paired iPhone sent it; null/absent = the window. */
  source?: string | null;
  /** 0110: set only on the notice of a background command's end. */
  background_end?: BackgroundEnd;
  /** 0.1.58 §1: the reply's footer row (steps, time, model, usage), from its Run. */
  process?: ProcessSummary;
  /** 0.1.58 §2: the files the reply produced — its file cards after a reload. */
  files?: StoredArtifact[];
  pictures?: StoredArtifact[];
  opened_pages?: OpenedPage[];
  turn_failed?: import("../types").TurnFailure;
  /** The turn this message started was cut short: what it had said and done, from its run (server `turn_failures.stopped`).
   *  It stands under the message `after`; `cut`: `text` is only its beginning. No message of its own, and never sent to the model. */
  turn_stopped?: { run_id: number; by: "user" | "limit" | "shutdown"; text: string; cut?: boolean; after: number;
    process?: ProcessSummary; files?: StoredArtifact[]; pictures?: StoredArtifact[] };
  /** A user message: the files attached to it, in order (server: ws/protocol.attached). */
  attached?: AttachedFile[];
  /** A user message: its picture lines in order, each with the saved picture's id (null: not saved or gone). */
  pasted?: PastedPicture[];
}

/** One picture line of a stored user message (server: pasted_images.shown); `id` is `<conversation folder>/<file>`. */
export interface PastedPicture { name: string; id: string | null }

// Server -> client frames on /ws/arslan
export type ArslanServerMessage =
  | import("./tasks").TaskFrame
  | { type: "history"; messages: ArslanHistoryRow[] }
  /** 0.1.58 §1: what Arslan said before its next tool call (tool loop narration). */
  | { type: "note"; text: string }
  /** 0.1.59: every 15 s of a turn — the server is still on it (liveness only, never replayed). */
  | { type: "working"; elapsed_s: number }
  /** 0.1.59: this window's message waits for the conversation's current turn; then it starts. */
  | { type: "queued" }
  // K9b: `inserted` — the message was added to the turn that is running (not a turn of its own).
  | { type: "dequeued"; inserted?: boolean }
  // run_id (S3-M1): present only on recorded (spawn) runs — the cancel target for
  // POST /runs/{id}/cancel. Omitted on unrecorded streams.
  | { type: "stream_start"; source: "arslan" | "spawn"; spawn_id?: number | null; run_id?: number; temporary?: boolean;
      /** The `client_id` of the user's message the turn is about; not there: one no window of the Mac sent. */
      answers?: string }
  | { type: "stream_chunk"; content: string }
  // K8a (2026-11-03): a guard sent back a step's text that already went out; what follows replaces it. The reply
  // starts over from `keep` (what earlier steps showed, which stays). `label` is the server's, in the language of
  // the text it replaces; the window keeps that text as a collapsed earlier draft.
  | { type: "stream_restart"; label: string; keep?: string }
  // S3-M1: this run was cut short, by whom. `erased`: its details were erased meanwhile, so nothing of it is kept.
  | { type: "run_cancelled"; run_id: number; message_id?: number; by?: "user" | "limit" | "shutdown"; erased?: boolean }
  // These runs' details were erased: what a turn that was cut short had said goes from the window too.
  | { type: "run_erased"; run_ids: number[] }
  // S3-M2 reattach: sent between the history push and the journal replay when the
  // conversation has an in-flight run — arms the stop button before any stream frame.
  | { type: "run_in_progress"; run_id: number }
  // v0.1.69: a turn's unfinished commands as they are now: once its reply is stored, and when one of them ends.
  | { type: "unfinished_commands"; run_id: number; commands: UnfinishedCommand[] }
  // L7-5h: `/goal` is drafting its checks (one model request, which can take minutes). The run's own stop cancels it.
  | { type: "goal_drafting"; run_id?: number }
  // stream_end may carry an HTML deliverable packaged by the backend spawn-output
  // exit (HX-2): {kind:"html", filename, title, bytes, complete, content}. It rides
  // the SAME frame the store turns into the chat item. 🔒 Backend only.
  // S3-M3: terminal stream_ends also carry the turn's usage (tokens + honest usd);
  // omitted on paths that never opened a usage-collecting scope.
  | {
      type: "stream_end";
      message_id: number | null;
      temporary?: boolean;
      run_id?: number;
      usage?: StreamUsage;
      opened_pages?: OpenedPage[];
      artifact?: { kind: string; filename?: string; title?: string; bytes?: number;
                   complete?: boolean; content?: string };
    }
  | { type: "suggest_create"; draft: SuggestDraft; task_brief?: string | null; overlaps?: OverlapInfo | null }
  | { type: "propose_invite"; spawn_id: number; reason: string }
  | ({ type: "propose_run_command"; call_id: string; command?: string; argv?: string[]; pretty: string; reason?: string; remote_host?: string; fingerprints?: string[]; background?: boolean; sandbox?: "outside"; why?: string; rule?: string; rules?: string[]; summary?: unknown; unreadable?: string; delete_mode?: string; delete_targets?: string[]; network?: boolean; unsandboxed?: boolean } & CardV2Fields)
  | { type: "propose_enroll_node"; call_id: string; name: string; host: string; user: string; fingerprints: string[]; background?: boolean }
  | ({ type: "propose_workspace_write"; call_id: string; workspace: string; action: string; path: string; background?: boolean;
      /** #1266: it replaces this file where undo can't put it back (the card says so). */
      no_undo?: boolean } & CardV2Fields)
  | ({ type: "propose_schedule"; call_id: string; name: string; when: string; prompt?: string; background?: boolean;
      /** The values behind `when`, which is English; the window words these. Absent on an older frame. */
      schedule?: ScheduleParts } & CardV2Fields)
  // 0.1.57 §3.1: add a capability and retry — answered only in this window (it may carry a key).
  | ({ type: "propose_capability"; call_id: string } & (CapabilityCard | AuthoredSkillCard | MemoryImportCard))
  | { type: "capability_result"; call_id: string | null; source_id: string | null; state: CapabilityResult["state"];
      name: string; tools: number; stage?: string; code?: string; detail?: string }
  | ({ type: "propose_action"; call_id: string; kind: ActionKind | (string & {}); target: string;
      detail: string; background?: boolean } & CardV2Fields)
  | { type: "fact_saved"; content: string; sensitive: boolean; entry_id?: string | null; version?: number | null; reply_message_id?: number; replaced?: boolean; out_of_view?: boolean; taken_out?: boolean }
  | { type: "memory_proposed"; content: string; sensitive: boolean; entry_id?: string | null; version?: number | null; reply_message_id?: number;
      proposal_id?: number | null; reason?: string | null; waits_because?: string | null }
  | { type: "plan_proposed"; project_id: string; proposal_id: string; diff: import("./projects").PlanDiffLine[]; reason: string; cleared: number }
  // #1266 (audit P2 on #1270): undo can't save this conversation's folder (or can again), learnt mid-turn before the change.
  | { type: "permission_mode_changed"; undo_off: boolean }
  | { type: "lesson_learned"; lesson: { id: number; text: string; status: string; not_in_effect?: string | null } }
  // source "phone": the paired iPhone's message, shown live in a window open on its conversation.
  | { type: "message"; message_id: number; content: string; role: string; job_id?: string; outcome?: JobOutcome | null;
      source?: string | null; background_end?: BackgroundEnd; run_id?: number | null; process?: ProcessSummary; files?: StoredArtifact[]; pictures?: StoredArtifact[];
      opened_pages?: OpenedPage[] }
  // A card shown in more than one place (a background job's, or a turn the iPhone started)
  // was decided — by this window, another, or the phone — or expired: close this copy.
  | { type: "card_resolved"; call_id: string; outcome: "approved" | "declined" | "expired"; by?: "phone" | "mac" | "inbox" | "island" }
  | { type: "job_update"; job_id: string; conversation_id: string; goal: string;
      phase: "queued" | "running" | "finished"; step: string; outcome: JobOutcome | null;
      detail: string; budget?: JobBudgetStop | null; criteria: JobCriterion[]; goal_state?: GoalState }
  | { type: "job_spoken"; job_id: string; outcome: JobOutcome | null; goal: string }
  | { type: "tool_call"; tool: string; args_summary: string; call?: number; why?: string }
  | {
      type: "tool_result";
      tool: string;
      ok: boolean;
      summary: string;
      /** v0.1.66 reply area: Arslan's serial for this call, and the sandbox stopped it. Older backends omit both. */
      call?: number;
      sandbox_denied?: boolean;
      refused?: string;
      /** v0.1.66 reply area: a command that ran has its exit code; one a card's No or no answer kept from running has none. */
      exit_code?: number;
      artifacts?: StoredArtifact[];
      pictures?: StoredArtifact[];
      /** v0.1.66 plan card: an accepted update_plan's whole list. */
      plan?: ToolStep["plan"];
      // Legacy SVG artifact carries `content`; the ECharts artifact carries `spec`
      // (a plain-JSON ECharts option object); the pptx artifact carries base64 file bytes.
      // All come ONLY from the backend.
      artifact?: { kind: string; content?: string; spec?: Record<string, unknown>;
                   filename?: string; bytes_b64?: string; slides?: number };
    }
  | { type: "error"; code: string; message: string; recoverable?: boolean; message_i18n?: Record<string, string>; call?: ModelCall;
      /** The `client_id` of the user's message whose turn failed; null: one no window of the Mac sent. */
      answers?: string | null }
  | { type: "propose_staffing"; candidates: StaffingCandidate[]; create_draft: SuggestDraft | null }
  | { type: "clarify_options"; question: string; options: ClarifyOption[] }
  // SBX settings: the sandbox stopped a command (protocol.sandbox_card). 🔒 Backend only; a device card's answer goes
  // over REST by its card_id, with the device it showed.
  | { type: "sandbox_card"; card_id: string; kind: "certificates" | "lan_device"; host?: string; addresses?: string[] }
  | { type: "suggest_update"; spawn_id: number; spawn_name: string;
      current: SpawnUpdateCurrent; changes: SpawnUpdateChanges; reason?: string };

/** SBX settings: a card in the chat for a command the sandbox stopped. `state` is this window's: open, the device
 *  trusted, or put away ("Not now"). */
export interface SandboxCardItem {
  cardId: string;
  kind: "certificates" | "lan_device";
  host?: string;
  addresses?: string[];
  state: "open" | "trusted" | "dismissed";
}

export interface RunStepDto {
  seq: number;
  kind: string;
  ref: Record<string, unknown>;
  detail: Record<string, unknown>;
  duration_ms: number | null;
}

export interface RunDto {
  id: number;
  conversation_id: string;
  spawn_name: string | null;
  user_message: string;
  total_ms: number | null;
  task_tokens: number;
  status: string;
  model: string | null;
  provider: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  tokens_estimated: boolean;
  error_kind: string | null;
  error_text: string | null;
  system_prompt: string | null;
  injected_kb: string | null;
  injected_kb_sources: string[] | null;
  /** M4 final review I-1: full deliverable text — present for scheduled (and
   * replay) runs whose conversation is unreachable from the sidebar; null for
   * plain live runs. */
  final_output: string | null;
  /** The number of the call's sentence that began it. */
  sentence?: number | null;
}

export interface RunDetailDto {
  artifacts?: StoredArtifact[];
  run: RunDto;
  steps: RunStepDto[];
}

export interface KnowledgeSource { source: string; chunks: number; }
export interface IngestResult { source: string; chunks_added: number; }

/** Shared knowledge collection (layer A): CRUD, ingest, sources, spawn binding. */
export interface CollectionOut {
  id: number;
  name: string;
  description?: string | null;
  chunks: number;
  sources: number;
  spawn_ids: number[];
}

export interface EvolveGate {
  passed: boolean;
  reason: string;
  aggregate: Record<string, unknown> | null;
}
export interface EvolveProposal {
  proposal_id: number | null;
  candidate_prompt: string | null;
  gate: EvolveGate;
  evidence: Record<string, unknown> | null;
}

/** GET /runs/vitals — bucketed run-rate + error overlay + duration heatmap. */
export interface VitalsBucketDto { t: string; count: number; errors: number }
export interface RunVitalsDto {
  range: string;
  bucket_ms: number;
  total: number;
  error_ratio: number;
  p95_ms: number | null;
  buckets: VitalsBucketDto[];
  duration_bins: string[];
  duration_matrix: number[][];
}

/** GET /conversations/{id}/recap — runs + growth events on one timeline, desc. */
export interface RecapItemDto {
  kind: string;                 // run | distill | memory | skill | evolution | invite
  created_at: string | null;
  run_id?: number | null;
  spawn_name?: string | null;
  user_message?: string | null;
  total_ms?: number | null;
  ref?: Record<string, unknown> | null;
  summary?: string | null;
}
export interface RecapDto {
  summary: { run_count: number; growth_count: number };
  items: RecapItemDto[];
}

export interface McpServer {
  id: number;
  /** Server-level host consent (user ruling 2026-08-18): connect = usable by Arslan. */
  host_allowed?: boolean;
  /** Real expose ("Allow for spawns") state, toolset-derived — no longer write-only. */
  exposed?: boolean;
  label: string;
  command: string;
  args: string[];
  env: Record<string, string>; // masked on read
  status: string; // registered|connected|error
  last_error?: string | null;
  transport?: string;
  url?: string | null; // streamable-HTTP endpoint (transport === "http")
  /** 0.1.61 §B1: the state the supervisor stored, and the state it is shown in (server `_to_dict`).
   *  `shown` is one of ready, starting, failed, parked, needs_auth, off (WB1-2 reads it). */
  state?: string | null;
  shown?: string;
}

export interface McpTool {
  key: string;
  name: string;
  /** The name through the server's name rule (UNI1a): what the page shows. */
  shown?: string;
  description: string;
  tier: string; // safe|orchestrator
  status: string; // registered|wired
  suggested_tier: string; // safe|orchestrator (UI hint)
  host_enabled: boolean; // Arslan (host) may use this MCP tool
}

export interface NoteDto {
  id: number; title: string; content: string; tags: string[];
  created_at: string | null; updated_at: string | null;
  backlinks?: { id: number; title: string }[];
}

/** Result of DELETE /conversations/{id} — per-table row counts removed. */
export interface DeleteResult { ok: boolean; deleted: Record<string, number> }
export interface NoteSuggestDto {
  suggestions: { target: string; kind: string; reason: string }[];
  tags: string[];
}

/** A machine enrolled for SSH (P3c). Nothing here is secret: a host key is
 *  public, and the key Arslan signs with never leaves the backend. */
/** Settings › iPhone (docs/specs/mobile-bridge-protocol.md §6.1). */
/** `state` (mobile-bridge-protocol §3.3): "connecting" until the Bridge has heard from the phone; absent from an older Bridge. */
export interface PhoneDevice { device_id: string; name: string; paired_at?: string | null; last_seen?: string | null; state?: "connecting" | "connected" | null }
export interface PhoneRequest { request_id: string; pairing_id?: string; phone_id?: string; phone_name?: string }
export interface PhoneCode { uri: string; qr_png: string; expires_at: string }
export interface PhoneStatus {
  connected: boolean;
  bridge: { device_id?: string; version?: string; protocol?: number };
  devices: PhoneDevice[];
  pending: PhoneRequest[];
  code: PhoneCode | null;
}

export interface SshNode {
  id: number;
  name: string;
  host: string;
  user: string;
  fingerprints: string[];
  created_at: string | null;
  last_used_at: string | null;
}

/** One command Arslan ran on another machine. Kept even after the machine is
 *  revoked — forgetting a machine must not erase what was done to it. */
export interface SshAuditEntry {
  id: number;
  at: string | null;
  node_name: string | null;
  host: string;
  user: string;
  command: string;
  exit_code: number | null;
  ok: boolean;
  error: string | null;
  conversation_id: string | null;
}

/** What a confirmation card for an action asks about (0.1.45 browser / Mac;
 * 0.1.53 Mac apps through Arslan Hands; 0.1.61: looking at an app and acting in it is one
 * `desktop_app` card, for this task, the conversation or always; a risky button every time). */
export type ActionKind = "browser_site" | "mac_shortcut" | "mac_script" | "desktop_app" | "desktop_risky" | "trash";

/** One line of the delete tool's card. `changing`: a yes covers the folder, whatever is in it then. `unread`: part of it can't be read. */
export interface TrashItem { size: string; date: string; path: string; changing?: boolean; unread?: boolean }

/** 0.1.61 §A4: what a card from the permission layer carries (server permissions._ask). All absent
 *  on an old frame, which is shown and answered exactly as before. `expires_at` is Unix seconds. */
export interface CardV2Fields {
  options?: string[];
  always_label?: string;
  title?: string;
  perm_kind?: string;
  /** The choice the card starts on, when the server says one. */
  preselect?: "conversation";
  /** The MCP server whose tools a yes covers, as its choices name it. */
  server_name?: string;
  /** The one tool of that server such a yes doesn't cover: it asks at every call. */
  still_asks?: string;
  /** The detail is code that the yes runs on this Mac: drawn as code, all of it. */
  runs_code?: boolean;
  /** The delete tool's card: every item a yes moves to the Trash, as the card shows it (sizes in the user's words). */
  items?: TrashItem[];
  /** The model's one-line reason, if any: for a kind the card has no words for, it is the question (spec §A4). */
  why?: string;
  expires_at?: number;
  dedupe?: string;
}

/** SMART-3 (v0.1.64): which model call failed: the chat's own model ("chat") or a helper ("vision" and the like). */
export interface ModelCall { role: string; provider: string; model: string }

/** What Settings offers for the voice of a call: the Gemini keys that talk to Google itself, by name, and Google's voices;
 *  and `chosen`, the key that is in use now, null for the Mac's own voice. */
/** A model of a call on the server's Mac, the second ear's or the voice: `why` its download stopped, or null when the app
 *  went away meanwhile. */
export interface CallModel {
  state: "absent" | "downloading" | "stopped" | "ready" | "unfit";
  done: number;
  total: number;
  /** "wrong": what came was not the pinned file, and it was deleted. */
  why: "network" | "space" | "wrong" | "failed" | null;
}
export interface EarModel extends CallModel { offered: boolean }

export interface VoiceOptions {
  keys: { id: number; label: string }[];
  voices: string[];
  chosen: number | null;
  /** Why the last call went on with the Mac's voice after Google's; null: it did not. */
  changed?: 'limit' | 'failed' | null;
}
