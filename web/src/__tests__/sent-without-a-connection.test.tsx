/**
 * A message sent while the connection is away stays on screen. It waits in the socket's outbox and is answered once the
 * connection is back; but the history that comes first replaced everything shown, the message included, so the answer
 * stood there without its question until the conversation was opened again.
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
    vi.advanceTimersByTime(5000);
    last().open();
    expect(last().sent.filter((f) => f.type === "user_message").map((f) => f.content)).toEqual(["second question", "third question"]);
    last().frame(history(...BEFORE));
    expect(shown()).toEqual(["first question", "first answer", "second question", "third question"]);
    expect(store().thinking).toBe(true);
    expect(store().workStartedAt).not.toBeNull();
  });

  it("keeps it on a new connection that is open but has not brought its history yet", () => {
    const socket = connect();
    last().open();
    say(socket, "early question");
    last().frame(history());
    expect(shown()).toEqual(["early question"]);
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
