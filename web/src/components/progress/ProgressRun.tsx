/**
 * One task on the progress page (docs/specs/2026-12-22-progress-page.md, 2.2): how it went, what it made, what it changed and whether that
 * can be undone, the moments worth knowing, and the steps and usage behind one line. It draws what `useProgressRun` answers: what is not
 * known says so and is never a zero. An undo is the conversation's own sheet; a card is answered in its conversation, never here.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { RunCheckpoint, StoredArtifact } from "../../api/client.types";
import type { ProgressRunDetail } from "../../api/progress.types";
import type { ProgressRunView } from "../../hooks/useProgress";
import { baseName } from "../../lib/fileKinds";
import { uiDate, uiLocale } from "../../lib/localeFormatting";
import { fmtTok, fmtUsd } from "../../lib/usageFormat";
import { Dialog, toast } from "../kit";
import ProcessList from "../reply/ProcessList";
import UndoTurnSheet from "../reply/UndoTurnSheet";
import RunReplay from "../RunReplay";
import FileIcon from "../workbench/FileIcon";
import Changes from "./Changes";
import Moments from "./Moments";
import { Again, Blank, dayKey, Quiet, reasonOwnWords, reasonWords, span, type Words } from "./parts";

interface Props {
  view: ProgressRunView;
  onBack: () => void;
  onOpenConversation: (conversationId: string) => void;
  /** Opens a file it made, as its conversation does. */
  onOpenFile: (conversationId: string, file: StoredArtifact) => void;
}

/** One array for good: ProcessList reads its steps again when this changes. */
const NO_STEPS: [] = [];

export default function ProgressRun({ view, onBack, onOpenConversation, onOpenFile }: Props) {
  const { t } = useTranslation();
  const w: Words = (key, values) => t(`progressPage.${key}`, values ?? {});
  const { run } = view;
  return (
    <div data-testid="progress-run" className="@container mx-auto w-full max-w-[720px] px-7 pb-12 pt-5 text-[13px] leading-5 tabular-nums text-foreground">
      <button type="button" onClick={onBack} data-testid="progress-back" className="-ml-1.5 flex h-8 items-center gap-1 rounded-[9px] pl-1 pr-2.5 text-muted-foreground hover:bg-fill hover:text-foreground">
        <ChevronLeft aria-hidden="true" size={15} />{t("nav.progress")}
      </button>
      {view.stale && <p role="status" className="mt-3 text-[12.5px] text-muted-foreground">{w("stale")} <Again onClick={view.reload}>{w("retry")}</Again></p>}
      {view.status === "missing" ? <Blank title={w("missingTitle")} body={w("missingBody")} />
        : view.status === "error" ? <Blank title={w("errorTitle")} body={w("errorBody")}><Quiet onClick={view.reload}>{w("retry")}</Quiet></Blank>
        : !run ? <p role="status" className="py-20 text-center text-muted-foreground">{w("loading")}</p>
        : <Task key={run.run_id} run={run} w={w} reload={view.reload} onOpenConversation={onOpenConversation} onOpenFile={onOpenFile} />}
    </div>
  );
}

