/**
 * SIDE-2 (v0.1.64, card docs/plans/0164/SIDE-side-chat.md): the web side of side chats. A selection in a reply shows a
 * bar; "Start a side chat" branches at that reply with the selection waiting as a quote, and nothing is sent until the
 * user sends; "Bring back to main" fills the main input and sends nothing; "+" starts one at the newest message; it
 * takes pictures and files; closing its tab deletes it, with Undo; the outside-content line shows only on one that
 * started marked (the user, 2026-11-11, A and B).
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { files, jobsApi, mcp, client, conv, sides, ws } = vi.hoisted(() => ({
  files: { list: vi.fn(), read: vi.fn(), stat: vi.fn(), open: vi.fn(), reveal: vi.fn(), home: vi.fn(), conversationFiles: vi.fn(),
    changes: vi.fn(), repoChanges: vi.fn() },
  jobsApi: { list: vi.fn(), stop: vi.fn() },
  mcp: { listMcpServers: vi.fn(), reconnectMcpServer: vi.fn() },
  client: { fetchProviderModels: vi.fn(), updateProviderConfig: vi.fn(),
    api: { runCheckpoint: vi.fn(), undoTurn: vi.fn(), extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn(), pastedPicture: vi.fn() } },
  conv: { get: vi.fn(), set: vi.fn(), clear: vi.fn() },
  sides: { list: vi.fn(), create: vi.fn(), remove: vi.fn() },
  ws: { handlers: new Map<string, (m: unknown) => void>(), sends: [] as { path: string; frame: unknown }[] },
}));
vi.mock("../api/files", () => ({ filesApi: files }));
vi.mock("../api/tasks", () => ({ backgroundJobsApi: jobsApi }));
vi.mock("../api/mcp", () => mcp);
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), ...client }));
vi.mock("../api/conversationModel", () => ({ conversationModelApi: conv }));
vi.mock("../api/lessons", () => ({ lessonsApi: { folderRules: vi.fn().mockRejectedValue(new Error("none")) } }));
vi.mock("../api/sideChats", () => ({ sideChatsApi: sides }));
vi.mock("../lib/imagePayload", () => ({ fileToImagePayload: vi.fn(async (f: File) => ({ name: f.name, mime_type: "image/png", data: "QUJD" })) }));
vi.mock("../components/BrowserReader", () => ({ default: () => <div data-testid="browser-reader" /> }));
// A side chat's tab talks to its own conversation's socket; every frame it sends is recorded here.
vi.mock("../hooks/useWebSocket", () => ({
  useWebSocket: (path: string, onMessage: (m: unknown) => void) => {
    ws.handlers.set(path, onMessage);
    return { send: (frame: unknown) => ws.sends.push({ path, frame }), reconnecting: false, setLastMessageId: () => {} };
  },
}));

import type { SideChat } from "../api/sideChats";
import type { Message } from "../types";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useSettingsStore } from "../stores/settingsStore";
import { useWorkbench } from "../stores/workbenchStore";
import OrchestratorChat from "../components/OrchestratorChat";
import Workbench from "../components/workbench/Workbench";
import { ToastHost } from "../components/kit";
import { composerDrafts, discardComposerDraft } from "../lib/composerDrafts";
import { forgetBroughtBack, sideChatField } from "../lib/quote";

const chat = (id: string, extra: Partial<SideChat> = {}): SideChat => ({ conversation_id: id, parent_id: "c1", branch_message_id: 42,
  outside_at_start: false, created_at: "2026-11-15T10:00:00", message_count: 0, last_at: null, ...extra });
const REPLY = "Your drive holds the library plus about a year of changes.";
const history: Message[] = [
  { id: "41", sender: "user", senderName: "You", senderAvatar: "", text: "How long will the drive last?", timestamp: "10:00" },
  { id: "42", sender: "arslan", senderName: "Arslan", senderAvatar: "🦁", text: REPLY, timestamp: "10:01" },
];
const onSendMessage = vi.fn();
const mountChat = () => render(<OrchestratorChat chatHistory={history} setChatHistory={vi.fn()} spawns={[]} currentStyle="quartz"
  setCurrentStyle={vi.fn()} activeThread={null} conversationId="c1" onSendMessage={onSendMessage} />);
const mountBench = (temporary = false) => render(<Workbench conversationId="c1" taskId={null} temporary={temporary} />);
const mainInput = () => document.getElementById("chat-message-input") as HTMLTextAreaElement;
const sent = (path: string) => ws.sends.filter((s) => s.path === path).map((s) => s.frame);

/** Select `word` inside the reply with message id `replyId`, as a mouse would, and let go. */
function select(replyId: string, word: string) {
  const reply = document.querySelector(`[data-reply-id="${replyId}"]`)!;
  const walker = document.createTreeWalker(reply, NodeFilter.SHOW_TEXT);
  let node: Node | null;
  while ((node = walker.nextNode()) && !node.textContent!.includes(word)) { /* next */ }
  const at = node!.textContent!.indexOf(word);
  const range = document.createRange();
  range.setStart(node!, at);
  range.setEnd(node!, at + word.length);
  const sel = window.getSelection()!;
  sel.removeAllRanges();
  sel.addRange(range);
  fireEvent.mouseUp(document);
}

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: true, tab: "overview", reader: null, folder: null, expanded: false, sides: {}, sideNumbers: {}, sideQuotes: {} });
  useSettingsStore.setState({ settings: { phone_bridge_enabled: false } } as never);
  files.home.mockResolvedValue({ path: null, project: null });
  files.conversationFiles.mockResolvedValue({ files: [] });
  files.changes.mockResolvedValue({ turns: [] });
  files.repoChanges.mockResolvedValue({ repo: null });
  jobsApi.list.mockResolvedValue({ jobs: [] });
  mcp.listMcpServers.mockResolvedValue([]);
  conv.get.mockResolvedValue({ choice: null });
  client.fetchProviderModels.mockResolvedValue({ models: [] });
  // The server as SIDE-1 has it: what was made is listed, oldest first.
  const made: SideChat[] = [];
  sides.create.mockImplementation(async () => { const c = chat(`side-${made.length + 1}`); made.push(c); return c; });
  sides.list.mockImplementation(async () => [...made]);
  sides.remove.mockResolvedValue({});
  composerDrafts.clear();
  forgetBroughtBack("c1");
  ws.handlers.clear();
  ws.sends.length = 0;
});
afterEach(() => { window.getSelection()?.removeAllRanges(); cleanup(); vi.clearAllMocks(); });

