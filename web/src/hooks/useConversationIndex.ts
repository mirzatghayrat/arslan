import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { announceProactiveChange } from "../api/proactive";
import type { ServerConversation } from "../lib/sessionPersistence";
import { metaFrom, type ConversationMeta } from "../lib/conversationMeta";

const LISTED_EVENT = "arslan-conversations-listed";

let asks = 0, taken = 0;

/** The server's list, and what tells whether one asked for later was taken in before it: then this one is old. */
async function list(): Promise<{ rows: ServerConversation[]; ask: number }> {
  const ask = ++asks;
  return { rows: await api.listConversations(), ask };
}

/** The conversations the server has now, asked for outside the regular polling; the window's list takes them in at once. */
export async function refreshConversations(): Promise<ServerConversation[]> {
  const listed = await list();
  window.dispatchEvent(new CustomEvent(LISTED_EVENT, { detail: listed }));
  return listed.rows;
}

const naming = new Set<string>();

/** A reply ended in a conversation with no name: Arslan gives it one a few seconds later, so the list is asked for sooner
 *  than the polling would, until the name is in it. */
export async function awaitName(id: string, waits = [1500, 2000, 3000]): Promise<void> {
  if (naming.has(id)) return;
  naming.add(id);
  try {
    for (const wait of waits) {
      await new Promise((done) => setTimeout(done, wait));
      const rows = await refreshConversations().catch(() => []);
      if (rows.find((row) => row.conversation_id === id)?.title_by) return;
    }
  } finally { naming.delete(id); }
}

/** The server's conversation list, kept fresh while the window is visible: each conversation's
 *  kind and state for the sidebar's glyphs, and conversations started elsewhere (a task handed over
 *  from the iPhone) so they appear without a restart. Failures keep the last good list. */
export function useConversationIndex(intervalMs = 8000, section: string | null = null, threadId: string | null = null) {
  // INB4: the open conversation is on screen only while the chat section shows it.
  const openId = section === "arslan" ? threadId : null;
  const [rows, setRows] = useState<ServerConversation[]>([]);
  const [meta, setMeta] = useState<Record<string, ConversationMeta>>({});
  const [visible, setVisible] = useState(() => typeof document === "undefined" || document.visibilityState !== "hidden");
  const [polls, setPolls] = useState(0);
  useEffect(() => {
    let cancelled = false;
    const take = ({ rows: next, ask }: { rows: ServerConversation[]; ask: number }) => {
      if (ask < taken || !Array.isArray(next)) return;
      taken = ask;
      setRows(next); setMeta(metaFrom(next)); setPolls((n) => n + 1);
    };
    let busy = false;      // this run's own: React's strict mode runs the effect twice, and the first run's request is dropped
    const load = async () => {
      if (busy || (typeof document !== "undefined" && document.visibilityState === "hidden")) return;
      busy = true;
      try {
        const next = await list();
        if (!cancelled) take(next);
      } catch { /* offline or booting: keep the last good list */ }
      finally { busy = false; }
    };
    void load();
    const timer = setInterval(load, intervalMs);
    const onVisible = () => { setVisible(document.visibilityState !== "hidden"); if (document.visibilityState === "visible") void load(); };
    const onListed = (event: Event) => take((event as CustomEvent<{ rows: ServerConversation[]; ask: number }>).detail);
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener(LISTED_EVENT, onListed);
    return () => {
      cancelled = true; clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible); window.removeEventListener(LISTED_EVENT, onListed);
    };
  }, [intervalMs]);
  // INB4/INB5: the conversation the window shows is seen. The server marks its newest message each time it opens, whatever it
  // reads (a stopped job or a failed turn stops waiting on you too, #590 review F1), when the window shows again, and when it starts
  // reading "done, not seen" or "waiting" while open. A clean reply then reads idle (a chat) or done (a job) at once, without
  // waiting for the next poll. Only conversations the server lists are marked (a new one has nothing to mark yet), a live card
  // is marked once rather than on every poll, and a mark that failed is tried again after the next poll (#589 F3).
  const known = openId !== null && openId in meta;
  const openState = openId ? meta[openId]?.state : undefined;
  const marked = useRef<{ id: string; state: string | undefined } | null>(null);
  useEffect(() => {
    if (!openId || !visible) { marked.current = null; return; }
    if (!known) return;
    const prior = marked.current;
    marked.current = { id: openId, state: openState };       // what it reads now, marked or not, so the next reply or card marks again
    if (prior?.id === openId && (prior.state === openState || !ATTENTION.has(openState ?? ""))) return;
    api.markConversationSeen(openId).then(() => {
      // #605 review F4: opening a conversation counts as handling what it held (Q8), so the badge on Progress follows at once.
      announceProactiveChange();
      setMeta((all) => all[openId]?.state !== "done_unseen" ? all
        : { ...all, [openId]: { ...all[openId], state: all[openId].kind === "task" ? "done" : "idle" } });
    },
    () => { marked.current = null; /* tried again after the next poll */ });
  }, [openId, known, openState, visible, polls]);
  return { rows, meta };
}

/** States that ask for a fresh mark while the conversation stays open. */
const ATTENTION = new Set(["done_unseen", "waiting"]);
