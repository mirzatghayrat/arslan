import { request } from "./client";

export type MemoryScope = { kind: "global" | "project" | "domain"; id: string | null };
export type MemoryStatus = "proposed" | "active" | "paused" | "superseded" | "expired" | "deleted" | "quarantined";
export interface StyleReference {
  source_kind: "file" | "url" | "library" | "artifact";
  source_ref: string;
  polarity: "positive" | "negative";
  rationale: string;
  interpretation: "tentative" | "confirmed";
}
export interface MemoryWrite {
  content: string;
  kind: "preference" | "project_fact" | "style_rule" | "experience";
  scope: MemoryScope;
  sensitivity: "normal" | "sensitive" | "unknown";
  use_policy: "local_only" | "cloud_allowed";
  sensitive_acknowledged?: boolean;
  topic?: string | null;
  style_reference?: StyleReference | null;
  /** 0.1.52: membership of the always-in-view sets (global preference / experience only). */
  core?: "about_you" | "notes" | null;
  valid_from?: string | null;
  review_at?: string | null;
  expires_at?: string | null;
}
export interface MemoryEntry extends Omit<MemoryWrite, "sensitivity" | "use_policy" | "content"> {
  content: string | null;
  id: string;
  version: number;
  revision_id: string;
  status: MemoryStatus;
  sensitivity: "normal" | "sensitive" | "unknown" | "secret";
  use_policy: "local_only" | "cloud_allowed" | "never";
  confirmed_at: string | null;
  valid_from: string | null;
  review_at: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
  /** I5: how many entries this Memory-list row stands for (copies of the same words, kind and scope); Delete takes
   *  them all. Only the list sets it. */
  copies?: number;
  /** I5 (#1116 round 3): a Memory-list row's tags, from its copies; only the list sets them. The row's own
   *  `sensitivity`, `use_policy` and `core` are its lead copy's, for Edit and Keep in view only. */
  strictest_sensitivity?: MemoryEntry["sensitivity"];
  /** The loosest use among the row's active copies: what is in effect. */
  loosest_use?: MemoryEntry["use_policy"];
  /** The set when any active copy is in view. */
  in_view?: MemoryWrite["core"];
  /** Each active in-view copy with its own values, for "Take out of view" (empty for a single entry). */
  in_view_copies?: MemoryEntry[];
  /** Each active copy, for Pause (empty for a single entry). */
  active_copies?: MemoryEntry[];
  /** The copies differ in use or in view. */
  copies_differ?: boolean;
  /** v0.1.68: the upgrade put it back in use (0112) and nothing has changed it since. */
  brought_back?: boolean;
  /** B1 provenance: `reference` names the conversation, message, run, task and tool it came from; `observed_at` is when. */
  sources: { id: string; revision_id: string; kind: string; author: string; reference: Record<string, unknown>; observed_at: string | null }[];
  /** When the user said it, when that was on a call: the ear may have written down another voice in the room. */
  from_call?: string | null;
  /** How it became active: user_form, explicit_user_request, auto_noticed, arslan_note, arslan_about_you (null while proposed). */
  confirmation_kind?: string | null;
  /** v0.1.69: whose words it holds: owner, arslan, kept (from a text the user pasted), read (written by Arslan
   *  with others' text in view); null when not known. */
  origin?: string | null;
  /** v0.1.69: paused only because it goes against this note, which weighs more; the user never turned it off. `content`
   *  is null once that one no longer says so. */
  against?: { id: string; content: string | null } | null;
  /** 0.1.55 §13: turns this week whose context carried it (from the turn receipts). */
  uses_this_week?: number;
  last_used_at?: string | null;
}
/** GET /memory/stats (0.1.55 §13): the Memory page's right rail. */
export interface MemoryStats {
  days: number;
  retrievals: number;
  conversations: number;
  new_entries: number;
  user_edits: number;
  core: Record<"about_you" | "notes", { used: number; cap: number; entries: number; left_out: number }>;
  remember_in_conversations: boolean;
  /** Sensitive entries are used too: their own switch and remember-me, both on. */
  sensitive_in_conversations: boolean;
  materials: { count: number; latest: string | null };
  notes: { count: number; latest: string | null };
}
export interface ProjectInput {
  name: string;
  kind: "general" | "software" | "research" | "design";
  summary: string;
  workspace_ref: string | null;
  app_binding: { app_id: string | null; bundle_id: string | null; connection_id?: string | null;
    version_id?: string | null; platform?: "IOS" | "MAC_OS" | "TV_OS" | "VISION_OS" | null } | null;
  /** 0.1.56: the level template, and what "done" means in one sentence. */
  template?: ProjectTemplate | null;
  finish_line?: string | null;
}
export type ProjectTemplate = "game" | "app" | "website" | "research" | "writing" | "video" | "skill" | "trip" | "job" | "other";
export interface Project extends ProjectInput {
  id: string;
  version: number;
  status: "active" | "archived";
  updated_at: string;
  stage?: "idea" | "active" | "done" | "dropped";
  paused?: boolean;
  /** #1378: it held whole types before v0.1.69 and holds the materials they had then; its page says so once. */
  materials_notice?: boolean;
}
export interface ConversationContext {
  conversation_id: string;
  version: number;
  project_id: string | null;
  no_memory: boolean;
  no_learning: boolean;
  temporary: boolean;
  /** 0.1.52: read-only — normal memory is used in every conversation (Settings › Memory). */
  memory_by_default?: boolean;
}
export interface MemoryProposal {
  id: number;
  target_id: string;
  target_version: number;
  candidate: MemoryWrite | null;
  reason: string;
  /** v0.1.66 duplicates review: INB2's own reason (external_seen, not_present, sensitive) beside a duplicate's or contradiction's. */
  waits_because?: string | null;
  entry: MemoryEntry;
}
export interface MemoryRevision {
  id: string; version: number; content: string | null; change_reason: string; created_at: string;
  style_reference?: StyleReference | null;
}
const json = (method: string, body: unknown) => ({ method, body: JSON.stringify(body) });
// Every field the API writes must be carried: an edit that dropped template / finish_line
// would clear them (the API stores what it is sent).
const projectBody = ({ name, kind, summary, workspace_ref, app_binding, template, finish_line }: ProjectInput): ProjectInput =>
  ({ name, kind, summary, workspace_ref, app_binding, template: template ?? null, finish_line: finish_line ?? null });
