import { useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Activity, Folder, Globe, LayoutList, X, type LucideIcon } from "lucide-react";
import type { FixedTab, SideTab } from "../../stores/workbenchStore";
import DotMark from "../kit/DotMark";

// WB1 (user, 2026-10-30): a fixed row, always shown, drawn as icons with a tooltip (WB1-2: four words
// plus side chats overflow the row). The chosen one opens to its word. Later tabs come from "+" (SIDE, SUB).
export const TABS: FixedTab[] = ["overview", "files", "progress", "browser"];
const LABEL: Record<FixedTab, string> = { overview: "workbench.overview", files: "workbench.folder", progress: "background.title", browser: "workbench.browser" };
const ICON: Record<FixedTab, LucideIcon> = { overview: LayoutList, files: Folder, progress: Activity, browser: Globe };
/** Between two tabs, in px: the row's gap-0.5. */
const GAP = 2;

/** Where the ground under the chosen tab ends up. A word opens over 260 ms, so the row is measured as it will be, not as it is. */
function restingPlace(row: HTMLElement): { left: number; width: number } | null {
  let left = 0;
  for (const tab of row.querySelectorAll<HTMLElement>("[data-wb-tab]")) {
    const word = tab.querySelector<HTMLElement>(".wb-word");
    const shut = tab.offsetWidth - (word?.offsetWidth ?? 0);
    if (tab.dataset.on === "true") return { left, width: shut + (word?.scrollWidth ?? 0) };
    left += shut + GAP;
  }
  return null;
}

/** The side panel's tabs: icons, the chosen one with its word, and one ground that slides to it. Side chats follow, as words. */
export default function WorkbenchTabs({ chosen, onShow, running, sides, onSide, onCloseSide }: {
  chosen: string | null; onShow: (tab: FixedTab) => void; running: number;
  sides: { id: SideTab; label: string }[]; onSide: (id: SideTab) => void; onCloseSide: (id: SideTab) => void;
}) {
  const { t } = useTranslation();
  const row = useRef<HTMLDivElement>(null);
  const ground = useRef<HTMLSpanElement>(null);
  const names = [...TABS.map((k) => t(LABEL[k])), ...sides.map((s) => s.label), running].join("\n");
  useLayoutEffect(() => {
    const el = ground.current;
    if (!row.current || !el) return;
    const place = restingPlace(row.current);
    for (const word of row.current.querySelectorAll<HTMLElement>(".wb-word")) {
      word.style.width = word.closest<HTMLElement>("[data-wb-tab]")!.dataset.on === "true" ? `${word.scrollWidth}px` : "0";
    }
    el.style.opacity = place ? "1" : "0";
    if (!place) return;
    el.style.transform = `translateX(${place.left}px)`;
    el.style.width = `${place.width}px`;
    // With several side chats open the row is wider than the panel: the chosen one is brought into sight.
    const { scrollLeft, clientWidth } = row.current;
    if (place.left < scrollLeft) row.current.scrollLeft = place.left;
    else if (place.left + place.width > scrollLeft + clientWidth) row.current.scrollLeft = place.left + place.width - clientWidth;
  }, [chosen, names]);

  const tone = (on: boolean) => (on ? "text-foreground" : "text-muted-foreground hover:text-foreground");
  return (
    <div ref={row} role="tablist" className="relative flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[13px] [scrollbar-width:none]">
      <span ref={ground} aria-hidden className="wb-ground" />
      {TABS.map((k) => {
        const Icon = ICON[k];
        const on = chosen === k;
        return <button key={k} type="button" role="tab" aria-selected={on} data-wb-tab data-on={on} data-testid={`workbench-tab-${k}`}
          aria-label={k === "progress" && running > 0 ? t("workbench.bg", { count: running }) : t(LABEL[k])} title={t(LABEL[k])} onClick={() => onShow(k)}
          className={`relative flex h-7 shrink-0 items-center rounded-lg px-[7px] transition-colors ${tone(on)}`}>
          {/* v0.1.69: while something runs its icon is the moving dots; how many stands with the word, no badge. */}
          {k === "progress" && running > 0 ? <DotMark mark="think" size={16} testId="workbench-running" /> : <Icon size={16} strokeWidth={1.6} aria-hidden />}
          <span className="wb-word" aria-hidden><span>{t(LABEL[k])}{k === "progress" && running > 0 && <span data-testid="workbench-running-count"
            className="pl-1.5 tabular-nums">{running}</span>}</span></span>
        </button>;
      })}
      {/* SIDE-2: side chats after the fixed tabs, as words (WB1-2), each closable; closing keeps the side chat. */}
      {sides.map(({ id, label }) => {
        const on = chosen === id;
        return <span key={id} data-wb-tab data-on={on} className={`group/tab relative inline-flex h-7 shrink-0 items-center rounded-lg transition-colors ${tone(on)}`}>
          <button type="button" role="tab" aria-selected={on} data-testid={`workbench-side-tab-${id}`} onClick={() => onSide(id)}
            className="h-full whitespace-nowrap rounded-lg pl-2.5 pr-1">{label}</button>
          <button type="button" aria-label={t("sideChat.closeTab")} title={t("sideChat.closeTab")} data-testid={`workbench-side-close-${id}`}
            onClick={() => onCloseSide(id)}
            className={`mr-1.5 rounded p-0.5 text-muted-foreground hover:text-foreground ${on ? "" : "opacity-0 group-hover/tab:opacity-100 focus-visible:opacity-100"}`}>
            <X size={12} /></button>
        </span>;
      })}
    </div>
  );
}
