/**
 * The window kept the conversations' names itself until v0.1.69. Once after the update it hands them to the server, which
 * keeps them from then on. DELETE-BY: v0.1.75, with `held` in App.tsx, `api.handOverTitles` and its route.
 */
import type { PersistedThread, ServerConversation } from "./sessionPersistence";

export interface HeldTitle { conversation_id: string; title: string; by: "arslan" | "user" }

/** What is still to be handed over. Apart from the threads: their titles are the server's as soon as a list arrives. */
export const HELD_KEY = "arslan.titlesToHandOver";
export const HANDED_OVER_KEY = "arslan.titlesHandedOver";

/** The names among them: what the user typed, whatever it reads like, and Arslan's, not a placeholder. */
export function heldTitles(threads: Pick<PersistedThread, "id" | "title" | "defaultTitle" | "userTitled">[]): HeldTitle[] {
  return threads
    .filter((t) => t.title.trim() && (t.userTitled || !(t.defaultTitle || t.title === "New Session" || t.title.startsWith("Orchestration thread"))))
    .map((t) => ({ conversation_id: t.id, title: t.title, by: t.userTitled ? "user" : "arslan" }));
}

/** Hands them over unless that is done. Returns the names the server still doesn't have, by conversation: none, or all
 *  of them after a failure, which the next start tries again. */
export async function handOverTitles(threads: PersistedThread[], send: (titles: HeldTitle[]) => Promise<unknown>): Promise<Map<string, HeldTitle>> {
  let held: HeldTitle[] = [];
  try {
    if (localStorage.getItem(HANDED_OVER_KEY)) return new Map();
    const kept = localStorage.getItem(HELD_KEY);
    held = kept ? JSON.parse(kept) as HeldTitle[] : heldTitles(threads);
    if (held.length) {
      localStorage.setItem(HELD_KEY, JSON.stringify(held));
      await send(held);
    }
    localStorage.setItem(HANDED_OVER_KEY, "1");
    localStorage.removeItem(HELD_KEY);
    return new Map();
  } catch {
    return new Map(held.map((h) => [h.conversation_id, h]));
  }
}

/** The server's list with the names it could not be given yet, so they stay on screen meanwhile: the user's over Arslan's,
 *  as the server will have it. */
export const withHeld = (rows: ServerConversation[], held: Map<string, HeldTitle>): ServerConversation[] =>
  rows.map((row) => {
    const mine = held.get(row.conversation_id);
    return mine && (!row.title_by || (row.title_by === "arslan" && mine.by === "user")) ? { ...row, title: mine.title } : row;
  });
