/**
 * A message sent while the connection is away stays on screen. It waits in the socket's outbox and is answered once the
 * connection is back; but the history that comes first replaced everything shown, the message included, so the answer
 * stood there without its question until the conversation was opened again. It goes out once that history is here.
 */
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReconnectingSocket } from "../api/ws";
import { useSideChat } from "../hooks/useSideChat";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

class FakeWS {
  static made: FakeWS[] = [];
  static OPEN = 1; static CONNECTING = 0;
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor() { FakeWS.made.push(this); }
  send(d: string) { this.sent.push(JSON.parse(d)); }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(); }
  frame(f: unknown) { this.onmessage?.({ data: JSON.stringify(f) }); }
  drop() { this.readyState = 3; this.onclose?.({ code: 1006 }); }
}
const last = () => FakeWS.made[FakeWS.made.length - 1];
const row = (message_id: number, role: string, content: string) => ({ message_id, role, content, spawn_id: null });
const history = (...messages: unknown[]) => ({ type: "history", messages });
const BEFORE = [row(1, "user", "first question"), row(2, "arslan", "first answer")];

beforeEach(() => {
  FakeWS.made = [];
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeWS as unknown as typeof WebSocket);
  useArslanStore.setState(initialArslanState(), true);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("the main chat", () => {
  const store = () => useArslanStore.getState();
  const shown = () => store().items.filter((it) => it.kind === "message").map((it) => it.content);
  const went = () => FakeWS.made.flatMap((ws) => ws.sent).filter((f) => f.type === "user_message").map((f) => f.content);
  const connect = () => {
    const socket = new ReconnectingSocket("/ws/arslan/c1", { onMessage: (m) => store().handleFrame(m as never) });
    socket.connect();
    return socket;
  };
  /** As App sends: the message is shown, then goes out. */
  const say = (socket: ReconnectingSocket, content: string) => {
    store().addUserMessage(content, undefined, content);
    store().setThinking(true);
    if (socket.send({ type: "user_message", content }) === false) store().lastSentAheadOfHistory();
  };

  it("keeps what was sent while the connection was away, below the history and still waiting for its answer", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    last().drop();
    say(socket, "second question");
    say(socket, "third question");
    vi.advanceTimersByTime(600_000);
    last().open();
    expect(went()).toEqual([]);
    last().frame(history(...BEFORE));
    expect(went()).toEqual(["second question", "third question"]);
    expect(shown()).toEqual(["first question", "first answer", "second question", "third question"]);
    expect(store().thinking).toBe(true);
    last().frame({ type: "stream_start", source: "arslan", run_id: 2 });
    expect(store().workStartedAt).toBe(Date.now());        // its turn begins now, not when he wrote it
  });

  it("a reply that still runs keeps its own start when a message waited", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    last().drop();
    say(socket, "second question");
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE));
    last().frame({ type: "run_in_progress", run_id: 2, age_ms: 600_000 });
    expect(store().workStartedAt).toBe(Date.now() - 600_000);
  });

  it("a history the window can't take still lets what waits go out", () => {
    const socket = new ReconnectingSocket("/ws/arslan/c1", { onMessage: () => { throw new Error("no"); } });
    socket.connect();
    socket.send({ type: "user_message", content: "early question" });
    last().open();
    expect(() => last().frame(history())).toThrow("no");
    expect(went()).toEqual(["early question"]);
  });

  it("a connection that dies before its history leaves the message for the next one: sent once, shown once", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    last().drop();
    say(socket, "second question");
    vi.advanceTimersByTime(5000);
    last().open();
    last().drop();
    expect(went()).toEqual([]);
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE));
    expect(went()).toEqual(["second question"]);
    expect(shown()).toEqual(["first question", "first answer", "second question"]);
    expect(FakeWS.made).toHaveLength(3);
  });

  it("one sent while the connection is closing waits like the others", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    last().close();
    say(socket, "second question");
    last().drop();
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE));
    expect(went()).toEqual(["second question"]);
    expect(shown()).toEqual(["first question", "first answer", "second question"]);
  });

  it("leaving the conversation before its history sends what waits, and answers a ping before it", () => {
    const socket = connect();
    last().open();
    last().frame({ type: "ping", ts: 1 });
    expect(last().sent).toEqual([{ type: "pong", ts: 1 }]);
    say(socket, "early question");
    socket.close();
    expect(went()).toEqual(["early question"]);
  });

  it("keeps it on a new connection that is open but has not brought its history yet", () => {
    const socket = connect();
    last().open();
    say(socket, "early question");
    last().frame(history());
    expect(shown()).toEqual(["early question"]);
    last().frame({ type: "message", ...row(1, "arslan", "early answer") });
    last().drop();
    vi.advanceTimersByTime(5000);
    last().open();
    say(socket, "early again");                   // the first connection's history is not this one's
    expect(went()).toEqual(["early question"]);
    last().frame(history(row(1, "user", "early question")));
    expect(shown()).toEqual(["early question", "early again"]);
    expect(went()).toEqual(["early question", "early again"]);
  });

  it("shows it once when the connection goes a second time: that history holds it", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    last().drop();
    say(socket, "second question");
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE));
    last().drop();
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE, row(3, "user", "second question")));
    expect(shown()).toEqual(["first question", "first answer", "second question"]);
  });

  it("one sent over a working connection is not kept twice", () => {
    const socket = connect();
    last().open();
    last().frame(history(...BEFORE));
    say(socket, "second question");
    last().drop();
    vi.advanceTimersByTime(5000);
    last().open();
    last().frame(history(...BEFORE, row(3, "user", "second question")));
    expect(shown()).toEqual(["first question", "first answer", "second question"]);
    expect(store().thinking).toBe(false);
  });
});

describe("a side chat", () => {
  it("a message that waited is not marked failed by a connection that ended in an error", () => {
    const { result } = renderHook(() => useSideChat("side1"));
    act(() => result.current.send("side question"));
    act(() => { last().open(); last().frame({ type: "error", message: "no" }); last().drop(); });
    act(() => { vi.advanceTimersByTime(5000); });
    act(() => { last().open(); last().frame(history()); });
    expect(result.current.lines).toEqual([expect.objectContaining({ text: "side question" })]);
    expect(result.current.lines[0]).not.toHaveProperty("failed");
    expect(result.current.busy).toBe(true);
  });

  it("does the same, and shows it once after a second history", () => {
    const { result } = renderHook(() => useSideChat("side1"));
    const shown = () => result.current.lines.map((l) => l.text);
    act(() => { last().open(); last().frame(history(...BEFORE)); });
    act(() => last().drop());
    act(() => result.current.send("side question"));
    act(() => { vi.advanceTimersByTime(5000); });
    act(() => { last().open(); last().frame(history(...BEFORE)); });
    expect(shown()).toEqual(["first question", "first answer", "side question"]);
    expect(result.current.busy).toBe(true);
    act(() => last().drop());
    act(() => { vi.advanceTimersByTime(5000); });
    act(() => { last().open(); last().frame(history(...BEFORE, row(3, "user", "side question"))); });
    expect(shown()).toEqual(["first question", "first answer", "side question"]);
    expect(result.current.busy).toBe(false);
  });
});
