/** What the progress page's list and its one-task view share: the state's square, the reason in a few words, times and money. */
import type { CSSProperties } from "react";
import type { ProgressReason, ProgressRow, ProgressState } from "../../api/progress.types";
import { uiLocale } from "../../lib/localeFormatting";
import { fmtUsd } from "../../lib/usageFormat";

/** t() of the page's own texts (locales/progressPage.ts). */
export type Words = (key: string, values?: Record<string, unknown>) => string;

const GREY = "color-mix(in srgb, var(--color-muted-foreground) 58%, var(--color-background))";
const HATCH: CSSProperties = {
  background: `repeating-linear-gradient(135deg, ${GREY} 0 1.6px, transparent 1.6px 3.6px)`, boxShadow: `inset 0 0 0 1px ${GREY}`,
};
/** Colour is only for what stands out: blue waits for the user, red failed. The others differ in shape, so none is told by colour alone. */
const LOOK: Record<ProgressState, CSSProperties> = {
  done: { background: GREY },
  stopped: HATCH,
  failed: { background: "var(--color-danger)" },
  waiting: { background: "var(--color-info)" },
  running: { boxShadow: "inset 0 0 0 1.7px var(--color-foreground)" },
  ended: { background: "linear-gradient(var(--color-muted-foreground) 0 0) center / 50% 1.5px no-repeat", boxShadow: "inset 0 0 0 1px var(--color-border-strong)" },
};

/** One task's state as a small square. It says nothing to a screen reader: the words beside it do. */
export function StateMark({ state, size = 12 }: { state: ProgressState; size?: number }) {
  return <span aria-hidden="true" data-state={state} className="block shrink-0" style={{ width: size, height: size, borderRadius: size * 0.29, ...LOOK[state] }} />;
}

const LIMITS = ["wall_seconds", "tokens", "tool_calls", "model_requests", "artifact_bytes"];
const PROVIDER = ["rate", "payment", "auth", "key_limit", "region", "context", "transport"];

/** Why it stopped or failed, in a few words. A detail this page has no words for falls back to its kind; it is never shown as a code. */
export function reasonWords(row: Pick<ProgressRow, "state" | "reason">, w: Words): string | null {
  if (row.state === "ended") return w("endedWhy");
  const reason: ProgressReason | null = row.reason;
  if (!reason) return null;
  if (reason.code === "limit") return w(reason.detail && LIMITS.includes(reason.detail) ? `limit_${reason.detail}` : "limit");
  if (reason.code === "provider") return w(reason.detail && PROVIDER.includes(reason.detail) ? `provider_${reason.detail}` : "provider");
  return w(`why_${reason.code}`);
}

/** "41 sec", "11 min", "1 hr 3 min", in the user's language. */
export function span(ms: number, language?: string): string {
  const unit = (n: number, name: string) =>
    // Chinese comes back as "6分钟"; the app's own texts put a space between a number and its unit.
    new Intl.NumberFormat(uiLocale(language), { style: "unit", unit: name, unitDisplay: "short" }).format(n).replace(/(\d)(?=\p{Script=Han})/u, uiLocale(language) === "zh" ? "$1 " : "$1");
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 60) return unit(seconds, "second");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return unit(minutes, "minute");
  const rest = minutes % 60;
  return rest ? `${unit(Math.floor(minutes / 60), "hour")} ${unit(rest, "minute")}` : unit(minutes / 60, "hour");
}

/** A task's cost: nothing while it runs, "price unknown" when a part of it is, never $0 for either. */
export function costWords(row: Pick<ProgressRow, "cost" | "usd">, w: Words): string {
  return row.cost === "running" ? "" : row.usd === null ? w("priceUnknown") : fmtUsd(row.usd);
}

/** A local date ("2026-12-22") as that day here. `new Date("2026-12-22")` would be midnight UTC, the day before in the Americas. */
export function localDay(day: string): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export const dayKey = (date: Date): string =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
