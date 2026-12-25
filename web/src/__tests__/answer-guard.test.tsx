/** 0.1.61 §A4 (PR 2b Task 3, fix round 2, F2): one gesture answers one card. For 500 ms after the card on top of the queue changes
 *  (the one before it was answered, resolved elsewhere, ran out or was paged away), nothing answers the new one — not a click on
 *  Allow, on No or on a scope, not ⌘⏎, not Esc — so a double-click or a second key press aimed at the card that just left can never
 *  land, unread, on the one that moved up (a double-click confirmed `echo harmless` AND `rm -rf ~/Documents` in a real browser).
 *  The slot being empty for a moment does not end it: the card that comes up in the gap is held for 500 ms from when it came up
 *  (the next command of the same turn is proposed as soon as the first ran). Final review, I3: a card that comes up where NONE was is
 *  held the same way, however long the slot was empty — the slot opens over the message list whenever a job or a turn asks, not
 *  because of the person's click, so a click aimed at a link or a job's card in the last messages must never land on Run. Only the
 *  same card sent again is no change. Fix round 3: the hold is visible (Allow and No render aria-disabled while it lasts), the
 *  note's Say no goes through it, and the Inbox keeps it too (inbox-guard.test.tsx). A busy card turns its own answers off, never the
 *  pager (card-apply.test.tsx). */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, cleanup, within } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import AskSlot from "../components/AskSlot";
import { AskCard, AskQueue, ANSWER_GUARD_MS } from "../components/kit";
import { AnswerGuardScope, makeAnswerGuard, useQueueGuard, windowGuard, type AnswerGuardState } from "../components/kit/guard";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-10-13T10:00:00Z"));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); });
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
const advance = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const cmd = (id: string, pretty: string, extra: Record<string, unknown> = {}) => ({ type: "propose_run_command", call_id: id, pretty, reason: "",
  options: ["once", "conversation", "always"], always_label: "that command", perm_kind: "command", ...extra });
/** 0.1.66-final D1: every waiting card is on screen; the one in the place the pointer was is the oldest (the next moves up into it). */
const oldest = () => within(document.querySelector<HTMLElement>("[data-waiting-card]")!);
const run = () => fireEvent.click(oldest().getByTestId("runcmd-run"));
const cmdKey = (init: KeyboardEventInit) => fireEvent.keyDown(window, { key: "Enter", ...init });

/** two commands: the harmless one the person means to answer, and the one that moves up behind it */
function twoCommands(send = vi.fn()) {
  render(<AskSlot send={send} />);
  frame(cmd("safe-one", "echo harmless"));
  frame(cmd("danger-two", "rm -rf ~/Documents"));
  advance(ANSWER_GUARD_MS);                                         // safe-one came up where none was: the person has had their 500 ms
  return send;
}

