import { useEffect } from "react";
import { create } from "zustand";
import { backgroundTasksApi, type BackgroundTask } from "../../api/backgroundTasks";

const POLL_MS = 3000;
const EMPTY: BackgroundTask[] = [];

const useTasks = create<{ tasks: Record<string, BackgroundTask[]> }>(() => ({ tasks: {} }));
/** Who watches each conversation's commands: however many do, one timer asks. */
const watched = new Map<string, { by: number; timer: number }>();

export async function loadBackgroundTasks(conversationId: string): Promise<void> {
  try {
    const { tasks } = await backgroundTasksApi.list(conversationId);
    // An answer for a conversation nobody watches any more is dropped, so the list never grows past what is open.
    if (watched.has(conversationId)) useTasks.setState((s) => ({ tasks: { ...s.tasks, [conversationId]: tasks } }));
  } catch { /* keep the last list; the next poll reads it again */ }
}

/** L6 (#1266): this conversation's background commands, running first then newest first, read every few seconds while
 *  the chat is open (the list is small and local). */
export function useBackgroundTasks(conversationId: string): BackgroundTask[] {
  useEffect(() => {
    const now = watched.get(conversationId);
    if (now) now.by++;
    else {
      const timer = window.setInterval(() => { if (document.visibilityState !== "hidden") void loadBackgroundTasks(conversationId); }, POLL_MS);
      watched.set(conversationId, { by: 1, timer });
      void loadBackgroundTasks(conversationId);
    }
    return () => {
      const last = watched.get(conversationId);
      if (!last || --last.by) return;
      window.clearInterval(last.timer);
      watched.delete(conversationId);
      useTasks.setState((s) => { const { [conversationId]: _gone, ...tasks } = s.tasks; return { tasks }; });
    };
  }, [conversationId]);
  return useTasks((s) => s.tasks[conversationId] ?? EMPTY);
}