export const companionApi = {
  projects: (includeArchived = false) => request<Project[]>(`/projects${includeArchived ? "?include_archived=true" : ""}`),
  createProject: (body: ProjectInput) => request<Project>("/projects", json("POST", projectBody(body))),
  editProject: (project: Project, body: ProjectInput, status = project.status) => request<Project>(
    `/projects/${encodeURIComponent(project.id)}`, json("PUT", { expected_version: project.version, project: projectBody(body), status })),
  memories: (offset = 0) => request<MemoryEntry[]>(`/memory/entries?limit=100&offset=${offset}`),
  /** v0.1.66 (duplicates): one that repeats or contradicts an entry you have is not added; it waits against that
   *  entry (`status` "proposed", `reason` same_as_existing / contradicts, `proposal_id`). */
  createMemory: (body: MemoryWrite) => request<MemoryEntry & { reason?: string | null; proposal_id?: number }>(
    "/memory/entries", json("POST", body)),
  editMemory: (entry: MemoryEntry, body: MemoryWrite, confirmScopeChange: boolean) => request<MemoryEntry>(
    `/memory/entries/${encodeURIComponent(entry.id)}`, json("PUT", {
      expected_version: entry.version, memory: body, confirm_scope_change: confirmScopeChange,
    })),
  setMemoryStatus: (entry: MemoryEntry, status: "active" | "paused") => request<MemoryEntry>(
    `/memory/entries/${encodeURIComponent(entry.id)}/status`, json("POST", { expected_version: entry.version, status })),
  // I5: the row's copies all go, and the server refuses if that is no longer how many (the confirmation said it).
  deleteMemory: (entry: MemoryEntry) => request(`/memory/entries/${encodeURIComponent(entry.id)}?expected_version=${entry.version}&expected_copies=${entry.copies ?? 1}`,
    { method: "DELETE" }),
  /** The notes the v0.1.68 upgrade put back in use, however old, until they are kept, deleted or changed. */
  broughtBack: () => request<MemoryEntry[]>("/memory/entries?limit=500&brought_back=true"),
  /** The entries always in view, however old. */
  inView: () => request<MemoryEntry[]>("/memory/entries?limit=500&in_view=true"),
  keepBroughtBack: () => request<{ kept: number }>("/memory/brought-back/keep", { method: "POST" }),
  /** Several rows at once, each as `deleteMemory` takes one. `left`: the ids changed since the page showed them. */
  deleteMemories: (entries: MemoryEntry[]) => request<{ deleted: string[]; left: string[] }>("/memory/entries/delete",
    json("POST", { entries: entries.map(entry => ({ id: entry.id, expected_version: entry.version, expected_copies: entry.copies ?? 1 })) })),
  history: (entryId: string) => request<MemoryRevision[]>(`/memory/entries/${encodeURIComponent(entryId)}/history`),
  proposals: (offset = 0) => request<MemoryProposal[]>(`/memory/proposals?limit=100&offset=${offset}`),
  /** 0.1.52: facts noticed before memory took effect at once, waiting for the user's choice. */
  memoryStats: (days = 7) => request<MemoryStats>(`/memory/stats?days=${days}`),
  noticedEarlier: () => request<{ count: number }>(`/memory/noticed-earlier`),
  acceptNoticedEarlier: () => request<{ accepted: number }>(`/memory/noticed-earlier/accept`, { method: "POST" }),
  /** `expectedVersion`: the version the chat line or Memory's row showed (INB2, #475 review); the server
   *  refuses an answer to an entry that changed since. */
  resolveProposal: (id: number, accept: boolean, sensitive: boolean, cloud: boolean, expectedVersion?: number) => request(
    `/memory/proposals/${id}/resolve`, json("POST", { accept, sensitive_acknowledged: sensitive,
      use_policy: cloud ? "cloud_allowed" : "local_only",
      ...(expectedVersion != null ? { expected_version: expectedVersion } : {}) })),
  context: (conversationId: string) => request<ConversationContext>(`/conversations/${encodeURIComponent(conversationId)}/context`),
  /** SB1-2: pin or unpin a conversation in the sidebar (its own route: allowed while it runs, never bumps `version`). */
  pin: (conversationId: string, pinned: boolean) =>
    request<{ conversation_id: string; pinned: boolean }>(`/conversations/${encodeURIComponent(conversationId)}/pin`,
      json("PUT", { pinned })),
  saveContext: (context: ConversationContext, changes: Partial<ConversationContext>) => {
    // memory_by_default is read-only (a global setting); the server refuses unknown fields.
    const { conversation_id, version, memory_by_default: _readOnly, ...settings } = { ...context, ...changes };
    void _readOnly;
    return request<ConversationContext>(`/conversations/${encodeURIComponent(conversation_id)}/context`,
      json("PUT", { ...settings, expected_version: version }));
  },
};
