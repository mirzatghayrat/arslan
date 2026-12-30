import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LiveSteps, PlanStepSlots, RailStep, Timeline } from './reply/ProcessList';
import PlanCard from './reply/PlanCard';
import DotMark from './kit/DotMark';
import type { MarkName } from './kit/dotShapes';
import { planView } from '../lib/plan';
import { fromSteps, neverRanWords, stepWords, type ProcessEntry } from '../lib/process';
import { fmtSpan, iconKindOf, rowKeys, runKeyOf, sandboxStopped, type IconKind } from '../lib/stepKinds';
import { usePrefersReducedMotion } from '../hooks/usePrefersReducedMotion';
import type { ToolStep } from '../api/client.types';
import type { useArslanStore } from '../stores/arslanStore';

/** Finished lines the window shows under the top row (board New-4); older ones roll up under the fade. */
export const LIVE_LINES = 3;

/** While a card waits: the latest steps the rail shows, the rest folded as "前面 N 步 ›" (board Combined-1). */
export const WAIT_LINES = 2;

/** 0.1.59: this long without a new step, the row says a long answer can take a few minutes. */
export const LONG_QUIET_MS = 60_000;

const LINE_PX = 28;

type CardLists = Pick<ReturnType<typeof useArslanStore.getState>, 'pendingCommands' | 'pendingWorkspaceWrites'
  | 'pendingSchedules' | 'pendingActions' | 'pendingCapabilities'>;

/** When the oldest card the running turn is blocked on arrived (board Combined-1); null when none blocks it. The
 *  cards the turn waits for an answer on: the permission cards (command, workspace write, schedule, action) and a
 *  capability card. A background job's card (`background`) is not this turn's, and an enroll card never blocks: the
 *  tool shows it and returns at once (tool_gates), and only the user's answer clears it (audit of #1338). */
export function turnWaitingSince(s: CardLists): number | null {
  return [...s.pendingCommands, ...s.pendingWorkspaceWrites, ...s.pendingSchedules, ...s.pendingActions,
    ...s.pendingCapabilities]
    .map((p) => ({ at: p.firstAt ?? p.receivedAt, background: (p as { background?: boolean }).background }))
    .filter((p) => !p.background && typeof p.at === 'number')
    .reduce<number | null>((a, p) => (a == null || p.at! < a ? p.at! : a), null);
}

/** The mark for each kind of tool (kit/dotShapes). A kind without a mark of its own is simply busy: the globe. */
const MARK: Partial<Record<IconKind, MarkName>> = {
  folder: 'look', file: 'look', edit: 'write', command: 'run', code: 'run', web: 'web', hands: 'hand', memory: 'memory', plan: 'plan',
};

/** What the top row's dots show: the tool in use now, from the program's record; between two steps, thinking. */
export function markOf(running: Pick<ProcessEntry, 'tool'> | undefined): MarkName {
  return (running && MARK[iconKindOf(running.tool)]) || 'think';
}

/** A finished step's mark in the window: a quiet check, a red ✕, or a dark ! for one the sandbox stopped; each named. */
function LineMark({ entry }: { entry: ProcessEntry }) {
  const { t } = useTranslation();
  if (sandboxStopped(entry)) {
    return <span role="img" aria-label={t('process.ra_tagSandbox')} data-mark="sandbox"
      className="w-3 shrink-0 text-center text-[11px] font-semibold leading-none text-foreground">!</span>;
  }
  if (entry.status === 'error') {
    return <span role="img" aria-label={t(entry.refused ? neverRanWords(entry.refused).tag : 'process.stepFailed')} data-mark="error"
      className="w-3 shrink-0 text-center text-[11px] font-semibold leading-none text-danger">✕</span>;
  }
  return <svg role="img" aria-label={t('process.ra_stepDone')} data-mark="ok" width={12} height={12} viewBox="0 0 14 14" fill="none"
    stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" className="shrink-0 text-subtle-foreground">
    <path d="M3 7.5l2.6 2.6L11 4.5" /></svg>;
}

