/**
 * v0.1.66 plan card (the user chose it on 2026-12-02, "Yes, both", over the step list they approved): when Arslan
 * keeps a checklist (update_plan, 0.1.50 S2), the reply shows that list first, like Claude Code's task list, and
 * each step under the item that was in progress when it ran. Only a reply that made a plan gets a card; a reply with
 * no plan reads as the plain step list. Built from data already there: each update_plan step's whole list (live: its
 * tool_result frame's `plan`; recorded: its detail's `items`, from args_full).
 *
 * The cloud audit's points (user, 2026-12-02): a tick is the model's word, so a done item whose steps failed says
 * so; nothing ties a step to an item, so steps group by order and none is ever hidden; each list replaces the last,
 * so lists are compared: an item added mid-turn is tagged, one dropped before it was done stays, struck through.
 */
import type { ProcessEntry } from "./process";

export type PlanStatus = "pending" | "in_progress" | "done";
export interface PlanItem { text: string; status: PlanStatus }
export interface PlanRow extends PlanItem {
  entries: ProcessEntry[];
  /** Not in the first list: added while the turn ran. */
  added: boolean;
  /** In an earlier list and gone from a later one before it was done. */
  dropped: boolean;
}
export interface PlanView {
  /** What came before the first plan (narration, a first look). */
  before: ProcessEntry[];
  /** Every item any list had, in the order they appeared, each with the steps that ran while it was in progress. */
  items: PlanRow[];
  /** Steps that ran while no item was in progress (between items, or after the last one finished). */
  loose: ProcessEntry[];
}

const STATUSES = new Set<PlanStatus>(["pending", "in_progress", "done"]);

/** An item's identity across lists: its text without counts or progress. update_plan's own description tells the
 * model to keep counts in the text ("collect jobs 6/10"), so "6/10" becoming "7/10" is the same item, not a new one
 * (#1096 audit). Digits, "n/m", percentages and brackets around them are dropped; case and spacing too. */
export function itemKey(text: string): string {
  return text.toLowerCase().replace(/[(\uFF08[\u3010]?\s*\d+(?:[.,]\d+)?\s*(?:\/\s*\d+|%|\uFF05)?\s*[)\uFF09\]\u3011]?/g, " ")
    .replace(/\s+/g, " ").trim();
}
const MAX_ITEMS = 12;            // turn_plan.MAX_ITEMS: the frame never carries more

/** The list an update_plan step carries, or null for any other step (or a plan that was refused). */
export function planOf(entry: ProcessEntry): PlanItem[] | null {
  if (entry.kind !== "tool" || entry.tool !== "update_plan" || entry.status === "error") return null;
  const raw = entry.plan ?? (entry.detail as { items?: unknown } | undefined)?.items;
  if (!Array.isArray(raw)) return null;
  const items = raw.filter((i): i is PlanItem => !!i && typeof i.text === "string" && STATUSES.has(i.status))
    .slice(0, MAX_ITEMS);
  return items.length ? items : null;
}

/**
 * Which earlier row each item of a new list continues. Two items of one list are never the same item: an exact text
 * match comes first; the count-free key (itemKey) then matches only where it picks exactly one item on each side, so
 * "collect jobs 6/10" continues as "7/10" while "Fix test 1 / Fix test 2" stay two rows (#1096 audit).
 */
function matchRows(rows: PlanRow[], plan: PlanItem[]): Map<number, PlanRow> {
  const out = new Map<number, PlanRow>();
  const used = new Set<PlanRow>();
  plan.forEach((item, k) => {
    const row = rows.find((r) => !used.has(r) && r.text === item.text);
    if (row) { out.set(k, row); used.add(row); }
  });
  plan.forEach((item, k) => {
    if (out.has(k)) return;
    const key = itemKey(item.text);
    const sameNew = plan.filter((p, j) => !out.has(j) && itemKey(p.text) === key).length;
    const candidates = rows.filter((r) => !used.has(r) && itemKey(r.text) === key);
    if (sameNew === 1 && candidates.length === 1) { out.set(k, candidates[0]); used.add(candidates[0]); }
  });
  return out;
}

export function planView(entries: ProcessEntry[]): PlanView | null {
  const first = entries.findIndex((e) => planOf(e) !== null);
  if (first < 0) return null;
  const rows: PlanRow[] = [];
  const loose: ProcessEntry[] = [];
  let active: PlanRow | undefined;
  let seenFirst = false;
  for (const entry of entries.slice(first)) {
    const plan = planOf(entry);
    if (plan) {
      const match = matchRows(rows, plan);                 // plan index -> the row it continues
      const kept = new Set(match.values());
      for (const row of rows) if (!kept.has(row) && row.status !== "done") row.dropped = true;
      // A new item goes after the last item this list kept; with none kept before it, before the next one kept; with
      // none kept at all, at the end (after what was dropped).
      let after = -1;
      plan.forEach((item, k) => {
        const row = match.get(k);
        // the same item, shown with its newest text (its count moved)
        if (row) { Object.assign(row, { text: item.text, status: item.status, dropped: false }); after = rows.indexOf(row); return; }
        const next = plan.slice(k + 1).map((_, j) => match.get(k + 1 + j)).find((r) => r !== undefined);
        const where = after >= 0 ? after + 1 : next ? rows.indexOf(next) : rows.length;
        rows.splice(where, 0, { ...item, entries: [], added: seenFirst, dropped: false });
        after = where;
      });
      seenFirst = true;
      active = rows.find((r) => r.status === "in_progress" && !r.dropped);
      continue;
    }
    if (entry.kind === "tool" && entry.tool === "update_plan") continue;     // a refused plan: not a step to show
    if (active) active.entries.push(entry);
    else loose.push(entry);
  }
  return { before: entries.slice(0, first), items: rows, loose };
}

/** Tool steps under one item (narration is not a step): the "N 步" a finished item shows. */
export function stepCount(row: PlanRow): number {
  return row.entries.filter((e) => e.kind === "tool").length;
}

/** Steps under one item that failed: a done item with any says so beside its tick. */
export function failedCount(row: PlanRow): number {
  return row.entries.filter((e) => e.kind === "tool" && e.status === "error").length;
}

/** Files a turn changed (a write or an edit that worked), for the stopped-early line. */
export function changedFiles(entries: ProcessEntry[]): string[] {
  const out: string[] = [];
  for (const e of entries) {
    if (e.kind !== "tool" || e.status !== "ok" || (e.tool !== "write_file" && e.tool !== "edit_file")) continue;
    const shownPath = (e.detail as { path?: unknown } | undefined)?.path;
    let path = typeof shownPath === "string" ? shownPath : "";
    if (!path) { try { path = String(JSON.parse(e.argsSummary ?? "{}").path ?? ""); } catch { /* cut summary */ } }
    if (path && !out.includes(path)) out.push(path);
  }
  return out;
}

export interface PlanProgress { done: number; total: number }

/** How far the plan got, for the pill's "plan 4 of 8": items not dropped, and those done. Null when the turn had no plan. */
export function planProgress(view: PlanView | null): PlanProgress | null {
  if (!view) return null;
  const items = view.items.filter((r) => !r.dropped);
  return items.length ? { done: items.filter((r) => r.status === "done").length, total: items.length } : null;
}
