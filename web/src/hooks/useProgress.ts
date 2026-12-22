import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { PROACTIVE_CHANGED } from "../api/proactive";
import { progressApi } from "../api/progress";
import type { ProgressDays, ProgressList, ProgressRunDetail } from "../api/progress.types";

const ACTIVE_MS = 10_000;
const IDLE_MS = 30_000;
/** As useWaiting: a change is announced as it is sent, and the server may not have applied it yet. */
const AGAIN_MS = 1_500;
/** A request that never answers would hold the polls back for good. */
const ANSWER_MS = 60_000;

interface Answer<T> { key: string | null; data: T | null; error: Error | null }

/** What `read` answers for `key` (null: nothing is asked for): now, every `pollMs(data)`, when the window shows again and when a card
 *  or a reminder changes; never while it is hidden. Another key drops the old answer at once. An answer is taken when it was asked for
 *  after the one shown, though a newer request is under way: changes can come faster than answers. A poll waits for the request under
 *  way, for ANSWER_MS at most, then it counts as failed; a failed refresh keeps what is shown, with its error. */
function useAnswer<T>(key: string | null, read: () => Promise<T>, pollMs: (data: T) => number) {
  const [answer, setAnswer] = useState<Answer<T>>({ key: null, data: null, error: null });
  const ask = useRef({ load: () => {}, poll: () => {} });
  const mine = answer.key === key ? answer : { key, data: null, error: null };
  const every = mine.data === null ? IDLE_MS : pollMs(mine.data);
  useEffect(() => {
    if (key === null) return;
    let asked = 0;
    let shown = 0;
    const underWay = new Map<number, ReturnType<typeof setTimeout>>();
    const load = () => {
      if (document.visibilityState === "hidden") return;
      const now = ++asked;
      const land = (next: (old: Answer<T>) => Answer<T>) => {
        if (!underWay.has(now)) return;
        clearTimeout(underWay.get(now));
        underWay.delete(now);
        if (now < shown) return;
        shown = now;
        setAnswer(next);
      };
      const fail = (error: Error) => land((old) => ({ key, data: old.key === key ? old.data : null, error }));
      underWay.set(now, setTimeout(() => fail(new Error("no answer")), ANSWER_MS));
      read().then((data) => land(() => ({ key, data, error: null })), fail);
    };
    ask.current = { load, poll: () => { if (underWay.size === 0) load(); } };
    load();
    let again: ReturnType<typeof setTimeout> | undefined;
    const onChange = () => { load(); clearTimeout(again); again = setTimeout(load, AGAIN_MS); };
    window.addEventListener(PROACTIVE_CHANGED, onChange);
    document.addEventListener("visibilitychange", load);
    return () => {
      clearTimeout(again); underWay.forEach(clearTimeout); underWay.clear(); ask.current = { load: () => {}, poll: () => {} };
      window.removeEventListener(PROACTIVE_CHANGED, onChange); document.removeEventListener("visibilitychange", load);
    };
  }, [key, read]);
  useEffect(() => {
    if (key === null) return;
    const timer = setInterval(() => ask.current.poll(), every);
    return () => clearInterval(timer);
  }, [key, every]);
  const reload = useCallback(() => ask.current.load(), []);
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

/** One task (null: none is open). An ended one is still asked for: its summary can come later, and an undo changes it. */
export function useProgressRun(runId: number | null): ProgressRunView {
  const read = useCallback(() => progressApi.run(runId as number), [runId]);
  const { data, error, reload } = useAnswer(runId === null ? null : `run:${runId}`, read, ({ state }) =>
    active(state) ? ACTIVE_MS : IDLE_MS);
  const missing = error instanceof ApiError && error.status === 404;
  const run = missing ? null : data;
  return {
    status: runId === null ? "idle" : missing ? "missing" : run ? "ready" : error ? "error" : "loading",
    run, crashed: run?.crashed ?? false, stale: run !== null && error !== null, error, reload,
  };
}
