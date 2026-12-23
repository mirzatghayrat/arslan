import { createContext, useContext, useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Check, ChevronDown, ChevronRight, Clock, Smartphone, X } from "lucide-react";
import { api } from "../../api/client";
import type { RunProcessOut } from "../../api/client.types";
import MarkdownLink from "../MarkdownLink";
import { familyOf, fmtDuration, group, leftRunning, neverRanWords, setMcpLabels, stepWords, type ProcessEntry, type ProcessItem, type StepDetail } from "../../lib/process";
import { planView } from "../../lib/plan";
import PlanCard from "./PlanCard";
import StepBox from "./StepBox";
import { failReason, rowKeys, runKeyOf, sandboxStopped } from "../../lib/stepKinds";
export { rowKeys };
import { useStepSlot } from "./stepSlot";
import { useCardRecords, type CardRecord } from "../../stores/cardRecords";

/** MCP server names for "server · tool" lines: fetched once (again after a minute), only when a step needs one. */
let mcpLoaded: { at: number; p: Promise<void> } | null = null;
function useMcpLabels(tool: string | undefined) {
  const [, bump] = useState(0);
  useEffect(() => {
    if (!tool?.startsWith("mcp_") || typeof api.listMcpServers !== "function") return;
    let alive = true;
    if (!mcpLoaded || Date.now() - mcpLoaded.at > 60_000) {
      const p = Promise.resolve().then(() => api.listMcpServers()).then(setMcpLabels).catch(() => { if (mcpLoaded?.p === p) mcpLoaded = null; });
      mcpLoaded = { at: Date.now(), p };
    }
    mcpLoaded.p.then(() => { if (alive) bump((n) => n + 1); });
    return () => { alive = false; };
  }, [tool]);
}
export function _resetMcpLabels() { mcpLoaded = null; setMcpLabels([]); }

/** #1194: the name Activity Monitor lists a process by (its program, without the path). */
function programName(command: string): string {
  return (command.trim().split(/\s+/)[0] || command).split("/").pop() || command;
}

/** One fetch per run per window: a finished reply's steps do not change. A run still being recorded is not kept, so a
 *  view opened on it while it ran (RunReplay from the task panel) never leaves its partial steps for a later list. */
const cache = new Map<number, Promise<RunProcessOut>>();
export function fetchProcess(runId: number): Promise<RunProcessOut> {
  let p = cache.get(runId);
  if (!p) {
    const q = api.runProcess(runId);
    p = q;
    cache.set(runId, q);
    q.then((out) => { if (stillRecording(out) && cache.get(runId) === q) cache.delete(runId); },
      () => { if (cache.get(runId) === q) cache.delete(runId); });
  }
  return p;
}
function stillRecording(out: RunProcessOut): boolean {
  return out.ended === "working" || out.status === "recording" || out.status === "running";
}
export function _resetProcessCache() { cache.clear(); }

/** How long a recorded turn waited for the user's click: only cards' measured waits of a second or more. */
export function waitedMs(out: RunProcessOut): number {
  return out.entries.reduce((sum, e) => sum + (typeof e.wait_ms === "number" && e.wait_ms >= WAIT_SHOWN_MS ? e.wait_ms : 0), 0);
}

export function toEntries(out: RunProcessOut): ProcessEntry[] {
  return out.entries.map((e) => e.kind === "note"
    ? { kind: "note", text: e.text ?? "", status: "ok" }
    : { kind: "tool", tool: e.tool, status: e.ok ? "ok" : "error", ms: e.ms ?? null, argsSummary: e.args_summary,
        summary: e.summary, detail: e.detail, raw: e.raw, refused: e.refused,
        ...(typeof e.run_ms === "number" ? { runMs: e.run_ms } : {}), ...(typeof e.wait_ms === "number" ? { waitMs: e.wait_ms } : {}),
        ...(typeof e.call === "number" ? { call: e.call } : {}) });
}

const mono = "font-mono text-[11px] leading-relaxed";

