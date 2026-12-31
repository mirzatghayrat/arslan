export interface ToolActivity {
  artifacts?: import('./api/client.types').StoredArtifact[];
  id: string;
  toolName: string;
  emoji: string;
  status: 'running' | 'completed';
  /** Raw first-step status incl. error ('running' | 'ok' | 'error') — drives the ✓/✗ on the tool card. */
  stepStatus?: 'running' | 'ok' | 'error';
  action: string;
  outputSummary: string;
  collapsed: boolean;
  /** SVG markup from a backend render_chart tool_result artifact. NEVER from LLM message text. */
  artifactSvg?: string;
  /** ECharts option object from a backend render_chart tool_result artifact (kind: "echarts"). NEVER from LLM message text. */
  artifactChart?: Record<string, unknown>;
  /** Downloadable .pptx from a backend render_deck tool_result artifact (kind: "pptx"). NEVER from LLM message text. */
  artifactPptx?: { filename: string; bytesB64: string; slides: number };
}

/** HTML deliverable from the backend stream_end frame's artifact (kind: "html", HX-2 channel).
 *  `content` is the full document text (sandboxed-iframe preview + blob download);
 *  `complete=false` marks a max-tokens-truncated doc (「⚠ 输出被截断」 badge).
 *  🔒 Populated ONLY from backend frames, NEVER from LLM message text. */
export interface HtmlArtifact {
  title: string;
  filename: string;
  content: string;
  complete: boolean;
  bytes: number;
}

/** Display info for an attachment echoed inside a SENT user bubble.
 *  previewUrl is a session-only object-URL (never persisted); when it is absent —
 *  e.g. a history-restored message — the UI falls back to a compact file chip. */
export interface MessageAttachment {
  name: string;
  kind?: 'doc' | 'image';
  previewUrl?: string;
  extractionStatus?: 'truncated' | 'empty' | 'image_unavailable';
}

/** One file of a stored user message (server: ws/protocol.attached): its name, and `status` when it wasn't read whole. */
export interface AttachedFile { name: string; status?: MessageAttachment['extractionStatus'] }

/** A turn that ended without its answer (server `turn_failures.of`): its run, whether it failed or a restart cut it short, and
 *  the reason the live view showed, a sentence or a task code; "" when it could not be shown. */
export interface TurnFailure {
  run_id?: number;
  outcome: 'failed' | 'interrupted';
  reason: string;
}

export interface Message {
  /** Session-only translations on a product-owned runtime error, never model prose. */
  errorTranslations?: Record<string, string>;
  id: string;
  sender: 'user' | 'arslan' | 'spawn';
  senderName: string;
  senderAvatar: string;
  text: string;
  timestamp: string;
  /** Attachments sent with this user message (session-only display echo; see MessageAttachment). */
  attachments?: MessageAttachment[];
  /** The files the user attached, from the history row: what a reload has in place of `attachments`. */
  attached?: AttachedFile[];
  /** The pictures the user pasted, saved by Arslan, from the history row (see PastedPictures). */
  pasted?: import('./api/client.types').PastedPicture[];
  /** Sent from a paired iPhone through the Arslan Bridge (shown "from iPhone"). */
  fromPhone?: boolean;
  /** The turn this message started ended without its answer. */
  turnFailed?: TurnFailure;
  spawnId?: string;
  /** 0.1.42: this entry is the live card of a background job (render the card, not a bubble). */
  jobId?: string;
  /** 0.1.52 S5: a practice learned in this turn (render one quiet line with undo). */
  /** INB1: a practice not in effect says why (lessons.not_in_effect: outside_content, conflicts, …). */
  learned?: { id: number; status: string; notInEffect?: string | null };
  /** 0110: a background command's end (one quiet line with its log), not a message from Arslan. */
  backgroundEnd?: import('./api/client.types').BackgroundEnd;
  /** 0.1.57: how a capability the user approved ended (one quiet line). */
  capabilityResult?: import('./api/client.types').CapabilityResult;
  /** 0.1.56 §7: Arslan proposes a changed plan for the project (a card, answered here). */
  planProposal?: import('./api/projects').PlanProposal & { projectId: string };
  /** D1 (0.1.55): what was remembered after this turn — one quiet line, never a reply. */
  remembered?: import('./api/client.types').RememberedFact[];
  /** 0.1.42: this Arslan message is the result of that background job. */
  resultOfJob?: string;
  jobOutcome?: 'done' | 'partial' | 'blocked' | 'stopped' | 'interrupted' | 'out_of_budget' | null;
  /** Run id for the trace+eval replay of this spawn deliverable; on a user message, the turn that read it as it ran. */
  runId?: number | null;
  /** The spawn's display name for this deliverable — used to seed the refine side chat. */
  spawnName?: string;
  /** S3-M1: this bubble is what a turn that was cut short had said and done: true when it was stopped, 'interrupted'
   *  when its time limit or Arslan quitting ended it — renders the muted marker under the body. */
  cancelled?: boolean | 'interrupted';
  /** It is only the beginning of what that turn had said; its run's details have it whole. */
  textCut?: boolean;
  /** K8a (2026-11-03): text this reply showed and then replaced; collapsed above the answer. */
  drafts?: import('./api/client.types').EarlierDraft[];
  /** S3-M3: the turn's usage (from the stream_end frame) — renders the small
   *  muted usage chip under the bubble body. */
  usage?: {
    tokens_in: number | null;
    tokens_out: number | null;
    tokens_total: number;
    estimated: boolean;
    usd: number | null;
  };
  routedTo?: {
    spawnId: string;
    spawnName: string;
  };
  toolActivity?: ToolActivity;
  /** 0.1.58 §1: the footer row under the reply and the steps it opens. */
  process?: import('./components/reply/ReplyFooter').ReplyProcess;
  /** 0.1.58 §2: the files this reply produced, one per path (file cards). */
  files?: import('./api/client.types').StoredArtifact[];
  /** Pictures connected servers' tools returned during this reply, with their source. */
  pictures?: import('./api/client.types').StoredArtifact[];
  /** The web pages Arslan opened for this reply (the list in its footer row). */
  openedPages?: import('./api/client.types').OpenedPage[];
  /** HTML deliverable card data (kind:"html" stream_end artifact). 🔒 Backend frames only. */
  artifactHtml?: HtmlArtifact;
  /** PA-3 structured clarification card: question + 2-4 one-click options.
   *  🔒 Backend clarify_options frames only — never parsed from LLM message text. */
  clarifyOptions?: { question: string; options: { label: string; hint?: string }[]; answered?: boolean };
  /** SBX settings: a card for a command the sandbox stopped. 🔒 Backend sandbox_card frames only. */
  sandboxCard?: import('./api/client.types').SandboxCardItem;
}