describe("one gesture answers one card", () => {
  it("a double-click on Run answers the first card and never the one that moved up under the pointer", () => {
    const send = twoCommands();
    run();
    run();                                                           // the second click of the double-click: the next card's Run, same place
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "safe-one", scope: "once" }]]);
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["danger-two"]);
    expect(screen.getByTestId("runcmd-card")).toHaveTextContent("rm -rf ~/Documents");        // and it is still there, unanswered
  });

  it("two quick ⌘⏎ answer one card: the second press is not for the card that moved up", () => {
    const send = twoCommands();
    cmdKey({ metaKey: true });
    cmdKey({ metaKey: true });
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "safe-one", scope: "once" }]]);
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["danger-two"]);
  });

  it("a card resolved elsewhere, followed at once by a click, answers nothing: the click was meant for the one that left", () => {
    const send = twoCommands();
    frame({ type: "card_resolved", call_id: "safe-one", outcome: "approved", by: "phone" });
    run();
    cmdKey({ metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).not.toHaveBeenCalled();
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["danger-two"]);
  });

  it("a card that ran out, followed at once by a click, answers nothing either", () => {
    const send = twoCommands();
    act(() => { useArslanStore.getState().expireCard("safe-one"); });
    run();
    expect(send).not.toHaveBeenCalled();
  });

  it("a double-click on the only card does not answer the next one, proposed a moment later, that comes up under the pointer", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("safe-one", "echo harmless"));
    advance(ANSWER_GUARD_MS);
    run();                                                           // the first click of the double-click: the slot is empty now
    advance(120);
    frame(cmd("danger-two", "rm -rf ~/Documents"));                  // the next command of the same turn, proposed as soon as the first one ran
    run();                                                           // the second click, on the card that came up under the pointer
    cmdKey({ metaKey: true });
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "safe-one", scope: "once" }]]);
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["danger-two"]);
    expect(screen.getByTestId("runcmd-card")).toHaveTextContent("rm -rf ~/Documents");
  });

  it("the card that comes up in the gap is held for 500 ms from when it came up — the hold of the one that left no longer ends it early", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("safe-one", "echo harmless"));
    advance(ANSWER_GUARD_MS);
    run();                                                           // t = 0: the card leaves
    advance(300);
    frame(cmd("danger-two", "rm -rf ~/Documents"));                  // t = 300: it came up where none was — held until t = 800
    advance(499);
    run();                                                           // t = 799: still held (and 499 ms after the one that left, which used to end it)
    expect(send).toHaveBeenCalledTimes(1);
    advance(1);
    run();                                                           // t = 800: 500 ms after it came up, and the person has had the time
    expect(send.mock.calls.map(([f]) => f.call_id)).toEqual(["safe-one", "danger-two"]);
  });

  it("a card resolved on the phone leaves the same way: the next to come up within 500 ms is held", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("safe-one", "echo harmless"));
    frame({ type: "card_resolved", call_id: "safe-one", outcome: "approved", by: "phone" });
    advance(100);
    frame(cmd("danger-two", "rm -rf ~/Documents"));                  // it came up where none was: held for 500 ms from now
    run();
    expect(send).not.toHaveBeenCalled();
    advance(499);
    run();
    expect(send).not.toHaveBeenCalled();
    advance(1);
    run();
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("a card that ran out leaves the same way, and a card that comes up right after is held", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("safe-one", "echo harmless"));
    act(() => { useArslanStore.getState().expireCard("safe-one"); });
    frame(cmd("danger-two", "rm -rf ~/Documents"));
    run();
    expect(send).not.toHaveBeenCalled();
  });

  it("500 ms later the next card answers normally; one millisecond short it does not", () => {
    const send = twoCommands();
    run();
    advance(499);
    run();
    expect(send).toHaveBeenCalledTimes(1);                           // 499 ms: still guarded
    advance(1);
    run();
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "safe-one", scope: "once" }],
                                           [{ type: "confirm_run_command", call_id: "danger-two", scope: "once" }]]);
  });

  it("a scope click on the card that moved up is ignored too: Always is not ticked unread", () => {
    twoCommands();
    run();
    fireEvent.click(screen.getByTestId("runcmd-scope-always"));
    expect((screen.getByTestId("runcmd-scope-always") as HTMLInputElement).checked).toBe(false);
    expect((screen.getByTestId("runcmd-scope-once") as HTMLInputElement).checked).toBe(true);
    advance(500);
    fireEvent.click(screen.getByTestId("runcmd-scope-always"));
    expect((screen.getByTestId("runcmd-scope-always") as HTMLInputElement).checked).toBe(true);
  });

  it("a No, by its button or by Esc, aimed at the card that left is not a No to the one that moved up", () => {
    const send = twoCommands();
    run();
    fireEvent.click(screen.getByTestId("runcmd-cancel"));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).toHaveBeenCalledTimes(1);
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["danger-two"]);
    advance(500);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).toHaveBeenLastCalledWith({ type: "cancel_run_command", call_id: "danger-two" });
  });

  it("Esc in the composer right after a note answered a card is not a No to the card that moved up", () => {
    const send = vi.fn();
    render(<><AskSlot send={send} /><input id="chat-message-input" data-testid="composer" /></>);
    frame(cmd("safe-one", "echo harmless"));
    frame(cmd("danger-two", "rm -rf ~/Documents"));
    advance(ANSWER_GUARD_MS);                                        // safe-one came up where none was
    fireEvent.click(oldest().getByTestId("runcmd-note-open"));
    fireEvent.change(oldest().getByTestId("runcmd-note-input"), { target: { value: "no thanks" } });
    fireEvent.click(oldest().getByTestId("runcmd-note-send"));
    expect(screen.getByTestId("composer")).toHaveFocus();
    fireEvent.keyDown(screen.getByTestId("composer"), { key: "Escape" });
    expect(send).toHaveBeenCalledTimes(1);                           // the note's own No, and nothing for danger-two
    advance(500);
    fireEvent.keyDown(screen.getByTestId("composer"), { key: "Escape" });
    expect(send).toHaveBeenLastCalledWith({ type: "cancel_run_command", call_id: "danger-two" });
  });
});

