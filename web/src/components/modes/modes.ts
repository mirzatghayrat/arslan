import { Hand, List, ShieldCheck, Zap, type LucideIcon } from "lucide-react";
import type { AskReason, ChoosableMode, FallbackReason, PermissionMode } from "../../api/permissionMode";

/** `icon` tells the modes apart without colour; `tone` is a text colour, or "" for the colour of the text beside it. */
type ModeInfo<M extends PermissionMode = PermissionMode> =
  { mode: M; name: string; line: string; icon: LucideIcon; tone: string };

/** The modes a person can choose, in order, each with its icon and i18n keys. The pill, the strip and Settings read this
 *  one table. Only Full access has a colour of its own (owner, 2026-12-22); the notice that the sandbox is off beside it
 *  has the same one (ModeStrip), so the more serious state never looks the weaker. */
export const MODES: ModeInfo<ChoosableMode>[] = [
  { mode: "plan", name: "modes.plan", line: "modes.planLine", icon: List, tone: "" },
  { mode: "ask_risky", name: "modes.askRisky", line: "modes.askRiskyLine", icon: ShieldCheck, tone: "" },
  { mode: "full_access", name: "modes.fullAccess", line: "modes.fullAccessLine", icon: Zap, tone: "text-danger" },
];

/** "Ask every step": the server's strict mode. No menu lists it (not a choice since v0.1.67), but it can still apply,
 *  so it has a name and an icon. */
const ASK: Omit<ModeInfo<"ask">, "line"> = { mode: "ask", name: "modes.ask", icon: Hand, tone: "" };

export const modeInfo = (mode: PermissionMode): Omit<ModeInfo, "line"> => MODES.find((m) => m.mode === mode) ?? ASK;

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
