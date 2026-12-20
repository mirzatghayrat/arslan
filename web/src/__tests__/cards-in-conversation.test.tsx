/** 0.1.66-final spec D (boards "卡 2" 5a and "合 1"): the Mac window's cards live in the conversation. A card asked by the step that is running
 *  is drawn at that step (the slot U1's step rows give it); any other card at the end of the conversation, tagged with where it came
 *  from. Nothing floats above the composer but one line while a waiting card is off screen. After the answer a card folds into one row
 *  that says what was chosen, from the record. And every protection of today's cards holds (MUST NOT REGRESS). */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, cleanup, within } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import ConversationStage from "../components/conversation/ConversationStage";
import LiveActivity, { turnWaitingSince } from "../components/LiveActivity";
import ProcessList, { Timeline, _resetProcessCache, neverRan } from "../components/reply/ProcessList";
import { api } from "../api/client";
import { fromSteps } from "../lib/process";
import { runKeyOf } from "../lib/stepKinds";
import { useCardStepSlot } from "../components/cards/placement";
import { ANSWER_GUARD_MS } from "../components/kit";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { stepKeyOf, useCardRecords } from "../stores/cardRecords";

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
const settle = () => act(() => { vi.advanceTimersByTime(ANSWER_GUARD_MS); });
const state = () => useArslanStore.getState();

/** U1's step rows, as they will call the slot: one row per step, the slot's node under it. */
function Steps({ shown = true }: { shown?: boolean }) {
  const slot = useCardStepSlot();
  const steps = useArslanStore((s) => s.activitySteps);
  const run = useArslanStore((s) => s.activeRunId);
  if (!shown) return null;
  return <div data-testid="steps">{steps.map((s, i) => s.kind === "note" ? null : (
    <div key={i} data-testid={`step-${stepKeyOf(steps, i, run)}`}>
      {s.tool}{slot({ stepKey: stepKeyOf(steps, i, run), tool: s.tool, status: s.status, where: "live" })}
    </div>))}</div>;
}
function Stage({ send = vi.fn(), steps = true }: { send?: (f: Record<string, unknown>) => void; steps?: boolean }) {
  return (
    <ConversationStage send={send} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer }) => <div data-testid="conversation"><Steps shown={steps} />{footer}<input id="chat-message-input" data-testid="composer" /></div>}
    </ConversationStage>
  );
}
const PUSH = (id: string, extra: Record<string, unknown> = {}) => ({ type: "propose_run_command", call_id: id, pretty: "git push origin main",
  reason: "", rules: ["git-push"], options: ["once", "conversation", "always"], always_label: "git push", perm_kind: "command", ...extra });
const toolCall = () => frame({ type: "tool_call", tool: "run_command", args_summary: "" });
const endBlock = () => within(screen.getByTestId("cards-end"));

describe("D1: where a card is drawn", () => {
  it("a card asked by the one step running is drawn at that step, not at the end", () => {
    render(<Stage />);
    toolCall();
    frame(PUSH("p1"));
    expect(within(screen.getByTestId("step-live/i:0")).getByTestId("runcmd-card")).toBeInTheDocument();
    expect(endBlock().queryByTestId("runcmd-card")).toBeNull();
  });

  it("a background job's card, and a card while several steps run, have no step: they sit at the end of the conversation", () => {
    render(<Stage />);
    toolCall();
    frame(PUSH("job", { background: true }));
    toolCall();                                                          // two running now: which one asked is not certain
    frame(PUSH("two"));
    expect(screen.getByTestId("step-live/i:0")).not.toHaveTextContent("git push");
    const end = screen.getByTestId("cards-end");
    expect([...end.querySelectorAll<HTMLElement>("[data-waiting-card]")].map((el) => el.dataset.waitingCard)).toEqual(["job", "two"]);
    expect(within(end.querySelector<HTMLElement>('[data-waiting-card="job"]')!).getByTestId("ask-step-tag")).toHaveTextContent("kit.step.fromJob");
    expect(within(end.querySelector<HTMLElement>('[data-waiting-card="two"]')!).queryByTestId("ask-step-tag")).toBeNull();
  });

  it("several waiting cards each sit at their own step", () => {
    render(<Stage />);
    toolCall(); frame(PUSH("p1"));
    frame({ type: "tool_result", tool: "run_command", ok: true, summary: "" });
    toolCall(); frame(PUSH("p2"));
    expect(screen.getByTestId("step-live/i:0").querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.getByTestId("step-live/i:1").querySelector('[data-waiting-card="p2"]')).not.toBeNull();
  });

  it("moving into the step list counts as moving: 500 ms after it lands at its step nothing answers it", () => {
    const send = vi.fn();
    const { rerender } = render(<Stage send={send} steps={false} />);   // the list is not on screen: the card waits at the end
    toolCall(); frame(PUSH("p1"));
    expect(endBlock().getByTestId("runcmd-card")).toBeInTheDocument();
    settle();
    rerender(<Stage send={send} steps />);                               // the list opens: the card moves to its step
    const run = () => fireEvent.click(within(screen.getByTestId("step-live/i:0")).getByTestId("runcmd-run"));
    run();
    expect(send).not.toHaveBeenCalled();
    settle();
    run();
    expect(send).toHaveBeenCalledWith({ type: "confirm_run_command", call_id: "p1", scope: "once" });
  });
});

