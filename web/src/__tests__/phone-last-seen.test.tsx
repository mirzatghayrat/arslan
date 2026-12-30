/** An iPhone reads "Connected" only while it was heard from in the last three minutes; then the row says when. */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) => (o && "when" in o ? `${key}:${o.when}` : o && "n" in o ? `${key}:${o.n}` : key);
  return { useTranslation: () => ({ t, i18n: { language: "en" } }) };
});

import PhoneSection from "../components/settings/PhoneSection";
import { api } from "../api/client";

beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2026-12-29T12:00:00Z")); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

it("turns by itself when the time is over, with no new answer from the server", async () => {
  const answer = vi.spyOn(api, "phoneStatus").mockResolvedValueOnce({ connected: true, bridge: {}, pending: [], code: null,
    devices: [{ device_id: "a", name: "A", state: "connected", last_seen: "2026-12-29T11:59:00Z" }] })
    .mockImplementation(() => new Promise(() => {}));                         // nothing more is heard
  render(<PhoneSection pollMs={24 * 3600_000} />);
  await wait(0);
  const state = () => screen.getByTestId("phone-device-state-a");
  expect(state()).toHaveTextContent(/^settings\.phoneConnected$/);
  await wait(2 * 60_000 - 1000);
  expect(state()).toHaveTextContent(/^settings\.phoneConnected$/);
  await wait(1000);
  expect(state()).toHaveTextContent("settings.phoneLastSeen:settings.timeMinutesAgo:3");
  expect(state()).toHaveAttribute("data-state", "away");
  expect(state().querySelector(".animate-pulse")).toBeNull();
  expect(answer.mock.calls.length).toBeLessThanOrEqual(2);
});
