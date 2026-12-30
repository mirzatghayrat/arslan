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
const tryProviderAddress = vi.fn();
const updateProviderConfig = vi.fn();
const addProviderConfig = vi.fn();
vi.mock("../api/client", () => ({
  testLlm: (...a: unknown[]) => testLlm(...a),
  testProviderConfig: (...a: unknown[]) => testProviderConfig(...a),
  tryProviderAddress: (...a: unknown[]) => tryProviderAddress(...a),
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
  tryProviderAddress.mockReset().mockResolvedValue({ ok: true, latency_ms: 1800 });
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
  const field = () => screen.getByTestId("provider-config-baseurl-0") as HTMLInputElement;
  const type = (value: string) => { fireEvent.change(field(), { target: { value } }); };
  const leave = () => { fireEvent.blur(field()); };
  const press = (what: "check" | "save" | "back") => { fireEvent.click(screen.getByTestId(`provider-config-baseurl-0-trial-${what}`)); };
  const line = () => screen.getByTestId("provider-config-baseurl-0-trial");
  const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  const pickModel = () => {
    const model = screen.getByTestId("provider-config-model-0");
    fireEvent.focus(model);
    fireEvent.change(model, { target: { value: "deepseek-reasoner" } });
    fireEvent.keyDown(model, { key: "Enter" });
  };
  const later = (mock: typeof testLlm) => {
    let answer!: (v: unknown) => void;
    mock.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    return (v: unknown) => act(async () => { answer(v); });
  };

  it("is sent and saved nowhere when it is typed and left; the old one stays in use", async () => {
    render(<Page />);
    for (const half of ["https://o", "https://oth", NEW]) type(half);
    leave();
    await settle();
    for (const ask of [testLlm, tryProviderAddress]) expect(ask).not.toHaveBeenCalled();
    expect(testProviderConfig).not.toHaveBeenCalled();
    expect(updateProviderConfig).not.toHaveBeenCalled();
    expect(line()).toHaveTextContent("modelKeys.addressChanged");
    expect(line()).toHaveTextContent("modelKeys.stillUsing");
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "ok");
  });

  it("is checked with the saved key by a press, and saved when it works", async () => {
    render(<Page />);
    type(` ${NEW} `);
    press("check");
    expect(line()).toHaveAttribute("data-state", "checking");
    expect(updateProviderConfig).not.toHaveBeenCalled();
    await waitFor(() => expect(line()).toHaveTextContent("modelKeys.addressWorks"));
    expect(tryProviderAddress.mock.calls).toEqual([[1, { base_url: NEW, model: "deepseek-chat" }]]);
    expect(testLlm).not.toHaveBeenCalled();
    expect(updateProviderConfig.mock.calls).toEqual([[1, { base_url: NEW }]]);
    expect(testProviderConfig).toHaveBeenCalledTimes(1);                      // stores the verdict
    expect(field().value).toBe(NEW);
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "ok");
  });

  it("that did not pass is not saved, and the old one stays in use", async () => {
    tryProviderAddress.mockResolvedValue({ ok: false, error: "No such host.", code: "transport" });
    render(<Page />);
    type(NEW);
    press("check");
    await waitFor(() => expect(line()).toHaveAttribute("data-fault", "unreached"));
    expect(line()).toHaveTextContent("modelKeys.stillUsing");
    expect(updateProviderConfig).not.toHaveBeenCalled();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "ok");
    press("back");
    expect(field().value).toBe(saved.base_url);
    expect(screen.queryByTestId("provider-config-baseurl-0-trial")).toBeNull();
  });

  it("says that it does not accept the key, in red, only when the server says so", async () => {
    tryProviderAddress.mockResolvedValue({ ok: false, error: "no", code: "auth" });
    render(<Page />);
    type(NEW);
    press("check");
    await waitFor(() => expect(line().querySelector("b.text-danger")).toHaveTextContent("modelKeys.addressRefused"));
    expect(document.querySelector(".key-field")).toHaveAttribute("data-look", "rest");
  });

  it("is not blamed when the saved key could not be sent at all", async () => {
    tryProviderAddress.mockResolvedValue({ ok: false, error: "The saved key can't be read.", code: "key_unusable" });
    render(<Page />);
    type(NEW);
    press("check");
    await waitFor(() => expect(line().querySelector("b")).toHaveTextContent("modelKeys.refused"));
    expect(line()).toHaveTextContent("The saved key can't be read.");
  });

  it("of a provider this version doesn't know can't be emptied by a press", () => {
    render(<Page config={{ ...saved, provider: "unheard-of" }} />);
    type("");
    for (const what of ["check", "save"]) expect(screen.queryByTestId(`provider-config-baseurl-0-trial-${what}`)).toBeNull();
  });

  it("is saved without a check by its own press, and then says so", async () => {
    render(<Page />);
    type(NEW);
    press("save");
    await waitFor(() => expect(line()).toHaveTextContent("modelKeys.addressUnchecked"));
    await settle();
    expect(updateProviderConfig.mock.calls).toEqual([[1, { base_url: NEW }]]);
    for (const ask of [testLlm, tryProviderAddress]) expect(ask).not.toHaveBeenCalled();
    expect(testProviderConfig).not.toHaveBeenCalled();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "untested");
  });

  it("offers no save when Arslan's own server does not answer, or could not save", async () => {
    tryProviderAddress.mockRejectedValueOnce(new Error("Failed to fetch"));
    updateProviderConfig.mockRejectedValueOnce(new Error("500"));
    render(<Page />);
    type(NEW);
    for (const fault of ["server", "unsaved"]) {
      press("check");
      await waitFor(() => expect(line()).toHaveAttribute("data-fault", fault));
      expect(screen.queryByTestId("provider-config-baseurl-0-trial-save")).toBeNull();
      expect(line()).toHaveTextContent("modelKeys.stillUsing");
    }
    press("check");
    await waitFor(() => expect(line()).toHaveAttribute("data-state", "saved"));
  });

  it("typed on during its check: the answer is dropped and saves nothing", async () => {
    const answer = later(tryProviderAddress);
    render(<Page />);
    type("https://first-made-up.example/v1");
    press("check");
    type(NEW);
    await answer({ ok: true, latency_ms: 5 });
    await settle();
    expect(tryProviderAddress).toHaveBeenCalledTimes(1);
    expect(updateProviderConfig).not.toHaveBeenCalled();
    expect(line()).toHaveAttribute("data-state", "changed");
  });

  it("typed on while it is being saved: the one pressed for is in use, the newer one waits", async () => {
    const saveDone = later(updateProviderConfig);
    render(<Page />);
    type("https://first-made-up.example/v1");
    press("save");
    type(NEW);
    await saveDone({});
    expect(field().value).toBe(NEW);
    expect(line()).toHaveAttribute("data-state", "changed");
    press("back");
    expect(field().value).toBe("https://first-made-up.example/v1");
  });

  it("does not get the key when a model is picked; that check goes to the address in use", async () => {
    render(<Page />);
    type(NEW);
    pickModel();
    await waitFor(() => expect(testProviderConfig).toHaveBeenCalledTimes(1));
    expect(updateProviderConfig.mock.calls).toEqual([[1, { model: "deepseek-reasoner" }]]);
    for (const ask of [testLlm, tryProviderAddress]) expect(ask).not.toHaveBeenCalled();
  });

  it("is asked again when the model was changed during its check", async () => {
    const answer = later(tryProviderAddress);
    render(<Page />);
    type(NEW);
    press("check");
    pickModel();
    await answer({ ok: false, error: "about the old model" });
    await waitFor(() => expect(tryProviderAddress).toHaveBeenLastCalledWith(1, expect.objectContaining({ model: "deepseek-reasoner", base_url: NEW })));
    await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { base_url: NEW }));
  });

  it("drops an answer about the old one that comes late", async () => {
    const answer = later(testProviderConfig);
    render(<Page />);
    fireEvent.click(screen.getByTestId("provider-config-test-0"));
    type(NEW);
    press("save");
    await waitFor(() => expect(line()).toHaveAttribute("data-state", "saved"));
    await answer({ ok: true, latency_ms: 5 });
    await settle();
    expect(screen.getByTestId("provider-status-0")).toHaveAttribute("data-status", "untested");
  });

  it("typed back to the one in use is no change", () => {
    render(<Page />);
    type(NEW);
    type(saved.base_url);
    expect(screen.queryByTestId("provider-config-baseurl-0-trial")).toBeNull();
  });

  it("is still there, and still not in use, when the row was closed and opened again", () => {
    render(<Page />);
    type(NEW);
    fireEvent.click(screen.getByTestId("provider-card-row-0"));
    fireEvent.click(screen.getByTestId("provider-card-row-0"));
    expect(line()).toHaveAttribute("data-state", "changed");
    expect(screen.getByTestId("provider-config-advanced-0")).toHaveAttribute("open");
  });

  describe("and a new key together", () => {
    it("a pasted key is sent nowhere until the press, then both are checked and saved by one request", async () => {
      render(<Page />);
      type(NEW);
      replaceWith(SECRET);
      await settle();
      expect(testLlm).not.toHaveBeenCalled();
      expect(await trial()).toHaveAttribute("data-state", "waiting");
      expect(screen.getByTestId("provider-config-advanced-0")).toHaveAttribute("open");
      expect(document.body.innerHTML).not.toContain(SECRET);

      press("check");
      expect(await trial()).toHaveAttribute("data-state", "checking");
      await waitFor(() => expect(line()).toHaveTextContent("modelKeys.bothWork"));
      expect(testLlm.mock.calls).toEqual([[{ provider: "deepseek", model: "deepseek-chat", base_url: NEW, api_key: SECRET }]]);
      expect(updateProviderConfig.mock.calls).toEqual([[1, { base_url: NEW, api_key: SECRET }]]);
      expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("WXYZ");
      expect(screen.queryByTestId("provider-config-trial-0")).toBeNull();
    });

    it("neither is saved when they do not pass, and the way back drops both", async () => {
      testLlm.mockResolvedValue({ ok: false, error: "no", code: "auth" });
      render(<Page />);
      type(NEW);
      replaceWith(SECRET);
      press("check");
      await waitFor(() => expect(line()).toHaveAttribute("data-state", "failed"));
      expect(await trial()).toHaveAttribute("data-state", "waiting");
      expect(updateProviderConfig).not.toHaveBeenCalled();
      press("back");
      expect(field().value).toBe(saved.base_url);
      expect(screen.getByTestId("provider-config-key-0-masked")).toHaveTextContent("ABCD");
      expect(screen.queryByTestId("provider-config-trial-0")).toBeNull();
    });

    it("changed while a key is being checked at the old one: that answer saves nothing, and the key waits", async () => {
      const answer = later(testLlm);
      render(<Page />);
      replaceWith(SECRET);
      type(NEW);
      await answer({ ok: true, latency_ms: 5 });
      await settle();
      expect(testLlm).toHaveBeenCalledTimes(1);
      expect(updateProviderConfig).not.toHaveBeenCalled();
      expect(await trial()).toHaveAttribute("data-state", "waiting");
    });

    it("typed back to the old one, the key still waits for a press", async () => {
      render(<Page />);
      type(NEW);
      replaceWith(SECRET);
      type(saved.base_url);
      await settle();
      expect(testLlm).not.toHaveBeenCalled();
      fireEvent.click(screen.getByTestId("provider-config-trial-0-retry"));
      await waitFor(() => expect(updateProviderConfig).toHaveBeenCalledWith(1, { api_key: SECRET }));
      expect(testLlm).toHaveBeenCalledWith(expect.objectContaining({ base_url: saved.base_url, api_key: SECRET }));
    });
  });

  it("the first one of a custom entry has no way back, and the key field stays closed until it is saved", async () => {
    render(<Page config={{ ...saved, provider: "custom", base_url: "", api_key: "", key_status: "unset", last_health: null }} />);
    expect(screen.getByTestId("provider-config-key-0")).toBeDisabled();
    type(NEW);
    expect(screen.queryByTestId("provider-config-baseurl-0-trial-back")).toBeNull();
    expect(screen.getByTestId("provider-config-key-0")).toBeDisabled();
    press("save");
    await waitFor(() => expect(screen.getByTestId("provider-config-key-0")).toBeEnabled());
  });

  it("a custom entry's address can't be emptied by a press", () => {
    render(<Page config={{ ...saved, provider: "custom" }} />);
    type(" ");
    for (const what of ["check", "save"]) expect(screen.queryByTestId(`provider-config-baseurl-0-trial-${what}`)).toBeNull();
    press("back");
    expect(field().value).toBe(saved.base_url);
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

  it("sends the key to an address changed after it only by a press", async () => {
    open();
    const address = screen.getByTestId("provider-draft-baseurl");
    paste(screen.getByTestId("provider-draft-key"), SECRET);
    await waitFor(() => expect(screen.getByTestId("provider-draft-trial")).toHaveAttribute("data-state", "ok"));
    fireEvent.change(address, { target: { value: "https://other-made-up.example/v1" } });
    fireEvent.blur(address);
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(testLlm).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("provider-draft-trial")).toBeNull();          // that answer was about the other address
    fireEvent.click(screen.getByTestId("provider-draft-address-check"));
    await waitFor(() => expect(testLlm).toHaveBeenLastCalledWith(expect.objectContaining({ base_url: "https://other-made-up.example/v1" })));
  });

  it("an address that came before the key needs no press", async () => {
    open();
    const address = screen.getByTestId("provider-draft-baseurl");
    fireEvent.change(address, { target: { value: "https://other-made-up.example/v1" } });
    fireEvent.blur(address);
    expect(screen.queryByTestId("provider-draft-address-line")).toBeNull();
    paste(screen.getByTestId("provider-draft-key"), SECRET);
    await waitFor(() => expect(testLlm).toHaveBeenCalledWith(expect.objectContaining({ base_url: "https://other-made-up.example/v1" })));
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
