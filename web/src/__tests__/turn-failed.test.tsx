// A failed turn left only the user's message in a reopened conversation. The history row now says so (`turn_failed`), and
// the thread shows it under that message, in the live view's own words.
import { act, cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import OrchestratorChat from "../components/OrchestratorChat";
import SideChatTab from "../components/workbench/SideChatTab";
import { toUiMessages } from "../api/adapters";
import { taskMessages } from "../locales/tasks";
import { uiMessages } from "../locales/ui";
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

const SAID = "Model request failed (input HTTP 400): unsupported field. Tried 1 attempt.";
const failed = { run_id: 4, outcome: "failed" as const, reason: SAID };
const row = (message_id: number, role: "user" | "arslan", content: string, more = {}) =>
  ({ message_id, role, content, spawn_id: null, run_id: null, ...more });

function reopen(rows: unknown[], style: "linear" | "quartz" | "brutalist" = "linear") {
  act(() => useArslanStore.getState().handleFrame({ type: "history", messages: rows } as never));
  render(<OrchestratorChat chatHistory={toUiMessages(useArslanStore.getState().items)} setChatHistory={vi.fn()} onSendMessage={vi.fn()}
    spawns={[]} currentStyle={style} setCurrentStyle={vi.fn()} activeThread={null} />);
}

describe("a reopened conversation with a failed turn", () => {
  it.each(["linear", "quartz", "brutalist"] as const)("says at that turn that it failed, and why (%s)", (style) => {
    reopen([row(1, "user", "sum up", { turn_failed: failed }), row(2, "user", "again"), row(3, "arslan", "Done.")], style);
    const line = screen.getByTestId("turn-failed");
    expect(line).toHaveTextContent("ui.turnFailed");
    expect(line).toHaveTextContent(SAID);
    // Under the message that failed, before the next one.
    expect(screen.getByText("sum up").compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(line.compareDocumentPosition(screen.getByText("again")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("reads a turn a restart cut short in words, not its code", () => {
    reopen([row(1, "user", "sum up", { turn_failed: { run_id: 4, outcome: "interrupted", reason: "process_interrupted" } })]);
    expect(screen.getByTestId("turn-failed")).toHaveTextContent("ui.turnInterruptedtasks.interrupted");
  });

  it("does not say it twice while the live error of that turn is still shown", () => {
    useArslanStore.setState({ error: SAID });
    reopen([row(1, "user", "sum up", { turn_failed: failed })]);
    expect(screen.getByTestId("chat-error")).toHaveTextContent(SAID);
    expect(screen.queryByTestId("turn-failed")).toBeNull();
  });

  it("does not say it twice when that turn had read one more message by then (it carries the turn's run)", () => {
    useArslanStore.setState({ error: SAID });
    const rows = [row(1, "user", "sum up", { turn_failed: failed }), row(2, "user", "and this too", { run_id: 4 })];
    reopen(rows);
    expect(screen.getByTestId("chat-error")).toHaveTextContent(SAID);
    expect(screen.queryByTestId("turn-failed")).toBeNull();
    cleanup();
    reopen([...rows, row(3, "user", "again")]);            // the error is the last turn's: the first keeps its own notice
    expect(screen.getByTestId("turn-failed")).toHaveTextContent(SAID);
  });

  it.each([[SAID, "ui.turnFailed"], ["task_budget_exhausted", "ui.needsYourCheck"]])("has the title it had live (%s)", (reason, title) => {
    useArslanStore.setState({ error: reason });
    reopen([row(1, "user", "sum up")]);
    expect(within(screen.getByTestId("chat-error")).getByText(title)).toBeTruthy();
    cleanup();
    useArslanStore.setState({ error: null });
    reopen([row(1, "user", "sum up", { turn_failed: { ...failed, reason } })]);
    expect(within(screen.getByTestId("turn-failed")).getByText(title)).toBeTruthy();
  });

  it("#1378: a turn stopped by its project says it live and reopened, and never to restore a project", () => {
    const code = "task_project_changed";
    useArslanStore.setState({ error: code });
    reopen([row(1, "user", "sum up")]);
    expect(screen.getByTestId("chat-error")).toHaveTextContent("ui.needsYourChecktasks.projectChanged");
    cleanup();
    useArslanStore.setState({ error: null });
    reopen([row(1, "user", "sum up", { turn_failed: { ...failed, reason: code } })]);
    expect(screen.getByTestId("turn-failed")).toHaveTextContent("ui.needsYourChecktasks.projectChanged");
    expect(taskMessages.en.projectChanged).toBe(
      "This stopped because its project changed, or a material was taken out of it. Send your message again to go on.");
    expect(new Set(Object.values(taskMessages).map((said) => said.projectChanged)).size).toBe(6);
  });

  it("has its words in all six languages", () => {
    for (const lang of ["en", "zh", "ja", "es", "de", "fr"] as const) {
      expect(uiMessages[lang].turnFailed).toBeTruthy();
      expect(uiMessages[lang].turnInterrupted).toBeTruthy();
    }
  });
});

describe("a side chat with a failed turn", () => {
  const chat = { conversation_id: "side-1", outside_at_start: false } as never;
  it("says so live and after it is reopened", () => {
    render(<SideChatTab chat={chat} />);
    const push = (f: unknown) => act(() => ws.handlers.get("/ws/arslan/side-1")!(f));
    push({ type: "history", messages: [row(1, "user", "and this?", { turn_failed: failed })] });
    expect(within(screen.getByTestId("side-chat-tab")).getByTestId("turn-failed")).toHaveTextContent(SAID);
    push({ type: "history", messages: [row(1, "user", "and this?")] });
    expect(screen.queryByTestId("turn-failed")).toBeNull();
    push({ type: "error", message: SAID });
    expect(screen.getByTestId("turn-failed")).toHaveTextContent(SAID);
  });
});
