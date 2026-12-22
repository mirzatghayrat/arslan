import { useTranslation } from "react-i18next";
import { ChevronDown } from "lucide-react";
import type { ProcessSummary } from "../../api/client.types";
import { fmtSpan, kindsUsed, type ToolUse } from "../../lib/stepKinds";
import type { PlanProgress } from "../../lib/plan";

/**
 * The one line under a finished reply that says what the turn did: "5 steps · 41 s", quiet text and a chevron, no fill
 * and no icons (the owner's window mock, 2026-12-22, in place of board New-5's row of icons). Which kinds of things the
 * turn used, and which of them failed or was stopped, is in the button's name for a screen reader, and shown on hover.
 * A failed step is counted in neutral grey (#1361: a step that did not work is routine, not an alarm); the opened list
 * marks that step red. One the sandbox stopped is counted in words of its own.
 * Every word comes from the program's record (the run's steps), never from the model's text.
 */
export default function StepPill({ summary, tools, open, onToggle, plan }: {
  summary: ProcessSummary; tools: ToolUse[]; open: boolean; onToggle: () => void; plan?: PlanProgress | null;
}) {
  const { t } = useTranslation();
  const kinds = kindsUsed(tools);
  const sandboxed = summary.sandboxed ?? tools.filter((x) => x.sandbox).length;
  const failed = Math.max(0, summary.failed - sandboxed);
  const used = kinds.length ? t("process.ra_used", { list: kinds.map((k) => t(`process.ra_kind_${k.kind}`)
    + (k.failed ? ` · ${t("process.ra_tagFailed")}` : k.sandbox ? ` · ${t("process.ra_tagSandbox")}` : "")).join(t("process.group_join")) }) : undefined;
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} title={used} data-testid="reply-steps"
      className={`-ml-2 inline-flex min-h-7 min-w-0 items-center gap-1.5 rounded-lg px-2 text-[13px] hover:bg-foreground/5 hover:text-foreground ${open ? "bg-foreground/5 text-foreground" : "text-muted-foreground"}`}>
      <span className="truncate tabular-nums" data-testid="pill-text">
        {t("process.steps", { count: summary.steps })}
        {failed > 0 && <> · <span className="font-medium text-foreground/80" data-testid="pill-failed">{t("process.failed", { count: failed })}</span></>}
        {sandboxed > 0 && <> · <span className="font-medium text-foreground/80" data-testid="pill-sandboxed">{t("process.ra_sandboxed", { count: sandboxed })}</span></>}
        {summary.ms != null && ` · ${fmtSpan(summary.ms, t)}`}
        {plan && <> · <span className={plan.done < plan.total ? "font-medium text-foreground/80" : undefined} data-testid="pill-plan"
          data-complete={plan.done >= plan.total ? "" : undefined}>{t("process.planOf", { done: plan.done, total: plan.total })}</span></>}
      </span>
      {used && <span className="sr-only" data-testid="pill-used"> · {used}</span>}
      <ChevronDown className={`h-3 w-3 shrink-0 text-subtle-foreground transition-transform duration-150 motion-reduce:transition-none ${open ? "rotate-180" : ""}`} aria-hidden />
    </button>
  );
}
