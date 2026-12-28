/** The two rows of a call on the real Settings page: what of them is read without a click, and that they follow the keys. */
import React from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, v?: { label?: string }) => k + (v?.label ? `:${v.label}` : ""), i18n: { changeLanguage: vi.fn(), resolvedLanguage: "en" } }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));
const { options, ear } = vi.hoisted(() => ({ options: vi.fn(), ear: vi.fn() }));
vi.mock("../api/client", () => ({
  ApiError: class ApiError extends Error {},
  api: { updateSettings: vi.fn().mockResolvedValue({}), getAccessToken: vi.fn().mockResolvedValue({ token_required: false, token: null }),
    resetAccessToken: vi.fn(), getVoiceOptions: options, getEarModel: ear },
  API_BASE: "", request: vi.fn().mockResolvedValue([]), addProviderConfig: vi.fn(), updateProviderConfig: vi.fn(), setPrimaryProviderConfig: vi.fn(),
  deleteProviderConfig: vi.fn(), probeProviderHealth: vi.fn().mockResolvedValue({ state: "reachable_models", latency_ms: 1, detail: null, last_health_at: "2026-07-12T00:00:00" }),
  listProviderConfigs: vi.fn().mockResolvedValue([]),
}));
vi.mock("../stores/authStore", () => ({
  useAuthStore: Object.assign((sel: (s: object) => unknown) => sel({ token: "", setToken: () => {} }), { getState: () => ({ token: "", setToken: () => {} }) }),
}));
import SettingsScreen from "../components/SettingsScreen";
import type { AppSettings } from "../types";
afterEach(() => { cleanup(); vi.clearAllMocks(); });
const settings = { searchProvider: "tavily", searchBaseUrl: "", apiKeySearch: "", githubToken: "", language: "en", theme: "dark", orchestratorShellEnabled: false,
  defaultPermissionMode: "ask", backgroundJobBudget: "standard", workspaceDir: "", heartbeatEnabled: false, heartbeatChecklist: "", lanDiscoveryEnabled: false,
  sshEnabled: false, defaultReadEnabled: true, voiceInputLocale: "", voiceMode: "push_to_talk", voiceEndpointSilenceMs: 900, mcpServerEnabled: false,
  voiceGoogleConfigId: "3", voiceGoogleVoice: "Kore" } as unknown as AppSettings;
const gemini = (o: object) => ({ id: 3, label: "Mine", provider: "gemini", model: "gemini-3-pro", base_url: "", api_key: "AI••••", is_primary: true, last_health: null, ...o });
const page = (configs: object[]) => <SettingsScreen settings={settings} setSettings={vi.fn()} llmProviders={[]} searchProviders={["tavily"]} backendStatus="online"
  providerConfigs={configs as never} />;
it("both rows stand on the page, and what goes to Google is read before anything is opened or chosen", async () => {
  options.mockResolvedValue({ keys: [{ id: 3, label: "Mine" }], voices: ["Kore"], chosen: null });
  ear.mockResolvedValue({ state: "absent", done: 0, total: 2.35e9, why: null, offered: true });
  render(page([gemini({})]));
  expect(await screen.findByTestId("call-voice-setting")).toBeVisible();
  expect(await screen.findByTestId("ear-model")).toBeVisible();
  expect(screen.getByText("settings.callVoiceDesc")).toBeVisible();
  expect(await screen.findByText("settings.callVoiceTerms")).toBeVisible();
  expect(options).toHaveBeenCalledTimes(1);
});
it("the sentence of the offer stands at the choice", async () => {
  options.mockResolvedValue({ keys: [], voices: [], chosen: null });
  ear.mockResolvedValue({ state: "absent", done: 0, total: 2.35e9, why: null, offered: true });
  render(page([]));
  await screen.findByTestId("ear-model");
  expect(screen.getByText(/ear\.why/)).toBeVisible();
});
it("the chosen key's entry is pointed at a proxy on the same page, so the server goes back to the Mac's voice: the row follows", async () => {
  options.mockResolvedValue({ keys: [{ id: 3, label: "Mine" }], voices: ["Kore"], chosen: 3 });
  const { rerender } = render(page([gemini({})]));
  await waitFor(() => expect((screen.getByTestId("call-voice") as HTMLSelectElement).value).toBe("3"));
  options.mockResolvedValue({ keys: [], voices: ["Kore"], chosen: null });
  rerender(page([gemini({ base_url: "https://proxy.example/v1" })]));
  await waitFor(() => expect(options).toHaveBeenCalledTimes(2));
  await waitFor(() => expect((screen.getByTestId("call-voice") as HTMLSelectElement).value).toBe(""));
});