export interface Spawn {
  id: string;
  name: string;
  domain: string;
  description: string;
  status: 'idle' | 'working' | 'escalated';
  avatarEmoji: string;
  tools: string[]; // List of Tool IDs
  skills: string[]; // List of Skill IDs
  totalTasks: number;
  hasActiveChat?: boolean;
}

export interface UiRunStep {
  seq: number;
  kind: string;
  label: string;
  detail?: Record<string, unknown>;
  /** From ref.ok — tool success/failure (undefined when the step has no ok flag, e.g. route/dispatch). */
  ok?: boolean;
  durationMs: number | null;
  isSlowest: boolean;
  /** The tool's args as JSON — from detail.args_full, cut server-side at 2,000 characters. A step that was cut before its result has only
   *  its 200-character summary here. Absent once redacted. */
  argsFull?: string;
  /** Raw tool result text (may be truncated server-side) — from detail.result_raw. Absent once redacted. */
  resultRaw?: string;
  /** Tool-level error message — from detail.error. */
  error?: string;
}

export interface UiRun {
  artifacts?: import('./api/client.types').StoredArtifact[];
  id: number;
  spawnName: string | null;
  userMessage: string;
  status: string;
  totalMs: number | null;
  taskTokens: number;
  steps: UiRunStep[];
  /** Model the spawn actually used for this run (null when unknown/pre-P2/redacted). */
  model?: string | null;
  /** Provider key (openai|anthropic|gemini|zhipu…). */
  provider?: string | null;
  /** Real provider input tokens, when a non-stream call reported them. */
  tokensIn?: number | null;
  /** Real provider output tokens. */
  tokensOut?: number | null;
  /** True when taskTokens is an estimate (the common case — spawns stream). */
  tokensEstimated?: boolean;
  /** Structured error class/category, when the run failed. */
  errorKind?: string | null;
  /** Error message (truncated), when the run failed. */
  errorText?: string | null;
  /** SENSITIVE: assembled system prompt — retention-governed, null once redacted. */
  systemPrompt?: string | null;
  /** SENSITIVE: injected knowledge — retention-governed, null once redacted. */
  injectedKb?: string | null;
  /** Structured knowledge source labels injected into this run's prompt — retention-governed, null/empty once redacted. */
  injectedKbSources?: string[];
  /** Full deliverable text (M4 I-1) — present for scheduled/replay runs whose
   * conversation is unreachable from the sidebar; absent for plain live runs. */
  finalOutput?: string | null;
}

/** The sound button at the message box: none, or one that calls on a click and dictates while held. */
export type VoiceMode = 'off' | 'push_to_talk';

