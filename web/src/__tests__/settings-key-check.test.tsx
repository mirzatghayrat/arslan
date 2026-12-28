/** Settings › Models: a new key is checked before it replaces the saved one, and the page never shows a whole key. */
import React, { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { changeLanguage: vi.fn() } }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));
vi.mock("../stores/authStore", () => ({ useAuthStore: { getState: () => ({ token: null }) } }));

const testLlm = vi.fn();
const testProviderConfig = vi.fn();
const updateProviderConfig = vi.fn();
const addProviderConfig = vi.fn();
vi.mock("../api/client", () => ({
  testLlm: (...a: unknown[]) => testLlm(...a),
  testProviderConfig: (...a: unknown[]) => testProviderConfig(...a),
  updateProviderConfig: (...a: unknown[]) => updateProviderConfig(...a),
  addProviderConfig: (...a: unknown[]) => addProviderConfig(...a),
  setPrimaryProviderConfig: vi.fn(),
  deleteProviderConfig: vi.fn(),
  previewProviderModels: vi.fn().mockResolvedValue({ models: [], fetched_at: null, stale: true, error: null, source: "static" }),
  fetchProviderModels: vi.fn().mockResolvedValue({ models: [], fetched_at: null, stale: false, error: null, source: "static" }),
}));

import ProviderConfigList from "../components/ProviderConfigList";
import { faultOf } from "../components/settings/KeyField";
import type { ProviderConfig, ProviderOption } from "../api/client.types";

const SECRET = "sk-made-up-0123456789-WXYZ";
const providers: ProviderOption[] = [
  { key: "deepseek", label: "DeepSeek", base_url: "", default_model: "deepseek-chat", native: false, models: ["deepseek-chat", "deepseek-reasoner"] },
];
const saved: ProviderConfig = {
  id: 1, label: "A", provider: "deepseek", model: "deepseek-chat", base_url: "https://made-up.example/v1", api_key: "sk-...ABCD",
  key_status: "set", is_primary: true, last_health: "ok", last_health_at: "2026-12-28T08:00:00",
};

function Page({ config = saved }: { config?: ProviderConfig }) {
  const [configs, setConfigs] = useState([config]);
  return <ProviderConfigList llmProviders={providers} providerConfigs={configs} onConfigsChange={setConfigs} />;
}
const paste = (el: Element, text: string) => fireEvent.paste(el, { clipboardData: { getData: () => text } });
const replaceWith = (text: string) => {
  fireEvent.click(screen.getByTestId("provider-config-key-0-replace"));
  paste(screen.getByTestId("provider-config-key-0"), text);
};
const trial = () => screen.findByTestId("provider-config-trial-0");
const failed = async () => { await waitFor(async () => expect(await trial()).toHaveAttribute("data-state", "failed")); return trial(); };

beforeEach(() => {
  testLlm.mockReset().mockResolvedValue({ ok: true, latency_ms: 1800 });
  testProviderConfig.mockReset().mockResolvedValue({ ok: true, latency_ms: 900 });
  updateProviderConfig.mockReset().mockResolvedValue({});
  addProviderConfig.mockReset();
});