describe("the selection bar", () => {
  it("shows over a selection inside one of Arslan's replies, with Start a side chat and Reply", () => {
    mountChat();
    expect(screen.queryByTestId("selection-bar")).toBeNull();
    select("42", "about a year");
    const bar = screen.getByTestId("selection-bar");
    expect(within(bar).getByTestId("selection-start-side")).toHaveTextContent("sideChat.start");
    expect(within(bar).getByTestId("selection-reply")).toHaveTextContent("sideChat.reply");
  });

  it("does not show for a selection in the user's own message", () => {
    mountChat();
    const own = screen.getByText("How long will the drive last?");
    const range = document.createRange();
    range.selectNodeContents(own);
    window.getSelection()!.addRange(range);
    fireEvent.mouseUp(document);
    expect(screen.queryByTestId("selection-bar")).toBeNull();
  });

  it("Reply quotes the selection into the main input and sends nothing", () => {
    mountChat();
    select("42", "about a year");
    fireEvent.click(screen.getByTestId("selection-reply"));
    expect(mainInput().value).toBe("> about a year\n\n");
    expect(onSendMessage).not.toHaveBeenCalled();
  });
});

describe("Start a side chat", () => {
  it("POSTs with the reply's id as the branch, opens a tab with the quote in its input, and sends nothing", async () => {
    mountChat();
    mountBench();
    select("42", "about a year");
    fireEvent.click(screen.getByTestId("selection-start-side"));
    await waitFor(() => expect(sides.create).toHaveBeenCalledWith("c1", 42));
    const tab = await screen.findByTestId("workbench-tab-side-1");
    expect(tab).toHaveAttribute("aria-selected", "true");
    expect(tab).toHaveTextContent('sideChat.tab:{"n":1}');
    expect(screen.getByTestId("side-chat-tab")).toBeInTheDocument();
    expect(screen.getByTestId("side-quote")).toHaveTextContent("about a year");
    expect(sent("/ws/arslan/side-1")).toEqual([]);                    // nothing goes out by itself
    expect(onSendMessage).not.toHaveBeenCalled();
  });

  it("sends the quote and the question only when the user sends", async () => {
    useWorkbench.getState().startSide("c1", 42, "about a year");
    mountBench();
    const input = await screen.findByTestId("side-input");
    fireEvent.change(input, { target: { value: "Most of it is video. Still a year?" } });
    expect(sent("/ws/arslan/side-1")).toEqual([]);
    fireEvent.click(screen.getByTestId("side-send"));
    expect(sent("/ws/arslan/side-1")).toEqual([{ type: "user_message", content: "> about a year\n\nMost of it is video. Still a year?" }]);
    expect(screen.queryByTestId("side-quote")).toBeNull();
  });

  it("streams the reply into the tab", async () => {
    await useWorkbench.getState().startSide("c1", 42);
    mountBench();
    const push = ws.handlers.get("/ws/arslan/side-1")!;
    act(() => { push({ type: "history", messages: [] }); push({ type: "stream_start" }); push({ type: "stream_chunk", content: "Roughly" }); });
    expect(screen.getByTestId("side-streaming")).toHaveTextContent("Roughly");
    act(() => { push({ type: "stream_chunk", content: " a year." }); push({ type: "stream_end", message_id: 7 }); });
    expect(screen.queryByTestId("side-streaming")).toBeNull();
    expect(screen.getByTestId("side-reply")).toHaveTextContent("Roughly a year.");
  });

  it("lists the web pages opened for a reply, as it ends and from the history", async () => {
    await useWorkbench.getState().startSide("c1", 42);
    mountBench();
    const push = ws.handlers.get("/ws/arslan/side-1")!;
    const opened_pages = [{ url: "https://drives.example/lifetime", title: "How long drives last" }];
    act(() => { push({ type: "history", messages: [{ message_id: 6, role: "arslan", content: "Before.", opened_pages }] });
      push({ type: "stream_start" }); push({ type: "stream_chunk", content: "Roughly a year." });
      push({ type: "stream_end", message_id: 7, opened_pages }); });
    const pills = screen.getAllByTestId("reply-pages");
    expect(pills).toHaveLength(2);
    fireEvent.click(pills[1]);
    expect(within(screen.getAllByTestId("side-reply")[1]).getByTestId("page-host")).toHaveTextContent("drives.example");
  });
});

