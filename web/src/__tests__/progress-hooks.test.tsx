/** The progress page's data layer (hooks/useProgress.ts): when it asks, what it keeps, and what it drops. The server's answers are
 *  stood in for at `fetch`, so the path, the token and an error's status are the client's own. */
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PROACTIVE_CHANGED } from "../api/proactive";
import { useProgressList, useProgressRun } from "../hooks/useProgress";
import { useAuthStore } from "../stores/authStore";

type Reply = { status?: number; body: unknown };
let replies: Record<string, Reply | Promise<Reply>>;
let asked: string[];

const list = (over: object = {}) => ({ days: 7, waiting: [], totals: { running: 0 }, rows: [{ run_id: 1 }], rows_total: 1, ...over });
const run = (over: object = {}) => ({ run_id: 1, state: "done", crashed: false, ...over });
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
function show(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  act(() => { document.dispatchEvent(new Event("visibilitychange")); });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  asked = [];
  replies = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const path = url.slice(url.indexOf("/progress"));
    asked.push(path);
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer synthetic-token");
    const { status = 200, body } = await replies[path];
    return { ok: status < 400, status, json: async () => body } as Response;
  }));
  useAuthStore.setState({ token: "synthetic-token" });
});
afterEach(() => {
  show("visible");
  vi.useRealTimers();
  vi.unstubAllGlobals();
  useAuthStore.setState({ token: null });
});

describe("useProgressList", () => {
  it("loads the range, says when it is empty, and drops the old range at once", async () => {
    replies["/progress/runs?days=7"] = { body: list({ rows: [], rows_total: 0 }) };
    replies["/progress/runs?days=30"] = { body: list({ days: 30 }) };
    const { result, rerender } = renderHook(({ days }) => useProgressList(days), { initialProps: { days: 7 as 7 | 30 } });
    expect(result.current).toMatchObject({ status: "loading", list: null, empty: false });
    await waitFor(() => expect(result.current).toMatchObject({ status: "ready", empty: true }));
    rerender({ days: 30 });
    expect(result.current).toMatchObject({ status: "loading", list: null });
    await waitFor(() => expect(result.current).toMatchObject({ status: "ready", empty: false, list: { days: 30 } }));
  });

  it("is not empty while a card waits", async () => {
    replies["/progress/runs?days=7"] = { body: list({ rows: [], rows_total: 0, waiting: [{ call_id: "c" }] }) };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    expect(result.current.empty).toBe(false);
  });

  it.each([
    ["a run goes", { totals: { running: 1 } }, 10_000], ["a card waits", { waiting: [{ call_id: "c" }] }, 10_000], ["nothing goes", {}, 30_000],
  ])("asks again while %s", async (_, over, every) => {
    replies["/progress/runs?days=7"] = { body: list(over) };
    const { result, unmount } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    await tick(every - 1_000);
    expect(asked).toHaveLength(1);
    await tick(1_100);
    expect(asked).toHaveLength(2);
    show("hidden");
    await tick(every * 3);
    expect(asked).toHaveLength(2);                                              // nobody looks
    show("visible");
    expect(asked).toHaveLength(3);
    unmount();
    await tick(every * 3);
    expect(asked).toHaveLength(3);                                              // it left
  });

  it("asks at once when a card or a reminder changes, and once more for a server that wasn't done", async () => {
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    act(() => { window.dispatchEvent(new Event(PROACTIVE_CHANGED)); });
    expect(asked).toHaveLength(2);
    await tick(1_600);
    expect(asked).toHaveLength(3);
  });

  it("lets a slow older answer never replace a newer one", async () => {
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    let late!: (reply: Reply) => void;
    replies["/progress/runs?days=7"] = new Promise((done) => { late = done; });
    act(() => { window.dispatchEvent(new Event(PROACTIVE_CHANGED)); });
    replies["/progress/runs?days=7"] = { body: list({ rows_total: 3 }) };
    await tick(1_600);
    expect(result.current.list?.rows_total).toBe(3);
    late({ body: list({ rows_total: 2 }) });
    await tick(50);
    expect(result.current.list?.rows_total).toBe(3);
  });

  it("takes the answers there are when changes come faster than they do", async () => {
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    const answers: ((reply: Reply) => void)[] = [];
    for (let change = 0; change < 3; change += 1) {
      replies["/progress/runs?days=7"] = new Promise((done) => { answers.push(done); });
      act(() => { window.dispatchEvent(new Event(PROACTIVE_CHANGED)); });
    }
    expect(asked).toHaveLength(4);
    answers[1]({ body: list({ rows_total: 12 }) });
    await tick(50);
    expect(result.current.list?.rows_total).toBe(12);                         // though a newer one is under way
    answers[0]({ body: list({ rows_total: 11 }) });
    await tick(50);
    expect(result.current.list?.rows_total).toBe(12);
    answers[2]({ body: list({ rows_total: 13 }) });
    await tick(50);
    expect(result.current.list?.rows_total).toBe(13);
  });

  it("gives up on a request that never answers after a minute, and asks again", async () => {
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    let late!: (reply: Reply) => void;
    replies["/progress/runs?days=7"] = new Promise((done) => { late = done; });
    act(() => result.current.reload());
    await tick(59_000);
    expect(asked).toHaveLength(2);
    expect(result.current.stale).toBe(false);
    await tick(1_100);
    expect(result.current).toMatchObject({ status: "ready", stale: true, list: { rows_total: 1 } });
    replies["/progress/runs?days=7"] = { body: list({ rows_total: 2 }) };
    await tick(30_100);
    expect(result.current).toMatchObject({ stale: false, list: { rows_total: 2 } });
    late({ body: list({ rows_total: 9 }) });
    await tick(50);
    expect(result.current.list?.rows_total).toBe(2);
  });

  it("waits for a slow answer instead of asking again", async () => {
    let late!: (reply: Reply) => void;
    replies["/progress/runs?days=7"] = new Promise((done) => { late = done; });
    const { result } = renderHook(() => useProgressList(7));
    await tick(55_000);
    expect(asked).toHaveLength(1);
    late({ body: list() });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    await tick(30_100);
    expect(asked).toHaveLength(2);
  });

  it("asks for nothing while the window is hidden, whatever changes, and once when it shows", async () => {
    show("hidden");
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    act(() => { window.dispatchEvent(new Event(PROACTIVE_CHANGED)); });
    await tick(65_000);
    expect(asked).toEqual([]);
    expect(result.current.status).toBe("loading");
    show("visible");
    await waitFor(() => expect(result.current.status).toBe("ready"));
    expect(asked).toHaveLength(1);
  });

  it("keeps what it shows when a refresh fails, says so, and recovers", async () => {
    replies["/progress/runs?days=7"] = { body: list() };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    replies["/progress/runs?days=7"] = { status: 500, body: { detail: "down" } };
    act(() => result.current.reload());
    await waitFor(() => expect(result.current).toMatchObject({ status: "ready", stale: true, list: { rows_total: 1 } }));
    replies["/progress/runs?days=7"] = { body: list({ rows_total: 2 }) };
    act(() => result.current.reload());
    await waitFor(() => expect(result.current).toMatchObject({ stale: false, error: null, list: { rows_total: 2 } }));
  });

  it("is an error, with its status, when nothing was loaded yet", async () => {
    replies["/progress/runs?days=7"] = { status: 401, body: { detail: "no" } };
    const { result } = renderHook(() => useProgressList(7));
    await waitFor(() => expect(result.current).toMatchObject({ status: "error", stale: false, error: { status: 401 } }));
  });
});

