import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Check, ChevronDown, ChevronRight, X } from "lucide-react";
import { api, request } from "../../api/client";
import { DIMENSION_LABEL_KEYS, toUiRun } from "../../api/adapters";
import type { AnomalyDto, RunChangesOut, RunListItem, RunProcessOut } from "../../api/client.types";
import { baseName } from "../../lib/fileKinds";
import type { StepDetail } from "../../lib/process";
import { fmtMs, fmtTok, fmtUsd } from "../../lib/usageFormat";
import type { UiRun } from "../../types";
import { useActivityStore } from "../../stores/activityStore";
import { isolate } from "../CapabilitySwitches";
import { isTurns, LegacyNote, NotTiedHeading, TieChip } from "../changes/ChangeTie";
import { confirmSheet } from "../kit";
import { triggerDownload } from "../MessageBody";
import { buildRunMarkdown } from "../RunReplay";
import { getHandsTrace, handsOpIcon, type HandsTraceEntry } from "../../lib/handsTrace";
import { judgmentIcon, judgmentVerdict, POINT_KEY, type JudgmentRow } from "../../lib/judgments";
import { StepDetailView } from "../reply/ProcessList";
import DiffReader, { opensDiff } from "../workbench/DiffReader";
import NeedsPanel, { type NeedsProps } from "./NeedsPanel";
import { COLOUR, WORD, at, clockOf, outcomeOf, stepText, stepsChanged, useFreshRead, useRunSteps, type Step } from "./RunsLane";

/**
 * INB7-c1, board F's inspector beside 「最近的工作」: the picked run (a row or a bar picks it), its steps in the conversation's
 * words with their times, following the axis's replay and moving it when a step is clicked, each opening to its detail; and
 * 「改动」, what it changed (INB7-c3). "Details" opens the drawer until INB7-c4 folds what it shows (scores, history) into this aside
 * with 「诊断」; and, while nothing is picked, what waits on you (INB7-c5), which a pick gives way to and letting it go brings back.
 */
export default function RunInspector({ runs, needs }: { runs: RunListItem[]; needs?: NeedsProps }) {
  const { t } = useTranslation();
  const pickedRunId = useActivityStore((s) => s.pickedRunId);
  const pickedRun = useActivityStore((s) => s.pickedRun);
  // The store's copy, which the axis keeps fresh over a day (it reads the runs every 30 s); else the loaded list's.
  const run = (pickedRun?.id === pickedRunId ? pickedRun : null) ?? runs.find((r) => r.id === pickedRunId) ?? null;
  return (
    <aside data-testid="run-inspector" aria-label={t("activityPage.details")}
      className="self-start rounded-lg border border-border bg-surface/40 p-4 lg:sticky lg:top-0">
      {pickedRunId == null
        ? <div className="space-y-3">
          {needs && <NeedsPanel {...needs} />}
          <p className="text-xs text-muted-foreground">{t("activityPage.inspectorHint")}</p>
        </div>
        : <Picked key={pickedRunId} runId={pickedRunId} run={run} />}
    </aside>
  );
}

