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
import { StepSlotContext, type StepSlotInfo } from "../components/reply/stepSlot";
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

  it("keeps an item a later list dropped, in place, with its steps; and shows steps run with nothing in progress", () => {
    const view = planView([plan(["Old item", "in_progress"]), read("a"), plan(["New item", "pending"]), read("b")])!;
    expect(view.items.map((i) => [i.text, i.dropped, i.added, i.entries.length])).toEqual([
      ["Old item", true, false, 1], ["New item", false, true, 0]]);
    expect(view.loose).toHaveLength(1);                                                 // never hidden
  });

  it("tags an item added mid-turn where it was added, and never drops a done one", () => {
    const view = planView([plan(["A", "in_progress"], ["C", "pending"]), read("x"),
      plan(["A", "done"], ["B", "in_progress"], ["C", "pending"]), plan(["B", "done"])])!;
    expect(view.items.map((i) => [i.text, i.status, i.added, i.dropped])).toEqual([
      ["A", "done", false, false], ["B", "done", true, false], ["C", "pending", false, true]]);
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

  it("moves only while the turn runs", () => {
    render(<ProcessList live={TURN} />);
    expect(document.querySelector("[data-icon='in_progress']")).not.toBeNull();
    expect(screen.queryByTestId("plan-dots")).toBeNull();
    cleanup();
    const steps = TURN.map((e) => e.kind === "note" ? { kind: "note" as const, tool: "", argsSummary: "", status: "ok" as const, text: e.text }
      : { tool: e.tool!, argsSummary: e.argsSummary ?? "", status: e.status, plan: e.plan });
    render(<LiveActivity steps={steps} startedAt={Date.now()} />);
    expect(screen.getByTestId("plan-card")).toBeTruthy();
    expect(within(document.querySelector<HTMLElement>("[data-icon='in_progress']")!).getByTestId("plan-dots")).toBeTruthy();
  });

  it("shows the kind of work in use at the item in progress, and only there; still while a card waits", () => {
    const steps = [{ tool: "update_plan", argsSummary: "{}", status: "ok" as const, plan: [{ text: "Look it up", status: "in_progress" as const }] },
      { tool: "web_search", argsSummary: '{"query":"x"}', status: "running" as const }];
    const { rerender } = render(<LiveActivity steps={steps} startedAt={Date.now()} />);
    expect(screen.getByTestId("plan-dots").dataset.mark).toBe("web");
    expect(document.querySelectorAll("canvas")).toHaveLength(1);
    expect(screen.getByTestId("live-steps").querySelector("[data-mark='running']")).toHaveAccessibleName("process.working");
    rerender(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={Date.now()} />);
    expect(screen.getByTestId("plan-dots").dataset.mark).toBe("wait");
    rerender(<LiveActivity steps={[steps[0]!]} startedAt={Date.now()} />);
    expect(screen.getByTestId("plan-dots").dataset.mark).toBe("think");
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


const FAILED_DONE: ProcessEntry[] = [
  plan(["Run the tests", "in_progress"], ["Fix it", "pending"]),
  run("python3 -m pytest", "error"),
  plan(["Run the tests", "done"], ["Fix it", "in_progress"]),
  { kind: "tool", tool: "write_file", status: "ok", argsSummary: '{"path": "tally/report.py"}' },
];

describe("the audit's points", () => {
  it("never lets a tick cover a failed step", () => {
    render(<ProcessList live={FAILED_DONE} />);
    const first = screen.getAllByTestId("plan-item")[0];
    expect(first.dataset.status).toBe("done");
    expect(within(first).getByTestId("plan-failed")).toHaveTextContent('process.failedSteps:{"count":1}');
  });

  it("shows a turn that stopped early as not done, never spinning, with one line on what changed", async () => {
    const view = planView(FAILED_DONE)!;
    const { default: PlanCard } = await import("../components/reply/PlanCard");
    render(<PlanCard view={view} live ended="stopped" />);
    expect(screen.queryByTestId("plan-dots")).toBeNull();
    const fix = screen.getAllByTestId("plan-item")[1];
    expect(within(fix).getByTestId("plan-unfinished")).toBeTruthy();
    expect(screen.getByTestId("plan-stopped")).toHaveTextContent('process.stoppedChanged:{"files":"tally/report.py","count":1}');
  });

  it("strikes a dropped item through and tags an added one", async () => {
    const { default: PlanCard } = await import("../components/reply/PlanCard");
    render(<PlanCard view={planView([plan(["Old", "in_progress"]), read("a"), plan(["New", "in_progress"])])!} />);
    const [old, added] = screen.getAllByTestId("plan-item");
    expect(within(old).getByTestId("plan-dropped")).toBeTruthy();
    expect(old.querySelector(".line-through")).not.toBeNull();
    expect(within(added).getByTestId("plan-added")).toBeTruthy();
  });

  it("a step with a card says only that you confirmed it; the total wait is not under the list", () => {
    // v0.1.66 reply area (board New-7): no per-step time on the rows (the times live in the full trace)
    render(<ProcessList live={[{ ...run("rm -rf build"), ms: 9000, runMs: 1200, waitMs: 7800 },
      { ...run("ls"), ms: 300, runMs: 250, waitMs: 50 }]} />);
    expect(screen.queryAllByTestId("step-time")).toHaveLength(0);
    // the one time a line keeps is the wait for the user, and only where it was a real wait (a second or more)
    expect(screen.getAllByTestId("step-tag").map((e) => e.textContent)).toEqual([
      'process.waitedFor:{"time":"8s"}process.ra_tagConfirmed', "process.ra_tagConfirmed"]);
    expect(screen.queryByTestId("process-waited")).toBeNull();      // owner 2026-12-13: the total lives in the full run view
  });
});

describe("live and reloaded agree", () => {
  it("builds the same card from the frame's list and from the recorded detail", () => {
    const toRecorded = (e: ProcessEntry): ProcessEntry => e.plan
      ? { kind: "tool", tool: "update_plan", status: e.status, detail: { view: "plan", items: e.plan } } : e;
    const strip = (v: ReturnType<typeof planView>) => v!.items.map((i) => [i.text, i.status, i.added, i.dropped, i.entries.length]);
    expect(strip(planView(TURN.map(toRecorded)))).toEqual(strip(planView(TURN)));
    expect(strip(planView(FAILED_DONE.map(toRecorded)))).toEqual(strip(planView(FAILED_DONE)));
  });

  it("never takes more than 12 items or a status it doesn't know", () => {
    const many = { kind: "tool" as const, tool: "update_plan", status: "ok" as const,
      plan: [...Array.from({ length: 15 }, (_, i) => ({ text: `item ${i}`, status: "pending" as const })),
        { text: "odd", status: "maybe" as never }] };
    expect(planOf(many)).toHaveLength(12);
  });
});


describe("#1093 round 2 follow-ups", () => {
  const tt = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);

  it("says a failed command with no exit code didn't finish, and reads a code from the summary", async () => {
    const { stepWords } = await import("../lib/process");
    const cancelled = stepWords({ tool: "run_command", status: "error", argsSummary: '{"command": "python3 x.py"}' }, tt);
    expect(cancelled).toContain("process.notFinished");
    const exited = stepWords({ tool: "run_command", status: "error", argsSummary: '{"command": "ls"}', summary: "exit 2" }, tt);
    expect(exited).toContain('process.exit:{"code":2}');
  });

  it("reads a legacy {command, argv} live step as what ran", async () => {
    const { stepWords } = await import("../lib/process");
    const live = stepWords({ tool: "run_command", status: "ok",
      argsSummary: JSON.stringify({ command: "git", argv: ["commit", "-m", "fix it"] }) }, tt);
    expect(live).toBe(`process.t_run_command_x:${JSON.stringify({ x: "git commit -m 'fix it'" })}`);
  });

  it("leaves note steps out of the replay's timed rows", async () => {
    const { toUiRun } = await import("../api/adapters");
    const step = (seq: number, kind: string, ref: Record<string, unknown> = {}) => ({ seq, kind, ref, detail: {}, duration_ms: 0 });
    const ui = toUiRun({ run: { id: 1 } as never, evaluations: [], artifacts: [],
      steps: [step(0, "tool_call", { tool: "read_file", ok: true }), step(1, "note")] } as never, tt);
    expect(ui.steps.map((s) => s.kind)).toEqual(["tool_call"]);
  });
});


describe("an item whose count moves is the same item (#1096 audit)", () => {
  it("follows update_plan's own example: 'collect jobs 6/10' then '7/10' is one row, newest text, no tags", () => {
    const view = planView([
      plan(["find sources", "done"], ["collect jobs 6/10", "in_progress"], ["save table", "pending"]), read("a"),
      plan(["find sources", "done"], ["collect jobs 7/10", "in_progress"], ["save table", "pending"]), read("b"),
      plan(["find sources", "done"], ["collect jobs 10/10", "done"], ["save table", "in_progress"]),
    ])!;
    expect(view.items.map((i) => [i.text, i.status, i.added, i.dropped, i.entries.length])).toEqual([
      ["find sources", "done", false, false, 0], ["collect jobs 10/10", "done", false, false, 2],
      ["save table", "in_progress", false, false, 0]]);
  });

  it("still tells a real change apart", async () => {
    const { itemKey } = await import("../lib/plan");
    expect(itemKey("collect jobs (6/10)")).toBe(itemKey("collect jobs 7 / 10"));
    expect(itemKey("收集岗位 6/10")).toBe(itemKey("收集岗位 9/10"));
    expect(itemKey("collect jobs")).not.toBe(itemKey("save table"));
  });
});


describe("a wait is measured, never inferred (#1096 audit)", () => {
  it("says you confirmed a step only where a card's wait was recorded; a long run with no card says nothing", () => {
    render(<ProcessList live={[{ ...run("make"), ms: 9000, runMs: 1200 },                 // no card: 7.8 s of setup
      { ...run("rm -rf build"), ms: 9000, waitMs: 7400 }]} />);                         // a card, no run window
    const tags = screen.getAllByTestId("step-tag").map((e) => e.textContent ?? "");
    expect(tags[0]).toBe("");
    expect(tags[1]).toBe('process.waitedFor:{"time":"7s"}process.ra_tagConfirmed');
  });
});


describe("two items of one list are never the same item (#1096 audit)", () => {
  it.each([
    [["Fix test 1", "Fix test 2", "Fix test 3"]],
    [["读第 1 章", "读第 2 章"]],
    [["process 2024 data", "process 2025 data"]],
    [["Review PR 12", "Review PR 15"]],
  ])("keeps numbered siblings as their own rows: %j", (texts) => {
    const first = plan(...texts.map((t, i) => [t, i === 0 ? "in_progress" : "pending"] as [string, S]));
    const second = plan(...texts.map((t, i) => [t, i === 0 ? "done" : i === 1 ? "in_progress" : "pending"] as [string, S]));
    const view = planView([first, read("a"), second, read("b")])!;
    expect(view.items.map((i) => [i.text, i.added, i.dropped])).toEqual(texts.map((t) => [t, false, false]));
    expect(view.items[0].entries).toHaveLength(1);
    expect(view.items[1].entries).toHaveLength(1);
  });

  it("still follows a count when one item's count moves among numbered siblings", () => {
    const view = planView([plan(["Fix test 1", "in_progress"], ["collect jobs 6/10", "pending"]),
      plan(["Fix test 1", "done"], ["collect jobs 7/10", "in_progress"])])!;
    expect(view.items.map((i) => [i.text, i.added, i.dropped])).toEqual([
      ["Fix test 1", false, false], ["collect jobs 7/10", false, false]]);
  });
});

describe("a plan turn's steps get the step slot too (audit of #1338)", () => {
  const slot = (info: StepSlotInfo) => info.tool === "run_command"
    ? <div data-testid="slot-card">{`${info.stepKey} ${info.where} ${info.status}`}</div> : null;

  it("live: the running command inside the item in progress has its card at its step, keyed as everywhere else", () => {
    const steps = [
      { tool: "update_plan", argsSummary: "", status: "ok" as const, plan: [{ text: "Clean", status: "in_progress" as const }] },
      { tool: "read_file", argsSummary: '{"path":"a"}', status: "ok" as const },
      { tool: "run_command", argsSummary: '{"command":"rm -rf build"}', status: "running" as const, call: 7 },
    ];
    render(<StepSlotContext.Provider value={slot}><LiveActivity steps={steps} startedAt={Date.now()} /></StepSlotContext.Provider>);
    const row = screen.getAllByTestId("process-step").find((r) => r.dataset.tool === "run_command")!;
    expect(row.dataset.stepKey).toBe("live/call:7");                 // no run id yet: runKeyOf(null)
    expect(within(row).getByTestId("slot-card")).toHaveTextContent("live/call:7 live running");
  });

  // A step with no serial inside a plan item is keyed by its index among the whole turn's tool steps (update_plan 0,
  // read_file 1, run_command 2), never by its place in the item's own slice (where it is the second step: i:1).
  const inItem = [plan(["Clean", "in_progress"]), read("a"), run("rm -rf build")];
  it("live: a step with no serial inside a plan item keys by its index over the whole turn", () => {
    const steps = inItem.map((e) => ({ tool: e.tool!, argsSummary: e.argsSummary ?? "", status: e.status === "ok" && e.tool === "run_command" ? "running" as const : e.status, plan: e.plan }));
    render(<StepSlotContext.Provider value={slot}><LiveActivity steps={steps} startedAt={Date.now()} /></StepSlotContext.Provider>);
    expect(screen.getByTestId("slot-card")).toHaveTextContent("live/i:2 live running");
  });

  it("opened list: the same step keys the same way", () => {
    render(<StepSlotContext.Provider value={slot}><ProcessList live={inItem} /></StepSlotContext.Provider>);
    expect(screen.getByTestId("slot-card").textContent).toMatch(/\/i:2 list ok$/);
  });
});
