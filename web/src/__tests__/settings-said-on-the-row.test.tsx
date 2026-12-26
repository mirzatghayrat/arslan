/**
 * The real page in the real language: what a setting risks or costs stands on its row, without "Details"; a part that
 * cannot be drawn leaves the ones beside it alone; the search opens the lists it looks through.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";

const HANDS = { available: true, enabled: true, cursor: true, never: [], built_in: { never: [], look_only: [], click_only: [] }, screenshots: true,
  borrow: true, away: false, always: [], no_screenshots: [], running: true, accessibility: true, screen_recording: true };
let hands: Record<string, unknown>;
const request = vi.fn(async (path: string) => (path === "/hands" ? hands
  : path === "/settings" ? { sandbox_allowed_sites: JSON.stringify(["docs.example.com"]) }
    : path === "/settings/sandbox/trusted-devices" ? { devices: [] } : []));
vi.mock("../api/client", () => ({
  ApiError: class extends Error {}, API_BASE: "",
  api: { updateSettings: vi.fn(), getAccessToken: vi.fn().mockResolvedValue({ token_required: true, token: "made-up" }),
    phoneStatus: vi.fn().mockResolvedValue({ connected: false, devices: [], pending: [] }),
    listOcrLanguages: vi.fn().mockResolvedValue({ available: ["en-US"], max_selectable: 3, platform_supported: true }) },
  request: (path: string) => request(path), listProviderConfigs: vi.fn().mockResolvedValue([]),
}));

import i18n from "../i18n";
import SettingsScreen from "../components/SettingsScreen";

beforeEach(() => { hands = HANDS; });
afterEach(cleanup);

const open = async () => {
  await i18n.changeLanguage("en");
  render(<SettingsScreen settings={{ language: "en", orchestratorShellEnabled: true, terminalSandboxEnabled: true, defaultPermissionMode: "ask_risky" } as never}
    setSettings={vi.fn()} llmProviders={[]} searchProviders={["duckduckgo"]} backendStatus="online" />);
  await act(async () => {});
};
const search = (text: string) => fireEvent.change(screen.getByTestId("settings-search"), { target: { value: text } });

describe("what is said on the row", () => {
  it.each([
    ["Anyone who has this token can reach your Arslan", "settings-connections-more"],
    ["Health, money, where you live; also sent to the cloud model you chose", null],
    ["The model's own search comes first and costs money each time; this one when it has none", null],
    ["Commands that are online may use macOS's certificate checks; never the keychain", "settings-abilities-more"],
    ["A device added here can be reached on every port", "settings-abilities-more"],
    ["Arslan sees every device on your network and its open ports; it only looks", "settings-abilities-more"],
  ])("%s", async (line, fold) => {
    await open();
    if (fold) fireEvent.click(screen.getByTestId(fold));
    expect(screen.getByText(line)).toBeVisible();
  });

  it("Mac apps: what macOS has not allowed, and how many switches were changed, before anything is unfolded", async () => {
    hands = { ...HANDS, accessibility: false, screen_recording: false, away: true, cursor: false };
    await open();
    expect(screen.getByText("Can't use apps yet: macOS has not allowed Accessibility")).toBeVisible();
    expect(screen.getByTestId("hands-more")).toHaveTextContent("Which apps, and what it may do (2 changed)");
    cleanup();
    hands = { ...HANDS, screen_recording: false };
    await open();
    expect(screen.getByText("Reads text only: macOS has not allowed Screen Recording")).toBeVisible();
    cleanup();
    hands = { ...HANDS, enabled: false, accessibility: false };
    await open();
    expect(screen.queryByText(/macOS has not allowed/)).toBeNull();
    expect(screen.getByTestId("hands-more")).toHaveTextContent(/^Which apps, and what it may do$/);
  });
});

describe("a part that cannot be drawn", () => {
  it("leaves the rows beside it alone, and can be tried again", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    hands = { ...HANDS, always: null };
    await open();
    const permissions = within(screen.getByTestId("settings-abilities"));
    expect(permissions.getByRole("alert")).toHaveTextContent("This part could not be shown.");
    expect(permissions.getByText("New chats start in")).toBeVisible();
    expect(screen.getByTestId("settings-terminal-sandbox-toggle")).toBeVisible();
    hands = HANDS;
    fireEvent.click(permissions.getByRole("button", { name: "Try again" }));
    await act(async () => {});
    expect(screen.getByTestId("hands-enabled-toggle")).toBeVisible();
    expect(permissions.queryByRole("alert")).toBeNull();
    logged.mockRestore();
  });
});

describe("the search", () => {
  it("opens the lists it looks through", async () => {
    await open();
    expect(screen.getByText("docs.example.com")).not.toBeVisible();
    search("docs.example");
    expect(screen.getByText("docs.example.com")).toBeVisible();
    search("en-us");
    expect(screen.getByRole("button", { name: "en-US" })).toBeVisible();
  });

  it("finds adding a model and the version", async () => {
    await open();
    search("add model");
    expect(screen.getByTestId("provider-add-model").closest("[data-miss]")).toBeNull();
    search("version");
    expect(screen.getByTestId("settings-about").closest("[data-miss]")).toBeNull();
    search("keychain");
    expect(screen.getByTestId("settings-about").closest("[data-miss]")).not.toBeNull();
  });
});