describe("MUST NOT REGRESS in the conversation", () => {
  it("⌘⏎ and esc act on the oldest waiting card only, wherever each sits", () => {
    const send = vi.fn();
    render(<Stage send={send} />);
    frame(PUSH("end", { background: true }));                            // the oldest, at the end
    toolCall(); frame(PUSH("step"));                                     // the newer, at its step (drawn above it)
    settle();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send.mock.calls).toStrictEqual([[{ type: "cancel_run_command", call_id: "end" }]]);
    settle();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(send.mock.calls.at(-1)).toStrictEqual([{ type: "confirm_run_command", call_id: "step", scope: "once" }]);
  });

  it("an answer from the phone closes the window's card; Stop (expired) closes the turn's cards", () => {
    render(<Stage />);
    toolCall(); frame(PUSH("p1"));
    frame(PUSH("j1", { background: true }));
    frame({ type: "card_resolved", call_id: "p1", outcome: "approved", by: "phone" });
    frame({ type: "card_resolved", call_id: "j1", outcome: "expired" });
    expect(screen.queryByTestId("runcmd-card")).toBeNull();
    expect(state().pendingCommands).toEqual([]);
  });

  it("nothing floats above the composer while every waiting card is on screen", () => {
    render(<Stage />);
    frame(PUSH("p1"));
    expect(screen.queryByTestId("cards-waiting-jump")).toBeNull();
    expect(screen.getByTestId("cards-end")).toContainElement(screen.getByTestId("runcmd-card"));
  });
});

describe("D2: a waiting card off screen", () => {
  it("one line says how many wait off screen; a click scrolls to the oldest", () => {
    const observed: Element[] = [];
    let report: (entries: { target: Element; isIntersecting: boolean }[]) => void = () => {};
    vi.stubGlobal("IntersectionObserver", class {
      constructor(cb: typeof report) { report = cb; }
      observe(el: Element) { observed.push(el); }
      disconnect() {}
    });
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    render(<Stage />);
    frame(PUSH("a")); frame(PUSH("b", { background: true }));
    act(() => { report(observed.map((target) => ({ target, isIntersecting: false }))); });
    const jump = screen.getByTestId("cards-waiting-jump");
    expect(jump).toHaveTextContent('kit.step.waiting:{"count":2}');
    fireEvent.click(jump);
    expect(scrolled).toHaveBeenCalledTimes(1);
    expect((scrolled.mock.contexts[0] as HTMLElement).dataset.waitingCard).toBe("a");
    act(() => { report(observed.map((target) => ({ target, isIntersecting: true }))); });
    expect(screen.queryByTestId("cards-waiting-jump")).toBeNull();
  });
});