describe("a card that comes up where none was (final review, I3)", () => {
  it("is held for 500 ms too, however long the slot was empty: a click aimed at what was there never lands on it", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    advance(5_000);                                                    // the slot has been empty a long while
    frame(cmd("a", "ls a"));                                           // a job asks, over the message list the person is clicking in
    run();
    cmdKey({ metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(send).not.toHaveBeenCalled();
    advance(ANSWER_GUARD_MS - 1);
    run();
    expect(send).not.toHaveBeenCalled();                               // 499 ms: still held
    advance(1);
    run();
    expect(send).toHaveBeenCalledTimes(1);
    advance(4 * ANSWER_GUARD_MS);                                      // the slot was empty for a long while again
    frame(cmd("b", "ls b"));                                           // and a card comes up where none was: held again
    run();
    expect(send).toHaveBeenCalledTimes(1);
    advance(ANSWER_GUARD_MS);
    run();
    expect(send).toHaveBeenCalledTimes(2);
  });

  it("is shown held from the start, and the hold ends on its own", () => {
    render(<AskSlot send={vi.fn()} />);
    advance(5_000);
    frame(cmd("a", "ls a"));
    for (const b of [screen.getByTestId("runcmd-run"), screen.getByTestId("runcmd-cancel")]) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(ANSWER_GUARD_MS);
    for (const b of [screen.getByTestId("runcmd-run"), screen.getByTestId("runcmd-cancel")]) expect(b).not.toHaveAttribute("aria-disabled");
  });
});

describe("what is not guarded", () => {
  it("0.1.66-final: a card that appears while another waits holds both: a click on either within 500 ms is not for it", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("a", "ls a"));
    advance(5_000);                                                    // a has been there a long while
    frame(cmd("b", "ls b"));                                           // b appears under the pointer
    const second = () => within(document.querySelectorAll<HTMLElement>("[data-waiting-card]")[1]);
    fireEvent.click(second().getByTestId("runcmd-run"));
    run();
    expect(send).not.toHaveBeenCalled();
    advance(500);
    fireEvent.click(second().getByTestId("runcmd-run"));
    expect(send).toHaveBeenCalledWith({ type: "confirm_run_command", call_id: "b", scope: "once" });
  });

  it("the card on top sent again (a replay after a reconnect) is the same card: it does not start the guard again", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("a", "ls a"));
    frame(cmd("b", "ls b"));
    advance(5_000);
    frame(cmd("a", "ls a"));                                           // replayed: it keeps its place, nothing moved
    run();
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_run_command", call_id: "a", scope: "once" }]]);
  });
});

