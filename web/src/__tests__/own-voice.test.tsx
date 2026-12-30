/** A speech server of his own, as Settings and a beginning call see it: only looked for, asked about by macOS, taken back at once. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { options, could, model } = vi.hoisted(() => ({ options: vi.fn(), could: vi.fn(), model: vi.fn() }));
vi.mock("../api/client", async (orig) => {
  const real = await orig<typeof import("../api/client")>();
  return { ...real, api: { ...real.api, getVoiceOptions: options, defaultVoiceSpeaks: could, getVoiceModel: model } };
});
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, v?: { name: string; voice: string }) => k + (v ? `:${v.name}:${v.voice}` : "") }) }));

import { useCall } from "../call/store";
import CallVoice from "../components/settings/CallVoice";
import { useOwnVoice } from "../lib/ownVoice";
import { useVoiceModel } from "../lib/callModels";
import type { SpeechServer } from "../lib/shell";
import { fakeShell } from "./fakeShell";

const THERE: SpeechServer = { name: "Made Up", up: true, said: true, too_long: false };
const MAC = "settings.callVoiceMac";
let now: SpeechServer;
const invoke = vi.fn(async (command: string, _args?: object): Promise<unknown> => (command === "voice_speech_server" ? now : undefined));
const shell = fakeShell(invoke);
const acts = () => invoke.mock.calls.filter(([c]) => c === "voice_speech_server").map(([, args]) => args);
const press = async (name: string, then: SpeechServer) => { now = then; fireEvent.click(screen.getByText(name)); await act(async () => {}); };

beforeEach(() => {
  now = THERE;
  options.mockResolvedValue({ keys: [], voices: ["Kore"], chosen: null });
  could.mockReset().mockResolvedValue(true);
  useVoiceModel.setState({ model: null });
  useOwnVoice.setState({ server: null });
  useCall.setState({ call: null, ended: null });
});
afterEach(() => { cleanup(); invoke.mockClear(); act(() => useCall.getState().hangUp()); act(() => shell.emit("voice://conv", JSON.stringify({ call: 1, t: "ended" }))); });
const show = async () => { render(<CallVoice configId="" voice="" onChange={vi.fn()} />); await screen.findByTestId("call-voice-default"); };

it.each<[string, Partial<SpeechServer>, string, string]>([
  ["speaks", {}, `settings.callVoiceOwn:Made Up:${MAC}`, "settings.callVoiceDont"],
  ["isn't running", { up: false }, `settings.callVoiceDown:Made Up:${MAC}`, "settings.callVoiceDont"],
  ["got a no", { said: false }, `settings.callVoiceNotOwn:Made Up:${MAC}`, "settings.callVoiceUse"],
  ["got a no and isn't running", { up: false, said: false }, `settings.callVoiceDown:Made Up:${MAC}`, "settings.callVoiceUse"],
  ["was never asked about", { said: null }, `settings.callVoiceNotOwn:Made Up:${MAC}`, "settings.callVoiceUse"],
])("says in one line that it %s, with the way to change it", async (_case, how, line, way) => {
  now = { ...THERE, ...how };
  await show();
  expect(await screen.findByTestId("call-voice-own")).toHaveTextContent(`${line} ${way}`);
  expect(acts()).toEqual([{ act: "look" }]);
});

it("is taken back with one press, and comes back only through the question of macOS", async () => {
  await show();
  await screen.findByTestId("call-voice-own");
  await press("settings.callVoiceDont", { ...THERE, said: false });
  expect(screen.getByTestId("call-voice-own")).toHaveTextContent(`settings.callVoiceNotOwn:Made Up:${MAC}`);
  await press("settings.callVoiceUse", { ...THERE, said: false });                 // he said no there again
  expect(screen.getByTestId("call-voice-own")).toHaveTextContent(`settings.callVoiceNotOwn:Made Up:${MAC}`);
  await press("settings.callVoiceUse", THERE);
  expect(screen.getByTestId("call-voice-own")).toHaveTextContent(`settings.callVoiceOwn:Made Up:${MAC}`);
  expect(acts()).toEqual([{ act: "look" }, { act: "off" }, { act: "use" }, { act: "use" }]);
});

it("shows what holds when his press was not kept", async () => {
  await show();
  await screen.findByTestId("call-voice-own");
  invoke.mockRejectedValueOnce("not_set");
  await press("settings.callVoiceDont", THERE);
  expect(screen.getByTestId("call-voice-own")).toHaveTextContent(`settings.callVoiceOwn:Made Up:${MAC}`);
});

it("is looked for again when he comes back to the window", async () => {
  now = { name: null, up: false, said: null, too_long: false };
  await show();
  await waitFor(() => expect(acts().length).toBe(1));
  expect(screen.queryByTestId("call-voice-own")).toBeNull();
  now = THERE;
  act(() => { window.dispatchEvent(new Event("focus")); });
  expect(await screen.findByTestId("call-voice-own")).toBeVisible();
});

it("says why there can be none when the account's name is too long", async () => {
  now = { name: null, up: false, said: null, too_long: true };
  await show();
  expect(await screen.findByText("settings.callVoiceTooLong")).toBeVisible();
});

it("while Google's voice is picked only a yes is shown, and it can be taken back there", async () => {
  options.mockResolvedValue({ keys: [{ id: 3, label: "Mine" }], voices: ["Kore"], chosen: 3 });
  render(<CallVoice configId="3" voice="" onChange={vi.fn()} />);
  await screen.findByTestId("call-voice-name");
  expect(await screen.findByTestId("call-voice-own")).toHaveTextContent("settings.callVoiceKept:Made Up");
  await press("settings.callVoiceDont", { ...THERE, said: false });
  expect(acts().at(-1)).toEqual({ act: "off" });
  expect(screen.queryByTestId("call-voice-own")).toBeNull();
  for (const how of [{ said: null }, { name: null, up: false, said: null, too_long: true }]) {
    act(() => useOwnVoice.setState({ server: { ...THERE, ...how } }));
    expect(screen.queryByText(/callVoice(NotOwn|TooLong)/)).toBeNull();
  }
});

it.each<[string, string, string, Partial<SpeechServer>, string]>([
  ["en-US", "ready", "bm_daniel", {}, "Beside:Made Up:mouth.voices.bm_daniel"],
  ["en-US", "ready", "bm_daniel", { up: false }, "Down:Made Up:mouth.voices.bm_daniel"],
  ["en-US", "ready", "", { up: false }, "Down:Made Up:mouth.voices.am_fenrir"],
  ["en-US", "ready", "gone", { said: false }, "NotOwn:Made Up:mouth.voices.am_fenrir"],
  ["en-US", "ready", "", {}, "Own:Made Up"],
  ["en-US", "none", "bm_daniel", {}, "Own:Made Up"],
  ["en-US", "none", "bm_daniel", { up: false }, `Down:Made Up:${MAC}`],
  ["zh-CN", "ready", "bm_daniel", {}, "Own:Made Up"],
  ["zh-CN", "ready", "bm_daniel", { said: false }, `NotOwn:Made Up:${MAC}`],
])("names the voice that speaks in a call: %s, the English voices %s, picked %j, %j", async (locale, state, english, how, line) => {
  now = { ...THERE, ...how };
  useVoiceModel.setState({ model: { state } as never });
  render(<CallVoice configId="" voice="" onChange={vi.fn()} locale={locale} english={english} />);
  expect(await screen.findByTestId("call-voice-own")).toHaveTextContent(`settings.callVoice${line}`);
});

const started = () => invoke.mock.calls.some(([c]) => c === "voice_conversation_start");
const call = () => useCall.getState().start({ conversationId: "c1", locale: "zh-CN", silenceMs: 900 });

it("a call begins only after his answer, and not at all when he hung up meanwhile", async () => {
  for (const hungUp of [false, true]) {
    invoke.mockClear();
    let answer = () => {};
    invoke.mockImplementationOnce(() => new Promise((r) => { answer = () => r(THERE); }));
    const begins = call();
    await waitFor(() => expect(acts()).toEqual([{ act: "call" }]), { timeout: 4000 });
    expect(started()).toBe(false);
    if (hungUp) act(() => useCall.getState().hangUp());
    answer();
    await act(() => begins);
    expect(started()).toBe(!hungUp);
    act(() => useCall.getState().hangUp());
  }
});

it("nobody is asked about it when it would not speak in this call, or when the server doesn't say", async () => {
  for (const answer of [() => could.mockResolvedValueOnce(false), () => could.mockRejectedValueOnce(new Error("no answer"))]) {
    invoke.mockClear();
    answer();
    await act(call);
    expect(could).toHaveBeenLastCalledWith("zh-CN");
    expect([acts(), started()]).toEqual([[], true]);
    act(() => useCall.getState().hangUp());
    act(() => shell.emit("voice://conv", JSON.stringify({ call: 1, t: "ended" })));
  }
});

it("a call begins all the same when there is no such command or his answer was not kept", async () => {
  invoke.mockRejectedValueOnce("not_set");
  await act(call);
  expect(started()).toBe(true);
});