describe("D6: after the answer the card folds into one row, from the record", () => {
  it("says what was chosen here, what the phone did, a No, and a card that ran out", () => {
    const send = vi.fn();
    render(<Stage send={send} />);
    frame(PUSH("here")); frame(PUSH("phone")); frame(PUSH("no")); frame(PUSH("late"));
    settle();
    const card = (id: string) => within(document.querySelector<HTMLElement>(`[data-waiting-card="${id}"]`)!);
    fireEvent.click(card("here").getByTestId("runcmd-scope-conversation"));
    fireEvent.click(card("here").getByTestId("runcmd-run"));
    frame({ type: "card_resolved", call_id: "phone", outcome: "approved", by: "phone" });
    frame({ type: "card_resolved", call_id: "no", outcome: "declined", by: "mac" });
    frame({ type: "card_resolved", call_id: "late", outcome: "expired" });
    const rows = screen.getAllByTestId("card-folded");
    expect(rows.map((r) => r.dataset.call)).toEqual(["here", "phone", "no", "late"]);
    expect(rows.map((r) => within(r).getByTestId("card-folded-result").textContent)).toEqual([
      'kit.step.approvedWith:{"scope":"kit.step.scope.conversationFor:{\\"label\\":\\"git push\\"}"}',
      "kit.step.approvedByPhone", "kit.step.declined", "kit.step.expired"]);
    expect(rows[0]).toHaveTextContent("git push");                       // the title it had, as drawn
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "here", scope: "conversation" }]]);
  });

  it("a yes on a card at a step marks the step confirmed, for its row to say so; the end block keeps no row for it", () => {
    render(<Stage />);
    toolCall(); frame(PUSH("p1"));
    settle();
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(state().activitySteps[0].confirmed).toBe(true);
    expect(useCardRecords.getState().records.p1).toMatchObject({ outcome: "approved", scopeText: "kit.step.scope.once", placedAt: "step" });
    expect(screen.queryByTestId("card-folded")).toBeNull();
  });
});