describe("a busy card turns its own answers off, never the pager (G2)", () => {
  const card = (busy: boolean) => (
    <AskCard who="w" title="t" busy={busy} queue={{ index: 0, total: 2, onPrev: vi.fn(), onNext: vi.fn() }}
      onAllow={vi.fn()} onDecline={vi.fn()} />);

  it("while the card's own apply is in flight Allow and No are off, and ‹ and › are not", () => {
    const { rerender } = render(card(true));
    expect(screen.getByTestId("ask-allow")).toBeDisabled();
    expect(screen.getByTestId("ask-decline")).toBeDisabled();
    expect(screen.getByLabelText("kit.previous")).toBeEnabled();
    expect(screen.getByLabelText("kit.next")).toBeEnabled();
    rerender(card(false));
    expect(screen.getByTestId("ask-allow")).toBeEnabled();
    expect(screen.getByTestId("ask-decline")).toBeEnabled();
  });
});

describe("the guard outlives a re-render of whoever holds it", () => {
  it("a re-render of the chat while a card has just left does not make the slot forget it", () => {
    const send = vi.fn();
    const { rerender } = render(<AskSlot send={send} />);
    frame(cmd("a", "ls a"));
    advance(ANSWER_GUARD_MS);                                        // a came up where none was
    run();                                                           // a leaves: the slot is empty
    rerender(<AskSlot send={send} />);                               // the chat re-renders (a streamed token, say)
    frame(cmd("b", "ls b"));
    run();
    expect(send).toHaveBeenCalledTimes(1);                           // b is still held
    advance(ANSWER_GUARD_MS);
    run();
    expect(send).toHaveBeenCalledTimes(2);
  });

  it("a queue on its own (the Inbox's) keeps its guard across a re-render too", () => {
    const answered: string[] = [];
    const ask = (key: string) => ({ key, render: (queue: Parameters<Parameters<typeof AskQueue>[0]["items"][number]["render"]>[0]) => (
      <AskCard who="w" title={key} queue={queue} onAllow={() => answered.push(key)} onDecline={vi.fn()} />) });
    const { rerender } = render(<AskQueue items={[ask("a"), ask("b")]} />);
    rerender(<AskQueue items={[ask("b")]} />);                       // a left: b moved up
    fireEvent.click(screen.getByTestId("ask-allow"));
    expect(answered).toEqual([]);
    advance(ANSWER_GUARD_MS);
    fireEvent.click(screen.getByTestId("ask-allow"));
    expect(answered).toEqual(["b"]);
  });
});

