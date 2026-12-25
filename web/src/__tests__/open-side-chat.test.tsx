/** "Open in Arslan" on a side chat's card in the Island: its main chat opens, with the side chat's tab in front. */
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sideChatsApi, type SideChat } from "../api/sideChats";
import { useNotificationRoutes } from "../hooks/useNotificationRoutes";
import { OPEN_CONVERSATION_EVENT } from "../lib/openConversation";
import { useWorkbench } from "../stores/workbenchStore";

const chat = (id: string, parent: string): SideChat => ({
  conversation_id: id, parent_id: parent, branch_message_id: 1, outside_at_start: false,
  created_at: "2026-01-01T00:00:00Z", message_count: 1, last_at: null,
});
const threads = [{ id: "a" }, { id: "b" }, { id: "old", archived: true }];
let server: Record<string, SideChat[]>;
let list: ReturnType<typeof vi.spyOn>;
const select = vi.fn();
const clean = useWorkbench.getState();

const press = async (id: string) => {
  await act(async () => { window.dispatchEvent(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail: id })); });
  await act(async () => { await new Promise((done) => setTimeout(done, 5)); });
};

beforeEach(() => {
  server = { b: [chat("side-b1", "b")] };
  list = vi.spyOn(sideChatsApi, "list").mockImplementation(async (parent: string) => server[parent] ?? []);
  useWorkbench.setState({ ...clean, sides: {}, sideNumbers: {}, rows: {}, at: "a", open: false, tab: "overview", reader: null }, true);
  renderHook(() => useNotificationRoutes({ threads, selectConversation: select }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); select.mockClear(); });

describe("opening a side chat from outside the window", () => {
  it("opens its main chat with its tab, though the panel had not loaded that chat's list", async () => {
    await press("side-b1");
    expect(select.mock.calls).toEqual([["b"]]);
    const panel = useWorkbench.getState();
    expect([panel.at, panel.open, panel.tab]).toEqual(["b", true, "side-b1"]);
    expect(panel.rows.a.tab, "the chat being left keeps its own tab").toBe("overview");
  });

  it("asks the chat it is already listed under first", async () => {
    useWorkbench.setState({ sides: { b: server.b } });
    await press("side-b1");
    expect(list.mock.calls[0]).toEqual(["b"]);
    expect(select).toHaveBeenCalledWith("b");
  });

  it("opens nothing for one the server no longer lists, also when the panel still does", async () => {
    useWorkbench.setState({ sides: { b: server.b } });
    server = {};
    await press("side-b1");
    expect(select).not.toHaveBeenCalled();
    expect(useWorkbench.getState().open).toBe(false);
  });

  it("opens nothing for one in its six seconds of Undo, and does for the same one put back", async () => {
    await useWorkbench.getState().loadSides("b");
    const undo = useWorkbench.getState().hideSide("b", "side-b1");
    await press("side-b1");
    expect(select).not.toHaveBeenCalled();
    expect(useWorkbench.getState().sides.b).toEqual([]);
    undo();
    await press("side-b1");
    expect(select).toHaveBeenCalledWith("b");
  });

  it("does not look under an archived main chat", async () => {
    server = { old: [chat("side-o1", "old")] };
    await press("side-o1");
    expect(select).not.toHaveBeenCalled();
    expect(list.mock.calls.map(([parent]) => parent)).toEqual(["a", "b"]);
  });

  it("goes on past a chat whose list can't be read, and opens nothing when none can", async () => {
    list.mockImplementation(async (parent: string) => { if (parent === "a") throw new Error("down"); return server[parent] ?? []; });
    await press("side-b1");
    expect(select).toHaveBeenCalledWith("b");
    select.mockClear();
    list.mockRejectedValue(new Error("down"));
    await press("side-b1");
    expect(select).not.toHaveBeenCalled();
  });

  it("gives way to what was pressed while it was looking", async () => {
    let answer = (_: SideChat[]) => {};
    list.mockImplementation((parent: string) => (parent === "a" ? new Promise((done) => { answer = done; }) : Promise.resolve(server[parent] ?? [])));
    await press("side-b1");
    await press("a");
    await act(async () => { answer([]); });
    await waitFor(() => expect(list).toHaveBeenCalledWith("b"));
    await act(async () => { await new Promise((done) => setTimeout(done, 5)); });
    expect(select.mock.calls).toEqual([["a"]]);
  });

  it("asks nothing for an ordinary conversation", async () => {
    await press("a");
    await press("unknown");
    expect(select.mock.calls).toEqual([["a"]]);
    expect(list).not.toHaveBeenCalled();
  });
});
