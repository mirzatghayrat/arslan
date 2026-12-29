/** The sound button of the chat and the start and end of a call, against a stand-in for the shell. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en", language: "en" } }) }));
vi.mock("../call/field", async (orig) => ({ ...(await orig<object>()), drawField: () => () => {} }));

import PushToTalk, { HOLD_MS } from "../components/PushToTalk";
import OrchestratorChat from "../components/OrchestratorChat";
import { CardHostsProvider } from "../components/cards/placement";
import { useCall } from "../call/store";
import { useSettingsStore } from "../stores/settingsStore";
import { fakeShell } from "./fakeShell";

const invoke = vi.fn(async (_command: string, _args?: object): Promise<unknown> => undefined);
const shell = fakeShell(invoke);
const commands = () => invoke.mock.calls.map(([c]) => c);
beforeEach(() => { invoke.mockClear(); useCall.setState({ call: null, ended: null, place: "window" }); });
afterEach(() => {
  act(() => useCall.getState().hangUp());
  act(() => shell.emit("voice://conv", JSON.stringify({ call: 1, t: "ended" })));       // the helper's last word: the next call does not wait
  cleanup(); vi.useRealTimers(); useSettingsStore.setState({ settings: null as never });
});

it.each([["50", 300], ["99999", 3000], ["900", 900]])("the pause that ends a sentence reaches the shell clamped: %s -> %s", async (stored, sent) => {
  useSettingsStore.setState({ settings: { voice_input_locale: "zh-CN", voice_endpoint_silence_ms: stored, voice_mode: "push_to_talk" } as never });
  render(<CardHostsProvider><OrchestratorChat setChatHistory={vi.fn()} spawns={[]} currentStyle="quartz" setCurrentStyle={vi.fn()} onSendMessage={vi.fn()}
    chatHistory={[]} conversationId="c1" activeThread={null} /></CardHostsProvider>);
  fireEvent.click(screen.getByTestId("push-to-talk"));
  await waitFor(() => expect(commands()).toContain("voice_conversation_start"), { timeout: 4000 });
  expect(invoke.mock.calls.find(([c]) => c === "voice_conversation_start")![1]).toMatchObject({ silenceMs: sent });
});

it("a click is only a click: no microphone opens after it", async () => {
  vi.useFakeTimers();
  render(<PushToTalk locale="zh-CN" onPartial={vi.fn()} onFinal={vi.fn()} onError={vi.fn()} onCall={vi.fn()} />);
  const button = screen.getByTestId("push-to-talk");
  fireEvent.mouseDown(button); fireEvent.mouseUp(button); fireEvent.click(button);
  await act(() => vi.advanceTimersByTimeAsync(HOLD_MS * 4));
  expect(commands()).toEqual([]);
});

it("a button that goes before it is a hold opens no microphone", async () => {
  vi.useFakeTimers();
  render(<PushToTalk locale="zh-CN" onPartial={vi.fn()} onFinal={vi.fn()} onError={vi.fn()} onCall={vi.fn()} />);
  fireEvent.mouseDown(screen.getByTestId("push-to-talk"));
  cleanup();
  await act(() => vi.advanceTimersByTimeAsync(HOLD_MS * 4));
  expect(commands()).toEqual([]);
});

it("another button of the mouse is neither a click nor a hold", async () => {
  vi.useFakeTimers();
  render(<PushToTalk locale="zh-CN" onPartial={vi.fn()} onFinal={vi.fn()} onError={vi.fn()} onCall={vi.fn()} />);
  fireEvent.mouseDown(screen.getByTestId("push-to-talk"), { button: 2 });
  await act(() => vi.advanceTimersByTimeAsync(HOLD_MS * 4));
  expect(commands()).toEqual([]);
});

it("a second start in a call begins none", async () => {
  await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
  const first = useCall.getState().call!.id;
  await act(() => useCall.getState().start({ conversationId: "c2", locale: "zh-CN", silenceMs: 900 }));
  expect([useCall.getState().call?.id, useCall.getState().call?.conversationId, commands().filter((c) => c === "voice_conversation_start").length]).toEqual([first, "c1", 1]);
});

it("the next call waits for the helper of the last one, and goes on at its last word", async () => {
  vi.useFakeTimers();
  await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
  const first = useCall.getState().call!.id;
  act(() => useCall.getState().hangUp());
  invoke.mockClear();
  let begun = false;
  const next = useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }).then(() => { begun = true; });
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect([begun, commands().includes("voice_conversation_start")]).toEqual([false, false]);
  act(() => shell.emit("voice://conv", JSON.stringify({ call: first, t: "ended" })));
  await act(() => vi.advanceTimersByTimeAsync(10));
  await next;
  expect(commands()).toContain("voice_conversation_start");
});

it("why a call ended stands above the composer, also under messages", async () => {
  useSettingsStore.setState({ settings: { voice_input_locale: "zh-CN", voice_endpoint_silence_ms: "900", voice_mode: "push_to_talk" } as never });
  render(<CardHostsProvider><OrchestratorChat setChatHistory={vi.fn()} spawns={[]} currentStyle="quartz" setCurrentStyle={vi.fn()} onSendMessage={vi.fn()}
    chatHistory={[{ id: "1", sender: "user", text: "How far is the build?", timestamp: "" }] as never} conversationId="c1" activeThread={null} /></CardHostsProvider>);
  expect(screen.getByText("How far is the build?")).toBeVisible();
  act(() => useCall.setState({ ended: { conversationId: "c1", why: "locked" } }));
  expect(screen.getByText("call.ended.locked")).toBeVisible();
  expect(screen.getByTestId("call-ended").compareDocumentPosition(screen.getByRole("textbox")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

it("after an ordinary end no page says that loading it again ended the call", async () => {
  await act(() => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 }));
  expect(sessionStorage.getItem("arslan.call")).toBe("c1");
  act(() => useCall.getState().hangUp());
  expect(sessionStorage.getItem("arslan.call")).toBeNull();
});
