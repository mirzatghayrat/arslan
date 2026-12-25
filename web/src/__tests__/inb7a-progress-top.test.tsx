/**
 * INB7-a (v0.1.64): Activity is now Progress (「进展」), in every place that names it, and what waits on you is a known number only once
 * the server has said it. Real English (and two other languages), so a raw key fails.
 */
import { act, cleanup, fireEvent, render, renderHook, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n, { SUPPORTED_LANGUAGES } from "../i18n";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../api/client", () => ({ api: {}, request }));

import Sidebar from "../components/Sidebar";
import { useWaiting } from "../hooks/useWaiting";
import { SECTIONS } from "../lib/sections";

const sidebarProps = (over: Partial<React.ComponentProps<typeof Sidebar>> = {}): React.ComponentProps<typeof Sidebar> => ({
  threads: [], activeThreadId: "", onSelectThread: vi.fn(), onAddThread: vi.fn(), activeSection: "arslan", onChangeSection: vi.fn(),
  onArchiveThread: vi.fn(), onUnarchiveThread: vi.fn(), onDeleteThread: vi.fn(), backendStatus: "online", ...over,
});
const NAMES: Record<string, string> = { en: "Progress", zh: "进度", ja: "進捗", de: "Fortschritt", es: "Progreso", fr: "Avancement" };
const OLD_NAMES: Record<string, string[]> = { en: ["Activity"], zh: ["活动", "动态"], ja: ["アクティビティ"], de: ["Aktivität"],
  es: ["Actividad"], fr: ["Activité"] };

beforeEach(async () => {
  await i18n.changeLanguage("en");
  request.mockResolvedValue({ items: [], entries: [] });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the page is called Progress", () => {
  it("is the section 'progress' in the sidebar, named in six languages", () => {
    expect(SECTIONS as readonly string[]).toContain("progress");
    expect(SECTIONS as readonly string[]).not.toContain("activity");
    for (const language of SUPPORTED_LANGUAGES) {
      expect(i18n.getResource(language, "translation", "nav.progress"), language).toBe(NAMES[language]);
      expect(i18n.getResource(language, "translation", "nav.activity"), language).toBeUndefined();
    }
    const onChangeSection = vi.fn();
    render(<Sidebar {...sidebarProps({ onChangeSection })} />);
    expect(document.getElementById("nav-btn-activity-footer")).toBeNull();
    const entry = document.getElementById("nav-btn-progress-deck")!;
    expect(entry).toHaveTextContent("Progress");
    fireEvent.click(entry);
    expect(onChangeSection).toHaveBeenCalledWith("progress");
  });

  it("is what Settings and a reply's menu point at, in six languages", () => {
    const keys = ["settings.automationElsewhere", "settings.automationOpenActivity", "settings.openActivity",
      "settings.openActivityBtn", "process.openActivity"];
    for (const language of SUPPORTED_LANGUAGES) {
      for (const key of keys) {
        const text = String(i18n.getResource(language, "translation", key));
        expect(text, `${language} ${key}`).toContain(NAMES[language]);
        for (const old of OLD_NAMES[language]) expect(text, `${language} ${key}`).not.toContain(old);
      }
      expect(i18n.getResource(language, "translation", "activityPage.back"), language).toBeUndefined();    // #610 review F6: no reader
    }
  });
});

describe("the count is known only once the server has answered", () => {
  it("is not known while the first poll is out, and is once it answers", async () => {
    let answer: (value: unknown) => void = () => {};
    request.mockImplementation((path: string) => path === "/proactive/summary"
      ? new Promise((resolve) => { answer = resolve; }) : Promise.resolve({}));
    const { result } = renderHook(() => useWaiting());
    expect(result.current.loaded).toBe(false);
    await act(async () => { answer({ open: 0, unread: 0, high: 0, waiting: { count: 0, conversations: [], projects: [], scheduled: [] } }); });
    expect(result.current.loaded).toBe(true);
    expect(result.current.count).toBe(0);
  });

  it("stays unknown when the first poll fails", async () => {
    request.mockRejectedValue(new Error("restarting"));
    const { result } = renderHook(() => useWaiting());
    await waitFor(() => expect(request).toHaveBeenCalledWith("/proactive/summary"));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });     // the failed poll has been handled
    expect(result.current.loaded).toBe(false);
  });
});
