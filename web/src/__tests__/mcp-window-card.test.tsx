/** The card of an MCP server's tool that may delete or change things, as the Mac window draws it: the real AskSlot, from
 *  the frames the server builds (fixtures/mcp-ask-frames.json, held equal to the server's by
 *  tests/server/test_mcp_destructive_grant.py). It is red and its "how long" rows are on it, the chosen one and what
 *  "In this conversation" covers included, before the click. Every other red card draws none and sends this time only. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import AskSlot from "../components/AskSlot";
import { ANSWER_GUARD_MS, AskCard } from "../components/kit";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import FRAMES from "./fixtures/mcp-ask-frames.json";

const LANGS = ["en", "zh", "ja", "es", "de", "fr"];
let now = 1_800_000_000_000;

beforeEach(async () => {
  await i18n.changeLanguage("en");
  useArslanStore.setState(initialArslanState(), true);
  vi.spyOn(performance, "now").mockImplementation(() => now);
  vi.spyOn(Date, "now").mockImplementation(() => now);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function show(frame: object) {
  const send = vi.fn();
  render(<AskSlot send={send} />);
  act(() => { useArslanStore.getState().handleFrame({ ...frame, call_id: "k" } as never); });
  now += ANSWER_GUARD_MS * 4;                                       // past the moment a card that just came up answers nothing
  return send;
}
const rows = () => (screen.queryAllByRole("radio") as HTMLInputElement[]).map((r) => [r.value, r.checked]);
/** A choice as it is read out: its short name and all it covers. */
const spoken = (scope: string) => screen.getByTestId(`action-scope-${scope}`).getAttribute("aria-label");
const line = () => screen.getByTestId("action-scope-line");
const sent = (send: ReturnType<typeof vi.fn>) => send.mock.calls.map(([f]) => f);
const MODES = [["ask", ["once", "conversation"]], ["ask_risky", ["once", "conversation"]], ["full_access", ["conversation", "once"]]] as const;

describe.each(MODES)("an MCP server's tool that may delete, in %s", (mode, order) => {
  for (const tool of ["marked", "silent"] as const) {
    const frame = FRAMES[`${mode}-${tool}`];

    it(`${tool}: the red card draws its choices, says what the conversation's yes covers, and sends the one ticked`, () => {
      const send = show(frame);
      const card = screen.getByTestId("action-card");
      expect([card.dataset.look, card.dataset.irreversible, card.dataset.risky]).toEqual(["step", "true", "true"]);
      expect(card).toHaveTextContent(tool === "marked" ? "The server says it may change or delete things"
        : "The server doesn’t say whether it changes or deletes things");
      expect(rows()).toEqual(order.map((o, i) => [o, i === 0]));
      const covers = ["Don't ask again in this conversation for \u2068files\u2069’s tools like this",
        "Covers every \u2068files\u2069 tool not marked harmless, with any arguments, used yet or not."];
      for (const words of covers) expect(spoken("conversation")).toContain(words);
      expect(spoken("once")).toBe("Just once. Asks again next time.");
      // What the chosen one covers is on the card, and the red button says which it is.
      if (order[0] === "conversation") for (const words of covers) expect(line()).toHaveTextContent(words);
      else expect(line()).toHaveTextContent("Asks again next time.");
      expect(screen.getByTestId("action-allow")).toHaveTextContent(order[0] === "once" ? "Allow once" : "Allow in this chat");
      fireEvent.click(screen.getByTestId("action-allow"));
      expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: order[0] }]);
    });

    it.each(["once", "conversation"])(`${tool}: picking %s sends it`, (scope) => {
      const send = show(frame);
      fireEvent.click(screen.getByTestId(`action-scope-${scope}`));
      expect(rows().filter(([, on]) => on)).toEqual([[scope, true]]);
      expect(send).not.toHaveBeenCalled();
      fireEvent.click(screen.getByTestId("action-allow"));
      expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope }]);
    });
  }

  it("keeps the rest of a red card: it starts on No, and only a click on the red button allows it", async () => {
    const send = show(FRAMES[`${mode}-marked`]);
    await waitFor(() => expect(screen.getByTestId("action-deny")).toHaveFocus());
    expect(screen.getByTestId("action-allow").className).toContain("danger");
    expect(screen.getByTestId("action-allow")).toHaveTextContent(String(i18n.t("hands.allow")));
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(send).not.toHaveBeenCalled();
  });

  it("says what it covers in every language", async () => {
    for (const lang of LANGS) {
      await i18n.changeLanguage(lang);
      show(FRAMES[`${mode}-marked`]);
      for (const key of ["serverTools", "serverToolsCovers"]) {
        expect(i18n.exists(`kit.scope.${key}`, { lng: lang, fallbackLng: false } as never)).toBe(true);
        expect(spoken("conversation"), lang).toContain(String(i18n.t(`kit.scope.${key}`, { server: "\u2068files\u2069" })));
      }
      cleanup();
      useArslanStore.setState(initialArslanState(), true);
    }
  });
});