describe("pictures and files in a side chat (v0.1.69)", () => {
  const made = vi.fn(() => "blob:shown"), revoked = vi.fn();
  beforeEach(() => {
    URL.createObjectURL = made as never;
    URL.revokeObjectURL = revoked as never;
    client.api.extractAttachmentFile.mockResolvedValue({ text: "Budget: 1200", chars: 12, truncated: false });
    client.api.pastedPicture.mockResolvedValue(new Blob(["x"]));
    discardComposerDraft("side-1");
  });
  const picture = () => new File(["x"], "poster.png", { type: "image/png" });
  const file = () => new File(["Budget"], "budget.md", { type: "text/markdown" });
  const open = async () => {
    await useWorkbench.getState().startSide("c1", 42);
    mountBench();
    return screen.findByTestId("side-input");
  };
  const tab = () => screen.getByTestId("side-chat-tab");
  const drop = async (input: HTMLElement, list: File[]) => {
    await act(async () => { fireEvent.drop(input.closest(".composer-box")!, { dataTransfer: { files: list, types: ["Files"] } }); });
    await waitFor(() => expect(tab().querySelectorAll(".attach-chip")).toHaveLength(list.length));
  };

  it("a dropped picture and file go with the message in the main chat's own fields, and stay shown on it", async () => {
    const input = await open();
    await drop(input, [picture(), file()]);
    expect(sent("/ws/arslan/side-1")).toEqual([]);
    expect(screen.getByTestId("side-send")).toBeDisabled();                         // as in the main chat: words go with them
    fireEvent.change(input, { target: { value: "Does the poster fit?" } });
    fireEvent.click(screen.getByTestId("side-send"));
    expect(sent("/ws/arslan/side-1")).toEqual([{ type: "user_message", content: "Does the poster fit?",
      attached_context: "Budget: 1200", attached: [{ name: "poster.png" }, { name: "budget.md" }],
      images: [{ name: "poster.png", mime_type: "image/png", data: "QUJD" }] }]);
    const line = screen.getByTestId("side-user-line");
    expect(within(line).getByAltText("poster.png")).toHaveAttribute("src", "blob:shown");
    expect(line).toHaveTextContent("budget.md");
    expect(line).toHaveTextContent("Does the poster fit?");
    expect(revoked).not.toHaveBeenCalled();
    expect(tab().querySelectorAll(".attach-chip")).toHaveLength(0);
  });

  it("a pasted picture is taken, and a typed address is not fetched", async () => {
    const input = await open();
    await act(async () => { fireEvent.paste(input, { clipboardData: { files: [picture()], getData: () => "" } }); });
    await waitFor(() => expect(tab().querySelectorAll(".attach-chip")).toHaveLength(1));
    fireEvent.paste(input, { clipboardData: { files: [], getData: () => "https://example.com/a" } });
    fireEvent.change(input, { target: { value: "https://example.com/a " } });
    await act(async () => { await new Promise((r) => setTimeout(r, 750)); });
    expect(client.api.extractAttachmentUrl).not.toHaveBeenCalled();
  });

  it("a stored message shows its saved pictures, its picture lines taken out of the words", async () => {
    await open();
    const line = "[\u56fe\u7247:poster.png]";
    act(() => ws.handlers.get("/ws/arslan/side-1")!({ type: "history", messages: [
      { message_id: 5, role: "user", content: `Does it fit?\n${line}`, pasted: [{ name: "poster.png", id: "c/poster.png" }] }] }));
    await waitFor(() => expect(client.api.pastedPicture).toHaveBeenCalledWith("c/poster.png"));
    expect(screen.getByTestId("side-user-line")).toHaveTextContent("Does it fit?");
    expect(screen.getByTestId("side-user-line")).not.toHaveTextContent(line);
    expect(screen.getByTestId("pasted-picture")).toBeInTheDocument();
  });

  it("sends why a file was not read whole, and names one of which nothing was read", async () => {
    const input = await open();
    client.api.extractAttachmentFile.mockResolvedValueOnce({ text: "Budget: 12", chars: 10, truncated: true })
      .mockResolvedValueOnce({ text: "", chars: 0, truncated: false });
    await drop(input, [file(), new File(["x"], "blank.txt", { type: "text/plain" })]);
    fireEvent.change(input, { target: { value: "Read these" } });
    fireEvent.click(screen.getByTestId("side-send"));
    expect((sent("/ws/arslan/side-1")[0] as { attached: unknown }).attached)
      .toEqual([{ name: "budget.md", status: "truncated" }, { name: "blank.txt", status: "empty" }]);
  });

  it("a stored message still names what was attached, each once: a saved picture shows itself", async () => {
    await open();
    const line = "[\u56fe\u7247:poster.png]";
    act(() => ws.handlers.get("/ws/arslan/side-1")!({ type: "history", messages: [
      { message_id: 5, role: "user", content: `Does it fit?\n${line}`, pasted: [{ name: "poster.png", id: "c/poster.png" }],
        attached: [{ name: "poster.png" }, { name: "budget.md", status: "truncated" }, { name: "map.png", status: "image_unavailable" },
          { name: "notes.md", status: "something_new" }] },
      { message_id: 6, role: "arslan", content: "Yes.", attached: [{ name: "never.md" }] }] }));
    const told = await screen.findByTestId("side-user-line");
    expect([...told.querySelectorAll(".sent-attachment__name")].map((x) => x.textContent)).toEqual(["budget.md", "map.png", "notes.md"]);
    expect([...told.querySelectorAll(".sent-attachment__status")].map((x) => x.textContent))
      .toEqual(["attach.delivery_truncated", "attach.delivery_image_unavailable"]);
    expect(screen.getAllByTestId("pasted-picture")).toHaveLength(1);
    expect(tab()).not.toHaveTextContent("never.md");
  });

  it("words and files not sent yet are still there after another tab was shown", async () => {
    const input = await open();
    await drop(input, [file()]);
    fireEvent.change(input, { target: { value: "Half a question" } });
    fireEvent.click(screen.getByTestId("workbench-tab-overview"));
    expect(screen.queryByTestId("side-chat-tab")).toBeNull();
    fireEvent.click(screen.getByTestId("workbench-tab-side-1"));
    expect((screen.getByTestId("side-input") as HTMLTextAreaElement).value).toBe("Half a question");
    expect(tab().querySelectorAll(".attach-chip")).toHaveLength(1);
    fireEvent.click(screen.getByTestId("side-send"));
    fireEvent.click(screen.getByTestId("workbench-tab-overview"));
    fireEvent.click(screen.getByTestId("workbench-tab-side-1"));
    expect((screen.getByTestId("side-input") as HTMLTextAreaElement).value).toBe("");
    expect(tab().querySelectorAll(".attach-chip")).toHaveLength(0);
  });
});

