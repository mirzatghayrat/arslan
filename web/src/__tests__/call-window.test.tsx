/** A call in the window, against a stand-in for the shell: what goes out, what he sees, and every way it ends. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: { language?: string }) => (o?.language ? `${k}:${o.language}` : k), i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { request, cancelRun, getRun, begun } = vi.hoisted(() => {
  const begun: Record<number, number | null> = {};                             // the sentence that began a run, as the server says
  return { begun, request: vi.fn(async () => ({})), cancelRun: vi.fn(async (_id: number, _misheard?: number): Promise<{ ok: boolean; dropped?: boolean }> => ({ ok: true })),
    getRun: vi.fn(async (id: number) => ({ run: { sentence: begun[id] ?? null } })) };
});
vi.mock("../api/client", async (orig) => {
  const real = await orig<typeof import("../api/client")>();
  return { ...real, request, api: { ...real.api, cancelRun, getRun, defaultVoiceSpeaks: async () => false } };
});
vi.mock("../call/field", async (orig) => ({ ...(await orig<object>()), drawField: () => () => {} }));

import { ApiError } from "../api/client";
import CallEnded from "../call/CallEnded";
import { CallStrip, CallWindow } from "../call/CallWindow";
import { useCall } from "../call/store";
import { useCallSends } from "../call/useCallSends";
import { CardHostsProvider, CardsEnd } from "../components/cards/placement";
import AskSlot from "../components/AskSlot";
import OrchestratorChat from "../components/OrchestratorChat";
import { fakeShell } from "./fakeShell";
import PushToTalk, { HOLD_MS } from "../components/PushToTalk";
import { lastSend } from "../lib/lastSend";
import { useArslanStore } from "../stores/arslanStore";
import { useSettingsStore } from "../stores/settingsStore";

const invoke = vi.fn(async (_command: string, _args?: object): Promise<unknown> => undefined);
/** The number the window gave its newest call: the shell puts it on every line of it. */
const number = () => (invoke.mock.calls.filter(([c]) => c === "voice_conversation_start").at(-1)?.[1] as { call: number } | undefined)?.call;
const line = (o: object) => act(() => shell.emit("voice://conv", JSON.stringify({ call: number(), ...o })));
const commands = () => invoke.mock.calls.map(([c]) => c);
const shell = fakeShell(invoke);

const send = vi.fn();
const frames = (...all: object[]) => act(() => { for (const f of all) useArslanStore.getState().handleFrame(f as never); });
function App({ open = "c1" }: { open?: string }) {
  useCallSends(open, send);
  return <CardHostsProvider><AskSlot send={vi.fn()} /><CardsEnd conversationId={open} /><CallWindow /></CardHostsProvider>;
}
const start = async (conversationId = "c1") => {
  await act(() => useCall.getState().start({ conversationId, locale: "zh-CN", silenceMs: 900 }));
  line({ t: "ready" });
};

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  useArslanStore.getState().resetForNewConversation();
  useCall.setState({ call: null, ended: null, place: "window" });
  for (const f of [invoke, request, cancelRun, getRun, send]) f.mockClear();
  send.mockReset();
});
afterEach(async () => {
  act(() => useCall.getState().hangUp());
  await act(() => vi.advanceTimersByTimeAsync(1600));
  cleanup();
  vi.useRealTimers();
});

