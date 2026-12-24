/** The side panel's tabs: icons, the chosen one's word, and one ground that goes where the chosen tab will be when its word is open. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { existsSync, readFileSync } from "node:fs";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
import WorkbenchTabs from "../components/workbench/WorkbenchTabs";
import type { SideTab } from "../stores/workbenchStore";

const SIDES = [{ id: "side-1" as SideTab, label: "Side chat 1" }, { id: "side-2" as SideTab, label: "Side chat 2" }];
const props = { onShow: vi.fn(), onSide: vi.fn(), onCloseSide: vi.fn(), running: 0, sides: SIDES };
const ground = () => document.querySelector<HTMLElement>(".wb-ground")!.style;
const css = readFileSync(existsSync("src/index.css") ? "src/index.css" : "web/src/index.css", "utf8");

/** jsdom lays nothing out: an icon tab is 30 px, its word 50, a side chat 90, and the row shows 200. */
beforeEach(() => {
  const isWord = (e: Element) => e.classList.contains("wb-word");
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
    if (isWord(this)) return parseInt(this.style.width || "0", 10);
    const word = this.querySelector<HTMLElement>(".wb-word");
    return word ? 30 + parseInt(word.style.width || "0", 10) : 90;
  });
  vi.spyOn(Element.prototype, "scrollWidth", "get").mockImplementation(function (this: Element) { return isWord(this) ? 50 : 0; });
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(200);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("WorkbenchTabs", () => {
  it("opens the chosen one's word and shuts the last one's; the ground goes to where it ends up", () => {
    const { rerender } = render(<WorkbenchTabs {...props} chosen="overview" />);
    expect([ground().transform, ground().width, ground().opacity]).toEqual(["translateX(0px)", "80px", "1"]);
    rerender(<WorkbenchTabs {...props} chosen="progress" />);
    const words = Array.from(document.querySelectorAll<HTMLElement>(".wb-word")).map((w) => parseInt(w.style.width, 10));
    expect(words).toEqual([0, 0, 50, 0]);
    expect([ground().transform, ground().width]).toEqual(["translateX(64px)", "80px"]);      // two shut tabs of 30, two gaps
    rerender(<WorkbenchTabs {...props} chosen="side-1" />);
    expect([ground().transform, ground().width]).toEqual(["translateX(128px)", "90px"]);
  });

  it("has no ground while a file is open and no tab is chosen", () => {
    render(<WorkbenchTabs {...props} chosen={null} />);
    expect(ground().opacity).toBe("0");
    expect(screen.getAllByRole("tab").every((tab) => tab.getAttribute("aria-selected") === "false")).toBe(true);
  });

  it("brings a chosen side chat past the edge into sight", () => {
    render(<WorkbenchTabs {...props} chosen="side-2" />);
    expect(screen.getByRole("tablist").scrollLeft).toBe(128 + 92 + 90 - 200);
  });

  it("every tab is named whether its word shows or not, and each press goes where it says", () => {
    render(<WorkbenchTabs {...props} chosen="files" running={2} />);
    expect(screen.getAllByRole("tab").map((tab) => tab.getAttribute("aria-label") ?? tab.textContent)).toEqual(
      ["workbench.overview", "workbench.folder", "workbench.progress", "workbench.browser", "Side chat 1", "Side chat 2"]);
    expect(screen.getByTestId("workbench-progress-count")).toHaveTextContent("2");
    fireEvent.click(screen.getByTestId("workbench-tab-browser"));
    expect(props.onShow).toHaveBeenCalledWith("browser");
    fireEvent.click(screen.getByTestId("workbench-side-close-side-2"));
    expect(props.onCloseSide).toHaveBeenCalledWith("side-2");
    expect(props.onSide).not.toHaveBeenCalled();
  });

  it("nothing slides when less motion is asked for", () => {
    const still = css.slice(css.indexOf(".wb-ground {"));
    expect(still).toMatch(/prefers-reduced-motion: reduce\) \{\s*\.wb-ground, \.wb-word, \.wb-word > span \{ transition: none; \}\s*\.wb-in\[data-from\] \{ animation: none; \}/);
  });
});