describe("replacing a saved key", () => {
  it("checks a pasted key at once with the row's model and address, then saves it, then stores the verdict", async () => {
    render(<Page />);
    replaceWith(`  ${SECRET}\n`);
    expect(screen.getByTestId("provider-config-trial-0")).toHaveAttribute("data-state", "checking");
    expect(updateProviderConfig).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByText("modelKeys.newWorks")).toBeInTheDocument());
    expect(testLlm).toHaveBeenCalledWith({ provider: "deepseek", model: "deepseek-chat", base_url: "https://made-up.example/v1", api_key: SECRET });
    expect(updateProviderConfig).toHaveBeenCalledWith(1, { api_key: SECRET });
    expect(testProviderConfig).toHaveBeenCalledWith(1);
    expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("WXYZ");
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("keeps the saved key when the new one is refused, and says so in red", async () => {
    testLlm.mockResolvedValue({ ok: false, error: "The key was refused.", code: "auth" });
    render(<Page />);
    replaceWith(SECRET);
    const line = await failed();
    expect(line).toHaveAttribute("data-fault", "key");
    expect(line).toHaveTextContent("modelKeys.refused");
    expect(line).toHaveTextContent("The key was refused.");
    expect(document.querySelector(".key-field")).toHaveAttribute("data-look", "refused");
    expect(updateProviderConfig).not.toHaveBeenCalled();
    expect(document.body.innerHTML).not.toContain(SECRET);

    fireEvent.click(screen.getByTestId("provider-config-trial-0-keep"));
    expect(screen.queryByTestId("provider-config-trial-0")).toBeNull();
    expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("ABCD");
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "ok");
  });

  it("saves a key that did not pass only when asked to", async () => {
    testLlm.mockResolvedValue({ ok: false, error: "No balance.", code: "payment" });
    render(<Page />);
    replaceWith(SECRET);
    const line = await failed();
    expect(line).toHaveTextContent("modelKeys.notPassed");
    expect(document.querySelector(".key-field")).toHaveAttribute("data-look", "rest");
    fireEvent.click(screen.getByTestId("provider-config-trial-0-save"));
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { api_key: SECRET }));
    await waitFor(() => expect(testProviderConfig).toHaveBeenCalledWith(1));
  });

  it("does not blame the key, nor offer to save it, when Arslan's own server does not answer", async () => {
    testLlm.mockRejectedValue(new Error("Failed to fetch"));
    render(<Page />);
    replaceWith(SECRET);
    const line = await failed();
    expect(line).toHaveAttribute("data-fault", "server");
    expect(line).toHaveTextContent("modelKeys.unreached");
    expect(screen.queryByTestId("provider-config-trial-0-save")).toBeNull();
    expect(updateProviderConfig).not.toHaveBeenCalled();
  });

  it("says a working key was not saved when saving fails, and saves it on the next try", async () => {
    updateProviderConfig.mockRejectedValueOnce(new Error("500"));
    render(<Page />);
    replaceWith(SECRET);
    expect(await failed()).toHaveTextContent("modelKeys.notSaved");
    fireEvent.click(screen.getByTestId("provider-config-trial-0-retry"));
    await waitFor(() => expect(screen.getByText("modelKeys.newWorks")).toBeInTheDocument());
    expect(updateProviderConfig).toHaveBeenCalledTimes(2);
  });

  it("a refused key does not outlive its row", async () => {
    testLlm.mockResolvedValue({ ok: false, error: "no", code: "auth" });
    render(<Page />);
    replaceWith(SECRET);
    await failed();
    fireEvent.click(screen.getByTestId("provider-card-row-0"));
    fireEvent.click(screen.getByTestId("provider-card-row-0"));
    expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("ABCD");
    expect(screen.queryByTestId("provider-config-trial-0")).toBeNull();
  });

  it("a key being checked is still saved when its row is closed meanwhile", async () => {
    let answer!: (v: unknown) => void;
    testLlm.mockReturnValue(new Promise((r) => { answer = r; }));
    render(<Page />);
    replaceWith(SECRET);
    fireEvent.click(screen.getByTestId("provider-card-row-0"));
    await act(async () => { answer({ ok: true, latency_ms: 5 }); });
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { api_key: SECRET }));
    expect(screen.getByTestId("provider-row-key-0")).toHaveTextContent("WXYZ");
  });

  it("asks again when the model was changed while the key was being checked", async () => {
    let answer!: (v: unknown) => void;
    testLlm.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    render(<Page />);
    replaceWith(SECRET);
    const model = screen.getByTestId("provider-config-model-0");
    fireEvent.focus(model);
    fireEvent.change(model, { target: { value: "deepseek-reasoner" } });
    fireEvent.keyDown(model, { key: "Enter" });
    await act(async () => { answer({ ok: false, error: "about the old model" }); });
    await waitFor(() => expect(testLlm).toHaveBeenLastCalledWith(expect.objectContaining({ model: "deepseek-reasoner", api_key: SECRET })));
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { api_key: SECRET }));
  });

  it("Escape and Cancel give up what was typed without a check", () => {
    render(<Page />);
    for (const give of ["key", "button"]) {
      fireEvent.click(screen.getByTestId("provider-config-key-0-replace"));
      const input = screen.getByTestId("provider-config-key-0");
      fireEvent.change(input, { target: { value: "sk-half" } });
      if (give === "key") fireEvent.keyDown(input, { key: "Escape" });
      else fireEvent.click(screen.getByTestId("provider-config-key-0-cancel"));
      expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("ABCD");
    }
    expect(testLlm).not.toHaveBeenCalled();
  });
});

