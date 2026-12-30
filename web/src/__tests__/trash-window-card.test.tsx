/** The delete tool's card, as the Mac window draws it: the real AskSlot, from the frames the server builds
 *  (fixtures/trash-ask-frames.json, held equal to the server's by tests/server/test_move_to_trash_card.py). What it shows is
 *  exactly what a yes moves: every item, none folded, and no yes before all of it was on screen. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import AskSlot from "../components/AskSlot";
import { ANSWER_GUARD_MS } from "../components/kit";
import { askKind, askLine, heldNoteKey } from "../island/islandAsk";
import type { PendingCard } from "../island/feed";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import FRAMES from "./fixtures/trash-ask-frames.json";

const LANGS = ["en", "zh", "ja", "es", "de", "fr"];
let now = 1_800_000_000_000;
let frames: FrameRequestCallback[] = [];

const real = HTMLElement.prototype.getBoundingClientRect;
/** jsdom lays nothing out: the card's title is at `top` in a window of 768, and its list ends `tall` below that. */
function place(top: number, tall: number) {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.tagName === "H3") return new DOMRect(0, top, 400, 24);
    if (this.getAttribute("role") === "alertdialog") return new DOMRect(0, top - 13, 400, tall + 150);
    return this.dataset.part === "detail" ? new DOMRect(0, top + 32, 400, tall - 32) : real.call(this);
  });
}
function draw(times = 10) {
  for (let i = 0; i < times; i++) { now += 16; for (const cb of frames.splice(0)) cb(now); }
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
  useArslanStore.setState(initialArslanState(), true);
  frames = [];
  vi.spyOn(performance, "now").mockImplementation(() => now);
  vi.spyOn(Date, "now").mockImplementation(() => now);
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
  vi.stubGlobal("cancelAnimationFrame", () => {});
  Element.prototype.scrollIntoView = () => {};
  place(100, 300);
});
afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals();
  delete (Element.prototype as Partial<Element>).scrollIntoView;
});

function show(frame: object) {
  const send = vi.fn();
  render(<AskSlot send={send} />);
  act(() => { useArslanStore.getState().handleFrame({ ...frame, call_id: "k" } as never); });
  now += ANSWER_GUARD_MS * 4;
  return send;
}
const lines = () => Array.from(screen.getByTestId("action-items").children, (li) => li.textContent);
const allow = () => fireEvent.click(screen.getByTestId("action-allow"));

describe.each(["en", "zh"] as const)("in %s", (lang) => {
  beforeEach(() => i18n.changeLanguage(lang));
  it.each([3, 60])("%s items: each with its size, date and whole path, in the server's order", (count) => {
    const frame = FRAMES[`${lang}-${count as 3 | 60}`];
    show(frame);
    expect(lines()).toEqual(frame.items.map((i, n) => `${i.size}${i.date}${i.path}${n ? "" : i18n.t("hands.trash.changing")}`));
    expect(lines()).toHaveLength(count);
    const list = screen.getByTestId("action-items"), around: HTMLElement[] = [];
    for (let el = list; el.getAttribute("role") !== "alertdialog"; el = el.parentElement!) around.push(el);
    for (const el of [...around, ...Array.from(list.querySelectorAll<HTMLElement>("*"))]) {
      expect(el.className).not.toMatch(/max-h-|overflow-(hidden|auto|scroll|[xy]-)|truncate|line-clamp|(^|\s)h-/);
      expect(el.tagName).not.toBe("DETAILS");
    }
  });
  it("says what it does in the agreed words, and isn't a red card", () => {
    show(FRAMES[`${lang}-3`]);
    const card = screen.getByTestId("action-card");
    const [title, line, yes, may] = lang === "en"
      ? ["Move 3 items (3.4 GB) to the Trash?", "Everything goes to the Trash, nothing is deleted for good. You can drag it back out.", "Move to Trash",
        "may still change; whatever is in it when you say yes goes"]
      : ["把 3 项（3.4 GB）移到废纸篓？", "都会进废纸篓，不会直接删掉，需要时可以拖出来。", "移到废纸篓", "内容可能还在变，点同意时里面有什么就移走什么"];
    for (const words of [title, line, may, FRAMES[`${lang}-3`].why]) expect(card).toHaveTextContent(words);
    expect(screen.getByTestId("action-allow")).toHaveTextContent(yes);
    expect([card.dataset.risky, card.dataset.irreversible]).toEqual(["false", undefined]);
    expect(screen.queryAllByRole("radio")).toEqual([]);
  });
});

