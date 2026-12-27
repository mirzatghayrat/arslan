/**
 * One rule for web search, no "How to use it" setting: the model's own search first, then the chosen service.
 * What is ON SCREEN for every kind of choice, and that the removed setting is gone from the screen, the
 * adapters and the call site.
 */
import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import en from "../locales/en.json";
import { uiMessages } from "../locales/ui";
import { settingsPageMessages } from "../locales/settingsPage";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => {
      const hit = key.split(".").reduce<unknown>(
        (node, part) =>
          node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined,
        { ...en, ui: uiMessages.en, settingsPage: settingsPageMessages.en } as unknown,
      );
      if (typeof hit !== "string" || !hit.trim()) throw new Error(`missing locale string: ${key}`);
      return hit;
    },
  }),
}));

vi.mock("../api/client", () => ({
  ApiError: class ApiError extends Error {},
  testSearchInstance: vi.fn(),
}));

import SearchToolsSection from "../components/settings/SearchToolsSection";

const base = {
  searchProvider: "tavily",
  searchProviders: ["duckduckgo", "tavily", "searxng"],
  onSearchProviderChange: () => {},
  searchKey: "",
  onSearchKeyChange: () => {},
  githubToken: "",
  onGithubTokenChange: () => {},
};

describe("the search note", () => {
  it("says the rule and both costs, whatever service is chosen", () => {
    for (const provider of ["", "duckduckgo", "tavily", "searxng"]) {
      const { unmount } = render(<SearchToolsSection {...base} searchProvider={provider} />);
      const note = screen.getByTestId("search-native-note").textContent ?? "";
      expect(note).toContain(uiMessages.en.searchRuleNote);
      expect(note).toContain(uiMessages.en.searchCostNote);
      unmount();
    }
  });

  it("has no 'How to use it' control", () => {
    render(<SearchToolsSection {...base} searchProvider="tavily" />);
    expect(document.getElementById("settings-search-provider-role")).toBeNull();
    expect(screen.queryByText("How to use it")).toBeNull();
    expect(screen.queryByText("Use only this service")).toBeNull();
  });

  it("is written in all six languages, with the same two keys", () => {
    for (const lang of ["en", "zh", "ja", "es", "de", "fr"] as const) {
      expect(uiMessages[lang].searchRuleNote, lang).toBeTruthy();
      expect(uiMessages[lang].searchCostNote, lang).toBeTruthy();
      expect(uiMessages[lang].searchRuleNote, lang).toMatch(/Anthropic.*DeepSeek/);      // where the query goes
      expect((uiMessages[lang] as Record<string, string>).searchRoleLabel, lang).toBeUndefined();
    }
    expect(uiMessages.zh.searchRuleNote).not.toBe(uiMessages.en.searchRuleNote);
    expect(uiMessages.de.searchCostNote).not.toBe(uiMessages.en.searchCostNote);
  });
});

describe("the removed role setting", () => {
  it("is not carried by the adapters, either way", async () => {
    const { toUiSettings, toBackendSettings } = await import("../api/adapters");
    expect("searchProviderRole" in (toUiSettings({ search_provider_role: "backup" } as never) as object)).toBe(false);
    expect("search_provider_role" in (toBackendSettings({ searchProviderRole: "only" } as never) as object)).toBe(false);
  });

  it("is not wired at the SettingsScreen call site", async () => {
    const text = (await import("../components/SettingsScreen?raw")).default as string;
    const call = text.slice(text.indexOf("<SearchToolsSection"));
    const block = call.slice(0, call.indexOf("/>"));
    expect(block).not.toMatch(/Role/);
  });
});

describe("the activity line for a blocked search", () => {
  it("says blocked for every search_blocked error, and not for other failures", async () => {
    const { humanizeStep } = await import("../lib/toolHumanize");
    const t = (key: string) => (key === "ui.searchBlocked" ? uiMessages.en.searchBlocked : key);
    const line = (resultSummary: string) =>
      humanizeStep({ tool: "web_search", argsSummary: "", resultSummary, status: "error" } as never, t as never);
    expect(line("search blocked: tavily refused the query (http 429). This is not 'no results'"))
      .toBe(uiMessages.en.searchBlocked);
    expect(line("search blocked: web search is unavailable right now — duckduckgo: blocked (challenge)"))
      .toBe(uiMessages.en.searchBlocked);
    expect(line("web search is unavailable right now — anthropic: http 500; duckduckgo: blocked (challenge)"))
      .not.toBe(uiMessages.en.searchBlocked);
    expect(line("search failed: key-rejected — the search key was rejected: re-enter it in Settings"))
      .toBe("activity.search_fail_key");
  });
});
