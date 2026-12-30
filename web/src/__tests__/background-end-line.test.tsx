/** 0110: the end of a background command is one quiet event line, not a message from Arslan: from the program's own
 *  record (live frame and stored row alike), with its log, and a log that is gone said plainly. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${Object.values(o).join(",")}` : k),
    i18n: { resolvedLanguage: "en", language: "en" },
  }),
}));
vi.mock("../api/client", () => ({ api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn() } }));
vi.mock("../api/files", async (orig) => ({
  ...(await orig<typeof import("../api/files")>()),
  filesApi: { stat: vi.fn(), reveal: vi.fn() },
}));
import OrchestratorChat from "../components/OrchestratorChat";
import BackgroundEndLine from "../components/BackgroundEndLine";
import { _resetPathCache } from "../components/PathChip";
import { filesApi } from "../api/files";
import { toUiMessages } from "../api/adapters";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";
import type { BackgroundEnd } from "../api/client.types";
import type { Message } from "../types";

const files = filesApi as unknown as { stat: ReturnType<typeof vi.fn>; reveal: ReturnType<typeof vi.fn> };
const END: BackgroundEnd = { id: "b7", command: "npm test", state: "exited", exit_code: 2, stopped_by: null, ran_s: 4,
  log: "/data/tool_outputs/b7.txt" };
const exists = (readable = true) => files.stat.mockResolvedValue({ items: [{ path: END.log, exists: true, readable, is_dir: false }] });

beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => { _resetPathCache(); files.stat.mockReset(); files.reveal.mockReset(); useArslanStore.setState(initialArslanState(), true); });
afterEach(cleanup);

describe("what the user's Stop of a turn left running", () => {
  const LEFT: BackgroundEnd = { ...END, state: "running", exit_code: null, ran_s: 0 };

  it("a command that was kept says where to stop it; a process outside its group says no such thing", () => {
    files.stat.mockResolvedValue({ items: [] });
    render(<><BackgroundEndLine end={{ ...LEFT, left: "listens" }} />
      <BackgroundEndLine end={{ ...LEFT, command: "python3 (pid 41)", log: null, left: "outside" }} />
      <BackgroundEndLine end={{ ...LEFT, log: null, left: "more", more: 2 }} />
      <BackgroundEndLine end={{ ...LEFT, log: null, left: "unknown" }} /></>);
    const [kept, outside, more, unknown] = screen.getAllByTestId("background-end").map((line) => line.textContent);
    expect(kept).toContain("npm test· running.leftListening");
    expect(outside).toBe("python3 (pid 41)· running.leftOutside");
    expect(more).toBe("npm test· running.leftMore:2");
    expect(unknown).toBe("npm test· process.leftUnchecked");
  });
});

describe("what the window keeps of a notice's mark", () => {
  const record = { message_id: 5, role: "arslan", content: "Background command b7 (`npm test`): …", background_end: END };

  it("a stored row and the live frame give the same item, and the adapter turns it into a line, not a reply", () => {
    const store = () => useArslanStore.getState();
    store().handleFrame({ type: "history", messages: [{ ...record, spawn_id: null }] } as never);
    store().handleFrame({ type: "message", ...record, message_id: 6, background_task: "b7" } as never);
    const [stored, live] = useArslanStore.getState().items;
    expect({ ...stored, id: 0 }).toEqual({ ...live, id: 0 });
    expect(live.backgroundEnd).toEqual(END);
    const [line] = toUiMessages([live]);
    expect(line.backgroundEnd).toEqual(END);
    expect(line.process).toBeUndefined();
  });

  it("a notice with no mark (from before) stays an ordinary Arslan message", () => {
    useArslanStore.getState().handleFrame({ type: "history", messages: [
      { message_id: 1, role: "arslan", content: "Background command b1: it ended", spawn_id: null }] } as never);
    const [item] = useArslanStore.getState().items;
    expect(item.backgroundEnd).toBeUndefined();
    expect(toUiMessages([item])[0].backgroundEnd).toBeUndefined();
  });
});

describe("the line", () => {
  it("names a command found at the next start by its handle, also where its words weren't stored", () => {
    exists();
    const left: BackgroundEnd = { ...END, state: "stopped", exit_code: null, stopped_by: "app_gone", started: 1, ran_s: null };
    render(<BackgroundEndLine end={left} />);
    expect(screen.getByText("b7 npm test")).toBeTruthy();
    cleanup();
    render(<BackgroundEndLine end={{ ...left, command: "" }} />);
    expect(screen.getByText("b7")).toBeTruthy();
  });

  it("says which command, how it ended and for how long, from the record alone", async () => {
    exists();
    render(<BackgroundEndLine end={END} />);
    const line = screen.getByTestId("background-end");
    expect(line).toHaveTextContent("npm test");
    expect(line).toHaveTextContent("running.ended.failed:2,4 s");
    expect(await screen.findByText("running.viewLog")).toBeInTheDocument();
  });

  it.each([
    [{ state: "exited", exit_code: 0 }, "running.ended.exited:0,4 s"],
    [{ state: "failed", exit_code: null }, "running.ended.failed:?,4 s"],
    [{ state: "stopped", stopped_by: "user", exit_code: null }, "running.ended.stoppedUser:4 s"],
    [{ state: "stopped", stopped_by: "model", exit_code: null }, "running.ended.stoppedModel:4 s"],
    [{ state: "time_limit", exit_code: null }, "running.ended.timeLimit:4 s"],
  ])("%j ends as %s", (over, text) => {
    render(<BackgroundEndLine end={{ ...END, ...over, log: null } as BackgroundEnd} />);
    expect(screen.getByTestId("background-end")).toHaveTextContent(text);
  });

  it("View log opens the log in the reader; a log Arslan may not read is shown in Finder", async () => {
    exists();
    render(<BackgroundEndLine end={END} />);
    fireEvent.click(await screen.findByText("running.viewLog"));
    expect(useWorkbench.getState().reader).toEqual({ kind: "path", path: END.log });
    cleanup(); _resetPathCache(); exists(false);
    render(<BackgroundEndLine end={END} />);
    fireEvent.click(await screen.findByText("running.viewLog"));
    expect(files.reveal).toHaveBeenCalledWith(END.log);
  });

  it("a log that is gone says so, with no button; a command that saved none says that", async () => {
    files.stat.mockResolvedValue({ items: [{ path: END.log, exists: false, readable: false, is_dir: false }] });
    render(<BackgroundEndLine end={END} />);
    await waitFor(() => expect(screen.getByText(/running\.logGone/)).toBeInTheDocument());
    expect(screen.queryByRole("button")).toBeNull();
    cleanup();
    render(<BackgroundEndLine end={{ ...END, log: null }} />);
    expect(screen.getByText(/running\.noLog/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a capability added in the background ends with the line it has when it is added at once", () => {
    const capability = { state: "on", source_id: "s1", name: "excel-mcp-server", tools: 3 } as const;
    render(<BackgroundEndLine end={{ ...END, command: "excel-mcp-server 1.1.2", exit_code: 0, log: null, adding: true, capability }} />);
    expect(screen.getByTestId("capability-result")).toHaveTextContent("discover.result_on:excel-mcp-server,3");
    expect(screen.queryByTestId("background-end")).toBeNull();
    cleanup();
    render(<BackgroundEndLine end={{ ...END, exit_code: 1, log: null, adding: true,
      capability: { ...capability, state: "failed", tools: 0, stage: "test", detail: "Connection closed" } }} />);
    expect(screen.getByTestId("capability-result")).toHaveTextContent("discover.result_failed:excel-mcp-server,test,Connection closed");
  });

  it("one that was stopped says so, and nothing about a log it never had", () => {
    render(<BackgroundEndLine end={{ ...END, command: "excel-mcp-server 1.1.2", state: "stopped", stopped_by: "user", exit_code: null,
      log: null, adding: true }} />);
    expect(screen.getByTestId("background-end")).toHaveTextContent("excel-mcp-server 1.1.2· running.ended.stoppedUser:4 s");
    expect(screen.queryByText(/running\.noLog/)).toBeNull();
  });

  it("shows the command as plain text, shortened, whole on hover", () => {
    const command = `echo <b>bold</b> [x](http://evil.example) ${"y".repeat(100)}`;
    render(<BackgroundEndLine end={{ ...END, command, log: null }} />);
    const shown = screen.getByTestId("background-end").querySelector("code")!;
    expect(shown.title).toBe(command);
    expect(shown.textContent!.length).toBeLessThanOrEqual(60);
    expect(shown.textContent!.endsWith("…")).toBe(true);
    expect(shown.textContent).toContain("<b>bold</b>");
    expect(shown.querySelector("b, a")).toBeNull();
  });
});

describe("in the conversation", () => {
  const msg = (m: Partial<Message> & Pick<Message, "id" | "sender">): Message =>
    ({ senderName: m.sender, senderAvatar: "", text: "", timestamp: "", ...m }) as Message;

  it("is one line with no avatar, bubble, footer or reply menu; a plain notice still is a reply", async () => {
    exists();
    const history = [
      msg({ id: "u1", sender: "user", text: "run the tests" }),
      msg({ id: "n1", sender: "arslan", text: "Background command b7 (`npm test`): it ended with exit code 2", backgroundEnd: END }),
      msg({ id: "n2", sender: "arslan", text: "Background command b1 (`ls`): it ended with exit code 0" }),
    ];
    await act(async () => { render(<OrchestratorChat setChatHistory={vi.fn()} spawns={[]} currentStyle="linear" setCurrentStyle={vi.fn()}
      activeThread={null} onSendMessage={vi.fn()} chatHistory={history} />); });
    const line = screen.getByTestId("background-end");
    expect(document.querySelectorAll("[data-testid=background-end]")).toHaveLength(1);
    expect(document.querySelector('[data-reply-id="n1"]')).toBeNull();
    expect(within(line).queryByRole("img")).toBeNull();
    expect(line.closest("[data-reply-id]")).toBeNull();
    expect(line).not.toHaveTextContent("Background command b7");     // the notice's words are not drawn
    expect(document.querySelector('[data-reply-id="n2"]')).not.toBeNull();
  });

  it("doesn't take the latest reply's place: that reply's copy and menu stay visible", async () => {
    exists();
    const process = { runId: null, entries: [], summary: { steps: 0, failed: 0, ms: null } };
    const history = [
      msg({ id: "r0", sender: "arslan", text: "Earlier.", process }),
      msg({ id: "r1", sender: "arslan", text: "Started it.", process }),
      msg({ id: "n1", sender: "arslan", text: "ended", backgroundEnd: END }),
    ];
    await act(async () => { render(<OrchestratorChat setChatHistory={vi.fn()} spawns={[]} currentStyle="linear" setCurrentStyle={vi.fn()}
      activeThread={null} onSendMessage={vi.fn()} chatHistory={history} />); });
    const hidden = screen.getAllByTestId("reply-more").map((b) => b.closest(".opacity-0") !== null);
    expect(hidden).toEqual([true, false]);
  });
});
