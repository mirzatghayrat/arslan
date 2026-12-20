import { useEffect, useRef, type RefObject } from "react";
import { viewOf } from "./cardLook";

/** A place counts as shown once it has rested this long, or while the person's own hand is moving it (a wheel or a fling, an arrow
 *  key held): a jump (End, the scrollbar, a smooth scroll) passes over the middle without stopping, and shows only where it ends. */
const REST_MS = 100, HAND_MS = 200;
const READING_KEYS = new Set(["ArrowUp", "ArrowDown", "PageUp", "PageDown", " "]);

/**
 * The owner's rule (2026-12-13): a screen that doesn't show all of it can only look. For a card that may be longer than the window:
 * whether all of it, from the top of `from` to the bottom of `to`, has been on screen at some time, kept as ranges of its height and
 * forgotten when it is laid out anew. When not, asking scrolls `card` to the first part not yet shown.
 */
export function useShownWhole(on: boolean, card: RefObject<HTMLElement | null>, from: RefObject<HTMLElement | null>, to: RefObject<HTMLElement | null>): () => boolean {
  const seen = useRef<{ size: string; ranges: [number, number][] }>({ size: "", ranges: [] });
  /** Adds what is in view now when it `counts`; where the first part not shown starts, or null when there is none. */
  const look = (counts: boolean): number | null => {
    if (!from.current || !to.current) return 0;
    const start = from.current.getBoundingClientRect().top, end = to.current.getBoundingClientRect(), tall = end.bottom - start;
    if (!end.width || tall <= 0) return 0;                            // drawn at no size: nothing is shown
    const size = `${Math.round(end.width)} ${Math.round(tall)}`;
    if (size !== seen.current.size) seen.current = { size, ranges: [] };
    const [top, bottom] = viewOf(from.current);
    const now: [number, number] = [Math.max(top - start, 0), Math.min(bottom - start, tall)];
    if (counts && now[1] > now[0]) {
      const joined: [number, number][] = [];
      for (const [a, b] of [...seen.current.ranges, now].sort((x, y) => x[0] - y[0])) {
        const last = joined[joined.length - 1];
        if (last && a <= last[1] + 1) last[1] = Math.max(last[1], b); else joined.push([a, b]);
      }
      seen.current.ranges = joined;
    }
    const [first] = seen.current.ranges;
    return !first || first[0] > 1 ? 0 : first[1] < tall - 1 ? first[1] : null;
  };
  useEffect(() => {
    if (!on) return;
    let hand = -Infinity, rested = 0, last = NaN;
    const input = (e: Event) => {
      const key = e instanceof KeyboardEvent && READING_KEYS.has(e.key) && !e.metaKey;
      hand = e.type === "wheel" || key ? performance.now() : -Infinity;
    };
    let frame = requestAnimationFrame(function tick() {
      const now = performance.now(), at = from.current?.getBoundingClientRect().top ?? NaN;
      if (!(Math.abs(at - last) < 1)) rested = now;
      last = at;
      look(now - rested >= REST_MS || now - hand < HAND_MS);
      frame = requestAnimationFrame(tick);
    });
    const inputs = ["wheel", "keydown", "pointerdown"];
    inputs.forEach((type) => window.addEventListener(type, input, { capture: true, passive: true }));
    return () => { cancelAnimationFrame(frame); inputs.forEach((type) => window.removeEventListener(type, input, { capture: true })); };
  }, [on]); // eslint-disable-line react-hooks/exhaustive-deps
  return () => {
    const gap = on ? look(false) : null;                              // only a drawn frame (tick) counts a place as shown
    if (gap === null) return true;
    const el = card.current, title = from.current;
    if (!el || !title) return false;
    const down = title.getBoundingClientRect().top - el.getBoundingClientRect().top + gap - 24;      // a line already shown stays
    el.style.scrollMarginTop = `${-Math.max(down, 0)}px`;
    el.scrollIntoView({ block: "start" });
    return false;
  };
}
