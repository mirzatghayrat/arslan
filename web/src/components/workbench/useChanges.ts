import { useCallback, useEffect, useRef, useState } from "react";
import { filesApi, type ConversationChangeTurn, type RepoChanges as Repo } from "../../api/files";
import { ApiError } from "../../api/client";

/** Reloads this often while shown, as the panel's file poll: a turn's checkpoint is written after the turn ends
 * (host_run's finally), so the reload at its end can come before it (review of PR 545). */
export const CHANGES_MS = 10_000;
const NONE: ConversationChangeTurn[] = [];

export interface Changes {
  turns: ConversationChangeTurn[]; repo: Repo | null;
  /** The turns were asked for and answered (or could not be): "nothing" can be said. */
  ready: boolean;
  reload: () => Promise<void>;
}

/**
 * What each turn changed in the user's folders (the S3 checkpoints), and the folder as a git repo (DIFF2). Both are kept
 * with the conversation they were asked for: another one's answer is never drawn, not even for the first render after a
 * switch, and one that comes late is dropped (reviews of #545 and #588).
 */
export function useChanges(conversationId: string, { shown, files, items }: { shown: boolean; files: number; items: number }): Changes {
  const [turnsFor, setTurnsFor] = useState<{ id: string; turns: ConversationChangeTurn[] } | null>(null);
  const [repoFor, setRepoFor] = useState<{ id: string; repo: Repo | null } | null>(null);
  const current = useRef(conversationId);
  current.current = conversationId;
  const asking = useRef<string | null>(null);

  const reload = useCallback(async () => {
    const asked = conversationId;
    try {
      // Deferred into the promise so an unavailable client (offline, or a test's partial mock) is a rejection.
      const found = await Promise.resolve().then(() => filesApi.changes(asked));
      if (current.current === asked) setTurnsFor({ id: asked, turns: found.turns });
    } catch (err) {
      if (current.current !== asked) return;
      // "No such conversation" (a new one) is an empty list; any other failure keeps this conversation's last one.
      const gone = err instanceof ApiError && err.status === 404;
      setTurnsFor((last) => (!gone && last?.id === asked ? last : { id: asked, turns: NONE }));
    }
  }, [conversationId]);
  useEffect(() => { if (shown) void reload(); }, [shown, reload, files, items]);

  // The repo on its own timer, never per chat item, and one request at a time per conversation: a large repo's first
  // answer can take longer than the poll (#588 review, F4).
  const loadRepo = useCallback(async () => {
    const asked = conversationId;
    if (asking.current === asked) return;
    asking.current = asked;
    try {
      const found = await Promise.resolve().then(() => filesApi.repoChanges(asked));
      if (current.current === asked) setRepoFor({ id: asked, repo: found.repo });
    } catch { /* keep the last answer */ } finally {
      if (asking.current === asked) asking.current = null;
    }
  }, [conversationId]);
  useEffect(() => { if (shown) void loadRepo(); }, [shown, loadRepo]);

  useEffect(() => {
    if (!shown) return;
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") { void reload(); void loadRepo(); } }, CHANGES_MS);
    return () => clearInterval(timer);
  }, [shown, reload, loadRepo]);

  const own = turnsFor?.id === conversationId;
  return { turns: own ? turnsFor.turns : NONE, repo: repoFor?.id === conversationId ? repoFor.repo : null, ready: own, reload };
}