describe("what the guard remembers", () => {
  it("hold() holds answers for 500 ms from now whatever was or was not on top (a card that first comes up over another view), and tells the cards once each way", () => {
    const guard = makeAnswerGuard();
    const told = vi.fn();
    guard.subscribe(told);
    expect(guard.held()).toBe(false);
    guard.hold();
    expect(guard.held()).toBe(true);
    expect(told).toHaveBeenCalledTimes(1);
    advance(499);
    expect(guard.held()).toBe(true);
    advance(2);
    expect(guard.held()).toBe(false);
    expect(told).toHaveBeenCalledTimes(2);
    guard.hold(); advance(300); guard.hold();                        // a second hold moves the end; no stale timer ends it early
    advance(300);
    expect(guard.held()).toBe(true);
    advance(210);
    expect(guard.held()).toBe(false);
    advance(2_000);
    expect(told).toHaveBeenCalledTimes(5);                          // three holds told and two ends: no stale timer tells an end a second time
  });

  it("a card that left holds the next one that comes up — now or in a moment — for 500 ms after it left, and no longer", () => {
    const guard = makeAnswerGuard();
    guard.shown("a");
    expect(guard.held()).toBe(true);                                 // the first card of all came up where none was (final review, I3)
    advance(ANSWER_GUARD_MS);
    expect(guard.held()).toBe(false);
    guard.shown("a");
    expect(guard.held()).toBe(false);                                // the same card again is not a change
    guard.shown("b");                                                // a left: b moved up
    expect(guard.held()).toBe(true);
    advance(499);
    expect(guard.held()).toBe(true);
    advance(1);
    expect(guard.held()).toBe(false);
  });

  it("a card that left and none that came up still holds the one that comes up in the gap — for 500 ms from when it came up", () => {
    const guard = makeAnswerGuard();
    guard.shown("a");
    advance(ANSWER_GUARD_MS);                                        // a's own hold is over
    guard.shown(null);                                               // t = 0: a left, the slot is empty
    expect(guard.held()).toBe(true);                                 // what shares the guard (the Inbox's rows below the queue) moved up under the pointer
    advance(300);
    guard.shown("b");                                                // t = 300: b came up where none was
    expect(guard.held()).toBe(true);
    advance(499);
    expect(guard.held()).toBe(true);                                 // t = 799: past the 500 ms after a left, but not b's own
    advance(1);
    expect(guard.held()).toBe(false);                                // t = 800: 500 ms after b came up
  });

  it("the first card after the slot has been empty a while IS held (final review, I3), and an empty slot staying empty holds nothing", () => {
    const guard = makeAnswerGuard();
    guard.shown("a");
    guard.shown(null);
    advance(ANSWER_GUARD_MS);
    expect(guard.held()).toBe(false);                                // a left 500 ms ago
    guard.shown("b");                                                // b came up where none was
    expect(guard.held()).toBe(true);
    advance(ANSWER_GUARD_MS);
    expect(guard.held()).toBe(false);
    guard.shown(null);                                               // b left: held
    advance(ANSWER_GUARD_MS);
    guard.shown(null);                                               // an empty slot staying empty is not a card leaving, or arriving
    expect(guard.held()).toBe(false);
    guard.shown("c");
    expect(guard.held()).toBe(true);
  });

  it("goes by a clock that never goes back: the system clock set an hour back or an hour on changes nothing", () => {
    const back = makeAnswerGuard();
    back.shown("a");
    back.shown("b");                                                 // a left
    vi.setSystemTime(Date.now() - 3_600_000);                        // the system corrects its clock an hour back
    expect(back.held()).toBe(true);
    advance(499);
    expect(back.held()).toBe(true);
    advance(1);
    expect(back.held()).toBe(false);                                 // 500 ms after a left, not an hour
    const on = makeAnswerGuard();
    on.shown("a");
    on.shown("b");
    vi.setSystemTime(Date.now() + 3_600_000);                        // the Mac wakes with its clock an hour on
    expect(on.held()).toBe(true);                                    // b is still not the person's to answer yet
  });

  it("tells its listeners when a hold starts and when it ends, once each, and stops when they leave", () => {
    const guard = makeAnswerGuard();
    const told = vi.fn();
    const stop = guard.subscribe(told);
    guard.shown("a");
    expect(told).toHaveBeenCalledTimes(1);                           // a came up where none was: the hold starts
    advance(ANSWER_GUARD_MS);
    expect(told).toHaveBeenCalledTimes(2);                           // and ends
    guard.shown("b");
    expect(told).toHaveBeenCalledTimes(3);                           // a left: the hold starts
    advance(499);
    expect(told).toHaveBeenCalledTimes(3);
    advance(1);
    expect(told).toHaveBeenCalledTimes(4);                           // and ends, at 500 ms
    advance(5_000);
    expect(told).toHaveBeenCalledTimes(4);
    stop();
    guard.shown("c");
    advance(500);
    expect(told).toHaveBeenCalledTimes(4);                           // nobody is told once they have left
  });

  it("several lists of cards tell one guard: an empty one says nothing about another's card, which holds when it leaves", () => {
    const guard = makeAnswerGuard(), main = {}, side = {};
    guard.shown("a", main);
    advance(ANSWER_GUARD_MS);
    guard.shown(null, side);
    expect(guard.held(), "an empty list came: no card moved").toBe(false);
    guard.shown(null, main);
    expect(guard.held(), "and a leaving is still one").toBe(true);
  });

  it("a second card leaving moves the end of the hold: one end, 500 ms after the last", () => {
    const guard = makeAnswerGuard();
    const told = vi.fn();
    guard.subscribe(told);
    guard.shown("a");
    guard.shown("b");                                                // t = 0
    advance(300);
    guard.shown("c");                                                // t = 300: the end moves to 800
    told.mockClear();
    advance(499);                                                    // t = 799: the first end (500) has passed, and told nothing
    expect(told).not.toHaveBeenCalled();
    expect(guard.held()).toBe(true);
    advance(1);                                                      // t = 800
    expect(told).toHaveBeenCalledTimes(1);
    expect(guard.held()).toBe(false);
    advance(1_000);                                                  // and told once: the first card's timer did not stay behind to tell again
    expect(told).toHaveBeenCalledTimes(1);
  });

  it("a timer that fires a hair before the clock says the time is up does not end the hold early: the listeners are told when it is over", () => {
    const guard = makeAnswerGuard();
    const told = vi.fn();
    guard.subscribe(told);
    guard.shown("a");
    guard.shown("b");
    told.mockClear();
    const clock = vi.spyOn(performance, "now");
    const base = performance.now();
    clock.mockReturnValue(base + 499.5);                             // the timer fires, the clock says half a millisecond is left
    advance(500);
    expect(told).not.toHaveBeenCalled();
    expect(guard.held()).toBe(true);
    clock.mockReturnValue(base + 501);
    advance(2);                                                      // it waited the hair out
    expect(told).toHaveBeenCalledTimes(1);
    expect(guard.held()).toBe(false);
  });

  it("each card that leaves starts the 500 ms again", () => {
    const guard = makeAnswerGuard();
    guard.shown("a");
    guard.shown("b");
    advance(400);
    guard.shown("c");                                                // b left at t = 400
    advance(400);
    expect(guard.held()).toBe(true);                                 // t = 800: 400 ms after b left
    advance(100);
    expect(guard.held()).toBe(false);
  });
});