function Task({ run, w, reload, onOpenConversation, onOpenFile }:
  { run: ProgressRunDetail; w: Words; reload: () => void } & Pick<Props, "onOpenConversation" | "onOpenFile">) {
  const [undo, setUndo] = useState<{ runId: number; info: RunCheckpoint } | null>(null);
  const [record, setRecord] = useState(false);
  const { t } = useTranslation();
  const title = useRef<HTMLHeadingElement>(null);
  // The row that was pressed is gone: the keyboard and a screen reader start at the task's name.
  useEffect(() => { title.current?.focus({ preventScroll: true }); }, []);
  const openUndo = (runId: number) => {
    api.runCheckpoint(runId).then((info) => setUndo({ runId, info }), () => toast(t("process.undoFailed")));
  };
  return (
    <>
      <h1 ref={title} tabIndex={-1} className={`mb-1.5 mt-[18px] break-words text-[20px] font-semibold leading-7 outline-none ${run.title === null ? "text-muted-foreground" : ""}`}>{run.title ?? w("titleHidden")}</h1>
      <Said run={run} w={w} />
      {run.state === "waiting" && <div className="mt-3"><Quiet onClick={() => onOpenConversation(run.conversation_id)}>{w("goToQuestion")}</Quiet></div>}
      {run.time && <TimeBar time={run.time} failed={run.steps.failed} w={w} />}
      {run.made.items.length > 0 && (
        <Section title={w("made")}>
          <ul>{run.made.items.map((file) => (
            <li key={`${file.run_id}/${file.filename}`} className="flex min-h-11 items-center gap-3">
              <FileIcon name={baseName(file.title)} size={15} />
              <span className="min-w-0 flex-1 truncate" title={file.title}>{baseName(file.title)}</span>
              <Quiet label={w("openNamed", { name: baseName(file.title) })} onClick={() => onOpenFile(run.conversation_id, file)}>{w("open")}</Quiet>
            </li>))}</ul>
          {run.made.total > run.made.items.length && <Small>{w("listCut", { n: run.made.items.length, total: run.made.total })}</Small>}
        </Section>
      )}
      <Section title={w("changed")}><Changes run={run} w={w} onUndo={openUndo} /></Section>
      <Section title={w("moments")}><Moments run={run} w={w} /></Section>
      <StepsAndUsage run={run} w={w} />
      <div className="mt-6 flex flex-wrap gap-2">
        <Quiet onClick={() => onOpenConversation(run.conversation_id)}>{w("openConversation")}</Quiet>
        <Quiet onClick={() => setRecord(true)}>{w("fullRecord")}</Quiet>
      </div>
      {/* The conversation's own dialog on a turn: every step with its text, the export, and erasing the details. Erased there, it reads so here. */}
      {record && <Dialog open bare width={960} title={t("replay.title")} testId="progress-record" onClose={() => { setRecord(false); reload(); }}>
        <RunReplay runId={run.run_id} onClose={() => { setRecord(false); reload(); }} /></Dialog>}
      {undo && <UndoTurnSheet runId={undo.runId} info={undo.info} onClose={() => { setUndo(null); reload(); }} />}
    </>
  );
}

/** How it went, in a sentence or two. A part that isn't known is left out or named, never guessed. */
function Said({ run, w }: { run: ProgressRunDetail; w: Words }) {
  const { i18n } = useTranslation();
  const locale = uiLocale(i18n.language);
  const stop = w("stop");
  const why = run.state === "stopped" || run.state === "failed" || run.state === "ended" ? reasonWords(run, w) : null;
  const lead = run.state === "running" || run.state === "ended" ? w(`lead_${run.state}`) : w(`state_${run.state}`);
  const cost = run.cost === "running" ? w("costLater") : run.usd !== null ? w("costIs", { usd: fmtUsd(run.usd) })
    : run.usd_known > 0 ? w("costPart", { usd: fmtUsd(run.usd_known) }) : w("costUnknown");
  const took = run.state === "running" ? w("soFar", { time: span(Date.now() - uiDate(run.started_at).getTime(), locale) })
    : run.duration_ms !== null ? w("took", { time: span(run.duration_ms, locale) }) : "";
  const facts = [w("started", { when: whenWords(run.started_at, locale, w) }), took, cost].filter(Boolean).join(w("comma"));
  const own = reasonOwnWords(run.reason);
  return (
    <>
      <p data-testid="progress-said" className="text-[15px] leading-[1.65] text-muted-foreground">
        <b className={`font-medium ${run.state === "failed" ? "text-danger" : "text-foreground"}`}>{[lead, why].filter(Boolean).join(w("comma"))}{stop}</b>
        {run.crashed && <>{w("crashNote")}{stop}</>}{facts}{stop.trim()}
      </p>
      {own && <p className="mt-1.5 line-clamp-6 whitespace-pre-wrap break-words text-[12.5px] text-muted-foreground">{own}</p>}
    </>
  );
}

function whenWords(at: string, locale: string, w: Words): string {
  const date = uiDate(at);
  const now = new Date();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const time = date.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  return dayKey(date) === dayKey(now) ? w("on_today", { time }) : dayKey(date) === dayKey(yesterday) ? w("on_yesterday", { time })
    : w("on_day", { day: date.toLocaleDateString(locale, { month: "long", day: "numeric" }), time });
}