describe("review P1/P2: a card is answered only where it is seen, and holds when it moves", () => {
  const rect = (top: number, height = 120) => ({ top, bottom: top + height, left: 0, right: 600, width: 600, height, x: 0, y: top, toJSON: () => ({}) });
  const placeAt = (callId: string, top: () => number) => {
    const el = document.querySelector<HTMLElement>(`[data-waiting-card="${callId}"]`)!;
    el.getBoundingClientRect = () => rect(top()) as DOMRect;
    return el;
  };

  it("⌘⏎ / esc on an oldest card not wholly on screen scroll it into view and answer nothing; seen, after the hold, they answer", () => {
    const send = vi.fn();
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    render(<Stage send={send} />);
    toolCall(); frame(PUSH("p1"));
    let top = window.innerHeight - 40;                                    // its lower part is below the window
    placeAt("p1", () => top);
    settle();
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(send).not.toHaveBeenCalled();
    expect(scrolled).toHaveBeenCalled();
    top = 100;                                                            // now wholly in view (it moved: held again)
    act(() => { vi.advanceTimersByTime(50); });
    settle();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).toHaveBeenCalledWith({ type: "cancel_run_command", call_id: "p1" });
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("the key hints are drawn on the oldest card only", () => {
    render(<Stage />);
    frame(PUSH("end", { background: true }));
    toolCall(); frame(PUSH("step"));
    const card = (id: string) => within(document.querySelector<HTMLElement>(`[data-waiting-card="${id}"]`)!);
    expect(card("end").getByTestId("runcmd-cancel")).toHaveTextContent("esc");
    expect(card("step").getByTestId("runcmd-cancel")).not.toHaveTextContent("esc");
  });

  it("a card pushed down by what streams in above it is held for 500 ms, as one that moved up the list", () => {
    const send = vi.fn();
    render(<Stage send={send} />);
    toolCall(); frame(PUSH("p1"));
    let top = 200;
    placeAt("p1", () => top);
    act(() => { vi.advanceTimersByTime(50); });                            // a few frames: it stays put
    settle();
    top = 260;                                                            // a reply streams in above it
    act(() => { vi.advanceTimersByTime(50); });
    const run = () => fireEvent.click(within(screen.getByTestId("step-live/i:0")).getByTestId("runcmd-run"));
    run();
    expect(send).not.toHaveBeenCalled();
    settle();
    run();
    expect(send).toHaveBeenCalledWith({ type: "confirm_run_command", call_id: "p1", scope: "once" });
  });

  it("the off-screen line looks again at a card mounted somewhere else", () => {
    const observed: Element[] = [];
    vi.stubGlobal("IntersectionObserver", class { observe(el: Element) { observed.push(el); } disconnect() {} });
    const { rerender } = render(<Stage steps={false} />);
    toolCall(); frame(PUSH("p1"));
    const first = document.querySelector('[data-waiting-card="p1"]');
    expect(observed).toContain(first);
    rerender(<Stage steps />);                                            // it moves to its step: a new element
    const second = document.querySelector('[data-waiting-card="p1"]');
    expect(second).not.toBe(first);
    expect(observed).toContain(second);
  });

  it("a card drawn at no size (collapsed) is not seen: a key answers nothing and brings it into view", () => {
    const send = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    render(<Stage send={send} />);
    toolCall(); frame(PUSH("p1"));
    const el = document.querySelector<HTMLElement>('[data-waiting-card="p1"]')!;
    el.getBoundingClientRect = () => ({ top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    settle();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).not.toHaveBeenCalled();
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });
});

describe("an enrol card's end is recorded as it ended", () => {
  const ENROL = { type: "propose_enroll_node", call_id: "n1", name: "mini", host: "10.0.0.2", user: "me", fingerprints: ["SHA256:abc"] };

  it("No on an enrol card folds as a No and never marks its step confirmed", () => {
    render(<Stage />);
    toolCall(); frame(ENROL);
    settle();
    fireEvent.click(within(screen.getByTestId("step-live/i:0")).getByTestId("enroll-cancel"));
    expect(useCardRecords.getState().records.n1.outcome).toBe("declined");
    expect(state().activitySteps[0].confirmed).toBeFalsy();
  });

  it("a background job's enrol card sits at the end with the 'from a job' tag", () => {
    render(<Stage />);
    toolCall(); frame({ ...ENROL, call_id: "jn", background: true });
    const card = screen.getByTestId("cards-end").querySelector<HTMLElement>('[data-waiting-card="jn"]')!;
    expect(within(card).getByTestId("ask-step-tag")).toHaveTextContent("kit.step.fromJob");
  });

  it("an enrol card hidden while it works no longer waits at its step (it may then fail with nowhere to show it)", () => {
    render(<Stage />);
    toolCall(); frame(ENROL);
    act(() => { useArslanStore.getState().beginCardApply("n1"); });
    settle();
    fireEvent.click(screen.getByTestId("enroll-hide"));
    expect(useCardRecords.getState().records.n1).toMatchObject({ gone: true });
    expect(screen.queryByTestId("card-step-host")).toBeNull();
  });
});

describe("wired to U1's rows: the running block and an opened list", () => {
  /** What OrchestratorChat draws while a turn runs (TurnActivity), and, when `list`, the turn's opened list (U1's Timeline). */
  function Turn({ list }: { list: boolean }) {
    const steps = useArslanStore((s) => s.activitySteps);
    const runId = useArslanStore((s) => s.activeRunId);
    const waitingSince = useArslanStore(turnWaitingSince);
    return list ? <Timeline entries={fromSteps(steps)} runKey={runKeyOf(runId)} />
      : <LiveActivity steps={steps} startedAt={0} waitingSince={waitingSince} runId={runId} />;
  }
  function Real({ send = vi.fn(), list = false, shown = true }: { send?: (f: Record<string, unknown>) => void; list?: boolean; shown?: boolean }) {
    return (
      <ConversationStage send={send} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
        {({ footer }) => <div>{shown ? <Turn list={list} /> : null}{footer}</div>}
      </ConversationStage>
    );
  }
  const row = (key: string) => document.querySelector<HTMLElement>(`[data-testid="process-step"][data-step-key="${key}"]`);

  it("合 1: a card asked by the running step sits at that step in the running block's waiting rail; after a yes its step says 你确认过", () => {
    const send = vi.fn();
    useArslanStore.setState({ activeRunId: 12 });
    render(<Real send={send} />);
    frame({ type: "tool_call", tool: "read_file", args_summary: "{}", call: 1 });
    frame({ type: "tool_result", tool: "read_file", ok: true, summary: "", call: 1 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 2 });
    frame(PUSH("p1"));
    expect(screen.getByTestId("live-activity")).toHaveAttribute("data-state", "waiting");
    expect(row("12/call:2")!.querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(row("12/call:2")!.querySelector("[data-dot]")).toHaveAttribute("data-dot", "card");
    expect(screen.getByTestId("cards-end").querySelector("[data-waiting-card]")).toBeNull();
    settle();
    fireEvent.click(within(row("12/call:2")!).getByTestId("runcmd-run"));
    expect(send).toHaveBeenCalledWith({ type: "confirm_run_command", call_id: "p1", scope: "once" });
    frame({ type: "tool_result", tool: "run_command", ok: true, summary: "", call: 2 });
    expect(state().activitySteps[1].confirmed).toBe(true);
    expect(screen.getAllByTestId("live-line").at(-1)).toHaveTextContent("process.ra_tagConfirmed");
  });

  it("in the turn's opened list the card sits at its step; when the list closes it goes to the end block, never a hidden place", () => {
    useArslanStore.setState({ activeRunId: 12 });
    const { rerender } = render(<Real list />);
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 4 });
    frame(PUSH("p1"));
    expect(row("12/call:4")!.querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    rerender(<Real list shown={false} />);
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.queryByTestId("card-step-host")).toBeNull();
  });

  it("never at a wrong step: with two steps running the card waits at the end; an older run's row with the same serial never takes it", () => {
    useArslanStore.setState({ activeRunId: 12 });
    render(<Real />);
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 1 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 2 });
    frame(PUSH("two"));
    expect(document.querySelectorAll('[data-testid="process-step"] [data-waiting-card]')).toHaveLength(0);
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="two"]')).not.toBeNull();
    cleanup();
    useArslanStore.setState(initialArslanState(), true);
    useArslanStore.setState({ activeRunId: 13 });
    render(<ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer }) => <div><Timeline entries={fromSteps([{ tool: "run_command", argsSummary: "{}", status: "running", call: 1 }])} runKey={runKeyOf(12)} />{footer}</div>}
    </ConversationStage>);
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 1 });
    frame(PUSH("p13"));
    expect(row("12/call:1")!.querySelector("[data-waiting-card]")).toBeNull();
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="p13"]')).not.toBeNull();
  });
});