/** Output as code: its first lines with their real line breaks and indentation, then "+N lines" (Claude Code). */
function Lines({ head }: { head?: unknown }) {
  const { t } = useTranslation();
  const h = head as { lines?: string[]; more?: number } | undefined;
  if (!h?.lines?.length) return null;
  return (
    <div data-testid="step-output">
      <pre className={`${mono} m-0 overflow-x-auto whitespace-pre rounded-md bg-foreground/[0.04] px-2.5 py-1.5 text-foreground`}>{h.lines.join("\n")}</pre>
      {!!h.more && <div className="text-[11.5px] text-subtle-foreground">{t("process.moreLines", { count: h.more })}</div>}
    </div>
  );
}

type DiffLine = [" " | "-" | "+" | "fold", number | null, number | null, string];

/** An edit as a diff with line numbers (Claude Code's Update view): removed lines red, added green. */
function Diff({ diff }: { diff?: unknown }) {
  const { t } = useTranslation();
  const d = diff as { lines?: DiffLine[]; more?: number; numbered?: boolean; added?: number; removed?: number } | undefined;
  if (!d?.lines?.length) return null;
  return (
    <div data-testid="step-diff">
      <div className="text-muted-foreground">{t("process.diffCounts", { added: d.added ?? 0, removed: d.removed ?? 0 })}</div>
      <div className={`${mono} mt-1 overflow-x-auto rounded-md bg-foreground/[0.04] py-1`}>
        {d.lines.map(([op, oldNo, newNo, text], i) => op === "fold" ? (
          <div key={i} data-op="fold" className="px-2.5 text-subtle-foreground">⋯ {t("process.moreLines", { count: Number(text) || 0 })}</div>
        ) : (
          <div key={i} data-op={op} className={`whitespace-pre px-2.5 ${op === "-" ? "bg-danger/10 text-danger" : op === "+" ? "bg-success/10 text-success" : "text-foreground"}`}>
            <span className="inline-block w-8 select-none pr-2 text-right text-subtle-foreground">{d.numbered ? (op === "+" ? newNo : oldNo) : ""}</span>
            {op === " " ? "  " : `${op} `}{text}
          </div>
        ))}
      </div>
      {!!d.more && <div className="text-[11.5px] text-subtle-foreground">{t("process.moreLines", { count: d.more })}</div>}
    </div>
  );
}