describe("a call", () => {
  it("opens the microphone for this conversation, and his sentence goes out as spoken", async () => {
    render(<App />);
    await start();
    expect(invoke).toHaveBeenCalledWith("voice_conversation_start", { locale: "zh-CN", silenceMs: 900, conversation: "c1", call: expect.any(Number) });
    line({ t: "partial", text: "look at" });
    expect(screen.getByTestId("call-words")).toHaveTextContent("look at");
    expect(send).not.toHaveBeenCalled();
    line({ t: "final", text: "look at the log" });
    expect(send.mock.calls).toEqual([["look at the log", undefined, { cameIn: { came_in: "spoken", sentence: expect.any(Number) } }]]);
    expect(lastSend("c1")).toMatchObject({ text: "look at the log", cameIn: send.mock.calls[0]![2].cameIn });
  });

  it("shows the sentence he hears, and a click or Escape makes Arslan stop", async () => {
    render(<App />);
    await start();
    line({ t: "words", n: 1, s: 1, text: "One test failed." });
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("call-words")).toHaveTextContent("One test failed.");
    fireEvent.click(screen.getByTestId("call-field"));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(commands().filter((c) => c === "voice_stop_speaking")).toHaveLength(2);
    line({ t: "stopped" });
    fireEvent.click(screen.getByTestId("call-field"));
    expect(commands().filter((c) => c === "voice_stop_speaking")).toHaveLength(2);
    expect(useCall.getState().call).not.toBeNull();
  });

  it("a second click in the same place while it connects hangs up, but not the other half of a double click", async () => {
    render(<App />);
    await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
    fireEvent.click(screen.getByTestId("call-field"));
    expect(useCall.getState().call).not.toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(500));
    fireEvent.click(screen.getByTestId("call-field"));
    expect([useCall.getState().call, useCall.getState().ended, commands().at(-1)]).toEqual([null, null, "voice_conversation_stop"]);
  });

  it("mutes and unmutes, and hangs up without a word about it", async () => {
    render(<App />);
    await start();
    fireEvent.click(screen.getByTestId("call-mute"));
    expect(screen.getByTestId("call-window")).toHaveAttribute("data-mode", "mute");
    fireEvent.click(screen.getByTestId("call-mute"));
    fireEvent.click(screen.getByTestId("call-hang-up"));
    expect(commands()).toEqual(["voice_conversation_start", "voice_mute", "voice_unmute", "voice_conversation_stop"]);
    expect(screen.queryByTestId("call-window")).toBeNull();
    expect(useCall.getState().ended).toBeNull();
  });

  it("a goodbye is answered by the app, not sent, and ends the call once it was heard", async () => {
    render(<App />);
    await start();
    line({ t: "final", text: "bye" });
    expect(send).not.toHaveBeenCalled();
    expect(request).toHaveBeenCalledWith("/voice/line", { method: "POST", body: JSON.stringify({ conversation: "c1", line: "goodbye" }) });
    expect(useCall.getState().call).not.toBeNull();
    line({ t: "quiet" });
    expect([useCall.getState().call, useCall.getState().ended]).toEqual([null, null]);
  });

  it("nobody speaks: he is asked, and then it hangs up and says why; not while a card waits", async () => {
    render(<App />);
    await start();
    act(() => useArslanStore.getState().handleFrame({ type: "propose_schedule", call_id: "k", name: "n", when: "w" } as never));
    await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
    expect(request).not.toHaveBeenCalled();
    act(() => { useArslanStore.getState().clearPendingSchedule("k"); useArslanStore.getState().handleFrame({ type: "propose_enroll_node", call_id: "m", name: "mini", host: "mini.local", user: "me", port: 22, tools: [] } as never); });
    await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
    expect(request).not.toHaveBeenCalled();                      // every kind of card, another machine's too
    act(() => useArslanStore.setState({ pendingEnrollNodes: [] }));
    await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
    expect((request.mock.calls as unknown as [string, { body: string }][]).map(([, i]) => JSON.parse(i.body).line)).toEqual(["still_there", "hanging_up"]);
    expect(useCall.getState().ended).toEqual({ conversationId: "c1", why: "idle" });
  }, 20_000);

  it("not heard for three minutes: it says so and hangs up, and the line afterwards gives that reason", async () => {
    render(<App />);
    await start();
    line({ t: "state", hearing: false });
    await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
    expect((request.mock.calls as unknown as [string, { body: string }][]).map(([, i]) => JSON.parse(i.body).line)).toEqual(["cant_hear"]);
    expect(useCall.getState().ended?.why).toBe("unheard");
  }, 20_000);

  /** What the app does with a message as it goes out. */
  const goesOut = () => send.mockImplementation((text: string) => { useArslanStore.getState().addUserMessage(text); useArslanStore.getState().setThinking(true); });
  it.each([["joined the running work", [{ type: "queued" }, { type: "dequeued", inserted: true }, { type: "stream_chunk", content: "ok" }, { type: "stream_end", message_id: 9 }]],
    ["was on its way when the connection broke", [{ type: "history", messages: [] }]]] as [string, object[]][])(
    "a sentence that %s does not hold the call open for ever", async (_, then) => {
      goesOut();
      render(<App />);
      await start();
      line({ t: "final", text: "look at the log" });
      frames({ type: "stream_start", run_id: 5 });
      line({ t: "final", text: "and the build" });
      frames(...then);
      await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
      expect(useCall.getState().ended).toEqual({ conversationId: "c1", why: "idle" });
    }, 20_000);
  it("a message that joined the running work is on its way no more", () => {
    act(() => useArslanStore.getState().addUserMessage("and the build"));
    frames({ type: "queued" }, { type: "dequeued", inserted: true });
    expect(useArslanStore.getState().pending).toBe(false);
  });
  it("a sentence that still waits for its own turn does", async () => {
    goesOut();
    render(<App />);
    await start();
    line({ t: "final", text: "look at the log" });
    frames({ type: "stream_start", run_id: 5 });
    line({ t: "final", text: "and the build" });
    frames({ type: "queued" }, { type: "stream_end", message_id: 9 });
    await act(() => vi.advanceTimersByTimeAsync(4 * 60_000));
    expect(useCall.getState().call).not.toBeNull();
  }, 20_000);

  it("another conversation opened: it ends, and nothing he says goes there", async () => {
    const { rerender } = render(<App />);
    await start();
    rerender(<App open="c2" />);
    expect(useCall.getState().ended?.why).toBe("moved");
    line({ t: "final", text: "delete it" });
    expect(send).not.toHaveBeenCalled();
  });

  it("the last line of the call before does not end the next one", async () => {
    render(<App />);
    await start();
    act(() => useCall.getState().hangUp());
    const next = act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
    expect(commands()).toEqual(["voice_conversation_start", "voice_conversation_stop"]);          // two would hold the microphone
    const asked = Date.now();
    line({ t: "ended" });
    await next;
    expect(Date.now() - asked).toBeLessThan(1000);
    expect(useCall.getState().call).not.toBeNull();
    expect(commands()).toEqual(["voice_conversation_start", "voice_conversation_stop", "voice_conversation_start"]);
  });

  it("what a helper that ends slowly still says touches no later call, whenever it comes", async () => {
    render(<App />);
    await start();
    const old = number();
    act(() => useCall.getState().hangUp());
    await act(() => vi.advanceTimersByTimeAsync(1600));
    await start("c1");
    expect(number()).toBeGreaterThan(old!);
    for (const late of [{ t: "final", text: "delete it" }, { t: "state", muted: true }, { t: "ended" }]) line({ ...late, call: old });
    expect(send).not.toHaveBeenCalled();
    expect(useCall.getState().call).toMatchObject({ on: true, muted: false });
  });

  it("hung up before the helper was asked for: none is started", async () => {
    render(<App />);
    const going = useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 });
    act(() => useCall.getState().hangUp());
    await act(() => going);
    expect(commands()).toEqual(["voice_conversation_stop"]);
  });

  it("the shell refuses to unmute: the window goes on saying that he is muted", async () => {
    render(<App />);
    await start();
    fireEvent.click(screen.getByTestId("call-mute"));
    invoke.mockRejectedValueOnce("an update is being put in");
    await act(async () => { fireEvent.click(screen.getByTestId("call-mute")); });
    expect(useCall.getState().call?.muted).toBe(true);
    expect(screen.getByTestId("call-mute")).toHaveTextContent("call.mute");
  });

  it.each([["google_failed", "call.noteGoogle"], ["google_limit", "call.noteLimit"], ["server_failed", "call.noteServer"]])("says which voice stopped, to the end of the call: %s", async (code, note) => {
    render(<App />);
    await start();
    line({ t: "notice", code });
    expect(screen.getByTestId("call-note")).toHaveTextContent(note);
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("call-note")).toHaveTextContent(note);
  });

  it("the window is closed: the call does not start, and that is why", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(<App />);
    invoke.mockRejectedValueOnce("the window is closed");
    await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
    expect([useCall.getState().call, useCall.getState().ended?.why]).toEqual([null, "window"]);
  });

  it("the lines could not be listened to once: the next call works", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.resetModules();
    const real = shell.listen;
    shell.listen = vi.fn(real).mockRejectedValueOnce(new Error("not now"));
    const fresh = (await import("../call/store")).useCall;
    try {
      await act(() => fresh.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
      expect(fresh.getState().ended?.why).toBe("broken");
      await act(async () => { const going = fresh.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }); await vi.advanceTimersByTimeAsync(1600); await going; });
      expect(fresh.getState().call).not.toBeNull();
      expect(commands()).toContain("voice_conversation_start");
    } finally { fresh.getState().hangUp(); shell.listen = real; }
  });

  it("the recogniser fails: the microphone is shown as open, and he is not told to plug something in", async () => {
    render(<><App /><CallStrip /></>);
    await start();
    for (let i = 0; i < 3; i++) line({ t: "error", code: "recognition-failed", msg: "" });
    const full = screen.getByTestId("call-window"), strip = screen.getByTestId("call-strip");
    expect(full).toHaveAttribute("data-mode", "unclear");
    expect(screen.getByTestId("call-words")).toHaveTextContent("call.unclear");
    expect(full).toHaveTextContent("call.micOpen");
    for (const at of [full, strip]) {
      expect(at.querySelector(".call-bars")).not.toBeNull();
      expect(at).toHaveTextContent("call.noteUnclear");
      expect(at).not.toHaveTextContent(/call\.(micGone|noteDeaf|deaf)/);
    }
    line({ t: "state", hearing: false });
    expect(full).toHaveTextContent("call.micGone");
    expect(full.querySelector(".call-bars")).toBeNull();
  });

  it("hung up while the helper was starting: the helper that comes is stopped too", async () => {
    render(<App />);
    let started = (_: unknown) => {};
    invoke.mockImplementationOnce(() => new Promise((resolve) => { started = resolve; }));
    const going = useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 });
    await waitFor(() => expect(commands()).toContain("voice_conversation_start"));
    act(() => useCall.getState().hangUp());
    started(undefined);
    await act(() => going);
    expect(commands()).toEqual(["voice_conversation_start", "voice_conversation_stop", "voice_conversation_stop"]);
  });

  it("the shell refuses: it says so and does not stay open", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(<App />);
    invoke.mockRejectedValueOnce("missing");
    await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
    expect([useCall.getState().call, useCall.getState().ended?.why]).toEqual([null, "broken"]);
  });
});