describe("the note's Say no goes through the guard like every other door (G3)", () => {
  it("a note sent within 500 ms of its card coming up is not sent, by the button or by ⏎; 500 ms later it is", () => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame(cmd("a", "ls a"));
    advance(5_000);
    frame(cmd("b", "ls b"));                                         // b appears: held for 500 ms
    const b = () => within(document.querySelectorAll<HTMLElement>("[data-waiting-card]")[1]);
    fireEvent.click(b().getByTestId("runcmd-note-open"));
    fireEvent.change(b().getByTestId("runcmd-note-input"), { target: { value: "no thanks" } });
    fireEvent.click(b().getByTestId("runcmd-note-send"));
    fireEvent.keyDown(b().getByTestId("runcmd-note-input"), { key: "Enter" });
    expect(send).not.toHaveBeenCalled();
    expect(useArslanStore.getState().pendingCommands.map((c) => c.callId)).toEqual(["a", "b"]);
    advance(ANSWER_GUARD_MS);
    fireEvent.click(b().getByTestId("runcmd-note-send"));
    expect(send.mock.calls).toStrictEqual([[{ type: "cancel_run_command", call_id: "b", note: "no thanks" }]]);
  });
});

describe("the hold is visible (G4)", () => {
  const buttons = () => [oldest().getByTestId("runcmd-run"), oldest().getByTestId("runcmd-cancel")];

  it("right after a card change Allow and No render disabled, and they come back on their own when the 500 ms are over", () => {
    twoCommands();
    run();                                                           // the first card is answered: the second moves up, held
    for (const b of buttons()) {
      expect(b).toHaveAttribute("aria-disabled", "true");
      expect(b.className).toContain("aria-disabled:opacity-50");     // the disabled style
      expect(b).toBeEnabled();                                       // not natively disabled: it keeps the focus, its click is just ignored
    }
    advance(ANSWER_GUARD_MS - 1);
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(1);
    for (const b of buttons()) expect(b).not.toHaveAttribute("aria-disabled");
  });

  it("a card that comes up in a slot that has been idle renders disabled too, and comes back on its own when the 500 ms are over", () => {
    render(<AskSlot send={vi.fn()} />);
    advance(5_000);
    frame(cmd("a", "ls a"));
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(ANSWER_GUARD_MS - 1);
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(1);
    for (const b of buttons()) expect(b).not.toHaveAttribute("aria-disabled");
  });

  it("the card that comes up in the gap is disabled from the start, until 500 ms after it came up", () => {
    render(<AskSlot send={vi.fn()} />);
    frame(cmd("a", "ls a"));
    advance(ANSWER_GUARD_MS);
    run();                                                           // t = 0: a leaves
    advance(300);
    frame(cmd("b", "ls b"));                                         // t = 300
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(499);                                                    // t = 799
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(1);                                                      // t = 800
    for (const b of buttons()) expect(b).not.toHaveAttribute("aria-disabled");
  });

  it("a card appearing below holds the one already waiting, and shows it", () => {
    render(<AskSlot send={vi.fn()} />);
    frame(cmd("a", "ls a"));
    advance(5_000);
    for (const b of buttons()) expect(b).not.toHaveAttribute("aria-disabled");
    frame(cmd("b", "ls b"));
    for (const b of buttons()) expect(b).toHaveAttribute("aria-disabled", "true");
    advance(ANSWER_GUARD_MS);
    for (const b of buttons()) expect(b).not.toHaveAttribute("aria-disabled");
  });

  it("the kit's own card, outside any queue, is never rendered disabled", () => {
    render(<AskCard who="w" title="t" onAllow={vi.fn()} onDecline={vi.fn()} />);
    expect(screen.getByTestId("ask-allow")).not.toHaveAttribute("aria-disabled");
    expect(screen.getByTestId("ask-decline")).not.toHaveAttribute("aria-disabled");
  });
});

