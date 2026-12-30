import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({ getVoiceOptions: vi.fn() }));
vi.mock("../api/client", () => ({ api: apiMock }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, v?: { label: string }) => k + (v ? `:${v.label}` : "") }) }));

import { toBackendSettingsPatch, toUiSettings } from "../api/adapters";
import CallVoice from "../components/settings/CallVoice";

const KEYS = { keys: [{ id: 3, label: "Mine" }, { id: 5, label: "Other" }], voices: ["Kore", "Puck"], chosen: null as number | null };

async function show(configId: string, offered: unknown = KEYS) {
  apiMock.getVoiceOptions.mockResolvedValue(offered);
  const onChange = vi.fn();
  render(<CallVoice configId={configId} voice="" onChange={onChange} />);
  await waitFor(() => expect(apiMock.getVoiceOptions).toHaveBeenCalled());
  return onChange;
}

describe("the voice of a call", () => {
  afterEach(() => { cleanup(); vi.clearAllMocks(); });

  it("is the default until he picks a key, and says before that what Google would get", async () => {
    const onChange = await show("");
    await screen.findByText("settings.callVoiceGoogle:Mine");
    expect((screen.getByTestId("call-voice") as HTMLSelectElement).value).toBe("");
    expect(screen.getByText("settings.callVoiceDesc")).toBeTruthy();
    expect(screen.getByText("settings.callVoiceWhen")).toBeTruthy();
    expect(screen.getByText("settings.callVoiceTerms")).toBeTruthy();
    expect(screen.queryByTestId("call-voice-name")).toBeNull();
    fireEvent.change(screen.getByTestId("call-voice"), { target: { value: "5" } });
    expect(onChange).toHaveBeenCalledWith({ voiceGoogleConfigId: "5" });
  });

  it("names the key in use and offers Google's voices", async () => {
    const onChange = await show("3", { ...KEYS, chosen: 3 });
    const name = await screen.findByTestId("call-voice-name") as HTMLSelectElement;
    expect((screen.getByTestId("call-voice") as HTMLSelectElement).selectedOptions[0].textContent).toBe("settings.callVoiceGoogle:Mine");
    expect(name.value).toBe("Kore");
    fireEvent.change(name, { target: { value: "Puck" } });
    expect(onChange).toHaveBeenCalledWith({ voiceGoogleVoice: "Puck" });
    fireEvent.change(screen.getByTestId("call-voice"), { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith({ voiceGoogleConfigId: "" });
  });

  it.each([["limit", "settings.callVoiceLimit"], ["failed", "settings.callVoiceFailed"]])("says why the last call changed its voice, while Google's is picked: %s", async (changed, text) => {
    await show("3", { ...KEYS, chosen: 3, changed });
    expect(await screen.findByTestId("call-voice-changed")).toHaveTextContent(text);
    cleanup();
    await show("", { ...KEYS, changed });
    await screen.findByText("settings.callVoiceGoogle:Mine");
    expect(screen.queryByTestId("call-voice-changed")).toBeNull();
  });

  it("says nothing of it when the last call kept its voice", async () => {
    await show("3", { ...KEYS, chosen: 3, changed: null });
    await screen.findByTestId("call-voice-name");
    expect(screen.queryByTestId("call-voice-changed")).toBeNull();
  });

  it("has nothing to pick without a key, and says behind Details what one is for", async () => {
    await show("9", { keys: [], voices: ["Kore"], chosen: null });
    expect(await screen.findByTestId("call-voice-default")).toHaveTextContent("settings.callVoiceDefault");
    expect(screen.queryByTestId("call-voice")).toBeNull();
    expect(screen.getByText("settings.callVoiceNoKey")).not.toBeVisible();
    fireEvent.click(screen.getByText("settingsPage.explain"));
    expect(screen.getByText("settings.callVoiceNoKey")).toBeVisible();
    expect(screen.getByText("settings.callVoiceDesc")).toBeVisible();
  });

  it("shows the choice that holds, not the number of a key that is gone and that a new one got", async () => {
    await show("3", { ...KEYS, chosen: null });
    await screen.findByText("settings.callVoiceGoogle:Mine");
    expect((screen.getByTestId("call-voice") as HTMLSelectElement).value).toBe("");
    expect(screen.queryByTestId("call-voice-name")).toBeNull();
    fireEvent.change(screen.getByTestId("call-voice"), { target: { value: "3" } });
    expect((screen.getByTestId("call-voice") as HTMLSelectElement).value).toBe("3");
  });

  it("asks again when a key is deleted while Settings is open, and shows the default then", async () => {
    apiMock.getVoiceOptions.mockResolvedValue({ ...KEYS, chosen: null });
    const at = (configs: string, configId: string) => <CallVoice configs={configs} configId={configId} voice="" onChange={vi.fn()} />;
    const { rerender } = render(at("3,5", ""));
    await screen.findByText("settings.callVoiceGoogle:Mine");
    const select = screen.getByTestId("call-voice") as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "3" } });
    rerender(at("3,5", "3"));
    expect(select.value).toBe("3");
    apiMock.getVoiceOptions.mockResolvedValue({ ...KEYS, keys: [KEYS.keys[1]], chosen: null });
    rerender(at("5", "3"));
    await waitFor(() => expect(select.value).toBe(""));
  });

  it("goes back to what holds when a save fails", async () => {
    apiMock.getVoiceOptions.mockResolvedValue({ ...KEYS, chosen: 3 });
    const at = (configId: string) => <CallVoice configId={configId} voice="" onChange={vi.fn()} />;
    const { rerender } = render(at("3"));
    await screen.findByTestId("call-voice-name");
    const select = screen.getByTestId("call-voice") as HTMLSelectElement;
    const pick = (value: string) => fireEvent.change(select, { target: { value } });
    pick("5");
    rerender(at("5"));
    expect(select.value).toBe("5");
    rerender(at("3"));
    expect(select.value).toBe("3");
    pick("5");
    rerender(at("5"));                                          // saved
    pick("");
    rerender(at(""));
    rerender(at("5"));                                          // and this one was not
    expect(select.value).toBe("5");
  });

  it.each([
    ["doesn't answer", () => Promise.reject(new Error("x"))],
    ["answers something else", () => Promise.resolve({})],
  ])("says that it isn't known when the server %s, and leaves the way back to the default", async (_case, answer) => {
    apiMock.getVoiceOptions.mockImplementation(answer);
    const onChange = vi.fn();
    render(<CallVoice configId="3" voice="" onChange={onChange} />);
    await screen.findByText("settings.callVoiceUnknown");
    const select = screen.getByTestId("call-voice") as HTMLSelectElement;
    expect(select.selectedOptions[0].textContent).toBe("settings.callVoiceUnknown");
    expect(screen.queryByText("settings.callVoiceNoKey")).toBeNull();
    fireEvent.change(select, { target: { value: "" } });
    expect(onChange).toHaveBeenCalledWith({ voiceGoogleConfigId: "" });
  });

  it("is stored as the key's id, empty for the default", () => {
    expect(toUiSettings({} as never).voiceGoogleConfigId).toBe("");
    expect(toBackendSettingsPatch({ voiceGoogleConfigId: "", voiceGoogleVoice: "Puck" }))
      .toEqual({ voice_google_config_id: "", voice_google_voice: "Puck" });
  });
});
