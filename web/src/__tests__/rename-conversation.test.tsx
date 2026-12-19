/** Rename a conversation from the sidebar or its header (v0.1.64).
 *
 * Entry points: right-click a row → Rename, double-click its title, ⋯ → Rename, F2 on the row, and the header's title.
 * Editing: Enter saves, Esc cancels, leaving the field saves; an empty or unchanged name keeps the old one. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string, params?: Record<string, unknown>) => (params?.title ? `${key}:${params.title}` : key),
    i18n: { language: "en", resolvedLanguage: "en" } }),
}));
vi.mock("../api/client", () => ({ api: { listConversations: vi.fn(async () => []) }, request: vi.fn() }));

import Sidebar from "../components/Sidebar";
import ConversationHeader from "../components/conversation/ConversationHeader";
import { seedTitledThreadIds, shouldAutoTitle } from "../lib/autoTitle";
import { applyGeneratedTitle, firstMessageMayRetitle, renameThread } from "../lib/threadTitles";
import { persistThreads, restoreThreads } from "../lib/sessionPersistence";
import type { Message } from "../types";

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

const threads = [{ id: "a", title: "Photo backup duplicates" }, { id: "b", title: "Weekly report" }];
function renderSidebar() {
  const onRenameThread = vi.fn();
  const onSelectThread = vi.fn();
  render(<Sidebar threads={threads} activeThreadId="a" onSelectThread={onSelectThread} onAddThread={() => {}}
    activeSection="arslan" onChangeSection={() => {}} onArchiveThread={vi.fn()} onUnarchiveThread={vi.fn()}
    onDeleteThread={vi.fn()} backendStatus="online" onRenameThread={onRenameThread} />);
  return { onRenameThread, onSelectThread, row: () => document.getElementById("active-thread-btn-b")! };
}
const input = () => screen.getByRole("textbox", { name: "sidebar.renameLabel" }) as HTMLInputElement;

describe("rename from the sidebar", () => {
  it("right-click on a row opens its menu with Rename, which edits the row in place", () => {
    const { onRenameThread, row } = renderSidebar();
    fireEvent.contextMenu(row());
    fireEvent.click(screen.getByTestId("thread-rename"));
    expect(input().value).toBe("Weekly report");
    expect(within(row()).getByRole("textbox")).toBe(input());     // in the row, not somewhere else
    fireEvent.change(input(), { target: { value: "Week 2 report" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(onRenameThread).toHaveBeenCalledWith("b", "Week 2 report");
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("double-clicking the title edits it", () => {
    const { onRenameThread } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.change(input(), { target: { value: "  Renamed  " } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(onRenameThread).toHaveBeenCalledWith("b", "Renamed");   // trimmed
  });

  it("⋯ → Rename edits it", () => {
    const { onRenameThread, row } = renderSidebar();
    fireEvent.click(within(row()).getByLabelText("sidebar.thread_menu"));
    fireEvent.click(screen.getByText("sidebar.rename"));
    fireEvent.change(input(), { target: { value: "From the menu" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(onRenameThread).toHaveBeenCalledWith("b", "From the menu");
  });

  it("F2 on a focused row edits it, and Enter puts focus back on the row", () => {
    const { onRenameThread, row } = renderSidebar();
    row().focus();
    fireEvent.keyDown(row(), { key: "F2" });
    fireEvent.change(input(), { target: { value: "By keyboard" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(onRenameThread).toHaveBeenCalledWith("b", "By keyboard");
    expect(document.activeElement).toBe(row());
  });

  it("Esc cancels: the typed name is dropped", () => {
    const { onRenameThread } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.change(input(), { target: { value: "Not this" } });
    fireEvent.keyDown(input(), { key: "Escape" });
    expect(onRenameThread).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Weekly report")).toBeInTheDocument();
  });

  it("leaving the field saves", () => {
    const { onRenameThread } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.change(input(), { target: { value: "Saved on blur" } });
    fireEvent.blur(input());
    expect(onRenameThread).toHaveBeenCalledWith("b", "Saved on blur");
    expect(onRenameThread).toHaveBeenCalledTimes(1);
  });

  it("an empty or unchanged name keeps the old one", () => {
    const { onRenameThread } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.change(input(), { target: { value: "   " } });
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.keyDown(input(), { key: "Enter" });                  // unchanged
    expect(onRenameThread).not.toHaveBeenCalled();
  });

  it("a name is at most 120 characters", () => {
    renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    expect(input().maxLength).toBe(120);
  });

  it("Enter that confirms an IME candidate does not save; Enter after composition ends does", () => {
    const { onRenameThread } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    fireEvent.compositionStart(input());
    fireEvent.change(input(), { target: { value: "Composed name" } });
    fireEvent.keyDown(input(), { key: "Enter", isComposing: true });       // Chrome, Firefox: picks the candidate
    fireEvent.keyDown(input(), { key: "Enter", keyCode: 229 });            // WebKit: the same Enter, after compositionend
    expect(onRenameThread).not.toHaveBeenCalled();
    expect(input().value).toBe("Composed name");                           // still editing
    fireEvent.compositionEnd(input());
    fireEvent.keyDown(input(), { key: "Enter", keyCode: 13 });
    expect(onRenameThread).toHaveBeenCalledWith("b", "Composed name");
    expect(onRenameThread).toHaveBeenCalledTimes(1);
  });

  it("typing in the field does not open or drag the row", () => {
    const { onSelectThread, row } = renderSidebar();
    fireEvent.doubleClick(screen.getByText("Weekly report"));
    onSelectThread.mockClear();
    fireEvent.click(input());
    fireEvent.keyDown(input(), { key: " " });
    expect(onSelectThread).not.toHaveBeenCalled();
    expect(row()).not.toHaveAttribute("draggable");
  });
});

describe("rename from the header", () => {
  it("clicking the title edits it; Enter saves, Esc cancels", () => {
    const onRename = vi.fn();
    render(<ConversationHeader title="Release checklist" onRename={onRename} />);
    const title = screen.getByTestId("header-title");
    expect(title).toHaveAttribute("title", "sidebar.renameHint:Release checklist");
    fireEvent.click(title);
    fireEvent.change(input(), { target: { value: "Release checks" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(onRename).toHaveBeenCalledWith("Release checks");
    fireEvent.click(screen.getByTestId("header-title"));
    fireEvent.change(input(), { target: { value: "Dropped" } });
    fireEvent.keyDown(input(), { key: "Escape" });
    expect(onRename).toHaveBeenCalledTimes(1);
  });

  it("a conversation that cannot be renamed shows its title as text", () => {
    render(<ConversationHeader title="Temporary" />);
    expect(screen.getByTestId("header-title").tagName).toBe("SPAN");
  });

  it("the green status dot sits before the title, as it did before the header was reworked", () => {
    for (const onRename of [vi.fn(), undefined]) {
      render(<ConversationHeader title="Release checklist" onRename={onRename} />);
      const dot = screen.getByTestId("conversation-status-dot");
      expect(dot.className).toBe("w-2 h-2 rounded-full bg-success shrink-0");
      expect(dot.nextElementSibling).toBe(screen.getByTestId("header-title"));
      cleanup();
    }
  });
});

describe("autoTitle never renames what the user named", () => {
  const history: Message[] = [
    { id: "u", sender: "user", senderName: "User", senderAvatar: "", text: "hi", timestamp: "" },
    { id: "a", sender: "arslan", senderName: "Arslan", senderAvatar: "", text: "hello", timestamp: "" },
  ];

  it("a rename marks the thread userTitled and a later generated title does not land", () => {
    const renamed = renameThread([{ id: "t", title: "New Session", defaultTitle: true }], "t", "Renamed by the user");
    expect(renamed[0]).toMatchObject({ title: "Renamed by the user", userTitled: true, defaultTitle: undefined });
    expect(applyGeneratedTitle(renamed, "t", "Generated")[0].title).toBe("Renamed by the user");
    expect(applyGeneratedTitle([{ id: "t", title: "hi" }], "t", "Generated")[0].title).toBe("Generated");   // not renamed: lands
    expect(renameThread(renamed, "t", "   ")).toBe(renamed);                                              // empty: nothing
  });

  it("a placeholder-looking name the user typed is still titled after a reload", () => {
    // Discriminating: by its title alone "New Session" is a placeholder, so without userTitled the first exchange
    // after a reload would be auto-titled over the user's own name.
    persistThreads(renameThread([{ id: "t", title: "x", history: [] }], "t", "New Session"), "t");
    const restored = restoreThreads().threads;
    expect(restored[0]).toMatchObject({ title: "New Session", userTitled: true });
    expect(restored[0].defaultTitle).toBeUndefined();
    expect(shouldAutoTitle({ title: "New Session", history })).toBe(true);   // the exchange alone would title it
    expect(seedTitledThreadIds(restored).has("t")).toBe(true);
    expect(seedTitledThreadIds([{ id: "t", title: "New Session" }]).has("t")).toBe(false);
  });

  it("the first-message retitle never touches a name the user typed, even one that reads like a placeholder", () => {
    expect(firstMessageMayRetitle({ title: "New Session" })).toBe(true);
    expect(firstMessageMayRetitle({ title: "Orchestration thread 3" })).toBe(true);
    expect(firstMessageMayRetitle({ title: "New Session", userTitled: true })).toBe(false);
    expect(firstMessageMayRetitle({ title: "New Session", temporary: true })).toBe(false);
    expect(firstMessageMayRetitle({ title: "Weekly report" })).toBe(false);
  });
});
