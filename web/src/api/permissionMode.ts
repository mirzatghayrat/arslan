import { request } from "./client";

export type PermissionMode = "plan" | "ask" | "ask_risky" | "full_access";
/** What a person can choose (v0.1.67); the server still knows "ask". */
export type ChoosableMode = Exclude<PermissionMode, "ask">;
/** Why "Ask only when risky" runs as "Ask every step" for now ("" = it doesn't). */
export type FallbackReason = "" | "sandbox_off" | "home_folder";       // #1266 row 3: no undo is `undo_off`
/** Why it is "ask" though nobody chose that: the stored default, or a mode on the conversation's chain, can't be read. */
export type AskReason = "" | "default_unread" | "chain_unread";
/** S5a: `own` (null = the default), `chosen` (own or the default, narrowed by a parent), `mode` (what applies now),
 *  `fallback`, `ask_reason`, `undo_off` (#1266 row 3: undo can't save this folder; a notice, nothing asks more), `no_sandbox`
 *  (the sandbox can't start on this Mac) and `previous` (what Plan's Start restores; null = the default). */
export type ModeState = {
  own: PermissionMode | null; chosen: PermissionMode; mode: PermissionMode;
  fallback: FallbackReason; ask_reason?: AskReason; undo_off?: boolean; no_sandbox?: boolean; previous: PermissionMode | null;
};

const path = (id: string) => `/conversations/${encodeURIComponent(id)}/permission-mode`;

/** S5a: this conversation's permission mode. Set from the desktop window only. */
export const permissionModeApi = {
  get: (id: string) => request<ModeState>(path(id)),
  set: (id: string, mode: ChoosableMode) =>
    request<ModeState>(path(id), { method: "PUT", body: JSON.stringify({ mode }) }),
  start: (id: string) => request<ModeState>(`${path(id)}/start`, { method: "POST" }),
};
