/**
 * A setting changed less than the debounce before leaving Settings must still be
 * saved. The hook sends what it buffered when it unmounts; nothing else.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, render, renderHook, screen, fireEvent } from "@testing-library/react";
import { StrictMode, useState } from "react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { changeLanguage: vi.fn() } }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));

const mockUpdateSettings = vi.fn();
vi.mock("../api/client", () => ({
  ApiError: class ApiError extends Error {},
  api: {
    updateSettings: (...a: unknown[]) => mockUpdateSettings(...a),
    embeddingStatus: vi.fn().mockResolvedValue(null),
    getAccessToken: vi.fn().mockResolvedValue({ token_required: false, token: null }),
    resetAccessToken: vi.fn().mockResolvedValue({ token: "t" }),
  },
  API_BASE: "",
  request: vi.fn().mockResolvedValue({ rules: [] }),
  addProviderConfig: vi.fn(),
  updateProviderConfig: vi.fn(),
  setPrimaryProviderConfig: vi.fn(),
  deleteProviderConfig: vi.fn(),
  probeProviderHealth: vi.fn(),
}));
vi.mock("../stores/authStore", () => ({
  useAuthStore: Object.assign(
    (sel: (s: { token: string; setToken: (t: string) => void }) => unknown) => sel({ token: "", setToken: () => {} }),
    { getState: () => ({ token: "", setToken: () => {} }) },
  ),
}));
const toastSpy = vi.fn();
vi.mock("../components/kit", async (orig) => ({
  ...(await orig<typeof import("../components/kit")>()),
  toast: (...a: unknown[]) => toastSpy(...a),
}));

import { useDebouncedSettingsSave } from "../hooks/useDebouncedSettingsSave";
import SettingsScreen from "../components/SettingsScreen";
import type { AppSettings } from "../types";

const base: AppSettings = {
  searchProvider: "tavily", searchBaseUrl: "", apiKeySearch: "tvly-••••", githubToken: "",
  language: "en", theme: "dark", telemetry: false, orchestratorShellEnabled: false,
  defaultPermissionMode: "ask", backgroundJobBudget: "standard", workspaceDir: "",
  heartbeatEnabled: false, heartbeatChecklist: "", lanDiscoveryEnabled: false, sshEnabled: false,
  defaultReadEnabled: true, voiceInputLocale: "", voiceMode: "push_to_talk", voiceEndpointSilenceMs: 900,
  mcpServerEnabled: false,
};

function hook(opts: { enabled?: boolean; onLeaveSaveFailed?: () => void; strict?: boolean } = {}) {
  let settings = { ...base };
  const setLocalSettings = vi.fn((u: AppSettings | ((p: AppSettings) => AppSettings)) => {
    settings = typeof u === "function" ? u(settings) : u;
  });
  const onPersisted = vi.fn();
  const r = renderHook(
    () => useDebouncedSettingsSave({ settings, setLocalSettings, onPersisted, enabled: opts.enabled ?? true, onLeaveSaveFailed: opts.onLeaveSaveFailed }),
    opts.strict ? { wrapper: StrictMode } : undefined,
  );
  return { ...r, onPersisted };
}

beforeEach(() => {
  vi.useFakeTimers();
  mockUpdateSettings.mockReset();
  mockUpdateSettings.mockResolvedValue({});
  toastSpy.mockClear();
});
afterEach(() => vi.useRealTimers());

describe("settings saved when leaving", () => {
  it("flip then leave at once: one save, only that field", async () => {
    const h = hook();
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
    expect(Object.keys(mockUpdateSettings.mock.calls[0][0])).toHaveLength(1);
    expect(h.onPersisted).toHaveBeenCalledWith({ orchestratorShellEnabled: true });
    await act(async () => { vi.advanceTimersByTime(5000); });
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
  });

  it("the work budget tier, flipped just before leaving, is saved alone (no dollar limit rides along)", async () => {
    const h = hook();
    act(() => h.result.current.saveField({ backgroundJobBudget: "ample" }));
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
    expect(mockUpdateSettings.mock.calls[0][0]).toEqual({ background_job_budget: "ample" });
  });

  it("flip, save finishes, then leave: no second save", async () => {
    const h = hook();
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    await act(async () => { vi.advanceTimersByTime(700); });
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
  });

  it("nothing pending: leaving saves nothing (also under StrictMode)", async () => {
    const h = hook({ strict: true });
    expect(mockUpdateSettings).not.toHaveBeenCalled();
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).not.toHaveBeenCalled();
  });

  it("a typed key that was never blurred is not sent", async () => {
    const h = hook();
    act(() => h.result.current.editKeyField("githubToken", "ghp_typed"));
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(mockUpdateSettings.mock.calls[0][0])).not.toContain("ghp_typed");
  });

  it("typed key alone, then leave: nothing sent", async () => {
    const h = hook();
    act(() => h.result.current.editKeyField("githubToken", "ghp_typed"));
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).not.toHaveBeenCalled();
  });

  it("offline: nothing is sent on leave", async () => {
    const h = hook({ enabled: false });
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    h.unmount();
    await act(async () => {});
    expect(mockUpdateSettings).not.toHaveBeenCalled();
  });

  it("a failed save on leave reports through onLeaveSaveFailed", async () => {
    mockUpdateSettings.mockRejectedValueOnce(new Error("boom"));
    const failed = vi.fn();
    const h = hook({ onLeaveSaveFailed: failed });
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    h.unmount();
    await act(async () => {});
    expect(failed).toHaveBeenCalledTimes(1);
  });

  it("a failed save while the screen is open does not call it", async () => {
    mockUpdateSettings.mockRejectedValueOnce(new Error("boom"));
    const failed = vi.fn();
    const h = hook({ onLeaveSaveFailed: failed });
    act(() => h.result.current.saveField({ orchestratorShellEnabled: true }));
    await act(async () => { vi.advanceTimersByTime(700); });
    expect(failed).not.toHaveBeenCalled();
  });
});

describe("Settings screen: leave and come back", () => {
  function App() {
    const [settings, setSettings] = useState<AppSettings>({ ...base });
    const [open, setOpen] = useState(true);
    return (
      <>
        <button data-testid="leave" onClick={() => setOpen(false)} />
        <button data-testid="back" onClick={() => setOpen(true)} />
        {open && (
          <SettingsScreen settings={settings} setSettings={setSettings} llmProviders={[]} searchProviders={["tavily"]} backendStatus="online" />
        )}
      </>
    );
  }

  it("reopening shows the value that was flipped just before leaving", async () => {
    render(<App />);
    const sw = () => screen.getByTestId("settings-technical-details") as HTMLInputElement;
    expect(sw().checked).toBe(false);
    fireEvent.click(sw());
    fireEvent.click(screen.getByTestId("leave"));
    await act(async () => {});
    expect(mockUpdateSettings).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("back"));
    expect(sw().checked).toBe(true);
  });

  it("a failed save on leave shows a toast", async () => {
    mockUpdateSettings.mockRejectedValueOnce(new Error("boom"));
    render(<App />);
    fireEvent.click(screen.getByTestId("settings-technical-details"));
    fireEvent.click(screen.getByTestId("leave"));
    await act(async () => {});
    expect(toastSpy).toHaveBeenCalledWith("settings.saveFailed");
  });
});
