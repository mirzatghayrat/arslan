/** 0.1.66-final spec D1, D6: where the window's cards sit and how each ended, kept in the store (cardRecords.ts). A card is bound to
 *  the step running when it arrives only when that is certain; how it ended comes from the answer given here or the server's
 *  `card_resolved`, never from model text. No frame changes. */
import { describe, it, expect, beforeEach } from "vitest";
import { useArslanStore, initialArslanState, recordCardEnd } from "../stores/arslanStore";
import { soleRunningStepKey, stepKeyOf, useCardRecords } from "../stores/cardRecords";

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
const frame = (f: Record<string, unknown>) => useArslanStore.getState().handleFrame(f as never);
const rec = (id: string) => useCardRecords.getState().records[id];
const cmd = (id: string, extra: Record<string, unknown> = {}) => ({ type: "propose_run_command", call_id: id, pretty: "ls", reason: "", ...extra });
const call = () => frame({ type: "tool_call", tool: "run_command", args_summary: "" });
const done = () => frame({ type: "tool_result", tool: "run_command", ok: true, summary: "" });

describe("D1: a card is bound to its step only when that is certain", () => {
  it("the one tool step running: its key, by the index of the tool step in the turn (notes are not steps)", () => {
    call(); done();
    frame({ type: "note", text: "next I will push" });
    call();
    frame(cmd("c1"));
    expect(rec("c1").stepKey).toBe("live/i:1");
    expect(stepKeyOf(useArslanStore.getState().activitySteps, 2, null)).toBe("live/i:1");
  });

  it("every kind of card the window's own turn asks is bound the same way", () => {
    const frames = [
      cmd("k-cmd"),
      { type: "propose_workspace_write", call_id: "k-ws", workspace: "/w", action: "write_file", path: "a" },
      { type: "propose_schedule", call_id: "k-sched", name: "n", when: "every: 60" },
      { type: "propose_action", call_id: "k-act", kind: "app", target: "x", detail: "" },
      { type: "propose_capability", call_id: "k-cap", kind: "authored", name: "s" },
      { type: "propose_enroll_node", call_id: "k-node", name: "m", host: "h", user: "u", fingerprints: [] },
    ];
    for (const f of frames) { useArslanStore.setState(initialArslanState(), true); call(); frame(f); }
    expect(frames.map((f) => rec(f.call_id as string).stepKey)).toEqual(Array(6).fill("live/i:0"));
  });

  it("none running, several running, a background job's card, a sub-session's card: no step (the end of the conversation)", () => {
    frame(cmd("none"));
    call();
    frame(cmd("job", { background: true }));
    frame(cmd("sub", { sub_session: true }));
    call();
    frame(cmd("two"));
    expect(["none", "job", "sub", "two"].map((id) => rec(id).stepKey)).toEqual([undefined, undefined, undefined, undefined]);
    expect(rec("job").background).toBe(true);
    expect(soleRunningStepKey(useArslanStore.getState().activitySteps, null)).toBeNull();
  });

  it("a background job's enrol card is never bound to the turn's running step", () => {
    call();
    frame({ type: "propose_enroll_node", call_id: "job-node", name: "m", host: "h", user: "u", fingerprints: [], background: true });
    expect(rec("job-node").stepKey).toBeUndefined();
    expect(rec("job-node").background).toBe(true);
  });

  it("a yes marks the step 你确认过 by the key the card was bound with, even after the server named the run", () => {
    call(); frame(cmd("early"));                                   // bound before the run had its id: "live/i:0"
    expect(rec("early").stepKey).toBe("live/i:0");
    useArslanStore.setState({ activeRunId: 12 });
    recordCardEnd("early", "approved");
    expect(useArslanStore.getState().activitySteps[0].confirmed).toBe(true);
  });

  it("a card sent again while it waits (a replay) keeps its place and its step", () => {
    call();
    frame(cmd("c1"));
    const seq = rec("c1").seq;
    done(); call();
    frame(cmd("c1"));
    expect(rec("c1")).toMatchObject({ seq, stepKey: "live/i:0" });
  });
});

