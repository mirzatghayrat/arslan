import { useCallback, useEffect, useRef } from "react";

const NEAR_END = 120, HAND_MS = 300, NUDGE = 20;
const UP_KEYS = new Set(["ArrowUp", "PageUp", "Home"]);
const CARD = "[data-waiting-card]";
const idOf = (card: HTMLElement) => card.dataset.waitingCard ?? "";

/**
 * A conversation that stays at its end while the user is there (`OrchestratorChat`). Three rules:
 * - Only the user lets go of the end: by scrolling up, or by stopping far from it. The browser moves the view up too, when something
 *   at the end or the box below gets another height, and may tell it after more has grown (WebKit). So a move near the end counts as
 *   the user's only right after a wheel, a touch or a key of theirs that goes up; far from it also while the height stayed as it was
 *   (the scrollbar, a jump to a card). A wheel that hardly moves is a finger at rest. Coming down near the end takes hold of it again.
 * - What the user opens in a message doesn't move the view. `follow` is called when a message comes; between messages only the
 *   parts marked `data-live` and those with a card that waits are followed as they grow.
 * - A new card that is taller than the view is shown from its top: what it asks comes before its buttons, and from there the user
 *   scrolls. Once for each card. Somebody who has let go but is still near the end is taken
 *   along when a card comes or goes.
 */
export function useFollowEnd() {
  const list = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const last = useRef({ top: 0, height: 0 });          // where the view was, by our own scroll or the last event
  const near = useRef(true);                           // the user let go, but hadn't gone far when a card came
  const seen = useRef(new Set<string>());
  const open = useRef<string[]>([]);                   // the cards that waited when last looked at
  const held = useRef<string | null>(null);            // the card whose top is shown: the end is let go of until it is answered
  const handAt = useRef(-Infinity), clickAt = useRef(-Infinity);

  const follow = useCallback((toEnd = false) => {
    const el = list.current;
    if (!el) return;
    const cards = [...el.querySelectorAll<HTMLElement>(CARD)];
    const fresh = cards.filter((card) => !seen.current.has(idOf(card)));
    fresh.forEach((card) => seen.current.add(idOf(card)));
    const ids = cards.map(idOf), gone = open.current.filter((id) => !ids.includes(id));
    open.current = ids;
    if (toEnd || (held.current !== null && gone.includes(held.current))) {
      following.current = true;
      held.current = null;
    }
    if (near.current && (fresh.length || gone.length)) following.current = true;
    if (!following.current) {
      if (el.scrollHeight - el.scrollTop - el.clientHeight >= NEAR_END) near.current = false;
      return;
    }
    const tall = fresh.find((card) => card.offsetHeight > el.clientHeight);
    if (tall) {
      el.scrollTop += tall.getBoundingClientRect().top - el.getBoundingClientRect().top;
      following.current = near.current = false;
      held.current = idOf(tall);
    } else el.scrollTop = el.scrollHeight;
    last.current = { top: el.scrollTop, height: el.scrollHeight };
  }, []);

  const onScroll = useCallback(() => {
    const el = list.current;
    if (!el) return;
    const { top, height } = last.current, moved = el.scrollTop - top;
    last.current = { top: el.scrollTop, height: el.scrollHeight };
    if (Math.abs(moved) < 1) return;                   // our own scroll, told a frame late
    const fromEnd = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (fromEnd < 2 || (moved > 0 && fromEnd < NEAR_END)) following.current = true;
    else if (performance.now() - handAt.current < HAND_MS || (el.scrollHeight === height && fromEnd >= NEAR_END)) following.current = false;
    else return;                                       // the browser's own move: it also keeps what is read in place
    near.current = fromEnd - Math.max(0, el.scrollHeight - height) < NEAR_END;       // from the end the user knew
    held.current = null;
  }, []);

  useEffect(() => {
    const el = list.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const opened = performance.now() - clickAt.current < HAND_MS;       // a row the user has just opened
      if (entries.some(({ target }) => target.matches(CARD) || target.querySelector(CARD) || (target.hasAttribute("data-live") && !opened))) follow();
    });
    for (const child of el.children) ro.observe(child);
    const mo = new MutationObserver((changes) => {
      for (const change of changes) {
        for (const node of change.removedNodes) if (node instanceof Element) ro.unobserve(node);
        for (const node of change.addedNodes) if (node instanceof Element) ro.observe(node);
      }
    });
    mo.observe(el, { childList: true });
    const hand = () => { handAt.current = performance.now(); };
    let wheelAt = -Infinity, up = 0;
    const wheel = (e: WheelEvent) => {
      const now = performance.now();
      up = e.deltaY < 0 ? (now - wheelAt < HAND_MS ? up : 0) - e.deltaY : 0;
      wheelAt = now;
      if (up >= NUDGE) hand();
    };
    const key = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && e.target.matches("input, textarea, select, [contenteditable]");
      if (!typing && (UP_KEYS.has(e.key) || (e.key === " " && e.shiftKey))) hand();
    };
    const click = () => { clickAt.current = performance.now(); };
    el.addEventListener("wheel", wheel, { passive: true });
    el.addEventListener("touchmove", hand, { passive: true });
    el.addEventListener("click", click, true);
    window.addEventListener("keydown", key, true);
    return () => {
      ro.disconnect(); mo.disconnect();
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("touchmove", hand);
      el.removeEventListener("click", click, true);
      window.removeEventListener("keydown", key, true);
    };
  }, [follow]);

  return { list, follow, onScroll };
}
