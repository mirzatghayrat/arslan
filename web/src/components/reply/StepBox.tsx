import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/** About six rows show; with a step opened there is more room, for its output. */
const ROWS_PX = 212;
const OPEN_PX = 380;
const FADE = 26;

/**
 * The framed box a list of steps is read in: about six rows, the rest by scrolling inside it, so opening a long turn
 * doesn't push the conversation away. An edge fades while there is more past it (a mask, so it sits on any ground).
 * `whole`: no height limit and no fade. A card that waits for the user is drawn at its step, and the user must be able to
 * see it whole without scrolling a small box.
 * `follow`: a running turn's list stays at its newest step, unless the reader has scrolled up.
 */
export default function StepBox({ children, whole = false, follow = false, openRow = null, count }: {
  children: ReactNode; whole?: boolean; follow?: boolean; openRow?: number | null; count: number;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const [edge, setEdge] = useState({ up: false, down: false });
  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const up = el.scrollTop > 3, down = el.scrollTop + el.clientHeight < el.scrollHeight - 3;
    atEnd.current = !down;
    setEdge((e) => (e.up === up && e.down === down ? e : { up, down }));
  }, []);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && follow && atEnd.current) el.scrollTop = el.scrollHeight;
    measure();
  }, [count, follow, whole, measure]);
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
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro.disconnect();
  }, [measure]);
  const scrolls = !whole && (edge.up || edge.down);
  const mask = `linear-gradient(transparent, #000 ${edge.up ? FADE : 0}px, #000 calc(100% - ${edge.down ? FADE : 0}px), transparent)`;
  const style: CSSProperties | undefined = whole ? undefined
    : { maxHeight: openRow == null ? ROWS_PX : OPEN_PX, ...(scrolls ? { maskImage: mask, WebkitMaskImage: mask } : {}) };
  return (
    <div className="rounded-xl border border-border" data-testid="step-frame">
      <div ref={ref} onScroll={measure} style={style} data-testid="step-scroll" data-whole={whole ? "" : undefined}
        {...(scrolls ? { tabIndex: 0, role: "group", "aria-label": t("process.viewProcess") } : {})}
        className={`rounded-xl px-3.5 py-2 ${whole ? "" : "overflow-y-auto"}`}>
        {children}
      </div>
    </div>
  );
}
