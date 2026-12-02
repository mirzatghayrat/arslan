/**
 * v0.1.66 plan card (the user chose it on 2026-12-02, "Yes, both"): a reply that kept a checklist (update_plan) shows
 * the list first, each step under the item in progress when it ran; one with no plan reads as the plain step list.
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import ProcessList from "../components/reply/ProcessList";
import LiveActivity from "../components/LiveActivity";
import { planOf, planView } from "../lib/plan";
import type { ProcessEntry } from "../lib/process";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";

afterEach(() => cleanup());

type S = "pending" | "in_progress" | "done";
const plan = (...s: [string, S][]): ProcessEntry => ({ kind: "tool", tool: "update_plan", status: "ok",
  plan: s.map(([text, status]) => ({ text, status })) });
const read = (path: string): ProcessEntry => ({ kind: "tool", tool: "read_file", status: "ok", argsSummary: JSON.stringify({ path }) });
const run = (command: string, status: "ok" | "error" = "ok"): ProcessEntry => ({ kind: "tool", tool: "run_command", status,
  argsSummary: JSON.stringify({ command }) });

const TURN: ProcessEntry[] = [
  { kind: "note", text: "I'll do this in three parts.", status: "ok" },
  plan(["Look at the code", "in_progress"], ["Run the tests", "pending"], ["Fix it", "pending"]),
  read("tally/report.py"), read("tests/test_report.py"),
  plan(["Look at the code", "done"], ["Run the tests", "in_progress"], ["Fix it", "pending"]),
  run("python3 -m pytest", "error"),
  plan(["Look at the code", "done"], ["Run the tests", "done"], ["Fix it", "in_progress"]),
  { kind: "note", text: "The header row was counted.", status: "ok" },
  { kind: "tool", tool: "edit_file", status: "ok", argsSummary: '{"path": "tally/report.py"}' },
];

describe("planView", () => {
  it("puts each step under the item in progress when it ran, on the latest list", () => {
    const view = planView(TURN)!;
    expect(view.before.map((e) => e.text)).toEqual(["I'll do this in three parts."]);
    expect(view.items.map((i) => [i.text, i.status, i.entries.filter((e) => e.kind === "tool").length])).toEqual([
      ["Look at the code", "done", 2], ["Run the tests", "done", 1], ["Fix it", "in_progress", 1]]);
    expect(view.items[2].entries[0].text).toBe("The header row was counted.");   // narration rides with its item
    expect(view.loose).toEqual([]);
  });

  it("is null for a reply with no plan, so it reads as the plain step list", () => {
    expect(planView([read("a"), run("ls")])).toBeNull();
  });

  it("reads a recorded plan from its detail, and skips a refused one", () => {
    const recorded: ProcessEntry = { kind: "tool", tool: "update_plan", status: "ok",
      detail: { view: "plan", items: [{ text: "A", status: "in_progress" }] } };
    expect(planOf(recorded)).toEqual([{ text: "A", status: "in_progress" }]);
    expect(planOf({ kind: "tool", tool: "update_plan", status: "error" })).toBeNull();
  });

  it("keeps the steps of an item a later list dropped, and those run with nothing in progress", () => {
    const view = planView([plan(["Old item", "in_progress"]), read("a"), plan(["New item", "pending"]), read("b")])!;
    expect(view.items.map((i) => i.text)).toEqual(["New item"]);
    expect(view.loose).toHaveLength(2);
  });
});

describe("the card", () => {
  it("lists the plan first, opens the item in progress, folds a finished one to its step count", () => {
    render(<ProcessList live={TURN} />);
    const card = screen.getByTestId("plan-card");
    const items = within(card).getAllByTestId("plan-item");
    expect(items.map((i) => i.dataset.status)).toEqual(["done", "done", "in_progress"]);
    expect(within(items[0]).getByTestId("plan-steps")).toHaveTextContent('process.steps:{"count":2}');
    expect(within(items[0]).queryByTestId("plan-item-steps")).toBeNull();                    // folded
    expect(within(items[2]).getByTestId("plan-item-steps")).toHaveTextContent("The header row was counted.");
    fireEvent.click(within(items[1]).getByRole("button"));
    expect(within(items[1]).getByTestId("plan-item-steps").querySelector("[data-mark='error']")).not.toBeNull();
    expect(screen.queryAllByTestId("process-step").filter((s) => s.dataset.tool === "update_plan")).toHaveLength(0);
    expect(screen.getAllByTestId("process-note")[0]).toHaveTextContent("I'll do this in three parts.");   // before the card
  });

  it("spins only while the turn runs", () => {
    render(<ProcessList live={TURN} />);
    expect(document.querySelector("[data-icon='in_progress']")!.classList.contains("animate-spin")).toBe(false);
    cleanup();
    const steps = TURN.map((e) => e.kind === "note" ? { kind: "note" as const, tool: "", argsSummary: "", status: "ok" as const, text: e.text }
      : { tool: e.tool!, argsSummary: e.argsSummary ?? "", status: e.status, plan: e.plan });
    render(<LiveActivity steps={steps} startedAt={Date.now()} />);
    expect(screen.getByTestId("plan-card")).toBeTruthy();
    expect(document.querySelector("[data-icon='in_progress']")!.classList.contains("animate-spin")).toBe(true);
  });
});

describe("the live store", () => {
  it("keeps an update_plan frame's whole list on its step", () => {
    useArslanStore.setState(initialArslanState(), true);
    const store = useArslanStore.getState();
    store.handleFrame({ type: "tool_call", tool: "update_plan", args_summary: "{\"items\": [{\"text\": \"A very long" } as never);
    store.handleFrame({ type: "tool_result", tool: "update_plan", ok: true, summary: "0/2 done",
      plan: [{ text: "First", status: "in_progress" }, { text: "Second", status: "pending" }] } as never);
    const step = useArslanStore.getState().activitySteps.at(-1)!;
    expect(step.plan).toEqual([{ text: "First", status: "in_progress" }, { text: "Second", status: "pending" }]);
  });
});