describe("a turn that keeps a plan: the card sits at its step there too (audit of #1338, U1 follow-up)", () => {
  const PLAN = [{ text: "Clean the build", status: "in_progress" }, { text: "Push", status: "pending" }];
  const planned = () => {
    frame({ type: "tool_call", tool: "update_plan", args_summary: "{}", call: 1 });
    frame({ type: "tool_result", tool: "update_plan", ok: true, summary: "", call: 1, plan: PLAN });
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"a"}', call: 2 });
    frame({ type: "tool_result", tool: "read_file", ok: true, summary: "", call: 2 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 3 });
    frame(PUSH("p1"));
  };
  const row = (key: string) => document.querySelector<HTMLElement>(`[data-testid="process-step"][data-step-key="${key}"]`);
  function Stage({ children }: { children: React.ReactNode }) {
    return <ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer }) => <div>{children}{footer}</div>}</ConversationStage>;
  }
  function Live() {
    const steps = useArslanStore((s) => s.activitySteps);
    const runId = useArslanStore((s) => s.activeRunId);
    return <LiveActivity steps={steps} startedAt={0} waitingSince={useArslanStore(turnWaitingSince)} runId={runId} />;
  }

  it("live: inside the plan item in progress, at the running command, keyed by the run", () => {
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><Live /></Stage>);
    planned();
    expect(screen.getByTestId("plan-card")).toBeInTheDocument();
    expect(row("12/call:3")!.querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.getByTestId("cards-end").querySelector("[data-waiting-card]")).toBeNull();
  });

  it("opened list of the recorded run: the same key, so the card sits at its step there, not at the end", async () => {
    _resetProcessCache();
    vi.spyOn(api, "runProcess").mockResolvedValue({ run_id: 12, status: "recording", entries: [
      { kind: "tool", tool: "update_plan", ok: true, call: 1, args_summary: "{}", detail: { view: "plan", items: PLAN } },
      { kind: "tool", tool: "read_file", ok: true, call: 2, args_summary: '{"path":"a"}' },
      { kind: "tool", tool: "run_command", ok: true, call: 3, args_summary: "{}" },
    ] } as never);
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><ProcessList runId={12} live={[]} /></Stage>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    planned();
    expect(screen.getByTestId("plan-card")).toBeInTheDocument();
    expect(row("12/call:3")!.querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.getByTestId("cards-end").querySelector("[data-waiting-card]")).toBeNull();
  });

  it("a card at a step inside a finished, folded plan item waits at the end, then moves to its step when the item opens", async () => {
    _resetProcessCache();
    vi.spyOn(api, "runProcess").mockResolvedValue({ run_id: 12, status: "recording", entries: [
      { kind: "tool", tool: "update_plan", ok: true, call: 1, args_summary: "{}", detail: { view: "plan", items: [
        { text: "Clean the build", status: "in_progress" }, { text: "Push", status: "pending" }] } },
      { kind: "tool", tool: "run_command", ok: true, call: 2, args_summary: "{}" },
      { kind: "tool", tool: "update_plan", ok: true, call: 3, args_summary: "{}", detail: { view: "plan", items: [
        { text: "Clean the build", status: "done" }, { text: "Push", status: "in_progress" }] } },
      { kind: "tool", tool: "read_file", ok: true, call: 4, args_summary: '{"path":"a"}' },
    ] } as never);
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><ProcessList runId={12} live={[]} /></Stage>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 2 });
    frame(PUSH("p1"));
    expect(row("12/call:2")).toBeNull();                                          // its item is folded
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    const item = screen.getAllByTestId("plan-item").find((el) => el.dataset.status === "done")!;
    fireEvent.click(item.querySelector("button")!);
    expect(row("12/call:2")!.querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.getByTestId("cards-end").querySelector('[data-waiting-card="p1"]')).toBeNull();
  });

  it("a card answered in the end block (its item was folded) keeps its one row there when the item opens", async () => {
    _resetProcessCache();
    vi.spyOn(api, "runProcess").mockResolvedValue({ run_id: 12, status: "recording", entries: [
      { kind: "tool", tool: "update_plan", ok: true, call: 1, args_summary: "{}", detail: { view: "plan", items: [
        { text: "Clean the build", status: "in_progress" }, { text: "Push", status: "pending" }] } },
      { kind: "tool", tool: "run_command", ok: true, call: 2, args_summary: "{}" },
      { kind: "tool", tool: "update_plan", ok: true, call: 3, args_summary: "{}", detail: { view: "plan", items: [
        { text: "Clean the build", status: "done" }, { text: "Push", status: "in_progress" }] } },
    ] } as never);
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><ProcessList runId={12} live={[]} /></Stage>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 2 });
    frame(PUSH("endp"));
    frame({ type: "card_resolved", call_id: "endp", outcome: "declined", by: "mac" });
    expect(useCardRecords.getState().records.endp.placedAt).toBe("end");
    const item = screen.getAllByTestId("plan-item").find((el) => el.dataset.status === "done")!;
    fireEvent.click(item.querySelector("button")!);
    expect(row("12/call:2")).not.toBeNull();
    expect(screen.getAllByTestId("card-folded")).toHaveLength(1);
    expect(within(row("12/call:2")!).queryByTestId("card-folded")).toBeNull();
  });

  // Audit of #1346 (P2): a card answered at its step in a plan turn leaves its folded row there, for every outcome, live and
  // in the opened list, after the turn moved on (one more step), and after the approved command then failed.
  const ANSWERS: [string, (id: string) => void, string, boolean?][] = [
    ["approved here", (id) => { settle(); fireEvent.click(within(row("12/call:3")!).getByTestId("runcmd-run")); void id; },
      'kit.step.approvedWith:{"scope":"kit.step.scope.once"}'],
    ["approved here, then the command failed", (id) => { settle(); fireEvent.click(within(row("12/call:3")!).getByTestId("runcmd-run")); void id; },
      'kit.step.approvedWith:{"scope":"kit.step.scope.once"}', true],
    ["approved on the phone", (id) => frame({ type: "card_resolved", call_id: id, outcome: "approved", by: "phone" }), "kit.step.approvedByPhone"],
    ["declined", (id) => frame({ type: "card_resolved", call_id: id, outcome: "declined", by: "mac" }), "kit.step.declined"],
    ["expired", (id) => frame({ type: "card_resolved", call_id: id, outcome: "expired" }), "kit.step.expired"],
  ];
  it.each(ANSWERS)("%s: the step keeps the answer's folded row, live and in the opened list", async (_name, answer, words, fails) => {
    const id = `ans-${_name.replace(/\W+/g, "-")}`;
    useArslanStore.setState({ activeRunId: 12 });
    const { rerender } = render(<Stage><Live /></Stage>);
    frame({ type: "tool_call", tool: "update_plan", args_summary: "{}", call: 1 });
    frame({ type: "tool_result", tool: "update_plan", ok: true, summary: "", call: 1, plan: PLAN });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 3 });
    frame(PUSH(id));
    expect(row("12/call:3")!.querySelector("[data-mark=card]")).not.toBeNull();       // the rail's amber ring while it waits
    answer(id);
    const live = row("12/call:3")!;                                                  // still the step running: its line is drawn
    expect(live.querySelector("[data-mark=card]")).toBeNull();
    expect(within(live).getByTestId("card-mark")).toHaveAttribute("aria-label", words);      // a mark on the step's line
    frame({ type: "tool_result", tool: "run_command", ok: !fails, summary: "", call: 3 });
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"a"}', call: 4 });   // the turn moves on
    expect(row("12/call:3")).toBeNull();                                             // a running plan turn lists only the step running now
    expect(row("12/call:4")).not.toBeNull();
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);                  // no folded row under it, none in the end block
    _resetProcessCache();
    vi.spyOn(api, "runProcess").mockResolvedValue({ run_id: 12, status: "recorded", entries: [
      { kind: "tool", tool: "update_plan", ok: true, call: 1, args_summary: "{}", detail: { view: "plan", items: PLAN } },
      { kind: "tool", tool: "run_command", ok: !fails, call: 3, args_summary: "{}" },
      { kind: "tool", tool: "read_file", ok: true, call: 4, args_summary: '{"path":"a"}' },
    ] } as never);
    rerender(<Stage><ProcessList runId={12} live={[]} /></Stage>);
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(within(row("12/call:3")!).getByTestId("card-mark")).toHaveAttribute("aria-label", words);
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);
  });
});

