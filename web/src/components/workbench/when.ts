import { formatUiTime, uiDate, uiLocale } from "../../lib/localeFormatting";

const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
const daysAgo = (d: Date, now: Date) => Math.round((midnight(now) - midnight(d)) / 86_400_000);
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The day something stands under in a list: Today, Yesterday, a weekday for the last week, then its month. "" with no time. */
export function dayLabel(at: string | null | undefined, language?: string, now = new Date()): string {
  const date = at ? uiDate(at) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  const locale = uiLocale(language), ago = daysAgo(date, now);
  if (ago === 0 || ago === 1) return upper(new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(-ago, "day"));
  if (ago > 1 && ago < 7) return upper(date.toLocaleDateString(locale, { weekday: "long" }));
  return upper(date.toLocaleDateString(locale, { month: "long", ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) }));
}

/** Under a file's name: the time today, "Yesterday", or the date. Where a heading already names the day (`dayed`), the time. */
export function shortWhen(at: string | null | undefined, language?: string, dayed = false, now = new Date()): string {
  const date = at ? uiDate(at) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  const ago = daysAgo(date, now);
  return ago === 0 || (dayed && ago > 0 && ago < 7) ? formatUiTime(date, language) : ago === 1 ? dayLabel(at, language, now)
    : date.toLocaleDateString(uiLocale(language), { month: "short", day: "numeric" });
}

/** A list in its order, cut where the day changes. */
export function byDay<T>(list: T[], at: (item: T) => string | null | undefined, language?: string): { day: string; items: T[] }[] {
  const days: { day: string; items: T[] }[] = [];
  for (const item of list) {
    const day = dayLabel(at(item), language), last = days[days.length - 1];
    if (last?.day === day) last.items.push(item); else days.push({ day, items: [item] });
  }
  return days;
}
