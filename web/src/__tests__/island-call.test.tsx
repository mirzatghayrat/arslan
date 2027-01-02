/** A call while another app is in front: the strip at the notch, against a stand-in for the shell. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type On = (e: { payload: unknown }) => void;
const { heard } = vi.hoisted(() => ({ heard: new Map<string, Set<(e: { payload: unknown }) => void>>() }));
vi.mock("@tauri-apps/api/event", () => ({ listen: async (name: string, on: On) => {
  heard.set(name, (heard.get(name) ?? new Set()).add(on));
  return () => heard.get(name)?.delete(on);
} }));

import IslandApp from "../island/IslandApp";
import { callShape } from "../island/call";

const invoke = vi.fn(async () => undefined);
const tell = (name: string, payload: unknown) => act(() => heard.get(name)?.forEach((on) => on({ payload })));
let call = 1;                                                     // the number of the call these lines are of
const line = (o: object) => tell("voice://conv", JSON.stringify({ call, ...o }));
const commands = () => (invoke.mock.calls as unknown as [string][]).map(([c]) => c).filter((c) => c !== "island_shape");
const lastShape = () => (invoke.mock.calls as unknown as [string, { w: number; h: number }][]).filter(([c]) => c === "island_shape").at(-1)![1];
const island = () => screen.getByRole("region", { name: "Arslan Island" });
let feed: Record<string, unknown>;
const poll = () => act(async () => { await vi.advanceTimersByTimeAsync(3000); });
const NOTCH = { notch: true, notchWidth: 200, barHeight: 32 };

beforeEach(async () => {
  call = 1;
  vi.useFakeTimers();
  localStorage.setItem("i18nextLng", "en");
  Object.assign(window, { __TAURI_INTERNALS__: { invoke }, __ARSLAN_ISLAND_GEOMETRY__: NOTCH });
  feed = { cursor: 3, awaiting: 0, awaiting_conversations: [], events: [], enabled: true, active: [] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(String(url).includes("feed") ? feed : []), { status: 200 })));
  render(<IslandApp />);
  await vi.waitFor(() => expect([...heard.keys()].sort()).toEqual(["island-geometry", "island-main-focus", "island-pointer", "island-presence", "voice://conv"]));
  await poll();
  invoke.mockClear();
});
afterEach(() => {
  cleanup();
  heard.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
  delete (window as unknown as { __TAURI_INTERNALS__?: object }).__TAURI_INTERNALS__;
});

describe("the call over another app", () => {
  it("shows what it does, for how long, and takes the pointer only where it is drawn", async () => {
    expect(screen.queryByTestId("island-call")).toBeNull();
    line({ t: "ready" });
    expect(island().dataset.mode).toBe("call");
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Listening");
    await act(async () => { await vi.advanceTimersByTimeAsync(61_000); });
    expect(screen.getByTestId("island-call-mute")).toHaveTextContent("1:01");
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Speaking");
    expect(lastShape()).toMatchObject({ w: callShape(NOTCH, false).w + 28, h: 44 });
  });

  it("is not there while the app's own window is in front", () => {
    line({ t: "ready" });
    tell("island-main-focus", { focused: true });
    expect(screen.queryByTestId("island-call")).toBeNull();
    tell("island-main-focus", { focused: false });
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
  });

  it("mutes, unmutes and hangs up, and nothing else", () => {
    line({ t: "ready" });
    fireEvent.click(screen.getByTestId("island-call-mute"));
    line({ t: "state", muted: true });
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Muted");
    fireEvent.click(screen.getByTestId("island-call-mute"));
    fireEvent.click(screen.getByTestId("island-call-end"));
    expect(commands()).toEqual(["voice_mute", "voice_unmute", "voice_conversation_stop"]);
  });

  it("goes when the call is over, and the last sounds of it do not bring it back", () => {
    line({ t: "ready" });
    line({ t: "hangup", why: "him" });
    expect(screen.queryByTestId("island-call")).toBeNull();
    line({ t: "level", out: 0.2 });
    expect(screen.queryByTestId("island-call")).toBeNull();
    line({ t: "ended" });
    call = 2;
    line({ t: "ready" });
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
    for (const t of ["hangup", "ended"]) line({ t, why: "him", call: 1 });                  // a helper that ended slowly
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
  });

  it("the end of the call before, when it comes after the next one began, does not end that", () => {
    line({ t: "ready" });
    call = 2;
    line({ t: "ready" });
    line({ t: "state", muted: true });
    line({ t: "ended", call: 1 });
    line({ t: "ready", call: 1 });
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Muted");
  });

  it("his goodbye does not end it here: the window closes the microphone, and until then it is open", () => {
    line({ t: "ready" });
    line({ t: "final", text: "bye" });
    line({ t: "speaking", n: 1, s: 1 });
    line({ t: "quiet" });
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
    line({ t: "error", code: "no-voice", msg: "" });
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
    line({ t: "ended" });
    expect(screen.queryByTestId("island-call")).toBeNull();
  });

  it("the recogniser fails: the microphone is shown as open", () => {
    line({ t: "ready" });
    for (let i = 0; i < 3; i++) line({ t: "error", code: "recognition-failed", msg: "" });
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Didn't catch that");
    expect(document.querySelector(".call-bars")).not.toBeNull();
    line({ t: "state", hearing: false });
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Can't hear you");
    expect(document.querySelector(".call-bars")).toBeNull();
  });

  it("a page that came in the middle of a call shows it with the next sound", () => {
    line({ t: "level", out: 0 });
    expect(screen.getByTestId("island-call")).toBeInTheDocument();
  });

  it("does not open under the pointer: his click finds the button where it was", async () => {
    line({ t: "ready" });
    tell("island-pointer", { inside: true });
    await poll();
    expect(island().dataset.mode).toBe("call");
  });

  it("says that something was not read out, never what", () => {
    line({ t: "ready" });
    line({ t: "words", n: 1, s: 1, text: "It is on the screen.", screen: "held" });
    expect(screen.queryByTestId("island-call-more")).toBeNull();
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("island-call-more")).toHaveTextContent("What wasn't read out is in Arslan's window");
    expect(lastShape().h).toBe(88);
    fireEvent.click(screen.getByText("Show"));
    expect(commands()).toEqual(["island_open_conversation"]);
  });

  it("a card comes up as always, and the call can still be ended there", async () => {
    line({ t: "ready" });
    feed = { ...feed, awaiting: 1, awaiting_conversations: ["c1"] };
    await poll();
    expect(island().dataset.mode).toBe("expanded");
    fireEvent.click(screen.getByTestId("island-call-end"));
    expect(commands()).toEqual(["voice_conversation_stop"]);
  });

  it("no panel comes up for an answer he heard", async () => {
    line({ t: "ready" });
    await poll();
    const done = { id: 4, kind: "turn_finished", outcome: "ok", work: "turn", title: "T", summary: "S", conversation_id: "c1", task_id: null };
    feed = { ...feed, cursor: 4, events: [done] };
    await poll();
    expect(island().dataset.mode).toBe("call");
    line({ t: "ended" });
    feed = { ...feed, cursor: 5, events: [{ ...done, id: 5 }] };
    await poll();
    expect(island().dataset.mode).toBe("expanded");
  });

  it("shows Thinking while a turn has no tool step and Working once a step runs, matching the main window", async () => {
    line({ t: "ready" });
    feed = {
      ...feed,
      active: [{ id: 10, conversation_id: "c1", kind: "turn", title: null, started_at: 1, step: null, plan: null }],
    };
    await poll();
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Thinking");

    feed = {
      ...feed,
      active: [{
        id: 10, conversation_id: "c1", kind: "turn", title: null, started_at: 1,
        step: { tool: "read_file", target: "README.md", at: 2 }, plan: null,
      }],
    };
    await poll();
    expect(screen.getByTestId("island-call-word")).toHaveTextContent("Working");
  });
});
