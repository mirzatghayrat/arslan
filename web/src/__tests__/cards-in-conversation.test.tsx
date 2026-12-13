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
  if (!shown) return null;
  return <div data-testid="steps">{steps.map((s, i) => s.kind === "note" ? null : (
    <div key={i} data-testid={`step-${stepKeyOf(steps, i)}`}>
      {s.tool}{slot({ stepKey: stepKeyOf(steps, i), tool: s.tool, status: s.status, where: "live" })}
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
    expect(within(screen.getByTestId("step-i:0")).getByTestId("runcmd-card")).toBeInTheDocument();
    expect(endBlock().queryByTestId("runcmd-card")).toBeNull();
  });

  it("a background job's card, and a card while several steps run, have no step: they sit at the end of the conversation", () => {
    render(<Stage />);
    toolCall();
    frame(PUSH("job", { background: true }));
    toolCall();                                                          // two running now: which one asked is not certain
    frame(PUSH("two"));
    expect(screen.getByTestId("step-i:0")).not.toHaveTextContent("git push");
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
    expect(screen.getByTestId("step-i:0").querySelector('[data-waiting-card="p1"]')).not.toBeNull();
    expect(screen.getByTestId("step-i:1").querySelector('[data-waiting-card="p2"]')).not.toBeNull();
  });

  it("moving into the step list counts as moving: 500 ms after it lands at its step nothing answers it", () => {
    const send = vi.fn();
    const { rerender } = render(<Stage send={send} steps={false} />);   // the list is not on screen: the card waits at the end
    toolCall(); frame(PUSH("p1"));
    expect(endBlock().getByTestId("runcmd-card")).toBeInTheDocument();
    settle();
    rerender(<Stage send={send} steps />);                               // the list opens: the card moves to its step
    const run = () => fireEvent.click(within(screen.getByTestId("step-i:0")).getByTestId("runcmd-run"));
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
