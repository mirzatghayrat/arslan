/** The search finds a setting by the name it had before 0.1.69 too (components/settings/oldNames.ts). */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

const request = vi.fn(async (path: string) => (path === "/hands"
  ? { available: true, enabled: true, cursor: true, never: [], built_in: { never: [], look_only: [], click_only: [] }, screenshots: true, borrow: false,
      away: false, always: [], no_screenshots: [], running: true, accessibility: true, screen_recording: true }
  : []));
vi.mock("../api/client", () => ({
  ApiError: class extends Error {}, API_BASE: "",
  api: { updateSettings: vi.fn(), getAccessToken: vi.fn().mockResolvedValue({ token_required: false, token: null }),
    phoneStatus: vi.fn().mockResolvedValue({ connected: false, devices: [], pending: [] }) },
  request: (path: string) => request(path), listProviderConfigs: vi.fn().mockResolvedValue([]),
}));

import i18n from "../i18n";
import SettingsScreen from "../components/SettingsScreen";
import { OLD_NAMES } from "../components/settings/oldNames";

afterEach(cleanup);

const open = async (language: string) => {
  await i18n.changeLanguage(language);
  render(<SettingsScreen settings={{ language, orchestratorShellEnabled: true, terminalSandboxEnabled: true, defaultPermissionMode: "ask_risky" } as never}
    setSettings={vi.fn()} llmProviders={[]} searchProviders={["duckduckgo"]} backendStatus="online" />);
  await act(async () => {});
};
/** The rows left on the page, by name. */
const found = (text: string) => {
  fireEvent.change(screen.getByTestId("settings-search"), { target: { value: text } });
  return Array.from(document.querySelectorAll("[data-setting]:not([data-miss])")).filter((row) => !row.closest("[hidden]"))
    .map((row) => row.querySelector("h4")?.textContent);
};

describe("a setting's name of before", () => {
  it("is written down in every language, for a name that is still in use", () => {
    for (const language of ["en", "zh", "ja", "es", "de", "fr"]) {
      const t = i18n.getFixedT(language);
      for (const [name, was] of Object.entries(OLD_NAMES)) {
        for (const key of [name, `settingsPage.was_${was}`]) expect(t(key), `${language} ${key}`).not.toBe(key);
      }
    }
  });

  it.each([
    ["Sandbox", "Keep commands in the sandbox"], ["Sites", "Sites commands may always reach"], ["Arslan Hands", "Use Mac apps"],
    ["Terminal", "Run commands"], ["Trusted local devices", "Home devices commands may reach"], ["Mode for new conversations", "New chats start in"],
    ["Search provider", "Search the web"], ["Voice input language", "Language you speak"], ["Work budget", "How far one job may go"],
    ["Goal mode", "Keep going until it is met"], ["Display name", "Your name"], ["Workspace directory", "Save its work in"],
  ])("%s brings up “%s”", async (was, now) => {
    await open("en");
    expect(found(was)).toContain(now);
  });

  it("a section's old name brings up the whole section, in Chinese as well", async () => {
    await open("zh");
    expect(found("Arslan 能做什么")).toEqual(expect.arrayContaining(["运行命令", "命令关在沙盒里", "记住的回答"]));
    expect(found("终端")).toContain("运行命令");
    expect(found("没有这个名字")).toEqual([]);
  });
});
