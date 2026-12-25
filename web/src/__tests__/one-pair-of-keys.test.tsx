/**
 * The window has one pair of answer keys (⌘⏎, Esc) for all its waiting cards: the main chat's and a side chat's. A press that
 * answers one must never land on another, wherever that one is (the review of #1547: two presses in a side chat, and the second
 * said yes to a command in the main chat). Both are drawn here as App draws them, side by side.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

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
import ConversationStage from "../components/conversation/ConversationStage";
import Workbench from "../components/workbench/Workbench";
import { ANSWER_GUARD_MS, ConfirmSheet, Dialog, ToastHost } from "../components/kit";
import { cardDrafts } from "../components/kit/cardLook";
import RenameInput from "../components/RenameInput";
import { SearchField } from "../components/SidebarSearch";

const SIDE = "/ws/arslan/side-1";
const chat = (id: string): SideChat => ({ conversation_id: id, parent_id: "c1", branch_message_id: 42,
  outside_at_start: false, created_at: "2026-12-24T10:00:00", message_count: 0, last_at: null });
const card = (id = "k1", extra: object = {}) => ({ type: "propose_action", call_id: id, kind: "app_data_file", target: "Notes",
  detail: "/tmp/home/Library/Group Containers/notes/store", options: ["once"], perm_kind: "app_data",
  expires_at: Math.floor(Date.now() / 1000) + 1800, ...extra });
const frame = (f: object) => act(() => { ws.handlers.get(SIDE)!(f); });
const sent = () => ws.sends.map((s) => ({ ...s }));
/** The cards that draw the keys. */
const withHints = () => [...document.querySelectorAll<HTMLElement>("[data-waiting-card]")].filter((el) => el.textContent?.includes("⌘⏎")).map((el) => el.dataset.waitingCard);
/** Past the hold a card has when it comes up. */
const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(ANSWER_GUARD_MS + 50); });
const mainCard = (id = "m1", extra: object = {}) => ({ type: "propose_run_command", call_id: id, command: "rm -r build", argv: [], pretty: "rm -r build",
  reason: "x", options: ["once"], perm_kind: "command", expires_at: Math.floor(Date.now() / 1000) + 1800, ...extra });
const toMain = (f: object) => act(() => { (useArslanStore.getState() as unknown as { handleFrame: (f: unknown) => void }).handleFrame(f); });
const cardOf = (id: string) => document.querySelector<HTMLElement>(`[data-waiting-card="${id}"]`)!;
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const press = (key: string) => fireEvent.keyDown(document.body, { key, metaKey: key === "Enter" });
/** The last press was in the side chat, on nothing that takes the focus. */
const inSide = () => { act(() => { (document.activeElement as HTMLElement | null)?.blur(); }); fireEvent.pointerDown(screen.getByTestId("side-chat-tab")); };

