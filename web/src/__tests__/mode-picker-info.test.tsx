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
  ["askRisky", en.modes.askRiskyLine],
  ["ask", en.modes.askLine],
  ["plan", en.modes.planLine],
  ["fullAccess", en.modes.fullAccessLine],
] as const;

let i18n: I18n;
const pick = vi.fn();

beforeEach(async () => {
  pick.mockReset();
  i18n = createInstance();
  await i18n.init({ lng: "en", resources: { en: { translation: en } }, interpolation: { escapeValue: false } });
});
afterEach(cleanup);

function renderPill() {
  const state: ModeState = { own: null, chosen: "ask_risky", mode: "ask_risky", fallback: "", previous: null };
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
    for (const key of ["askRisky", "ask", "plan", "fullAccess"] as const) {
      expect(screen.getByRole("menuitemradio", { name: new RegExp(`^${en.modes[key]}\\b`) })).toBeTruthy();
    }
    expect(screen.getByRole("menuitemradio", { checked: true }).getAttribute("aria-labelledby")).toBeTruthy();
    expect(screen.getByRole("menuitemradio", { checked: true })).toHaveAccessibleName(
      `${en.modes.askRisky} ${en.modes.current}`);
    expect(screen.getByRole("menu").textContent).toContain(en.modes.footnote);
  });

  it.each(LINES)("%s: hovering the info button shows the full, unchanged description; leaving hides it",
    (key, line) => {
      renderPill();
      const button = info(en.modes[key]);
      fireEvent.mouseEnter(button);
      expect(screen.getByRole("tooltip").textContent).toBe(line);
      expect(button).toHaveAccessibleDescription(line);
      fireEvent.mouseLeave(button);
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
    const button = info(en.modes.ask);
    fireEvent.click(button);
    fireEvent.keyDown(button, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByRole("menu")).toBeTruthy();
  });

  it("a click outside closes it; a click inside the description keeps it and the menu", () => {
    renderPill();
    fireEvent.click(info(en.modes.ask));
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

describe("the info button's label", () => {
  it.each(Object.entries({ en, de, es, fr, ja, zh }))("%s has its own aboutMode with the name in it", (_, loc) => {
    const text = (loc.modes as Record<string, string>).aboutMode;
    expect(text).toContain("{{name}}");
    if (loc !== en) expect(text).not.toBe(en.modes.aboutMode);
  });
});
