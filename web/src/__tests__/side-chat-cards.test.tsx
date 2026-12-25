/**
 * A side chat's turn can wait on a card (v0.1.69): one of its reading tools wants a file in another app's private data.
 * Until then its tab drew none, and the reply hung for half an hour with nothing to see. The card stands in the side
 * chat's own tab, is answered over its own socket, is never the main chat's, and its tab says that something waits.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { files, jobsApi, client, sides, ws } = vi.hoisted(() => ({
  files: { home: vi.fn(), conversationFiles: vi.fn(), changes: vi.fn(), repoChanges: vi.fn() },
  jobsApi: { list: vi.fn(), stop: vi.fn() },
  client: { request: vi.fn() },
  sides: { list: vi.fn(), create: vi.fn(), remove: vi.fn() },
  ws: { handlers: new Map<string, (m: unknown) => void>(), sends: [] as { path: string; frame: unknown }[], away: false },
}));
vi.mock("../api/files", () => ({ filesApi: files }));
vi.mock("../api/tasks", () => ({ backgroundJobsApi: jobsApi }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), ...client }));
vi.mock("../api/sideChats", () => ({ sideChatsApi: sides }));
vi.mock("../components/workbench/OverviewTab", () => ({ default: () => <div data-testid="page" /> }));
vi.mock("../hooks/useWebSocket", async () => {
  const { useEffect } = await import("react");
  return { useWebSocket: (path: string, onMessage: (m: unknown) => void) => {
    ws.handlers.set(path, onMessage);
    useEffect(() => () => { ws.handlers.delete(path); }, [path]);
    return { send: (frame: unknown) => ws.sends.push({ path, frame }), reconnecting: ws.away, setLastMessageId: () => {} };
  } };
});

import type { SideChat } from "../api/sideChats";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useWorkbench, type SideTab } from "../stores/workbenchStore";
import AskSlot from "../components/AskSlot";
import PanelButton from "../components/background/PanelButton";
import Workbench from "../components/workbench/Workbench";
import { ANSWER_GUARD_MS, ToastHost } from "../components/kit";

const SIDE = "/ws/arslan/side-1";
const chat = (id: string): SideChat => ({ conversation_id: id, parent_id: "c1", branch_message_id: 42,
  outside_at_start: false, created_at: "2026-12-24T10:00:00", message_count: 0, last_at: null });
const card = (id = "k1", extra: object = {}) => ({ type: "propose_action", call_id: id, kind: "app_data_file", target: "Notes",
  detail: "/tmp/home/Library/Group Containers/notes/store", options: ["once"], perm_kind: "app_data",
  expires_at: Math.floor(Date.now() / 1000) + 1800, ...extra });
const frame = (f: object) => act(() => { ws.handlers.get(SIDE)!(f); });
const sent = () => ws.sends.map((s) => ({ ...s }));
const waitingCards = () => [...document.querySelectorAll<HTMLElement>("[data-waiting-card]")].map((el) => el.dataset.waitingCard);
/** The cards that draw the keys. */
const withHints = () => [...document.querySelectorAll<HTMLElement>("[data-waiting-card]")].filter((el) => el.textContent?.includes("⌘⏎")).map((el) => el.dataset.waitingCard);
/** Past the hold a card has when it comes up. */
const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(ANSWER_GUARD_MS + 50); });
const mount = async (tab: string = "side-1") => {
  useWorkbench.setState({ tab: tab as SideTab });
  const mainSend = vi.fn();
  render(<><textarea aria-label="main" /><AskSlot send={mainSend} /><PanelButton conversationId="c1" />
    <Workbench conversationId="c1" taskId={null} temporary={false} /><ToastHost /></>);
  await act(async () => { await vi.advanceTimersByTimeAsync(0); });
  return mainSend;
};

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  // The keys answer only a card that is wholly on screen; jsdom lays nothing out.
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ top: 10, bottom: 200, left: 0, right: 300, width: 300, height: 190, x: 0, y: 10, toJSON: () => ({}) });
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: true, tab: "overview", reader: null, extras: [], files: [], sides: { c1: [chat("side-1"), chat("side-2")] },
    sideNumbers: { c1: { "side-1": 1, "side-2": 2 } }, sideWaiting: {}, sideEnded: {}, sideHasKeys: false, sideQuotes: {} });
  files.home.mockResolvedValue({ path: null, project: null });
  files.conversationFiles.mockResolvedValue({ files: [] });
  jobsApi.list.mockResolvedValue({ jobs: [] });
  sides.list.mockResolvedValue([chat("side-1"), chat("side-2")]);
  sides.remove.mockResolvedValue({});
  client.request.mockResolvedValue([]);
  ws.handlers.clear();
  ws.sends.length = 0;
  ws.away = false;
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.clearAllMocks(); });

