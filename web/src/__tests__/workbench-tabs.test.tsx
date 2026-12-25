/** The side panel's tabs: icons, the chosen one's word, one ground that goes where the chosen tab will be when its word
 *  is open; and (v0.1.69) what stands in the row for each conversation. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { existsSync, readFileSync } from "node:fs";

vi.mock("../components/CapabilitySwitches", () => ({ isolate: (s: string) => s }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${Object.values(o).join(",")}` : k) }) }));
import WorkbenchTabs, { useTabs } from "../components/workbench/WorkbenchTabs";
import { MAX_FILES, useWorkbench, type ReaderSource, type SideTab } from "../stores/workbenchStore";

const SIDES = [{ id: "side-1" as SideTab, label: "Side chat 1" }, { id: "side-2" as SideTab, label: "Side chat 2" }];
const on = { page: vi.fn(), closeExtra: vi.fn(), file: vi.fn(), closeFile: vi.fn(), side: vi.fn(), closeSide: vi.fn() };
const FILE: ReaderSource = { kind: "path", path: "~/Arslan/notes.md" };
function Row({ page, running = 0, reader = null }: { page: string | null; running?: number; reader?: ReaderSource | null }) {
  return <WorkbenchTabs tabs={useTabs({ page, running, folder: "workbench.folder", extras: ["files"], files: [FILE], reader, sides: SIDES, on })} />;
}
const ground = () => document.querySelector<HTMLElement>(".wb-ground")!.style;
const css = readFileSync(existsSync("src/index.css") ? "src/index.css" : "web/src/index.css", "utf8");

/** jsdom lays nothing out: an icon tab is 30 px, its word 50, and the row shows 100. */
beforeEach(() => {
  const isWord = (e: Element) => e.classList.contains("wb-word");
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
    if (isWord(this)) return parseInt(this.style.width || "0", 10);
    return 30 + parseInt(this.querySelector<HTMLElement>(".wb-word")?.style.width || "0", 10);
  });
  vi.spyOn(Element.prototype, "scrollWidth", "get").mockImplementation(function (this: Element) { return isWord(this) ? 50 : 0; });
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(100);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("WorkbenchTabs", () => {
  it("opens the chosen one's word and shuts the last one's; the ground goes to where it ends up", () => {
    const { rerender } = render(<Row page="overview" />);
    expect([ground().transform, ground().width, ground().opacity]).toEqual(["translateX(0px)", "80px", "1"]);
    rerender(<Row page="files" />);
    const words = Array.from(document.querySelectorAll<HTMLElement>(".wb-word")).map((w) => parseInt(w.style.width, 10));
    expect(words).toEqual([0, 0, 50, 0, 0, 0]);
    expect([ground().transform, ground().width]).toEqual(["translateX(64px)", "80px"]);      // two shut tabs of 30, two gaps
  });

  it("the chosen one's word can be read, wherever in the tab it stands", () => {
    render(<Row page="files" />);
    const rule = css.match(/^(.*\.wb-word > span) \{ opacity: 1/m)![1];
    expect(Array.from(document.querySelectorAll(rule)).map((el) => el.textContent)).toEqual(["workbench.folder"]);
  });

  it("has no ground when nothing in the row is shown", () => {
    render(<Row page={null} />);
    expect(ground().opacity).toBe("0");
    expect(screen.getAllByRole("tab").every((tab) => tab.getAttribute("aria-selected") === "false")).toBe(true);
  });

  it("brings a chosen tab past the edge into sight", () => {
    render(<Row page="side-2" />);
    expect(screen.getByRole("tablist").scrollLeft).toBe(5 * 32 + 80 - 100);
  });

  it("every tab is named whether its word shows or not, and each press goes where it says", () => {
    render(<Row page={null} running={2} reader={FILE} />);
    expect(screen.getAllByRole("tab").map((tab) => tab.getAttribute("aria-label"))).toEqual(
      ["workbench.here", "workbench.bg:2", "workbench.folder", "notes.md", "Side chat 1", "Side chat 2"]);
    expect(screen.getByTestId("workbench-running-count")).toHaveTextContent("2");
    expect(screen.getByRole("tab", { name: "notes.md" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "workbench.bg:2" }));
    expect(on.page).toHaveBeenCalledWith("progress");
    fireEvent.click(screen.getByRole("tab", { name: "Side chat 2" }));
    expect(on.side).toHaveBeenCalledWith("side-2");
    fireEvent.click(screen.getByRole("button", { name: "workbench.closeTab:notes.md" }));
    expect(on.closeFile).toHaveBeenCalledWith("~/Arslan/notes.md");
  });

  it("the two pages can't be closed; the × is on the chosen tab alone, and a side chat's says it deletes", () => {
    const { rerender } = render(<Row page="overview" />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    rerender(<Row page="progress" />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    rerender(<Row page="side-1" />);
    fireEvent.click(screen.getByRole("button", { name: "sideChat.closeTab" }));
    expect(on.closeSide).toHaveBeenCalledWith("side-1");
  });

  it("reduced motion: the ground, the words and the page change without moving", () => {
    const still = css.slice(css.indexOf(".wb-in[data-from=\"left\"]"));
    expect(still.slice(0, 400)).toMatch(/prefers-reduced-motion: reduce[^]*\.wb-ground[^]*transition: none[^]*\.wb-in\[data-from\] \{ animation: none/);
  });
});

describe("the row of each conversation", () => {
  const get = () => useWorkbench.getState();
  beforeEach(() => useWorkbench.setState({ open: true, tab: "overview", extras: [], files: [], reader: null, folder: null, at: null, rows: {} }));

  it("each has its own tabs, files and folder, and finds them again; a new one begins on its own page", () => {
    get().enter("a");
    get().browse("~/Arslan/reports");
    get().openReader(FILE);
    get().enter("b");
    expect(get()).toMatchObject({ open: true, tab: "overview", extras: [], files: [], reader: null, folder: null });
    get().openUrl("https://example.com");
    get().enter("a");
    expect(get()).toMatchObject({ tab: "files", extras: ["files"], files: [FILE], reader: FILE, folder: "~/Arslan/reports" });
    get().enter("b");
    expect(get()).toMatchObject({ tab: "browser", extras: ["browser"] });
  });

  it("going to another conversation never opens a shut panel", () => {
    get().enter("a");
    get().openReader(FILE);
    get().close();
    get().enter("b");
    get().enter("a");
    expect(get().open).toBe(false);
  });

  it("a file opened again goes to its own tab; closing the shown one shows the page behind it", () => {
    get().show("files");
    get().openReader(FILE);
    get().openReader({ kind: "path", path: "b.md" });
    get().openReader(FILE);
    expect(get().files).toHaveLength(2);
    get().closeReader("b.md");
    expect(get().reader).toEqual(FILE);
    get().closeReader();
    expect(get()).toMatchObject({ files: [], reader: null, tab: "files", open: true });
  });

  it("keeps a page's tab while a file is shown, and at most so many files", () => {
    get().openReader(FILE);
    get().show("overview");
    expect(get()).toMatchObject({ reader: null, files: [FILE] });
    for (let i = 0; i < MAX_FILES; i++) get().openReader({ kind: "path", path: `${i}.md` });
    expect(get().files).toHaveLength(MAX_FILES);
    expect(get().files).not.toContainEqual(FILE);
  });

  it("closing the folder or the browser goes back to the conversation's page, and only when it was shown", () => {
    get().show("files");
    get().show("browser");
    get().closeExtra("files");
    expect(get()).toMatchObject({ tab: "browser", extras: ["browser"] });
    get().closeExtra("browser");
    expect(get()).toMatchObject({ tab: "overview", extras: [], open: true });
  });
});
