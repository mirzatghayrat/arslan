/**
 * S5a-2: the permission mode pill by the composer, the strip above it (a fallback's banner, Plan's Start), and how
 * the window keeps them current with no pushed event (docs/plans/0164/S5a-permission-modes.md).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: object) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));
const api = vi.hoisted(() => ({ get: vi.fn(), set: vi.fn(), start: vi.fn() }));
vi.mock("../api/permissionMode", () => ({ permissionModeApi: api }));
vi.mock("../api/client", () => ({ api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn() } }));

import OrchestratorChat from "../components/OrchestratorChat";
import type { Message } from "../types";
import { DEFAULT_SETTINGS } from "../data";

import PermissionModePill from "../components/modes/PermissionModePill";
import ModeStrip from "../components/modes/ModeStrip";
import { usePermissionMode } from "../components/modes/usePermissionMode";
import type { ModeState } from "../api/permissionMode";
import { useArslanStore } from "../stores/arslanStore";
import { useSettingsStore } from "../stores/settingsStore";
import type { AppSettings } from "../api/client.types";

const state = (over: Partial<ModeState> = {}): ModeState =>
  ({ own: null, chosen: "ask_risky", mode: "ask_risky", fallback: "", previous: null, ...over });

function Harness({ id }: { id: string }) {
  const pm = usePermissionMode(id);
  return <><ModeStrip pm={pm} /><PermissionModePill pm={pm} /></>;
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

const pill = () => screen.getByTestId("permission-mode-pill");
const open = () => fireEvent.click(pill());
const rows = () => screen.getAllByRole("menuitemradio");
// A row's name (its description sits behind an info button now, owner request 12-14), read the way a screen reader does.
const label = (r: HTMLElement) => r.getAttribute("aria-labelledby")!.split(" ")
  .map((id) => document.getElementById(id)!.textContent).join(" ");

beforeEach(() => {
  api.get.mockReset(); api.set.mockReset(); api.start.mockReset();
  useSettingsStore.setState({ settings: { default_permission_mode: "ask" } as AppSettings });
  useArslanStore.setState({ streaming: false });
});

describe("the pill", () => {
  it("shows the conversation's mode; the menu has three modes in order, Current on the chosen one, and the footnote", async () => {
    api.get.mockResolvedValue(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    expect(api.get).toHaveBeenCalledWith("conv-1");
    open();
    expect(rows().map(label)).toEqual(["modes.plan", "modes.askRisky modes.current", "modes.fullAccess"]);
    const checked = rows().filter((r) => r.getAttribute("aria-checked") === "true");
    expect(checked).toHaveLength(1);
    expect(label(checked[0])).toBe("modes.askRisky modes.current");
    expect(screen.getByRole("menu").textContent).toContain("modes.footnote");
    expect(screen.queryByTestId("permission-mode-narrowed")).toBeNull();
  });

  it("picking a mode shows what the server stored, not a guess", async () => {
    api.get.mockResolvedValue(state());
    api.set.mockResolvedValue(state({ own: "ask", chosen: "ask", mode: "ask" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    open();
    fireEvent.click(rows().find((r) => label(r) === "modes.fullAccess")!);
    expect(api.set).toHaveBeenCalledWith("conv-1", "full_access");
    await waitFor(() => expect(pill().textContent).toContain("modes.ask"));
    expect(pill().textContent).not.toContain("modes.fullAccess");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("a failed change keeps the old mode and says so", async () => {
    api.get.mockResolvedValue(state());
    api.set.mockRejectedValue(new Error("offline"));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    open();
    fireEvent.click(rows()[0]);
    expect(api.set).toHaveBeenCalledWith("conv-1", "plan");
    expect(await screen.findByRole("alert")).toHaveTextContent("modes.saveFailed");
    expect(pill().textContent).toContain("modes.askRisky");
  });

  it("the open menu closes when the line under its rows comes (it moves them)", async () => {
    const saved = deferred<ModeState>();
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan" }));
    api.set.mockReturnValue(saved.promise);
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toBe("modes.plan"));
    open();
    fireEvent.click(rows()[2]);
    open();
    expect(rows()).toHaveLength(3);
    await act(async () => { saved.resolve(state({ own: "full_access" })); });       // its parent holds it to ask_risky
    expect(screen.queryByRole("menu")).toBeNull();
    open();
    expect(screen.getByTestId("permission-mode-narrowed")).toBeTruthy();
  });

  it("a sub-session narrowed by its parent says so under the menu (Q4)", async () => {
    api.get.mockResolvedValue(state({ own: "full_access", chosen: "ask", mode: "ask" }));
    render(<Harness id="conv-1" />);
    // Not the label: the default is "ask" here, so it reads the same before the server answers, and a menu opened
    // before the narrowed answer closes when it comes.
    await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
    expect(pill().textContent).toBe("modes.ask");
    open();
    expect(screen.getByTestId("permission-mode-narrowed").textContent).toBe("modes.narrowed");
  });

  it("a side chat shows its parent's mode read-only: no menu, no pick, never a PUT or a Start", async () => {
    api.get.mockResolvedValue(state({ chosen: "plan", mode: "plan" }));
    render(<Harness id="side-0a1b2c3d" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.plan"));
    expect(api.get).toHaveBeenCalledWith("side-0a1b2c3d");
    expect(pill().getAttribute("aria-haspopup")).toBeNull();
    expect(screen.getByTestId("permission-mode-inherited").textContent).toBe("modes.inherited");
    fireEvent.click(pill());
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.queryByTestId("mode-start")).toBeNull();
    expect(api.set).not.toHaveBeenCalled();
    expect(api.start).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("every control is at least 44px tall", async () => {
    api.get.mockResolvedValue(state({ chosen: "plan", mode: "plan" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-start")).toBeTruthy());
    open();
    for (const el of [pill(), ...rows(), screen.getByTestId("mode-start")]) {
      expect(el.className).toMatch(/min-h-\[44px\]|h-11/);
    }
  });
});

// "Ask every step" isn't a choice; the server keeps it and it can still apply, so it is named, never listed.
describe("Ask every step, the mode in force", () => {
  const asks = { chosen: "ask", mode: "ask" } as const;

  it.each([["this conversation's own", "ask"], ["the stored default", null]] as const)(
    "%s: named on the button and not listed, with no 'for now' and no banner", async (_, own) => {
      api.get.mockResolvedValue(state({ ...asks, own, ask_reason: "" }));
      render(<Harness id="conv-1" />);
      await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
      expect(pill().textContent).toBe("modes.ask");
      expect(screen.queryByTestId("mode-fallback")).toBeNull();
      open();
      expect(rows().map(label)).toEqual(["modes.plan", "modes.askRisky", "modes.fullAccess"]);
      expect(rows().filter((r) => r.getAttribute("aria-checked") === "true")).toEqual([]);
    });

  it("looking never changes it: opening, every arrow key, Escape and a settings change send nothing", async () => {
    api.get.mockResolvedValue(state({ ...asks, own: "ask" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
    open();
    for (const key of ["ArrowDown", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowUp", "End", "Home"]) {
      fireEvent.keyDown(document.activeElement!, { key });
    }
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    open();
    act(() => useSettingsStore.setState({ settings: { default_permission_mode: "full_access" } as AppSettings }));
    await waitFor(() => expect(api.get.mock.calls.length).toBeGreaterThan(1));
    expect(api.set).not.toHaveBeenCalled();
    expect(api.start).not.toHaveBeenCalled();
    expect(pill().textContent).toBe("modes.ask");
  });

  it("another mode is picked from the menu", async () => {
    api.get.mockResolvedValue(state({ ...asks, own: "ask" }));
    api.set.mockResolvedValue(state({ own: "ask_risky" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
    open();
    fireEvent.click(rows()[1]);
    await waitFor(() => expect(pill().textContent).toBe("modes.askRisky"));
    expect(api.set).toHaveBeenCalledWith("conv-1", "ask_risky");
    open();
    expect(rows().map(label)).toEqual(["modes.plan", "modes.askRisky modes.current", "modes.fullAccess"]);
  });

  // Review of #1420: the menu is anchored at its bottom, so a row added or removed while it is open moved Full access
  // (which has no confirmation) under a press aimed at another row.
  it("an answer that arrives while the menu is open moves no row (a change being saved)", async () => {
    const saved = deferred<ModeState>();
    api.get.mockResolvedValue(state({ ...asks, own: "ask" }));
    api.set.mockReturnValue(saved.promise);
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
    open();
    fireEvent.click(rows()[1]);
    open();
    const before = rows();
    expect(before).toHaveLength(3);
    await act(async () => { saved.resolve(state({ own: "ask_risky" })); });
    expect(pill().textContent).toBe("modes.askRisky");
    expect(rows()).toEqual(before);
    expect(api.set).toHaveBeenCalledTimes(1);
  });

  it("an answer that arrives while the menu is open moves no row (opened before the first answer)", async () => {
    const first = deferred<ModeState>();
    useSettingsStore.setState({ settings: { default_permission_mode: "ask_risky" } as AppSettings });
    api.get.mockReturnValue(first.promise);
    render(<Harness id="conv-1" />);
    open();
    const before = rows();
    expect(before).toHaveLength(3);
    await act(async () => { first.resolve(state({ ...asks, own: "ask" })); });
    expect(pill().textContent).toBe("modes.ask");
    expect(rows()).toEqual(before);
  });

  it("a change that fails leaves it in force", async () => {
    api.get.mockResolvedValue(state({ ...asks, own: "ask" }));
    api.set.mockRejectedValue(new Error("offline"));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().className).not.toContain("opacity-60"));
    open();
    fireEvent.click(rows()[1]);
    await screen.findByRole("alert");
    expect(pill().textContent).toBe("modes.ask");
    open();
    expect(rows()).toHaveLength(3);
  });

  it("Plan's Start names it when it was the mode before plan", async () => {
    useSettingsStore.setState({ settings: { default_permission_mode: "full_access" } as AppSettings });
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan", previous: "ask" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-starts-in").textContent).toContain("\"modes.ask\""));
    open();
    expect(rows()).toHaveLength(3);
  });
});

describe("Ask every step that nobody chose", () => {
  it.each([
    ["default_unread", "modes.reasonDefaultUnread", null],
    ["chain_unread", "modes.reasonChainUnread", null],
    ["chain_unread", "modes.reasonChainUnread", "full_access"],
  ] as const)("%s: 'for now', why above the composer, and never an item to pick (%s, own %s)",
    async (ask_reason, reason, own) => {
      api.get.mockResolvedValue(state({ chosen: "ask", mode: "ask", own, ask_reason }));
      render(<Harness id="conv-1" />);
      await waitFor(() => expect(pill().textContent).toBe("modes.askForNow"));
      expect(screen.getByTestId("mode-fallback").textContent).toContain("modes.unreadBanner");
      expect(screen.getByTestId("mode-fallback").textContent).toContain(reason);
      open();
      expect(rows().map(label)).toEqual(["modes.plan", "modes.askRisky", "modes.fullAccess"]);
      expect(screen.queryByTestId("permission-mode-narrowed")).toBeNull();
    });

  it("a side chat says why too, with no menu", async () => {
    api.get.mockResolvedValue(state({ chosen: "ask", mode: "ask", ask_reason: "chain_unread" }));
    render(<Harness id="side-0a1b2c3d" />);
    await waitFor(() => expect(pill().textContent).toBe("modes.askForNow"));
    expect(screen.getByTestId("mode-fallback").textContent).toContain("modes.reasonChainUnread");
    expect(pill().getAttribute("aria-haspopup")).toBeNull();
  });
});

describe("the icons", () => {
  // The first svg of an element, as its shape: lucide writes the icon's name into the class.
  const shape = (el: Element) => /lucide-([a-z-]+)/.exec(el.querySelector("svg")!.getAttribute("class")!)![1];
  const red = (el: Element) => el.querySelector("svg")!.classList.contains("text-danger");

  it.each([
    ["plan", "list", false], ["ask_risky", "shield-check", false],
    ["full_access", "zap", true], ["ask", "hand", false],
  ] as const)("%s has a shape of its own on the closed button", async (mode, icon, isRed) => {
    api.get.mockResolvedValue(state({ own: mode, chosen: mode, mode }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(shape(pill())).toBe(icon));
    expect(red(pill())).toBe(isRed);
  });

  it("the menu shows the same shapes, and only Full access is red", async () => {
    api.get.mockResolvedValue(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    open();
    const lines = rows().map((r) => r.parentElement!);
    expect(lines.map(shape)).toEqual(["list", "shield-check", "zap"]);
    expect(lines.map(red)).toEqual([false, false, true]);
  });

  it("asking for now has the shape of what applies, not of the mode chosen", async () => {
    api.get.mockResolvedValue(state({ chosen: "full_access", mode: "ask", fallback: "sandbox_off" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askForNow"));
    expect(shape(pill())).toBe("hand");
    expect(red(pill())).toBe(false);
  });
});

it("the mode's name is always written out, never only on hover", async () => {
  api.get.mockResolvedValue(state());
  render(<Harness id="conv-1" />);
  await waitFor(() => expect(pill().textContent).toBe("modes.askRisky"));
  expect(pill().querySelector(".truncate")!.className.split(" ")).not.toContain("hidden");
});

describe("the fallback", () => {
  it.each([
    ["sandbox_off", "modes.reasonSandboxOff"],
    ["home_folder", "modes.reasonHomeFolder"],
  ] as const)("%s: the pill says 'for now' and the banner names why", async (fallback, reason) => {
    api.get.mockResolvedValue(state({ mode: "ask", fallback }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askForNow"));
    expect(screen.getByTestId("mode-fallback").textContent).toContain(reason);
    open();
    const checked = rows().filter((r) => r.getAttribute("aria-checked") === "true");
    expect(checked.map(label)).toEqual(["modes.askRisky modes.current"]);
  });

  it("no fallback, no banner", async () => {
    api.get.mockResolvedValue(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    expect(screen.queryByTestId("mode-fallback")).toBeNull();
    expect(screen.queryByTestId("mode-undo-off")).toBeNull();
  });

  // #1266 row 3: undo that can't save the folder is one notice, and the mode stays as chosen (no "for now")
  it.each(["ask_risky", "full_access"] as const)("%s with undo off: the mode stands and one notice says so",
    async (mode) => {
      api.get.mockResolvedValue(state({ chosen: mode, mode, undo_off: true }));
      render(<Harness id="conv-1" />);
      await waitFor(() => expect(screen.getByTestId("mode-undo-off").textContent).toContain("modes.undoOffBanner"));
      expect(pill().textContent).not.toContain("modes.askForNow");
      expect(screen.queryByTestId("mode-fallback")).toBeNull();
    });

  it.each(["plan", "ask"] as const)("%s shows no undo notice", async (mode) => {
    api.get.mockResolvedValue(state({ chosen: mode, mode, undo_off: true }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByTestId("mode-undo-off")).toBeNull();
  });
});

// #1266 (audit P2 on #1270): the server says mid-turn, before the change, that undo is off; the notice shows then,
// not when the turn ends.
describe("undo off, pushed mid-turn", () => {
  it("shows the notice while the turn is still going, before any new answer to the mode GET", async () => {
    api.get.mockResolvedValueOnce(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    const later = deferred<ModeState>();
    api.get.mockReturnValue(later.promise);                   // the asked-again GET never answers in this test
    act(() => { useArslanStore.setState({ streaming: true }); });
    act(() => { useArslanStore.getState().handleFrame({ type: "permission_mode_changed", undo_off: true }); });
    expect(screen.getByTestId("mode-undo-off").textContent).toContain("modes.undoOffBanner");
    expect(useArslanStore.getState().streaming).toBe(true);
  });

  it("and takes it away when undo is back", async () => {
    api.get.mockResolvedValueOnce(state({ undo_off: true }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-undo-off")).toBeTruthy());
    api.get.mockReturnValue(deferred<ModeState>().promise);
    act(() => { useArslanStore.getState().handleFrame({ type: "permission_mode_changed", undo_off: false }); });
    expect(screen.queryByTestId("mode-undo-off")).toBeNull();
  });

  it("asks the server again after the push", async () => {
    api.get.mockResolvedValue(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1));
    act(() => { useArslanStore.getState().handleFrame({ type: "permission_mode_changed", undo_off: true }); });
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });
});

describe("Plan's Start", () => {
  it("names the default when there was no mode before plan", async () => {
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-starts-in").textContent).toContain("modes.ask\""));
  });

  it("names the mode before plan, and Start goes back to it", async () => {
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan", previous: "ask_risky" }));
    api.start.mockResolvedValue(state({ own: "ask_risky" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-starts-in").textContent).toContain("modes.askRisky"));
    fireEvent.click(screen.getByTestId("mode-start"));
    expect(api.start).toHaveBeenCalledWith("conv-1");
    await waitFor(() => expect(screen.queryByTestId("mode-start")).toBeNull());
    expect(pill().textContent).toContain("modes.askRisky");
  });

  it("a 409 (already started elsewhere) asks again, with no error", async () => {
    api.get.mockResolvedValueOnce(state({ own: "plan", chosen: "plan", mode: "plan" }))
      .mockResolvedValue(state({ own: "ask" , chosen: "ask", mode: "ask" }));
    api.start.mockRejectedValue(Object.assign(new Error("not_in_plan"), { status: 409 }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-start")).toBeTruthy());
    fireEvent.click(screen.getByTestId("mode-start"));
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId("mode-start")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("in the chat", () => {
  const history: Message[] = [
    { id: "m1", sender: "arslan", senderName: "Arslan", senderAvatar: "🦁", text: "hi", timestamp: "10:00" }];
  const chat = (chatHistory: Message[]) => render(<OrchestratorChat chatHistory={chatHistory} setChatHistory={vi.fn()}
    onSendMessage={vi.fn()} spawns={[]} currentStyle="linear" setCurrentStyle={vi.fn()} activeThread={null}
    conversationId="conv-1" />);

  it("the thread composer has the pill and Plan's Start above it; the old posture line is gone", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan" }));
    chat(history);
    await waitFor(() => expect(screen.getByTestId("mode-start")).toBeTruthy());
    expect(screen.getByTestId("composer-input-tools").contains(pill())).toBe(true);
    expect(screen.queryByTestId("execution-options")).toBeNull();
  });

  it("a new conversation says why its mode is only for now, and shows no other notice", async () => {
    api.get.mockResolvedValue(state({ chosen: "ask", mode: "ask", ask_reason: "default_unread" }));
    const view = chat([]);
    await waitFor(() => expect(screen.getByTestId("mode-fallback").textContent).toContain("modes.reasonDefaultUnread"));
    view.unmount();
    api.get.mockResolvedValue(state({ mode: "ask", fallback: "sandbox_off" }));
    const fallback = chat([]);
    await waitFor(() => expect(screen.getByTestId("mode-fallback").textContent).toContain("modes.reasonSandboxOff"));
    fallback.unmount();
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan" }));
    chat([]);
    await waitFor(() => expect(pill().textContent).toBe("modes.plan"));
    expect(screen.queryByTestId("mode-start")).toBeNull();
    expect(screen.queryByTestId("mode-fallback")).toBeNull();
  });

  it.each([["goes", true], ["comes", false]] as const)(
    "the open menu closes when the reason above a new conversation's composer %s (it moves the composer)", async (_, before) => {
      const saved = deferred<ModeState>();
      const unread = state({ chosen: "ask", mode: "ask", ask_reason: "default_unread" });
      const plan = state({ own: "plan", chosen: "plan", mode: "plan" });
      api.get.mockResolvedValue(before ? unread : plan);
      api.set.mockReturnValue(saved.promise);
      chat([]);
      await waitFor(() => expect(pill().textContent).toBe(before ? "modes.askForNow" : "modes.plan"));
      open();
      fireEvent.click(rows()[before ? 0 : 1]);
      open();
      expect(rows()).toHaveLength(3);
      await act(async () => {
        saved.resolve(before ? plan : state({ own: "ask_risky", mode: "ask", fallback: "sandbox_off" }));
      });
      expect(screen.queryByRole("menu")).toBeNull();
      expect(!!screen.queryByTestId("mode-fallback")).toBe(!before);
    });

  it("the window starts strict (ask every step) until the server says what the default is", () => {
    expect(DEFAULT_SETTINGS.defaultPermissionMode).toBe("ask");
  });

  it("the empty conversation's composer has the pill only", async () => {
    api.get.mockResolvedValue(state({ own: "plan", chosen: "plan", mode: "plan" }));
    chat([]);
    await waitFor(() => expect(pill().textContent).toContain("modes.plan"));
    expect(screen.queryByTestId("mode-start")).toBeNull();
  });
});

describe("keeping it current", () => {
  it("a late answer for the last conversation never shows in the next one", async () => {
    const one = deferred<ModeState>();
    api.get.mockImplementation((id: string) => id === "conv-1" ? one.promise
      : Promise.resolve(state({ own: "ask", chosen: "ask", mode: "ask" })));
    const view = render(<Harness id="conv-1" />);
    view.rerender(<Harness id="conv-2" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.ask"));
    await act(async () => { one.resolve(state({ own: "full_access", chosen: "full_access", mode: "full_access" })); });
    expect(pill().textContent).not.toContain("modes.fullAccess");
  });

  it("a late PUT for the last conversation never shows in the next one, nor drops its answer", async () => {
    const put = deferred<ModeState>();
    const two = deferred<ModeState>();
    api.get.mockImplementation((id: string) => id === "conv-1" ? Promise.resolve(state()) : two.promise);
    api.set.mockReturnValue(put.promise);
    const view = render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    open();
    fireEvent.click(rows().find((r) => label(r) === "modes.fullAccess")!);
    expect(api.set).toHaveBeenCalledWith("conv-1", "full_access");
    view.rerender(<Harness id="conv-2" />);
    await act(async () => { put.resolve(state({ own: "full_access", chosen: "full_access", mode: "full_access" })); });
    expect(pill().textContent).not.toContain("modes.fullAccess");
    await act(async () => { two.resolve(state({ own: "plan", chosen: "plan", mode: "plan" })); });
    expect(pill().textContent).toContain("modes.plan");               // conv-2's own answer, not dropped
  });

  it("a late Start for the last conversation never shows in the next one, nor drops its answer", async () => {
    const post = deferred<ModeState>();
    const two = deferred<ModeState>();
    api.get.mockImplementation((id: string) => id === "conv-1"
      ? Promise.resolve(state({ own: "plan", chosen: "plan", mode: "plan" })) : two.promise);
    api.start.mockReturnValue(post.promise);
    const view = render(<Harness id="conv-1" />);
    await waitFor(() => expect(screen.getByTestId("mode-start")).toBeTruthy());
    fireEvent.click(screen.getByTestId("mode-start"));
    view.rerender(<Harness id="conv-2" />);
    await act(async () => { post.resolve(state({ own: "full_access", chosen: "full_access", mode: "full_access" })); });
    expect(pill().textContent).not.toContain("modes.fullAccess");
    await act(async () => { two.resolve(state({ own: "ask", chosen: "ask", mode: "ask" })); });
    expect(pill().textContent).toContain("modes.ask");
    expect(pill().className).not.toContain("opacity-60");            // conv-2's own answer, not dropped
  });

  it("the first render after a switch already shows the default, dimmed", () => {
    api.get.mockResolvedValueOnce(state({ own: "full_access", chosen: "full_access", mode: "full_access" }))
      .mockReturnValue(new Promise(() => {}));
    const seen: (ModeState | null)[] = [];
    function Probe({ id }: { id: string }) { const pm = usePermissionMode(id); seen.push(pm.state); return null; }
    const view = render(<Probe id="conv-1" />);
    return waitFor(() => expect(seen.at(-1)?.chosen).toBe("full_access")).then(() => {
      const before = seen.length;
      view.rerender(<Probe id="conv-2" />);
      expect(seen.slice(before)).toEqual(seen.slice(before).map(() => null));
    });
  });

  it("switching conversations never shows the last one's mode while the next loads", async () => {
    api.get.mockResolvedValueOnce(state({ own: "full_access", chosen: "full_access", mode: "full_access" }))
      .mockReturnValue(new Promise(() => {}));
    const view = render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.fullAccess"));
    view.rerender(<Harness id="conv-2" />);
    expect(pill().textContent).not.toContain("modes.fullAccess");
    expect(pill().textContent).toContain("modes.ask");          // the default, dimmed, until it answers
  });

  it("asks again when a turn ends, and a fallback found then shows", async () => {
    api.get.mockResolvedValueOnce(state()).mockResolvedValue(state({ mode: "ask", fallback: "sandbox_off" }));
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(pill().textContent).toContain("modes.askRisky"));
    act(() => useArslanStore.setState({ streaming: true }));
    expect(api.get).toHaveBeenCalledTimes(1);
    act(() => useArslanStore.setState({ streaming: false }));
    await waitFor(() => expect(screen.getByTestId("mode-fallback")).toBeTruthy());
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it("asks again when the sandbox setting changes", async () => {
    api.get.mockResolvedValue(state());
    render(<Harness id="conv-1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1));
    act(() => useSettingsStore.setState({
      settings: { default_permission_mode: "ask", terminal_sandbox_enabled: false } as AppSettings }));
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });
});