it.each([["en-git", "May hold settings that other programs run. Move 1 item (4.2 MB) to the Trash?"],
  ["zh-git", "里面可能有别的程序会执行的设置。把 1 项（4.2 MB）移到废纸篓？"]] as const)(
  "%s: what other programs run is the first thing its title says", (key, title) => {
    show(FRAMES[key]);
    expect(screen.getByTestId("action-title")).toHaveTextContent(title);
    expect(screen.getByTestId("action-card").dataset.risky).toBe("false");
  });

it("a yes is sent for this time only, a no with its note", () => {
  const send = show(FRAMES["en-3"]);
  draw();
  allow();
  expect(send.mock.calls).toEqual([[{ type: "confirm_action", call_id: "k", scope: "once" }]]);
  cleanup();
  useArslanStore.setState(initialArslanState(), true);
  const no = show(FRAMES["en-60"]);
  fireEvent.click(screen.getByTestId("action-deny"));                  // at once, whatever is on screen
  expect(no.mock.calls).toEqual([[{ type: "cancel_action", call_id: "k" }]]);
});

it("taller than the window, neither Allow nor its key answers before all of it was on screen", () => {
  place(768 - 2000 - 100, 2000);
  const send = show(FRAMES["en-60"]);
  draw();
  allow();
  fireEvent.keyDown(window, { key: "Enter", metaKey: true });
  expect(send).not.toHaveBeenCalled();
  for (const top of [13, -600]) { place(top, 2000); draw(); }
  allow();
  expect(send).toHaveBeenCalledTimes(1);
});

it.each([["no list", undefined], ["an empty one", []], ["a line it can't draw", [...FRAMES["en-3"].items, { path: "~/x" }]]])(
  "with %s it offers no yes", (_, items) => {
    const send = show({ ...FRAMES["en-3"], items });
    draw();
    expect(screen.getByTestId("action-allow")).toBeDisabled();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(send).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("action-deny"));
    expect(send).toHaveBeenCalledTimes(1);
  });

it("says where part of a folder can't be read, and only there", () => {
  const [first, second, third] = FRAMES["en-3"].items;
  show({ ...FRAMES["en-3"], items: [first, { ...second, unread: true }, third] });
  expect(lines().map((l) => l?.includes("part of it can't be read"))).toEqual([false, true, false]);
});

it("a name written right to left stays between its own slashes", () => {
  show({ ...FRAMES["en-3"], items: [{ size: "1 KB", date: "2026-01-01", path: "~/אבג/12/דהו.txt" }] });
  expect(Array.from(screen.getByTestId("action-items").querySelectorAll("bdi"), (b) => b.textContent)).toEqual(["~", "אבג", "12", "דהו.txt"]);
});

it("has its words in every language", () => {
  for (const lng of LANGS) for (const key of ["title.trash", "scope.trash", "trash.allow", "trash.changing", "trash.unread"])
    expect(i18n.exists(`hands.${key}`, { lng, fallbackLng: false } as never), `${lng} ${key}`).toBe(true);
});

it("the island says the card's sentence, not its list, and doesn't call it a payment or a send", () => {
  const { items: _items, ...frame } = FRAMES["en-3"];
  const card = { call_id: "k", conversation_id: "c", frame, opened_at: 0, expires_at: 1, island_ok: false } as unknown as PendingCard;
  expect([askKind(card), askLine(card), heldNoteKey(card)]).toEqual(["trash", "Move 3 items (3.4 GB) to the Trash?", "heldGeneric"]);
});
