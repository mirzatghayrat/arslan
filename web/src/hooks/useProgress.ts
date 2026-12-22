import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api/client";
import { PROACTIVE_CHANGED } from "../api/proactive";
import { progressApi } from "../api/progress";
import type { ProgressDays, ProgressList, ProgressRunDetail } from "../api/progress.types";

const ACTIVE_MS = 10_000;
const IDLE_MS = 30_000;
/** As useWaiting: a change is announced as it is sent, and the server may not have applied it yet. */
const AGAIN_MS = 1_500;

interface Answer<T> { key: string | null; data: T | null; error: Error | null }

/** What `read` answers for `key` (null: nothing is asked for): now, every `pollMs(data)` while the window shows, when it shows again
 *  and when a card or a reminder changes. Another key drops the old answer at once; a late answer of an older request is dropped; a
 *  failed refresh keeps what is shown, with its error. */
function useAnswer<T>(key: string | null, read: () => Promise<T>, pollMs: (data: T) => number | null) {
  const [answer, setAnswer] = useState<Answer<T>>({ key: null, data: null, error: null });
  const [asked, setAsked] = useState(0);
  const mine = answer.key === key ? answer : { key, data: null, error: null };
  const every = mine.data === null ? IDLE_MS : pollMs(mine.data);
  useEffect(() => {
    if (key === null) return;
    let left = false;
    let latest = 0;
    const load = () => {
      const now = ++latest;
      const current = () => !left && now === latest;
      read().then((data) => { if (current()) setAnswer({ key, data, error: null }); })
        .catch((error: Error) => { if (current()) setAnswer((old) => ({ key, data: old.key === key ? old.data : null, error })); });
    };
    load();
    let again: ReturnType<typeof setTimeout> | undefined;
    const onChange = () => { load(); clearTimeout(again); again = setTimeout(load, AGAIN_MS); };
    const onShown = () => { if (document.visibilityState !== "hidden") load(); };
    window.addEventListener(PROACTIVE_CHANGED, onChange);
    document.addEventListener("visibilitychange", onShown);
    return () => {
      left = true; clearTimeout(again);
      window.removeEventListener(PROACTIVE_CHANGED, onChange); document.removeEventListener("visibilitychange", onShown);
    };
  }, [key, read, asked]);
  const reload = useCallback(() => setAsked((n) => n + 1), []);
  useEffect(() => {
    if (key === null || every === null) return;
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") reload(); }, every);
    return () => clearInterval(timer);
  }, [key, every, reload]);
  return { data: mine.data, error: mine.error, reload };
}

const active = (state: string) => state === "running" || state === "waiting";

export interface ProgressListView {
  status: "loading" | "ready" | "error";
  list: ProgressList | null;
  /** Loaded, and nothing waits and no task ran in these days. */
  empty: boolean;
  /** The last refresh failed: what is shown is from before it. */
  stale: boolean;
  error: Error | null;
  reload: () => void;
}

/** The tasks of the last 7 or 30 days. */
export function useProgressList(days: ProgressDays): ProgressListView {
  const read = useCallback(() => progressApi.list(days), [days]);
  const { data: list, error, reload } = useAnswer(`list:${days}`, read, ({ waiting, totals }) =>
    waiting.length > 0 || totals.running > 0 ? ACTIVE_MS : IDLE_MS);
  return {
    status: list ? "ready" : error ? "error" : "loading", list, empty: list !== null && !list.waiting.length && !list.rows_total,
    stale: list !== null && error !== null, error, reload,
  };
}

export interface ProgressRunView {
  /** "missing": there is no such run (any more). */
  status: "idle" | "loading" | "missing" | "ready" | "error";
  run: ProgressRunDetail | null;
  /** Arslan ended while it ran: no end, no duration and no steps. */
  crashed: boolean;
  stale: boolean;
  error: Error | null;
  reload: () => void;
}

/** One task (null: none is open). An ended one isn't polled. */
export function useProgressRun(runId: number | null): ProgressRunView {
  const read = useCallback(() => progressApi.run(runId as number), [runId]);
  const { data, error, reload } = useAnswer(runId === null ? null : `run:${runId}`, read, ({ state }) =>
    active(state) ? ACTIVE_MS : null);
  const missing = error instanceof ApiError && error.status === 404;
  const run = missing ? null : data;
  return {
    status: runId === null ? "idle" : missing ? "missing" : run ? "ready" : error ? "error" : "loading",
    run, crashed: run?.crashed ?? false, stale: run !== null && error !== null, error, reload,
  };
}
