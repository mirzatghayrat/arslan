import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { changeLanguage: vi.fn() } }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));
const { client } = vi.hoisted(() => ({ client: { request: vi.fn() } }));
vi.mock("../api/client", () => ({
  api: { updateSettings: vi.fn().mockResolvedValue({}), getAccessToken: vi.fn().mockResolvedValue({ token_required: false, token: null }) },
  API_BASE: "",
  request: (...args: unknown[]) => client.request(...args),
  addProviderConfig: vi.fn(), updateProviderConfig: vi.fn().mockResolvedValue({}),
  setPrimaryProviderConfig: vi.fn(), deleteProviderConfig: vi.fn(),
  previewProviderModels: vi.fn().mockResolvedValue({ models: [], fetched_at: null, stale: true, error: null, source: "static" }),
  fetchProviderModels: vi.fn().mockResolvedValue({ models: [], fetched_at: null, stale: false, error: null, source: "static" }),
  testLlm: vi.fn(), testProviderConfig: vi.fn(),
  probeProviderHealth: vi.fn().mockResolvedValue({ state: "reachable_models", latency_ms: 1, detail: null, last_health_at: "2026-07-12T00:00:00" }),
}));
vi.mock("../stores/authStore", () => ({
  useAuthStore: Object.assign((sel: (s: { token: string; setToken: (t: string) => void }) => unknown) => sel({ token: "", setToken: () => {} }),
    { getState: () => ({ token: "", setToken: () => {} }) }),
}));

import type { ProviderConfig, ProviderOption } from "../api/client.types";
import ProviderConfigList from "../components/ProviderConfigList";
import { _resetUnpricedAnswers } from "../components/models/UnpricedNote";

const providers: ProviderOption[] = [
  { key: "custom", label: "Custom", base_url: "", default_model: "", native: false, models: [] },
  { key: "ollama", label: "Ollama", base_url: "", default_model: "", native: false, models: [] },
  { key: "anthropic", label: "Anthropic", base_url: "", default_model: "claude-sonnet-5", native: true, models: [] },
];
const config = (provider: string, model: string): ProviderConfig =>
  ({ id: 1, label: "", provider, model, base_url: "", api_key: "", is_primary: true } as ProviderConfig);

beforeEach(() => {
  _resetUnpricedAnswers();
  // The server's answer: only the unknown name on a hosted provider has no price.
  client.request.mockImplementation(async (path: string) => ({ unpriced: path.includes("provider=custom") && path.includes("model=mystery-9") }));
});
afterEach(cleanup);

describe("the unpriced-model line under the model field in Settings", () => {
  it("shows for a model with no price", async () => {
    render(<ProviderConfigList llmProviders={providers} providerConfigs={[config("custom", "mystery-9")]} onConfigsChange={vi.fn()} />);
    expect(await screen.findByTestId("model-unpriced")).toHaveTextContent("models.unpriced");
  });

  it("does not show for a priced model or an Ollama model", async () => {
    for (const [provider, model] of [["anthropic", "claude-sonnet-5"], ["ollama", "mystery-9"]]) {
      render(<ProviderConfigList llmProviders={providers} providerConfigs={[config(provider, model)]} onConfigsChange={vi.fn()} />);
      await waitFor(() => expect(client.request).toHaveBeenCalledWith(expect.stringContaining(`provider=${provider}`)));
      expect(screen.queryByTestId("model-unpriced")).toBeNull();
      cleanup();
    }
  });
});
