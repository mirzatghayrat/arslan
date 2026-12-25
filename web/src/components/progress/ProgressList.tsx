/**
 * The progress page's list (docs/specs/2026-12-22-progress-page.md, 2.1): what waits for the user, the last 7 or 30 days as one square
 * per task, and the tasks by day. It draws what `useProgressList` answers and never answers a card itself.
 */
import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { ProgressDay, ProgressDays, ProgressList as Listing, ProgressMoney, ProgressRow, ProgressState, ProgressWaiting } from "../../api/progress.types";
import type { ProgressListView } from "../../hooks/useProgress";
import { uiDate, uiLocale } from "../../lib/localeFormatting";
import { fmtTok, fmtUsd } from "../../lib/usageFormat";
import { Again, Blank, costWords, dayKey, localDay, Quiet, reasonOwnWords, reasonWords, span, StateMark, Waits, type Words } from "./parts";

const STATES: ProgressState[] = ["done", "running", "waiting", "stopped", "failed", "ended"];
/** The most squares one day's column draws; the rest is a number on top. */
const TALLEST: Record<ProgressDays, number> = { 7: 12, 30: 14 };

/** Which tasks the list shows. The chart and the totals stay everything. */
export type Only = "all" | "failed" | "scheduled";
const IS: Record<Only, (row: ProgressRow) => boolean> = { all: () => true, failed: (row) => row.state === "failed", scheduled: (row) => row.origin === "scheduled" };

/** What one model took in these days, the dearest first; together they are the page's whole cost. `estimated`: some of its tokens are.
 *  `unknown`: that many of its calls have no known price. */
export interface ModelTotal { provider: string; model: string; tokens: number; estimated: boolean; usd: number; unknown: number }
/** This many models stand in the line; the rest open from its end, unless it is only one. */
const MODELS = 3;

interface Props {
  only: Only;
  onOnly: (only: Only) => void;
  days: ProgressDays;
  onDays: (days: ProgressDays) => void;
  view: ProgressListView;
  onOpenRun: (runId: number) => void;
  onOpenConversation: (conversationId: string) => void;
  /** What else waits for the user, above the list (AlsoWaiting). */
  also?: ReactNode;
}

export default function ProgressList({ days, onDays, only, onOnly, view, onOpenRun, onOpenConversation, also }: Props) {
  const { t } = useTranslation();
  const w: Words = (key, values) => t(`progressPage.${key}`, values ?? {});
  const { list } = view;
  return (
    <div data-testid="progress-list" className="@container mx-auto w-full max-w-[720px] px-7 pb-10 pt-5 text-[13px] leading-5 tabular-nums text-foreground">
      <header className="flex min-h-8 items-center gap-2">
        <h1 className="flex-1 text-[20px] font-semibold leading-7">{t("nav.progress")}</h1>
        <div role="group" aria-label={w("range")} className="inline-flex rounded-[9px] bg-fill p-0.5">
          {([7, 30] as const).map((n) => (
            <button key={n} type="button" aria-pressed={days === n} onClick={() => onDays(n)}
              className={`h-7 rounded-[7px] px-3 ${days === n ? "bg-background text-foreground shadow-[0_0_0_1px_var(--color-border)]" : "text-muted-foreground hover:text-foreground"}`}>
              {w("days", { n })}
            </button>
          ))}
        </div>
      </header>
      {view.stale && <p role="status" className="mt-3 text-[12.5px] text-muted-foreground">{w("stale")} <Again onClick={view.reload}>{w("retry")}</Again></p>}
      {also}
      {view.status === "error" ? (
        <Blank title={w("errorTitle")} body={w("errorBody")}><Quiet onClick={view.reload}>{w("retry")}</Quiet></Blank>
      ) : !list ? <p role="status" className="py-20 text-center text-muted-foreground">{w("loading")}</p>
        : view.empty ? <Blank title={w("emptyTitle", { n: days })} body={w("emptyBody")} />
        : <Filled key={days} list={list} w={w} only={only} onOnly={onOnly} onOpenRun={onOpenRun} onOpenConversation={onOpenConversation} />}
    </div>
  );
}

