/**
 * Task UX3 — Settings reflow: Test button, DOM ordering.
 *
 * TDD: these tests are written first and drive the implementation.
 */

import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

// ── i18n mock ──────────────────────────────────────────────────────────────────
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { changeLanguage: vi.fn() },
  }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));

vi.mock("../stores/authStore", () => ({
  useAuthStore: { getState: () => ({ token: null }) },
}));

// ── api mock ───────────────────────────────────────────────────────────────────
const mockTestLlm = vi.fn();
const mockTestProviderConfig = vi.fn();
const mockAddProviderConfig = vi.fn();
const mockUpdateProviderConfig = vi.fn();
const mockDeleteProviderConfig = vi.fn();
const mockSetPrimaryProviderConfig = vi.fn();

vi.mock("../api/client", () => ({
  api: {
    updateSettings: vi.fn().mockResolvedValue({}),
  },
  API_BASE: "",
  previewProviderModels: vi.fn().mockResolvedValue({ models: [], fetched_at: null, stale: true, error: null, source: "static" }),
  addProviderConfig: (...args: unknown[]) => mockAddProviderConfig(...args),
  updateProviderConfig: (...args: unknown[]) => mockUpdateProviderConfig(...args),
  setPrimaryProviderConfig: (...args: unknown[]) => mockSetPrimaryProviderConfig(...args),
  deleteProviderConfig: (...args: unknown[]) => mockDeleteProviderConfig(...args),
  testLlm: (...args: unknown[]) => mockTestLlm(...args),
  testProviderConfig: (...args: unknown[]) => mockTestProviderConfig(...args),
  probeProviderHealth: vi.fn().mockResolvedValue({
    state: "reachable_models", latency_ms: 1, detail: null, last_health_at: "2026-07-12T00:00:00",
  }),
}));

import ProviderConfigList from "../components/ProviderConfigList";
import type { ProviderOption, ProviderConfig } from "../api/client.types";

/** MODEL1: Add model starts with no provider picked. */
function pickFirstProvider() {
  fireEvent.click(screen.getByLabelText("Provider"));
  fireEvent.pointerDown(screen.getAllByRole("option")[0]);
}

const providers: ProviderOption[] = [
  {
    key: "deepseek",
    label: "DeepSeek",
    base_url: "",
    default_model: "deepseek-chat",
    native: false,
    models: ["deepseek-chat", "deepseek-reasoner"],
  },
  {
    key: "qwen",
    label: "Qwen",
    base_url: "",
    default_model: "qwen-max",
    native: false,
    models: ["qwen-max", "qwen-plus"],
  },
];

const twoConfigs: ProviderConfig[] = [
  {
    id: 1,
    label: "A",
    provider: "deepseek",
    model: "deepseek-chat",
    base_url: "",
    api_key: "de...cd",
    is_primary: true,
  },
  {
    id: 2,
    label: "B",
    provider: "qwen",
    model: "qwen-max",
    base_url: "",
    api_key: "qw...ef",
    is_primary: false,
  },
];

const oneConfig: ProviderConfig[] = [twoConfigs[0]];

describe("settings clarity", () => {
  it("surfaces a failed default without silently selecting another provider or running a test", async () => {
    const user = userEvent.setup();
    render(<ProviderConfigList llmProviders={providers} providerConfigs={[
      { ...twoConfigs[0], last_health: "failed", last_health_detail: "Synthetic rejected credential" },
      { ...twoConfigs[1], last_health: "ok" },
    ]} onConfigsChange={vi.fn()} />);
    expect(screen.getByTestId("provider-primary-warning")).toHaveTextContent("settings.defaultNeedsAttention");
    await user.click(screen.getByTestId("provider-card-row-1"));
    await user.click(screen.getByTestId("provider-review-primary"));
    expect(screen.getByTestId("provider-card-row-0")).toHaveAttribute("aria-expanded", "true");
    expect(mockSetPrimaryProviderConfig).not.toHaveBeenCalled();
    expect(mockTestProviderConfig).not.toHaveBeenCalled();
  });

  it("keeps common fields visible and connection details collapsed without removing them", () => {
    render(<ProviderConfigList llmProviders={providers} providerConfigs={oneConfig} onConfigsChange={vi.fn()} />);
    const advanced = screen.getByTestId("provider-config-advanced-0");
    expect(advanced).not.toHaveAttribute("open");
    expect(advanced).toContainElement(screen.getByTestId("provider-config-baseurl-0"));
    expect(screen.getByTestId("provider-config-key-0-masked")).toBeVisible();
    expect(screen.getByTestId("provider-config-model-0")).toBeVisible();
    expect(screen.getByText("settings.modelLabel")).toBeVisible();
  });
});

