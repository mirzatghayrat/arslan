import { useEffect } from "react";
import { request } from "../../api/client";
import type { SideChat } from "../../api/sideChats";
import { useWorkbench } from "../../stores/workbenchStore";

const REFRESH_MS = 5_000;

/**
 * Which of a conversation's side chats wait on the person, told to the store for their tabs and the title bar's button. The
 * tab on screen (`shown`) knows from its own socket; the others have none, so the server is asked: at once when the tab on
 * screen changes, then every five seconds. A conversation with no side chat asks nothing.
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
        const rows = await request<{ conversation_id?: string }[]>("/approvals/pending");
        if (!alive || !Array.isArray(rows)) return;
        const waiting = new Set(rows.map((r) => r.conversation_id));
        for (const id of asked) useWorkbench.getState().setSideWaiting(id, waiting.has(id));
      } catch { /* keep what is known */ }
    };
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [ids]);
}
