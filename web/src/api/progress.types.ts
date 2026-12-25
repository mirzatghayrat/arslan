import type { RunChangesOut, StoredArtifact } from "./client.types";

/** The progress page's answers (server/services/progress_page.py). Times are UTC ("Z"), days the owner's local dates, durations
 *  whole milliseconds, money US dollars. null is always "not known" or "none", never zero. */

export type ProgressDays = 7 | 30;
/** "ended": it isn't going any more, and how it ended isn't known: a job's attempt from before v0.1.68 that the user resumed, changed or
 *  cancelled afterwards, or one that was at work when a backup was made that is in use now. Never shown as done or as stopped. */
export type ProgressState = "waiting" | "running" | "done" | "stopped" | "failed" | "ended";

/** Why a run stopped or failed: a code to translate, its detail (a limit's name, a provider problem), and the stored error text. */
export interface ProgressReason {
  code: "user" | "interrupted" | "limit" | "blocked" | "provider" | "broke_off" | "error";
  detail: string | null;
  text: string | null;
}

export interface ProgressRow {
  run_id: number;
  conversation_id: string;
  /** null: what was asked is empty, or looks like it holds a secret. */
  title: string | null;
  state: ProgressState;
  /** Arslan ended while it ran: when is not known, so there is no end and no duration. */
  crashed: boolean;
  reason: ProgressReason | null;
  origin: "chat" | "phone" | "scheduled" | "job" | "browser" | "summary";
  day: string;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  /** The whole task, sub-sessions and helper calls included. null: not known, or not ended. */
  usd: number | null;
  /** What is known of it. */
  usd_known: number;
  cost: "known" | "unknown" | "running";
  sub_sessions: number;
}

export interface ProgressWaiting {
  call_id: string;
  /** null: the card can't be tied to one run; `title` is then the conversation's. */
  run_id: number | null;
  conversation_id: string | null;
  sub_session_id: string | null;
  title: string | null;
  ask: string | null;
  ask_kind: string | null;
  since: string | null;
  expires_at: string | null;
  more: number;
  /** The day it counts on; null: not counted in the totals. */
  day: string | null;
}

/** Calls or runs added up; `unknown` of them have no known price. */
export interface ProgressMoney { usd: number; calls: number; unknown: number }

/** What one model took in these days, the dearest first; together they are the page's whole cost. `estimated`: some of its tokens are.
 *  `unknown`: that many of its calls have no known price.
 *  `model` null: not recorded, as in a run a restart cut. */
export interface ProgressModel { provider: string | null; model: string | null; tokens: number; estimated: boolean; usd: number; unknown: number }

export interface ProgressCounts {
  tasks: number;
  done: number;
  stopped: number;
  failed: number;
  ended: number;
  running: number;
  waiting: number;
  usd: number;
  cost_unknown: number;
}
export interface ProgressDay extends ProgressCounts { day: string }

export interface ProgressList {
  days: ProgressDays;
  from: string;
  today: string;
  waiting: ProgressWaiting[];
  totals: ProgressCounts & { usd_partial: number; not_in_tasks: ProgressMoney };
  by_model?: ProgressModel[];
  by_day: ProgressDay[];
  rows: ProgressRow[];
  rows_total: number;
  left_out: { side_chats: ProgressMoney & { runs: number } };
}

/** `count` null: not known; next to `complete: false` it is "at least". `items` can be cut; `count` says how many there are. */
export interface ProgressItems<T> { count: number | null; items: T[] }
export type ProgressChange = RunChangesOut["paths"][number] & { run_id: number };
/** Why a text isn't given: it looks like it holds a secret, the run's details were erased, or they weren't kept (it ended without a
 *  step record, in a crash say), or it isn't available (an older step that was cut short, whose details may never have been stored). */
export type ProgressHidden = "secret" | "erased" | "not_kept" | "not_available" | null;

/** A command that ran outside the sandbox: allowed to, or because the sandbox was off. */
export interface ProgressOutside {
  run_id: number;
  at: string | null;
  tool: string;
  how: "allowed" | "sandbox_off";
  command: string | null;
  cut: boolean;
  hidden: ProgressHidden;
  permission: { by: string; scope: string | null; at: string } | null;
}

export interface ProgressUndo {
  run_id: number;
  sub_session_id: string | null;
  state: RunChangesOut["state"];
  undone: boolean;
  kept_until: string | null;
  expired_since: string | null;
  excluded: string[];
  skipped: { path: string; reason: string }[];
}

interface ProgressPart {
  at: string;
  run_id: number;
  state: ProgressState;
  reason: ProgressReason | null;
  duration_ms: number | null;
  usd: number | null;
  cost: ProgressRow["cost"];
}

export type ProgressMoment =
  | { kind: "start"; at: string }
  | {
      kind: "card"; at: string; answered_at: string; wait_ms: number | null; card_kind: string; about: string | null;
      hidden: ProgressHidden; answer: "allow" | "deny" | "expired"; scope: string | null; sub_session_id: string | null;
    }
  | {
      kind: "failure"; at: string; tool: string; why: "error" | "sandbox" | "time_limit" | "refused"; count: number;
      /** null: `hidden` says why, always. */
      text: string | null; hidden: ProgressHidden; next: { tool: string; ok: boolean } | null;
    }
  | (ProgressPart & { kind: "sub_session"; sub_session_id: string; title: string | null; steps: number | null; failed_steps: number | null })
  | (ProgressPart & { kind: "summary" })
  | {
      /** `at`: the run's last write to it. "changed": its words are no longer this run's. */
      kind: "memory"; at: string; entry_id: string; note: string | null; hidden: "deleted" | "secret" | "changed" | null;
      sensitive: boolean; local_only: boolean;
    }
  | { kind: "end"; at: string; state: ProgressState };

export interface ProgressRunDetail extends ProgressRow {
  /** Offsets from the start. null: running, waiting or crashed. */
  time: {
    total_ms: number;
    working_ms: number;
    waiting_ms: number;
    waits: { from_ms: number; to_ms: number }[];
    failures: { at_ms: number }[];
  } | null;
  made: { total: number; items: StoredArtifact[] };
  changed: {
    complete: boolean;
    /** `from`: it is a file no copy was kept of, under another name (`renamed`), or perhaps its only copy; a path ending in "/" is a
     *  whole folder. These carry no `by` or `group`. */
    created: ProgressItems<ProgressChange & { from?: string; renamed?: boolean }>;
    edited: ProgressItems<ProgressChange>;
    /** `copy`: undo holds a copy of it; null: not known. One never copied, a key file say, has false and no `by` or `group`. */
    deleted: ProgressItems<ProgressChange & { copy: boolean | null }>;
    /** Changed, and no copy was kept of what it was. */
    no_copy: ProgressItems<{ run_id: number; folder: string; path: string }>;
    /** What the delete tool moved, by its whole path, a folder's ending in "/"; `in_trash`: whether it is there now. */
    trashed: ProgressItems<{ run_id: number; path: string; in_trash: "there" | "gone" | "unknown" }>;
    /** `sandbox_off`: a command ran with the sandbox off; null: not known. */
    outside: ProgressItems<ProgressOutside> & { sandbox_off: boolean | null };
  };
  undo: ProgressUndo[];
  moments: ProgressMoment[];
  moments_total: number;
  steps: { recorded: boolean; total: number | null; failed: number | null };
  usage: {
    run_id: number;
    sub_session_id: string | null;
    model: string | null;
    provider: string | null;
    input_tokens: number | null;
    output_tokens: number | null;
    estimated: boolean;
    usd: number | null;
  }[];
  usd_helpers: ProgressMoney;
}