/** Raw input or output, read: a JSON object shows as its keys, each string with its real line breaks, never escaped. */
function RawBlock({ text }: { text: string }) {
  let shown = text;
  try {
    const value = JSON.parse(text);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      shown = Object.entries(value as Record<string, unknown>)
        .map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v, null, 2)}`).join("\n");
    }
  } catch { /* not JSON (cut at its cap): as it is */ }
  return <pre className={`${mono} m-0 overflow-x-auto whitespace-pre-wrap break-words rounded-md bg-foreground/[0.04] p-2 text-muted-foreground`}>{shown}</pre>;
}

/** The few things worth seeing for one step — never its JSON (0.1.58 §1, decision 2). */
export function StepDetailView({ detail, raw }: { detail?: StepDetail; raw?: ProcessEntry["raw"] }) {
  const { t } = useTranslation();
  if (!detail) return null;
  const d = detail as Record<string, unknown> & StepDetail;
  const rows: React.ReactNode[] = [];
  const text = (v: unknown) => (typeof v === "string" ? v : "");
  switch (d.view) {
    case "search":
      rows.push(<div key="q" className="text-muted-foreground">{text(d.query)}{typeof d.count === "number"
        ? ` · ${t("process.results", { count: d.count })}` : ""}{d.provider ? ` · ${t("process.via", { provider: d.provider })}` : ""}</div>);
      for (const link of (d.links as { title: string; url: string }[] | undefined) ?? []) {
        rows.push(<div key={link.url} className="truncate"><MarkdownLink href={link.url}>{link.title || link.url}</MarkdownLink></div>);
      }
      break;
    case "page":
      rows.push(<div key="u" className="truncate"><MarkdownLink href={text(d.url)}>{text(d.title) || text(d.url)}</MarkdownLink></div>);
      if (typeof d.chars === "number" && d.chars > 0) rows.push(<div key="c" className="text-muted-foreground">{t("process.chars", { count: d.chars })}</div>);
      break;
    case "file":
    case "write":
    case "find":
      rows.push(<div key="p" className={`${mono} text-foreground`}>{text(d.path) || text(d.query)}</div>);
      if (typeof d.entries === "number") rows.push(<div key="e" className="text-muted-foreground">{t("process.entries", { count: d.entries })}</div>);
      if (typeof d.chars === "number") rows.push(<div key="c" className="text-muted-foreground">{t("process.chars", { count: d.chars })}</div>);
      if (typeof d.bytes === "number") rows.push(<div key="b" className="text-muted-foreground">{t("process.bytes", { count: d.bytes })}</div>);
      if (typeof d.count === "number") rows.push(<div key="n" className="text-muted-foreground">{t("process.results", { count: d.count })}</div>);
      break;
    case "edit":   // the step's title already names the file (Claude Code: "Update(path)", then the diff)
      if (d.diff) rows.push(<Diff key="d" diff={d.diff} />);
      else {   // a run recorded before v0.1.66 has no diff: its old and new text, as code
        rows.push(<Diff key="d" diff={{ lines: [...text(d.old).split("\n").map((l) => ["-", null, null, l]),
          ...text(d.new).split("\n").map((l) => ["+", null, null, l])], numbered: false,
          added: text(d.new).split("\n").length, removed: text(d.old).split("\n").length }} />);
      }
      break;
    case "command":
      if (d.outside && text(d.why)) rows.push(<div key="w" className="text-muted-foreground" data-testid="step-why">{text(d.why)}</div>);
      rows.push(<pre key="c" data-testid="step-command" className={`${mono} m-0 overflow-x-auto whitespace-pre-wrap break-words text-muted-foreground`}>$ {text(d.command)}</pre>);
      rows.push(<Lines key="h" head={d.head} />);    // a failed step's title already says its exit code
      if (leftRunning(d).length) {      // #1194: what it left running, and what the user can do (Arslan stops nothing)
        const left = leftRunning(d);
        rows.push(<div key="l" className="text-muted-foreground" data-testid="step-left-running">
          {t("process.leftRunningDetail", { list: left.map((p) => `${p.command} (pid ${p.pid})`).join(", "),
            name: programName(left[0].command), pid: left[0].pid })}</div>);
      } else if (d.left_check === "unreadable") {
        rows.push(<div key="l" className="text-muted-foreground" data-testid="step-left-unchecked">{t("process.leftUnchecked")}</div>);
      }
      break;
    case "code":
      rows.push(<Lines key="h" head={d.head} />);
      if (Array.isArray(d.files) && d.files.length) rows.push(<div key="f" className="text-muted-foreground">{t("process.made")}: {(d.files as string[]).join(", ")}</div>);
      break;
    case "release":
      if (d.version) rows.push(<div key="v" className="text-muted-foreground">{t("process.release", { version: d.version })}</div>);
      break;
    case "recall":
      rows.push(<div key="q" className="text-muted-foreground">{text(d.query)}{typeof d.count === "number" ? ` · ${t("process.results", { count: d.count })}` : ""}</div>);
      break;
    default: {
      const args = (d.args as [string, string][] | undefined) ?? [];
      if (args.length) rows.push(<div key="a" className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11.5px]">
        {args.map(([k, v]) => [<span key={`k${k}`} className="text-subtle-foreground">{k}</span>,
          <span key={`v${k}`} className="min-w-0 break-all text-foreground">{v}</span>])}</div>);
      rows.push(<Lines key="h" head={d.head} />);
    }
  }
  if (d.error) rows.push(<div key="err" className="text-danger">{t("process.error", { error: d.error })}</div>);
  // Claude Code hangs a step's result under it with "⎿".
  return (
    <div className="mt-0.5 ml-[18px] flex min-w-0 gap-1.5 text-[12.5px]" data-testid="step-detail" data-view={d.view}>
      <span className={`${mono} shrink-0 text-subtle-foreground`} aria-hidden>⎿</span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        {rows}
        {raw && <details className="text-[11px]" data-testid="step-raw">
          <summary className="cursor-pointer text-subtle-foreground">{t("process.raw")}</summary>
          <div className="mt-1 text-subtle-foreground">{t("process.rawArgs")}</div>
          <RawBlock text={raw.args} />
          <div className="mt-1 text-subtle-foreground">{t("process.rawResult")}</div>
          <RawBlock text={raw.result} />
        </details>}
      </div>
    </div>
  );
}

/** Claude Code's mark: a quiet dot when the step worked; a red ✕ when it didn't (never colour alone, #1093 review),
 * named for a screen reader; an open ring while it runs, as on the rail (the moving mark is the turn's own). */
export function Mark({ status, refused }: { status: ProcessEntry["status"] | "say"; refused?: string }) {
  const { t } = useTranslation();
  if (status === "running") {
    return <span className="mx-px h-2 w-2 shrink-0 rounded-full border-[1.5px] border-muted-foreground" data-mark="running"
      role="img" aria-label={t("process.working")} />;
  }
  if (status === "error") {
    return <span className="w-2.5 shrink-0 text-center text-[11px] font-semibold leading-none text-danger" data-mark="error"
      role="img" aria-label={t(refused ? neverRanWords(refused).tag : "process.stepFailed")}>✕</span>;
  }
  const tone = status === "say" ? "text-foreground" : "text-subtle-foreground";
  return <span className={`w-2.5 shrink-0 text-center text-[9px] leading-none ${tone}`} data-mark={status} aria-hidden>⏺</span>;
}

/** A wait shorter than this is the card's own round trip, not the user deciding: the line keeps one time. */
export const WAIT_SHOWN_MS = 1000;

/** The only time a step line carries: how long it waited for the user, where that wait was measured (a card was shown).
 *  Never a span minus a run, which would call setup time a wait (#1096 audit); the other steps show no time. */
function WaitedTime({ entry }: { entry: ProcessEntry }) {
  const { t } = useTranslation();
  if (entry.waitMs == null || entry.waitMs < WAIT_SHOWN_MS) return null;
  return <span className="shrink-0 font-mono text-[10.5px] text-subtle-foreground" data-testid="step-waited">
    {t("process.waitedFor", { time: fmtDuration(entry.waitMs) })}</span>;
}

/** A card answered at a step, as a small mark at the end of the step's line (the folded row moved here): what was chosen
 *  and its scope are in the words for a screen reader and on hover. Live window only: it reads the card's record. */
export function CardMark({ record }: { record: CardRecord }) {
  const { t } = useTranslation();
  const phone = record.by === "phone";
  const words = record.outcome === "approved"
    ? (phone ? t("kit.step.approvedByPhone") : record.scopeText ? t("kit.step.approvedWith", { scope: record.scopeText }) : t("kit.step.approved"))
    : record.outcome === "declined" ? (phone ? t("kit.step.declinedByPhone") : t("kit.step.declined"))
    : t("kit.step.expired");
  const Icon = phone ? Smartphone : record.outcome === "approved" ? Check : record.outcome === "declined" ? X : Clock;
  const tone = record.outcome === "approved" ? "text-muted-foreground" : "text-ask";
  return <span role="img" aria-label={words} title={words} data-testid="card-mark" data-outcome={record.outcome} data-call={record.callId}
    className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-foreground/[0.06] ${tone}`}>
    <Icon className="h-2.5 w-2.5" aria-hidden /></span>;
}

