import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronUp } from "lucide-react";
import type { ProcessSummary } from "../../api/client.types";
import { fmtSpan, kindsUsed, type ToolUse } from "../../lib/stepKinds";
import type { PlanProgress } from "../../lib/plan";
import StepIcon from "./StepIcon";

/** Icons shown before "+N" (board New-5 variant 4). */
export const PILL_ICONS = 3;

/**
 * The collapsed pill under a finished reply (board New-5, variant 4 "图标一排"): a row of overlapping round icons, one
 * per kind of thing the turn used, in order of first use (at most three, then "+N"); then "5 步 · 41 秒" and the
 * chevron. A failed step is counted in neutral grey ("1 步没成", #1361: a step that did not work is routine, not an alarm);
 * the opened list still marks that step red, and a turn that failed as a whole stays red. A kind the sandbox stopped has
 * an amber ring and glyph and the text says "1 步被沙盒拦下" in amber.
 * Every word comes from the program's record (the run's steps), never from the model's text.
 */
export default function StepPill({ summary, tools, open, onToggle, plan }: {
  summary: ProcessSummary; tools: ToolUse[]; open: boolean; onToggle: () => void; plan?: PlanProgress | null;
}) {
  const { t } = useTranslation();
  const kinds = kindsUsed(tools);
  const shown = kinds.slice(0, PILL_ICONS);
  const more = kinds.length - shown.length;
  const sandboxed = summary.sandboxed ?? tools.filter((x) => x.sandbox).length;
  const failed = Math.max(0, summary.failed - sandboxed);
  const ring = "shadow-[0_0_0_2px_var(--surface-raised)]";
  const Chevron = open ? ChevronUp : ChevronDown;
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} data-testid="reply-steps"
      className={`inline-flex min-h-11 shrink-0 items-center gap-2.5 whitespace-nowrap rounded-full bg-surface-raised pr-3.5 text-[13px] text-muted-foreground hover:text-foreground ${shown.length ? "pl-2" : "pl-3.5"}`}>
      {shown.length > 0 && (
        <span className="inline-flex" data-testid="pill-icons" role="img"
          // the ring is colour: the name says which kind failed or was stopped, in words
          aria-label={t("process.ra_used", { list: kinds.map((k) => t(`process.ra_kind_${k.kind}`)
            + (k.failed ? ` · ${t("process.ra_tagFailed")}` : k.sandbox ? ` · ${t("process.ra_tagSandbox")}` : "")).join(t("process.group_join")) })}>
          {shown.map((k, i) => {
            const tone = k.sandbox && !k.failed ? "text-warning" : "text-muted-foreground";
            const mark = k.sandbox && !k.failed ? "shadow-[0_0_0_2px_var(--surface-raised),inset_0_0_0_1.5px_var(--warning)]" : ring;
            return (
              <span key={k.kind} data-kind={k.kind} data-mark={k.failed ? "failed" : k.sandbox ? "sandbox" : "ok"}
                className={`inline-flex h-[26px] w-[26px] items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_8%,var(--surface-raised))] ${mark} ${tone} ${i ? "-ml-[7px]" : ""}`}>
                <StepIcon kind={k.kind} />
              </span>
            );
          })}
          {more > 0 && <span data-testid="pill-more" className={`-ml-[7px] inline-flex h-[26px] w-[26px] items-center justify-center rounded-full bg-[color-mix(in_srgb,var(--foreground)_8%,var(--surface-raised))] text-[11px] font-medium text-muted-foreground ${ring}`}>+{more}</span>}
        </span>
      )}
      {!shown.length && <span className={summary.failed ? "text-warning" : "text-success"} aria-hidden>{summary.failed ? "⚠" : "✓"}</span>}
      <span className="tabular-nums" data-testid="pill-text">
        {t("process.steps", { count: summary.steps })}
        {failed > 0 && <> · <span className="font-medium text-foreground/80" data-testid="pill-failed">{t("process.failed", { count: failed })}</span></>}
        {sandboxed > 0 && <> · <span className="text-warning" data-testid="pill-sandboxed">{t("process.ra_sandboxed", { count: sandboxed })}</span></>}
        {summary.ms != null && ` · ${fmtSpan(summary.ms, t)}`}
        {plan && <> · <span className={plan.done < plan.total ? "font-medium text-foreground/80" : undefined} data-testid="pill-plan"
          data-complete={plan.done >= plan.total ? "" : undefined}>{t("process.planOf", { done: plan.done, total: plan.total })}</span></>}
      </span>
      <Chevron className="h-3 w-3 text-subtle-foreground" aria-hidden />
    </button>
  );
}