beforeEach(() => {
  vi.clearAllMocks();
  mockAddProviderConfig.mockResolvedValue({
    id: 3,
    label: "C",
    provider: "deepseek",
    model: "deepseek-chat",
    base_url: "",
    api_key: "",
    is_primary: false,
  });
  mockUpdateProviderConfig.mockResolvedValue({});
  mockDeleteProviderConfig.mockResolvedValue({ ok: true });
  mockSetPrimaryProviderConfig.mockResolvedValue({ ok: true });
});

describe("(E) each model is checked on its own", () => {
  it("has no button that checks all of them: the start of the app and every change do", () => {
    render(<ProviderConfigList llmProviders={providers} providerConfigs={twoConfigs} onConfigsChange={vi.fn()} />);
    expect(screen.queryByTestId("provider-test-all")).toBeNull();
  });

  it("puts the one check button in the opened row only", () => {
    render(<ProviderConfigList llmProviders={providers} providerConfigs={twoConfigs} onConfigsChange={vi.fn()} />);
    expect(screen.getByTestId("provider-config-test-0")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-config-test-1")).toBeNull();
  });

  it("the list says which model does not work; why is in the opened row", async () => {
    render(<ProviderConfigList startCollapsed llmProviders={providers} providerConfigs={[
      { ...twoConfigs[0], last_health: "ok" },
      { ...twoConfigs[1], last_health: "failed", last_health_detail: "Invalid API key" },
    ]} onConfigsChange={vi.fn()} />);
    expect(screen.getByTestId("provider-status-0")).toHaveTextContent("modelKeys.works");
    expect(screen.getByTestId("provider-status-1")).toHaveTextContent("modelKeys.notWorking");
    expect(screen.queryByText(/Invalid API key/)).toBeNull();
    fireEvent.click(screen.getByTestId("provider-card-row-1"));
    expect(screen.getByTestId("provider-reason-1")).toHaveTextContent("Invalid API key");
  });
});

// ── (F) Deep test surfaces the latency from testProviderConfig ───────────────

describe("(F) Test latency wiring", () => {
  it("clicking Test on the selected card shows the latency_ms from testProviderConfig", async () => {
    mockTestProviderConfig.mockResolvedValue({ ok: true, latency_ms: 150 });

    render(
      <ProviderConfigList
        llmProviders={providers}
        providerConfigs={twoConfigs}
        onConfigsChange={vi.fn()}
      />
    );

    // The primary config (id 1) is selected by default → its card's Test button
    // runs the one real chat round-trip.
    fireEvent.click(screen.getByTestId("provider-config-test-0"));

    await waitFor(() => {
      expect(mockTestProviderConfig).toHaveBeenCalledWith(1);
      expect(screen.getByText("modelKeys.checkedTook")).toBeInTheDocument();
    });
  });
});

// ── (E) Draft / add-new flow: Add enabled when fields filled (no test gate) ──

describe("(E) Draft config: Add enabled when fields are filled", () => {
  it("Add button is enabled with an empty api_key (P3 FIX 1: keyless local servers)", async () => {
    // D3/B3: api_key is OPTIONAL — keyless configs (ollama, LM Studio, vLLM)
    // are legitimate and the draft is their only UI entry point. The backend
    // accepts empty keys everywhere (empty key = no Authorization header).
    render(
      <ProviderConfigList
        llmProviders={providers}
        providerConfigs={[]}
        onConfigsChange={vi.fn()}
      />
    );

    // Open draft form and pick a provider: its model is filled from the defaults
    fireEvent.click(screen.getByRole("button", { name: /btnAddModel/i }));
    pickFirstProvider();

    // Confirm must NOT be gated on the (empty) api_key
    await waitFor(() => {
      expect(screen.getByTestId("provider-draft-confirm")).not.toBeDisabled();
    });
  });

  it("Add button is enabled once provider + model + api_key are non-empty (no test required)", async () => {
    const user = userEvent.setup();
    render(
      <ProviderConfigList
        llmProviders={providers}
        providerConfigs={[]}
        onConfigsChange={vi.fn()}
      />
    );

    // Open draft form
    fireEvent.click(screen.getByRole("button", { name: /btnAddModel/i }));
    pickFirstProvider();

    // Type an api_key — the picked provider's model is filled from the defaults
    const keyInput = await screen.findByPlaceholderText("settings.labelConfigApiKey");
    await user.type(keyInput, "sk-test-key");

    // Confirm button should now be enabled WITHOUT needing to test first
    await waitFor(() => {
      expect(screen.getByTestId("provider-draft-confirm")).not.toBeDisabled();
    });
  });

  it("does NOT render a per-draft Test button", async () => {
    render(
      <ProviderConfigList
        llmProviders={providers}
        providerConfigs={[]}
        onConfigsChange={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /btnAddModel/i }));
    pickFirstProvider();

    await waitFor(() => {
      expect(screen.queryByTestId("provider-draft-test")).toBeNull();
    });
  });
});
