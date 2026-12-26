import "@testing-library/jest-dom";
import { configure } from "@testing-library/dom";
import { vi } from "vitest";

// From `dom`, never from `react`: that loads React here, before a test's own stubs of what React takes when it loads
// (`setImmediate` in the three *-late-effect tests), and those stubs then do nothing.
//
// How long `findBy` and `waitFor` wait for what never comes. What does come ends the wait at once. Kept short: a screen that only
// the app's next look puts right passes when that look comes sooner, as the ones of 3 s and less do; those of 5 s and more don't.
configure({ asyncUtilTimeout: 4_000 });

// Recent Node versions expose their own Web Storage globals. Vitest keeps
// pre-existing globals when populating jsdom, so bare localStorage can otherwise
// refer to Node's unconfigured file-backed object instead of browser storage.
// Use the actual per-environment jsdom objects, not a permissive storage mock.
// Vitest aliases window to globalThis; its `jsdom` handle retains the real window.
const browserWindow = (globalThis as unknown as { jsdom: { window: Window } }).jsdom.window;
for (const name of ["localStorage", "sessionStorage"] as const) {
  Object.defineProperty(globalThis, name, {
    configurable: true, enumerable: true, writable: true,
    value: browserWindow[name],
  });
}

// jsdom does not implement ResizeObserver. Provide a no-op stub so components
// that use it (e.g. stick-to-bottom scroll) don't crash in tests.
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

// jsdom has no Worker, and a window always does. This one gives up at once, so a fence stays plain text, as it does when a
// real worker gives up, with no budget timer left running. fmt1-code-block.test.tsx has one that really highlights.
vi.stubGlobal("Worker", class {
  onmessage: ((event: { data: null }) => void) | null = null;
  onerror: (() => void) | null = null;
  postMessage() { this.onmessage?.({ data: null }); }
  terminate() {}
});

// 0.1.66-final: where each card sits and how it ended is kept by call id across renders; a test's cards never meet another test's.
import { beforeEach } from "vitest";
import { useCardRecords } from "../stores/cardRecords";
beforeEach(() => { useCardRecords.getState().reset(); });

// The window's hold on its cards outlives a component, and so a test: what closed at the end of one must not hold the next one's card.
import { windowGuard } from "../components/kit/guard";
beforeEach(() => { windowGuard.reset(); });

// jsdom lays nothing out: every box is 0 x 0 at the top. A waiting card drawn at no size is not on screen (placement.tsx), so here a
// waiting card's box is a plain one inside the window; a test that moves it (cards-in-conversation) sets its own.
const layoutBox = HTMLElement.prototype.getBoundingClientRect;
HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
  const r = layoutBox.call(this);
  if (r.width || r.height || !this.hasAttribute("data-waiting-card")) return r;
  return { top: 0, left: 0, right: 600, bottom: 120, width: 600, height: 120, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
};
