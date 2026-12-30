// #1260: what a turn that was cut short had said and done stays, live and after a reload (`turn_stopped` on the question's
// history row, from its run), once and in its place.
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import OrchestratorChat from "../components/OrchestratorChat";
import SideChatTab from "../components/workbench/SideChatTab";
import { toUiMessages } from "../api/adapters";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

const ws = vi.hoisted(() => ({ handlers: new Map<string, (f: unknown) => void>() }));
vi.mock("../hooks/useWebSocket", () => ({
  useWebSocket: (path: string, onMessage: (f: unknown) => void) => { ws.handlers.set(path, onMessage); return { send: vi.fn(), connected: true }; },
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en" } }) }));
vi.mock("../api/client", async (orig) => ({
  ...(await orig<typeof import("../api/client")>()),
  api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn() },
}));
beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(cleanup);

const store = () => useArslanStore.getState();
const send = (...frames: object[]) => act(() => frames.forEach((frame) => store().handleFrame(frame as never)));
const row = (message_id: number, role: "user" | "arslan", content: string, more = {}) =>
  ({ message_id, role, content, spawn_id: null, run_id: null, ...more });
const process = { steps: 1, seconds: 4 };
const cut = (after: number, more = {}) => ({ turn_stopped: { run_id: 7, by: "user", text: "half", after, process, ...more } });
const history = (...messages: object[]) => ({ type: "history", messages });
const start = { type: "stream_start", source: "arslan", run_id: 7 };
const step = [{ type: "tool_call", tool: "web_search", args_summary: "{}" }, { type: "tool_result", tool: "web_search", ok: true, summary: "1" }];
const said = { type: "stream_chunk", content: "half" };
const stop = { type: "run_cancelled", run_id: 7, by: "user" };
/** The thread as it reads: each message's words, a cut-short one with how. */
const thread = () => store().items.map((it) => (it.cancelled ? `${it.content}|${it.cancelled === true ? "stopped" : it.cancelled}` : it.content));
const show = (style: "linear" | "quartz" | "brutalist" = "linear") => render(<OrchestratorChat
  chatHistory={toUiMessages(store().items)} setChatHistory={vi.fn()} onSendMessage={vi.fn()} spawns={[]} currentStyle={style}
  setCurrentStyle={vi.fn()} activeThread={null} />);

describe("after a reload", () => {
  it.each(["linear", "quartz", "brutalist"] as const)("the text stands under its question, with the line and its steps (%s)", (style) => {
    send(history(row(1, "user", "pears?", cut(1)), row(2, "user", "apples?"), row(3, "arslan", "Red.")));
    expect(thread()).toEqual(["pears?", "half|stopped", "apples?", "Red."]);
    show(style);
    expect(screen.getByText("half")).toBeTruthy();
    expect(screen.getByTestId("run-cancelled-marker").textContent).toBe("⏸ working.stopped");
    expect(screen.getAllByTestId("reply-footer")[0].textContent).toContain("process.steps");
  });

  it.each([["user", "stopped"], ["limit", "interrupted"], ["shutdown", "interrupted"]])("cut short by %s it says %s, as it did live", (by, how) => {
    send(history(row(1, "user", "pears?", cut(1, { by }))));
    expect(thread()).toEqual(["pears?", `half|${how}`]);
    send(history(row(1, "user", "pears?")), start, said, { ...stop, by });
    expect(thread()).toEqual(["pears?", `half|${how}`]);
  });

  it("without text the steps stay, with the same line and nothing to copy or undo", () => {
    send(history(row(1, "user", "pears?", cut(1, { text: "" }))));
    show();
    expect(screen.getByTestId("run-cancelled-marker").textContent).toBe("⏸ working.stopped");
    const has = () => {
      const footer = within(screen.getByTestId("reply-footer"));
      fireEvent.click(footer.getByTestId("reply-more"));
      return [!!footer.queryByTitle("msg.copy"), !!footer.queryByTestId("reply-replay"), !!footer.queryByTestId("reply-undo")];
    };
    expect(has()).toEqual([false, true, false]);
    cleanup();
    send(history(row(1, "user", "pears?", cut(1))));
    show();
    expect(has()).toEqual([true, true, false]);              // no stored reply to undo the turn by
  });

  it("stands under what the turn read as it ran", () => {
    send(history(row(1, "user", "pears?", cut(2)), row(2, "user", "green ones", { run_id: 7 }), row(3, "user", "next")));
    expect(thread()).toEqual(["pears?", "green ones", "half|stopped", "next"]);
  });

  it("a time limit's failure keeps its own notice, once", () => {
    const rows = [row(1, "user", "pears?", { ...cut(1, { by: "limit" }), turn_failed: { run_id: 7, outcome: "failed", reason: "task_budget_exhausted" } })];
    send(history(...rows));
    show();
    expect(screen.getAllByTestId("turn-failed")).toHaveLength(1);
    cleanup();
    act(() => useArslanStore.setState({ error: "task_budget_exhausted" }));
    show();
    expect(screen.queryByTestId("turn-failed")).toBeNull();
    expect(screen.getByTestId("chat-error")).toBeTruthy();
  });
});

describe("live", () => {
  it("a stop before any text keeps the steps, and one with no step either keeps nothing", () => {
    send(history(row(1, "user", "pears?")), start, ...step, stop);
    expect(thread()).toEqual(["pears?", "|stopped"]);
    expect(store().items[1].toolSteps).toHaveLength(1);
    show();
    expect(screen.getByTestId("run-cancelled-marker").textContent).toBe("⏸ working.stopped");
    send(history(row(1, "user", "pears?")), start, stop);
    expect(thread()).toEqual(["pears?"]);
  });

  it("a server that doesn't say who shows what it did: stopped", () => {
    send(start, said, { type: "run_cancelled", run_id: 7 });
    expect(thread()).toEqual(["half|stopped"]);
  });

  it("is there once after a reconnect, a switch of conversation and in a second window", () => {
    send(history(row(1, "user", "pears?")), start, said, stop);
    send(history(row(1, "user", "pears?", cut(1))));                                   // the socket came back
    expect(thread()).toEqual(["pears?", "half|stopped"]);
    send(stop);                                                                        // told once more
    expect(thread()).toEqual(["pears?", "half|stopped"]);
    // Opened as the turn ends: its history has the stop already, and the run's frames still come.
    send(history(row(1, "user", "pears?", cut(1))), { type: "run_in_progress", run_id: 7, age_ms: 10 }, start, said, stop);
    expect(thread()).toEqual(["pears?", "half|stopped"]);
    expect(store().streaming).toBe(false);
  });

  it("a message sent as it stopped stays under it, live and after a reload", () => {
    act(() => store().addUserMessage("pears?"));
    send(start, said);
    act(() => store().addUserMessage("apples?"));
    send({ type: "queued" }, stop, { type: "dequeued" });
    expect(thread()).toEqual(["pears?", "half|stopped", "apples?"]);
    send({ ...start, run_id: 8 }, { type: "stream_chunk", content: "Red." }, { type: "stream_end", message_id: 5 });
    expect(thread()).toEqual(["pears?", "half|stopped", "apples?", "Red."]);
    send(history(row(1, "user", "pears?", cut(1)), row(4, "user", "apples?"), row(5, "arslan", "Red.")));
    expect(thread()).toEqual(["pears?", "half|stopped", "apples?", "Red."]);
  });

  it("a message the turn read as it ran stays above it, live as after a reload", () => {
    act(() => store().addUserMessage("pears?"));
    send(start);
    act(() => store().addUserMessage("green ones"));
    send({ type: "queued" }, { type: "dequeued", inserted: true });
    act(() => store().addUserMessage("next"));
    send(said, stop);
    expect(thread()).toEqual(["pears?", "green ones", "half|stopped", "next"]);
  });

  it("in a window opened as the turn ran, a message sent then stays under it too", () => {
    send(history(row(1, "user", "pears?")), { type: "run_in_progress", run_id: 7, age_ms: 10 });
    act(() => store().addUserMessage("next"));
    send(start, said, stop);
    expect(thread()).toEqual(["pears?", "half|stopped", "next"]);
  });
});

describe("erased details", () => {
  it("go from an open window, those of other runs stay, and a stored reply is not theirs", () => {
    send(history(row(1, "user", "pears?", cut(1)), row(2, "user", "plums?", cut(2, { run_id: 9, text: "part" })), row(3, "user", "apples?"),
      row(4, "arslan", "Red.", { run_id: 10 })));
    send({ type: "run_erased", run_ids: [7, 10] });
    expect(thread()).toEqual(["pears?", "plums?", "part|stopped", "apples?", "Red."]);
  });

  it("erased as it ran, nothing of it stays when it stops", () => {
    send(history(row(1, "user", "pears?")), start, ...step, said, { ...stop, erased: true });
    expect(thread()).toEqual(["pears?"]);
    expect(store().streaming).toBe(false);
  });
});

it("a temporary conversation's stopped reply opens no record, for there is none", () => {
  send({ ...start, run_id: -3, temporary: true }, said, { ...stop, run_id: -3 });
  expect(thread()).toEqual(["half|stopped"]);
  expect(store().items[0].runId).toBeNull();
});

it("a side chat keeps it too: live, after a reload, once, and not once erased", () => {
  render(<SideChatTab chat={{ conversation_id: "side-1", outside_at_start: false } as never} />);
  const push = (...frames: object[]) => act(() => frames.forEach((f) => ws.handlers.get("/ws/arslan/side-1")!(f)));
  const marks = () => screen.queryAllByTestId("run-cancelled-marker").map((m) => m.textContent);
  push(history(row(1, "user", "and this?")), start, said, stop);
  expect(marks()).toEqual(["⏸ working.stopped"]);
  push(history(row(1, "user", "and this?", cut(1, { by: "shutdown" }))), start, said, stop);
  expect(marks()).toEqual(["⏸ working.interrupted"]);
  expect(screen.getAllByText("half")).toHaveLength(1);
  push({ type: "run_erased", run_ids: [7] });
  expect(marks()).toEqual([]);
  push(history(row(1, "user", "and this?", cut(1, { text: "" }))));             // it shows no steps: nothing to show
  expect(marks()).toEqual([]);
});