describe("the choice the server starts a card on (`preselect`)", () => {
  const frame = FRAMES["ask_risky-isolated"];
  it("a browser of its own starts on the conversation, and the rest of the card is the same", () => {
    const send = show(frame);
    expect(rows()).toEqual([["once", false], ["conversation", true]]);
    expect(screen.getByTestId("action-card").dataset.irreversible).toBe("true");
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "conversation" }]);
  });
  it("this time can still be picked", () => {
    const send = show(frame);
    fireEvent.click(screen.getByTestId("action-scope-once"));
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
  });
  it("goes by the field alone, never by the names on the card", () => {
    show({ ...frame, preselect: undefined });
    expect(rows()).toEqual([["once", true], ["conversation", false]]);
  });
  it.each(["always", "task", "Conversation", true, ["conversation"]])("a value it doesn't know (%s) is none", (preselect) => {
    show({ ...frame, preselect, options: ["once", "conversation", "always"], always_label: "x" });
    expect(rows().filter(([, on]) => on)).toEqual([["once", true]]);
  });
  it("never starts on a choice the card doesn't offer, nor draws rows on another red card", () => {
    const send = show({ ...frame, options: ["once"] });
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
    cleanup();
    useArslanStore.setState(initialArslanState(), true);
    const other = show({ ...frame, kind: "desktop_risky", perm_kind: "app_risky" });
    fireEvent.click(screen.getByTestId("action-allow"));
    expect([undefined, "once"]).toContain(sent(other)[0].scope);
  });
  it("a frame from before both fields is as it was: this time, and what the yes covers is said", () => {
    show({ ...FRAMES["ask-marked"], server_name: undefined });
    expect(rows()).toEqual([["once", true], ["conversation", false]]);
    expect(spoken("conversation")).toContain("any of this server’s tools that may delete");
    expect(screen.queryByTestId("action-scope-covers")).toBeNull();
  });
  it("a sub-session's card says it is the sub-session's", () => {
    show({ ...frame, sub_session: true });
    expect(line()).toHaveTextContent("Don't ask again in this sub-session for");
    expect(spoken("conversation")).not.toMatch(/conversation|this chat/);
    expect(screen.getByTestId("action-allow")).toHaveTextContent("Allow in this sub-session");
  });
  it("a server's name can't change the words around it", () => {
    show({ ...frame, server_name: "{{server}} $t(kit.allow) <b>\u202Ex" });
    const words = line();
    expect(words).toHaveTextContent("Don't ask again in this conversation for \u2068{{server}} $t(kit.allow) <b>x\u2069’s tools like this");
    expect(words.querySelector("b")).toBeNull();
  });
});

