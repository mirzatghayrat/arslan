import { useEffect, useRef, useState } from "react";
import { sideChatsApi } from "../api/sideChats";
import { conversationToOpen, OPEN_CONVERSATION_EVENT } from "../lib/openConversation";
import { subscribeOpenConversation, subscribeOpenScheduledTask } from "../lib/shell";
import { refreshConversations } from "./useConversationIndex";
import { isSideTab, useWorkbench, type SideTab, type WorkbenchTab } from "../stores/workbenchStore";

type Thread = { id: string; archived?: boolean };

/** The main chat of a side chat: the one of `threads` whose list on the server holds it, the likeliest asked first (the one
 *  the panel already lists it under, then the one in front). None for a deleted one, and none under an archived main chat. */
async function mainChatOf(id: SideTab, threads: Thread[]): Promise<string | null> {
  const { sides, at } = useWorkbench.getState();
  const first = [Object.keys(sides).find((p) => sides[p].some((c) => c.conversation_id === id)), at];
  const rank = (t: Thread) => { const n = first.indexOf(t.id); return n < 0 ? first.length : n; };
  for (const thread of threads.filter((t) => !t.archived).sort((a, b) => rank(a) - rank(b))) {
    const list = await sideChatsApi.list(thread.id).catch(() => []);
    if (list.some((c) => c.conversation_id === id)) return thread.id;
  }
  return null;
}

/** A clicked desktop notification (0.1.41), and an in-app link to an earlier conversation (0.1.52 S3), lead to the same places: a
 *  conversation the user has and has not archived. A ref keeps the one subscription
 *  pointed at the current threads and handlers. App's own wiring, a hook of its own so it is tested as App uses it.
 *  A side chat, which the Island names when its card waits, is in no list of conversations: its main chat opens, with its tab
 *  in front. One closed a moment ago, still in its six seconds of Undo, is not brought back (`loadSides` leaves it out).
 *  One the window doesn't know yet (a scheduled task's first run while it was hidden): the list is asked for again, and it
 *  opens once it is in it.
 *  SUB5a: a scheduled task paused because its conversation was deleted opens the task on the Scheduled page instead. */
export function useNotificationRoutes({ threads, selectConversation, openScheduledTask }: {
  threads: Thread[];
  selectConversation: (id: string) => void;
  openScheduledTask?: (taskId: number) => void;
}) {
  const route = useRef<(id: string) => void>(() => {});
  const latest = useRef(0);
  route.current = (id: string) => {
    const press = ++latest.current;
    const target = conversationToOpen(id, threads);
    if (target) selectConversation(target);
    else if (isSideTab(id as WorkbenchTab)) void openSideChat(id as SideTab, press);
    else if (!threads.some((t) => t.id === id)) void openNew(id, press);
  };
  const [awaited, setAwaited] = useState<{ id: string; press: number } | null>(null);
  const openNew = async (id: string, press: number) => {
    const rows = await refreshConversations().catch(() => []);
    if (rows.some((row) => row.conversation_id === id)) setAwaited({ id, press });     // App has it with these rows
  };
  useEffect(() => {
    if (!awaited || !threads.some((t) => t.id === awaited.id)) return;
    setAwaited(null);
    if (awaited.press === latest.current) route.current(awaited.id);                   // else something else was pressed meanwhile
  }, [awaited, threads]);
  const openSideChat = async (id: SideTab, press: number) => {
    const main = await mainChatOf(id, threads);
    if (!main) return;
    const panel = useWorkbench.getState();
    await panel.loadSides(main).catch(() => { /* not listed: nothing opens */ });
    const listed = useWorkbench.getState().sides[main]?.some((c) => c.conversation_id === id);
    if (!listed || press !== latest.current) return;      // or something else was pressed meanwhile
    selectConversation(main);
    panel.enter(main);                                    // its own row first, or the tab would land in the chat being left
    panel.openSide(main, id);
  };
  const toTask = useRef(openScheduledTask);
  toTask.current = openScheduledTask;
  useEffect(() => subscribeOpenConversation((id) => route.current(id)), []);
  useEffect(() => subscribeOpenScheduledTask((taskId) => toTask.current?.(taskId)), []);
  useEffect(() => {
    const onLink = (event: Event) => {
      const id = (event as CustomEvent<string>).detail;
      if (typeof id === "string" && id) route.current(id);
    };
    window.addEventListener(OPEN_CONVERSATION_EVENT, onLink);
    return () => window.removeEventListener(OPEN_CONVERSATION_EVENT, onLink);
  }, []);
}
