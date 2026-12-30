import { memo, useEffect, useRef, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, MoreHorizontal } from "lucide-react";
import { api } from "../../api/client";
import type { OpenedPage, ProcessSummary, RunCheckpoint } from "../../api/client.types";
import { useDismissable } from "../../hooks/useDismissable";
import { useUnfinishedCommands } from "../../hooks/useUnfinishedCommands";
import { fmtTok, fmtUsd } from "../../lib/usageFormat";
import { fmtDuration, type ProcessEntry } from "../../lib/process";
import CopyButton from "../CopyButton";
import { buildStandaloneHtml, exportMarkdown, triggerDownload } from "../MessageBody";
import LearnedLine from "../LearnedLine";
import { endedLine } from "../background/words";
import type { Message } from "../../types";
import { toast } from "../kit";
import ProcessList, { fetchProcess, toEntries } from "./ProcessList";
import { planProgress, planView, type PlanProgress } from "../../lib/plan";
import { PagesButton, PagesList, webPages } from "./PagesRead";
import StepPill from "./StepPill";
import { toolsOf } from "../../lib/stepKinds";
import UndoTurnSheet from "./UndoTurnSheet";

/** 0.1.58 §1: opens Activity with this turn in its drawer (App listens). */
export const OPEN_ACTIVITY_RUN_EVENT = "arslan:open-activity-run";

export interface ReplyProcess {
  runId: number | null;
  entries: ProcessEntry[];
  summary: ProcessSummary;
}

/** Open upwards unless the anchor is too close to the top of the window to fit. */
const ROOM = 260;
const upward = (el: HTMLElement | null) => !el || el.getBoundingClientRect().top > ROOM;

const iconBtn = "rounded-md p-1 text-subtle-foreground hover:bg-foreground/5 hover:text-foreground focus:opacity-100";

/** "plan 4 of 8" for the pill: the plan's items not dropped, and how many are done. Read from the turn's steps: the ones in
 *  memory, or (a reloaded reply that kept a plan) the recorded run, fetched once like the opened list does, and only when the
 *  row scrolls into view (a long conversation would otherwise fetch every plan run at once). Where the browser has no
 *  IntersectionObserver it is fetched at once. A failed read shows no plan words. */
function usePlanProgress(process: ReplyProcess, anchor: RefObject<HTMLElement | null>): PlanProgress | null {
  const { runId, entries, summary } = process;
  const live = planView(entries);
  const [recorded, setRecorded] = useState<PlanProgress | null>(null);
  const [seen, setSeen] = useState(false);
  const need = !live && !!summary.plan && !!runId;
  useEffect(() => {
    if (!need || seen) return;
    const el = anchor.current;
    if (!el || typeof IntersectionObserver === "undefined") { setSeen(true); return; }
    const io = new IntersectionObserver((hits) => { if (hits.some((h) => h.isIntersecting)) setSeen(true); });
    io.observe(el);
    return () => io.disconnect();
  }, [need, seen, anchor]);
  useEffect(() => {
    if (!need || !seen || !runId) return;
    let alive = true;
    fetchProcess(runId).then((out) => { if (alive) setRecorded(planProgress(planView(toEntries(out)))); }).catch(() => {});
    return () => { alive = false; };
  }, [need, seen, runId]);
  return live ? planProgress(live) : recorded;
}