describe("Bring back to main", () => {
  it("puts the side chat's reply into the main input as a quote and sends nothing anywhere", async () => {
    await useWorkbench.getState().startSide("c1", 42);
    mountChat();
    mountBench();
    act(() => ws.handlers.get("/ws/arslan/side-1")!({ type: "history", messages: [
      { message_id: 5, role: "user", content: "Why a year?" },
      { message_id: 6, role: "arslan", content: "At 100 GB a month, 1.2 TB lasts a year." },
    ] }));
    fireEvent.click(screen.getByTestId("side-bring-back"));
    expect(mainInput().value).toBe("> At 100 GB a month, 1.2 TB lasts a year.\n\n");
    expect(onSendMessage).not.toHaveBeenCalled();
    expect(ws.sends).toEqual([]);
  });
});

describe('"+"', () => {
  it("starts a blank side chat at the newest message in one click: a POST with no branch", async () => {
    mountBench();
    fireEvent.click(screen.getByTestId("workbench-add"));
    fireEvent.click(screen.getByTestId("workbench-add-side"));
    await waitFor(() => expect(sides.create).toHaveBeenCalledTimes(1));
    expect(sides.create.mock.calls[0][0]).toBe("c1");
    expect(sides.create.mock.calls[0][1] ?? null).toBeNull();
    expect(await screen.findByTestId("workbench-tab-side-1")).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByTestId("side-quote")).toBeNull();
  });

  it("is not offered in a temporary conversation", () => {
    mountBench(true);
    fireEvent.click(screen.getByTestId("workbench-add"));
    expect(screen.getByTestId("workbench-add-files")).toBeInTheDocument();
    expect(screen.queryByTestId("workbench-add-browser")).toBeNull();
    expect(screen.queryByTestId("workbench-add-side")).toBeNull();
  });
});