describe("the line that says why it is over", () => {
  it("offers the same call again, or the settings that stand in the way", () => {
    const again = vi.fn();
    act(() => useCall.setState({ ended: { conversationId: "c1", why: "window" } }));
    const { rerender } = render(<CallEnded conversationId="c1" locale="zh-CN" onAgain={again} />);
    fireEvent.click(screen.getByText("call.again"));
    expect(again).toHaveBeenCalledOnce();
    act(() => useCall.setState({ ended: { conversationId: "c1", why: "noDictation" } }));
    expect(screen.getByTestId("call-ended")).toHaveTextContent("call.ended.noDictation:Chinese");
    fireEvent.click(screen.getByText("call.openSettings"));
    expect(invoke).toHaveBeenCalledWith("voice_open_settings", { pane: "dictation" });
    rerender(<CallEnded conversationId="c2" locale="zh-CN" onAgain={again} />);
    expect(screen.queryByTestId("call-ended")).toBeNull();
  });

  it("a page that loads again finds that it was in a call, once", async () => {
    render(<App />);
    await start();
    vi.resetModules();
    const again = await import("../call/store");
    expect(again.useCall.getState().ended).toEqual({ conversationId: "c1", why: "page" });
    vi.resetModules();
    expect((await import("../call/store")).useCall.getState().ended).toBeNull();
  });
});

