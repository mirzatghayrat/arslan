/** The dot marks (design language v1): one set of dots, a shape for each kind of work, still when nothing may move. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DotMark from "../components/kit/DotMark";
import { between, dotsOf, DOT_COUNT, STILL, type MarkName } from "../components/kit/dotShapes";

const ALL: MarkName[] = ["think", "look", "web", "run", "write", "hand", "memory", "plan", "wait"];
const MOMENTS = Array.from({ length: 120 }, (_, i) => i * 0.13);

describe("the shapes", () => {
  it.each(ALL)("%s always has 49 dots that can be drawn, and never goes blank", (mark) => {
    for (const t of MOMENTS) {
      const dots = dotsOf(mark, t);
      expect(dots).toHaveLength(DOT_COUNT);
      expect(dots.flat().every(Number.isFinite)).toBe(true);
      expect(dots.every(([, , r, a]) => r >= 0 && a >= 0 && a <= 1.0001)).toBe(true);
      expect(dots.filter(([, , r, a]) => r > 0.03 && a > 0.1).length).toBeGreaterThan(8);
      // inside its box, give or take the edge of one dot: nothing is cut off
      expect(dots.filter(([, , r, a]) => r > 0 && a > 0.1).every(([x, y, r]) => Math.abs(x) + r < 1.12 && Math.abs(y) + r < 1.12)).toBe(true);
    }
  });

  it("moves for work and stays put while it waits for the user", () => {
    for (const mark of ALL) {
      expect(JSON.stringify(dotsOf(mark, 1)) === JSON.stringify(dotsOf(mark, 1.4)), mark).toBe(STILL.has(mark));
    }
  });

  it("one mark turns into the next: from the first, to the second, and between them neither", () => {
    const [a, b] = [dotsOf("run", 1), dotsOf("look", 1)];
    expect(between(a, b, 1)).toEqual(b);
    between(a, b, 0).forEach((d, i) => d.forEach((v, k) => expect(v).toBeCloseTo(a[i]![k]!, 6)));
    expect(between(a, b, 0.5)).not.toEqual(a);
  });
});

describe("DotMark", () => {
  const arcs = vi.fn();
  let frames: FrameRequestCallback[] = [];
  const run = (now: number) => act(() => { const due = frames; frames = []; due.forEach((f) => f(now)); });
  const motion = (reduced: boolean) => {
    window.matchMedia = vi.fn().mockImplementation((q: string) => ({ matches: reduced && q.includes("reduce"), media: q,
      addEventListener: vi.fn(), removeEventListener: vi.fn() })) as never;
  };

  beforeEach(() => {
    frames = [];
    arcs.mockClear();
    motion(false);
    vi.spyOn(HTMLCanvasElement.prototype, "clientWidth", "get").mockReturnValue(22);
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      { clearRect: vi.fn(), beginPath: vi.fn(), fill: vi.fn(), arc: arcs } as never);
    vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => frames.push(f));
  });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it("draws at once, goes on drawing, and stops when it leaves the page", () => {
    const { unmount } = render(<DotMark mark="run" testId="m" />);
    expect(arcs).toHaveBeenCalled();
    expect(screen.getByTestId("m")).toHaveAttribute("aria-hidden", "true");
    arcs.mockClear();
    run(performance.now() + 1000);
    expect(arcs).toHaveBeenCalled();
    expect(frames).toHaveLength(1);
    unmount();
    run(performance.now() + 2000);
    expect(frames).toHaveLength(0);
  });

  it("ten marks share one timer", () => {
    render(<>{Array.from({ length: 10 }, (_, i) => <DotMark key={i} mark="think" />)}</>);
    expect(frames).toHaveLength(1);
  });

  it("with reduced motion it is one still picture, and a change of work still changes it", () => {
    motion(true);
    const { rerender } = render(<DotMark mark="run" testId="m" />);
    expect(arcs).toHaveBeenCalled();
    expect(frames).toHaveLength(0);
    const before = JSON.stringify(arcs.mock.calls);
    arcs.mockClear();
    rerender(<DotMark mark="look" testId="m" />);
    expect(JSON.stringify(arcs.mock.calls)).not.toBe(before);
    expect(frames).toHaveLength(0);
    expect(screen.getByTestId("m")).toHaveAttribute("data-still", "true");
  });

  it("the waiting mark needs no timer", () => {
    render(<DotMark mark="wait" />);
    run(performance.now() + 5000);
    expect(frames).toHaveLength(0);
  });

  it("one that doesn't move is drawn when it comes into sight, if it was first shown while hidden", () => {
    let see = (_: { isIntersecting: boolean }[]) => {};
    vi.stubGlobal("IntersectionObserver", class { constructor(f: typeof see) { see = f; } observe() {} disconnect() {} });
    const width = vi.spyOn(HTMLCanvasElement.prototype, "clientWidth", "get").mockReturnValue(0);
    render(<DotMark mark="wait" />);
    expect(arcs).not.toHaveBeenCalled();
    width.mockReturnValue(22);
    see([{ isIntersecting: false }]);
    expect(arcs).not.toHaveBeenCalled();
    see([{ isIntersecting: true }]);
    expect(arcs).toHaveBeenCalled();
  });

  it("is drawn again when the theme changes, moving or not", async () => {
    render(<DotMark mark="wait" />);
    arcs.mockClear();
    await act(async () => { document.documentElement.setAttribute("data-probe", "1"); await Promise.resolve(); });
    document.documentElement.removeAttribute("data-probe");
    expect(arcs).toHaveBeenCalled();
  });
});