describe("a card a side chat's turn waits on", () => {
  it("stands in the side chat's tab, above its input, with the main chat's card and its words; the main chat draws none", async () => {
    await mount();
    frame({ type: "stream_start" });
    frame(card());
    const tab = screen.getByTestId("side-chat-tab");
    const shown = within(tab).getByTestId("action-card");
    expect(screen.getAllByTestId("action-card")).toHaveLength(1);
    expect(shown).toHaveAttribute("data-kind", "app_data_file");
    expect(shown).toHaveAttribute("data-look", "step");
    expect(within(shown).getByTestId("action-app-data-touches")).toHaveTextContent("Notes");
    expect(shown.compareDocumentPosition(screen.getByTestId("side-input")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(tab).getByTestId("side-waiting")).toHaveTextContent("process.ra_waiting");
    expect(within(tab).queryByTestId("side-streaming")).toBeNull();      // it doesn't say it is thinking
    expect(useArslanStore.getState().pendingActions).toEqual([]);
  });

  it("a yes goes to the side chat's own socket, once, and the card leaves", async () => {
    const main = await mount();
    frame(card());
    await settle();
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent()).toEqual([{ path: SIDE, frame: { type: "confirm_action", scope: "once", call_id: "k1" } }]);
    expect(main).not.toHaveBeenCalled();
    expect(screen.queryByTestId("action-card")).toBeNull();
    expect(screen.queryByTestId("side-waiting")).toBeNull();
    expect(useWorkbench.getState().sideWaiting).toEqual({});
  });

  it("a No goes there too", async () => {
    await mount();
    frame(card());
    await settle();
    fireEvent.click(screen.getByTestId("action-deny"));
    expect(sent()).toEqual([{ path: SIDE, frame: { type: "cancel_action", call_id: "k1" } }]);
  });

  it("nothing answers a card in its first half second", async () => {
    await mount();
    frame(card());
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent()).toEqual([]);
    expect(screen.getByTestId("action-card")).toBeInTheDocument();
  });

  it("the keys are its own only while the person is in the side chat", async () => {
    await mount();
    frame(card());
    await settle();
    const main = screen.getByLabelText("main");
    act(() => { main.focus(); });
    fireEvent.keyDown(main, { key: "Escape" });
    // A press on something that takes no focus leaves the side chat as well.
    act(() => { screen.getByTestId("side-input").focus(); });
    fireEvent.pointerDown(document.body);
    fireEvent.keyDown(document.body, { key: "Enter", metaKey: true });
    expect(sent()).toEqual([]);
    act(() => { main.focus(); screen.getByTestId("side-input").focus(); });
    // In its input ⌘⏎ is not a yes, as in the main input; Esc is a No.
    fireEvent.keyDown(screen.getByTestId("side-input"), { key: "Enter", metaKey: true });
    expect(sent()).toEqual([]);
    fireEvent.keyDown(screen.getByTestId("side-input"), { key: "Escape" });
    expect(sent()).toEqual([{ path: SIDE, frame: { type: "cancel_action", call_id: "k1" } }]);
  });

  it("answered elsewhere it leaves; out of time it leaves and says so, not that it was refused", async () => {
    await mount();
    frame(card("k1"));
    frame({ type: "card_resolved", call_id: "k1", outcome: "declined", by: "island" });
    expect(screen.queryByTestId("action-card")).toBeNull();
    expect(screen.queryByTestId("side-ask-expired")).toBeNull();
    frame(card("k2", { expires_at: Math.floor(Date.now() / 1000) + 60 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(63_000); });
    expect(screen.queryByTestId("action-card")).toBeNull();
    expect(screen.getByTestId("side-ask-expired")).toHaveTextContent("kit.expiredBody");
    expect(sent()).toEqual([]);
    fireEvent.click(screen.getByTestId("side-ask-expired-close"));
    expect(screen.queryByTestId("side-ask-expired")).toBeNull();
  });

  it.each([["a yes", "action-allow", "confirm_action"], ["a No", "action-deny", "cancel_action"]])("of two in one side chat, %s names the card pressed and leaves the other", async (_, button, type) => {
    await mount();
    frame(card("k1"));
    frame(card("k2"));
    await settle();
    fireEvent.click(screen.getAllByTestId(button)[1]);
    expect(sent()).toEqual([{ path: SIDE, frame: expect.objectContaining({ type, call_id: "k2" }) }]);
    expect(waitingCards()).toEqual(["k1"]);
    frame(card("k3"));
    frame({ type: "card_resolved", call_id: "k1", outcome: "declined", by: "island" });
    expect(waitingCards()).toEqual(["k3"]);
  });

  it("of two in one side chat, the keys are the first one's, and only it draws them", async () => {
    await mount();
    act(() => { screen.getByTestId("side-input").focus(); });
    frame(card("k1"));
    frame(card("k2"));
    await settle();
    expect(withHints()).toEqual(["k1"]);
    fireEvent.keyDown(screen.getByTestId("side-input"), { key: "Escape" });
    expect(sent()).toEqual([{ path: SIDE, frame: { type: "cancel_action", call_id: "k1" } }]);
    expect(withHints()).toEqual(["k2"]);
  });

  it("of two in one side chat, the one whose time ends first leaves first", async () => {
    await mount();
    frame(card("k1", { expires_at: Math.floor(Date.now() / 1000) + 600 }));
    frame(card("k2", { expires_at: Math.floor(Date.now() / 1000) + 60 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(63_000); });
    expect(waitingCards()).toEqual(["k1"]);
  });

  it.each([["the path", {}, "/tmp/home/Library/Group Containers/notes/store"], ["the time left", { expires_at: Math.floor(Date.now() / 1000) + 119 }, 'cards.timeLeft:{"time":"1:5'],
    ["Arslan's reason", { why: "to answer from your notes" }, "to answer from your notes"]])("shows %s", async (_, extra, text) => {
    await mount();
    frame(card("k1", extra));
    expect(screen.getByTestId("action-card")).toHaveTextContent(text);
  });

  it("a No carries the note typed on it", async () => {
    await mount();
    frame(card());
    await settle();
    fireEvent.click(screen.getByTestId("action-note-open"));
    fireEvent.change(screen.getByTestId("action-note-input"), { target: { value: "only the last week" } });
    fireEvent.keyDown(screen.getByTestId("action-note-input"), { key: "Enter" });
    expect(sent()).toEqual([{ path: SIDE, frame: { type: "cancel_action", note: "only the last week", call_id: "k1" } }]);
  });

  it("a new message takes away the line that the last one ran out", async () => {
    await mount();
    act(() => { useWorkbench.getState().setSideEnded("side-1", "expired"); });
    expect(screen.getByTestId("side-ask-expired")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("side-input"), { target: { value: "try again" } });
    fireEvent.click(screen.getByTestId("side-send"));
    expect(screen.queryByTestId("side-ask-expired")).toBeNull();
  });

  it("a new connection starts from the cards the server still has, each once", async () => {
    await mount();
    frame(card("k1"));
    frame(card("k1"));
    expect(screen.getAllByTestId("action-card")).toHaveLength(1);
    frame({ type: "history", messages: [] });
    expect(screen.queryByTestId("action-card")).toBeNull();
    frame(card("k1"));
    expect(screen.getAllByTestId("action-card")).toHaveLength(1);
  });
});

describe("where it says that a side chat waits", () => {
  it("its tab, from its own socket while it is the one shown", async () => {
    await mount();
    expect(screen.queryByTestId("workbench-side-waiting")).toBeNull();
    frame(card());
    expect(within(screen.getByTestId("workbench-tab-side-1")).getByTestId("workbench-side-waiting")).toBeInTheDocument();
    expect(screen.getByTestId("workbench-tab-side-1")).toHaveAccessibleName('sideChat.tab:{"n":1}: process.ra_waiting');
    expect(within(screen.getByTestId("workbench-tab-side-2")).queryByTestId("workbench-side-waiting")).toBeNull();
  });

  it("its tab, from the server while another tab is in front, until it no longer waits", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-2" }, { call_id: "k9", conversation_id: "c7" }]);
    await mount("overview");
    await waitFor(() => expect(within(screen.getByTestId("workbench-tab-side-2")).getByTestId("workbench-side-waiting")).toBeInTheDocument());
    expect(client.request).toHaveBeenCalledWith("/approvals/pending");
    client.request.mockResolvedValue([]);
    await act(async () => { await vi.advanceTimersByTimeAsync(5_100); });
    expect(screen.queryByTestId("workbench-side-waiting")).toBeNull();
  });

  it("the title bar's button while the panel is shut, and a press opens that side chat", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-2" }]);
    useWorkbench.setState({ open: false });
    await mount("overview");
    await waitFor(() => expect(screen.getByTestId("workbench-toggle-waiting")).toBeInTheDocument());
    expect(screen.getByTestId("workbench-toggle")).toHaveAccessibleName('sideChat.tab:{"n":2}: process.ra_waiting');
    fireEvent.click(screen.getByTestId("workbench-toggle"));
    expect(useWorkbench.getState()).toMatchObject({ open: true, tab: "side-2" });
  });

  it("the button says so with the panel shut since the start: the side chats are listed with the conversation, once", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-2" }]);
    useWorkbench.setState({ open: false, sides: {}, sideNumbers: {} });
    await mount("overview");
    await waitFor(() => expect(screen.getByTestId("workbench-toggle-waiting")).toBeInTheDocument());
    expect(sides.list.mock.calls).toEqual([["c1"]]);
    await act(async () => { useWorkbench.getState().show(); });
    await act(async () => { useWorkbench.getState().close(); });
    expect(sides.list, "again when it opens, not when it shuts").toHaveBeenCalledTimes(2);
  });

  it("of two that wait, a press on the button opens the one whose time ends first", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-1", expires_at: Date.now() / 1000 + 900 },
      { call_id: "k2", conversation_id: "side-2", expires_at: Date.now() / 1000 + 300 }]);
    useWorkbench.setState({ open: false });
    await mount("overview");
    await waitFor(() => expect(screen.getByTestId("workbench-toggle-waiting")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("workbench-toggle"));
    expect(useWorkbench.getState()).toMatchObject({ open: true, tab: "side-2" });
  });

  it("the window asks once every five seconds however many side chats there are, and not while it is hidden", async () => {
    const asked = () => client.request.mock.calls.filter(([path]) => path === "/approvals/pending").length;
    await mount("overview");
    const before = asked();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_100); });
    expect(asked() - before).toBe(2);
    const seen = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const shut = asked();
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
    expect(asked()).toBe(shut);
    seen.mockReturnValue("visible");
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(asked()).toBe(shut + 1);
  });

  it("a tab just opened keeps its mark until its own socket has answered, and an answer asked for before it opened changes nothing", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-1" }]);
    await mount("overview");
    await waitFor(() => expect(Object.keys(useWorkbench.getState().sideWaiting)).toEqual(["side-1"]));
    let answer: (rows: unknown[]) => void = () => {};
    client.request.mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });      // asked, and not answered yet
    const old = answer;
    act(() => { useWorkbench.getState().openSide("c1", "side-1"); });
    expect(Object.keys(useWorkbench.getState().sideWaiting)).toEqual(["side-1"]);
    await act(async () => { old([]); });
    expect(Object.keys(useWorkbench.getState().sideWaiting)).toEqual(["side-1"]);
    frame({ type: "history", messages: [] });
    expect(useWorkbench.getState().sideWaiting).toEqual({});
  });

  it("a conversation with no side chat asks the server nothing", async () => {
    sides.list.mockResolvedValue([]);
    useWorkbench.setState({ sides: {} });
    await mount("overview");
    await act(async () => { await vi.advanceTimersByTimeAsync(11_000); });
    expect(client.request).not.toHaveBeenCalledWith("/approvals/pending");
  });
});