describe("useProgressRun", () => {
  it("asks for nothing until a run is open, and never shows one run's answer as another's", async () => {
    let late!: (reply: Reply) => void;
    replies["/progress/runs/1"] = new Promise((done) => { late = done; });
    replies["/progress/runs/2"] = { body: run({ run_id: 2 }) };
    const { result, rerender } = renderHook(({ id }) => useProgressRun(id), { initialProps: { id: null as number | null } });
    expect(result.current.status).toBe("idle");
    expect(asked).toEqual([]);
    rerender({ id: 1 });
    rerender({ id: 2 });
    await waitFor(() => expect(result.current.run?.run_id).toBe(2));
    late({ body: run({ run_id: 1 }) });
    await tick(50);
    expect(result.current.run?.run_id).toBe(2);
    rerender({ id: null });
    expect(result.current).toMatchObject({ status: "idle", run: null });
  });

  it("asks again while it runs, and less often once it has ended: its summary can come later", async () => {
    replies["/progress/runs/1"] = { body: run({ state: "running" }) };
    const { result } = renderHook(() => useProgressRun(1));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    replies["/progress/runs/1"] = { body: run({ state: "stopped", crashed: true }) };
    await tick(10_100);
    await waitFor(() => expect(result.current).toMatchObject({ crashed: true, run: { state: "stopped" } }));
    await tick(29_000);
    expect(asked).toHaveLength(2);
    replies["/progress/runs/1"] = { body: run({ state: "running" }) };
    await tick(1_200);
    expect(asked).toHaveLength(3);
    await waitFor(() => expect(result.current).toMatchObject({ crashed: false, run: { state: "running" } }));
  });

  it("says a run that isn't there is missing, also when it was shown before", async () => {
    replies["/progress/runs/1"] = { body: run() };
    const { result } = renderHook(() => useProgressRun(1));
    await waitFor(() => expect(result.current.status).toBe("ready"));
    replies["/progress/runs/1"] = { status: 404, body: { detail: { code: "run_not_found" } } };
    act(() => result.current.reload());
    await waitFor(() => expect(result.current).toMatchObject({ status: "missing", run: null }));
  });
});
