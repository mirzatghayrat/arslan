import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }) }));
import ReplyFooter from "../components/reply/ReplyFooter";
import ProcessList, { Timeline } from "../components/reply/ProcessList";
import StepBox from "../components/reply/StepBox";
import type { ProcessEntry } from "../lib/process";
import { useCardRecords, type CardRecord } from "../stores/cardRecords";

/** A long list of steps is read in a box of about six rows; a list with a card that waits is never in a small box. */
const step = (n: number, extra: Partial<ProcessEntry> = {}): ProcessEntry => ({ kind: "tool", tool: "run_command", status: "ok", call: n,
  argsSummary: JSON.stringify({ command: `echo ${n}` }), detail: { view: "command", command: `echo ${n}`, exit_code: 0 }, ...extra });
const many = (n: number) => Array.from({ length: n }, (_, i) => step(i + 1));
const box = () => screen.getByTestId("step-scroll");

/** jsdom has no layout: 32 px per row, a box as high as its max-height allows. */
let rows = 0;
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(() => rows * 32);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return Math.min(rows * 32, parseInt(this.style.maxHeight || "9999", 10));
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); useCardRecords.setState({ records: {} }); });

const waiting = (stepKey: string, extra: Partial<CardRecord> = {}) =>
  useCardRecords.setState({ records: { c1: { callId: "c1", seq: 1, stepKey, placedAt: "step", ...extra } as CardRecord } });

describe("the box of a long list", () => {
  it("scrolls inside, can be reached by keyboard, is named, and fades where there is more", () => {
    rows = 14;
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    expect(screen.getAllByTestId("process-step")).toHaveLength(14);      // every step is there
    expect(parseInt(box().style.maxHeight, 10)).toBeLessThan(14 * 32);
    expect(box()).toHaveAttribute("tabindex", "0");
    expect(box()).toHaveAttribute("aria-label", "process.viewProcess");
  });

  it("a short list is only framed: no fade and no stop for the keyboard", () => {
    rows = 3;
    render(<Timeline boxed runKey="7" entries={many(3)} />);
    expect(box()).not.toHaveAttribute("tabindex");
    expect(screen.getByTestId("step-frame")).toBeInTheDocument();
  });

  it("an opened step gets more room", () => {
    rows = 14;
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    const before = parseInt(box().style.maxHeight, 10);
    fireEvent.click(screen.getAllByTestId("process-step")[0].querySelector("button")!);
    expect(parseInt(box().style.maxHeight, 10)).toBeGreaterThan(before);
  });

  it("a running turn's list stays at the newest step, unless the reader scrolled up", () => {
    rows = 10;
    const { rerender } = render(<Timeline boxed follow runKey="7" entries={many(10)} />);
    expect(box().scrollTop).toBe(320);
    rows = 11;
    rerender(<Timeline boxed follow runKey="7" entries={many(11)} />);
    expect(box().scrollTop).toBe(352);
    box().scrollTop = 0;
    fireEvent.scroll(box());
    rows = 12;
    rerender(<Timeline boxed follow runKey="7" entries={many(12)} />);
    expect(box().scrollTop).toBe(0);
  });
});

describe("a failed step in a long list", () => {
  /** Row i sits at i * 32 in the list, moved by the box's scroll. */
  const layout = () => vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const i = screen.queryAllByTestId("process-step").indexOf(this);
    const top = i < 0 ? 0 : i * 32 - box().scrollTop;
    return { top, bottom: top + 32, left: 0, right: 0, width: 0, height: 32, x: 0, y: top, toJSON: () => ({}) } as DOMRect;
  });
  const failedAt = (...at: number[]) => many(14).map((e, i) => (at.includes(i) ? { ...e, status: "error" as const,
    detail: { view: "command", command: "x", exit_code: 1 } } : e));

  it("at the end: opening the list brings it into sight, and it is marked", () => {
    rows = 14;
    layout();
    render(<Timeline boxed runKey="7" entries={failedAt(13)} />);
    const top = 13 * 32 - box().scrollTop;
    expect(top).toBeGreaterThanOrEqual(0);
    expect(top + 32).toBeLessThanOrEqual(box().clientHeight);
    expect(screen.getAllByTestId("process-step")[13]).toHaveAttribute("data-state", "error");
  });

  it("among the first rows, or none at all: the list opens at its start", () => {
    rows = 14;
    layout();
    render(<Timeline boxed runKey="7" entries={failedAt(2, 13)} />);
    expect(box().scrollTop).toBe(0);
    cleanup();
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    expect(box().scrollTop).toBe(0);
  });
});