describe("what waits for him", () => {
  it("is drawn in the call while it fills the window, and goes back to the conversation with it", async () => {
    render(<App />);
    act(() => useArslanStore.getState().handleFrame({ type: "propose_schedule", call_id: "k", name: "n", when: "w" } as never));
    const card = () => document.querySelector("[data-waiting-card]")!;
    expect(screen.getByTestId("cards-end")).toContainElement(card() as HTMLElement);
    await start();
    expect(screen.getByTestId("cards-front")).toContainElement(card() as HTMLElement);
    expect(screen.getByTestId("call-window")).toHaveAttribute("data-mode", "wait");
    act(() => useCall.getState().setPlace("chat"));
    expect(screen.getByTestId("cards-end")).toContainElement(card() as HTMLElement);
  });

  it("the line above the composer looks at the card where it is now, not at the one the call had", async () => {
    const watched = new Set<Element>();
    vi.stubGlobal("IntersectionObserver", class { observe(el: Element) { watched.add(el); } disconnect() { watched.clear(); } });
    render(<App />);
    act(() => useArslanStore.getState().handleFrame({ type: "propose_schedule", call_id: "k", name: "n", when: "w" } as never));
    await start();
    const card = () => [...document.querySelectorAll("[data-waiting-card]")];
    expect([...watched]).toEqual(card());
    act(() => useCall.getState().setPlace("chat"));
    expect([...watched]).toEqual(card());
    vi.unstubAllGlobals();
  });

  it("what was not read out is shown as it stands, when Arslan has said so", async () => {
    render(<App />);
    await start();
    act(() => {
      useArslanStore.getState().handleFrame({ type: "stream_start", run_id: 5 } as never);
      useArslanStore.getState().handleFrame({ type: "stream_chunk", content: "It is `wren-lamp`." } as never);
    });
    line({ t: "words", n: 1, s: 1, text: "It is on the screen.", screen: "held" });
    expect(screen.queryByTestId("call-unspoken")).toBeNull();
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("call-unspoken")).toHaveTextContent("wren-lamp");
  });

  it.each([["held", true], ["code", false]] as const)("a reply with code and %s: the whole of it only if a line was held back", async (screen_, whole) => {
    render(<App />);
    await start();
    act(() => {
      useArslanStore.getState().handleFrame({ type: "stream_start", run_id: 5 } as never);
      useArslanStore.getState().handleFrame({ type: "stream_chunk", content: "The password is wren-lamp.\n\n```\nls\n```\n" } as never);
    });
    line({ t: "words", n: 1, s: 1, text: "It is on the screen.", screen: screen_ });
    line({ t: "speaking", n: 1, s: 1 });
    const shown = screen.getByTestId("call-unspoken").textContent;
    expect([shown?.includes("wren-lamp"), shown?.includes("ls")]).toEqual([whole, true]);
  });
});