/**
 * LiveActivity — the block while a turn runs (v0.1.66 reply area, board New-4; spec section A).
 * A fixed top row: the dot mark of what is being done (kit/DotMark), the current step as one sentence with a light sweep, "第 N 步 · S 秒".
 * Under it a fixed-height window: each finished step one smaller grey line (its mark, sentence, seconds), at most
 * three, older ones rolling up under a top fade. A turn just started shows the top row alone. A click opens the full
 * list (board New-7). While a card waits for the user (board Combined-1) the top row is the still waiting mark, "等你确认" and how
 * long it has waited, over the rail with the latest two steps; the card itself is drawn at its step by lane U2
 * (StepSlotContext). At the turn's end the block is swapped for the reply's pill (ReplyFooter): no fold animation.
 * A time stands right after its words, never at the block's far edge: the block is as wide as the cards in it (#1503).
 * Reduced motion: nothing moves and the title is plain text.
 */
function fmtElapsed(startedAt: number | null, now: number, t: (k: string, o?: Record<string, unknown>) => string): string {
  return fmtSpan(startedAt ? Math.floor(Math.max(0, now - startedAt) / 1000) * 1000 : 0, t);   // a counter: whole seconds gone
}

export default function LiveActivity({
  steps,
  startedAt,
  quietSince,
  waitingSince = null,
  runId = null,
}: {
  steps: ToolStep[];
  startedAt: number | null;
  /** When the turn last moved (a step, a token); null = unknown, counts from startedAt. */
  quietSince?: number | null;
  /** When the oldest card of this turn still waiting for the user arrived; null = none waits. */
  waitingSince?: number | null;
  /** The running turn's run (the store's `activeRunId`): the first part of its rows' keys, as the cards' (lib/stepKinds). */
  runId?: number | null;
}) {
  const { t } = useTranslation();
  const still = usePrefersReducedMotion();
  const [now, setNow] = useState(() => Date.now());
  const [open, setOpen] = useState(false);
  const [unfolded, setUnfolded] = useState(false);
  const [openRow, setOpenRow] = useState<number | null>(null);
  useEffect(() => {
    const iv = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(iv);
  }, []);
  // Each wait starts folded: "前面 N 步" opened for one card stays shut for the next.
  useEffect(() => { setUnfolded(false); }, [waitingSince]);
  const entries = fromSteps(steps);
  // A turn that keeps a plan shows the plan card (its list only) and the one step running now.
  const plan = planView(entries);
  const runKey = runKeyOf(runId);
  const tools = entries.map((e, i) => ({ e, i })).filter(({ e }) => e.kind === 'tool');
  const running = [...tools].reverse().find(({ e }) => e.status === 'running')?.e;
  const waiting = waitingSince != null;
  if (plan) {
    return <div className="flex max-w-xl flex-col gap-1.5" data-testid="live-activity">
      <PlanStepSlots entries={entries} runKey={runKey} where="live">
        <PlanCard view={plan} live mark={waiting ? "wait" : markOf(running)} /><LiveSteps entries={entries} />
      </PlanStepSlots>
    </div>;
  }
  const keys = rowKeys(entries, runKey);
  // Owner, 2026-12-13: the top line is Arslan's own reason for a command (as in the mock), else the step's words.
  const runningWhy = [...steps].reverse().find((x) => x.kind !== 'note' && x.status === 'running')?.why;
  const done = tools.filter(({ e }) => e.status !== 'running').map(({ e }) => e);
  const since = quietSince ?? startedAt;
  const title = running ? (runningWhy || stepWords(running, t))
    : t(since != null && now - since > LONG_QUIET_MS ? 'working.long' : 'working.thinking');
  const time = fmtElapsed(startedAt, now, t);

  if (waiting) {
    const hidden = unfolded ? 0 : Math.max(0, tools.length - WAIT_LINES);
    return (
      <div className="flex max-w-xl flex-col gap-1" data-testid="live-activity" data-state="waiting">
        <div className="grid min-h-8 grid-cols-[22px_minmax(0,auto)_auto] items-center justify-start gap-x-3" data-testid="live-top">
          <DotMark mark="wait" className="justify-self-center text-ask" testId="live-wait" />
          <span className="truncate text-[14px] text-foreground" data-testid="live-title">{t('process.ra_waiting')}</span>
          <span className="whitespace-nowrap text-[12.5px] tabular-nums text-ask" data-testid="live-time">
            {t('process.ra_waited', { time: fmtSpan(now - waitingSince, t) })}</span>
        </div>
        <div className="relative flex flex-col pl-7" data-testid="step-timeline">
          <span aria-hidden className="absolute bottom-4 left-2 top-4 w-px bg-border" />
          {hidden > 0 && <button type="button" onClick={() => setUnfolded(true)} data-testid="live-earlier"
            className="relative flex min-h-[30px] items-center text-left text-[12.5px] text-muted-foreground hover:text-foreground">
            <span aria-hidden className="absolute -left-[22px] top-1/2 -mt-[2.5px] h-[5px] w-[5px] rounded-full bg-subtle-foreground shadow-[0_0_0_3px_var(--background)]" />
            {t('process.ra_earlier', { count: hidden })} ›</button>}
          {tools.slice(hidden).map(({ e, i }) => <RailStep key={keys[i]!} entry={e} stepKey={keys[i]!} where="live"
            open={openRow === i} onToggle={() => setOpenRow(openRow === i ? null : i)} />)}
        </div>
      </div>
    );
  }

  const shown = Math.min(done.length, LIVE_LINES);
  // One line more than the window holds, so the oldest rolls up and out under the fade when a new one comes in.
  const lines = done.slice(-(LIVE_LINES + 1));
  return (
    <div className="flex max-w-xl flex-col gap-1" data-testid="live-activity" data-state="running">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} data-testid="live-top"
        className="grid min-h-8 w-full grid-cols-[22px_minmax(0,auto)_auto] items-center justify-start gap-x-3 text-left">
        <DotMark mark={markOf(running)} className="justify-self-center text-foreground" testId="live-dots" />
        <span className="min-w-0 truncate text-[14px]" data-testid="live-title">
          <span className={still ? 'text-foreground' : 'ra-sweep'} data-sweep={still ? undefined : ''}>{title}</span></span>
        <span className="whitespace-nowrap text-[12.5px] tabular-nums text-subtle-foreground" data-testid="live-time">
          {tools.length ? t('process.ra_stepOf', { n: tools.length, time }) : time}</span>
      </button>
      {open ? <div className="ml-[34px]" data-testid="live-full"><Timeline entries={entries} runKey={runKey} boxed follow /></div>
        : shown > 0 && (
          <button type="button" onClick={() => setOpen(true)} data-testid="live-window" aria-label={t('process.viewProcess')}
            className="ra-window relative ml-[34px] overflow-hidden text-left" style={{ height: shown * LINE_PX }}>
            <div key={done.length} className={`absolute inset-x-0 bottom-0 flex flex-col ${still ? '' : 'ra-roll'}`}>
              {lines.map((e, j) => (
                <div key={done.length - lines.length + j} data-testid="live-line" data-hidden={j < lines.length - shown ? '' : undefined}
                  className="flex h-7 items-center gap-2 text-[13px] text-muted-foreground">
                  <LineMark entry={e} />
                  <span className="min-w-0 truncate">{stepWords(e, t)}</span>
                  <span className="shrink-0 text-[12px] tabular-nums text-subtle-foreground" data-testid="live-line-time">
                    {e.confirmed ? t('process.ra_tagConfirmed') : e.ms != null ? fmtSpan(e.ms, t) : ''}</span>
                </div>
              ))}
            </div>
            {done.length > LIVE_LINES && <span aria-hidden data-testid="live-fade" className="ra-fade pointer-events-none absolute inset-x-0 top-0 h-[22px]" />}
          </button>
        )}
    </div>
  );
}