/** The model name; a click shows what the turn used (0.1.58 §1, decision 3: tokens leave the reply row). */
function ModelUsage({ summary }: { summary: ProcessSummary }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [up, setUp] = useState(true);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const usage = summary.usage;
  const models = usage?.models?.map((m) => m.model).filter(Boolean) ?? [];
  if (!models.length) return null;
  const est = usage?.estimated ? "≈ " : "";
  const row = (label: string, value: string, testId?: string) => (
    <div className="flex justify-between gap-6" data-testid={testId}><span className="text-muted-foreground">{label}</span>
      <span className="font-mono tabular-nums">{value}</span></div>
  );
  // K3: the share of the turn's whole input read from the provider's cache (only when it reported one).
  const cacheHit = usage?.cache_read != null && usage.input_total ? Math.round((usage.cache_read / usage.input_total) * 100) : null;
  return (
    // In a narrow column the name gives way first, before what the turn did.
    <span className="relative min-w-6 shrink-[9999]">
      <button ref={anchorRef} type="button" onClick={() => { setUp(upward(anchorRef.current)); setOpen((v) => !v); }}
        aria-expanded={open} aria-haspopup="dialog"
        title={t("process.model")} data-testid="reply-model"
        className="inline-flex max-w-[min(220px,100%)] items-center gap-0.5 whitespace-nowrap rounded-md px-1 py-0.5 font-mono text-[11px] text-subtle-foreground hover:text-foreground">
        <span className="truncate">{models.join(" + ")}</span><ChevronDown className="h-3 w-3 shrink-0" />
      </button>
      {open && <div ref={floatingRef} role="dialog" data-testid="reply-usage"
        className={`absolute right-0 z-30 w-72 rounded-xl border border-border bg-background p-3 text-[12px] shadow-lg ${up ? "bottom-full mb-1.5" : "top-full mt-1.5"}`}>
        <div className="mb-1.5 font-semibold">{models.join(" + ")}</div>
        <div className="flex flex-col gap-1">
          {usage?.calls != null && row(t("process.calls"), t("process.callsN", { count: usage.calls }))}
          {usage?.tokens_in != null && row(t("process.input"), `${est}${fmtTok(usage.tokens_in)}`)}
          {usage?.tokens_out != null && row(t("process.output"), `${est}${fmtTok(usage.tokens_out)}`)}
          {usage?.tokens_in == null && usage?.tokens_total != null && row(t("process.input"), `${est}${fmtTok(usage.tokens_total)}`)}
          {cacheHit != null && row(t("process.cacheHit"), `${cacheHit}%`, "reply-cache")}
          {row(t("process.cost"), usage?.usd != null ? `≈ ${fmtUsd(usage.usd)}` : t("process.unknown"))}
          {summary.ms != null && row(t("process.time"), fmtDuration(summary.ms))}
        </div>
        <p className="mt-2 border-t border-border pt-2 text-[11.5px] leading-snug text-subtle-foreground">{t("process.inputWhy")}</p>
      </div>}
    </span>
  );
}

/**
 * The one row under an Arslan reply (0.1.58 §1, decision 1): what it did ("✓ 6 步 · 48 秒",
 * opening the steps below), copy, ⋯, and which model — in the place the "…" was, nothing
 * above the answer. The latest reply shows it all; earlier ones show copy and ⋯ on hover.
 * #1361: a practice the turn learned is one short line under this row (`learned`: its messages, in order); the pill
 * leaves little room for it beside the model name in the 720px column.
 * `cut`: it was cut short, so no stored reply stands for it: there is nothing to undo by it, and perhaps nothing to copy.
 * `pages`: the web pages opened for it, an icon beside the steps. Both open in the same place, one at a time.
 */