describe("how it ended, said only as far as it is known", () => {
  it("declined on the Island while the window was hidden, looked at again after its time: it waits no more", async () => {
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-2", expires_at: Date.now() / 1000 + 60 }]);
    await mount("overview");
    await waitFor(() => expect(screen.getByTestId("workbench-side-waiting")).toBeInTheDocument());
    const seen = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    client.request.mockResolvedValue([]);
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    seen.mockReturnValue("visible");
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); await vi.advanceTimersByTimeAsync(10); });
    expect(useWorkbench.getState().sideEnded).toEqual({ "side-2": "gone" });
  });

  it.each([["the connection is away", () => { ws.away = true; }, 0], ["its clock comes late, the Mac having slept", () => {}, 60_000]])("when %s it is not said to have run out", async (_, how, slept) => {
    how();
    await mount();
    frame(card("k1", { expires_at: Math.floor(Date.now() / 1000) + 60 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    if (slept) vi.setSystemTime(Date.now() + slept);
    await act(async () => { await vi.advanceTimersByTimeAsync(33_000); });
    expect(waitingCards()).toEqual([]);
    expect(screen.queryByTestId("side-ask-expired")).toBeNull();
    expect(screen.getByTestId("side-ask-gone")).toHaveTextContent("sideChat.cardGoneBody");
  });

  it("a No heard only after its time says nothing: it is known that it was answered", async () => {
    await mount();
    frame({ type: "history", messages: [] });
    frame(card("k1", { expires_at: Math.floor(Date.now() / 1000) + 60 }));
    vi.setSystemTime(Date.now() + 61_000);
    frame({ type: "card_resolved", call_id: "k1", outcome: "declined", by: "island" });
    expect(useWorkbench.getState().sideEnded).toEqual({});
  });
});

describe("closing the tab while its card waits", () => {
  it("answers nothing; Undo brings the tab back with its mark, and the card with it", async () => {
    await mount();
    frame(card());
    client.request.mockResolvedValue([{ call_id: "k1", conversation_id: "side-1" }]);
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    expect(screen.queryByTestId("action-card")).toBeNull();
    expect(screen.queryByTestId("workbench-tab-side-1")).toBeNull();
    fireEvent.click(screen.getByText("inbox.undo"));
    await waitFor(() => expect(within(screen.getByTestId("workbench-tab-side-1")).getByTestId("workbench-side-waiting")).toBeInTheDocument());
    fireEvent.click(screen.getByTestId("workbench-tab-side-1"));
    frame({ type: "history", messages: [] });
    frame(card());
    expect(screen.getByTestId("action-card")).toBeInTheDocument();
    expect(sent()).toEqual([]);
    expect(sides.remove).not.toHaveBeenCalled();
  });

  it("a card whose time went by before Undo is gone, and the tab says that it waits no more, not that it ran out: nobody heard", async () => {
    await mount();
    frame({ type: "history", messages: [] });
    frame(card("k1", { expires_at: Date.now() / 1000 + 3 }));
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    await act(async () => { await vi.advanceTimersByTimeAsync(4_000); });
    fireEvent.click(screen.getByText("inbox.undo"));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    fireEvent.click(screen.getByTestId("workbench-tab-side-1"));
    frame({ type: "history", messages: [] });
    expect(screen.queryByTestId("action-card")).toBeNull();
    expect(screen.queryByTestId("workbench-side-waiting")).toBeNull();
    expect(screen.getByTestId("side-ask-gone")).toHaveTextContent("sideChat.cardGoneTitle");
    expect(sent()).toEqual([]);
    fireEvent.click(screen.getByTestId("side-ask-gone-close"));
    expect(screen.queryByTestId("side-ask-gone")).toBeNull();
  });

  it("one that was answered elsewhere while another tab was in front does not say it ran out", async () => {
    await mount();
    frame({ type: "history", messages: [] });
    frame(card());
    client.request.mockResolvedValue([]);                                 // a No from the Island, say
    act(() => { useWorkbench.getState().show("overview"); });
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(screen.queryByTestId("workbench-side-waiting")).toBeNull();
    act(() => { useWorkbench.getState().openSide("c1", "side-1"); });
    frame({ type: "history", messages: [] });
    expect(screen.queryByTestId("side-ask-expired")).toBeNull();
    expect(screen.queryByTestId("side-ask-gone")).toBeNull();
  });

  it("with no Undo the side chat is deleted, which ends its turn; no yes and no No was sent", async () => {
    await mount();
    frame(card());
    fireEvent.click(screen.getByTestId("workbench-close-side-1"));
    await act(async () => { await vi.advanceTimersByTimeAsync(6_500); });
    expect(sides.remove).toHaveBeenCalledWith("side-1");
    expect(sent()).toEqual([]);
    expect(useWorkbench.getState().sideWaiting).toEqual({});
  });
});
