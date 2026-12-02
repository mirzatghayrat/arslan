import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CircleCheck, CircleDashed, LoaderCircle } from "lucide-react";
import { stepCount, type PlanRow, type PlanView } from "../../lib/plan";
import { StepItems } from "./ProcessList";

/**
 * v0.1.66 plan card: Arslan's checklist first, as Claude Code's task list draws it (a dashed circle for an item not
 * started, a spinner for the one in progress, a check when done), with each item's steps under it in the step list's
 * own lines. The item in progress is open; a finished one folds to "N steps" and opens on a click.
 */
function Icon({ status, live }: { status: PlanRow["status"]; live: boolean }) {
  if (status === "done") return <CircleCheck className="h-4 w-4 shrink-0 text-success" aria-hidden data-icon="done" />;
  if (status === "in_progress" && live) {
    return <LoaderCircle className="h-4 w-4 shrink-0 animate-spin text-foreground motion-reduce:animate-none" aria-hidden data-icon="in_progress" />;
  }
  if (status === "in_progress") return <CircleDashed className="h-4 w-4 shrink-0 text-foreground" aria-hidden data-icon="in_progress" />;
  return <CircleDashed className="h-4 w-4 shrink-0 text-subtle-foreground" aria-hidden data-icon="pending" />;
}

function Row({ row, live }: { row: PlanRow; live: boolean }) {
  const { t } = useTranslation();
  const active = row.status === "in_progress";
  const [open, setOpen] = useState(false);
  const shown = active || open;
  const steps = stepCount(row);
  const canOpen = !active && row.entries.length > 0;
  return (
    <li className="rounded-lg px-2.5 py-1.5" data-testid="plan-item" data-status={row.status}>
      <button type="button" disabled={!canOpen} onClick={() => setOpen((v) => !v)} aria-expanded={canOpen ? open : undefined}
        className="flex w-full min-w-0 items-center gap-2.5 text-left text-[13px] disabled:cursor-default">
        <Icon status={row.status} live={live} />
        <span className={`min-w-0 flex-1 ${active ? "font-medium text-foreground" : "text-muted-foreground"}`}>{row.text}</span>
        {row.status === "done" && steps > 0 && <span className="shrink-0 text-[11.5px] text-subtle-foreground" data-testid="plan-steps">
          {t("process.steps", { count: steps })}</span>}
      </button>
      {shown && row.entries.length > 0 && <div className="ml-[26px] mt-1.5 flex flex-col gap-2" data-testid="plan-item-steps">
        <StepItems entries={row.entries} /></div>}
    </li>
  );
}

export default function PlanCard({ view, live = false }: { view: PlanView; live?: boolean }) {
  return (
    <ul className="m-0 flex list-none flex-col rounded-xl border border-border bg-surface p-1" data-testid="plan-card">
      {view.items.map((row, i) => <Row key={`${i}-${row.text}`} row={row} live={live} />)}
    </ul>
  );
}
