import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CircleCheck, CircleDashed } from "lucide-react";
import type { RunProcessOut } from "../../api/client.types";
import { changedFiles, failedCount, stepCount, type PlanRow, type PlanView } from "../../lib/plan";
import DotMark from "../kit/DotMark";
import type { MarkName } from "../kit/dotShapes";
import { StepItems } from "./ProcessList";

type Ended = RunProcessOut["ended"];

/**
 * v0.1.66 plan card: Arslan's checklist first, as Claude Code's task list draws it (a dashed circle for an item not
 * started, the moving dots for the one in progress, a check when done), with each item's steps under it in the step list's
 * own lines. The item in progress is open; a finished one folds to "N steps" and opens on a click.
 * While the turn runs (`live`) the card is the list only: no steps under an item (the one step running, and a step a card
 * waits at, are drawn under the card by LiveSteps), and no "N steps". Once it ended, the pill folds it; opened, items open to their steps.
 * The cloud audit's points (user, 2026-12-02): a done item whose steps failed says so beside its tick; an item added
 * mid-turn is tagged and a dropped one stays, struck through; a turn that stopped early (the user stopped it, an
 * error, the spend limit) shows its unfinished items as not done, never spinning, and one line on what changed.
 */
function Icon({ row, live, stopped, mark }: { row: PlanRow; live: boolean; stopped: boolean; mark: MarkName }) {
  if (row.status === "done") return <CircleCheck className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden data-icon="done" />;
  if (row.status === "in_progress" && live && !stopped && !row.dropped) {
    return <span className={`shrink-0 ${mark === "wait" ? "text-ask" : "text-foreground"}`} data-icon="in_progress">
      <DotMark mark={mark} size={16} testId="plan-dots" /></span>;
  }
  const strong = row.status === "in_progress" && !stopped && !row.dropped;
  return <CircleDashed className={`h-4 w-4 shrink-0 ${strong ? "text-foreground" : "text-subtle-foreground"}`} aria-hidden
    data-icon={strong ? "in_progress" : "pending"} />;
}

function Tag({ children, tone = "muted", testid }: { children: React.ReactNode; tone?: "muted" | "danger"; testid: string }) {
  return <span data-testid={testid} className={`shrink-0 rounded px-1.5 py-px text-[11px] ${tone === "danger"
    ? "bg-danger/10 text-danger" : "bg-foreground/[0.06] text-muted-foreground"}`}>{children}</span>;
}

function Row({ row, live, stopped, mark }: { row: PlanRow; live: boolean; stopped: boolean; mark: MarkName }) {
  const { t } = useTranslation();
  const active = row.status === "in_progress" && !stopped && !row.dropped;
  const [open, setOpen] = useState(false);
  const shown = !live && (active || open);
  const steps = stepCount(row);
  const failed = failedCount(row);
  const unfinished = stopped && row.status !== "done" && !row.dropped;
  const canOpen = !live && !active && row.entries.length > 0;
  return (
    <li className="rounded-lg px-2.5 py-1.5" data-testid="plan-item" data-status={row.status}
      data-dropped={row.dropped || undefined} data-added={row.added || undefined}>
      <button type="button" disabled={!canOpen} onClick={() => setOpen((v) => !v)} aria-expanded={canOpen ? open : undefined}
        className="flex w-full min-w-0 items-center gap-2.5 text-left text-[13px] disabled:cursor-default">
        <Icon row={row} live={live} stopped={stopped} mark={mark} />
        <span className={`min-w-0 flex-1 ${row.dropped ? "text-subtle-foreground line-through" : active ? "font-medium text-foreground" : "text-muted-foreground"}`}>
          {row.text}</span>
        {row.added && <Tag testid="plan-added">{t("process.planAdded")}</Tag>}
        {row.dropped && <Tag testid="plan-dropped">{t("process.planDropped")}</Tag>}
        {unfinished && <Tag testid="plan-unfinished">{t("process.planUnfinished")}</Tag>}
        {failed > 0 && <Tag tone="danger" testid="plan-failed">{t("process.failedSteps", { count: failed })}</Tag>}
        {!live && row.status === "done" && steps > 0 && <span className="shrink-0 text-[11.5px] text-subtle-foreground" data-testid="plan-steps">
          {t("process.steps", { count: steps })}</span>}
      </button>
      {shown && row.entries.length > 0 && <div className="ml-[26px] mt-1.5 flex flex-col gap-2" data-testid="plan-item-steps">
        <StepItems entries={row.entries} /></div>}
    </li>
  );
}

/** `mark`: what the item in progress shows while the turn runs, the tool in use now or the still one when a card waits. */
export default function PlanCard({ view, live = false, ended, mark = "think" }: { view: PlanView; live?: boolean; ended?: Ended; mark?: MarkName }) {
  const { t } = useTranslation();
  const stopped = ended === "stopped" || ended === "failed";
  const left = view.items.filter((r) => r.status !== "done" && !r.dropped).length;
  const files = stopped ? changedFiles([...view.before, ...view.items.flatMap((r) => r.entries), ...view.loose]) : [];
  return (
    <div className="flex flex-col gap-1.5">
      <ul className="m-0 flex list-none flex-col rounded-xl border border-border bg-surface p-1" data-testid="plan-card">
        {view.items.map((row, i) => <Row key={`${i}-${row.text}`} row={row} live={live} stopped={stopped} mark={mark} />)}
      </ul>
      {stopped && left > 0 && <p className="m-0 text-[12.5px] text-muted-foreground" data-testid="plan-stopped">
        {files.length ? t("process.stoppedChanged", { files: files.join(t("process.group_join")), count: left })
          : t("process.stoppedNoChange", { count: left })}</p>}
    </div>
  );
}
