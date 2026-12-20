import type { AskReason, ChoosableMode, FallbackReason, PermissionMode } from "../../api/permissionMode";

type ModeInfo<M extends PermissionMode = PermissionMode> = { mode: M; name: string; line: string; dot: string };

/** The modes a person can choose, in order, each with its dot and i18n keys. The pill, the strip and Settings read this
 *  one table. */
export const MODES: ModeInfo<ChoosableMode>[] = [
  { mode: "plan", name: "modes.plan", line: "modes.planLine", dot: "bg-subtle-foreground" },
  { mode: "ask_risky", name: "modes.askRisky", line: "modes.askRiskyLine", dot: "bg-success" },
  { mode: "full_access", name: "modes.fullAccess", line: "modes.fullAccessLine", dot: "bg-warning" },
];

/** "Ask every step": the server's strict mode. Not a choice since v0.1.67, but still one that can apply. */
export const ASK: ModeInfo<"ask"> = { mode: "ask", name: "modes.ask", line: "modes.askLine", dot: "bg-primary" };

export const modeInfo = (mode: PermissionMode): ModeInfo => MODES.find((m) => m.mode === mode) ?? ASK;

/** DELETE-BY: v0.1.69 — what a menu lists. An "Ask every step" someone chose before v0.1.67 is listed too while it
 *  is the selected one; once left it is gone. It sits at the end away from the control (first in the
 *  composer's menu, which opens upwards; last in Settings, which opens down), so coming or going it moves no other row.
 *  One nobody chose (`temporary`) is never an item.
 *  Before deleting: "ask" can still be stored without a menu, by the conversation's mode route and the Settings
 *  schema (both accept it) and by `sub_sessions._promote` (a sub-session that outlives its parent gets its chain's
 *  strictest mode). */
export const listedModes = (selected: PermissionMode, temporary: boolean, opensDown = false): ModeInfo[] =>
  selected !== "ask" || temporary ? MODES : opensDown ? [...MODES, ASK] : [ASK, ...MODES];

export const REASON: Record<Exclude<FallbackReason | AskReason, "">, string> = {
  sandbox_off: "modes.reasonSandboxOff",
  home_folder: "modes.reasonHomeFolder",
  default_unread: "modes.reasonDefaultUnread",
  chain_unread: "modes.reasonChainUnread",
};

/** SIDE-1: a side chat's id, as the server reads it whatever its row says (`phone_ids.kind_of`, `SIDE_PREFIX`). */
export const isSideChat = (conversationId: string) => conversationId.startsWith("side-");

/** A mode as the server sent it; anything else is "ask", the strict one (the server's own rule). */
export function asMode(value: unknown): PermissionMode {
  return MODES.find((m) => m.mode === value)?.mode ?? "ask";
}