describe("a new address", () => {
  const NEW = "https://other-made-up.example/v1";
  const type = (value: string) => fireEvent.change(screen.getByTestId("provider-config-baseurl-0"), { target: { value } });
  const leave = () => fireEvent.blur(screen.getByTestId("provider-config-baseurl-0"));
  const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });

  it("is saved when its field is left, and gets the saved key only when Check now is pressed", async () => {
    render(<Page />);
    type(NEW);
    leave();
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { base_url: NEW }));
    await settle();
    expect(testProviderConfig).not.toHaveBeenCalled();
    expect(testLlm).not.toHaveBeenCalled();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "untested");
    expect(screen.getByTestId("provider-config-test-0")).toHaveTextContent("modelKeys.checkNow");
    fireEvent.click(screen.getByTestId("provider-config-test-0"));
    await waitFor(() => expect(testProviderConfig).toHaveBeenCalledTimes(1));
  });

  it("does not get the saved key when a model is picked after it either", async () => {
    render(<Page />);
    type(NEW);
    leave();
    const model = screen.getByTestId("provider-config-model-0");
    fireEvent.focus(model);
    fireEvent.change(model, { target: { value: "deepseek-reasoner" } });
    fireEvent.keyDown(model, { key: "Enter" });
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { model: "deepseek-reasoner" }));
    await settle();
    expect(testProviderConfig).not.toHaveBeenCalled();
  });

  it("typed while a new key is being checked, gets that key only by a press", async () => {
    let answer!: (v: unknown) => void;
    testLlm.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    render(<Page />);
    replaceWith(SECRET);
    type("https://other-ma");
    await act(async () => { answer({ ok: true, latency_ms: 5 }); });
    await settle();
    expect(testLlm).toHaveBeenCalledTimes(1);
    expect(updateProviderConfig).not.toHaveBeenCalled();
    expect(await trial()).toHaveAttribute("data-fault", "moved");
    type(NEW);
    leave();
    fireEvent.click(screen.getByTestId("provider-config-trial-0-retry"));
    await waitFor(() => expect(testLlm).toHaveBeenLastCalledWith(expect.objectContaining({ base_url: NEW, api_key: SECRET })));
  });

  it("no request of any kind carries an address that was never saved", async () => {
    let answer!: (v: unknown) => void;
    testLlm.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    render(<Page />);
    replaceWith(SECRET);
    for (const half of ["https://o", "https://oth", "https://other-ma"]) type(half);
    await act(async () => { answer({ ok: false, error: "x" }); });
    await settle();
    expect(testLlm.mock.calls.map(([asked]) => asked.base_url)).toEqual([saved.base_url]);
    expect(testProviderConfig).not.toHaveBeenCalled();
  });

  it("that could not be saved gets no key, and the key is not saved beside the old address", async () => {
    updateProviderConfig.mockRejectedValue(new Error("500"));
    testLlm.mockResolvedValue({ ok: false, error: "No balance.", code: "payment" });
    render(<Page />);
    replaceWith(SECRET);
    await failed();
    type(NEW);
    leave();
    await settle();
    fireEvent.click(screen.getByTestId("provider-config-trial-0-save"));
    await waitFor(async () => expect(await trial()).toHaveAttribute("data-fault", "unsaved"));
    fireEvent.click(screen.getByTestId("provider-config-trial-0-retry"));
    await waitFor(async () => expect(await trial()).toHaveAttribute("data-fault", "server"));
    expect(testLlm).toHaveBeenCalledTimes(1);
    expect(updateProviderConfig.mock.calls.every(([, patch]) => !("api_key" in patch))).toBe(true);

    updateProviderConfig.mockResolvedValue({});           // the server is back: the same press saves the address first
    testLlm.mockResolvedValue({ ok: true, latency_ms: 5 });
    fireEvent.click(screen.getByTestId("provider-config-trial-0-retry"));
    await waitFor(() => expect(updateProviderConfig).toHaveBeenLastCalledWith(1, { api_key: SECRET }));
    expect(updateProviderConfig.mock.calls.at(-2)).toEqual([1, { base_url: NEW }]);
    expect(testLlm).toHaveBeenLastCalledWith(expect.objectContaining({ base_url: NEW }));
  });

  it("changed again while the press waits for its save, gets nothing", async () => {
    let done!: () => void;
    updateProviderConfig.mockReturnValueOnce(new Promise<void>((r) => { done = r; }));
    render(<Page />);
    type("https://first-made-up.example/v1");
    leave();
    fireEvent.click(screen.getByTestId("provider-config-test-0"));
    type(NEW);
    leave();
    await act(async () => { done(); });
    await settle();
    expect(testProviderConfig).not.toHaveBeenCalled();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "untested");
  });

  it("Check now waits until the server has it", async () => {
    let done!: () => void;
    updateProviderConfig.mockReturnValueOnce(new Promise<void>((r) => { done = r; }));
    render(<Page />);
    type(NEW);
    leave();
    fireEvent.click(screen.getByTestId("provider-config-test-0"));
    await settle();
    expect(testProviderConfig).not.toHaveBeenCalled();
    await act(async () => { done(); });
    await waitFor(() => expect(testProviderConfig).toHaveBeenCalledTimes(1));
  });

  it("drops an answer about the old one that comes late", async () => {
    let answer!: (v: unknown) => void;
    testProviderConfig.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    render(<Page />);
    fireEvent.click(screen.getByTestId("provider-config-test-0"));
    type(NEW);
    leave();
    await act(async () => { answer({ ok: true, latency_ms: 5 }); });
    await settle();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "untested");
  });
});