describe("a card that waits at a step", () => {
  it("takes the limit off the list, also when it comes while the list is open; the answer does not bring it back", () => {
    rows = 14;
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    expect(box()).not.toHaveAttribute("data-whole");
    act(() => waiting("7/call:9"));
    expect(box()).toHaveAttribute("data-whole");
    expect(box().style.maxHeight).toBe("");
    expect(box().className).not.toMatch(/overflow/);
    act(() => waiting("7/call:9", { outcome: "approved" }));
    expect(box()).toHaveAttribute("data-whole");                 // the same height: nothing moves under the reader
    expect(box().style.maxHeight).toBe("");
    cleanup();
    render(<Timeline boxed runKey="7" entries={many(14)} />);     // opened again, with no card waiting: the box
    expect(box()).not.toHaveAttribute("data-whole");
  });

  it("keeps the reader's place in the conversation when the limit comes off", () => {
    rows = 14;
    render(<div data-testid="conversation" style={{ overflowY: "auto" }}><Timeline boxed runKey="7" entries={many(14)} /></div>);
    const conversation = screen.getByTestId("conversation");
    conversation.scrollTop = 500;
    box().scrollTop = 90;
    fireEvent.scroll(box());
    act(() => waiting("7/call:9"));
    expect(conversation.scrollTop).toBe(590);                    // the 90 px that came back above
    act(() => waiting("7/call:9", { outcome: "approved" }));
    expect(conversation.scrollTop).toBe(590);
  });

  it("another turn's card changes nothing here", () => {
    rows = 14;
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    act(() => waiting("8/call:9"));
    expect(box()).not.toHaveAttribute("data-whole");
  });
});

describe("where the box is used", () => {
  it("under a reply; a page that shows one run keeps the full height", () => {
    rows = 14;
    render(<ProcessList live={many(14)} />);
    expect(screen.queryByTestId("step-frame")).toBeNull();
    cleanup();
    render(<ReplyFooter text="Done." latest process={{ runId: null, entries: many(14), summary: { steps: 14, failed: 0, ms: 1000, usage: null } }} />);
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.getByTestId("step-frame")).toBeInTheDocument();
  });
});

describe("following a running turn, with a scroll position that is clamped as in a browser", () => {
  let height = 0, top = 0, resized: (() => void)[] = [];
  const view = (el: HTMLElement) => Math.min(height, parseInt(el.style.maxHeight || "9999", 10));
  const grow = (px: number) => { height += px; act(() => resized.forEach((cb) => cb())); };
  const list = (count: number, openRow: number | null = null) => <StepBox follow count={count} openRow={openRow}><div /></StepBox>;
  beforeEach(() => {
    height = 320; top = 0; resized = [];
    vi.stubGlobal("ResizeObserver", class {
      constructor(private cb: () => void) { resized.push(cb); }
      observe() {}
      disconnect() { resized = resized.filter((cb) => cb !== this.cb); }
    });
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(() => height);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) { return view(this); });
    vi.spyOn(Element.prototype, "scrollTop", "get").mockImplementation(() => top);
    vi.spyOn(Element.prototype, "scrollTop", "set").mockImplementation(function (this: Element, v: number) {
      top = Math.max(0, Math.min(v, height - view(this as HTMLElement)));
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it.each([0, 18])("stays at the newest step after the last row grew by %i px (its reason line, wrapped words)", (px) => {
    const { rerender } = render(list(10));
    expect(top).toBe(320 - 212);
    grow(px);
    expect(top).toBe(height - 212);
    height += 32;
    rerender(list(11));
    expect(top).toBe(height - 212);
  });

  it("a reader who scrolled up stays there when rows grow, and is followed again once back at the end", () => {
    const { rerender } = render(list(10));
    top = 40;
    fireEvent.scroll(box());
    grow(18);
    height += 32;
    rerender(list(11));
    expect(top).toBe(40);
    top = height - 212;
    fireEvent.scroll(box());
    height += 32;
    rerender(list(12));
    expect(top).toBe(height - 212);
  });

  it("a step the reader has open is not pulled away, even read to its end; closing it follows again", () => {
    height = 900;
    const { rerender } = render(list(10));
    rerender(list(10, 9));
    grow(200);
    top = height - 380;
    fireEvent.scroll(box());                            // read down to the end of the opened step
    const place = top;
    height += 32;
    rerender(list(11, 9));
    grow(18);
    expect(top).toBe(place);
    rerender(list(11));
    expect(top).toBe(height - 212);
  });
});