describe("a tool that runs code on the Mac", () => {
  const frame = FRAMES["ask_risky-code"];
  beforeEach(() => place(100));
  afterEach(() => { vi.unstubAllGlobals(); delete (Element.prototype as Partial<Element>).scrollIntoView; });
  it("shows every line of the code as code, draws no choice and sends this time", () => {
    const send = show(frame);
    const code = screen.getByTestId("action-code");
    expect([code.tagName, code.textContent, code.getAttribute("dir"), code.style.unicodeBidi]).toEqual(["PRE", frame.detail, "ltr", "bidi-override"]);
    expect(code.closest("details")).toBeNull();
    expect(screen.getByTestId("action-card")).toHaveTextContent("Let playwright run this code on this Mac, outside Arslan’s sandbox?");
    expect(screen.getByTestId("action-card").dataset.irreversible).toBe("true");
    expect(rows()).toEqual([]);
    draw(10);
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
  });
  it("keeps the code's line breaks and cuts nothing, however long", () => {
    const detail = Array.from({ length: 130 }, (_, i) => `  line(${i});`).join("\n");
    show({ ...frame, detail });
    const code = screen.getByTestId("action-code");
    expect(code.textContent).toBe(detail);
    for (let el: HTMLElement | null = code; el && el.getAttribute("role") !== "alertdialog"; el = el.parentElement)
      expect(el.className).not.toMatch(/max-h-|overflow-(hidden|auto|scroll|y)|truncate|line-clamp|\bh-/);
    expect(code.className).toMatch(/\bwhitespace-pre-wrap\b/);
    expect(code.className).toMatch(/\bbreak-all\b/);
  });
  it("is drawn so by the field only", () => {
    show({ ...frame, runs_code: "yes" });
    expect(screen.queryByTestId("action-code")).toBeNull();
  });
  it("the server's other cards say it still asks, in every language, and only where the server has it", async () => {
    for (const lang of LANGS) {
      await i18n.changeLanguage(lang);
      expect(i18n.exists("kit.scope.serverToolsStillAsks", { lng: lang, fallbackLng: false } as never)).toBe(true);
      show(FRAMES["ask_risky-beside-code"]);
      expect(screen.getByTestId("action-scope-covers"), lang).toHaveTextContent(
        String(i18n.t("kit.scope.serverToolsStillAsks", { tool: "\u2068browser_run_code_unsafe\u2069" })));
      cleanup();
      useArslanStore.setState(initialArslanState(), true);
    }
    await i18n.changeLanguage("en");
    show(FRAMES["ask_risky-isolated"]);
    expect(screen.getByTestId("action-scope-covers").textContent).toMatch(/used yet or not\.\s*$/);
  });
});

/** A code card laid out by hand, as jsdom lays nothing out: its title `top` px down a window of 768, its code ending `tall` px below
 *  that, its own edge 13 px above. Scrolling it into view moves it, and a frame is drawn only when a test says so. */
let top = 0, tall = 0, wide = 0;
let frames: FrameRequestCallback[] = [];
const moved = vi.fn();
function place(at: number, height = 200) {
  [top, tall, wide, frames] = [at, height, 400, []];
  moved.mockReset();
  const real = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.tagName === "H3") return new DOMRect(0, top, 400, 24);
    if (this.getAttribute("role") === "alertdialog") return new DOMRect(0, top - 13, 400, tall + 150);
    return this.dataset.part === "detail" ? new DOMRect(0, top + 32, wide, tall - 32) : real.call(this);
  });
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
  vi.stubGlobal("cancelAnimationFrame", () => {});
  Element.prototype.scrollIntoView = function (this: HTMLElement, how?: unknown) {
    expect([this.getAttribute("role"), how]).toEqual(["alertdialog", { block: "start" }]);
    top = 13 + Math.round(parseFloat(this.style.scrollMarginTop || "0"));
    moved(top);
  };
}
function draw(times = 1, each = () => {}) {
  for (let i = 0; i < times; i++) {
    now += 16;
    each();
    for (const cb of frames.splice(0)) cb(now);
  }
}

describe("a script whose sentence names lines", () => {
  const script = (detail: string) => ({ type: "propose_action", kind: "mac_script", perm_kind: "opaque", target: "Notes", detail, title: "t", options: ["once"] });
  afterEach(() => { vi.unstubAllGlobals(); delete (Element.prototype as Partial<Element>).scrollIntoView; });
  const allow = () => fireEvent.click(screen.getByTestId("action-allow"));

  it("taller than the window, a yes waits until all of it has been on screen", () => {
    place(768 - 1200 - 100, 1200);
    const send = show(script(`${"set x to 1\n".repeat(38)}delete y\nend`));
    draw(10);
    allow();
    expect(moved).toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
    draw(10);
    allow();
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
  });

  it("one that names none is answered as before", () => {
    place(768 - 1200 - 100, 1200);
    const send = show(script("set x to 1\nend"));
    draw(10);
    allow();
    expect(sent(send)).toHaveLength(1);
  });
});