describe("a plain turn's step keeps the answered card's folded row (owner 12-14 wording, U1 follow-up)", () => {
  const row = (key: string) => document.querySelector<HTMLElement>(`[data-testid="process-step"][data-step-key="${key}"]`);
  function List() {
    const steps = useArslanStore((s) => s.activitySteps);
    const runId = useArslanStore((s) => s.activeRunId);
    return <Timeline entries={fromSteps(steps)} runKey={runKeyOf(runId)} />;
  }
  function Stage({ children }: { children: React.ReactNode }) {
    return <ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
      {({ footer }) => <div>{children}{footer}</div>}</ConversationStage>;
  }
  type Outcome = "approved here" | "approved on the phone" | "declined" | "declined on the phone" | "expired";
  const WORDS: Record<Outcome, string> = {
    "approved here": 'kit.step.approvedWith:{"scope":"kit.step.scope.once"}', "approved on the phone": "kit.step.approvedByPhone",
    declined: "kit.step.declined", "declined on the phone": "kit.step.declinedByPhone", expired: "kit.step.expired",
  };
  const answer = (outcome: Outcome, id: string) => {
    if (outcome === "approved here") {
      settle();
      fireEvent.click(within(document.querySelector<HTMLElement>(`[data-waiting-card="${id}"]`)!).getByTestId("runcmd-run"));
    } else {
      frame({ type: "card_resolved", call_id: id, outcome: outcome.startsWith("approved") ? "approved" : outcome.startsWith("declined") ? "declined" : "expired",
        ...(outcome.endsWith("phone") ? { by: "phone" } : outcome === "declined" ? { by: "mac" } : {}) });
    }
  };
  /** How the step ended: it ran and worked, it ran and failed (an exit code), or it never ran (no exit code). */
  type End = "ran ok" | "ran and failed" | "never ran";
  const end = (how: End) => frame({ type: "tool_result", tool: "run_command", ok: how === "ran ok", summary: "", call: 3,
    ...(how === "never ran" ? {} : { exit_code: how === "ran ok" ? 0 : 1 }) });
  const turn = (ids: string[], outcomes: Outcome[], how: End) => {
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><List /></Stage>);
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"a"}', call: 2 });
    frame({ type: "tool_result", tool: "read_file", ok: true, summary: "", call: 2 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 3 });
    ids.forEach((id, k) => {
      frame(PUSH(id, k ? { network: true } : {}));
      expect(within(row("12/call:3")!).queryAllByTestId("card-mark")).toHaveLength(k);   // a waiting card has no mark
      answer(outcomes[k], id);
    });
    end(how);
    frame({ type: "tool_call", tool: "read_file", args_summary: '{"path":"b"}', call: 4 });   // the turn moves on
    return row("12/call:3")!;
  };
  const tagOf = (step: HTMLElement) => within(step).getByTestId("step-tag").textContent ?? "";   // marks are icons: no text

  // The audit's single-card matrix: every outcome with every way the step can end. The tag never repeats the yes; it hides
  // "没成" only when the step never ran and the card was not a yes; a step that ran and failed always says so; the dot
  // follows the step's own status.
  const OUTCOMES: Outcome[] = ["approved here", "approved on the phone", "declined", "declined on the phone", "expired"];
  const ENDS: End[] = ["ran ok", "ran and failed", "never ran"];
  it.each(OUTCOMES.flatMap((o) => ENDS.map((e) => [o, e] as const)))("%s, step %s: one row at the step, and a tag that agrees", (outcome, how) => {
    const id = `one-${outcome}-${how}`.replace(/\W+/g, "-");
    const step = turn([id], [outcome], how);
    expect(within(step).getAllByTestId("card-mark").map((r) => r.getAttribute("aria-label"))).toEqual([WORDS[outcome]]);
    expect(within(step).getByTestId("card-mark")).toHaveAttribute("title", WORDS[outcome]);   // the full words on hover too
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);                  // a mark, not a row: nothing under the step or in the end block
    const tag = tagOf(step);
    expect(tag).not.toContain("process.ra_tagConfirmed");
    expect(tag).not.toContain("process.stepRefused");
    const hidden = how === "never ran" && !outcome.startsWith("approved");
    expect(tag).toBe(how === "ran ok" || hidden ? "" : "process.ra_tagFailed");
    expect(step).toHaveAttribute("data-state", how === "ran ok" ? "ok" : "error");
  });

  // Two cards ending at one step (a command's own card, then a site's card it asked for while it ran): each keeps its own
  // row, in order, once.
  const TWO: [Outcome, Outcome, End][] = [
    ["approved here", "approved on the phone", "ran ok"],
    ["approved here", "declined", "ran and failed"],
    ["declined on the phone", "expired", "never ran"],
    ["approved on the phone", "expired", "ran and failed"],
  ];
  it.each(TWO)("two cards (%s, then %s), step %s: both rows, in order", (first, second, how) => {
    const ids = [`a-${first}-${second}`, `b-${first}-${second}`].map((x) => x.replace(/\W+/g, "-"));
    const step = turn(ids, [first, second], how);
    expect(within(step).getAllByTestId("card-mark").map((r) => r.dataset.call)).toEqual(ids);
    expect(within(step).getAllByTestId("card-mark").map((r) => r.getAttribute("aria-label"))).toEqual([WORDS[first], WORDS[second]]);
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);
    expect(tagOf(step)).toBe(how === "ran and failed" ? "process.ra_tagFailed" : "");
  });

  it("a step the sandbox stopped keeps its sandbox tag beside the card's row", () => {
    useArslanStore.setState({ activeRunId: 12 });
    render(<Stage><List /></Stage>);
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 3 });
    frame(PUSH("walled"));
    answer("approved here", "walled");
    frame({ type: "tool_result", tool: "run_command", ok: false, summary: "", call: 3, exit_code: 1, sandbox_denied: true });
    const step = row("12/call:3")!;
    expect(tagOf(step)).toBe("process.ra_tagSandbox");
    expect(within(step).getByTestId("card-mark")).toHaveAttribute("aria-label", WORDS["approved here"]);
    expect(step).toHaveAttribute("data-state", "sandbox");
  });

  it("after a reload (no card records) a step reads as before: its recorded tags, no row", () => {
    render(<Stage><Timeline runKey="12" entries={[
      { kind: "tool", tool: "run_command", status: "ok", call: 3, waitMs: 4000, argsSummary: "{}", detail: { view: "command", command: "git push", exit_code: 0 } },
      { kind: "tool", tool: "run_command", status: "error", call: 5, refused: "declined", argsSummary: "{}", detail: { view: "command", command: "rm -rf x" } },
    ]} /></Stage>);
    expect(screen.queryAllByTestId("card-folded")).toHaveLength(0);
    expect(screen.queryAllByTestId("card-mark")).toHaveLength(0);
    expect(tagOf(row("12/call:3")!)).toBe('process.waitedFor:{"time":"4s"}process.ra_tagConfirmed');   // only the wait is kept
    expect(tagOf(row("12/call:5")!)).toBe("process.stepRefused");
  });

  it("the proof a step never ran: refused (RL1), or a command with no exit code; never another tool", () => {
    const entry = (exit: number | undefined) => ({ kind: "tool" as const, tool: "run_command", status: "error" as const, call: 3,
      argsSummary: "{}", detail: { view: "command", command: "git push", ...(exit === undefined ? {} : { exit_code: exit }) } });
    expect(neverRan(entry(undefined))).toBe(true);
    expect(neverRan(entry(1))).toBe(false);
    expect(neverRan(entry(0))).toBe(false);
    expect(neverRan({ ...entry(1), refused: "declined" })).toBe(true);
    expect(neverRan({ kind: "tool", tool: "run_command", status: "error", argsSummary: "{}", exitCode: 1 })).toBe(false);   // live
    expect(neverRan({ kind: "tool", tool: "run_command", status: "error", argsSummary: "{}" })).toBe(true);
    expect(neverRan({ kind: "tool", tool: "web_search", status: "error", argsSummary: "{}" })).toBe(false);   // no proof: it may have run
  });
});
