import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { formatUiDateTime, uiDate } from "../lib/localeFormatting";
import { scheduleWords } from "../lib/scheduleWords";
import { ChevronRight, Plus, CalendarClock } from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ScheduledTaskCreateBody,
  ScheduledTaskDto,
  ScheduledTaskRunDto,
} from "../api/client.types";
import Select from "./Select";
import EmptyState, { EmptyStateAction } from "./EmptyState";
import { confirmSheet } from "./kit";
import { Escaped, isolate } from "../lib/outsideText";
import { VERBATIM } from "./ComposerInput";

/**
 * S3-M4 Diagnostics 定时任务卡 — list + create/edit form + execution history.
 * A section with a head and a table (usage-card head + diag-table). History
 * rows open their run via onOpenRun (the Scheduled page opens it on Progress).
 *
 * Honesty rules mirrored from the backend:
 * - last_outcome == null means "no runs yet" OR "in flight" — render "—",
 *   never a status we don't actually know.
 * - paused_reason is non-null only when the task paused itself (3 fails in a row, a
 *   cron with no future match, its conversation deleted: the code
 *   `conversation_deleted`, which reasonText words); the badge tooltip carries it.
 *   A manual pause shows the same badge without a tooltip.
 * - cron is interpreted in the user's LOCAL time on the server (review I5) —
 *   the cadence cell says so next to a raw expression.
 * - a task that runs once stays that kind (the server refuses a change): its form has no choice of kind,
 *   and a finished one is no pause: it takes a new time instead of a resume.
 */

// ── cron mirror (loose; the server's parse_cron is the authority) ─────────────
const CRON_RANGES: Array<[number, number]> = [
  [0, 59], // minute
  [0, 23], // hour
  [1, 31], // day of month
  [1, 12], // month
  [0, 6], //  day of week
];

// Client-side mirror of server parse_cron: 5 fields, each `*` | `*/n` (n>0) |
// comma list of in-range numbers. Anything fancier is rejected here too.
export function cronLooksValid(expr: string): boolean {
  const fields = expr.trim().split(/\s+/).filter(Boolean);
  if (fields.length !== 5) return false;
  return fields.every((raw, i) => {
    const [lo, hi] = CRON_RANGES[i];
    if (raw === "*") return true;
    if (raw.startsWith("*/")) {
      const n = raw.slice(2);
      return /^\d+$/.test(n) && Number(n) > 0;
    }
    return raw
      .split(",")
      .every((p) => /^\d+$/.test(p) && Number(p) >= lo && Number(p) <= hi);
  });
}

// ── time helpers ───────────────────────────────────────────────────────────────
function fmtInterval(s: number): string {
  return s % 3600 === 0 ? `${s / 3600}h` : `${Math.round(s / 60)}m`;
}

function fmtWhen(iso: string | null, language?: string): string {
  return iso ? formatUiDateTime(iso, language) || "—" : "—";
}