describe("in the conversation", () => {
  it("shows states only, and keeps that place for the next call", async () => {
    render(<><App /><CallStrip /></>);
    await start();
    fireEvent.click(screen.getByTestId("call-window").querySelector('[data-testid="call-place"]')!);
    expect(screen.queryByTestId("call-window")).toBeNull();
    line({ t: "words", n: 1, s: 1, text: "One test failed." });
    line({ t: "speaking", n: 1, s: 1 });
    expect(screen.getByTestId("call-strip")).toHaveTextContent("call.say");
    expect(screen.getByTestId("call-strip")).not.toHaveTextContent("One test failed.");
    fireEvent.click(screen.getByTestId("call-lens"));
    expect(commands()).toContain("voice_stop_speaking");
    expect(localStorage.getItem("arslan.callPlace")).toBe("chat");
  });
});

describe("the sound button", () => {
  const mount = (more: object = {}) => {
    const onCall = vi.fn();
    render(<PushToTalk locale="zh-CN" onPartial={vi.fn()} onFinal={vi.fn()} onError={vi.fn()} onCall={onCall} {...more} />);
    return { onCall, button: screen.getByTestId("push-to-talk") };
  };
  it("a click calls, a long press dictates", async () => {
    const { onCall, button } = mount();
    fireEvent.mouseDown(button); fireEvent.mouseUp(button); fireEvent.click(button);
    expect([onCall.mock.calls.length, commands()]).toEqual([1, []]);
    fireEvent.mouseDown(button);
    await act(() => vi.advanceTimersByTimeAsync(HOLD_MS + 1));
    expect(commands()).toEqual(["voice_start"]);
    await act(async () => { fireEvent.mouseUp(button); fireEvent.click(button, { detail: 1 }); });
    expect([onCall.mock.calls.length, commands()]).toEqual([1, ["voice_start", "voice_stop"]]);
  });
  it("letting go beside it closes the microphone, and the next click calls", async () => {
    const { onCall, button } = mount();
    fireEvent.mouseDown(button);
    await act(() => vi.advanceTimersByTimeAsync(HOLD_MS + 1));
    await act(async () => { fireEvent.mouseUp(window); });
    expect(commands()).toEqual(["voice_start", "voice_stop"]);
    fireEvent.mouseDown(button); fireEvent.mouseUp(button); fireEvent.click(button);
    expect(onCall).toHaveBeenCalledOnce();
  });
  it("a button that goes while it is held closes the microphone", async () => {
    const { button } = mount();
    fireEvent.mouseDown(button);
    await act(() => vi.advanceTimersByTimeAsync(HOLD_MS + 1));
    cleanup();
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(commands()).toEqual(["voice_start", "voice_stop"]);
  });
  it("in a temporary conversation it says that there are no calls", () => {
    const { button } = mount({ onCall: undefined, noCall: "call.notTemporary" });
    fireEvent.click(button);
    expect(button).toHaveAccessibleName("call.notTemporary");
    expect(commands()).toEqual([]);
  });
});