export interface AppSettings {
  searchProvider: string;
  /** Self-hosted SearXNG address. Plain text — an address, not a credential. */
  searchBaseUrl: string;
  /** How a chosen Tavily / SearXNG is used (0.1.63 D5). "" (saved before D5) behaves as "only". */
  apiKeySearch: string;
  githubToken: string;
  language: string;
  theme: 'dark' | 'light';
  /** Orchestrator (Arslan) may run whitelisted shell commands. Off by default. */
  orchestratorShellEnabled: boolean;
  /** S5a: the permission mode a new conversation starts in. */
  defaultPermissionMode: import('./api/permissionMode').PermissionMode;
  /** Read only: the stored default isn't a known mode, so it reads "ask". */
  defaultPermissionModeUnread?: boolean;
  /** Budget tier for one background job (0.1.43). The tier is where a job wraps up. */
  backgroundJobBudget: 'lean' | 'standard' | 'ample';
  /** Directory Arslan's file tools may work in. Empty = unset = tools not offered. */
  workspaceDir: string;
  /** S3b: the workspace is on another volume than Arslan's data, so its changes can't be undone (read only). */
  workspaceOtherVolume?: boolean;
  /** Periodic checklist turn. Default OFF; an empty checklist means no task. */
  heartbeatEnabled: boolean;
  heartbeatChecklist: string;
  /** 0.1.58 §1: raw tool input/output under a reply's steps (default off). */
  showTechnicalDetails?: boolean;
  /** May Arslan look at what is on the local network? Default OFF. */
  lanDiscoveryEnabled: boolean;
  sshEnabled: boolean;
  defaultReadEnabled: boolean;
  /** K10-1: a folder's rules (AGENTS.md / CLAUDE.md) in each turn; default on. Optional until L11-0's switch. */
  folderRulesEnabled?: boolean;
  /** L7: `/goal` and "Keep going until met"; default off. */
  goalMode?: boolean;
  voiceInputLocale: string;
  /** The sound button at the message box: none, or one that calls on a click and dictates while held. */
  voiceMode: VoiceMode;
  /** A call: silence (ms) after speech that ends a sentence. */
  voiceEndpointSilenceMs: number;
  /** The one language of a call, for the ear and the voice: a locale; "" (default) is the app's language. */
  callLanguage?: string;
  /** Which of the English voices made on this Mac a call has; "" (default) is the first (lib/callModels.ts). */
  voiceEnglish?: string;
  /** A call's voice: the provider config whose key Google's voice uses; "" (default) is this Mac's own voice. */
  voiceGoogleConfigId?: string;
  voiceGoogleVoice?: string;
  /** v0.1.66 (7): seconds a tool may run when it declares no limit of its own (10-120, default 20). */
  toolTimeoutS?: number;
  /** Per-task model slots. Empty or absent = unset, and that task keeps the exact
   *  behaviour it has today (server/services/llm_factory.py build_slot_adapter
   *  returns None, and every consumer falls through unchanged). */
  routerConfigId?: string;
  visionConfigId?: string;
  /** 0.1.58 §6: one model of the slot's config ("" = the config's own model). */
  routerModel?: string;
  visionModel?: string;
  /** Days a run's sensitive/bulky debug detail is kept before the boot sweep redacts it. Default 30. */
  runDebugRetentionDays?: number;
  /** S4.1-C: whether the inbound MCP server (exposing Arslan's read-only tools
   *  to external MCP clients like Claude Code/Codex) is enabled. Default off. */
  mcpServerEnabled: boolean;
  /** Resident shell (0.1.41): hold a sleep assertion while work is in flight. Default on. */
  keepAwakeEnabled?: boolean;
  /** Resident shell (0.1.41): native notifications while the window is hidden. Default on. */
  desktopNotificationsEnabled?: boolean;
  islandEnabled?: boolean;
  terminalSandboxEnabled?: boolean;
  /** SBX settings: sandboxed commands may use macOS's certificate checks (default off). */
  sandboxSystemCertificates?: boolean;
  memoryInConversations?: boolean;
  /** v0.1.67: sensitive entries are used too, cloud models included (default off). */
  sensitiveMemoryInConversations?: boolean;
  /** 0.1.52 S5: a learned practice is used at once (D2 tiers); off = every one waits for your OK. */
  learnedPracticesTakeEffect?: boolean;
  /** Mobile bridge: the shell runs the Arslan Bridge while this is on (default off). */
  phoneBridgeEnabled?: boolean;
  /** Comma-separated BCP-47 tags for image text recognition. Empty/unset means
   *  "follow the interface language, plus English". Deliberately a SHORT list:
   *  recognition degrades as the request widens and CJK is lost first. */
  ocrLanguages?: string;
}