describe("closing a side chat deletes it, with Undo (the user, 2026-12-24)", () => {
  const openTwo = () => { twoOpen(chat("side-1"), chat("side-2")); render(<ToastHost />); mountBench(); };
  beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });
  afterEach(() => { vi.useRealTimers(); });
  const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

  it("the tab goes at once and says so; the delete is sent only when Undo is over", async () => {
    openTwo();
    fireEvent.change(screen.getByTestId("side-input"), { target: { value: "not sent" } });
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    expect(screen.queryByTestId("workbench-tab-side-1")).toBeNull();
    expect(screen.getByTestId("workbench-tab-overview")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("sideChat.deleted")).toBeInTheDocument();
    await wait(4_000);
    expect(sides.remove).not.toHaveBeenCalled();
    expect(composerDrafts.get("side-1")).toBe("not sent");                          // Undo still has it
    await wait(3_000);
    expect(composerDrafts.has("side-1")).toBe(false);
    expect(sides.remove).toHaveBeenCalledTimes(1);
    expect(sides.remove).toHaveBeenCalledWith("side-1");
    expect(screen.getByTestId("workbench-tab-side-2")).toBeInTheDocument();
  });

  it("Undo puts it back in its place and nothing is deleted, even with a list landing in between", async () => {
    openTwo();
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    await act(async () => { await useWorkbench.getState().loadSides("c1"); });
    expect(screen.queryByTestId("workbench-tab-side-1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "inbox.undo" }));
    expect(useWorkbench.getState().sides.c1.map((c) => c.conversation_id)).toEqual(["side-1", "side-2"]);
    await wait(8_000);
    expect(sides.remove).not.toHaveBeenCalled();
  });

  it("a delete the server refuses puts it back and says so", async () => {
    sides.remove.mockRejectedValueOnce(new Error("offline"));
    openTwo();
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    await wait(7_000);
    expect(screen.getByTestId("workbench-tab-side-1")).toBeInTheDocument();
    expect(screen.getByText("sideChat.deleteFailed")).toBeInTheDocument();
  });

  it("the others keep their names when one goes, Undo brings its name back, and a new one takes the next number", async () => {
    sides.list.mockResolvedValue([chat("side-a"), chat("side-b")]);
    render(<ToastHost />);
    mountBench();
    fireEvent.click(await screen.findByTestId("workbench-tab-side-a"));
    fireEvent.click(screen.getByTestId("workbench-close-side-a"));
    expect(screen.queryByTestId("workbench-tab-side-a")).toBeNull();
    expect(screen.getByTestId("workbench-tab-side-b")).toHaveTextContent('sideChat.tab:{"n":2}');
    sides.create.mockResolvedValue(chat("side-c"));
    await act(async () => { await useWorkbench.getState().startSide("c1"); });
    expect(screen.getByTestId("workbench-tab-side-c")).toHaveTextContent('sideChat.tab:{"n":3}');
    fireEvent.click(screen.getByRole("button", { name: "inbox.undo" }));
    expect(screen.getByTestId("workbench-tab-side-a")).toHaveTextContent('sideChat.tab:{"n":1}');
  });

  it("every side chat of the conversation has its tab, from GET; a press shows it", async () => {
    sides.list.mockResolvedValue([chat("side-a"), chat("side-b")]);
    mountBench();
    fireEvent.click(await screen.findByTestId("workbench-tab-side-b"));
    expect(screen.getByTestId("workbench-tab-side-b")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("side-chat-tab")).toBeInTheDocument();
    expect(screen.queryByTestId("workbench-close-side-a")).toBeNull();      // the × is on the shown one alone
  });
});

