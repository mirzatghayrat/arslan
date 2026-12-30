/** Picking the voice of English calls in Settings, and when the sentence it plays stops. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en" } }) }));
const api = vi.hoisted(() => ({ sampleVoice: vi.fn(), getVoiceModel: vi.fn() }));
vi.mock("../api/client", async (orig) => {
  const real = await orig<typeof import("../api/client")>();
  return { ...real, request: vi.fn(async () => ({})), api: { ...real.api, ...api } };
});

import { begun } from "../call/machine";
import { useCall } from "../call/store";
import CallModelRow from "../components/settings/CallModelRow";
import EnglishVoices from "../components/settings/EnglishVoices";
import { useVoiceModel } from "../lib/callModels";
import { useOwnVoice } from "../lib/ownVoice";

interface Player { closed: boolean; started: boolean; samples: number[]; over: () => void }
let players: Player[];
class Sound {
  me: Player = { closed: false, started: false, samples: [], over: () => {} };
  destination = {};
  constructor() { players.push(this.me); }
  createBuffer(_channels: number, length: number, rate: number) {
    expect(rate).toBe(24000);
    const data = new Float32Array(length);
    return { data, getChannelData: () => data };
  }
  createBufferSource() {
    const { me } = this;
    const source = { buffer: null as null | { data: Float32Array }, onended: () => {}, connect: () => {},
      start: () => { me.started = true; me.samples = [...source.buffer!.data]; me.over = () => source.onended(); } };
    return source;
  }
  async close() { this.me.closed = true; }
}
const menu = () => screen.getByTestId("english-voice") as HTMLSelectElement;
const settle = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });
const pick = async (id: string) => { fireEvent.change(menu(), { target: { value: id } }); await settle(); };

beforeEach(() => {
  players = [];
  vi.stubGlobal("AudioContext", Sound);
  api.sampleVoice.mockResolvedValue({ pcm: btoa(String.fromCharCode(0, 64, 0, 192)) });     // 16384 and -16384
  useCall.setState({ call: null });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); useCall.setState({ call: null }); useOwnVoice.setState({ server: null }); });

it("has the first voice until he picks another, and picking one plays a sentence of it", async () => {
  const onChange = vi.fn();
  const { rerender } = render(<EnglishVoices value="" onChange={onChange} />);
  expect([menu().value, menu().options.length]).toEqual(["am_fenrir", 4]);
  expect(menu().selectedOptions[0]).toHaveTextContent("mouth.voices.am_fenrir · mouth.american");
  expect([players.length, api.sampleVoice.mock.calls.length]).toEqual([0, 0]);
  await pick("bm_daniel");
  expect(onChange.mock.calls).toEqual([["bm_daniel"]]);
  expect(api.sampleVoice).toHaveBeenCalledWith("bm_daniel");
  expect(players[0]).toMatchObject({ started: true, closed: false, samples: [0.5, -0.5] });
  rerender(<EnglishVoices value="bm_daniel" onChange={onChange} />);
  expect(menu().value).toBe("bm_daniel");
  act(() => players[0].over());
  expect(players[0].closed).toBe(true);
});

it("has his own speech server first while it is there and he said yes to it, and a voice he picked stays", async () => {
  const at = (o: object) => act(() => useOwnVoice.setState({ server: { name: "Made Up", up: true, said: true, too_long: false, ...o } }));
  at({});
  const onChange = vi.fn();
  const { rerender } = render(<EnglishVoices value="" onChange={onChange} />);
  expect([menu().value, menu().options.length, menu().options[0].textContent]).toEqual(["", 5, "Made Up"]);
  rerender(<EnglishVoices value="bm_george" onChange={onChange} />);
  expect(menu().value).toBe("bm_george");
  await pick("");
  expect(onChange.mock.calls).toEqual([[""]]);
  expect(players.length).toBe(0);                                     // nothing of it is played here
  rerender(<EnglishVoices value="" onChange={onChange} />);
  for (const o of [{ up: false }, { said: false }, { said: null }]) {
    at(o);
    expect([menu().value, menu().options.length]).toEqual(["am_fenrir", 4]);
  }
});

it("stops it when another is picked, when Settings is left and when a call begins", async () => {
  const { unmount } = render(<EnglishVoices value="" onChange={vi.fn()} />);
  await pick("am_michael");
  await pick("bm_george");
  expect(players.map((p) => p.closed)).toEqual([true, false]);
  act(() => useCall.setState({ call: begun("c1", 0, 1) }));
  expect(players[1].closed).toBe(true);
  act(() => useCall.setState({ call: null }));
  await pick("bm_daniel");
  unmount();
  expect(players[2].closed).toBe(true);
});

it("plays nothing that comes after it was stopped", async () => {
  let come: (sound: { pcm: string }) => void = () => {};
  api.sampleVoice.mockReturnValueOnce(new Promise((r) => { come = r; }));
  const { unmount } = render(<EnglishVoices value="" onChange={vi.fn()} />);
  await pick("am_michael");
  unmount();
  come({ pcm: btoa("abcd") });
  await settle();
  expect(players[0]).toMatchObject({ closed: true, started: false });
});

it("only picks during a call", async () => {
  useCall.setState({ call: begun("c1", 0, 1) });
  const onChange = vi.fn();
  render(<EnglishVoices value="" onChange={onChange} />);
  await pick("bm_george");
  expect(onChange).toHaveBeenCalledWith("bm_george");
  expect([players.length, api.sampleVoice.mock.calls.length]).toEqual([0, 0]);
});

it("says so when it couldn't be played, and he has the voice all the same", async () => {
  api.sampleVoice.mockRejectedValueOnce(new Error("not now"));
  const onChange = vi.fn();
  render(<EnglishVoices value="" onChange={onChange} />);
  await pick("bm_george");
  expect(screen.getByRole("status")).toHaveTextContent("mouth.noSample");
  expect(onChange).toHaveBeenCalledWith("bm_george");
  expect(players[0].closed).toBe(true);
});

it("takes the note away when he picks another during a call", async () => {
  api.sampleVoice.mockRejectedValueOnce(new Error("not now"));
  render(<EnglishVoices value="" onChange={vi.fn()} />);
  await pick("bm_george");
  act(() => useCall.setState({ call: begun("c1", 0, 1) }));
  await pick("bm_daniel");
  expect(screen.queryByRole("status")).toBeNull();
});

it("stands in Settings only once the download is there", async () => {
  const total = 359_719_088;
  api.getVoiceModel.mockResolvedValue({ state: "absent", done: 0, total, why: null });
  useVoiceModel.setState({ model: null });
  render(<CallModelRow kind="mouth"><EnglishVoices value="" onChange={vi.fn()} /></CallModelRow>);
  await settle();
  expect(screen.queryByTestId("english-voice")).toBeNull();
  act(() => useVoiceModel.setState({ model: { state: "ready", done: total, total, why: null } }));
  expect(menu()).toBeVisible();
});

it("calls each voice by its own name, the same in every language", () => {
  const files = import.meta.glob<{ mouth: { voices: object } }>("../locales/{de,en,es,fr,ja,zh}.json", { eager: true, import: "default" });
  expect(Object.keys(files)).toHaveLength(6);
  for (const file of Object.values(files)) {
    expect(file.mouth.voices).toEqual({ am_fenrir: "Fenrir", am_michael: "Michael", bm_daniel: "Daniel", bm_george: "George" });
  }
});
