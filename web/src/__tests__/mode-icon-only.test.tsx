/** The permission mode in a conversation under way: its icon alone, and when its name has to be written out all the same. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, o?: object) => (o ? `${k}:${JSON.stringify(o)}` : k) }) }));
import PermissionModePill from "../components/modes/PermissionModePill";
import type { ModeState } from "../api/permissionMode";
import type { PermissionModeControl } from "../components/modes/usePermissionMode";

const pick = vi.fn();
const pm = (over: Partial<ModeState> = {}, rest: Partial<PermissionModeControl> = {}): PermissionModeControl => ({
  state: { own: null, chosen: "ask_risky", mode: "ask_risky", fallback: "", previous: null, ...over } as ModeState,
  defaultMode: "ask", saveFailed: false, inherited: false, pick, start: vi.fn(), ...rest });
const pill = () => screen.getByTestId("permission-mode-pill");
const named = () => pill().querySelector<HTMLElement>(".mode-name")!.dataset.named === "true";
const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const show = (control: PermissionModeControl) => {
  const view = render(<PermissionModePill bare quiet pm={control} />);
  return (next: PermissionModeControl) => view.rerender(<PermissionModePill bare quiet pm={next} />);
};
const FULL = { own: "full_access", chosen: "full_access", mode: "full_access" } as const;

beforeEach(() => { vi.useFakeTimers(); pick.mockReset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("the icon alone", () => {
  it("the name folds away soon after arriving, and stays in the tooltip and for a screen reader", () => {
    show(pm());
    expect(named()).toBe(true);
    pass(4000);
    expect(named()).toBe(false);
    expect(pill()).toHaveAttribute("title", "modes.askRisky");
    expect(pill()).toHaveAccessibleName('modes.pillAria:{"label":"modes.askRisky"}');
    expect(pill().querySelector("svg")).not.toBeNull();
  });

  it("a new conversation's composer always writes it", () => {
    render(<PermissionModePill bare pm={pm()} />);
    pass(60_000);
    expect(named()).toBe(true);
  });
});

describe("the name comes back", () => {
  it("for about a second after his own choice", () => {
    const next = show(pm());
    pass(4000);
    fireEvent.click(pill());
    fireEvent.click(screen.getAllByRole("menuitemradio")[2]!);
    expect(pick).toHaveBeenCalledWith("full_access");
    next(pm(FULL));
    expect(named()).toBe(true);
    pass(1000);
    expect(named()).toBe(true);
    pass(400);
    expect(named()).toBe(false);
  });

  it("longer after a change he did not make", () => {
    const next = show(pm());
    pass(4000);
    next(pm(FULL));
    pass(3000);
    expect(named()).toBe(true);
    pass(1000);
    expect(named()).toBe(false);
  });

  it.each([["the sandbox is off", { fallback: "sandbox_off" }], ["the choice could not be read", { ask_reason: "default_unread" }],
    ["the one that started it is stricter", { own: "full_access", chosen: "ask_risky" }]])(
    "and stays while the mode is not the one chosen: %s", (_, over) => {
      show(pm(over as Partial<ModeState>));
      pass(60_000);
      expect(named()).toBe(true);
    });
});

describe("with the menu open nothing changes width", () => {
  it("the name neither folds away nor comes", () => {
    const next = show(pm());
    fireEvent.click(pill());
    pass(60_000);
    expect(named()).toBe(true);                    // open since before it was due to fold
    fireEvent.click(pill());
    pass(4000);
    expect(named()).toBe(false);
    fireEvent.click(pill());
    next(pm(FULL));                                // changed elsewhere, with the menu open
    pass(100);
    expect(named()).toBe(false);
    fireEvent.click(pill());
    expect(named()).toBe(true);                    // said once the menu is shut
    pass(4000);
    expect(named()).toBe(false);
  });

  it("opening and shutting it without a change says nothing", () => {
    show(pm());
    pass(4000);
    fireEvent.click(pill());
    fireEvent.click(pill());
    expect(named()).toBe(false);
  });
});

it("a side chat, which cannot choose, keeps the name written", () => {
  render(<PermissionModePill bare quiet pm={pm({}, { inherited: true })} />);
  pass(60_000);
  expect(pill()).toHaveTextContent("modes.askRisky");
  expect(pill().querySelector("[data-named='false']")).toBeNull();
});
