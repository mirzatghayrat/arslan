/**
 * v0.1.66 reply area (spec "0.1.66-final UI", section A and the Combined-1 waiting state): the running block (board New-4)
 * and, while a card waits, the waiting row over the rail (board Combined-1).
 * Every result word ("没成", "被沙盒拦下", "你确认过") comes from the program's record, never the model's text, and colour is
 * never the only signal.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import LiveActivity, { LIVE_LINES, turnWaitingSince } from "../components/LiveActivity";
import ReplyFooter from "../components/reply/ReplyFooter";
import StepPill from "../components/reply/StepPill";
import { StepSlotContext, type StepSlotInfo } from "../components/reply/stepSlot";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { fromSteps, summarize, type ProcessEntry } from "../lib/process";
import { failReason, iconKindOf, kindsUsed, toolsOf, ICON_KINDS } from "../lib/stepKinds";
import { processMessages } from "../locales/process";
import toolWords from "../lib/toolWords.json";
import type { ToolStep } from "../api/client.types";

const t = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);
const step = (tool: string, status: ToolStep["status"], extra: Partial<ToolStep> = {}): ToolStep =>
  ({ tool, argsSummary: "{}", status, ms: 3000, ...extra });
const done = (n: number) => Array.from({ length: n }, (_, i) => step("read_file", "ok", { argsSummary: `{"path":"r${i}.md"}` }));

function reduceMotion(on: boolean) {
  window.matchMedia = vi.fn().mockImplementation((q: string) => ({ matches: on && q.includes("reduce"), media: q,
    addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() })) as never;
}

beforeEach(() => { reduceMotion(false); useArslanStore.setState(initialArslanState(), true); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const run = (command: string, extra: Partial<ProcessEntry> = {}, detail: Record<string, unknown> = {}): ProcessEntry => ({
  kind: "tool", tool: "run_command", status: "ok", ms: 1000, argsSummary: JSON.stringify({ command }),
  detail: { view: "command", command, exit_code: 0, ...detail }, ...extra,
});

describe("the running block (New-4)", () => {
  it("a turn just started is the top row alone: the dot mark, a title, the time", () => {
    render(<LiveActivity steps={[]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-dots")).toHaveAttribute("data-mark", "think");
    expect(screen.getByTestId("live-title")).toHaveTextContent("working.thinking");
    expect(screen.queryByTestId("live-window")).toBeNull();
    expect(screen.queryAllByTestId("live-line")).toHaveLength(0);
  });

  // The layout itself was measured in WebKit; jsdom has none. This holds the two things that decide it.
  it.each([["running", null], ["waiting", Date.now() - 5000]] as const)("no words are stretched to push the time away: %s", (_, waitingSince) => {
    render(<LiveActivity steps={done(2)} startedAt={Date.now()} waitingSince={waitingSince} />);
    const top = screen.getByTestId("live-top");
    expect(top.className).toContain("justify-start");
    expect(top.className).not.toContain("1fr");
    for (const line of screen.queryAllByTestId("live-line")) expect(line.innerHTML).not.toContain("flex-1");
  });

  it("titles the top row with the running step, and says which step and how long", () => {
    render(<LiveActivity steps={[...done(2), step("run_command", "running", { argsSummary: '{"command":"pandoc a.md"}' })]}
      startedAt={Date.now() - 14_000} />);
    expect(screen.getByTestId("live-title")).toHaveTextContent("ui.stepRunning");
    expect(screen.getByTestId("live-title").querySelector(".ra-sweep")).not.toBeNull();     // the light sweep
    expect(screen.getByTestId("live-time")).toHaveTextContent('process.ra_stepOf:{"n":3,"time":"process.ra_sec:{\\"s\\":14}"}');
  });

  it.each([["read_file", "look"], ["list_dir", "look"], ["write_file", "write"], ["run_command", "run"], ["web_search", "web"],
    ["update_plan", "plan"], ["a_tool_nobody_knows", "think"]])("the dots show the kind of the tool in use: %s is %s", (tool, mark) => {
    render(<LiveActivity steps={[...done(1), step(tool, "running")]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-dots")).toHaveAttribute("data-mark", mark);
  });

  it("between two steps the dots think, whatever the last tool was", () => {
    render(<LiveActivity steps={[step("run_command", "ok")]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-dots")).toHaveAttribute("data-mark", "think");
  });

  it("titles a running command by Arslan's own reason, as the mock does; without one, by the step's words", () => {
    const { rerender } = render(<LiveActivity steps={[step("run_command", "running", { argsSummary: '{"command":"pandoc a.md"}',
      why: "把报告转成 PDF" })]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-title")).toHaveTextContent("把报告转成 PDF");
    rerender(<LiveActivity steps={[step("run_command", "running", { argsSummary: '{"command":"pandoc a.md"}' })]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-title")).toHaveTextContent("ui.stepRunning");
  });

  it("the store keeps a command's reason from its frame", () => {
    act(() => {
      useArslanStore.getState().handleFrame({ type: "stream_start", source: "arslan", run_id: 1 } as never);
      useArslanStore.getState().handleFrame({ type: "tool_call", tool: "run_command", args_summary: "{}", why: "生成周报" } as never);
    });
    expect(useArslanStore.getState().activitySteps[0].why).toBe("生成周报");
  });

  it.each([1, 2, 3])("shows %i finished step(s) as grey lines with their seconds, no fade", (n) => {
    render(<LiveActivity steps={[...done(n), step("run_command", "running")]} startedAt={Date.now()} />);
    const lines = screen.getAllByTestId("live-line");
    expect(lines).toHaveLength(n);
    expect(lines.every((l) => !l.hasAttribute("data-hidden"))).toBe(true);
    expect(within(lines[0]).getByTestId("live-line-time")).toHaveTextContent('process.ra_sec:{"s":3}');
    expect(screen.getByTestId("live-window")).toHaveStyle({ height: `${n * 28}px` });
    expect(screen.queryByTestId("live-fade")).toBeNull();
  });

  it("holds three lines at most: the older one rolls up under the top fade", () => {
    render(<LiveActivity steps={[...done(6), step("run_command", "running")]} startedAt={Date.now()} />);
    const lines = screen.getAllByTestId("live-line");
    expect(lines.filter((l) => !l.hasAttribute("data-hidden")).map((l) => l.textContent)).toEqual(
      ["r3.md", "r4.md", "r5.md"].map((p) => expect.stringContaining(p)) as never);
    expect(lines.filter((l) => l.hasAttribute("data-hidden"))).toHaveLength(1);           // rolling out above
    expect(screen.getByTestId("live-window")).toHaveStyle({ height: `${LIVE_LINES * 28}px` });
    expect(screen.getByTestId("live-fade")).toBeTruthy();
    expect(screen.getByTestId("live-window").querySelector(".ra-roll")).not.toBeNull();
  });

  it("with reduced motion nothing moves and the title is plain text", () => {
    reduceMotion(true);
    render(<LiveActivity steps={[...done(4), step("run_command", "running")]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-dots")).toHaveAttribute("data-still", "true");
    expect(screen.getByTestId("live-title").querySelector(".ra-sweep")).toBeNull();
    expect(screen.getByTestId("live-window").querySelector(".ra-roll")).toBeNull();
  });

  it("marks a failed line with a named red ✕ and a sandbox-stopped one with a dark !, never colour alone", () => {
    render(<LiveActivity steps={[step("run_command", "error"), step("run_command", "error", { sandboxDenied: true }),
      step("read_file", "running")]} startedAt={Date.now()} />);
    const marks = screen.getAllByTestId("live-line").map((l) => l.querySelector("[data-mark]")!);
    expect(marks[0]).toHaveAttribute("aria-label", "process.stepFailed");
    expect(marks[0]).toHaveTextContent("✕");
    expect(marks[1]).toHaveAttribute("aria-label", "process.ra_tagSandbox");
    expect(marks[1]).toHaveClass("text-foreground");
  });

  it.each([["no_answer", "ui.stepNotRun"], ["refused", "process.stepRefused"]])(
    "names the ✕ of a line that never ran by why, not as one that failed (%s)", (refused, name) => {
      render(<LiveActivity steps={[step("write_file", "error", { refused }), step("read_file", "running")]} startedAt={Date.now()} />);
      expect(screen.getByTestId("live-line").querySelector("[data-mark]")).toHaveAttribute("aria-label", name);
    });

  it("a click opens the full list", () => {
    render(<LiveActivity steps={[...done(2), step("run_command", "running")]} startedAt={Date.now()} />);
    fireEvent.click(screen.getByTestId("live-window"));
    const rows = within(screen.getByTestId("live-full")).getAllByTestId("process-step");
    expect(rows).toHaveLength(3);
    // the step that runs has an open ring, a finished one a filled dot: told apart by shape too
    expect(rows[2].querySelector("[data-dot]")).toHaveClass("bg-background", "border-muted-foreground");
    expect(rows[0].querySelector("[data-dot]")).toHaveClass("bg-subtle-foreground");
  });

  it("a confirmed step says so in place of its seconds", () => {
    render(<LiveActivity steps={[step("run_command", "ok", { confirmed: true }), step("read_file", "running")]} startedAt={Date.now()} />);
    expect(screen.getByTestId("live-line-time")).toHaveTextContent("process.ra_tagConfirmed");
  });
});

describe("the running block while a card waits (合 1)", () => {
  const steps = [...done(4), step("run_command", "running", { call: 41 })];

  it("the waiting row replaces the top row: the still waiting mark, 等你确认, how long it has waited", () => {
    render(<LiveActivity steps={steps} startedAt={Date.now() - 30_000} waitingSince={Date.now() - 12_000} />);
    expect(screen.getByTestId("live-activity")).toHaveAttribute("data-state", "waiting");
    expect(screen.getByTestId("live-title")).toHaveTextContent("process.ra_waiting");
    expect(screen.getByTestId("live-time")).toHaveTextContent('process.ra_waited:{"time":"process.ra_sec:{\\"s\\":12}"}');
    expect(screen.getByTestId("live-time")).toHaveClass("text-ask");
    expect(screen.queryByTestId("live-dots")).toBeNull();
    expect(screen.getByTestId("live-wait")).toHaveAttribute("data-mark", "wait");
    expect(screen.getByTestId("live-wait")).toHaveClass("text-ask");
  });

  it("keeps the latest two steps on the rail and folds the rest as 前面 N 步, which opens", () => {
    render(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={Date.now()} />);
    expect(screen.getAllByTestId("process-step")).toHaveLength(2);
    expect(screen.getByTestId("live-earlier")).toHaveTextContent('process.ra_earlier:{"count":3}');
    fireEvent.click(screen.getByTestId("live-earlier"));
    expect(screen.getAllByTestId("process-step")).toHaveLength(5);
  });

  it("draws the card U2 gives at its own step, by the step's key, with a ring as its dot", () => {
    const seen: StepSlotInfo[] = [];
    const slot = (info: StepSlotInfo) => { seen.push(info); return info.stepKey === "live/call:41" ? <div data-testid="the-card" /> : null; };
    render(<StepSlotContext.Provider value={slot}>
      <LiveActivity steps={steps} startedAt={Date.now()} waitingSince={Date.now()} /></StepSlotContext.Provider>);
    const row = screen.getByTestId("the-card").closest("[data-testid=process-step]")!;
    expect(row).toHaveAttribute("data-step-key", "live/call:41");
    expect(row.querySelector("[data-dot]")).toHaveAttribute("data-dot", "card");
    expect(seen.find((s) => s.stepKey === "live/call:41")).toMatchObject({ where: "live", status: "running", tool: "run_command" });
  });

  it("goes back to the running state after the answer", () => {
    const { rerender } = render(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={Date.now()} />);
    rerender(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={null} />);
    expect(screen.getByTestId("live-activity")).toHaveAttribute("data-state", "running");
  });
});

describe("which cards the running turn waits on (review of #1338)", () => {
  const store = () => useArslanStore.getState();
  const enroll = (call_id: string, background?: boolean) => ({ type: "propose_enroll_node", call_id, name: "n", host: "h",
    user: "u", fingerprints: ["f"], ...(background ? { background: true } : {}) });

  const command = (call_id: string, background?: boolean) => ({ type: "propose_run_command", call_id, command: "rm -rf build",
    ...(background ? { background: true } : {}) });

  it("an enroll card never blocks the turn (the tool shows it and returns), so it is no wait, the window's own or a job's", () => {
    act(() => store().handleFrame(enroll("job-1", true) as never));
    expect(store().pendingEnrollNodes[0].background).toBe(true);
    act(() => store().handleFrame(enroll("own-1") as never));
    expect(store().pendingEnrollNodes).toHaveLength(2);
    expect(turnWaitingSince(store())).toBeNull();
  });

  it("a card the turn is blocked on is its wait; a background job's is not", () => {
    act(() => store().handleFrame(command("job-1", true) as never));
    expect(turnWaitingSince(store())).toBeNull();
    act(() => store().handleFrame(command("own-1") as never));
    act(() => store().handleFrame(enroll("own-2") as never));
    expect(turnWaitingSince(store())).toBe(store().pendingCommands.find((c) => c.callId === "own-1")!.firstAt);
  });

  it("a capability card blocks the turn, so it is the turn's wait", () => {
    let now = 2_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    act(() => store().handleFrame({ type: "propose_capability", call_id: "cap-1", name: "pdf" } as never));
    now += 5_000;
    act(() => store().handleFrame(command("own-1") as never));
    expect(turnWaitingSince(store())).toBe(2_000_000);               // the capability card, the older of the two
  });

  it("a card replayed after a reconnect says how long it has waited, so the wait does not restart at 0", () => {
    let now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    act(() => store().handleFrame(command("replayed-1") as never));
    now += 40_000;
    act(() => store().handleFrame({ ...command("replayed-1"), age_ms: 40_000 } as never));
    expect(store().pendingCommands).toHaveLength(1);
    expect(turnWaitingSince(store())).toBe(1_000_000);
    expect(store().pendingCommands[0].receivedAt).toBe(1_040_000);          // its countdown restarts, as before
  });

  it("each wait starts folded again", () => {
    const steps = [...done(4), step("run_command", "running")];
    const { rerender } = render(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={1} />);
    fireEvent.click(screen.getByTestId("live-earlier"));
    expect(screen.queryByTestId("live-earlier")).toBeNull();
    rerender(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={null} />);
    rerender(<LiveActivity steps={steps} startedAt={Date.now()} waitingSince={2} />);
    expect(screen.getByTestId("live-earlier")).toBeTruthy();
  });
});
