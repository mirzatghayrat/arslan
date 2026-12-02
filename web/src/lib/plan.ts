/**
 * v0.1.66 plan card (the user chose it on 2026-12-02, "Yes, both", over the step list they approved): when Arslan
 * keeps a checklist (update_plan, 0.1.50 S2), the reply shows that list first, like Claude Code's task list, and
 * each step under the item that was in progress when it ran. Only a reply that made a plan gets a card; a reply with
 * no update_plan reads as the plain step list. Built from data already there: each update_plan step's whole list
 * (live: its tool_result frame's `plan`; recorded: its detail's `items`).
 */
import type { ProcessEntry } from "./process";

export type PlanStatus = "pending" | "in_progress" | "done";
export interface PlanItem { text: string; status: PlanStatus }
export interface PlanRow extends PlanItem { entries: ProcessEntry[] }
export interface PlanView {
  /** What came before the first plan (narration, a first look). */
  before: ProcessEntry[];
  /** The latest plan's items, each with the steps (and narration) that ran while it was the one in progress. */
  items: PlanRow[];
  /** Steps that ran while no item was in progress (between items, or after the last one finished). */
  loose: ProcessEntry[];
}

const STATUSES = new Set<PlanStatus>(["pending", "in_progress", "done"]);

/** The list an update_plan step carries, or null for any other step (or a plan that was refused). */
export function planOf(entry: ProcessEntry): PlanItem[] | null {
  if (entry.kind !== "tool" || entry.tool !== "update_plan" || entry.status === "error") return null;
  const raw = entry.plan ?? (entry.detail as { items?: unknown } | undefined)?.items;
  if (!Array.isArray(raw)) return null;
  const items = raw.filter((i): i is PlanItem => !!i && typeof i.text === "string" && STATUSES.has(i.status));
  return items.length ? items : null;
}

export function planView(entries: ProcessEntry[]): PlanView | null {
  const first = entries.findIndex((e) => planOf(e) !== null);
  if (first < 0) return null;
  let current: PlanItem[] = [];
  let latest: PlanItem[] = [];
  const byText = new Map<string, ProcessEntry[]>();
  const loose: ProcessEntry[] = [];
  for (const entry of entries.slice(first)) {
    const plan = planOf(entry);
    if (plan) { current = plan; latest = plan; continue; }
    if (entry.kind === "tool" && entry.tool === "update_plan") continue;     // a refused plan: not a step to show
    const active = current.find((i) => i.status === "in_progress");
    if (!active) { loose.push(entry); continue; }
    const list = byText.get(active.text) ?? [];
    list.push(entry);
    byText.set(active.text, list);
  }
  const items = latest.map((i) => ({ ...i, entries: byText.get(i.text) ?? [] }));
  // An item renamed or dropped in a later plan keeps its steps visible, under the loose ones.
  const named = new Set(latest.map((i) => i.text));
  for (const [text, list] of byText) if (!named.has(text)) loose.push(...list);
  return { before: entries.slice(0, first), items, loose };
}

/** Tool steps under one item (narration is not a step): the "N 步" a finished item shows. */
export function stepCount(row: PlanRow): number {
  return row.entries.filter((e) => e.kind === "tool").length;
}