/** What Arslan said, whole, as its own line before the steps it introduces (never cut, never a step's weight). */
export function NoteLine({ text, testid = "process-note" }: { text: string; testid?: string }) {
  return (
    <div className="flex items-baseline gap-2" data-testid={testid}>
      <Mark status="say" />
      <p className="m-0 min-w-0 flex-1 whitespace-pre-wrap text-[13px] leading-relaxed text-foreground">{text}</p>
    </div>
  );
}

/** A folded run of reads and searches in words: "看了 3 项，搜了 1 次". */
export function groupWords(entries: ProcessEntry[], t: (k: string, o?: Record<string, unknown>) => string): string {
  const counts = new Map<string, number>();
  for (const e of entries) counts.set(familyOf(e.tool), (counts.get(familyOf(e.tool)) ?? 0) + 1);
  return [...counts].map(([family, count]) => t(`process.group_${family}`, { count })).join(t("process.group_join"));
}

/** A plan turn's step rows (StepItems, in and around the plan card) get the same step slot as the rail's rows (audit
 *  of #1338): the keys are counted over the whole turn, so a step keeps the key it has live and in the opened list. */
const PlanStepKeys = createContext<{ keys: Map<ProcessEntry, string>; where: "live" | "list" } | null>(null);
export function PlanStepSlots({ entries, runKey, where, children }: {
  entries: ProcessEntry[]; runKey: string; where: "live" | "list"; children: ReactNode;
}) {
  // The whole turn's list, never a plan item's slice: an `i:N` key counts the tool steps over the turn (lib/stepKinds).
  const keys = new Map<ProcessEntry, string>();
  rowKeys(entries, runKey).forEach((k, i) => { if (k) keys.set(entries[i], k); });
  return <PlanStepKeys.Provider value={{ keys, where }}>{children}</PlanStepKeys.Provider>;
}
/** A running plan turn's steps (the plan card shows its list only): the step running now, and any step a card waits at, so
 *  a waiting card keeps the host it has at its step (a step with no row has no host: its card would drop to the end block).
 *  Inside PlanStepSlots, which gives each entry its key. */