export default memo(function ReplyFooter({ text, process, latest, onReplay, learned, pages, cut }: {
  text: string; process: ReplyProcess; latest: boolean; onReplay?: (runId: number) => void; learned?: Message[]; pages?: OpenedPage[]; cut?: boolean;
}) {
  const { t } = useTranslation();
  // A turn is one line when it ends, a plan turn too (the owner, 2026-12-20, overturning v0.1.66's "opens with a plan"): only
  // the user's click opens it, and their choice wins.
  const [open, setOpen] = useState<"steps" | "pages" | null>(null);
  const toggle = (what: "steps" | "pages") => setOpen(open === what ? null : what);
  const read = webPages(pages);
  const [menu, setMenu] = useState(false);
  const [menuUp, setMenuUp] = useState(true);
  const rowRef = useRef<HTMLDivElement>(null);
  const planProgress = usePlanProgress(process, rowRef);
  const [undo, setUndo] = useState<RunCheckpoint | null>(null);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(menu, () => setMenu(false));
  const { summary, runId } = process;
  const commands = useUnfinishedCommands(runId, summary.commands);
  const quiet = latest ? "" : "opacity-0 group-hover/reply:opacity-100 focus-within:opacity-100";
  const downloadHtml = () => {
    const root = rowRef.current?.closest("[data-reply]")?.querySelector("[data-md-root]");
    triggerDownload(`message-${Date.now()}.html`, buildStandaloneHtml(root?.innerHTML ?? "", "Arslan export"), "text/html;charset=utf-8");
  };
  const item = "block w-full rounded px-2 py-1.5 text-left text-[12px] hover:bg-foreground/5";
  // 0.1.63 S3b: what an undo would cover is read when asked, so the sheet says what is true now.
  const askUndo = async (id: number) => {
    setMenu(false);
    try {
      setUndo(await api.runCheckpoint(id));
    } catch {
      toast(t("process.undoFailed"));
    }
  };
  return (
    <div data-testid="reply-footer">
      <div ref={rowRef} className="flex min-h-[26px] items-center gap-2">
        {summary.steps > 0 && (
          <StepPill summary={summary} tools={summary.tools ?? toolsOf(process.entries)} plan={planProgress} open={open === "steps"} onToggle={() => toggle("steps")} />
        )}
        {read.length > 0 && <PagesButton count={read.length} open={open === "pages"} onToggle={() => toggle("pages")}
          className={`shrink-0 ${summary.steps > 0 ? "" : "-ml-1 "}${iconBtn}`} />}
        <span className={`flex items-center gap-0.5 transition-opacity ${read.length > 0 ? "-ml-1.5 " : ""}${quiet}`}>
          {(text || !cut) && <CopyButton text={text} className={iconBtn} />}
          <span className="relative">
            <button ref={anchorRef} type="button" aria-label={t("process.more")} aria-haspopup="menu" aria-expanded={menu}
              onClick={() => { setMenuUp(upward(anchorRef.current)); setMenu((v) => !v); }} className={iconBtn} data-testid="reply-more">
              <MoreHorizontal className="h-3.5 w-3.5" aria-hidden />
            </button>
            {menu && <div ref={floatingRef} role="menu"
              className={`absolute left-0 z-30 min-w-44 rounded-md border border-border bg-background p-1 shadow-md ${menuUp ? "bottom-full mb-1" : "top-full mt-1"}`}>
              {runId && onReplay && <button type="button" role="menuitem" className={item} data-testid="reply-replay"
                onClick={() => { setMenu(false); onReplay(runId); }}>{t("process.viewProcess")}</button>}
              {runId && <button type="button" role="menuitem" className={item}
                onClick={() => { setMenu(false); window.dispatchEvent(new CustomEvent(OPEN_ACTIVITY_RUN_EVENT, { detail: runId })); }}>
                {t("process.openActivity")}</button>}
              <button type="button" role="menuitem" className={item} data-testid="reply-download-md"
                onClick={() => { setMenu(false); triggerDownload(`message-${Date.now()}.md`, exportMarkdown(text), "text/markdown;charset=utf-8"); }}>
                {t("process.downloadMd")}</button>
              <button type="button" role="menuitem" className={item} onClick={() => { setMenu(false); downloadHtml(); }}>
                {t("process.downloadHtml")}</button>
              {runId && !cut && <button type="button" role="menuitem" className={item} data-testid="reply-undo"
                onClick={() => askUndo(runId)}>{t("process.undoTurn")}</button>}
            </div>}
          </span>
        </span>
        <span className="flex-1" />
        <ModelUsage summary={summary} />
      </div>
      {/* v0.1.69: the app's own line for each command of this turn that didn't end by itself, whatever the reply says */}
      {commands.map((c) => <div key={c.id} data-testid="reply-unfinished" className="mt-1 flex min-w-0 gap-1.5 text-[11px] text-muted-foreground">
        <code className="min-w-0 truncate font-mono" title={c.command}>{c.command}</code>
        <span className="max-w-[80%] shrink-0">· {endedLine(c, t)}</span>
      </div>)}
      {!!learned?.length && <div className="mt-1 flex flex-col items-start gap-0.5" data-testid="reply-learned">
        {learned.map((m) => m.learned && <LearnedLine key={m.id} id={m.learned.id} text={m.text} status={m.learned.status}
          notInEffect={m.learned.notInEffect} />)}
      </div>}
      {open === "steps" && <ProcessList runId={runId} live={process.entries} onReplay={onReplay} boxed />}
      {open === "pages" && read.length > 0 && <PagesList pages={read} />}
      {undo && runId && <UndoTurnSheet runId={runId} info={undo} onClose={() => setUndo(null)} />}
    </div>
  );
});
