import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Activity, FileText, Folder, Globe, History, LayoutGrid, MessageCircle, X } from "lucide-react";
import { readerKey, type ExtraTab, type PageTab, type ReaderSource, type SideTab } from "../../stores/workbenchStore";
import { baseName } from "../../lib/fileKinds";
import { isolate } from "../CapabilitySwitches";
import DotMark from "../kit/DotMark";
import FileIcon from "./FileIcon";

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

const fileName = (s: ReaderSource) => baseName(s.kind === "artifact" ? s.file.title : s.kind === "text" || s.kind === "pasted" ? s.name : s.path);

export interface Tab {
  id: string; name: string; icon: ReactNode; on: boolean; show: () => void;
  /** Said to a screen reader in place of the name; the number that stands after the word. */
  label?: string; count?: number;
  /** Closable, with what its × is called. */
  close?: { label: string; run: () => void };
}

/** The row's tabs in their order: the two pages that are always there, then what was opened, files, side chats. */
export function useTabs({ page, running, folder, extras, files, reader, sides, on }: {
  /** The page or tab shown; null while a file is. */
  page: string | null; running: number; folder: string; extras: ExtraTab[]; files: ReaderSource[]; reader: ReaderSource | null;
  sides: { id: SideTab; label: string; waiting?: boolean }[];
  on: { page: (tab: PageTab | ExtraTab) => void; closeExtra: (tab: ExtraTab) => void; file: (s: ReaderSource) => void;
    closeFile: (key: string) => void; side: (id: SideTab) => void; closeSide: (id: SideTab) => void };
}): Tab[] {
  const { t } = useTranslation();
  const icon = { size: 16, strokeWidth: 1.6, "aria-hidden": true } as const;
  const closeOf = (name: string) => t("workbench.closeTab", { name });
  const shown = reader ? readerKey(reader) : null;
  const extra: Record<ExtraTab, { name: string; icon: ReactNode }> = {
    files: { name: folder, icon: <Folder {...icon} /> }, browser: { name: t("workbench.browser"), icon: <Globe {...icon} /> },
    made: { name: t("panelHome.made"), icon: <LayoutGrid {...icon} /> }, changes: { name: t("panelHome.changed"), icon: <History {...icon} /> } };
  return [
    { id: "overview", name: t("workbench.here"), icon: <FileText {...icon} />, on: page === "overview", show: () => on.page("overview") },
    // v0.1.69: while something runs its icon is the moving dots; how many stands with the word, no badge.
    { id: "progress", name: t("background.title"), on: page === "progress", show: () => on.page("progress"),
      icon: running > 0 ? <DotMark mark="think" size={16} testId="workbench-running" /> : <Activity {...icon} />,
      ...(running > 0 ? { count: running, label: t("workbench.bg", { count: running }) } : {}) },
    ...extras.map((id) => ({ id, ...extra[id], on: page === id, show: () => on.page(id),
      close: { label: closeOf(extra[id].name), run: () => on.closeExtra(id) } })),
    ...files.map((s) => { const key = readerKey(s), file = fileName(s), name = isolate(file);
      return { id: `file:${key}`, name, icon: <FileIcon name={file} size={6} />, on: shown === key, show: () => on.file(s),
        close: { label: closeOf(name), run: () => on.closeFile(key) } }; }),
    // One that waits on the person says so, and moves (as in the main chat).
    ...sides.map(({ id, label, waiting }) => ({ id, name: label, on: page === id, show: () => on.side(id),
      icon: waiting ? <DotMark mark="wait" size={16} className="text-info-strong" testId="workbench-side-waiting" /> : <MessageCircle {...icon} />,
      ...(waiting ? { label: `${label}: ${t("process.ra_waiting")}` } : {}),
      close: { label: t("sideChat.closeTab"), run: () => on.closeSide(id) } })),
  ];
}

/** The side panel's tabs: icons, the chosen one with its word (and, when it was opened, its ×), and one ground that slides to it. */
export default function WorkbenchTabs({ tabs }: { tabs: Tab[] }) {
  const row = useRef<HTMLDivElement>(null);
  const ground = useRef<HTMLSpanElement>(null);
  const chosen = tabs.find((tab) => tab.on)?.id ?? null;
  const names = tabs.map((tab) => `${tab.id} ${tab.name} ${tab.count ?? ""}`).join("\n");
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
    // With several files open the row is wider than the panel: the chosen one is brought into sight.
    const { scrollLeft, clientWidth } = row.current;
    if (place.left < scrollLeft) row.current.scrollLeft = place.left;
    else if (place.left + place.width > scrollLeft + clientWidth) row.current.scrollLeft = place.left + place.width - clientWidth;
  }, [chosen, names]);

  return (
    <div ref={row} role="tablist" className="relative flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[13px] [scrollbar-width:none]">
      <span ref={ground} aria-hidden className="wb-ground" />
      {tabs.map((tab) => <span key={tab.id} data-wb-tab data-on={tab.on}
        className={`relative inline-flex h-7 shrink-0 items-center rounded-lg transition-colors ${tab.on ? "text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
        <button type="button" role="tab" aria-selected={tab.on} data-testid={`workbench-tab-${tab.id}`} aria-label={tab.label ?? tab.name}
          title={tab.name} onClick={tab.show} className="flex h-full items-center rounded-lg px-[7px]">
          {tab.icon}
          <span className="wb-word" aria-hidden><span><span className="inline-block max-w-[150px] truncate align-bottom">{tab.name}</span>
            {tab.count != null && <span data-testid="workbench-running-count" className="pl-1.5 tabular-nums">{tab.count}</span>}</span></span>
        </button>
        {tab.on && tab.close && <button type="button" aria-label={tab.close.label} title={tab.close.label} onClick={tab.close.run}
          data-testid={`workbench-close-${tab.id}`} className="-ml-1.5 mr-1.5 rounded p-0.5 text-muted-foreground hover:text-foreground"><X size={12} /></button>}
      </span>)}
    </div>
  );
}
