/** The rail (owner, 2026-12-23): its lists come out under the pointer or by keyboard, nothing is fixed, and two icons say when something waits. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, o?: object) => (o ? `${k}:${JSON.stringify(o)}` : k), i18n: { resolvedLanguage: "en" } }) }));
vi.mock("../components/companion/BackgroundJobs", () => ({ default: () => null }));

import Sidebar from "../components/Sidebar";
import type { ConversationMeta } from "../lib/conversationMeta";

const on = { onSelectThread: vi.fn(), onAddThread: vi.fn(), onChangeSection: vi.fn(), onRenameThread: vi.fn(), onMoveToProject: vi.fn() };
const props: React.ComponentProps<typeof Sidebar> = {
  threads: [{ id: "a", title: "Alpha" }, { id: "b", title: "Beta" }, { id: "k", title: "Kitchen" }], activeThreadId: "b", activeSection: "arslan",
  onArchiveThread: vi.fn(), onUnarchiveThread: vi.fn(), onDeleteThread: vi.fn(), backendStatus: "online", projects: [{ id: "p", name: "House" }], ...on };
const meta = (state: string, over: object = {}) => ({ kind: "chat", state, origin: "mac", files: 0, ...over }) as ConversationMeta;
const quiet = { a: meta("idle"), b: meta("idle"), k: meta("idle", { projectId: "p" }) };

const el = (id: string) => document.getElementById(id)!;
const chat = () => el("nav-btn-conversations-deck"), projects = () => el("nav-btn-projects-deck"), scheduled = () => el("nav-btn-scheduled-deck");
const panel = () => screen.getByTestId("rail-panel");
const shown = () => panel().dataset.open === "true" ? Array.from(panel().querySelectorAll<HTMLElement>("[data-rail-list]")).find((l) => !l.classList.contains("hidden"))!.dataset.railList : null;
const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const into = (target: Element) => fireEvent.pointerOver(target, { pointerType: "mouse" });
const away = () => fireEvent.pointerOut(screen.getByTestId("rail"), { relatedTarget: document.body });
const hover = (target: Element) => { into(target); pass(300); };

beforeEach(() => { vi.useFakeTimers(); localStorage.clear(); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.clearAllMocks(); });

describe("under the pointer", () => {
  it("a list comes out on its icon, the next one takes its place, and it goes after the pointer has left", () => {
    render(<Sidebar {...props} meta={quiet} />);
    expect(shown()).toBeNull();
    expect(panel()).toHaveAttribute("inert");
    hover(chat());
    expect(shown()).toBe("chat");
    expect(panel()).not.toHaveAttribute("inert");
    hover(projects());
    expect(shown()).toBe("projects");
    away();
    pass(100);
    expect(shown()).toBe("projects");
    pass(300);
    expect(shown()).toBeNull();
    expect(on.onChangeSection).not.toHaveBeenCalled();          // looking opens no page
  });

  it("an icon without a list puts the open one away", () => {
    render(<Sidebar {...props} meta={quiet} />);
    hover(chat());
    hover(scheduled());
    expect(shown()).toBeNull();
  });

  it("does not come out while he types, and typing puts it away", () => {
    render(<><Sidebar {...props} meta={quiet} /><textarea aria-label="composer" /></>);
    const composer = screen.getByLabelText("composer");
    hover(chat());
    fireEvent.keyDown(composer, { key: "h" });
    expect(shown()).toBeNull();
    hover(projects());
    expect(shown()).toBeNull();
    pass(600);
    hover(projects());
    expect(shown()).toBe("projects");
  });

  it("stays out while a row's name is being changed", () => {
    render(<Sidebar {...props} meta={quiet} />);
    hover(chat());
    fireEvent.keyDown(el("active-thread-btn-a"), { key: "F2" });
    away();
    pass(1000);
    expect(shown()).toBe("chat");
    fireEvent.keyDown(screen.getByTestId("thread-rename-input-a"), { key: "Escape" });
    fireEvent.blur(document.activeElement ?? document.body);
    act(() => { (document.activeElement as HTMLElement | null)?.blur(); });
    pass(1000);
    expect(shown()).toBeNull();
  });

  it("opening a conversation puts it away, and it does not come back until the pointer has left", () => {
    render(<Sidebar {...props} meta={quiet} />);
    hover(chat());
    fireEvent.click(el("active-thread-btn-a"));
    expect(on.onSelectThread).toHaveBeenCalledWith("a");
    expect(shown()).toBeNull();
    hover(projects());
    expect(shown()).toBeNull();
    away();
    hover(projects());
    expect(shown()).toBe("projects");
  });

  it("a conversation carried over Projects brings the projects out to drop it on", () => {
    render(<Sidebar {...props} meta={quiet} />);
    hover(chat());
    const data: Record<string, string> = {};
    const dataTransfer = { setData: (k: string, v: string) => { data[k] = v; }, getData: (k: string) => data[k] ?? "", get types() { return Object.keys(data); }, effectAllowed: "", dropEffect: "" };
    fireEvent.dragStart(el("active-thread-btn-a"), { dataTransfer });
    fireEvent.dragEnter(projects(), { dataTransfer });
    expect(shown()).toBe("projects");
    away();
    pass(1000);
    expect(shown()).toBe("projects");
    fireEvent.drop(screen.getByTestId("sidebar-project-drop-p"), { dataTransfer });
    expect(on.onMoveToProject).toHaveBeenCalledWith("a", "p");
  });
});

describe("by keyboard", () => {
  it("the arrows go along the icons; right opens a list and goes into it; Escape puts it away and comes back", () => {
    vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => { f(0); return 0; });
    render(<Sidebar {...props} meta={quiet} />);
    chat().focus();
    fireEvent.keyDown(chat(), { key: "ArrowDown" });
    expect(document.activeElement).toBe(projects());
    expect(projects()).toHaveAttribute("aria-expanded", "false");
    act(() => { fireEvent.keyDown(projects(), { key: "ArrowRight" }); });
    expect(shown()).toBe("projects");
    expect(projects()).toHaveAttribute("aria-expanded", "true");
    expect(panel().contains(document.activeElement)).toBe(true);
    pass(1000);
    expect(shown()).toBe("projects");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(shown()).toBeNull();
    expect(document.activeElement).toBe(projects());
    vi.unstubAllGlobals();
  });

  it("Escape in the search clears it first", () => {
    render(<Sidebar {...props} meta={quiet} />);
    fireEvent.keyDown(window, { key: "k", code: "KeyK", metaKey: true });
    const field = screen.getByTestId<HTMLInputElement>("sidebar-search");
    fireEvent.change(field, { target: { value: "alp" } });
    fireEvent.keyDown(field, { key: "Escape" });
    expect(field.value).toBe("");
    expect(shown()).toBe("chat");
    fireEvent.keyDown(field, { key: "Escape" });
    expect(shown()).toBeNull();
  });
});

describe("something waits for him", () => {
  const marked = (button: HTMLElement) => button.querySelector("svg")!.hasAttribute("data-waiting");

  it("shows on the icon that holds it and is said in its name, with no number; the row comes first", () => {
    const { rerender } = render(<Sidebar {...props} meta={quiet} />);
    expect([marked(chat()), marked(projects())]).toEqual([false, false]);
    expect(chat()).toHaveAccessibleName("workspace.conversations");
    rerender(<Sidebar {...props} meta={{ ...quiet, a: meta("waiting") }} />);
    expect([marked(chat()), marked(projects())]).toEqual([true, false]);
    expect(chat()).toHaveAccessibleName('rail.waitingNamed:{"name":"workspace.conversations","what":"Alpha"}');
    expect(document.querySelector('[id^="active-thread-btn-"]')!.id).toBe("active-thread-btn-a");
    expect(document.querySelectorAll("#active-thread-btn-a")).toHaveLength(1);
    rerender(<Sidebar {...props} meta={{ ...quiet, k: meta("waiting", { projectId: "p" }) }} />);
    expect([marked(chat()), marked(projects())]).toEqual([false, true]);
    expect(projects()).toHaveAccessibleName('rail.waitingNamed:{"name":"companion.projects","what":"Kitchen"}');
  });

  it("a sub-session that waits counts as the conversation that started it", () => {
    render(<Sidebar {...props} meta={{ ...quiet, b: meta("waiting", { parentId: "a" }) }} />);
    expect(marked(chat())).toBe(true);
    expect(screen.getByTestId("sidebar-waiting").querySelector("#active-thread-btn-a")).toBeTruthy();
    expect(screen.getByTestId("sidebar-waiting").querySelector("#active-thread-btn-b")).toBeTruthy();
  });

  it("and one in a project shows on the project's row", () => {
    render(<Sidebar {...props} meta={{ ...quiet, b: meta("waiting", { parentId: "k", waitingOn: "card" }) }} />);
    expect(marked(projects())).toBe(true);
    expect(screen.getByTestId("project-state-p")).toHaveAccessibleName("sidebar.glyph.waiting");
  });

  it.each(["working", "done_unseen", "failed", "unfinished"])("nothing shows for one that is %s", (state) => {
    render(<Sidebar {...props} meta={{ ...quiet, a: meta(state), k: meta(state, { projectId: "p" }) }} />);
    expect(document.querySelectorAll("[data-waiting]")).toHaveLength(0);
  });
});