describe("the conversation's own page", () => {
  const props = { setChatHistory: vi.fn(), spawns: [], currentStyle: "quartz" as const, setCurrentStyle: vi.fn(), onSendMessage: vi.fn() };
  const mount = (activeThread: object | null = null) => render(
    <CardHostsProvider><OrchestratorChat {...props} chatHistory={[]} conversationId="c1" activeThread={activeThread as never} /></CardHostsProvider>);
  beforeEach(() => useSettingsStore.setState({ settings: { language: "en", voice_input_locale: "en-US", call_language: "zh-CN", voice_endpoint_silence_ms: 900, voice_mode: "push_to_talk" } as never }));
  afterEach(() => useSettingsStore.setState({ settings: null as never }));

  it("a click on its sound button starts the call, and the strip stands where the composer was", async () => {
    mount();
    fireEvent.change(document.getElementById("landing-message-input")!, { target: { value: "half a thought" } });
    fireEvent.click(screen.getByTestId("push-to-talk"));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("voice_conversation_start", { locale: "zh-CN", silenceMs: 900, conversation: "c1", call: expect.any(Number) }));
    expect(screen.getByTestId("call-window")).toBeInTheDocument();
    expect(screen.queryByTestId("call-strip")).toBeNull();
    act(() => useCall.getState().setPlace("chat"));
    expect(screen.getByTestId("call-strip")).toBeInTheDocument();
    expect(document.getElementById("landing-message-input")).toBeNull();
    line({ t: "hangup", why: "locked" });
    expect(document.getElementById("landing-message-input")).toHaveValue("half a thought");
    expect(screen.getByTestId("call-ended")).toHaveTextContent("call.ended.locked");
  });
  it("starts it in the app's language when the stored one is none of ours", async () => {
    useSettingsStore.setState({ settings: { language: "de", voice_input_locale: "en-US", call_language: "xx-XX", voice_mode: "push_to_talk" } as never });
    mount();
    fireEvent.click(screen.getByTestId("push-to-talk"));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("voice_conversation_start", expect.objectContaining({ locale: "de-DE" })));
  });
  it("a temporary conversation has no calls, and no button when he turned it off", () => {
    mount({ id: "c1", temporary: true });
    fireEvent.click(screen.getByTestId("push-to-talk"));
    expect(useCall.getState().call).toBeNull();
    cleanup();
    useSettingsStore.setState({ settings: { voice_mode: "off" } as never });
    mount();
    expect(screen.queryByTestId("push-to-talk")).toBeNull();
  });
});

