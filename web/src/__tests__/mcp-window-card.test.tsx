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
      expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent(
        "Don't ask again in this conversation for \u2068files\u2069’s tools like this");
      expect(screen.getByTestId("action-scope-covers")).toHaveTextContent(
        "Covers every \u2068files\u2069 tool not marked harmless, with any arguments, used yet or not.");
      expect(screen.getByTestId("action-scope-once").parentElement).toHaveTextContent("Just this once");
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
        expect(screen.getByTestId("action-scope-conversation").parentElement, lang).toHaveTextContent(
          String(i18n.t(`kit.scope.${key}`, { server: "\u2068files\u2069" })));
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
    expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent("any of this server’s tools that may delete");
    expect(screen.queryByTestId("action-scope-covers")).toBeNull();
  });
  it("a sub-session's card says it is the sub-session's", () => {
    show({ ...frame, sub_session: true });
    expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent("Don't ask again in this sub-session for");
    expect(screen.getByTestId("action-scope")).not.toHaveTextContent(/conversation/);
  });
  it("a server's name can't change the words around it", () => {
    show({ ...frame, server_name: "{{server}} $t(kit.allow) <b>\u202Ex" });
    const words = screen.getByTestId("action-scope-conversation").parentElement!;
    expect(words).toHaveTextContent("Don't ask again in this conversation for \u2068{{server}} $t(kit.allow) <b>x\u2069’s tools like this");
    expect(words.querySelector("b")).toBeNull();
  });
});

describe("a tool that runs code on the Mac", () => {
  const frame = FRAMES["ask_risky-code"];
  beforeEach(() => place(100));
  it("shows every line of the code as code, draws no choice and sends this time", () => {
    const send = show(frame);
    const code = screen.getByTestId("action-code");
    expect([code.tagName, code.textContent, code.getAttribute("dir"), code.style.unicodeBidi]).toEqual(["PRE", frame.detail, "ltr", "bidi-override"]);
    expect(code.closest("details")).toBeNull();
    expect(screen.getByTestId("action-card")).toHaveTextContent("Let playwright run this code on this Mac, outside Arslan’s sandbox?");
    expect(screen.getByTestId("action-card").dataset.irreversible).toBe("true");
    expect(rows()).toEqual([]);
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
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

/** Where each card's title is on screen: jsdom lays nothing out. The window is 768 px tall. */
let top = 0;
function place(at: number) {
  top = at;
  const real = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return this.tagName === "H3" ? new DOMRect(0, top, 400, 24) : real.call(this);
  });
}

describe("a code card taller than the window", () => {
  const frame = FRAMES["ask_risky-code"];
  let watch: { tell: (ratio: number) => void; el: Element }[] = [];
  const scrolled = vi.fn();
  beforeEach(() => {
    watch = [];
    scrolled.mockReset();
    vi.stubGlobal("IntersectionObserver", class {
      constructor(private cb: (e: object[]) => void) {}
      observe(el: Element) { watch.push({ el, tell: (ratio) => this.cb([{ target: el, intersectionRatio: ratio, isIntersecting: ratio > 0 }]) }); }
      disconnect() {}
    });
    Element.prototype.scrollIntoView = function (this: Element, how?: unknown) { scrolled(this, how); };
    place(-900);
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); delete (Element.prototype as Partial<Element>).scrollIntoView; });
  const allow = () => fireEvent.click(screen.getByTestId("action-allow"));

  it("Allow goes to its top, as often as it is clicked, and answers only once the top is on screen", () => {
    const send = show(frame);
    allow();
    allow();
    expect(send).not.toHaveBeenCalled();
    expect(scrolled.mock.calls).toEqual([1, 2].map(() => [screen.getByTestId("action-card"), { block: "start" }]));
    top = 40;
    allow();
    expect(sent(send)).toEqual([{ type: "confirm_action", call_id: "k", scope: "once" }]);
    expect(scrolled).toHaveBeenCalledTimes(2);
  });
  it.each([[-2, false], [0, true], [744, true], [746, false]])("the whole title must be in the window (its top at %s: %s)", (at, seen) => {
    const send = show(frame);
    top = at;
    allow();
    expect(send).toHaveBeenCalledTimes(seen ? 1 : 0);
  });
  it("the top seen a moment ago is enough, so the code can be read down to Allow; passing by is not", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const send = show(frame);
    const [title] = watch.filter((w) => w.el.tagName === "H3");
    title.tell(1);
    vi.advanceTimersByTime(250);
    title.tell(0);
    vi.advanceTimersByTime(1000);
    allow();
    title.tell(0.5);
    vi.advanceTimersByTime(1000);
    allow();
    expect(send).not.toHaveBeenCalled();
    title.tell(1);
    vi.advanceTimersByTime(300);
    title.tell(0);
    allow();
    expect(send).toHaveBeenCalledTimes(1);
  });
  it("Don’t allow answers at once", () => {
    const send = show(frame);
    fireEvent.click(screen.getByTestId("action-deny"));
    expect(sent(send)).toEqual([{ type: "cancel_action", call_id: "k" }]);
    expect(scrolled).not.toHaveBeenCalled();
  });
  it.each(["ask_risky-isolated", "ask-marked", "ask-ordinary"] as const)("another card (%s) is answered from where it is", (name) => {
    const send = show(FRAMES[name]);
    allow();
    expect(send).toHaveBeenCalledTimes(1);
    expect(scrolled).not.toHaveBeenCalled();
  });
  it("in the floating look its key goes to the top too", () => {
    const onAllow = vi.fn();
    render(<AskCard who="x" title="t" topFirst onAllow={onAllow} onDecline={() => {}} />);
    const press = () => fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    press();
    expect([onAllow.mock.calls.length, scrolled.mock.calls.length]).toEqual([0, 1]);
    top = 40;
    press();
    expect(onAllow).toHaveBeenCalledTimes(1);
  });
});

describe("an ordinary MCP tool's card is as it was", () => {
  it.each(["ask", "ask_risky"] as const)("%s: not red, starts on the conversation, which covers that tool only", (mode) => {
    const send = show(FRAMES[`${mode}-ordinary`]);
    expect(screen.getByTestId("action-card").dataset.irreversible).toBeUndefined();
    expect(rows()).toEqual([["once", false], ["conversation", true]]);
    expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent("any use of this tool, with any arguments");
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