export function LiveSteps({ entries }: { entries: ProcessEntry[] }) {
  const plan = useContext(PlanStepKeys);
  const records = useCardRecords((s) => s.records);
  const waiting = new Set(Object.values(records).flatMap((r) => (r.stepKey && !r.outcome && !r.gone ? [r.stepKey] : [])));
  let current = -1;
  entries.forEach((e, i) => { if (e.kind === "tool" && e.status === "running") current = i; });
  const shown = entries.filter((e, i) => e.kind === "tool" && (i === current || waiting.has(plan?.keys.get(e) ?? "")));
  // Arslan's latest words, one short line (a new one replaces it); model text, so plain text only.
  const said = [...entries].reverse().find((e) => e.kind === "note" && e.text?.trim())?.text?.trim().replace(/\s+/g, " ");
  if (!shown.length && !said) return null;
  return <div className="flex flex-col gap-2" data-testid="live-steps">
    {said && <p className="m-0 truncate text-[13px] text-muted-foreground" data-testid="live-note" title={said}>
      {said.length > NOTE_CHARS ? `${said.slice(0, NOTE_CHARS)}…` : said}</p>}
    {shown.map((e) => <StepLine key={plan?.keys.get(e) ?? entries.indexOf(e)} entry={e} />)}</div>;
}
const NOTE_CHARS = 140;

/** The cards that ended at this step, for the marks on its line (CardMark), in the order
 *  they came: each keeps its own row. Only ones drawn here (one drawn in the end block keeps its row there, never two
 *  rows) and only ended ones (a card still waiting has no row). */
export function answeredAt(records: Record<string, CardRecord>, stepKey: string | undefined): CardRecord[] {
  if (!stepKey) return [];
  return Object.values(records).filter((r) => r.stepKey === stepKey && r.outcome && r.placedAt === "step")
    .sort((a, b) => a.seq - b.seq);
}

/** Proof a step never ran, never a card's outcome alone (a site's card can be declined at a command that then runs without
 *  the grant and fails): refused before it ran (RL1), or a command with no exit code (live: the frame's `exit_code`; recorded:
 *  its detail). Any other tool has no such proof, so it is never said not to have run. */
export function neverRan(entry: ProcessEntry): boolean {
  if (entry.refused) return true;
  if (entry.tool !== "run_command" && entry.tool !== "ssh_run") return false;
  const recorded = entry.detail as Record<string, unknown> | undefined;
  const code = recorded ? recorded.exit_code : entry.exitCode;
  return typeof code !== "number";
}

/** Every step row's answered cards (the rail's RailStep and a plan turn's StepLine): one helper for both. */
export function useAnsweredAt(stepKey: string | undefined): CardRecord[] {
  const records = useCardRecords((s) => s.records);
  return useMemo(() => answeredAt(records, stepKey), [records, stepKey]);
}