describe("a code card taller than the window", () => {
  const frame = FRAMES["ask_risky-code"];
  const END = 768 - 2000 - 100;                                       // where it opens: its end, and its buttons, in view
  beforeEach(() => place(END, 2000));
  afterEach(() => { vi.unstubAllGlobals(); delete (Element.prototype as Partial<Element>).scrollIntoView; });
  const allow = () => fireEvent.click(screen.getByTestId("action-allow"));
  /** Moves the card to `to`, `step` px a frame, each frame with an event of the hand (or with none). */
  const scroll = (to: number, step: number, by?: () => void) => {
    while (top !== to) draw(1, () => { by?.(); top = to < top ? Math.max(to, top - step) : Math.min(to, top + step); });
  };
  const wheel = () => fireEvent.wheel(document.body);
  const key = (key: string, more = {}) => () => fireEvent.keyDown(document.body, { key, ...more });

  it("Allow goes to the first part not yet shown, as often as it takes, and then answers", () => {
    const send = show(frame);
    draw(10);
    allow();
    expect(moved.mock.calls).toEqual([[13]]);                         // its top
    draw(10);
    allow();
    expect(moved.mock.calls.length).toBe(2);
    expect(top).toBeLessThan(-700);                                   // where the first view ended, a line kept
    expect(top).toBeGreaterThan(13 - 768);
    expect(send).not.toHaveBeenCalled();
    draw(10);
    allow();                                                          // the rest was seen when the card opened
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
    expect(moved).toHaveBeenCalledTimes(2);
  });
  it.each([["the wheel or a fling", wheel, 600], ["an arrow key held", key("ArrowDown"), 40], ["the space bar", key(" "), 90]])(
    "read down by %s, it answers", (_, by, step) => {
      const send = show(frame);
      top = 13;
      draw(10);
      scroll(END, step, by);
      allow();
      expect(send).toHaveBeenCalledTimes(1);
      expect(moved).not.toHaveBeenCalled();
    });
  it.each([["the scrollbar or a smooth jump", undefined, 100], ["the End key", key("End"), 100], ["⌘↓", key("ArrowDown", { metaKey: true }), 100],
    ["one jump", undefined, 5000], ["a wheel that skips more than a view", wheel, 900]])("passed over by %s, the middle isn't seen", (_, by, step) => {
    const send = show(frame);
    top = 13;
    draw(10);
    scroll(END, step, by);
    draw(10);
    allow();
    expect(send).not.toHaveBeenCalled();
    expect(top).toBeLessThan(-700);
    expect(top).toBeGreaterThan(13 - 768);
  });
  it.each([["End", key("End")], ["the scrollbar", () => fireEvent.pointerDown(document.body)]])("a jump by %s just after the wheel is still a jump", (_, jump) => {
    const send = show(frame);
    top = 13;
    draw(10);
    wheel();
    jump();
    scroll(END, 300);
    draw(10);
    allow();
    expect(send).not.toHaveBeenCalled();
  });
  it("counts a place only once a frame has drawn it", () => {
    const send = show(frame);
    draw(10);
    for (let i = 0; i < 10; i++) allow();
    expect(send).not.toHaveBeenCalled();
    expect(top).toBe(13);
    draw(10);
    allow();
    draw(10);
    allow();
    expect(send).toHaveBeenCalledTimes(1);
  });
  it("a wheel some time ago doesn't make a later jump count as reading", () => {
    const send = show(frame);
    top = 13;
    draw(10);
    wheel();
    draw(30);
    scroll(END, 100);
    draw(10);
    allow();
    expect(send).not.toHaveBeenCalled();
  });
  it("starts again when the code is laid out anew", () => {
    const send = show(frame);
    top = 13;
    draw(10);
    scroll(END, 300, wheel);
    wide = 300;
    draw(10);
    allow();
    expect(send).not.toHaveBeenCalled();
    expect(top).toBe(13);
  });
  it.each([[-2, false], [0, true], [568, true], [570, false]])("one that fits answers at a click when all of it is in the window (at %s: %s)", (at, seen) => {
    [top, tall] = [at, 200];
    const send = show(frame);
    draw(10);
    allow();
    expect(send).toHaveBeenCalledTimes(seen ? 1 : 0);
  });
  it("drawn at no size, it isn't seen", () => {
    [top, tall] = [100, 200];
    const send = show(frame);
    wide = 0;
    draw(10);
    allow();
    expect(send).not.toHaveBeenCalled();
  });
  it("Don’t allow answers at once", () => {
    const send = show(frame);
    fireEvent.click(screen.getByTestId("action-deny"));
    expect(sent(send)).toEqual([{ type: "cancel_action", call_id: "k" }]);
    expect(moved).not.toHaveBeenCalled();
  });
  it.each(["ask_risky-isolated", "ask-marked", "ask-ordinary"] as const)("another card (%s) is answered from where it is", (name) => {
    const send = show(FRAMES[name]);
    allow();
    expect(send).toHaveBeenCalledTimes(1);
    expect(moved).not.toHaveBeenCalled();
  });
  it.each([["a click", () => fireEvent.click(screen.getByTestId("ask-allow"))],
    ["its key", () => fireEvent.keyDown(window, { key: "Enter", metaKey: true })]])("in the floating look %s goes to the unseen part too", (_, press) => {
    const onAllow = vi.fn();
    render(<AskCard who="x" title="t" detail={<pre>x</pre>} wholeFirst onAllow={onAllow} onDecline={() => {}} />);
    draw(10);
    press();
    expect([onAllow.mock.calls.length, top]).toEqual([0, 13]);
    draw(10);
    press();
    expect([onAllow.mock.calls.length, moved.mock.calls.length]).toEqual([0, 2]);
    draw(10);
    press();
    expect(onAllow).toHaveBeenCalledTimes(1);
  });
});

