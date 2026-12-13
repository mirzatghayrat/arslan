/** 0.1.66-final spec D1, D6: where the window's cards sit and how each ended, kept in the store (cardRecords.ts). A card is bound to
 *  the step running when it arrives only when that is certain; how it ended comes from the answer given here or the server's
 *  `card_resolved`, never from model text. No frame changes. */
import { describe, it, expect, beforeEach } from "vitest";
import { useArslanStore, initialArslanState, recordCardEnd } from "../stores/arslanStore";
import { runningStepKey, stepKeyOf, useCardRecords } from "../stores/cardRecords";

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
    expect(rec("c1").stepKey).toBe("i:1");
    expect(stepKeyOf(useArslanStore.getState().activitySteps, 2)).toBe("i:1");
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
    expect(frames.map((f) => rec(f.call_id as string).stepKey)).toEqual(Array(6).fill("i:0"));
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
    expect(runningStepKey(useArslanStore.getState().activitySteps)).toBeNull();
  });

  it("a card sent again while it waits (a replay) keeps its place and its step", () => {
    call();
    frame(cmd("c1"));
    const seq = rec("c1").seq;
    done(); call();
    frame(cmd("c1"));
    expect(rec("c1")).toMatchObject({ seq, stepKey: "i:0" });
  });
});

describe("D6: how a card ended, from the record", () => {
  it("card_resolved records the outcome and who answered; the first end recorded stands", () => {
    frame(cmd("p")); frame(cmd("n")); frame(cmd("x"));
    recordCardEnd("p", "approved", { scopeText: "once words" });
    frame({ type: "card_resolved", call_id: "p", outcome: "approved", by: "mac" });       // the echo of the answer given here
    frame({ type: "card_resolved", call_id: "n", outcome: "approved", by: "phone" });
    frame({ type: "card_resolved", call_id: "x", outcome: "expired" });                    // ran out, or Stop ended its turn (#1308)
    expect(rec("p")).toMatchObject({ outcome: "approved", scopeText: "once words" });
    expect(rec("p").by).toBeUndefined();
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
});