let main: Mock<(frame: Record<string, unknown>) => void>;
const mount = async () => {
  useWorkbench.setState({ tab: "side-1" as SideTab });
  main = vi.fn<(frame: Record<string, unknown>) => void>();
  render(<><p>elsewhere</p>
    <ConversationStage send={main} conversationId="c1" temporary={false} onOpenConversation={() => {}} onOpenModelSettings={() => {}}>
      {({ header, footer }) => <div>{header}<p>messages</p>{footer}</div>}</ConversationStage>
    <Workbench conversationId="c1" taskId={null} temporary={false} /><ToastHost /></>);
  await wait(0);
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

const KEYS = [["Enter", "confirm_action"], ["Escape", "cancel_action"]] as const;

describe("a card in the main chat and one in a side chat", () => {
  it.each(KEYS.flatMap(([key, type]) => [0, 120].map((gap) => [key, gap, type] as const)))("%s twice, %i ms apart, answers the side chat's only", async (key, gap, type) => {
    await mount(); toMain(mainCard()); frame(card()); await settle(); inSide();
    press(key);
    if (gap) await wait(gap);
    press(key);
    expect(sent()).toEqual([{ path: SIDE, frame: expect.objectContaining({ type, call_id: "k1" }) }]);
    expect(main).not.toHaveBeenCalled();
    await settle();
    press(key);                              // past the hold it is the main chat's turn
    expect(main).toHaveBeenCalledTimes(1);
  });

  const LEAVES: [string, () => void | Promise<void>][] = [
    ["the Island's No", () => frame({ type: "card_resolved", call_id: "k1", outcome: "declined", by: "island" })],
    ["its time running out", async () => { for (let i = 0; cardOf("k1") && i < 700; i++) await wait(100); }],
    ["its tab being closed", () => { fireEvent.click(screen.getByTestId("workbench-close-side-1")); }],
    ["another tab", () => { act(() => { useWorkbench.getState().show("overview"); }); }],
    ["the panel being shut", () => { act(() => { useWorkbench.getState().close(); }); }],
    ["a file opened over it", () => { act(() => { useWorkbench.getState().openReader({ kind: "text", name: "a", text: "b" }); }); }],
  ];
  it.each(LEAVES.flatMap(([how, leave]) => KEYS.map(([key]) => [how, key, leave] as const)))("the side chat's leaves by %s, and %s just after is nobody's", async (_, key, leave) => {
    await mount(); toMain(mainCard());
    frame(card("k1", { expires_at: Math.floor(Date.now() / 1000) + 60 }));
    await settle(); inSide();
    await leave();
    await wait(0);
    if (cardOf("k1") && !useWorkbench.getState().reader) throw new Error("it did not leave");
    press(key);
    expect(main).not.toHaveBeenCalled();
    await settle(); press(key);
    expect(main).toHaveBeenCalledTimes(1);
    expect(sent()).toEqual([]);
    const undo = screen.queryByText("inbox.undo");             // a closed side chat's id stays closed for the window's life
    if (undo) fireEvent.click(undo);
  });

  it("a click on one and at once on the other answers the first only, either way round", async () => {
    await mount(); toMain(mainCard()); frame(card()); await settle();
    fireEvent.click(within(cardOf("k1")).getByTestId("action-allow"));
    fireEvent.click(within(cardOf("m1")).getByTestId("runcmd-run"));
    expect(sent()).toHaveLength(1);
    expect(main).not.toHaveBeenCalled();
    frame(card("k2")); await settle();
    fireEvent.click(within(cardOf("m1")).getByTestId("runcmd-run"));
    fireEvent.click(within(cardOf("k2")).getByTestId("action-allow"));
    expect(main).toHaveBeenCalledTimes(1);
    expect(sent()).toHaveLength(1);
  });

  it("the keys, and their marks, are the card's where the person is, whichever came last", async () => {
    await mount(); toMain(mainCard()); frame(card()); await settle();
    fireEvent.pointerDown(screen.getByText("elsewhere"));
    expect(withHints()).toEqual(["m1"]);
    inSide();
    expect(withHints()).toEqual(["k1"]);
    toMain({ type: "card_resolved", call_id: "m1", outcome: "declined", by: "island" });
    toMain(mainCard("m2")); await settle();                    // it comes up while the person is in the side chat
    expect(withHints()).toEqual(["k1"]);
    press("Enter");
    expect(main).not.toHaveBeenCalled();
    expect(sent()).toHaveLength(1);
    expect(withHints()).toEqual(["m2"]);
  });

  it("a file over the side chat takes the keys from its card, and gives them back", async () => {
    await mount(); toMain(mainCard()); frame(card()); await settle(); inSide();
    act(() => { useWorkbench.getState().openReader({ kind: "text", name: "a", text: "b" }); });
    expect(withHints()).toEqual(["m1"]);
    await settle(); press("Escape");
    expect(main).toHaveBeenCalledTimes(1);
    expect(sent()).toEqual([]);
    act(() => { useWorkbench.getState().closeReader(); });
    expect(withHints()).toEqual(["k1"]);
    press("Escape");                         // uncovered just now: not for it either
    expect(sent()).toEqual([]);
  });

  it("what is typed on the side chat's card stays while the main chat's come and go, and its tab is left and opened again", async () => {
    await mount(); frame(card()); await settle();
    fireEvent.click(screen.getByTestId("action-note-open"));
    fireEvent.change(screen.getByTestId("action-note-input"), { target: { value: "half a" } });
    toMain(mainCard()); await settle();
    toMain({ type: "card_resolved", call_id: "m1", outcome: "declined", by: "island" });
    act(() => { useWorkbench.getState().show("overview"); });
    act(() => { useWorkbench.getState().openSide("c1", "side-1"); });
    frame({ type: "history", messages: [] }); frame(card());
    expect(cardDrafts.get("k1")?.note).toBe("half a");
    frame({ type: "card_resolved", call_id: "k1", outcome: "declined", by: "island" });
    expect(cardDrafts.has("k1"), "gone with the card").toBe(false);
  });
});

describe("a dialog over a waiting card", () => {
  const closed = vi.fn(), confirmed = vi.fn();
  const inFront = (what: "dialog" | "confirm" | null) => <>
    <Dialog open={what === "dialog"} onClose={closed} title="A form">text</Dialog>
    <ConfirmSheet open={what === "confirm"} options={{ title: "Sure?", action: "Go" }} onAnswer={confirmed} /></>;
  let front: ReturnType<typeof render>;
  const show = (what: "dialog" | "confirm" | null) => { front.rerender(inFront(what)); act(() => { (document.activeElement as HTMLElement | null)?.blur(); }); };
  beforeEach(() => { closed.mockReset(); confirmed.mockReset(); });
  const open = async (what: "dialog" | "confirm") => { await mount(); front = render(inFront(null)); show(what); };
  const nobody = () => { expect(main).not.toHaveBeenCalled(); expect(sent()).toEqual([]); };

  it.each([["the main chat", () => toMain(mainCard())], ["a side chat", () => { frame(card()); inSide(); }]])("keeps the keys when a card comes up in %s meanwhile", async (_, comes) => {
    await open("dialog"); comes(); await settle();
    press("Enter");                          // a dialog with nothing to submit: nobody's
    nobody();
    press("Escape");
    expect(closed).toHaveBeenCalledTimes(1);
    nobody();
  });

  it("a confirm sheet too: Command-Return is its yes, not the card's", async () => {
    await open("confirm"); toMain(mainCard()); await settle();
    press("Enter");
    expect(confirmed.mock.calls).toEqual([[true]]);
    nobody();
  });

  it.each(KEYS.flatMap(([key]) => [0, 120].map((gap) => [key, gap] as const)))("%s just after it closes (%i ms) is no answer to the card behind it", async (key, gap) => {
    await open("dialog"); toMain(mainCard()); await settle();
    press("Escape"); show(null);
    if (gap) await wait(gap);
    press(key);
    nobody();
    await settle(); press(key);
    expect(main).toHaveBeenCalledTimes(1);
  });

  it("the card that waited before it opened gets the keys back when it has closed, and only then", async () => {
    await mount(); toMain(mainCard()); await settle();
    front = render(inFront(null)); show("dialog");
    toMain({ type: "card_resolved", call_id: "m1", outcome: "declined", by: "island" });
    toMain(mainCard("m2")); await settle();          // the next one comes up under it
    press("Escape"); expect(closed).toHaveBeenCalledTimes(1);
    nobody();
    show(null); await settle(); press("Escape");
    expect(main).toHaveBeenCalledTimes(1);
  });

  it("a card that comes up under two dialogs is below both: closing the upper one gives the keys to the lower", async () => {
    await open("dialog");
    const over = vi.fn();
    const upper = render(<Dialog open onClose={over} title="Another">more</Dialog>);
    toMain(mainCard()); await settle();
    upper.unmount(); act(() => { (document.activeElement as HTMLElement | null)?.blur(); });
    await settle(); press("Escape");
    expect(closed).toHaveBeenCalledTimes(1);
    nobody();
  });

  it("of two dialogs the one opened last has the keys, with a card come up in between", async () => {
    await open("dialog"); toMain(mainCard());
    const over = vi.fn();
    render(<Dialog open onClose={over} title="Another">more</Dialog>);
    act(() => { (document.activeElement as HTMLElement | null)?.blur(); });
    await settle(); press("Escape");
    expect(over).toHaveBeenCalledTimes(1);
    expect(closed).not.toHaveBeenCalled();
    nobody();
  });
});

it("a second Esc just after one that closed the panel's \"+\" menu is no No to the main chat's card", async () => {
  await mount(); toMain(mainCard()); await settle();
  fireEvent.click(screen.getByTestId("workbench-add"));
  expect(screen.getAllByRole("menuitem").length).toBeGreaterThan(0);
  act(() => { (document.activeElement as HTMLElement | null)?.blur(); });
  press("Escape");
  expect(screen.queryAllByRole("menuitem")).toEqual([]);
  await wait(120); press("Escape");
  expect(main).not.toHaveBeenCalled();
  await settle(); press("Escape");
  expect(main).toHaveBeenCalledTimes(1);
});

describe("Esc that something else takes while a card waits", () => {
  const esc = (at: Element) => fireEvent.keyDown(at, { key: "Escape" });
  /** `field` before the first Esc; after it the second goes to where the focus would be. */
  const twice = async (field: Element) => {
    esc(field); await wait(120);
    esc(document.contains(field) ? field : document.body); await wait(0);
    expect(main).not.toHaveBeenCalled();
    await settle(); esc(document.body);
    expect(main).toHaveBeenCalledTimes(1);
  };

  it("in the search field: twice clears it and answers nothing", async () => {
    await mount(); toMain(mainCard()); await settle();
    const cleared = vi.fn();
    render(<SearchField value="invoice" onChange={cleared} />);
    await twice(screen.getByTestId("sidebar-search"));
    expect(cleared).toHaveBeenCalledWith("");
  });

  it("in a rename: twice ends it and answers nothing", async () => {
    await mount(); toMain(mainCard()); await settle();
    const field = render(<RenameInput value="Trip" onRename={() => {}} onClose={() => field.unmount()} testId="rename" />);
    await twice(screen.getByTestId("rename"));
  });

  it("in the card's own note: twice closes it and answers nothing", async () => {
    await mount(); toMain(mainCard()); await settle();
    fireEvent.click(screen.getByTestId("runcmd-note-open"));
    await twice(screen.getByTestId("runcmd-note-input"));
    expect(screen.queryByTestId("runcmd-note-input")).toBeNull();
  });

  it("once in the composer is still a No, at once", async () => {
    await mount(); toMain(mainCard()); await settle();
    render(<textarea aria-label="composer" />);
    esc(screen.getByLabelText("composer"));
    expect(main).toHaveBeenCalledTimes(1);
  });
});