/** One step line; finished ones open to their detail. */
export function StepLine({ entry, open, onToggle }: { entry: ProcessEntry; open?: boolean; onToggle?: () => void }) {
  const { t } = useTranslation();
  const canOpen = !!entry.detail && !!onToggle;
  const plan = useContext(PlanStepKeys);
  const stepKey = plan?.keys.get(entry);
  // In a plan turn (audit of #1346): the card waiting at this step, drawn under it with the rail's ring as its mark,
  // and once it ended, U2's folded row for it (its words from the record), as the end block would have drawn it.
  const slot = useStepSlot({ stepKey: stepKey ?? "", tool: entry.tool, status: entry.status, where: plan?.where ?? "list" });
  const card = plan && stepKey ? slot : null;
  const answered = useAnsweredAt(plan ? stepKey : undefined);
  useMcpLabels(entry.tool);
  return (
    <div data-testid="process-step" data-tool={entry.tool} data-step-key={stepKey} data-state={card ? "card" : undefined}>
      <button type="button" disabled={!canOpen} onClick={onToggle} aria-expanded={canOpen ? !!open : undefined}
        className="flex w-full min-w-0 items-center gap-2 text-left text-[13px] disabled:cursor-default">
        {card ? <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-background ring-2 ring-ask" data-mark="card" role="img"
          aria-label={t("process.ra_waiting")} />
          : <Mark status={entry.status} refused={entry.refused} />}
        <span className="min-w-0 flex-1 truncate text-foreground" data-testid="step-title">{stepWords(entry, t, !!card)}</span>
        {entry.status !== "running" && <WaitedTime entry={entry} />}
        {answered.map((r) => <CardMark key={r.callId} record={r} />)}
      </button>
      {open && <StepDetailView detail={entry.detail} raw={entry.raw} />}
      {card}
    </div>
  );
}

function GroupLine({ item }: { item: Extract<ProcessItem, { kind: "group" }> }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [openStep, setOpenStep] = useState<number | null>(null);
  const failed = item.entries.some((e) => e.status === "error");
  return (
    <div data-testid="process-group" data-family={item.family}>
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
        className="flex w-full items-center gap-2 text-left text-[13px]">
        <Mark status={failed ? "error" : "ok"} />
        <span className="min-w-0 flex-1 truncate" data-testid="group-title">{groupWords(item.entries, t)}</span>
      </button>
      {open && <div className="ml-[18px] mt-1 flex flex-col gap-1">
        {item.entries.map((e, i) => <StepLine key={i} entry={e} open={openStep === i} onToggle={() => setOpenStep(openStep === i ? null : i)} />)}
      </div>}
    </div>
  );
}

/** Steps and narration in order, reads folded, each finished step opening to its detail (one open at a time). */
export function StepItems({ entries, openStep: shared, setOpenStep: setShared }: {
  entries: ProcessEntry[]; openStep?: number | null; setOpenStep?: (i: number | null) => void;
}) {
  const [own, setOwn] = useState<number | null>(null);
  const openStep = setShared ? shared ?? null : own;
  const setOpenStep = setShared ?? setOwn;
  return <>{group(entries).map((item, i) => item.kind === "note"
    ? <NoteLine key={i} text={item.text ?? ""} />
    : item.kind === "group" ? <GroupLine key={i} item={item} />
    : <StepLine key={i} entry={item} open={openStep === i} onToggle={() => setOpenStep(openStep === i ? null : i)} />)}</>;
}


/** The rail's dot for a step: grey done, an open grey ring while running, red failed, dark stopped by the sandbox, a ring in the ask
 * colour where a card is drawn at it (lane U2). Words always ride beside it (the row's tag), so colour is never alone. */
export function RailDot({ tone, small }: { tone: "ok" | "error" | "sandbox" | "card" | "running" | "say"; small?: boolean }) {
  const fill = { ok: "bg-subtle-foreground", error: "bg-danger", sandbox: "bg-foreground", card: "bg-background ring-2 ring-ask",
    running: "border-[1.5px] border-muted-foreground bg-background", say: "bg-subtle-foreground" }[tone];
  const size = small ? "h-[5px] w-[5px] -left-[22px] -mt-[2.5px]" : "h-[7px] w-[7px] -left-[23px] -mt-[3.5px]";
  return <span aria-hidden data-dot={tone}
    className={`absolute top-1/2 rounded-full shadow-[0_0_0_3px_var(--background)] ${size} ${fill}`} />;
}

/** What Arslan wrote between steps (#1323 folded notes): one grey line, whole, with a small grey dot on the rail. */
function RailNote({ text }: { text: string }) {
  return (
    <div className="relative py-[7px] text-[13px] leading-relaxed text-muted-foreground" data-testid="process-note">
      <RailDot tone="say" small />
      <p className="m-0 whitespace-pre-wrap">{text}</p>
    </div>
  );
}

const box = `${mono} mb-3 flex flex-col gap-0.5 text-[12px] leading-relaxed`;

