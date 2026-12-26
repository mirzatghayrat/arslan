import type { TFunction } from "i18next";
import type { ScheduleParts } from "../api/client.types";
import { uiDate, uiLocale } from "./localeFormatting";

const TIME = { hour: "2-digit", minute: "2-digit" } as const;

function onDate(value: string, language?: string): string {
  return uiDate(value).toLocaleString(uiLocale(language), { weekday: "long", year: "numeric", month: "long", day: "numeric", ...TIME });
}

/** How often, in the largest unit that says it whole: "every: 3600" and "every: 86400" differ 24 times in cost. */
export function intervalWords(seconds: number, t: TFunction): string {
  for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]] as const) {
    if (seconds % size === 0) return seconds === size ? t(`schedgrant.every_${unit}`) : t(`schedgrant.every_n_${unit}s`, { count: seconds / size });
  }
  return t("schedgrant.every_n_seconds", { count: seconds });
}

/** When a task runs, in the window's language and from the values that are stored, for the card that asks and for a list.
 *  (In English, for the model and the phone: schedule_tools.describe.) A cron line that isn't one time of day on some days of
 *  the week is left as it is, with its next time: in words it would invite a confident wrong reading. */
export function scheduleWords(s: ScheduleParts, t: TFunction, language?: string): string {
  if (s.schedule_kind === "once") return t("schedgrant.once_at", { when: onDate(s.run_at ?? "", language) });
  if (s.schedule_kind === "interval") return intervalWords(s.interval_s ?? 0, t);
  if (!s.cron_time || !s.cron_days) {
    return [s.cron ?? "", s.next_due_at ? t("schedgrant.next", { when: onDate(s.next_due_at, language) }) : ""].filter(Boolean).join(" · ");
  }
  const locale = uiLocale(language);
  const [hour, minute] = s.cron_time.split(":").map(Number);
  const time = new Date(2026, 0, 1, hour, minute).toLocaleTimeString(locale, TIME);
  if (s.cron_days.length === 7) return t("schedgrant.day_at", { time });
  // 4 January 2026 is a Sunday, cron's day 0.
  const names = s.cron_days.map((day) => new Date(2026, 0, 4 + day).toLocaleDateString(locale, { weekday: "long" }));
  return t("schedgrant.days_at", { days: new Intl.ListFormat(locale, { type: "conjunction" }).format(names), time });
}
