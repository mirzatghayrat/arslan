/**
 * Conversation clean-up (v0.1.67, 2026-12-20): the conversation is for reading, the audit record is folded. A finished turn is
 * one line (a plan turn too); a running plan turn lists only the step running now; opened, one line per step with the
 * card's answer as a small mark and a time only where the step waited for the user. Display only: nothing stored changes.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { runProcess, listMcpServers } = vi.hoisted(() => ({ runProcess: vi.fn(), listMcpServers: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { ...((await orig<{ api: object }>()).api), runProcess, listMcpServers } }));

import ConversationStage from "../components/conversation/ConversationStage";
import LiveActivity, { turnWaitingSince } from "../components/LiveActivity";
import ProcessList, { _resetMcpLabels, _resetProcessCache } from "../components/reply/ProcessList";
import ReplyFooter from "../components/reply/ReplyFooter";
import { ANSWER_GUARD_MS } from "../components/kit";
import { mcpWords, setMcpLabels, summarize } from "../lib/process";
import { planProgress, planView } from "../lib/plan";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useCardRecords } from "../stores/cardRecords";
import { ANSWERED, RUN, answeredRecords, longTurn, recordedRun, runningSteps } from "./helpers/longTurn";

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true); useCardRecords.getState().reset();
  _resetProcessCache(); _resetMcpLabels(); runProcess.mockReset(); listMcpServers.mockReset().mockResolvedValue([{ id: 3, label: "Notes server" }]);
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

const summaryOf = (entries = longTurn()) => summarize(entries, 184_000);
const footer = (entries = longTurn(), runId: number | null = null, summary = summaryOf(entries)) =>
  <ReplyFooter text="done" latest process={{ runId, entries, summary }} />;
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
const noPlan = () => longTurn().filter((e) => e.tool !== "update_plan");

describe("the sample is shaped like a long turn", () => {
  it("30 steps, 4 that did not work, 6 answered cards, a plan with 4 of 8 done", () => {
    const s = summaryOf();
    expect([s.steps, s.failed]).toEqual([30, 4]);
    expect(Object.keys(answeredRecords())).toHaveLength(6);
    expect(planProgress(planView(longTurn()))).toEqual({ done: 4, total: 8 });
  });
});

describe("a finished turn is one line", () => {
  it("a plan turn stays folded: steps, how many didn't work, the time, and 'plan 4 of 8' in one line", () => {
    render(footer());
    expect(screen.queryByTestId("process-list")).toBeNull();
    expect(screen.queryByTestId("plan-card")).toBeNull();
    const line = screen.getByTestId("pill-text").textContent;
    expect(line).toContain('process.steps:{"count":30}');
    expect(screen.getByTestId("pill-failed")).toHaveTextContent('process.failed:{"count":4}');
    expect(screen.getByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":4,"total":8}');
    expect(screen.getByTestId("reply-steps")).toHaveAttribute("aria-expanded", "false");
  });

  it("a turn whose plan was all done says so in the same words, without the unfinished emphasis", () => {
    const entries = longTurn();
    for (const e of entries) if (e.plan) e.plan = e.plan.map((i) => ({ ...i, status: "done" as const }));
    render(footer(entries));
    expect(screen.getByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":8,"total":8}');
    expect(screen.getByTestId("pill-plan")).toHaveAttribute("data-complete");
  });

  it("a failed step never opens it by itself, with a plan or without", () => {
    const { unmount } = render(footer(noPlan()));
    expect(screen.queryByTestId("process-list")).toBeNull();
    expect(screen.queryByTestId("pill-plan")).toBeNull();                 // no plan, no plan words
    unmount();
    render(footer());
    expect(screen.queryByTestId("process-list")).toBeNull();
  });

  it("the user's own choice wins: a click opens it, a second click folds it, plan or not", () => {
    render(footer());
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.getByTestId("process-list")).toBeTruthy();
    expect(screen.getByTestId("plan-card")).toBeTruthy();
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.queryByTestId("process-list")).toBeNull();
  });

  it("a reloaded plan turn (no steps in memory) reads its plan progress from the recorded run, once", async () => {
    const recorded = longTurn().map((e) => e.kind === "note" ? { kind: "note", text: e.text }
      : { kind: "tool", tool: e.tool, ok: e.status === "ok", call: e.call, args_summary: e.argsSummary,
          ...(e.plan ? { detail: { view: "plan", items: e.plan } } : {}) });
    runProcess.mockResolvedValue({ run_id: RUN, status: "recorded", ended: "done", entries: recorded });
    render(footer([], RUN, { ...summaryOf(), plan: true }));
    expect(await screen.findByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":4,"total":8}');
    expect(runProcess).toHaveBeenCalledTimes(1);
  });

  it("a stopped turn keeps its unfinished items visible in the line", () => {
    const entries = longTurn().slice(0, 12);
    render(footer(entries));
    const p = planProgress(planView(entries))!;
    expect(p.done).toBeLessThan(p.total);
    expect(screen.getByTestId("pill-plan")).not.toHaveAttribute("data-complete");
  });
});

describe("opened: one line per step", () => {
  const opened = async (entries = noPlan()) => {
    useCardRecords.setState({ records: answeredRecords() });
    runProcess.mockResolvedValue(recordedRun(entries));
    render(<ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer: end }) => <div><ProcessList runId={RUN} live={[]} />{end}</div>}</ConversationStage>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  };

  it("an answered card is a small mark at the end of its step's line, with its words and scope; no row under the step", async () => {
    await opened();
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);
    const marks = screen.getAllByTestId("card-mark");
    expect(marks).toHaveLength(ANSWERED.length);
    const first = marks[0];
    expect(first).toHaveAttribute("aria-label", 'kit.step.approvedWith:{"scope":"once"}');
    expect(first).toHaveAttribute("title", 'kit.step.approvedWith:{"scope":"once"}');
    expect(marks.map((m) => m.dataset.outcome)).toEqual(ANSWERED.map(([, o]) => o));
    expect(marks[2]).toHaveAttribute("aria-label", "kit.step.approvedByPhone");
    expect(marks[1]).toHaveAttribute("aria-label", "kit.step.declined");
    expect(marks[4]).toHaveAttribute("aria-label", "kit.step.expired");
    for (const m of marks) expect(m.closest('[data-testid="process-step"]')!.querySelector('[data-testid="step-tag"], button')).not.toBeNull();
  });

  it("a time only on a step that waited for you, and how long it waited", async () => {
    await opened();
    const waited = screen.getAllByTestId("step-waited");
    expect(waited).toHaveLength(ANSWERED.length);
    expect(waited[0]).toHaveTextContent('process.waitedFor:{"time":"7s"}');
    expect(screen.queryAllByTestId("step-time")).toHaveLength(0);
    const other = screen.getAllByTestId("process-step").filter((s) => !s.querySelector('[data-testid="step-waited"]'));
    expect(other.length).toBeGreaterThan(10);
    for (const s of other) expect(s.textContent).not.toMatch(/\d+\s?s\b/);
  });

  it("a plan turn's steps get the same: the mark and the wait on their lines, once an item is open", async () => {
    await opened(longTurn());
    const items = screen.getAllByTestId("plan-item");
    for (const it of items) { const b = it.querySelector("button"); if (b && !b.disabled) fireEvent.click(b); }
    expect(screen.getAllByTestId("card-mark").length).toBeGreaterThan(0);
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);
    expect(screen.queryAllByTestId("step-time")).toHaveLength(0);
    expect(screen.getAllByTestId("step-waited").length).toBeGreaterThan(0);
  });

  it("after a reload nothing extra is stored: no card records, only the wait stays", () => {
    render(<ProcessList runId={null} live={noPlan()} />);
    expect(screen.queryAllByTestId("card-mark")).toHaveLength(0);
    expect(screen.getAllByTestId("step-waited")).toHaveLength(ANSWERED.length);
  });

  it("a card drawn in the end block keeps its one row there, and its step gets no mark", () => {
    useCardRecords.setState({ records: { "e1": { callId: "e1", seq: 1, title: "Run a command", outcome: "declined", placedAt: "end", turn: 0, conversationId: "c1" } } });
    render(<ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer: end }) => <div><ProcessList runId={null} live={noPlan()} />{end}</div>}</ConversationStage>);
    expect(screen.queryAllByTestId("card-mark")).toHaveLength(0);
    expect(within(screen.getByTestId("cards-end")).getAllByTestId("card-folded")).toHaveLength(1);
  });

  it("'Used the capability X' reads 'server name · tool name'", async () => {
    render(<ProcessList runId={null} live={noPlan()} />);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
    expect(screen.getAllByTestId("process-step").map((s) => s.querySelector('[data-testid="step-title"]')?.textContent)).toContain('process.mcp:{"x":"Notes server · read_data"}');
    expect(listMcpServers).toHaveBeenCalledTimes(1);                       // once, however many steps
  });

  it("the tool alone while the server's name is not known", () => {
    setMcpLabels([]);
    expect(mcpWords("mcp_3__read_data")).toBe("read_data");
    setMcpLabels([{ id: 3, label: "Notes server" }]);
    expect(mcpWords("mcp_3__read_data")).toBe("Notes server · read_data");
    expect(mcpWords("mcp_30__read_data")).toBe("read_data");               // a longer id is not id 3
  });
});

describe("while it runs, a plan turn lists only what is happening", () => {
  function Live() {
    const steps = useArslanStore((s) => s.activitySteps);
    const runId = useArslanStore((s) => s.activeRunId);
    return <LiveActivity steps={steps} startedAt={0} waitingSince={useArslanStore(turnWaitingSince)} runId={runId} />;
  }
  const Stage = ({ children }: { children: React.ReactNode }) => (
    <ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer: end }) => <div>{children}{end}</div>}</ConversationStage>);
  const stepRow = (key: string) => document.querySelector<HTMLElement>(`[data-testid="process-step"][data-step-key="${key}"]`);
  const PLAN = [{ text: "Clean the build", status: "in_progress" }, { text: "Push", status: "pending" }];
  const planned = () => {
    frame({ type: "tool_call", tool: "update_plan", args_summary: "{}", call: 1 });
    frame({ type: "tool_result", tool: "update_plan", ok: true, summary: "", call: 1, plan: PLAN });
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"a"}', call: 2 });
    frame({ type: "tool_result", tool: "read_file", ok: true, summary: "", call: 2 });
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"b"}', call: 3 });
    frame({ type: "tool_result", tool: "read_file", ok: false, summary: "", call: 3 });
  };

  it("the card is its list (done / in progress), nothing under the items, no step counts; only the step running now", () => {
    render(<LiveActivity steps={runningSteps()} startedAt={0} runId={RUN} />);
    expect(screen.getAllByTestId("plan-item")).toHaveLength(8);
    expect(screen.queryAllByTestId("plan-item-steps")).toHaveLength(0);
    expect(screen.queryAllByTestId("plan-steps")).toHaveLength(0);
    const rows = screen.getAllByTestId("process-step");
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute("data-step-key", `${RUN}/call:99`);
    expect(screen.queryAllByTestId("process-note")).toHaveLength(0);       // steps of no item are not listed either
    const items = screen.getAllByTestId("plan-item");
    for (const it of items) expect(it.querySelector("button")).toBeDisabled();   // nothing opens while it runs
  });

  it("between steps (nothing running) the card is shown alone", () => {
    const steps = runningSteps().slice(0, -1);
    render(<LiveActivity steps={steps} startedAt={0} runId={RUN} />);
    expect(screen.getByTestId("plan-card")).toBeTruthy();
    expect(screen.queryAllByTestId("process-step")).toHaveLength(0);
  });

  it("a waiting card keeps its place at its step: hiding the others moves nothing", () => {
    useArslanStore.setState({ activeRunId: RUN });
    vi.useFakeTimers();
    render(<Stage><Live /></Stage>);
    planned();
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 4 });
    frame({ type: "propose_run_command", call_id: "w1", pretty: "git push", reason: "", rules: ["git-push"], options: ["once"], always_label: "git push", perm_kind: "command" });
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"c"}', call: 5 });      // the turn goes on while it waits
    expect(stepRow(`${RUN}/call:2`)).toBeNull();                                                    // earlier steps are not listed
    const at = stepRow(`${RUN}/call:4`)!;
    expect(at.querySelector('[data-waiting-card="w1"]')).not.toBeNull();                            // the card is where it was bound
    expect(within(screen.getByTestId("cards-end")).queryByTestId("runcmd-card")).toBeNull();
    expect(stepRow(`${RUN}/call:5`)).not.toBeNull();                                                // and the running step too
    // still answerable there, behind the same answer guard
    act(() => { vi.advanceTimersByTime(ANSWER_GUARD_MS); });
    fireEvent.click(within(at).getByTestId("runcmd-run"));
    expect(useCardRecords.getState().records.w1.outcome).toBe("approved");
  });

  it("a card with no step of its own still goes to the end block, answerable there", () => {
    useArslanStore.setState({ activeRunId: RUN });
    render(<Stage><Live /></Stage>);
    planned();
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 4 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 5 });               // two running: which asked is not certain
    frame({ type: "propose_run_command", call_id: "w2", pretty: "git push", reason: "", rules: ["git-push"], options: ["once"], always_label: "git push", perm_kind: "command" });
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="w2"]')).not.toBeNull();
  });
});