describe("what a side chat may do, and the outside-content line (the user, 2026-11-11, B; one press away since 2026-12-27)", () => {
  it("is told by a press on Read-only, the outside line only in a side chat that started marked", async () => {
    sides.list.mockResolvedValue([chat("side-clean"), chat("side-marked", { outside_at_start: true })]);
    mountBench();
    fireEvent.click(await screen.findByTestId("workbench-tab-side-clean"));
    expect(screen.getByTestId("side-chat-tab")).toBeInTheDocument();
    expect(screen.queryByTestId("side-outside")).toBeNull();
    fireEvent.click(screen.getByTestId("workbench-tab-side-marked"));
    const press = screen.getByRole("button", { name: "panelHome.readOnly" });      // its word is always in view
    expect(press).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("sideChat.scope")).not.toBeVisible();
    expect(screen.getByTestId("side-outside")).not.toBeVisible();
    fireEvent.click(press);
    expect(press).toHaveAttribute("aria-expanded", "true");
    expect(document.getElementById(press.getAttribute("aria-controls")!)).toBe(screen.getByTestId("side-limits"));
    expect(screen.getByText("sideChat.scope")).toBeVisible();
    expect(screen.getByTestId("side-outside")).toBeVisible();
    expect(screen.getByTestId("side-outside")).toHaveTextContent("sideChat.outside");
    fireEvent.click(press);
    expect(screen.getByText("sideChat.scope")).not.toBeVisible();
  });
});