describe("D6: how a card ended, from the record", () => {
  it("card_resolved records the outcome and who answered; its echo of an answer given here keeps the scope's words", () => {
    frame(cmd("p")); frame(cmd("n")); frame(cmd("x"));
    recordCardEnd("p", "approved", { scopeText: "once words" });
    frame({ type: "card_resolved", call_id: "p", outcome: "approved", by: "mac" });       // the echo of the answer given here
    frame({ type: "card_resolved", call_id: "n", outcome: "approved", by: "phone" });
    frame({ type: "card_resolved", call_id: "x", outcome: "expired" });                    // ran out, or Stop ended its turn (#1308)
    expect(rec("p")).toMatchObject({ outcome: "approved", scopeText: "once words", by: "mac" });
    expect(rec("n")).toMatchObject({ outcome: "approved", by: "phone" });
    expect(rec("x").outcome).toBe("expired");
  });

  it("a card that runs out here is recorded as expired; an id that is no card of this window records nothing", () => {
    frame(cmd("c1"));
    useArslanStore.getState().expireCard("c1");
    expect(rec("c1").outcome).toBe("expired");
    frame({ type: "card_resolved", call_id: "elsewhere", outcome: "approved", by: "phone" });
    expect(rec("elsewhere")).toBeUndefined();
  });

  it("a yes on a card at a step marks that step confirmed (U1's row says it); a No does not", () => {
    call(); frame(cmd("yes"));
    recordCardEnd("yes", "approved");
    expect(useArslanStore.getState().activitySteps[0].confirmed).toBe(true);
    useArslanStore.setState(initialArslanState(), true);
    call(); frame(cmd("no"));
    recordCardEnd("no", "declined");
    expect(useArslanStore.getState().activitySteps[0].confirmed).toBeUndefined();
  });

  it("a card remembers the conversation it was asked in", () => {
    useCardRecords.getState().setConversation("conv-a");
    frame(cmd("c1"));
    useCardRecords.getState().setConversation("conv-b");
    expect(rec("c1").conversationId).toBe("conv-a");
  });

  it("the server's resolution wins over a yes given here: the island's No that won folds as a No, and the step is not confirmed", () => {
    call(); frame(cmd("c1"));
    recordCardEnd("c1", "approved", { scopeText: "once words" });
    expect(useArslanStore.getState().activitySteps[0].confirmed).toBe(true);
    frame({ type: "card_resolved", call_id: "c1", outcome: "declined", by: "island" });
    expect(rec("c1")).toMatchObject({ outcome: "declined", by: "island" });
    expect(rec("c1").scopeText).toBeUndefined();
    expect(useArslanStore.getState().activitySteps[0].confirmed).toBeUndefined();
    recordCardEnd("c1", "approved");                                                       // a late answer here changes nothing
    expect(rec("c1").outcome).toBe("declined");
  });
});

describe("step keys carry their run", () => {
  it("the same first step of two runs has two keys, so an older reply's step never takes a live card", () => {
    useArslanStore.setState({ activeRunId: 7 });
    call(); frame(cmd("c7"));
    expect(rec("c7").stepKey).toBe("7/i:0");
    const steps = useArslanStore.getState().activitySteps;
    expect(stepKeyOf(steps, 0, 6)).not.toBe(rec("c7").stepKey);
    const withSerial = [{ ...steps[0], call: 3 } as never];
    expect(stepKeyOf(withSerial, 0, 7)).toBe("7/call:3");
    expect(stepKeyOf(withSerial, 0, 8)).toBe("8/call:3");                                  // a serial that starts again is another run
  });
});

describe("a card that leaves with no end known here", () => {
  it("a new conversation: its cards are gone (not waiting), and one sent again waits again", () => {
    call(); frame(cmd("c1"));
    useArslanStore.getState().resetForNewConversation();
    expect(rec("c1")).toMatchObject({ gone: true });
    expect(rec("c1").outcome).toBeUndefined();
    frame(cmd("c1"));
    expect(rec("c1").gone).toBe(false);
  });
});