describe("a queue builds no guard of its own when a scope above provides one (G5)", () => {
  function Probe({ build, seen }: { build: () => AnswerGuardState; seen: AnswerGuardState[] }) {
    seen.push(useQueueGuard(build));
    return null;
  }

  it("under a scope: the scope's guard, and nothing built", () => {
    const build = vi.fn(makeAnswerGuard);
    const scope = makeAnswerGuard();
    const seen: AnswerGuardState[] = [];
    const tree = <AnswerGuardScope value={scope}><Probe build={build} seen={seen} /></AnswerGuardScope>;
    const { rerender } = render(tree);
    rerender(tree);
    expect(build).not.toHaveBeenCalled();
    expect(new Set(seen)).toEqual(new Set([scope]));
  });

  it("with no scope: one guard of its own, built once and kept across renders", () => {
    const build = vi.fn(makeAnswerGuard);
    const seen: AnswerGuardState[] = [];
    const { rerender } = render(<Probe build={build} seen={seen} />);
    rerender(<Probe build={build} seen={seen} />);
    rerender(<Probe build={build} seen={seen} />);
    expect(build).toHaveBeenCalledTimes(1);
    expect(new Set(seen).size).toBe(1);
  });
});

describe("a card drawn where nobody provided a guard", () => {
  it("is under the window's: while that holds, no click, Command-Return or Esc answers it, and after it each does", () => {
    const yes = vi.fn(), no = vi.fn();
    render(<AskCard who="Arslan" title="A command" allowLabel="Run" declineLabel="No" onAllow={yes} onDecline={no} />);
    const all = () => {
      fireEvent.click(screen.getByTestId("ask-allow"));
      fireEvent.click(screen.getByTestId("ask-decline"));
      cmdKey({ metaKey: true });
      fireEvent.keyDown(window, { key: "Escape" });
    };
    act(() => { windowGuard.hold(); });
    expect(screen.getByTestId("ask-allow"), "and it shows it").toHaveAttribute("aria-disabled", "true");
    all();
    advance(ANSWER_GUARD_MS - 1); all();
    expect([yes.mock.calls.length, no.mock.calls.length]).toEqual([0, 0]);
    advance(1); all();
    expect([yes.mock.calls.length, no.mock.calls.length]).toEqual([2, 2]);
  });
});
