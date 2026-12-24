import { useCallback, useEffect, useRef, useState } from "react";

/** The lists that float out of the rail; every other button only opens its page. */
export type RailSpace = "chat" | "projects";

/** Before the first list shows; between two lists; the same when the pointer is on its way into the open list, across another icon;
 *  and how long a list stays once the pointer has left. */
const OPEN_MS = 60, SWITCH_MS = 20, AIM_MS = 220, LEAVE_MS = 240;
/** Someone typing is not looking for a list: none opens this long after a key. */
const TYPING_MS = 600;

const isText = (el: EventTarget | null) => el instanceof HTMLElement && el.matches("textarea, input, [contenteditable='true']");

/**
 * Owner, 2026-12-23: the list comes out when the pointer reaches its icon, with nothing to press, and is never fixed.
 * It floats over the page (nothing under it moves). `held` keeps it out: a row's menu is open, a name is being changed, a row is
 * being dragged. Picking something shuts it until the pointer has left the rail, so it does not come back under the hand.
 */
export function useRailPanel(held: boolean) {
  const [open, setOpen] = useState<RailSpace | null>(null);
  // The list stays drawn while it fades out.
  const [space, setSpace] = useState<RailSpace>("chat");
  const root = useRef<HTMLElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const inside = useRef(false), muted = useRef(false), lastKey = useRef(0);
  const move = useRef({ x: 0, y: 0, vx: 0, vy: 0 });

  const show = useCallback((next: RailSpace) => { clearTimeout(timer.current); setSpace(next); setOpen(next); }, []);
  const shut = useCallback(() => { clearTimeout(timer.current); muted.current = inside.current; setOpen(null); }, []);
  useEffect(() => () => clearTimeout(timer.current), []);

  const focusIn = () => {
    const active = document.activeElement;
    return Boolean(active && root.current?.querySelector("[data-rail-panel]")?.contains(active));
  };
  const leaveSoon = useCallback(() => {
    clearTimeout(timer.current);
    // The keyboard is in the list (or a search is being typed): it stays, and closes when the focus goes.
    timer.current = setTimeout(() => { if (!inside.current && !focusIn()) setOpen(null); }, LEAVE_MS);
  }, []);
  // What held it is over: it goes if the pointer has gone meanwhile.
  const wasHeld = useRef(held);
  useEffect(() => { if (wasHeld.current && !held && !inside.current) leaveSoon(); wasHeld.current = held; }, [held, leaveSoon]);

  useEffect(() => {
    // Typing anywhere else puts it away: it never covers what is being written.
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || !isText(event.target) || root.current?.contains(event.target as Node)) return;
      lastKey.current = Date.now();
      clearTimeout(timer.current);
      if (!held) setOpen(null);
    };
    // A press outside: the pointer may never have been in it (it was opened by keyboard).
    const onDown = (event: PointerEvent) => { if (!held && !root.current?.contains(event.target as Node)) setOpen(null); };
    document.addEventListener("keydown", onKey, true);
    document.addEventListener("pointerdown", onDown, true);
    return () => { document.removeEventListener("keydown", onKey, true); document.removeEventListener("pointerdown", onDown, true); };
  }, [held]);

  /** The pointer is on an icon: its list, or null for one that has none. */
  const enterIcon = (next: RailSpace | null) => {
    if (held || muted.current || Date.now() - lastKey.current < TYPING_MS) return;
    clearTimeout(timer.current);
    const { vx, vy } = move.current;
    const aiming = open !== null && vx > 1 && vx > Math.abs(vy) * 0.8;
    timer.current = setTimeout(() => { if (next) show(next); else setOpen(null); }, open === null ? OPEN_MS : aiming ? AIM_MS : SWITCH_MS);
  };
  const rootProps = {
    onPointerMove: (event: React.PointerEvent) => {
      const m = move.current;
      m.vx = m.vx * 0.6 + (event.clientX - m.x) * 0.4; m.vy = m.vy * 0.6 + (event.clientY - m.y) * 0.4;
      m.x = event.clientX; m.y = event.clientY;
    },
    onPointerEnter: () => { inside.current = true; },
    onPointerLeave: () => { inside.current = false; muted.current = false; if (held) clearTimeout(timer.current); else leaveSoon(); },
    onBlur: (event: React.FocusEvent) => {
      if (held || inside.current || !event.relatedTarget || root.current?.contains(event.relatedTarget as Node)) return;
      setOpen(null);
    },
  };
  /** Into the list: no icon passed on the way there takes it away. */
  const enterPanel = () => clearTimeout(timer.current);
  return { open, space, root, rootProps, show, shut, enterIcon, enterPanel };
}
