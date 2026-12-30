/** The voice made on this Mac as he meets it (docs/specs/2026-12-23-voice.md, 3): a download in Settings, on his click only, and
 *  what the call window says when it stops working. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: { size?: string; done?: string }) => (o?.size ? `${k}:${o.done}/${o.size}` : k), i18n: { resolvedLanguage: "en" } }),
}));
const api = vi.hoisted(() => ({ getVoiceModel: vi.fn(), downloadVoiceModel: vi.fn(), removeVoiceModel: vi.fn(), downloadEarModel: vi.fn() }));
vi.mock("../api/client", async (orig) => {
  const real = await orig<typeof import("../api/client")>();
  return { ...real, request: vi.fn(async () => ({})), api: { ...real.api, ...api } };
});

import type { CallModel } from "../api/client.types";
import { begun, onLine } from "../call/machine";
import CallModelRow from "../components/settings/CallModelRow";
import { useVoiceModel } from "../lib/callModels";

const TOTAL = 359_719_088;
let server: CallModel;
const says = (o: Partial<CallModel>) => { server = { ...server, ...o }; return server; };
const row = () => screen.getByTestId("mouth-model");

beforeEach(() => {
  vi.useFakeTimers();
  server = { state: "absent", done: 0, total: TOTAL, why: null };
  api.getVoiceModel.mockImplementation(async () => server);
  api.downloadVoiceModel.mockImplementation(async () => says({ state: "downloading", why: null }));
  api.removeVoiceModel.mockImplementation(async () => says({ state: "absent", done: 0, why: null }));
  useVoiceModel.setState({ model: null });
});
afterEach(() => { cleanup(); vi.useRealTimers(); for (const f of Object.values(api)) f.mockReset(); });
const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

it("downloads on his click only, shows how far it is, and can be removed", async () => {
  render(<CallModelRow kind="mouth" />);
  await tick();
  expect(row()).toHaveTextContent("mouth.about:0.00/0.36");
  await tick(30_000);
  expect(api.downloadVoiceModel).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("mouth-get"));
  says({ done: TOTAL / 2 });
  await tick(1000);
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");
  says({ state: "ready", done: TOTAL });
  await tick(1000);
  expect(row()).toHaveTextContent("mouth.has:0.36/0.36");
  fireEvent.click(screen.getByTestId("mouth-remove"));
  await tick();
  expect(row()).toHaveAttribute("data-state", "absent");
  expect(api.downloadEarModel).not.toHaveBeenCalled();
});

it("is told in the call when the voice is gone, apart from Google's", () => {
  const call = begun("c1", 0, 1);
  expect(onLine(call, { t: "notice", code: "voice_gone" }, 0)).toMatchObject({ call: { note: "voice" } });
  expect(onLine(call, { t: "notice", code: "google_failed" }, 0)).toMatchObject({ call: { note: "google" } });
  expect(onLine(call, { t: "notice", code: "server_failed" }, 0)).toMatchObject({ call: { note: "server" } });
});