function Picked({ runId, run }: { runId: number; run: RunListItem | null }) {
  const { t, i18n } = useTranslation();
  const setPickedRun = useActivityStore((s) => s.setPickedRun);
  const step = useActivityStore((s) => s.replayStep);
  const setReplay = useActivityStore((s) => s.setReplay);
  const clock = useMemo(() => clockOf(i18n.language), [i18n.language]);
  const { proc, steps, empty } = useRunSteps(runId, run);
  const [open, setOpen] = useState<number | null>(null);
  const [tab, setTab] = useState<Tab>("replay");
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ replay: null, changes: null, diag: null });
  const runningNow = (proc?.status ?? run?.status) === "recording";
  const changes = useRunChanges(runId, runningNow);
  // The run's record is read the first time 「诊断」 opens, not for every pick (⓪Plan's review of PR 631, 3).
  const [diagSeen, setDiagSeen] = useState(false);
  useEffect(() => { if (tab === "diag") setDiagSeen(true); }, [tab]);
  const detail = useRunDetail(diagSeen ? runId : null, runningNow);
  const problems = problemsOf(detail.run, detail.anomalies, steps, t);
  const sidelights = useSidelights(diagSeen, runningNow);
  const mine = useMemo(() => sidelightsOf(runId, proc, sidelights), [runId, proc, sidelights]);
  // WAI-ARIA tabs (⓪Plan's review of PR 629, 3): the arrows, Home and End move the selection and the focus; one tab is in the tab
  // order (roving tabindex).
  const onTabKey = (e: React.KeyboardEvent) => {
    const at = TABS.indexOf(tab);
    const next = e.key === "ArrowRight" ? TABS[(at + 1) % TABS.length] : e.key === "ArrowLeft" ? TABS[(at + TABS.length - 1) % TABS.length]
      : e.key === "Home" ? TABS[0] : e.key === "End" ? TABS[TABS.length - 1] : null;
    if (!next) return;
    e.preventDefault();
    setTab(next);
    tabRefs.current[next]?.focus();
  };
  // Once its steps' read says it has ended, that read is the fresher word on how and how long, over 7 and 30 days too, where
  // the list it was picked from is not read again (⓪Plan's re-check of PR 624).
  const settled = proc && proc.status !== "recording" ? proc : null;
  const outcome = settled ? outcomeOf({ status: settled.status }) : run ? outcomeOf(run) : null;
  const took = settled?.started_at && settled.ended_at ? at(settled.ended_at) - at(settled.started_at)
    : run?.total_ms != null && run.status !== "recording" ? run.total_ms : NaN;
  const started = at(run?.created_at ?? settled?.started_at);
  const meta = [Number.isFinite(started) ? clock.format(started) : "", Number.isFinite(took) ? fmtMs(took) : "",
    outcome ? t(WORD[outcome]) : ""].filter(Boolean).join(" · ");

  return (
    <section>
      <div className="flex items-start gap-2">
        <span aria-hidden className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${outcome ? COLOUR[outcome] : "bg-border"}`} />
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-[13px] font-medium text-foreground">{run?.user_message || t("activityPage.run", { id: runId })}</h3>
          {meta && <p className="mt-0.5 text-[11px] text-subtle-foreground">{meta}</p>}
        </div>
        <button type="button" onClick={() => setPickedRun(null)} aria-label={t("activityPage.allRuns")} title={t("activityPage.allRuns")}
          className="shrink-0 rounded p-1 text-muted-foreground hover:bg-foreground/5">
          <X size={12} aria-hidden />
        </button>
      </div>

      {/* Board F's tabs over the picked run: 「回放」 first, 「改动」 (INB7-c3); 「诊断」 comes in INB7-c4. */}
      <div role="tablist" aria-label={t("activityPage.details")} onKeyDown={onTabKey} className="mt-4 flex gap-1 border-b border-border">
        {TABS.map((id) => {
          const count = id === "replay" ? steps.length : id === "diag" ? problems.length
            : changes.data?.state === "kept" ? changes.data.paths.length : 0;
          return (
            <button key={id} ref={(el) => { tabRefs.current[id] = el; }} type="button" role="tab" id={`inspector-tab-${id}`}
              aria-selected={tab === id} aria-controls={`inspector-panel-${id}`} tabIndex={tab === id ? 0 : -1} onClick={() => setTab(id)}
              className={`-mb-px inline-flex items-center gap-1.5 border-b-2 px-2 py-1 text-[11.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/50 ${
                tab === id ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`}>
              {t(TAB_WORD[id])}{count > 0 && <span className="font-mono text-[10.5px] text-subtle-foreground">{count}</span>}
            </button>
          );
        })}
      </div>
      <div role="tabpanel" id={`inspector-panel-${tab}`} aria-labelledby={`inspector-tab-${tab}`}>
      {tab === "diag" ? (
        <RunDiagnosis detail={detail} usd={proc?.usage?.usd ?? null} problems={problems} hands={mine.hands} judgments={mine.judgments}
          sidelightsLoaded={mine.loaded}
          onCleared={() => { detail.reload(); stepsChanged(runId); }} />
      ) : tab === "changes" ? (
        <RunChanges runId={runId} changes={changes} />
      ) : (
      <>
      {proc && !steps.length && <p className="mt-2 text-xs text-muted-foreground">{t(empty)}</p>}
      <ol className="mt-2 space-y-0.5">
        {steps.map((entry, i) => {
          const when = at(entry.at);
          const current = step === i;
          return (
            <li key={i} data-testid={`inspector-step-${i}`} data-ok={String(!!entry.ok)} aria-current={current ? "step" : undefined}
              data-ahead={String(step != null && i > step)}
              className={`rounded-md ${current ? "bg-primary/10" : ""} ${step != null && i > step ? "opacity-40" : ""}`}>
              <div className="flex items-center gap-1">
                {/* A click moves the axis's replay here and takes over from the player; on the marked step it shows every step
                    again, the way back where there is no axis (7 and 30 days). */}
                <button type="button" onClick={() => setReplay({ step: current ? null : i, playing: false })}
                  className="flex min-w-0 flex-1 items-center gap-2 px-1.5 py-1 text-left text-[12px]">
                  <span className="w-4 shrink-0 text-right font-mono text-[10.5px] text-subtle-foreground">{i + 1}</span>
                  {entry.ok ? <Check className="h-3 w-3 shrink-0 text-success" aria-hidden /> : <X className="h-3 w-3 shrink-0 text-danger" aria-hidden />}
                  <span className="min-w-0 flex-1 truncate text-foreground">{stepText(entry, t)}</span>
                  {Number.isFinite(when) && <span className="shrink-0 font-mono text-[10.5px] text-subtle-foreground">{clock.format(when)}</span>}
                </button>
                {entry.detail && (
                  <button type="button" onClick={() => setOpen(open === i ? null : i)} aria-expanded={open === i}
                    aria-label={`${t("activityPage.showDetail")}: ${stepText(entry, t)}`} className="shrink-0 rounded p-1 text-subtle-foreground hover:bg-foreground/5">
                    {open === i ? <ChevronDown className="h-3 w-3" aria-hidden /> : <ChevronRight className="h-3 w-3" aria-hidden />}
                  </button>
                )}
              </div>
              {open === i && (
                <div className="pb-1.5 pl-8 pr-1.5"><StepDetailView detail={entry.detail as StepDetail} raw={entry.raw} /></div>
              )}
            </li>
          );
        })}
      </ol>
      </>
      )}
      </div>
    </section>
  );
}

type Tab = "replay" | "changes" | "diag";
const TABS: Tab[] = ["replay", "changes", "diag"];
const TAB_WORD: Record<Tab, string> = { replay: "activityPage.replay", changes: "activityPage.changesTab", diag: "activityPage.diagTab" };
/** While a run's changes are still being recorded, they are read again on the badge's beat this many times at most. */
const FINISHING_READS = 4;

/** `stuck`: it still says "finishing" after FINISHING_READS reads, so the tab stops reading and stops saying "Saving…". */
type RunChangesView = { data: RunChangesOut | null; failed: boolean; stuck?: boolean };

/** INB7-c3: what one run changed (GET /runs/{id}/changes), read again when it stops running (a checkpoint is recorded as it
 *  ends) and, while it says "finishing", on the badge's beat a few times (⓪Plan's review of PR 629). */
function useRunChanges(runId: number, running: boolean): RunChangesView {
  const [view, setView] = useState<RunChangesView>({ data: null, failed: false });
  const [finishingReads, setFinishingReads] = useState(0);
  const read = useCallback(() => api.runChanges(runId), [runId]);
  useEffect(() => {
    let alive = true;
    read().then((data) => { if (alive) setView({ data, failed: false }); })
      .catch(() => { if (alive) setView((prev) => (prev.data ? prev : { data: null, failed: true })); });
    return () => { alive = false; };
  }, [read, running]);
  const apply = useCallback((data: RunChangesOut) => {
    setView({ data, failed: false });
    setFinishingReads((n) => (data.state === "finishing" ? n + 1 : 0));
  }, []);
  useFreshRead(view.data?.state === "finishing" && finishingReads < FINISHING_READS ? read : null, apply);
  return { ...view, stuck: view.data?.state === "finishing" && finishingReads >= FINISHING_READS };
}

type RunDetail = { run: UiRun | null; anomalies: AnomalyDto[]; failed: boolean; reload: () => void };

/** INB7-c4a: the run's own record (GET /runs/{id}) and the fleet's anomalies this run completed (GET /runs/anomalies over the
 *  page's range), read once asked for (a null id reads nothing), again when it stops running, and after its details are cleared. */
function useRunDetail(runId: number | null, running: boolean): RunDetail {
  const { t } = useTranslation();
  const range = useActivityStore((s) => s.range);
  const [shown, setShown] = useState<{ run: UiRun | null; anomalies: AnomalyDto[]; failed: boolean }>({ run: null, anomalies: [], failed: false });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (runId == null) return;
    let alive = true;
    // The anomalies are a second opinion: a failed read of them leaves the run's own record to speak.
    const anomalies = api.getRunAnomalies(range).then((all) => all.filter((a) => a.run_id === runId)).catch(() => [] as AnomalyDto[]);
    Promise.all([api.getRun(runId), anomalies])
      .then(([dto, mine]) => { if (alive) setShown({ run: toUiRun(dto, t), anomalies: mine, failed: false }); })
      .catch(() => { if (alive) setShown((prev) => (prev.run ? prev : { run: null, anomalies: [], failed: true })); });
    return () => { alive = false; };
  }, [runId, running, version, range, t]);
  return { ...shown, reload: useCallback(() => setVersion((n) => n + 1), []) };
}

type T = (key: string, options?: Record<string, unknown>) => string;

/** INB7-c4b: the Hands trace and the judgment ledger, read when 「诊断」 first opens and again when the run stops running. Each read
 *  is a second opinion: one that fails shows nothing of it. */
type Sidelights = { trace: HandsTraceEntry[]; judgments: JudgmentRow[]; loaded: boolean };
function useSidelights(active: boolean, running: boolean): Sidelights {
  const [shown, setShown] = useState<Sidelights>({ trace: [], judgments: [], loaded: false });
  useEffect(() => {
    if (!active) return;
    let alive = true;
    Promise.all([
      getHandsTrace(SIDELIGHT_ROWS).then((r) => r.entries ?? []).catch(() => [] as HandsTraceEntry[]),
      request<{ items: JudgmentRow[] }>(`/judgments?limit=${SIDELIGHT_ROWS}`).then((r) => r.items ?? []).catch(() => [] as JudgmentRow[]),
    ]).then(([trace, judgments]) => { if (alive) setShown({ trace, judgments, loaded: true }); });
    return () => { alive = false; };
  }, [active, running]);
  return shown;
}

/** The most either read returns (the server's own cap): a run older than the last 500 Hands calls or judgments shows none of them. */
const SIDELIGHT_ROWS = 500;
/** Judgments made right after the reply (whether to remember, whether the job was done) still belong to its run. */
const JUDGED_AFTER_MS = 120_000;

/**
 * Which Hands calls and judgments are the run's. Each is by its `run_id` (Hands #632, judgments #637), never by time: one logged
 * late has the right id and a later time, and runs overlap. An older one with no id falls back to the run's conversation and
 * window (for a judgment, to shortly after its end), marked matched by time.
 */
function sidelightsOf(runId: number, proc: RunProcessOut | null, { trace, judgments, loaded }: Sidelights):
  { hands: { entry: HandsTraceEntry; byTime: boolean }[]; judgments: { row: JudgmentRow; byTime: boolean }[]; loaded: boolean } {
  const conversation = proc?.conversation_id;
  const start = at(proc?.started_at);
  const end = proc?.ended_at ? at(proc.ended_at) : Date.now();
  const within = (time: string, after = 0) => Number.isFinite(start) && at(time) >= start && at(time) <= end + after;
  const hands = trace.flatMap((entry) => entry.run_id != null
    ? (Number(entry.run_id) === runId ? [{ entry, byTime: false }] : [])
    : (conversation && entry.conversation === conversation && within(entry.at) ? [{ entry, byTime: true }] : []));
  return { hands, loaded, judgments: judgments.flatMap<{ row: JudgmentRow; byTime: boolean }>((row) => row.run_id != null
    ? (Number(row.run_id) === runId ? [{ row, byTime: false }] : [])
    : (conversation && row.conversation_id === conversation && within(row.created_at, JUDGED_AFTER_MS) ? [{ row, byTime: true }] : [])) };
}
const dimLabel = (dim: unknown, t: T) => (typeof dim === "string" && DIMENSION_LABEL_KEYS[dim] ? t(DIMENSION_LABEL_KEYS[dim]) : String(dim ?? ""));

/**
 * What went wrong in a run: its own error; the judge's word when it could not score it, each check it failed (a warning shows on
 * the score row, not here), and a failing streak this run completed (⓪Plan's review of PR 631, 1); then each step that failed, in
 * the conversation's step words.
 */
function problemsOf(run: UiRun | null, anomalies: AnomalyDto[], steps: Step[], t: T): string[] {
  const own = run?.errorText ? [[run.errorKind, run.errorText].filter(Boolean).join(": ")] : [];
  const judge = run?.status === "score_failed" ? [t("activityPage.judgeFailed")] : [];
  const failed = (run?.dimensions ?? []).filter((d) => d.status === "fail").map((d) => [d.label, d.comment].filter(Boolean).join(": "));
  const streaks = anomalies.filter((a) => a.title_key === "anomaly.dim_streak.title").map((a) => {
    const params = { ...a.params, name: a.spawn_name, dim: dimLabel(a.params.dim, t) };
    return [t(a.title_key, params), a.detail_key ? t(a.detail_key, params) : ""].filter(Boolean).join(" · ");
  });
  return [...own, ...judge, ...failed, ...streaks,
    ...steps.filter((entry) => !entry.ok).map((entry) => [stepText(entry, t), entry.summary].filter(Boolean).join(" · "))];
}

/**
 * INB7-c4a, board F's 「诊断」: the picked run's facts (run, model, tokens in and out, cost, duration, score), its problems, and
 * the old drawer's two tools: clearing its debug details (asked first; it cannot be undone) and exporting it as Markdown. The
 * drawer itself, with its fleet radar and history sparkline, is gone (the user, 2026-11-02: remove it).
 */
function RunDiagnosis({ detail, usd, problems, hands, judgments, sidelightsLoaded, onCleared }: {
  detail: RunDetail; usd: number | null; problems: string[]; onCleared: () => void;
  hands: { entry: HandsTraceEntry; byTime: boolean }[]; judgments: { row: JudgmentRow; byTime: boolean }[]; sidelightsLoaded: boolean;
}) {
  const { t } = useTranslation();
  const [clearing, setClearing] = useState(false);
  const { run, failed } = detail;
  if (!run) return <p className="mt-2 text-xs text-muted-foreground">{t(failed ? "activityPage.changesFailed" : "activityPage.changesLoading")}</p>;
  const tokens = run.tokensEstimated || (run.tokensIn == null && run.tokensOut == null)
    ? `≈ ${fmtTok(run.taskTokens)}` : `${run.tokensIn != null ? fmtTok(run.tokensIn) : "—"} / ${run.tokensOut != null ? fmtTok(run.tokensOut) : "—"}`;
  const warnings = run.dimensions.filter((d) => d.status === "warn").length;
  const facts: [string, string][] = [
    ["activityPage.diagRun", `#${run.id}`],
    ["activityPage.diagModel", [run.model, run.provider].filter(Boolean).join(" · ") || "—"],
    ["activityPage.diagTokens", tokens],
    ["activityPage.diagCost", usd != null ? fmtUsd(usd) : "—"],
    ["activityPage.diagDuration", run.totalMs != null ? fmtMs(run.totalMs) : "—"],
    ["activityPage.diagScore", run.scored && run.overallScore != null
      ? `${run.overallScore}/10 · ${t(`replay.badge_${run.overallBadge ?? "ok"}`)}${warnings ? ` · ⚠ ${warnings}` : ""}` : t("activityPage.notScored")],
  ];
  // Held from the click, so a second click while the question is open does not ask again (⓪Plan's review of PR 631, 3).
  const clear = async () => {
    setClearing(true);
    try {
      if (!(await confirmSheet({ title: t("confirm.runTitle"), body: t("confirm.runBody"), action: t("confirm.clear") }))) return;
      await api.redactRun(run.id);
      onCleared();
    } finally { setClearing(false); }
  };
  return (
    <div className="mt-2 space-y-3 text-[12px]">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1" data-testid="diag-facts">
        {facts.map(([key, value]) => (
          <div key={key} className="contents">
            <dt className="text-subtle-foreground">{t(key)}</dt><dd className="truncate font-mono text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      <div>
        <div className="text-[10.5px] font-medium uppercase tracking-wide text-subtle-foreground">{t("activityPage.problems")}</div>
        {problems.length === 0
          ? <p className="mt-1 text-muted-foreground">✓ {t("activityPage.noProblems")}</p>
          : <ul className="mt-1 space-y-0.5">{problems.map((problem, i) => (
            <li key={i} data-testid="diag-problem" className="flex gap-1.5 text-foreground">
              <X className="mt-0.5 h-3 w-3 shrink-0 text-danger" aria-hidden /><span className="min-w-0 break-words">{isolate(problem)}</span>
            </li>))}</ul>}
      </div>
      {/* Once read, each section shows, saying what it looked through when it found nothing (⓪Plan's review of PR 634). */}
      {sidelightsLoaded && <div data-testid="diag-hands">
        <div className="text-[10.5px] font-medium uppercase tracking-wide text-subtle-foreground">{t("hands.activity.title")}</div>
        {!hands.length && <p className="mt-1 text-muted-foreground">{t("activityPage.noHandsFound")}</p>}
        <ul className="mt-1 space-y-0.5">{hands.map(({ entry, byTime }, i) => {
          const Icon = handsOpIcon(entry.op);
          return (
            <li key={`${entry.at}-${i}`} data-testid="diag-hands-row" data-target={entry.target ?? ""} className="flex items-center gap-1.5">
              <Icon size={12} aria-hidden data-op={entry.op} className="shrink-0 text-muted-foreground" />
              <span className="shrink-0 text-foreground">{entry.app ?? "—"}</span>
              <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{entry.op}</span>
              {/* Never typed text: its length (0.1.53). */}
              <span className="min-w-0 flex-1 truncate text-muted-foreground">
                {entry.target ? isolate(entry.target) : ""}{entry.typed_chars != null ? ` (${entry.typed_chars})` : ""}</span>
              {byTime && <span className="shrink-0 text-[10.5px] text-subtle-foreground" title={t("activityPage.matchedByTimeNote")}>
                {t("activityPage.matchedByTime")}</span>}
              <span className={`shrink-0 font-mono text-[11px] ${entry.outcome === "ok" ? "text-subtle-foreground" : "text-danger"}`}>{entry.outcome}</span>
            </li>);
        })}</ul>
      </div>}
      {sidelightsLoaded && <div data-testid="diag-judgments">
        <div className="text-[10.5px] font-medium uppercase tracking-wide text-subtle-foreground">{t("activityPage.judgments")}</div>
        {!judgments.length && <p className="mt-1 text-muted-foreground">{t("activityPage.noJudgmentsFound")}</p>}
        <ul className="mt-1 space-y-0.5">{judgments.map(({ row: r, byTime }) => {
          const Icon = judgmentIcon(r.point);
          return (
            <li key={r.id} data-testid="diag-judgment" data-id={r.id} className="flex items-center gap-2">
              <Icon size={12} aria-hidden data-point-icon={r.point} className="shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate text-foreground">{t(POINT_KEY[r.point] ?? r.point)}</span>
              {byTime && <span className="shrink-0 text-[10.5px] text-subtle-foreground" title={t("activityPage.matchedByTimeNote")}>
                {t("activityPage.matchedByTime")}</span>}
              {r.mode === "shadow" && <span className="shrink-0 rounded border border-border px-1.5 text-[10px] uppercase tracking-wide text-subtle-foreground">
                {t("activityPage.judgeShadow")}</span>}
              <span className="shrink-0 rounded-full bg-fill px-2 py-0.5 font-mono text-[11px] tabular-nums text-muted-foreground">{judgmentVerdict(t, r)}</span>
              {(r.outcome === "approved" || r.outcome === "declined") && <span className="shrink-0 text-muted-foreground">
                {t(r.outcome === "approved" ? "activityPage.youApproved" : "activityPage.youDeclined")}</span>}
            </li>);
        })}</ul>
      </div>}
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => void clear()} disabled={clearing}
          className="rounded-md border border-border px-2 py-0.5 text-[11.5px] text-muted-foreground hover:bg-foreground/5">
          {clearing ? t("replay.clearing") : t("replay.clear_btn")}</button>
        <button type="button" onClick={() => triggerDownload(`run-${run.id}.md`, buildRunMarkdown(run, t), "text/markdown;charset=utf-8")}
          className="rounded-md border border-border px-2 py-0.5 text-[11.5px] text-muted-foreground hover:bg-foreground/5">
          {t("replay.export_md")}</button>
      </div>
    </div>
  );
}

const KIND_COLOR = { made: "text-success", edited: "text-muted-foreground", deleted: "text-danger" } as const;
const STATE_WORD: Record<Exclude<RunChangesOut["state"], "kept">, string> = {
  running: "activityPage.changesWhenDone", finishing: "activityPage.changesSaving", interrupted: "activityPage.changesInterrupted",
  none: "activityPage.noChanges",
  expired: "activityPage.changesExpired", not_saved: "activityPage.changesNotSaved",
};

/**
 * INB7-c3, board F's 「改动」: what the picked run changed in your folders, from its own checkpoint, in the Overview's words; each
 * text path opens the DIFF1 side-by-side reader in place. A turn that was undone, or a path with no line diff (an image, say), is
 * listed without opening. Every other state says what it is: still running, being recorded, nothing changed, its record gone after
 * 7 days, or its folder not saved; and so do a read in flight and one that failed.
 */
function RunChanges({ runId, changes }: { runId: number; changes: RunChangesView }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<{ folder: string; path: string } | null>(null);
  const { data, failed } = changes;
  const note = (key: string) => <p className="mt-2 text-xs text-muted-foreground">{t(key)}</p>;
  if (!data) return note(failed ? "activityPage.changesFailed" : "activityPage.changesLoading");
  if (open) {
    return <div className="mt-2"><DiffReader conversationId={data.conversation_id} runId={runId} folder={open.folder} path={open.path}
      onBack={() => setOpen(null)} /></div>;
  }
  if (changes.stuck) return note("activityPage.changesNotYet");
  if (data.state !== "kept") return note(STATE_WORD[data.state]);
  return (
    <div className="mt-2">
      {data.undone && <span className="rounded bg-fill px-1.5 text-[10.5px] text-muted-foreground">{t("workbench.undone")}</span>}
      {data.legacy && <LegacyNote />}
      <ul className="mt-1 space-y-0.5">
        {data.paths.map((p, i) => {
          // v0.1.66: the turn's own first (the server sorts them so), then what changed while it ran, not tied to it.
          const heading = !isTurns(p) && (i === 0 || isTurns(data.paths[i - 1]));
          const name = baseName(p.path);
          const dir = p.path.slice(0, Math.max(0, p.path.length - name.length - 1));
          const parts = <>
            <span className={`min-w-12 shrink-0 text-[11px] ${KIND_COLOR[p.kind]}`}>{t(`workbench.${p.kind}`)}</span>
            <span className="min-w-0 truncate">{isolate(name)}</span>
            {p.ci && <span className="shrink-0 rounded bg-fill px-1 text-[10.5px] text-warning" title={t("workbench.ciFile")}
              data-testid="change-ci">CI</span>}
            <TieChip by={p.by} />
            {dir &&<span className="min-w-0 flex-1 truncate text-[11px] text-subtle-foreground" dir="rtl">{isolate(dir)}</span>}
          </>;
          const line = `flex w-full min-w-0 items-center gap-2 px-1.5 py-1 text-[12px]${isTurns(p) ? "" : " opacity-70"}${p.undone ? " line-through opacity-50" : ""}`;
          return (<Fragment key={`${p.folder}/${p.path}`}>
            {heading && <NotTiedHeading />}
            <li data-testid="inspector-change" data-tied={isTurns(p) || undefined} title={isolate(`${p.folder}/${p.path}`)}>
              {!data.undone && opensDiff(p.path)
                ? <button type="button" onClick={() => setOpen({ folder: p.folder, path: p.path })}
                  className={`${line} rounded-md text-left hover:bg-foreground/[0.04]`}>
                  {parts}<ChevronRight className="ml-auto h-3 w-3 shrink-0 text-subtle-foreground" aria-hidden /></button>
                : <div className={line}>{parts}</div>}
            </li>
          </Fragment>);
        })}
      </ul>
    </div>
  );
}