describe("the client calls", () => {
  it("POSTs a branch only when there is one, and deletes with ?side_chat=true", async () => {
    const { sideChatsApi } = await vi.importActual<typeof import("../api/sideChats")>("../api/sideChats");
    const fetch = vi.fn(async (_url: string, init: RequestInit) => init.method === "DELETE"
      ? new Response(null, { status: 204 }) : new Response(JSON.stringify(chat("side-1")), { status: 201 }));
    vi.stubGlobal("fetch", fetch);
    try {
      await sideChatsApi.create("c1", 42);
      await sideChatsApi.create("c1");
      await sideChatsApi.remove("side-1");
      const [[u1, i1], [u2, i2], [u3, i3]] = fetch.mock.calls as [string, RequestInit][];
      expect(u1).toMatch(/\/conversations\/c1\/side-chats$/);
      expect([i1.method, JSON.parse(i1.body as string)]).toEqual(["POST", { branch_message_id: 42 }]);
      expect([u2, i2.method, JSON.parse(i2.body as string)]).toEqual([u1, "POST", {}]);
      expect(u3).toMatch(/\/conversations\/side-1\?side_chat=true$/);
      expect(i3.method).toBe("DELETE");
    } finally { vi.unstubAllGlobals(); }
  });
});

// ── SIDE-2 follow-up ─────────────────────────────────────────────────────────

/** Two side chats with a tab each, `first` selected; each tab's socket gets one reply when it is shown. */
function twoOpen(first: SideChat, second: SideChat) {
  sides.list.mockResolvedValue([first, second]);
  useWorkbench.setState({ sides: { c1: [first, second] }, tab: first.conversation_id as never });
}
const replyIn = (id: string, text: string) => act(() => ws.handlers.get(`/ws/arslan/${id}`)!({ type: "history", messages: [
  { message_id: 1, role: "user", content: "Q" }, { message_id: 2, role: "arslan", content: text }] }));
const sendMain = () => fireEvent.keyDown(mainInput(), { key: "Enter" });