function Filled({ list, w, only: asked, onOnly, onOpenRun, onOpenConversation }: { list: Listing; w: Words } & Pick<Props, "only" | "onOnly" | "onOpenRun" | "onOpenConversation">) {
  const { i18n } = useTranslation();
  const locale = uiLocale(i18n.language);
  const { totals } = list;
  const yesterday = localDay(list.today);
  yesterday.setDate(yesterday.getDate() - 1);
  // A kind these days have none of is not offered, and one that was chosen before is then all of them.
  const kinds = (["failed", "scheduled"] as const).filter((kind) => list.rows.some(IS[kind]));
  const only = asked !== "all" && kinds.includes(asked) ? asked : "all";
  const rows = (day: string) => list.rows.filter((row) => row.day === day);
  const recent = [["today", rows(list.today)], ["yesterday", rows(dayKey(yesterday))]] as const;
  const older = list.rows.filter((row) => row.day < dayKey(yesterday));
  const bad = ([["stopped", totals.stopped], ["failed", totals.failed], ["ended", totals.ended]] as const).filter(([, count]) => count > 0);
  const row = (item: ProgressRow) => <TaskRow key={item.run_id} row={item} w={w} onOpen={onOpenRun} />;
  return (
    <>
      {list.waiting.map((ask) => <WaitingRow key={ask.call_id} ask={ask} w={w} onOpen={onOpenConversation} />)}
      <div className="mb-2 mt-7 flex flex-col-reverse gap-5 @min-[560px]:flex-row @min-[560px]:items-end @min-[560px]:gap-8">
        <Chart list={list} locale={locale} w={w} onOpenRun={onOpenRun} />
        <div data-testid="progress-totals" className="shrink-0 text-[12.5px] text-muted-foreground @min-[560px]:w-[190px]">
          <p className="text-[13px] text-foreground"><b className="mr-1.5 text-[28px] font-semibold leading-8">{totals.tasks}</b>{w("tasksWord", { count: totals.tasks })}</p>
          {bad.map(([state, count]) => <p key={state} className="mt-[3px]">{w(`total_${state}`, { count })}</p>)}
          <p className="mt-[3px]">{totals.cost_unknown > 0
            ? w("costAtLeast", { usd: fmtUsd(totals.usd + totals.usd_partial), count: totals.cost_unknown })
            : w("cost", { usd: fmtUsd(totals.usd) })}</p>
        </div>
      </div>
      <ul className="mt-3.5 flex flex-wrap gap-x-[18px] gap-y-1.5 text-[12px] text-muted-foreground">
        {STATES.filter((state) => totals[state] > 0).map((state) => (
          <li key={state} className="flex items-center gap-[7px]"><StateMark state={state} size={10} />{w(`state_${state}`)}</li>))}
      </ul>
      <Models models={(list as { by_model?: ModelTotal[] }).by_model ?? []} w={w} />
      <div className="mt-3 space-y-0.5 text-[12.5px] text-muted-foreground">
        {totals.not_in_tasks.calls > 0 && <p>{w("notInTasks", { count: totals.not_in_tasks.calls, usd: money(totals.not_in_tasks, w) })}</p>}
        {list.left_out.side_chats.runs > 0 && <p>{w("sideChats", { count: list.left_out.side_chats.runs, usd: money(list.left_out.side_chats, w) })}</p>}
      </div>
      {kinds.length > 0 && <div role="group" aria-label={w("onlyLabel")} data-testid="progress-only" className="-ml-2.5 mt-7 flex gap-1">
        {(["all", ...kinds] as const).map((kind) => (
          <button key={kind} type="button" aria-pressed={only === kind} onClick={() => onOnly(kind)}
            className={`h-7 rounded-[8px] px-2.5 text-[12.5px] ${only === kind ? "bg-fill text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
            {kind === "all" ? w("only_all") : kind === "failed" ? w("state_failed") : w("tagScheduled")}
            {kind !== "all" && <span className="ml-1.5 text-muted-foreground">{list.rows.filter(IS[kind]).length}</span>}
          </button>))}
      </div>}
      {only !== "all" ? <Chosen rows={list.rows.filter(IS[only])} today={list.today} yesterday={dayKey(yesterday)} locale={locale} w={w} row={row} /> : <>
      {recent.map(([name, items]) => items.length > 0 && <section key={name}><DayHead>{w(name)}</DayHead>{items.map(row)}</section>)}
      {older.length > 0 && (list.days === 7
        ? <div className="mt-6"><Fold title={w("earlierCount", { count: older.length })}>{older.map(row)}</Fold></div>
        : <section><DayHead>{w("earlier")}</DayHead>{weeks(older, list, locale).map((week) => (
          <Fold key={week.key} title={week.title} note={[["stopped", week.stopped], ["failed", week.failed]].filter(([, n]) => n).map(([s, n]) => w(`total_${s}`, { count: n })).join(w("comma"))}
            count={w("weekTasks", { count: week.rows.length })} cost={week.unknown ? w("atLeast", { usd: fmtUsd(week.usd) }) : fmtUsd(week.usd)}>
            {week.rows.map(row)}
          </Fold>))}</section>)}
      </>}
      {list.rows_total > list.rows.length && <p className="mt-4 text-[12.5px] text-muted-foreground">{w("cut", { n: list.rows.length, total: list.rows_total })}</p>}
    </>
  );
}

/** One line: each model with its tokens and its cost, the chosen days' whole. */
function Models({ models, w }: { models: ModelTotal[]; w: Words }) {
  const [all, setAll] = useState(false);
  if (models.length === 0) return null;
  const more = all || models.length <= MODELS + 1 ? 0 : models.length - MODELS;
  const twice = (one: ModelTotal) => models.filter((x) => x.model === one.model).length > 1;
  return (
    <ul aria-label={w("byModel")} data-testid="progress-models" className="mt-3 flex flex-wrap gap-x-[18px] gap-y-1 text-[12.5px] text-muted-foreground">
      {(more > 0 ? models.slice(0, MODELS) : models).map((one) => {
        const tokens = w("tokensN", { n: fmtTok(one.tokens) });
        return <li key={`${one.provider}/${one.model}`} title={one.provider} className="flex min-w-0 flex-wrap gap-x-1.5">
          <span className="min-w-0 text-foreground [overflow-wrap:anywhere]">{one.model || one.provider}{one.model && twice(one) && <span className="text-muted-foreground">{` (${one.provider})`}</span>}</span>
          <span>{one.estimated ? w("about", { text: tokens }) : tokens}</span>
          <span>{one.unknown > 0 && one.usd === 0 ? w("priceUnknown") : money(one, w)}</span>
        </li>;
      })}
      {more > 0 && <li><button type="button" onClick={() => setAll(true)} className="hover:text-foreground">{w("modelsMore", { count: more })}</button></li>}
    </ul>
  );
}

/** The chosen kind, by day and nothing folded: there are few, and they are what he asked for. */
function Chosen({ rows, today, yesterday, locale, w, row }: { rows: ProgressRow[]; today: string; yesterday: string; locale: string; w: Words; row: (item: ProgressRow) => ReactNode }) {
  const days = [...new Set(rows.map((item) => item.day))].sort().reverse();
  const name = (day: string) => (day === today ? w("today") : day === yesterday ? w("yesterday")
    : localDay(day).toLocaleDateString(locale, { weekday: "short", month: "short", day: "numeric" }));
  return days.map((day) => <section key={day}><DayHead>{name(day)}</DayHead>{rows.filter((item) => item.day === day).map(row)}</section>);
}

const money = (sum: Pick<ProgressMoney, "usd" | "unknown">, w: Words) => (sum.unknown > 0 ? w("atLeast", { usd: fmtUsd(sum.usd) }) : fmtUsd(sum.usd));

/** A run that waits on a card. The button goes to the conversation; the card is answered there. */
function WaitingRow({ ask, w, onOpen }: { ask: ProgressWaiting; w: Words; onOpen: (conversationId: string) => void }) {
  const { i18n } = useTranslation();
  const since = ask.since ? w("waitingFor", { time: span(Date.now() - uiDate(ask.since).getTime(), i18n.language) }) : "";
  const { conversation_id } = ask;
  return <Waits testId="progress-waiting" title={ask.title ?? w("titleHidden")} open={conversation_id ? () => onOpen(conversation_id) : undefined} button={w("goToQuestion")}
    body={[ask.ask ?? w("askHidden"), ask.more > 0 ? w("askMore", { count: ask.more }) : "", since].filter(Boolean).join(w("comma"))} />;
}

/** One column a day, one square a task. The squares are for the pointer; the rows below open the same tasks from the keyboard, and each
 *  column says its day and its counts in words. */
function Chart({ list, locale, w, onOpenRun }: { list: Listing; locale: string; w: Words; onOpenRun: (runId: number) => void }) {
  const wide = list.days === 30;
  const named = (day: string) => localDay(day).toLocaleDateString(locale, { weekday: "long", month: "long", day: "numeric" });
  const label = (day: string) => {
    if (day === list.today) return w("today");
    const date = localDay(day);
    if (!wide) return date.toLocaleDateString(locale, { weekday: "short" });
    // Mondays only, and none so near today that the two would touch.
    return date.getDay() === 1 && localDay(list.today).getTime() - date.getTime() > 2.5 * 86_400_000
      ? date.toLocaleDateString(locale, { month: "numeric", day: "numeric" }) : "";
  };
  return (
    <ol data-testid="progress-chart" className={`flex min-h-24 min-w-0 flex-1 items-end ${wide ? "gap-0.5" : "gap-1"}`}>
      {list.by_day.map((day) => {
        const squares = squaresOf(day, list);
        const drawn = squares.slice(0, TALLEST[list.days]);
        const size = wide ? 9 : 12;
        return (
          <li key={day.day} className={`flex min-w-0 flex-1 flex-col-reverse items-center ${wide ? "gap-[3px]" : "gap-1"}`}>
            <span aria-hidden="true" className={`mt-[5px] flex h-[17px] justify-center whitespace-nowrap text-[11.5px] ${wide ? "w-0" : ""} ${day.day === list.today ? "font-medium text-foreground" : "text-muted-foreground"}`}>{label(day.day)}</span>
            <span className="sr-only">{[named(day.day), w("weekTasks", { count: day.tasks }), ...(["stopped", "failed", "waiting"] as const).filter((s) => day[s] > 0).map((s) => w(`total_${s}`, { count: day[s] }))].join(w("comma"))}</span>
            {drawn.length === 0 && <span aria-hidden="true" className="h-0.5 w-3 max-w-full rounded-full bg-border" />}
            {drawn.map(({ state, row }, i) => row
              ? <button key={row.run_id} type="button" tabIndex={-1} aria-hidden="true" title={row.title ?? w("titleHidden")} onClick={() => onOpenRun(row.run_id)} className="hover:opacity-70"><StateMark state={state} size={size} /></button>
              : <StateMark key={i} state={state} size={size} />)}
            {squares.length > drawn.length && <span aria-hidden="true" className="whitespace-nowrap text-[10.5px] text-muted-foreground">+{squares.length - drawn.length}</span>}
          </li>
        );
      })}
    </ol>
  );
}

/** A day's tasks, the first at the bottom. What the day counts and the list doesn't carry (it can be cut) is drawn without a task to open. */
function squaresOf(day: ProgressDay, list: Listing): { state: ProgressState; row?: ProgressRow }[] {
  const rows = list.rows.filter((row) => row.day === day.day).reverse();
  const listed = rows.map((row) => ({ state: row.state, row }));
  const rest = STATES.flatMap((state) =>
    Array.from({ length: Math.max(0, day[state] - rows.filter((row) => row.state === state).length) }, () => ({ state })));
  return [...listed, ...rest];
}

const ROW = "-mx-2.5 flex min-h-[42px] w-[calc(100%+20px)] items-center gap-3 rounded-[10px] px-2.5 py-[5px] text-left hover:bg-fill/60";

function TaskRow({ row, w, onOpen }: { row: ProgressRow; w: Words; onOpen: (runId: number) => void }) {
  const { i18n } = useTranslation();
  const note = [row.title === null ? w("titleHiddenWhy") : "", reasonWords(row, w) ?? "", row.reason?.code === "blocked" ? reasonOwnWords(row.reason) ?? "" : ""].filter(Boolean).join(w("comma"));
  const tag = row.origin === "scheduled" ? w("tagScheduled") : row.origin === "summary" ? w("tagSummary") : "";
  const time = row.state === "running" ? w("soFar", { time: span(Date.now() - uiDate(row.started_at).getTime(), i18n.language) })
    : row.duration_ms === null ? "" : span(row.duration_ms, i18n.language);
  return (
    <button type="button" data-testid={`progress-row-${row.run_id}`} onClick={() => onOpen(row.run_id)} className={ROW}>
      <span className={row.state === "running" ? "motion-safe:animate-pulse" : ""}><StateMark state={row.state} /></span>
      <span className="sr-only">{w(`state_${row.state}`)}{w("comma")}</span>
      <span className="min-w-0 flex-1">
        <span className={`block truncate ${row.title === null ? "text-muted-foreground" : ""}`}>{row.title ?? w("titleHidden")}</span>
        {note && <span className="line-clamp-2 text-[12px] leading-[17px] text-muted-foreground">{note}</span>}
      </span>
      {tag && <span className="shrink-0 rounded-[5px] bg-fill px-1.5 py-px text-[11.5px] text-muted-foreground">{tag}</span>}
      <Figures time={time} cost={costWords(row, w)} />
    </button>
  );
}

function Figures({ time, cost }: { time: string; cost: string }) {
  return <><span className="shrink-0 whitespace-nowrap text-right text-[12.5px] text-muted-foreground">{time}</span>
    <span className="min-w-12 shrink-0 whitespace-nowrap text-right text-[12.5px] text-muted-foreground @min-[560px]:w-[92px]">{cost}</span></>;
}

/** Older tasks behind one line; they open in place. */
function Fold({ title, note, count, cost, children }: { title: string; note?: string; count?: string; cost?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={ROW}>
        <Icon aria-hidden="true" size={12} className="shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1"><span className="block">{title}</span>{note && <span className="block text-[12px] leading-[17px] text-muted-foreground">{note}</span>}</span>
        {count && <Figures time={count} cost={cost ?? ""} />}
      </button>
      {open && children}
    </>
  );
}

/** Monday to Sunday, the newest first. A week is named by its days inside the range, so its counts are all of what it names. */
function weeks(rows: ProgressRow[], list: Listing, locale: string) {
  const groups = new Map<string, ProgressRow[]>();
  for (const row of rows) {
    const monday = localDay(row.day);
    monday.setDate(monday.getDate() - (monday.getDay() + 6) % 7);
    groups.set(dayKey(monday), [...(groups.get(dayKey(monday)) ?? []), row]);
  }
  const before = localDay(list.today);
  before.setDate(before.getDate() - 2);
  return [...groups].sort(([a], [b]) => (a < b ? 1 : -1)).map(([key, items]) => {
    const from = localDay(key < list.from ? list.from : key);
    const sunday = localDay(key);
    sunday.setDate(sunday.getDate() + 6);
    const to = sunday < before ? sunday : before;
    return {
      key, rows: items, title: new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).formatRange(from, to),
      stopped: items.filter((row) => row.state === "stopped").length, failed: items.filter((row) => row.state === "failed").length,
      usd: items.reduce((sum, row) => sum + (row.usd ?? row.usd_known), 0), unknown: items.some((row) => row.cost !== "known"),
    };
  });
}

function DayHead({ children }: { children: ReactNode }) {
  return <h2 className="mb-1 mt-7 text-[12px] font-medium text-muted-foreground">{children}</h2>;
}