/** A command step, opened: the command as it ran and its exit code (with the program's own words), then its output. */
function CommandBox({ detail }: { detail: StepDetail }) {
  const { t } = useTranslation();
  const d = detail as Record<string, unknown>;
  const said = typeof d.said === "string" ? d.said : "";
  const code = typeof d.exit_code === "number" ? t("process.ra_exit", { code: d.exit_code }) : "";
  const head = d.head as { lines?: string[]; more?: number } | undefined;
  return (
    <div className={box} data-testid="step-box">
      <span className="whitespace-pre-wrap break-words text-foreground" data-testid="step-command">{String(d.command ?? "")}</span>
      {(code || said) && <span className="text-muted-foreground" data-testid="step-exit">{[code, said].filter(Boolean).join(" · ")}</span>}
      {!!head?.lines?.length && <pre className="m-0 mt-1 overflow-x-auto whitespace-pre text-muted-foreground" data-testid="step-output">{head.lines.join("\n")}</pre>}
      {!!head?.more && <span className="text-subtle-foreground">{t("process.moreLines", { count: head.more })}</span>}
      {d.outside && typeof d.why === "string" && d.why ? <span className="font-sans text-muted-foreground" data-testid="step-why">{d.why}</span> : null}
      {leftRunning(d as StepDetail).length > 0 && <span className="font-sans text-muted-foreground" data-testid="step-left-running">
        {t("process.leftRunningDetail", { list: leftRunning(d as StepDetail).map((p) => `${p.command} (pid ${p.pid})`).join(", "),
          name: programName(leftRunning(d as StepDetail)[0].command), pid: leftRunning(d as StepDetail)[0].pid })}</span>}
      {d.left_check === "unreadable" && <span className="font-sans text-muted-foreground" data-testid="step-left-unchecked">{t("process.leftUnchecked")}</span>}
    </div>
  );
}

/** One step of the opened list (board New-7): its sentence, a word only where something happened, opening to its box. */
export function RailStep({ entry, stepKey, open, onToggle, where = "list" }: {
  entry: ProcessEntry; stepKey: string; open: boolean; onToggle: () => void; where?: "live" | "list";
}) {
  const { t } = useTranslation();
  const card = useStepSlot({ stepKey, tool: entry.tool, status: entry.status, where });
  const answered = useAnsweredAt(stepKey);
  useMcpLabels(entry.tool);
  const walled = sandboxStopped(entry);
  // A card answered here says how it ended on its own row (with its scope), so the tag doesn't repeat the yes; and when
  // a No or no answer kept the step from running (proof: neverRan), not the "didn't run" either. A step that ran and
  // failed always says it failed, whatever its last card said; its dot follows the step's own status.
  const refusedByCard = answered.some((r) => r.outcome !== "approved") && entry.status === "error" && neverRan(entry);
  const failed = entry.status === "error" && !walled && !refusedByCard;
  const confirmed = !answered.length && entry.status === "ok" && (entry.confirmed || entry.waitMs != null);
  const reason = failReason(entry, t);
  const canOpen = !!entry.detail;
  const tone = card ? "card" : walled ? "sandbox" : failed || refusedByCard ? "error" : entry.status === "running" ? "running" : "ok";
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <div data-testid="process-step" data-tool={entry.tool} data-step-key={stepKey} data-state={tone} data-row-open={open ? "" : undefined}>
      <button type="button" disabled={!canOpen} onClick={onToggle} aria-expanded={canOpen ? open : undefined}
        className="relative grid min-h-8 w-full grid-cols-[1fr_auto_12px] items-center gap-x-2.5 rounded-lg text-left text-[13px] hover:bg-foreground/[0.03] disabled:cursor-default disabled:hover:bg-transparent">
        <RailDot tone={tone} />
        <span className={`flex min-w-0 flex-col ${reason ? "py-1.5" : ""}`}>
          <span className="truncate text-foreground" data-testid="step-title">{stepWords(entry, t, !!card)}</span>
          {reason && <span className="truncate text-[12.5px] text-muted-foreground" data-testid="step-reason">{reason}</span>}
        </span>
        <span className="flex items-center gap-1.5 whitespace-nowrap text-[12.5px]" data-testid="step-tag">
          {entry.status !== "running" && <WaitedTime entry={entry} />}
          {answered.map((r) => <CardMark key={r.callId} record={r} />)}
          {walled ? <span className="text-foreground">{t("process.ra_tagSandbox")}</span>
            : failed ? <span className="text-danger">{t(entry.refused ? neverRanWords(entry.refused).tag : "process.ra_tagFailed")}</span>
            : confirmed ? <span className="text-subtle-foreground">{t("process.ra_tagConfirmed")}</span> : null}
        </span>
        {canOpen ? <Chevron className="h-3 w-3 text-subtle-foreground" aria-hidden /> : <span />}
      </button>
      {open && entry.detail && (entry.detail.view === "command" ? <CommandBox detail={entry.detail} />
        : <div className={`${box} font-sans`} data-testid="step-box"><StepDetailView detail={entry.detail} raw={entry.raw} /></div>)}
      {card}
    </div>
  );
}