describe("from_side_chat on the main send (PR #952)", () => {
  async function broughtBack() {
    await useWorkbench.getState().startSide("c1", 42);
    mountChat();
    mountBench();
    replyIn("side-1", "Snapshots are kept for a year.");
    fireEvent.click(screen.getByTestId("side-bring-back"));
  }

  it("the frame's field is there only for a send that names a side chat", () => {
    expect(sideChatField({ fromSideChat: "side-1" })).toEqual({ from_side_chat: "side-1" });
    expect(sideChatField({ fromClarify: true })).toEqual({});
    expect(sideChatField(undefined)).toEqual({});
  });

  it("a send after Bring back to main names the side chat", async () => {
    await broughtBack();
    fireEvent.change(mainInput(), { target: { value: `${mainInput().value}Check this?` } });
    sendMain();
    expect(onSendMessage).toHaveBeenCalledWith("> Snapshots are kept for a year.\n\nCheck this?", undefined, { fromSideChat: "side-1" });
  });

  it("removing the quote from the input drops it", async () => {
    await broughtBack();
    fireEvent.change(mainInput(), { target: { value: "Something else entirely" } });
    sendMain();
    expect(onSendMessage.mock.calls).toEqual([["Something else entirely", undefined]]);
  });

  it("a normal send has no side chat, and the id is gone after the send that named it", async () => {
    await broughtBack();
    sendMain();
    expect(onSendMessage.mock.calls[0][2]).toEqual({ fromSideChat: "side-1" });
    fireEvent.change(mainInput(), { target: { value: "A new question" } });
    sendMain();
    expect(onSendMessage.mock.calls[1]).toEqual(["A new question", undefined]);
  });

  it("with several side chats open, each bring-back fills the main input, and a marked one is the one named", async () => {
    twoOpen(chat("side-m", { outside_at_start: true }), chat("side-n"));
    mountChat();
    mountBench();
    replyIn("side-m", "From the marked one.");
    fireEvent.click(screen.getByTestId("side-bring-back"));
    fireEvent.click(screen.getByTestId("workbench-tab-side-n"));
    replyIn("side-n", "From the clean one.");
    fireEvent.click(screen.getByTestId("side-bring-back"));          // the more recent one, but clean
    expect(mainInput().value).toBe("> From the marked one.\n\n> From the clean one.\n\n");
    expect((screen.getByTestId("side-input") as HTMLTextAreaElement).value).toBe("");
    expect(ws.sends).toEqual([]);
    sendMain();
    expect(onSendMessage.mock.calls[0][2]).toEqual({ fromSideChat: "side-m" });
  });
});

describe("a side chat's frames stay in its own tab", () => {
  it("a late stream frame for a tab not shown, or closed, is dropped", async () => {
    twoOpen(chat("side-p"), chat("side-q"));
    mountBench();
    const late = ws.handlers.get("/ws/arslan/side-p")!;
    fireEvent.click(screen.getByTestId("workbench-tab-side-q"));
    act(() => { late({ type: "stream_start" }); late({ type: "stream_chunk", content: "LEAKED" }); });
    expect(screen.getByTestId("side-chat-tab")).not.toHaveTextContent("LEAKED");
    expect(screen.queryByTestId("side-streaming")).toBeNull();
    act(() => { useWorkbench.getState().hideSide("c1", "side-p"); });
    act(() => { late({ type: "stream_chunk", content: " more" }); late({ type: "stream_end", message_id: 9 }); });
    fireEvent.click(screen.getByTestId("workbench-tab-side-q"));
    expect(screen.getByTestId("side-chat-tab")).not.toHaveTextContent("LEAKED");
    expect(screen.queryByTestId("side-reply")).toBeNull();
  });
});

describe("a list that lands after a delete", () => {
  it("does not bring the deleted side chat back", async () => {
    const a = chat("side-del-a"), b = chat("side-del-b");
    useWorkbench.setState({ sides: { c1: [a, b] } });
    let land!: (v: SideChat[]) => void;
    sides.list.mockReturnValueOnce(new Promise<SideChat[]>((r) => { land = r; }));
    const loading = useWorkbench.getState().loadSides("c1");      // asked before the delete
    await useWorkbench.getState().deleteSide("c1", "side-del-a");
    land([a, b]);                                                   // the server's answer from before the delete
    await loading;
    expect(useWorkbench.getState().sides.c1.map((c) => c.conversation_id)).toEqual(["side-del-b"]);
  });

  it("a delete that fails leaves it listed", async () => {
    const c = chat("side-del-c");
    useWorkbench.setState({ sides: { c1: [c] } });
    sides.remove.mockRejectedValueOnce(new Error("offline"));
    await expect(useWorkbench.getState().deleteSide("c1", "side-del-c")).rejects.toThrow();
    sides.list.mockResolvedValueOnce([c]);
    await useWorkbench.getState().loadSides("c1");
    expect(useWorkbench.getState().sides.c1.map((x) => x.conversation_id)).toEqual(["side-del-c"]);
  });
});