describe("a model without a key", () => {
  it("says none is needed when it answers without one, and still takes one", () => {
    render(<Page config={{ ...saved, api_key: "", key_status: "unset" }} />);
    expect(screen.getByText("modelKeys.noKeyNeeded")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-config-key-0")).toBeNull();
    fireEvent.click(screen.getByTestId("provider-config-add-key-0"));
    expect(screen.getByTestId("provider-config-key-0")).toHaveFocus();
  });

  it("shows the empty field when it has never answered", () => {
    render(<Page config={{ ...saved, api_key: "", key_status: "unset", last_health: null }} />);
    expect(screen.getByTestId("provider-config-key-0")).toBeInTheDocument();
  });
});

describe("adding a model", () => {
  const open = () => {
    render(<Page />);
    fireEvent.click(screen.getByTestId("provider-add-model"));
    fireEvent.click(screen.getByLabelText("Provider"));
    fireEvent.pointerDown(screen.getAllByRole("option")[0]);
  };

  it("checks the pasted key before anything is added", async () => {
    open();
    paste(screen.getByTestId("provider-draft-key"), SECRET);
    await waitFor(() => expect(screen.getByTestId("provider-draft-trial")).toHaveAttribute("data-state", "ok"));
    expect(testLlm).toHaveBeenCalledWith({ provider: "deepseek", model: "deepseek-chat", base_url: undefined, api_key: SECRET });
    expect(addProviderConfig).not.toHaveBeenCalled();
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("names the button for what it does when the key did not pass", async () => {
    testLlm.mockResolvedValue({ ok: false, error: "The key was refused.", code: "auth" });
    open();
    paste(screen.getByTestId("provider-draft-key"), SECRET);
    await waitFor(() => expect(screen.getByTestId("provider-draft-confirm")).toHaveTextContent("modelKeys.addAnyway"));
    expect(screen.getByTestId("provider-draft-trial")).toHaveTextContent("The key was refused.");
  });
});

describe("faultOf", () => {
  it("blames the key only for the two codes that mean it", () => {
    expect(["auth", "key_unusable"].map(faultOf)).toEqual(["key", "key"]);
    expect(faultOf("transport")).toBe("unreached");
    for (const code of ["payment", "spend_limit", "rate", "region", "key_limit", "a-later-one", null, undefined]) expect(faultOf(code)).toBe("other");
  });
});
