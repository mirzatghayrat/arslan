import { useEffect } from "react";
import { request } from "../../api/client";
import type { SideChat } from "../../api/sideChats";
import { useWorkbench } from "../../stores/workbenchStore";

const REFRESH_MS = 5_000;

/**
 * Which of a conversation's side chats wait on the person, told to the store for their tabs and the title bar's button. The
 * tab on screen (`shown`) knows from its own socket; the others have none, so the server is asked: at once when the tab on
 * screen changes and when the window is looked at again, then every five seconds. A conversation with no side chat asks
 * nothing, and neither does a hidden window. The panel is the one that calls this, once for the window; of the answer it
 * uses which conversation waits and until when, never the card, which its own socket brings.
 */
export function useSidesWaiting(sides: SideChat[], shown: string | null): void {
  const ids = sides.map((c) => c.conversation_id).filter((id) => id !== shown).join("\n");
  useEffect(() => {
    if (!ids) return;
    const asked = ids.split("\n");
    let alive = true;
    const load = async () => {
      if (document.visibilityState === "hidden") return;
      try {
        const rows = await request<{ conversation_id?: string; expires_at?: number }[]>("/approvals/pending");
        if (!alive || !Array.isArray(rows)) return;
        for (const id of asked) {
          const until = rows.filter((r) => r.conversation_id === id).map((r) => (r.expires_at ?? Infinity) * 1000);
          useWorkbench.getState().setSideWaiting(id, until.length ? Math.min(...until) : null);
        }
      } catch { /* keep what is known */ }
    };
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    const looked = () => void load();
    document.addEventListener("visibilitychange", looked);
    return () => { alive = false; clearInterval(timer); document.removeEventListener("visibilitychange", looked); };
  }, [ids]);
}