/** The whole run as one thin bar: grey worked, hatched waited for the user, a red mark for each failed step. The line below says it in words. */
function TimeBar({ time, failed, w }: { time: NonNullable<ProgressRunDetail["time"]>; failed: number | null; w: Words }) {
  const { i18n } = useTranslation();
  const at = (ms: number) => `${Math.min(100, Math.max(0, (ms / Math.max(1, time.total_ms)) * 100))}%`;
  const grey = "color-mix(in srgb, var(--color-muted-foreground) 38%, var(--color-background))";
  const words = [w("working", { time: span(time.working_ms, i18n.language) }), time.waiting_ms > 0 ? w("waited", { time: span(time.waiting_ms, i18n.language) }) : "",
    failed ? w("stepsFailed", { count: failed }) : ""].filter(Boolean).join(w("comma"));
  return (
    <div className="mt-5" data-testid="progress-time">
      <div aria-hidden="true" className="relative h-2 overflow-hidden rounded" style={{ background: grey }}>
        {time.waits.map(({ from_ms, to_ms }, i) => <span key={i} data-part="wait" className="absolute inset-y-0 min-w-[3px] border-x-2 border-background"
          style={{ left: at(from_ms), width: at(to_ms - from_ms), background: `repeating-linear-gradient(135deg, ${grey} 0 1.6px, var(--color-background) 1.6px 4px)` }} />)}
        {time.failures.map(({ at_ms }, i) => <span key={i} data-part="failure" className="absolute inset-y-0 w-[3px] bg-danger" style={{ left: `min(${at(at_ms)}, calc(100% - 3px))` }} />)}
      </div>
      <Small>{words}</Small>
    </div>
  );
}

function StepsAndUsage({ run, w }: { run: ProgressRunDetail; w: Words }) {
  const { i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const Icon = open ? ChevronDown : ChevronRight;
  const { steps, usage, usd_helpers: helpers } = run;
  const active = run.state === "running" || run.state === "waiting";
  const name = (part: ProgressRunDetail["usage"][number]) => {
    if (part.run_id === run.run_id) return w("part_own");
    const sub = run.moments.find((m) => m.kind === "sub_session" && m.run_id === part.run_id);
    return part.sub_session_id ? (sub?.kind === "sub_session" && sub.title) || w("part_sub") : w("part_summary");
  };
  return (
    <section className="mt-8 border-t border-border pt-3">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="-ml-1.5 flex min-h-8 items-center gap-1.5 rounded-[9px] px-1.5 text-muted-foreground hover:text-foreground">
        <Icon aria-hidden="true" size={13} />{steps.recorded && steps.total ? w("allSteps", { count: steps.total }) : w("usage")}
      </button>
      {open && <div data-testid="progress-steps">
        {steps.recorded ? <ProcessList runId={run.run_id} live={NO_STEPS} /> : !active && <Small>{w("stepsNotSaved")}</Small>}
        <ul className="mt-3 space-y-2 text-[12.5px] text-muted-foreground">
          {usage.map((part) => (
            <li key={part.run_id} className="break-words"><span className="text-foreground">{name(part)}</span>{w("comma")}{[
              part.model, part.input_tokens !== null ? tokens("tokensIn", part.input_tokens, part.estimated) : "",
              part.output_tokens !== null ? tokens("tokensOut", part.output_tokens, part.estimated) : "",
              part.usd !== null ? fmtUsd(part.usd) : active ? "" : w("costUnknown"),
            ].filter(Boolean).join(w("comma"))}</li>))}
          {helpers.calls > 0 && <li>{w("helperCalls", { count: helpers.calls, usd: helpers.unknown > 0 ? w("atLeast", { usd: fmtUsd(helpers.usd) }) : fmtUsd(helpers.usd) })}</li>}
          {usage.length === 0 && active && <li>{w("countLater")}</li>}
        </ul>
      </div>}
    </section>
  );
  function tokens(key: string, n: number, estimated: boolean) {
    const text = w(key, { n: estimated ? fmtTok(n) : n.toLocaleString(uiLocale(i18n.language)) });
    return estimated ? w("about", { text }) : text;
  }
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <section className="mt-8"><h2 className="mb-2 text-[13px] font-semibold">{title}</h2>{children}</section>;
}

function Small({ children }: { children: ReactNode }) {
  return <p className="mt-2 text-[12.5px] text-muted-foreground">{children}</p>;
}
