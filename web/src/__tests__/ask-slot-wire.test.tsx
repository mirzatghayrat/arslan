/** 0.1.61 §A4: whatever a card hands the slot, the slot puts only a scope its frame offered on the wire — the
 *  second wall behind each card's own check (the server checks a third time). The cards are stubs here, so the
 *  test can hand the slot what no real card would. */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, act, cleanup } from "@testing-library/react";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));

type Handlers = { onConfirm: (...args: unknown[]) => void; onCancel: (...args: unknown[]) => void };
const shown = vi.hoisted(() => ({} as Record<string, Handlers>));
/** The choices a stub hands the real `ScopeChoice` (none when empty), or only the stub named `only`. */
const draws = vi.hoisted(() => ({ options: [] as string[], only: "" }));
const stub = vi.hoisted(() => (name: string) => async () => {
  const { ScopeChoice } = await import("../components/kit/askParts");
  return { default: (p: Handlers) => { shown[name] = p;
    return draws.options.length && (!draws.only || draws.only === name) ? <ScopeChoice options={draws.options} value="once" onChange={() => {}} alwaysLabel="x" /> : null; } };
});
vi.mock("../components/RunCommandCard", stub("run"));
vi.mock("../components/WorkspaceWriteCard", stub("write"));
vi.mock("../components/ScheduleGrantCard", stub("schedule"));
vi.mock("../components/ActionApprovalCard", stub("action"));

import AskSlot from "../components/AskSlot";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";

beforeEach(() => useArslanStore.setState(initialArslanState(), true));
afterEach(() => { cleanup(); draws.options = []; draws.only = ""; for (const k of Object.keys(shown)) delete shown[k]; });
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });

// [card, its frame, the frame its yes answers, how that card says yes with a scope]
const CARDS: [string, Record<string, unknown>, string, (scope: string) => void][] = [
  ["the command card", { type: "propose_run_command", call_id: "k", pretty: "ls" }, "confirm_run_command",
    (scope) => shown.run.onConfirm("k", scope)],
  ["the write card", { type: "propose_workspace_write", call_id: "k", workspace: "/w", action: "write_file", path: "a" }, "confirm_workspace_write",
    (scope) => shown.write.onConfirm("k", scope)],
  ["the schedule card", { type: "propose_schedule", call_id: "k", name: "n", when: "every: 60" }, "confirm_schedule",
    (scope) => shown.schedule.onConfirm("k", scope)],
  ["the action card", { type: "propose_action", call_id: "k", kind: "app", target: "x", detail: "" }, "confirm_action",
    (scope) => shown.action.onConfirm(scope)],
];
const OFFER = { options: ["once", "conversation", "always"], always_label: "" };    // Always has no literal scope: it is not offered

describe("the slot sends only a scope the frame offered", () => {
  it.each(CARDS)("%s: a scope it offered and drew goes out as it is", (_name, make, type, say) => {
    draws.options = ["once", "conversation"];
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame({ ...make, ...OFFER });
    act(() => say("conversation"));
    expect(send.mock.calls).toStrictEqual([[{ type, call_id: "k", scope: "conversation" }]]);
  });

  it.each(CARDS)("%s: a scope the frame never listed, or Always with no literal scope, goes out as the first choice", (_name, make, type, say) => {
    for (const hostile of ["forever", "always", "  ", "ONCE"]) {
      const send = vi.fn();
      render(<AskSlot send={send} />);
      frame({ ...make, ...OFFER });
      act(() => say(hostile));
      expect(send.mock.calls, hostile).toStrictEqual([[{ type, call_id: "k", scope: "once" }]]);
      cleanup();
      useArslanStore.setState(initialArslanState(), true);
    }
  });
});

describe("a yes that lasts longer than this time goes out only when its choice was drawn on that card", () => {
  it.each(CARDS)("%s: not drawn, it is this time, whatever order the options come in", (_name, make, type, say) => {
    for (const [drawn, options] of [[[], ["conversation", "once"]], [[], ["once", "conversation"]], [[], ["task", "conversation", "once"]],
                                    [["once", "task"], ["once", "task", "conversation"]]] as [string[], string[]][]) {
      draws.options = drawn;
      const send = vi.fn();
      render(<AskSlot send={send} />);
      frame({ ...make, options, always_label: "" });
      act(() => say("conversation"));
      expect(send.mock.calls, options.join()).toStrictEqual([[{ type, call_id: "k", scope: "once" }]]);
      cleanup();
      useArslanStore.setState(initialArslanState(), true);
    }
  });

  it.each(CARDS)("%s: 'Always' not drawn is this time", (_name, make, type, say) => {
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame({ ...make, options: ["once", "always"], always_label: "x" });
    act(() => say("always"));
    expect(send.mock.calls).toStrictEqual([[{ type, call_id: "k", scope: "once" }]]);
  });

  it.each(CARDS)("%s: a card with one longer choice, which draws no rows, names none: the server takes its narrowest", (_name, make, type, say) => {
    draws.options = ["conversation"];                               // handed over, and one choice alone isn't drawn
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame({ ...make, options: ["conversation"], always_label: "" });
    act(() => say("conversation"));
    expect(send.mock.calls).toStrictEqual([[{ type, call_id: "k" }]]);
  });

  it("what one card drew never counts for another", () => {
    draws.options = ["once", "conversation"];
    draws.only = "schedule";
    const send = vi.fn();
    render(<AskSlot send={send} />);
    frame({ type: "propose_schedule", call_id: "a", name: "n", when: "every: 60", options: ["once", "conversation"] });
    frame({ type: "propose_action", call_id: "k", kind: "app", target: "x", detail: "", options: ["once", "conversation"] });
    act(() => shown.action.onConfirm("conversation"));
    expect(send.mock.calls).toStrictEqual([[{ type: "confirm_action", call_id: "k", scope: "once" }]]);
  });
});

describe("#1266: a write undo can't put back", () => {
  it("reaches the write card marked, and an ordinary write unmarked", () => {
    frame({ type: "propose_workspace_write", call_id: "k", workspace: "/w", action: "write_file", path: "a", no_undo: true });
    render(<AskSlot send={vi.fn()} />);
    expect((shown.write as unknown as { noUndo?: boolean }).noUndo).toBe(true);
    cleanup();
    useArslanStore.setState(initialArslanState(), true);
    frame({ type: "propose_workspace_write", call_id: "j", workspace: "/w", action: "write_file", path: "b" });
    render(<AskSlot send={vi.fn()} />);
    expect((shown.write as unknown as { noUndo?: boolean }).noUndo).toBeUndefined();
  });
});
