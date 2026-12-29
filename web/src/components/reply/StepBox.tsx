import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/** About six rows show; with a step opened there is more room, for its output. */
const ROWS_PX = 212;
const OPEN_PX = 380;
const FADE = 26;

/** The nearest box around `el` that scrolls (the conversation). */
function scrollerOf(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowY)) return p;
  return null;
}

/**
 * The framed box a list of steps is read in: about six rows, the rest by scrolling inside it, so opening a long turn
 * doesn't push the conversation away. An edge fades while there is more past it (a mask, so it sits on any ground).
 * `whole`: no height limit and no fade. A card that waits for the user is drawn at its step, and the user must be able to
 * see it whole without scrolling a small box. Once lifted, the limit stays off until the list is closed: the answer to the
 * card must not make the list shrink under the reader.
 * On opening, a failed or stopped step further down is brought into sight when none is among the rows shown first.
 * `label`: what the box holds, when it isn't steps. `foot`: a line under the rows that doesn't scroll away with them.
 * `follow`: a running turn's list stays at its newest step, unless the reader has scrolled up or has a step open.
 */
export default function StepBox({ children, whole: cardWaits = false, follow = false, openRow = null, count, label, foot }: {
  children: ReactNode; whole?: boolean; follow?: boolean; openRow?: number | null; count: number; label?: string; foot?: ReactNode;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);                 // the reader is at the newest step: only their own scrolling changes it
  const lastTop = useRef(0);
  const placed = useRef(false);
  const [lifted, setLifted] = useState(cardWaits);
  if (cardWaits && !lifted) setLifted(true);
  const whole = cardWaits || lifted;
  const [edge, setEdge] = useState({ up: false, down: false });
  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const up = el.scrollTop > 3, down = el.scrollTop + el.clientHeight < el.scrollHeight - 3;
    lastTop.current = el.scrollTop;
    setEdge((e) => (e.up === up && e.down === down ? e : { up, down }));
  }, []);
  /** After anything grew (a step came, a row got its reason line, words wrapped): back to the newest step, if followed. */
  const settle = useCallback(() => {
    const el = ref.current;
    if (el && follow && atEnd.current && openRow == null) el.scrollTop = el.scrollHeight;
    measure();
  }, [follow, openRow, measure]);
  const onScroll = () => {
    const el = ref.current;
    if (!el) return;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 3) atEnd.current = true;
    else if (el.scrollTop < lastTop.current) atEnd.current = false;
    measure();
  };
  // The limit comes off: the rows that were scrolled out above come back, so the conversation moves by as much and the
  // reader's row stays where it was.
  useLayoutEffect(() => {
    const el = ref.current, by = lastTop.current;
    if (!whole || !el || !by) return;
    const outer = scrollerOf(el);
    if (outer) outer.scrollTop += by;
    lastTop.current = 0;
  }, [whole]);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !count || placed.current) return;
    placed.current = true;
    if (follow || whole) return;
    const at = (row: HTMLElement) => row.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
    const bad = [...el.querySelectorAll<HTMLElement>('[data-state="error"], [data-state="sandbox"]')];
    if (bad.length && at(bad[0]) + bad[0].offsetHeight > el.clientHeight - FADE) el.scrollTop = at(bad[0]) - FADE;
  }, [count, follow, whole]);
  useLayoutEffect(() => { settle(); }, [count, whole, settle]);
  // An opened step is brought into the box, its first line kept in sight. Only the box scrolls, never the conversation.
  useLayoutEffect(() => {
    const el = ref.current, row = openRow == null ? null : el?.querySelector<HTMLElement>("[data-row-open]");
    if (el && row) {
      const top = row.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop;
      const past = top + row.offsetHeight - el.scrollTop - el.clientHeight;
      if (top - FADE < el.scrollTop) el.scrollTop = Math.max(0, top - FADE);          // its title was under the top fade
      else if (past > 0) el.scrollTop = Math.min(top - FADE, el.scrollTop + past + FADE);
    }
    measure();
  }, [openRow, measure]);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(settle);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, [settle]);
  const scrolls = !whole && (edge.up || edge.down);
  const mask = `linear-gradient(transparent, #000 ${edge.up ? FADE : 0}px, #000 calc(100% - ${edge.down ? FADE : 0}px), transparent)`;
  const style: CSSProperties | undefined = whole ? undefined
    : { maxHeight: openRow == null ? ROWS_PX : OPEN_PX, ...(scrolls ? { maskImage: mask, WebkitMaskImage: mask } : {}) };
  return (
    <div className="rounded-xl border border-border" data-testid="step-frame">
      <div ref={ref} onScroll={onScroll} style={style} data-testid="step-scroll" data-whole={whole ? "" : undefined}
        {...(scrolls ? { tabIndex: 0, role: "group", "aria-label": label ?? t("process.viewProcess") } : {})}
        className={`rounded-xl px-3.5 py-2 ${whole ? "" : "overflow-y-auto"}`}>
        {children}
      </div>
      {foot}
    </div>
  );
}
