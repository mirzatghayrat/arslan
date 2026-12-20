/**
 * Owner request (2026-12-14, v0.1.67-beta.1): in the permission-mode menu each mode's description sits behind an info
 * button next to its name instead of always showing. The text is the same string as before, in full; hover, click /
 * tap and keyboard focus show it; clicking the info button never changes the mode.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, act } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import { createInstance, type i18n as I18n } from "i18next";
import PermissionModePill from "../components/modes/PermissionModePill";
import type { PermissionModeControl } from "../components/modes/usePermissionMode";
import type { ModeState } from "../api/permissionMode";
import en from "../locales/en.json";
import de from "../locales/de.json";
import es from "../locales/es.json";
import fr from "../locales/fr.json";
import ja from "../locales/ja.json";
import zh from "../locales/zh.json";

const LINES = [
  ["plan", en.modes.planLine],
  ["askRisky", en.modes.askRiskyLine],
  ["fullAccess", en.modes.fullAccessLine],
  ["ask", en.modes.askLine],          // listed only while it is the stored mode (v0.1.67)
] as const;

let i18n: I18n;
const pick = vi.fn();

beforeEach(async () => {
  pick.mockReset();
  i18n = createInstance();
  await i18n.init({ lng: "en", resources: { en: { translation: en } }, interpolation: { escapeValue: false } });
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

function renderPill(key?: string) {
  const chosen = key === "ask" ? "ask" : "ask_risky";
  const state: ModeState = { own: null, chosen, mode: chosen, fallback: "", previous: null };
  const pm = { state, defaultMode: "ask", saveFailed: false, inherited: false, pick, start: vi.fn() } as
    unknown as PermissionModeControl;
  render(<I18nextProvider i18n={i18n}><PermissionModePill pm={pm} /></I18nextProvider>);
  fireEvent.click(screen.getByTestId("permission-mode-pill"));
}

const info = (name: string) => screen.getByRole("button", { name: `About ${name}` });
const visibleWith = (text: string) => screen.queryAllByText(text).filter((el) => {
  for (let e: HTMLElement | null = el; e; e = e.parentElement) if (e.hidden) return false;
  return true;
});

describe("mode menu descriptions behind an info button", () => {
  it("no description shows when the menu opens; names, Current and the footnote still do", () => {
    renderPill();
    for (const [, line] of LINES) expect(visibleWith(line)).toEqual([]);
    expect(screen.queryByRole("tooltip")).toBeNull();
    for (const key of ["plan", "askRisky", "fullAccess"] as const) {
      expect(screen.getByRole("menuitemradio", { name: new RegExp(`^${en.modes[key]}\\b`) })).toBeTruthy();
    }
    expect(screen.getByRole("menuitemradio", { checked: true }).getAttribute("aria-labelledby")).toBeTruthy();
    expect(screen.getByRole("menuitemradio", { checked: true })).toHaveAccessibleName(
      `${en.modes.askRisky} ${en.modes.current}`);
    expect(screen.getByRole("menu").textContent).toContain(en.modes.footnote);
  });

  it.each(LINES)("%s: hovering the info button shows the full, unchanged description; leaving hides it",
    (key, line) => {
      vi.useFakeTimers();
      renderPill(key);
      const button = info(en.modes[key]);
      fireEvent.mouseEnter(button);
      expect(screen.getByRole("tooltip").textContent).toBe(line);
      expect(button).toHaveAccessibleDescription(line);
      fireEvent.mouseLeave(button);
      act(() => { vi.advanceTimersByTime(1000); });
      expect(screen.queryByRole("tooltip")).toBeNull();
    });

  it("a click pins it (leaving does not hide it), a second click closes it, and the mode never changes", () => {
    renderPill();
    const button = info(en.modes.fullAccess);
    fireEvent.mouseEnter(button);
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    fireEvent.mouseLeave(button);
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.fullAccessLine);
    expect(button.getAttribute("aria-controls")).toBe(screen.getByRole("tooltip").id);
    fireEvent.click(button);
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(pick).not.toHaveBeenCalled();
    expect(screen.getByRole("menu")).toBeTruthy();
  });

  it("a tap with no hover first opens it", () => {
    renderPill();
    fireEvent.click(info(en.modes.plan));
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.planLine);
    expect(pick).not.toHaveBeenCalled();
  });

  it("Escape closes the description and leaves the menu open", () => {
    renderPill();
    const button = info(en.modes.askRisky);
    fireEvent.click(button);
    fireEvent.keyDown(button, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByRole("menu")).toBeTruthy();
  });

  it("a click outside closes it; a click inside the description keeps it and the menu", () => {
    renderPill();
    fireEvent.click(info(en.modes.askRisky));
    fireEvent.mouseDown(screen.getByRole("tooltip"));
    expect(screen.getByRole("tooltip")).toBeTruthy();
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("keyboard: focus shows it, Enter toggles it, blur hides a focus-opened one", () => {
    renderPill();
    const button = info(en.modes.plan);
    act(() => button.focus());
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.planLine);
    fireEvent.click(button);                       // Enter / Space on a button is a click
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.planLine);
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(button);
    act(() => button.blur());
    act(() => button.focus());
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.planLine);
    act(() => button.blur());
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("only one description shows at a time", () => {
    renderPill();
    fireEvent.click(info(en.modes.plan));
    fireEvent.mouseEnter(info(en.modes.fullAccess));
    expect(screen.getAllByRole("tooltip").map((t) => t.textContent)).toEqual([en.modes.fullAccessLine]);
  });

  it("selecting a mode still works and closes the menu", () => {
    renderPill();
    fireEvent.click(screen.getByRole("menuitemradio", { name: en.modes.fullAccess }));
    expect(pick).toHaveBeenCalledWith("full_access");
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

// Review round 1 on #1354.
describe("round 1", () => {
  const row = (name: string) => screen.getByRole("menuitemradio", { name: new RegExp(`^${name}\\b`) });

  it("Escape with focus on a row closes a hovered description only; a second Escape closes the menu", () => {
    renderPill();
    act(() => row(en.modes.askRisky).focus());
    fireEvent.mouseEnter(info(en.modes.plan));
    fireEvent.keyDown(row(en.modes.askRisky), { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(row(en.modes.askRisky), { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("Escape after a click that did not focus the button (WKWebView) closes the description only", () => {
    renderPill();
    fireEvent.click(info(en.modes.fullAccess));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByRole("menu")).toBeTruthy();
  });

  it("a press that never became a click does not make a later keyboard focus stick as hover", () => {
    renderPill();
    const button = info(en.modes.plan);
    fireEvent.mouseDown(button);
    fireEvent.mouseUp(button);
    act(() => button.focus());
    act(() => button.blur());
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("arrow keys from an info button go to the next / previous row", () => {
    renderPill();
    const button = info(en.modes.askRisky);
    act(() => button.focus());
    fireEvent.keyDown(button, { key: "ArrowDown" });
    expect(document.activeElement).toBe(row(en.modes.fullAccess));
    act(() => info(en.modes.askRisky).focus());
    fireEvent.keyDown(info(en.modes.askRisky), { key: "ArrowUp" });
    expect(document.activeElement).toBe(row(en.modes.plan));
  });

  it("the pointer can move from the info button into the description without it closing (WCAG 1.4.13)", () => {
    vi.useFakeTimers();
    renderPill();
    const button = info(en.modes.fullAccess);
    fireEvent.mouseEnter(button);
    fireEvent.mouseLeave(button);
    fireEvent.mouseEnter(screen.getByRole("tooltip"));
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.getByRole("tooltip").textContent).toBe(en.modes.fullAccessLine);
    fireEvent.mouseLeave(screen.getByRole("tooltip"));
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });
});

// Cloud audit of 46e65acb7.
describe("audit", () => {
  it.each(LINES)("%s: the row itself is described by the mode's line", (key, line) => {
    renderPill(key);
    expect(screen.getByRole("menuitemradio", { name: new RegExp(`^${en.modes[key]}\\b`) }))
      .toHaveAccessibleDescription(line);
  });

  it("in a short window the description is capped to the larger space by the button and scrolls", () => {
    const h = window.innerHeight;
    window.innerHeight = 300;
    try {
      renderPill();
      const button = info(en.modes.fullAccess);
      button.getBoundingClientRect = () =>
        ({ top: 100, bottom: 120, left: 10, right: 30, width: 20, height: 20, x: 10, y: 100, toJSON: () => ({}) });
      fireEvent.click(button);
      const tip = screen.getByRole("tooltip");
      expect(tip.style.maxHeight).toBe("166px");          // 300 - 120 below the button, less the gap and margin
      expect(tip.style.overflowY).toBe("auto");
      expect(tip.textContent).toBe(en.modes.fullAccessLine);
    } finally {
      window.innerHeight = h;
    }
  });
});

// #1361 (comment): a click a few px beside the 20px info button used to land on the row and switch the mode at once.
describe("the info button's margin", () => {
  // The visible layer lets presses through to the row's select button (pointer-events: none); only what opts back in
  // with pointer-events-auto catches a press. The margin is the info button's own parent.
  const margin = (name: string) => info(name).parentElement!;

  it.each(LINES)("%s: a press on the margin round the info button shows the description and never switches the mode",
    (key, line) => {
      renderPill(key);
      const zone = margin(en.modes[key]);
      expect(zone).toHaveClass("pointer-events-auto");
      expect(zone.className).toMatch(/(^| )-ml-1 .*pl-1/);                // a 4px reach left: the gap to the name
      expect(zone.className).toMatch(/-mr-2 .*pr-2/);                     // 8px right, above and below
      expect(zone.className).toMatch(/-my-2 .*py-2/);
      fireEvent.mouseDown(zone);
      fireEvent.click(zone);
      expect(pick).not.toHaveBeenCalled();
      expect(screen.getByRole("menu")).toBeTruthy();
      expect(screen.getByRole("tooltip").textContent).toBe(line);
      fireEvent.mouseDown(zone);
      fireEvent.click(zone);                                              // a second press closes it, as on the button
      expect(screen.queryByRole("tooltip")).toBeNull();
      expect(pick).not.toHaveBeenCalled();
    });

  it("the name is outside the margin and still picks the mode, Full access included", () => {
    renderPill();
    const row = screen.getByRole("menuitemradio", { name: en.modes.fullAccess });
    const name = document.getElementById(row.getAttribute("aria-labelledby")!)!;
    expect(margin(en.modes.fullAccess).contains(name)).toBe(false);
    expect(name.closest(".pointer-events-auto")).toBeNull();               // a press on it reaches the row
    fireEvent.click(row);
    expect(pick).toHaveBeenCalledWith("full_access");
  });
});

describe("the info button's label", () => {
  it.each(Object.entries({ en, de, es, fr, ja, zh }))("%s has its own aboutMode with the name in it", (_, loc) => {
    const text = (loc.modes as Record<string, string>).aboutMode;
    expect(text).toContain("{{name}}");
    if (loc !== en) expect(text).not.toBe(en.modes.aboutMode);
  });
});
