import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }) }));
import ReplyFooter from "../components/reply/ReplyFooter";
import ProcessList, { Timeline } from "../components/reply/ProcessList";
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

describe("a card that waits at a step", () => {
  it("takes the limit off the list, also when it comes while the list is open; its answer brings the box back", () => {
    rows = 14;
    render(<Timeline boxed runKey="7" entries={many(14)} />);
    expect(box()).not.toHaveAttribute("data-whole");
    act(() => waiting("7/call:9"));
    expect(box()).toHaveAttribute("data-whole");
    expect(box().style.maxHeight).toBe("");
    expect(box().className).not.toMatch(/overflow/);
    act(() => waiting("7/call:9", { outcome: "approved" }));
    expect(box()).not.toHaveAttribute("data-whole");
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