describe("an ordinary MCP tool's card is as it was", () => {
  it.each(["ask", "ask_risky"] as const)("%s: not red, starts on the conversation, which covers that tool only", (mode) => {
    const send = show(FRAMES[`${mode}-ordinary`]);
    expect(screen.getByTestId("action-card").dataset.irreversible).toBeUndefined();
    expect(rows()).toEqual([["once", false], ["conversation", true]]);
    expect(line()).toHaveTextContent("any use of this tool, with any arguments");
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "conversation" }]);
  });
});

/** The other red cards. Each frame offers more than its card draws, in the order that would widen the yes. */
const WIDE = { options: ["conversation", "task", "once", "always"], always_label: "x" };
const command = (more: object) => ({ type: "propose_run_command", pretty: "rm -rf ~/a", ...WIDE, ...more });
const action = (kind: string, perm_kind: string) => ({ type: "propose_action", kind, perm_kind, target: "Notes", detail: "x", title: "t", ...WIDE });
const RED: [string, object, string][] = [
  ["a delete command", command({ rules: ["delete-outside"], delete_mode: "sandboxed", delete_targets: ["~/a"], perm_kind: "destructive" }), "runcmd-run"],
  ["a paying command", command({ pretty: "pay 10", perm_kind: "money" }), "runcmd-run"],
  ["an AppleScript", action("mac_script", "app_risky"), "action-allow"],
  ["a payment in an app", action("desktop_app", "money"), "action-allow"],
  ["a risky button", action("desktop_risky", "app_risky"), "action-allow"],
  ["a risky button with no permission kind", action("desktop_risky", ""), "action-allow"],
  ["a delete that isn't an MCP server's", action("app", "destructive"), "action-allow"],
  ["a paying MCP tool", action("mcp_tool", "money"), "action-allow"],
];
it.each(["money", "app_risky"])("a red MCP card of a once-only kind (%s) draws no rows even for a frame that lists 'Always' first", (permKind) => {
  const send = show({ ...action("mcp_tool", permKind), options: ["always", "once"] });
  expect(screen.getByTestId("action-card").dataset.irreversible).toBe("true");
  expect(rows()).toEqual([]);
  fireEvent.click(screen.getByTestId("action-allow"));
  for (const frame of sent(send)) expect([undefined, "once"]).toContain(frame.scope);
});

it.each(RED)("%s: red, draws no choices, and its yes is this time only", (_name, frame, allow) => {
  const send = show(frame);
  expect(document.querySelector("[data-irreversible=true]")).not.toBeNull();
  expect(rows()).toEqual([]);
  fireEvent.click(screen.getByTestId(allow));
  // A kind answered once only keeps its first option alone, so it may name none: never a longer one.
  expect(sent(send)).toHaveLength(1);
  expect([undefined, "once"]).toContain(sent(send)[0].scope);
});