/** The opened list as one line of steps (board New-7): every step in order on a vertical rail, Arslan's notes between
 * them, no per-step time (the times live in the full trace), one step open at a time. `boxed`: read in a box of about six
 * rows (StepBox), in a conversation; a page that shows one run gives the list its full height. */
export function Timeline({ entries, runKey, boxed = false, follow }: { entries: ProcessEntry[]; runKey: string; boxed?: boolean; follow?: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  const keys = rowKeys(entries, runKey);
  // A card still waiting at one of these steps is drawn under it: then the list has its full height, never a small box.
  const cardWaits = useCardRecords((s) => boxed && Object.values(s.records).some((r) => !r.outcome && !r.gone && !!r.stepKey && keys.includes(r.stepKey)));
  const list = (
    <div className="relative flex flex-col pl-7" data-testid="step-timeline">
      <span aria-hidden className="absolute bottom-4 left-2 top-4 w-px bg-border" />
      {entries.map((e, i) => e.kind === "note" ? <RailNote key={i} text={e.text ?? ""} />
        : <RailStep key={keys[i] ?? i} entry={e} stepKey={keys[i]!} open={open === i} onToggle={() => setOpen(open === i ? null : i)} />)}
    </div>
  );
  return boxed ? <StepBox whole={cardWaits} follow={follow} openRow={open} count={entries.length}>{list}</StepBox> : list;
}

/**
 * The opened list under a reply's footer row: narration and steps in order, reads and
 * searches folded together, each step opening to plain details. A recorded reply always
 * reads its run (the same list after a reload); the in-memory steps show meanwhile.
 */
export default function ProcessList({ runId, live, onReplay, boxed = false }: {
  runId?: number | null; live: ProcessEntry[]; onReplay?: (runId: number) => void; boxed?: boolean;
}) {
  const { t } = useTranslation();
  const [entries, setEntries] = useState<ProcessEntry[] | null>(runId ? null : live);
  const [ended, setEnded] = useState<RunProcessOut["ended"]>(undefined);
  useEffect(() => {
    if (!runId) { setEntries(live); return; }
    let alive = true;
    fetchProcess(runId).then((out) => { if (alive) { setEntries(toEntries(out)); setEnded(out.ended); } })
      .catch(() => { if (alive) setEntries(live); });
    return () => { alive = false; };
  }, [runId, live]);
  const shown = entries ?? live;
  const plan = planView(shown);
  // The rows' keys start with this reply's run; a reply with no run id (a temporary conversation) gets a key of its own, so a
  // card of the live turn is never drawn in an older reply's list.
  const own = useId();
  const runKey = runId != null ? runKeyOf(runId) : `reply${own}`;
  return (
    <div className={`mt-1.5 flex flex-col gap-2 py-1 ${boxed ? "" : "ml-5 max-w-2xl"}`} data-testid="process-list">
      {entries == null && !live.length && <span className="text-[11.5px] text-subtle-foreground">{t("process.loading")}</span>}
      {plan ? <PlanStepSlots entries={shown} runKey={runKey} where="list">
        <StepItems entries={plan.before} />
        <PlanCard view={plan} ended={ended} />
        <StepItems entries={plan.loose} />
      </PlanStepSlots> : <Timeline entries={shown} runKey={runKey} boxed={boxed} />}
      {runId && onReplay && <button type="button" onClick={() => onReplay(runId)} data-testid="process-replay"
        className={`${boxed ? "" : "ml-7"} inline-flex min-h-[30px] items-center self-start text-[12.5px] text-muted-foreground hover:text-foreground`}>{t("process.viewProcess")} ›</button>}
    </div>
  );
}