/** An instant as a `datetime-local` field holds it: this Mac's clock, to the minute. */
function localField(at: Date): string {
  const two = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}T${two(at.getHours())}:${two(at.getMinutes())}`;
}

/** What a new time starts at: the next full hour, or the one after when that is minutes away. */
function soon(): string {
  const at = new Date(Date.now() + 75 * 60_000);
  at.setMinutes(0, 0, 0);
  return localField(at);
}

/** A one-time task that can't be resumed: it has run, or its time passed while it was paused. It needs a new time. */
const needsTime = (task: ScheduledTaskDto) =>
  task.once_state === "finished" || (task.once_state === "paused" && !!task.run_at && uiDate(task.run_at).getTime() <= Date.now());

/** The server's refusal in the window's language, from its code (`scheduled.run_at_past`); one without a code as it was written. */
function errorText(e: unknown, t: TFunction): string {
  const message = e instanceof Error ? e.message : String(e);
  const detail = e instanceof ApiError ? e.detail as { code?: unknown; params?: Record<string, unknown> } | undefined : undefined;
  const code = typeof detail?.code === "string" && detail.code.startsWith("scheduled.") ? detail.code.slice("scheduled.".length) : null;
  return code ? t(`scheduled.err.${code}`, { ...detail?.params, defaultValue: message }) : message;
}

const INTERVAL_PRESETS = [
  { value: "900", label: "15m" },
  { value: "1800", label: "30m" },
  { value: "3600", label: "1h" },
  { value: "21600", label: "6h" },
  { value: "86400", label: "24h" },
];

const ACTION_BTN =
  "text-[11px] font-mono text-muted-foreground hover:text-foreground disabled:opacity-50 disabled:cursor-default transition-colors";
const INPUT_CLS =
  "w-full bg-background border border-border-strong rounded-xl px-3 py-2 text-xs font-sans text-foreground focus:outline-none focus:border-primary";

// SUB5a: a reason the server writes as a code; any other reason is shown as it was written.
const REASON_CODES: Record<string, string> = {
  conversation_deleted: "scheduled.reason.conversation_deleted", task_project_changed: "jobs.detail.task_project_changed" };
function reasonText(reason: string | null, t: (key: string) => string): string | null {
  return reason && reason in REASON_CODES ? t(REASON_CODES[reason]) : reason;
}

/** A task that writes into a conversation of its own (scheduler.own_conversation): the form leaves the field empty. */
const ownConversation = (id: string | null | undefined) => !id || id.startsWith("scheduled-");

/** A run has ended, so its conversation has something to read; a run that was skipped wrote nothing. A deleted conversation
 *  is gone, also where a task paused for that reason. */
const hasAnswer = (task: ScheduledTaskDto) =>
  (task.last_outcome === "ok" || task.last_outcome === "error") && task.paused_reason !== "conversation_deleted" && !task.conversation_deleted;

// ── outcome badge ──────────────────────────────────────────────────────────────
function OutcomeBadge({ task }: { task: ScheduledTaskDto }) {
  const { t } = useTranslation();
  // A one-time task is off once its run begins, which is no pause.
  if (task.once_state === "running") {
    return <span className="sched-badge sched-badge--muted" data-testid="sched-badge">{t("scheduled.running")}</span>;
  }
  if (!task.enabled && task.once_state !== "finished") {
    return (
      <span
        className="sched-badge sched-badge--paused"
        data-testid="sched-badge"
        title={reasonText(task.paused_reason, t) ?? undefined}
      >
        {t("scheduled.outcome.paused")}
      </span>
    );
  }
  const o = task.last_outcome;
  if (o === "ok") {
    return <span className="sched-badge sched-badge--ok" data-testid="sched-badge">{t("scheduled.outcome.ok")}</span>;
  }
  if (o === "error") {
    return <span className="sched-badge sched-badge--error" data-testid="sched-badge">{t("scheduled.outcome.error")}</span>;
  }
  if (o === "skipped_overlap") {
    return <span className="sched-badge sched-badge--muted" data-testid="sched-badge">{t("scheduled.outcome.skipped")}</span>;
  }
  // null = no runs yet OR in flight — we honestly don't know; show "—".
  return <span className="sched-badge sched-badge--muted" data-testid="sched-badge">—</span>;
}

/** How long until the runs of a task that "Run now" started are asked for again. */
const ASK_AGAIN_MS = 3_000;

/** Whether the run that "Run now" started has ended, by the task's runs: a newer one than `after` is there and none is in
 *  flight. */
const hasEnded = (runs: ScheduledTaskRunDto[], after: number) =>
  runs.every((r) => r.outcome != null) && runs.some((r) => r.id > after);

type Kind = "interval" | "cron" | "once";

// ── create / edit form (inline panel) ──────────────────────────────────────────
function TaskForm({
  editing,
  again,
  onSaved,
  onCancel,
}: {
  editing: ScheduledTaskDto | null;
  /** Opened to give a one-time task a new time: the field starts at one. */
  again?: boolean;
  onSaved: (task: ScheduledTaskDto, edited: boolean) => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(editing?.name ?? "");
  const [prompt, setPrompt] = useState(editing?.prompt ?? "");
  const [kind, setKind] = useState<Kind>(editing?.schedule_kind === "cron" || editing?.schedule_kind === "once" ? editing.schedule_kind : "interval");
  const [intervalS, setIntervalS] = useState(editing?.interval_s != null ? String(editing.interval_s) : "3600");
  const [cron, setCron] = useState(editing?.cron ?? "");
  const [stored] = useState(() => editing?.run_at && !again ? localField(uiDate(editing.run_at)) : null);
  const [at, setAt] = useState(() => stored ?? soon());
  // SUB5a: empty means its own conversation; saved empty, the server keeps the one it has.
  const [conversationId, setConversationId] = useState(
    ownConversation(editing?.conversation_id) ? "" : editing?.conversation_id ?? "");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // Keep a non-preset interval (possible via API/edit) selectable.
  const intervalOptions = useMemo(() => {
    if (intervalS && !INTERVAL_PRESETS.some((p) => p.value === intervalS)) {
      return [{ value: intervalS, label: fmtInterval(Number(intervalS)) }, ...INTERVAL_PRESETS];
    }
    return INTERVAL_PRESETS;
  }, [intervalS]);

  const submit = async () => {
    const nm = name.trim();
    const pr = prompt.trim();
    if (!nm || !pr) {
      setFormError(t("scheduled.form.required"));
      return;
    }
    if (kind === "cron" && !cronLooksValid(cron)) {
      setFormError(t("scheduled.form.cron_invalid"));
      return;
    }
    const instant = new Date(at);
    if (kind === "once" && Number.isNaN(instant.getTime())) {
      setFormError(t("scheduled.err.run_at_required"));
      return;
    }
    const body: ScheduledTaskCreateBody = {
      name: nm,
      prompt: pr,
      // 0.1.44 one Arslan: Arslan runs scheduled tasks; no expert is chosen.
      schedule_kind: kind,
      interval_s: kind === "interval" ? Number(intervalS) : null,
      cron: kind === "cron" ? cron.trim() : null,
      // Left alone, the stored value goes back as it is: the field drops its seconds, and any other instant makes the task wait again.
      ...(kind === "once" ? { run_at: at === stored ? editing!.run_at : instant.toISOString() } : {}),
      conversation_id: conversationId.trim() || null,
    };
    setSaving(true);
    setFormError(null);
    try {
      const saved = editing
        ? await api.updateScheduledTask(editing.id, body)
        : await api.createScheduledTask(body);
      onSaved(saved, editing != null);
    } catch (e) {
      // The server's 422/409 (interval floor, a time that passed, enabled cap); the cron grammar's comes verbatim.
      setFormError(errorText(e, t));
    } finally {
      setSaving(false);
    }
  };

  const kindBtn = (k: Kind, label: string) => (
    <button
      type="button"
      role="radio"
      aria-checked={kind === k}
      data-testid={`sched-kind-${k}`}
      className={`diag-catalog__range-btn${kind === k ? " diag-catalog__range-btn--active" : ""}`}
      onClick={() => setKind(k)}
    >
      {label}
    </button>
  );

  return (
    <div className="sched-form" data-testid="sched-form">
      <div className="text-xs font-semibold text-foreground">
        {again ? t(editing?.once_state === "finished" ? "scheduledOnce.again" : "scheduledOnce.newTime")
          : editing ? t("scheduled.form.edit_title") : t("scheduled.form.create_title")}
      </div>

      <label className="sched-form__row">
        <span className="sched-form__label">{t("scheduled.form.name")}</span>
        <input
          className={INPUT_CLS}
          data-testid="sched-form-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>

      <label className="sched-form__row">
        <span className="sched-form__label">{t("scheduled.form.prompt")}</span>
        <textarea
          className={`${INPUT_CLS} min-h-[64px] resize-y`}
          data-testid="sched-form-prompt"
          {...VERBATIM}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
      </label>

      {editing?.schedule_kind !== "once" && <div className="sched-form__row">
        <span className="sched-form__label">{t("scheduled.col.cadence")}</span>
        <div className="diag-catalog__range" role="radiogroup" aria-label={t('ui.scheduleKind')}>
          {kindBtn("interval", t("scheduled.form.kind_interval"))}
          {kindBtn("cron", t("scheduled.form.kind_cron"))}
          {!editing && kindBtn("once", t("scheduledOnce.kind"))}
        </div>
      </div>}

      {kind === "once" ? (
        <label className="sched-form__row">
          <span className="sched-form__label">{t("scheduledOnce.at")}</span>
          <input
            type="datetime-local"
            className={INPUT_CLS}
            data-testid="sched-form-at"
            autoFocus={again}
            min={localField(new Date())}
            value={at}
            onChange={(e) => setAt(e.target.value)}
          />
          <span className="sched-form__hint">{t("scheduledOnce.zone")}</span>
        </label>
      ) : kind === "interval" ? (
        <div className="sched-form__row">
          <span className="sched-form__label">{t("scheduled.form.interval")}</span>
          <Select
            ariaLabel="interval-preset"
            value={intervalS}
            onChange={setIntervalS}
            options={intervalOptions}
          />
        </div>
      ) : (
        <label className="sched-form__row">
          <span className="sched-form__label">{t("scheduled.form.cron")}</span>
          <input
            className={`${INPUT_CLS} font-mono`}
            data-testid="sched-form-cron"
            value={cron}
            onChange={(e) => setCron(e.target.value)}
            placeholder="0 8 * * *"
          />
          <span className="sched-form__hint">{t("scheduled.form.cron_hint")}</span>
        </label>
      )}

      <label className="sched-form__row">
        <span className="sched-form__label">{t("scheduled.form.conversation")}</span>
        <input
          className={INPUT_CLS}
          data-testid="sched-form-conversation"
          value={conversationId}
          onChange={(e) => setConversationId(e.target.value)}
          placeholder={t("scheduled.form.conversation_placeholder")}
        />
      </label>

      {formError && (
        <p className="sched-form__error" data-testid="sched-form-error">{formError}</p>
      )}

      <div className="flex items-center justify-end gap-2">
        <button
          type="button"
          className="px-3 py-1.5 rounded-lg text-[11px] font-sans text-muted-foreground hover:text-foreground transition-colors"
          onClick={onCancel}
        >
          {t("common.cancel")}
        </button>
        <button
          type="button"
          className="px-3 py-1.5 rounded-lg text-[11px] font-sans font-medium bg-primary text-primary-foreground disabled:opacity-50"
          data-testid="sched-form-submit"
          disabled={saving}
          onClick={submit}
        >
          {editing ? t("scheduled.form.submit_save") : t("scheduled.form.submit_create")}
        </button>
      </div>
    </div>
  );
}

// ── the card ───────────────────────────────────────────────────────────────────
interface Props {
  /** Open a run (the Scheduled page opens it on Progress). */
  onOpenRun?: (runId: number) => void;
  /** INB3: a dot on the task's row when it needs a look (the Scheduled page decides): red when it failed or paused itself. */
  attention?: (task: ScheduledTaskDto) => "failing" | "look" | null;
  /** INB3: shown under the task's runs when its row is open: its problem and what it could not do while you were away. */
  details?: (task: ScheduledTaskDto) => ReactNode;
  /** Open the conversation the task's runs write into: beside how the last run went, once there is one to read. */
  onOpenConversation?: (task: ScheduledTaskDto) => void;
  /** INB5b-3: a task's row was opened (not closed). */
  onOpen?: (taskId: number) => void;
  /** SUB5a: open this task's row and bring it into view, once per `n` (a clicked notification). A task the list doesn't
   *  have is left alone. */
  focus?: { taskId: number; n: number } | null;
}

export default function ScheduledTasksCard({ onOpenRun, onOpenConversation, attention, details, onOpen, focus }: Props) {
  const { t, i18n } = useTranslation();
  const [tasks, setTasks] = useState<ScheduledTaskDto[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [runs, setRuns] = useState<Record<number, ScheduledTaskRunDto[]>>({});
  // fire-now bookkeeping: "firing" while the request is pending, then the newest run before the one in flight, after
  // a 202 (its `after_run`) OR a 409 (already running: any run that is over by then was that one, so 0).
  const [busy, setBusy] = useState<Record<number, "firing" | { after: number }>>({});
  const [form, setForm] = useState<{ editing: ScheduledTaskDto | null; again?: boolean } | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.listScheduledTasks()
      .then((ts) => { if (!cancelled) { setTasks(ts); setLoaded(true); } })
      .catch(() => { if (!cancelled) setLoaded(true); }); // dashboard is best-effort
    return () => { cancelled = true; };
  }, []);

  // A one-time task changes by itself: it begins at its time and is finished a while later. Nothing else reads the list again.
  useEffect(() => {
    const waits = tasks.flatMap((task) => task.once_state === "running" ? [5_000]
      : task.once_state === "waiting" && task.next_due_at ? [Math.max(uiDate(task.next_due_at).getTime() - Date.now(), 0) + 5_000] : []);
    if (waits.length === 0) return;
    let gone = false;
    const again = () => { void api.listScheduledTasks().then((ts) => { if (!gone) setTasks(ts); },
      () => { if (!gone) setTasks((ts) => [...ts]); }); };   // the service restarts: ask again in as long
    const timer = setTimeout(again, Math.min(...waits, 3_600_000));
    return () => { gone = true; clearTimeout(timer); };
  }, [tasks]);

  // A run started here is followed until the server's runs say that it ended; then the row and an open history show how it
  // went. A read that failed is asked for again; a task that is gone (404) has nothing in flight.
  useEffect(() => {
    const started = Object.entries(busy).flatMap(([id, state]) => state === "firing" ? [] : [{ id: Number(id), after: state.after }]);
    if (started.length === 0) return;
    let gone = false;
    let timer: ReturnType<typeof setTimeout>;
    const ask = async () => {
      const read = await Promise.all(started.map(({ id, after }) => api.getScheduledTaskRuns(id).then(
        (rs) => ({ id, rs, over: hasEnded(rs, after) }),
        (e: unknown) => ({ id, rs: null, over: e instanceof ApiError && e.status === 404 }))));
      const over = read.filter((r) => r.over).map((r) => r.id);
      const ts = over.length > 0 ? await api.listScheduledTasks().catch(() => null) : null;
      if (gone) return;
      setRuns((prev) => ({ ...prev, ...Object.fromEntries(read.flatMap(({ id, rs }) => rs ? [[id, rs]] : [])) }));
      if (ts) {
        setTasks(ts);
        setBusy((b) => Object.fromEntries(Object.entries(b).filter(([id]) => !over.includes(Number(id)))));
      } else timer = setTimeout(ask, ASK_AGAIN_MS);
    };
    timer = setTimeout(ask, ASK_AGAIN_MS);
    return () => { gone = true; clearTimeout(timer); };
  }, [busy]);

  const replaceTask = (updated: ScheduledTaskDto) =>
    setTasks((ts) => ts.map((x) => (x.id === updated.id ? updated : x)));

  const fmtNextDue = (task: ScheduledTaskDto): string => {
    if (!task.enabled || !task.next_due_at) return "—";
    const d = uiDate(task.next_due_at);
    if (Number.isNaN(d.getTime())) return "—";
    const diffMin = Math.round((d.getTime() - Date.now()) / 60000);
    if (diffMin <= 0) return t("scheduled.due_now");
    const v = diffMin < 60 ? `${diffMin}m`
      : diffMin < 60 * 24 ? `${Math.round(diffMin / 60)}h`
      : `${Math.round(diffMin / 1440)}d`;
    return t("scheduled.due_in", { v });
  };

  const toggleExpand = (id: number) => {
    if (expanded === id) {
      setExpanded(null);
      return;
    }
    setExpanded(id);
    onOpen?.(id);
    api.getScheduledTaskRuns(id)
      .then((rs) => setRuns((prev) => ({ ...prev, [id]: rs })))
      .catch(() => { /* history stays empty */ });
  };

  useEffect(() => {
    if (!focus || !loaded || !tasks.some((task) => task.id === focus.taskId)) return;
    if (expanded !== focus.taskId) toggleExpand(focus.taskId);
    document.querySelector(`[data-testid="sched-expand-${focus.taskId}"]`)?.scrollIntoView?.({ block: "center" });
    // Only a new focus, or the list arriving, opens the row: closing it afterwards keeps it closed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.taskId, focus?.n, loaded]);

  const doPauseResume = async (task: ScheduledTaskDto) => {
    setError(null);
    try {
      const updated = task.enabled
        ? await api.pauseScheduledTask(task.id)
        : await api.resumeScheduledTask(task.id);
      replaceTask(updated);
    } catch (e) {
      setError(errorText(e, t)); // e.g. resume over the cap → 409
    }
  };

  const doFire = async (task: ScheduledTaskDto) => {
    setError(null);
    setBusy((b) => ({ ...b, [task.id]: "firing" }));
    try {
      const { after_run } = await api.fireScheduledTaskNow(task.id); // 202 — the run is in flight now
      setBusy((b) => ({ ...b, [task.id]: { after: after_run } }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setBusy((b) => ({ ...b, [task.id]: { after: 0 } })); // already running
      } else {
        setBusy((b) => { const n = { ...b }; delete n[task.id]; return n; });
        setError(errorText(e, t));
      }
    }
  };

  const doDelete = async (id: number) => {
    setError(null);
    try {
      await api.deleteScheduledTask(id);
      setTasks((ts) => ts.filter((x) => x.id !== id));
      if (expanded === id) setExpanded(null);
    } catch (e) {
      setError(errorText(e, t));
    }
  };

  return (
    <div className="usage-card sched-card" data-testid="scheduled-tasks-card">
      <div className="usage-card__head">
        <h3 className="usage-card__title">{t("scheduled.title")}</h3>
        <button
          type="button"
          className="flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-mono text-muted-foreground hover:text-foreground hover:bg-foreground/[0.04] border border-border transition-colors"
          data-testid="sched-new"
          onClick={() => setForm({ editing: null })}
        >
          <Plus className="w-3 h-3" />
          {t("scheduled.new")}
        </button>
      </div>

      {form && (
        <TaskForm
          key={`${form.editing?.id ?? "new"}${form.again ? "-again" : ""}`}
          editing={form.editing}
          again={form.again}
          onCancel={() => setForm(null)}
          onSaved={(saved, edited) => {
            if (edited) replaceTask(saved);
            else setTasks((ts) => [...ts, saved]);
            setForm(null);
          }}
        />
      )}

      {error && <p className="sched-card__error" data-testid="sched-error">{error}</p>}

      {loaded && tasks.length === 0 ? (
        <EmptyState
          icon={CalendarClock}
          title={t("scheduled.empty")}
          body={t("scheduled.empty_desc")}
          testId="empty-scheduled"
          action={
            <EmptyStateAction onClick={() => setForm({ editing: null })}>
              <Plus className="w-3 h-3" />
              {t("scheduled.new")}
            </EmptyStateAction>
          }
        />
      ) : tasks.length > 0 ? (
        <table className="diag-table sched-table">
          <thead>
            <tr>
              <th>{t("scheduled.col.name")}</th>
              <th>{t("scheduled.col.cadence")}</th>
              <th>{t("scheduled.col.last")}</th>
              <th>{t("scheduled.col.next")}</th>
              <th>{t("scheduled.col.actions")}</th>
            </tr>
          </thead>
          <tbody>
            {tasks.map((task) => (
              <Fragment key={task.id}>
                <tr data-testid="sched-row">
                  <td>
                    <button
                      type="button"
                      className="flex items-center gap-1 text-left text-foreground hover:text-primary-text transition-colors"
                      data-testid={`sched-expand-${task.id}`}
                      onClick={() => toggleExpand(task.id)}
                      title={isolate(task.prompt)}
                    >
                      <ChevronRight
                        className={`w-3 h-3 shrink-0 text-subtle-foreground transition-transform${expanded === task.id ? " rotate-90" : ""}`}
                      />
                      <span className="diag-table__spawn"><Escaped text={task.name} /></span>
                      {attention?.(task) && <span role="img" aria-label={t(attention(task) === "failing" ? "scheduledPage.failing" : "scheduledPage.attention")}
                        data-testid={`sched-attention-${task.id}`} data-tone={attention(task)}
                        className={`h-2 w-2 shrink-0 rounded-full ${attention(task) === "failing" ? "bg-danger" : "bg-warning"}`} />}
                    </button>
                  </td>
                  <td>
                    {scheduleWords(task, t, i18n?.language)}
                    {/* I5: the server interprets cron in the user's local time. */}
                    {task.schedule_kind === "cron" && !task.cron_time && <span className="sched-table__hint">{t("scheduled.localTime")}</span>}
                    {task.ran_late && <span className="sched-late" data-testid={`sched-late-${task.id}`}>
                      {t("scheduledOnce.late", { when: fmtWhen(task.last_fired_at, i18n?.resolvedLanguage) })}</span>}
                  </td>
                  <td>
                    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 [&>*]:whitespace-nowrap">
                      <OutcomeBadge task={task} />
                      {onOpenConversation && hasAnswer(task) && (
                        <button type="button" className="text-[12px] text-foreground underline decoration-border underline-offset-4 hover:decoration-foreground transition-colors"
                          data-testid={`sched-conversation-${task.id}`} onClick={() => onOpenConversation(task)}>
                          {t("remembered.open")}
                        </button>
                      )}
                    </span>
                  </td>
                  <td className="usage-card__num">{fmtNextDue(task)}</td>
                  <td>
                    {(
                      <span className="sched-table__actions">
                        <button
                          type="button"
                          className={ACTION_BTN}
                          data-testid={`sched-fire-${task.id}`}
                          disabled={busy[task.id] != null || task.once_state === "running"}
                          onClick={() => doFire(task)}
                        >
                          {task.once_state === "running" || typeof busy[task.id] === "object" ? t("scheduled.running")
                            : busy[task.id] === "firing" ? "…"
                            : t("scheduled.action.fire")}
                        </button>
                        {task.once_state === "running" ? null : needsTime(task) ? (
                          <button
                            type="button"
                            className={ACTION_BTN}
                            data-testid={`sched-again-${task.id}`}
                            onClick={() => setForm({ editing: task, again: true })}
                          >
                            {t(task.once_state === "finished" ? "scheduledOnce.again" : "scheduledOnce.newTime")}
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className={ACTION_BTN}
                              data-testid={`sched-${task.enabled ? "pause" : "resume"}-${task.id}`}
                              onClick={() => doPauseResume(task)}
                            >
                              {t(task.enabled ? "scheduled.action.pause" : "scheduled.action.resume")}
                            </button>
                            <button
                              type="button"
                              className={ACTION_BTN}
                              data-testid={`sched-edit-${task.id}`}
                              onClick={() => setForm({ editing: task })}
                            >
                              {t("scheduled.action.edit")}
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          className="text-[11px] font-mono text-danger/80 hover:text-danger transition-colors"
                          data-testid={`sched-delete-${task.id}`}
                          onClick={() => void (async () => {
                            // 0.1.55: the one confirm sheet (it was an inline yes/no in this row).
                            if (await confirmSheet({ title: t("confirm.taskTitle", { name: isolate(task.name) }), body: t("confirm.taskBody"),
                              action: t("confirm.delete") })) await doDelete(task.id);
                          })()}
                        >
                          {t("scheduled.action.delete")}
                        </button>
                      </span>
                    )}
                  </td>
                </tr>

                {expanded === task.id && (
                  <tr>
                    <td colSpan={5}>
                      <div className="sched-history" data-testid="sched-history">
                        {(runs[task.id] ?? []).length === 0 ? (
                          <span className="sched-table__hint">{t("scheduled.history.empty")}</span>
                        ) : (
                          <table className="diag-table sched-history__table">
                            <thead>
                              <tr>
                                <th>{t("scheduled.history.outcome")}</th>
                                <th>{t("scheduled.history.started")}</th>
                                <th>{t("scheduled.history.reason")}</th>
                                <th />
                              </tr>
                            </thead>
                            <tbody>
                              {(runs[task.id] ?? []).map((r) => (
                                <tr key={r.id} data-testid="sched-run-row">
                                  <td>
                                    {r.outcome == null ? "—"
                                      : r.outcome === "skipped_overlap" ? t("scheduled.outcome.skipped")
                                      : r.outcome === "ok" ? t("scheduled.outcome.ok")
                                      : t("scheduled.outcome.error")}
                                  </td>
                                  <td className="usage-card__num">{fmtWhen(r.started_at, i18n?.resolvedLanguage)}</td>
                                  {(() => {
                                    const reason = reasonText(r.reason, t);
                                    return (
                                      <td title={reason ?? undefined}>
                                        {reason ? (reason.length > 120 ? `${reason.slice(0, 120)}…` : reason) : "—"}
                                      </td>
                                    );
                                  })()}
                                  <td>
                                    {r.run_id != null && (
                                      <button
                                        type="button"
                                        className="text-[11px] font-mono text-primary-text hover:underline"
                                        data-testid={`sched-replay-${r.run_id}`}
                                        onClick={() => onOpenRun?.(r.run_id!)}
                                      >
                                        {t("scheduled.history.replay")} →
                                      </button>
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </div>
                      {details?.(task)}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}
