/** A click on a notification of a conversation the window doesn't know yet: a scheduled task's first run while it was hidden. */
import { act, cleanup, renderHook } from "@testing-library/react";
import { useEffect, useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { refreshConversations, useConversationIndex } from "../hooks/useConversationIndex";
import { useNotificationRoutes } from "../hooks/useNotificationRoutes";
import { OPEN_CONVERSATION_EVENT } from "../lib/openConversation";
import { mergeServerConversations, type ServerConversation } from "../lib/sessionPersistence";

const row = (id: string) => ({ conversation_id: id, title: id, message_count: 1, last_at: null }) as unknown as ServerConversation;
const NEW = "scheduled-new";
let server: ServerConversation[];
let list: ReturnType<typeof vi.spyOn>;
const select = vi.fn();

/** App's own wiring: the list hook, the merge into the threads (here a moment later), the routes. `select`'s second
 *  argument: whether the window had the conversation when it was opened. */
function useWindow() {
  const [threads, setThreads] = useState<{ id: string; title: string; history: never[]; archived?: boolean }[]>(
    [{ id: "a", title: "a", history: [] }, { id: "old", title: "old", history: [], archived: true }]);
  const { rows } = useConversationIndex(1_000_000);
  useEffect(() => {
    if (rows.length) setTimeout(() => setThreads((prev) => mergeServerConversations(prev, rows) as typeof prev), 1);
  }, [rows]);
  useNotificationRoutes({ threads, selectConversation: (id) => select(id, threads.some((t) => t.id === id)) });
}

const settle = () => act(async () => { await new Promise((done) => setTimeout(done, 5)); });
const click = async (id: string) => {
  await act(async () => { window.dispatchEvent(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail: id })); });
  await settle();
};

beforeEach(async () => {
  server = [row("a"), row("old")];
  list = vi.spyOn(api, "listConversations").mockImplementation(async () => server);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");       // so nothing polls
  renderHook(() => useWindow());
  await settle();
  expect(list).not.toHaveBeenCalled();
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); select.mockClear(); });

it("asks for the list again, then opens it once the window has it", async () => {
  server = [row(NEW), ...server];
  await click(NEW);
  expect(select.mock.calls).toEqual([[NEW, true]]);
  await click(NEW);
  expect(list).toHaveBeenCalledTimes(1);                   // known by now
});

it("opens nothing for one the server doesn't list, not when it is listed later either", async () => {
  await click(NEW);
  server = [row(NEW), ...server];
  await act(async () => { await refreshConversations(); });
  await settle();
  expect(select).not.toHaveBeenCalled();
});

it("asks nothing for one the window has, an archived one stays closed", async () => {
  await click("a");
  await click("old");
  expect(select.mock.calls).toEqual([["a", true]]);
  expect(list).not.toHaveBeenCalled();
});

it("stays where it is when the list can't be read", async () => {
  list.mockRejectedValue(new Error("down"));
  await click(NEW);
  expect(select).not.toHaveBeenCalled();
});

it("gives way to what was pressed while it was looking", async () => {
  let answer = (_: ServerConversation[]) => {};
  list.mockImplementation(() => new Promise((done) => { answer = done; }));
  await click(NEW);
  await click("a");
  await act(async () => { answer([row(NEW), ...server]); });
  await settle();
  expect(select.mock.calls).toEqual([["a", true]]);
});