describe("whose work it is", () => {
  let run = 1000;                                                               // the store remembers the highest one it saw
  /** A run begins with this sentence of his, or with something else, and the page has asked whose it is. */
  const begins = async (sentence: number | null = null) => {
    run += 1;
    begun[run] = sentence;
    frames({ type: "stream_start", run_id: run });
    await act(async () => {});
    return run;
  };
  /** The number his sentence went out with. */
  const says = (text: string): number => { line({ t: "final", text }); return send.mock.calls.at(-1)![2].cameIn.sentence; };
  const offered = () => screen.queryByTestId("call-wrong") !== null;
  const beside = () => document.querySelector(".call-his")!.firstChild?.textContent;
  const over = () => frames({ type: "stream_end", message_id: 9 });
  const joined = () => frames({ type: "queued" }, { type: "dequeued", inserted: true });
  const click = async () => { fireEvent.click(screen.getByTestId("call-wrong")); await act(async () => {}); };
  const dropped = () => cancelRun.mockResolvedValueOnce({ ok: true, dropped: true });

  it("what his sentence began is stopped, once, and only if it still works", async () => {
    render(<App />);
    await start();
    const it = says("delete it");
    const his = await begins(it);
    fireEvent.click(screen.getByTestId("call-wrong"));
    expect(cancelRun.mock.calls).toEqual([[his, it]]);
    expect(screen.getByTestId("call-wrong")).toBeDisabled();
  });

  it("what he had asked for before the call, by typing, or what something else begins is not offered", async () => {
    render(<App />);
    const before = await begins();
    await start();
    const it = says("how is it going");
    expect(offered()).toBe(false);
    frames({ type: "run_in_progress", run_id: before });                        // the connection came back
    await act(async () => {});
    expect(offered()).toBe(false);
    await begins();
    expect(offered()).toBe(false);
    await begins(it);
    expect(offered()).toBe(true);
    await begins();
    expect(offered()).toBe(false);
  });

  it("the same words twice are two sentences, also when they come at the same moment", async () => {
    render(<App />);
    await start();
    vi.setSystemTime(Date.now());
    const [one, two] = [says("go on"), says("go on")];
    expect(two).toBeGreaterThan(one);
    const first = await begins(one);
    frames({ type: "stream_end", message_id: 9 }, { type: "run_in_progress", run_id: first });      // the same run again
    await act(async () => {});
    expect(offered()).toBe(true);
    over();
    await begins();                                                             // the same words from the phone, say
    expect(offered()).toBe(false);
  });

  it("one that joined running work: the button takes back the last sentence, if this call began that work", async () => {
    render(<App />);
    await begins();
    await start();
    says("one");
    joined();
    expect(offered()).toBe(false);
    over();
    const his = await begins(says("three"));
    says("four");
    const five = says("five");
    joined();
    fireEvent.click(screen.getByTestId("call-wrong"));
    expect(cancelRun.mock.calls).toEqual([[his, five]]);
  });

  it("an answer that comes late names no work that is over", async () => {
    render(<App />);
    await start();
    const [one, two] = [says("go on"), says("go on")];
    let late: (v: object) => void = () => {};
    getRun.mockImplementationOnce(() => new Promise((r) => { late = r as never; }));
    await begins(one);
    over();
    const second = await begins(two);
    await act(async () => late({ run: { sentence: one } }));
    expect(useCall.getState().run).toBe(second);
  });

  it("it ended just before the click: nothing is stopped, and a line says so until he speaks again", async () => {
    render(<App />);
    await start();
    await begins(says("delete it"));
    cancelRun.mockRejectedValueOnce(new ApiError("run_over", 409));
    await click();
    expect(screen.getByTestId("call-note")).toHaveTextContent("call.noteOver");
    over();
    expect(screen.getByTestId("call-note")).toHaveTextContent("call.noteOver");
    says("what did you do");
    expect(screen.getByTestId("call-note")).not.toHaveTextContent("call.noteOver");
  });

  it.each(["delete it", "find a train"])("nothing had read the one beside the button (%s): it is gone, and the one before it can be taken back", async (words) => {
    render(<App />);
    await start();
    const right = says("find a train");
    const his = await begins(right);
    const wrong = says(words);
    frames({ type: "queued" });
    dropped();
    await click();
    expect([beside(), useArslanStore.getState().queued, useArslanStore.getState().activeRunId]).toEqual(["find a train", false, his]);
    expect(screen.getByTestId("call-wrong")).toBeEnabled();
    await click();
    expect(cancelRun.mock.calls).toEqual([[his, wrong], [his, right]]);
  });

  it("he says something between the click and its answer: that one keeps its place and its button", async () => {
    render(<App />);
    await start();
    const his = await begins(says("find a train"));
    const wrong = says("delete it");
    let answer: (v: { ok: boolean; dropped: boolean }) => void = () => {};
    cancelRun.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    await click();
    const next = says("by night");
    expect(screen.getByTestId("call-wrong")).toBeEnabled();
    await act(async () => answer({ ok: true, dropped: true }));
    expect(beside()).toBe("by night");
    dropped();
    await click();
    expect(cancelRun.mock.calls).toEqual([[his, wrong], [his, next]]);
    expect(beside()).toBe("find a train");
  });

  it("a number is never used twice, also when the one that had it is gone", async () => {
    render(<App />);
    await start();
    vi.setSystemTime(Date.now() - 60_000);                                      // the clock was set back
    await begins(says("find a train"));
    const wrong = says("delete it");
    dropped();
    await click();
    expect(says("by night")).toBeGreaterThan(wrong);
  });

  it.each(["stopped", "over", "broken", "refused", "failed"])("a second copy of it waited (%s): once it is taken back nothing waits, and the call can end", async (how) => {
    render(<App />);
    await start();
    await begins(says("delete it"));
    frames({ type: "queued" });                                                 // "Switch this chat and retry" sent it again
    const errors = { over: new ApiError("run_over", 409), broken: new ApiError("Internal Server Error", 500), refused: new ApiError("no token", 401), failed: new Error("offline") };
    if (how !== "stopped") cancelRun.mockRejectedValueOnce(errors[how as keyof typeof errors]);
    await click();
    expect(useArslanStore.getState().queued).toBe(how === "refused" || how === "failed");   // the server heard nothing of it
  });

  it("another failure of the click is said too, and he can click again", async () => {
    render(<App />);
    await start();
    await begins(says("delete it"));
    cancelRun.mockRejectedValueOnce(new Error("offline"));
    await click();
    expect(screen.getByTestId("call-note")).toHaveTextContent("call.noteWrong");
    expect(screen.getByTestId("call-wrong")).toBeEnabled();
  });

  it("when the server does not say whose it is, there is no button", async () => {
    render(<App />);
    await start();
    const it = says("delete it");
    getRun.mockRejectedValueOnce(new Error("offline"));
    await begins(it);
    expect(offered()).toBe(false);
  });

  it("the next call offers nothing that the last one began", async () => {
    render(<App />);
    await start();
    const [one, two] = [says("one"), says("two")];
    const his = await begins(one);
    expect(useCall.getState().run).toBe(his);
    act(() => useCall.getState().hangUp());
    await act(() => vi.advanceTimersByTimeAsync(1600));
    await start("c1");
    expect([useCall.getState().run, offered()]).toEqual([null, false]);
    await begins(two);                                                          // said in the last call
    expect(useCall.getState().run).toBeNull();
  });
});

describe("state transitions and elapsed timer", () => {
  it("distinguishes thinking from working, never jumps back to listening before speech, and shows elapsed time after 3 s in window and strip", async () => {
    render(<><App /><CallStrip /></>);
    await start();
    const full = () => screen.getByTestId("call-window");
    const strip = () => screen.getByTestId("call-strip");

    // 1. User finishes speaking -> immediately 'think', never 'listen'
    line({ t: "final", text: "check the tests" });
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(strip()).toHaveAttribute("data-mode", "think");
    expect(screen.getByTestId("call-words")).toHaveTextContent("call.think");
    expect(screen.queryByTestId("call-elapsed")).toBeNull();
    expect(screen.queryByTestId("call-strip-elapsed")).toBeNull();

    // 2. Model starts thinking/streaming (no tool step yet) -> stays 'think'
    frames({ type: "stream_start", run_id: 42 });
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(strip()).toHaveAttribute("data-mode", "think");

    // 3. Past 3 s -> elapsed time appears in both full window and strip
    await act(() => vi.advanceTimersByTimeAsync(3500));
    expect(screen.getByTestId("call-elapsed")).toHaveTextContent("call.elapsed");
    expect(screen.getByTestId("call-strip-elapsed")).toHaveTextContent("call.elapsed");

    // 4. Tool step runs -> switches to 'work' with step text, elapsed timer stays visible
    frames({ type: "tool_call", tool: "read_file", why: "Reading the test log" });
    expect(full()).toHaveAttribute("data-mode", "work");
    expect(strip()).toHaveAttribute("data-mode", "work");
    expect(screen.getByTestId("call-words")).toHaveTextContent("Reading the test log");
    expect(screen.getByTestId("call-elapsed")).toBeInTheDocument();
    expect(screen.getByTestId("call-strip-elapsed")).toBeInTheDocument();

    // 5. Tool finishes and stream_end arrives before TTS starts -> stays 'think', never jumps back to 'listen'
    frames({ type: "tool_result", tool: "read_file", ok: true }, { type: "stream_end", message_id: 99 });
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(strip()).toHaveAttribute("data-mode", "think");

    // 6. Audio starts -> 'say' and elapsed timer clears; quiet -> back to 'listen'
    line({ t: "words", n: 1, s: 1, text: "All green." });
    line({ t: "speaking", n: 1, s: 1 });
    expect(full()).toHaveAttribute("data-mode", "say");
    expect(strip()).toHaveAttribute("data-mode", "say");
    expect(screen.queryByTestId("call-elapsed")).toBeNull();
    expect(screen.queryByTestId("call-strip-elapsed")).toBeNull();

    line({ t: "quiet" });
    expect(full()).toHaveAttribute("data-mode", "listen");
    expect(strip()).toHaveAttribute("data-mode", "listen");
  });

  it("leaves thinking and stops the elapsed timer immediately on stop, run_cancelled, or error without waiting 8 s", async () => {
    render(<><App /><CallStrip /></>);
    await start();
    const full = () => screen.getByTestId("call-window");
    const strip = () => screen.getByTestId("call-strip");

    // Case 1: run_cancelled clears awaiting and elapsed timer immediately
    line({ t: "final", text: "first request" });
    frames({ type: "stream_start", run_id: 51 });
    await act(() => vi.advanceTimersByTimeAsync(3500));
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(screen.getByTestId("call-elapsed")).toBeInTheDocument();
    expect(screen.getByTestId("call-strip-elapsed")).toBeInTheDocument();

    frames({ type: "run_cancelled", run_id: 51, by: "user" });
    expect(full()).toHaveAttribute("data-mode", "listen");
    expect(strip()).toHaveAttribute("data-mode", "listen");
    expect(screen.queryByTestId("call-elapsed")).toBeNull();
    expect(screen.queryByTestId("call-strip-elapsed")).toBeNull();

    // Case 2: error frame clears awaiting and elapsed timer immediately
    line({ t: "final", text: "second request" });
    frames({ type: "stream_start", run_id: 52 });
    await act(() => vi.advanceTimersByTimeAsync(3500));
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(screen.getByTestId("call-elapsed")).toBeInTheDocument();

    frames({ type: "error", message: "provider failed" });
    expect(full()).toHaveAttribute("data-mode", "listen");
    expect(strip()).toHaveAttribute("data-mode", "listen");
    expect(screen.queryByTestId("call-elapsed")).toBeNull();
    expect(screen.queryByTestId("call-strip-elapsed")).toBeNull();

    // Case 3: helper stopped line clears awaiting and elapsed timer immediately
    line({ t: "final", text: "third request" });
    await act(() => vi.advanceTimersByTimeAsync(3500));
    expect(full()).toHaveAttribute("data-mode", "think");
    expect(screen.getByTestId("call-elapsed")).toBeInTheDocument();

    line({ t: "stopped", n: 0, s: 0, dropped: 0, by: "voice" });
    expect(full()).toHaveAttribute("data-mode", "listen");
    expect(strip()).toHaveAttribute("data-mode", "listen");
    expect(screen.queryByTestId("call-elapsed")).toBeNull();
    expect(screen.queryByTestId("call-strip-elapsed")).toBeNull();
  });
});
