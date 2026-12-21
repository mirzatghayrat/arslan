import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Activity, Folder, Globe, LayoutList, Maximize2, Minimize2, MoreHorizontal, Plus, X, type LucideIcon } from "lucide-react";
import { api } from "../../api/client";
import { filesApi, type ConversationFile } from "../../api/files";
import { backgroundJobsApi } from "../../api/tasks";
import { useDismissable } from "../../hooks/useDismissable";
import { useDividerDrag } from "../../hooks/useDividerDrag";
import { OPEN_ARTIFACT, validArtifact } from "../../lib/workDock";
import { useArslanStore } from "../../stores/arslanStore";
import { useSettingsStore } from "../../stores/settingsStore";
import { MAX_WIDTH, MIN_WIDTH, READER_WIDTH, isSideTab, useWorkbench, type FixedTab, type SideTab } from "../../stores/workbenchStore";
import { toast } from "../kit";
import SideChatTab from "./SideChatTab";
import { sideName } from "./SideChatsList";
import WorkDock from "../WorkDock";
import FilesTab from "./FilesTab";
import OverviewTab, { type OverviewModels } from "./OverviewTab";
import ProgressTab, { type Job } from "./ProgressTab";
import DiffReader from "./DiffReader";
import Reader from "./Reader";

// WB1 (user, 2026-10-30): a fixed row, always shown, drawn as icons with a tooltip (WB1-2: four words
// plus side chats overflow the row). Later tabs come from "+" (SIDE, SUB).
const TABS: FixedTab[] = ["overview", "files", "progress", "browser"];
const LABEL: Record<FixedTab, string> = { overview: "workbench.overview", files: "workbench.folder", progress: "workbench.progress", browser: "workbench.browser" };
const ICON: Record<FixedTab, LucideIcon> = { overview: LayoutList, files: Folder, progress: Activity, browser: Globe };
const EMPTY: never[] = [];
const iconButton = "rounded-md p-1.5 text-muted-foreground hover:bg-foreground/5 disabled:opacity-40";
const REFRESH_MS = 10_000;
const JOBS_MS = 5_000;

/** Issue 1374: minimum readable width preserved for the conversation column next to the workbench. */
export const MIN_CONVERSATION_WIDTH = 480;

/**
 * Issue 1374: maximum workbench width inside its shared flex container (`window - sidebar`),
 * ensuring the conversation column keeps at least `MIN_CONVERSATION_WIDTH` px while never
 * shrinking the workbench below `MIN_WIDTH` (320px).
 * Returns `MAX_WIDTH` when unmeasured (`containerWidth <= 0`, e.g. jsdom).
 */
export function maxWorkbenchWidth(containerWidth: number): number {
  if (containerWidth <= 0) return MAX_WIDTH;
  return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, containerWidth - MIN_CONVERSATION_WIDTH));
}

export function clampWorkbenchWidth(desiredWidth: number, containerWidth: number): number {
  return Math.max(MIN_WIDTH, Math.min(desiredWidth, maxWorkbenchWidth(containerWidth)));
}

function MoreMenu({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const settings = useSettingsStore((s) => s.settings);
  const awake = settings?.keep_awake_enabled ?? true;
  return (
    <span className="relative">
      <button ref={anchorRef} type="button" aria-label={t("workbench.more")} aria-haspopup="menu" aria-expanded={open}
        onClick={() => setOpen((v) => !v)} className="rounded-md p-1.5 text-muted-foreground hover:bg-foreground/5" data-testid="workbench-more">
        <MoreHorizontal size={16} /></button>
      {open && <div ref={floatingRef} role="menu" className="absolute right-0 top-full z-40 mt-1 w-64 rounded-xl border border-border bg-background p-1.5 shadow-lg">
        <label className="flex items-center justify-between gap-3 rounded-md px-2 py-1.5 text-[12.5px]">
          <span>{t("workbench.keepAwake")}</span>
          <input type="checkbox" className="kit-switch" checked={awake} data-testid="workbench-keep-awake"
            onChange={(e) => {
              const next = e.target.checked;
              void api.updateSettings({ keep_awake_enabled: next }).then((saved) => useSettingsStore.getState().setSettings(saved));
            }} />
        </label>
        <button type="button" role="menuitem" onClick={() => { setOpen(false); onClose(); }}
          className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] text-muted-foreground hover:bg-foreground/5">
          <X size={13} />{t("workbench.close")}</button>
      </div>}
    </span>
  );
}

/**
 * The right-hand workbench (0.1.58 §3, decision 7; WB1 in v0.1.64): one panel with a fixed row —
 * Working folder (the conversation's folder, and for now the files it made), Progress (what runs,
 * with stop) and Browser (the user's URL reader) — and the reader sliding over them. Resizable from
 * its left edge; the reader widens it while open. It never opens by itself.
 */
export default function Workbench({ conversationId, taskId, temporary, models, onOpenCapabilities, onOpenSettings }: {
  conversationId: string; taskId: string | null; temporary: boolean;
  /** WB1-2: what Overview needs from App (the model chip's props, and where its links go). */
  models?: OverviewModels; onOpenCapabilities?: () => void; onOpenSettings?: (section: string) => void;
}) {
  const { t } = useTranslation();
  const { open, tab, reader, width, show, close, openReader, closeReader, setWidth, expanded, toggleExpanded } = useWorkbench();
  // SIDE-2: this conversation's side chats, the ones with a tab, and the one shown (a tab of another conversation's is not).
  const sides = useWorkbench((s) => s.sides[conversationId] ?? EMPTY);
  const openSides = useWorkbench((s) => s.openSides[conversationId] ?? EMPTY);
  const shownTab = isSideTab(tab) && !openSides.includes(tab) ? "overview" : tab;
  const sideChat = isSideTab(shownTab) ? sides.find((c) => c.conversation_id === shownTab) : undefined;
  const [starting, setStarting] = useState(false);
  useEffect(() => {
    if (!open || temporary) return;
    void Promise.resolve().then(() => useWorkbench.getState().loadSides(conversationId)).catch(() => { /* keep the last list */ });
  }, [open, temporary, conversationId]);
  // "+": a blank side chat at the newest message, in one click (the user, 2026-11-11, A).
  const startBlank = () => {
    if (starting) return;
    setStarting(true);
    useWorkbench.getState().startSide(conversationId).catch(() => toast(t("sideChat.startFailed"))).finally(() => setStarting(false));
  };
  const items = useArslanStore((s) => s.items);
  const [files, setFiles] = useState<ConversationFile[]>([]);
  const [home, setHome] = useState<{ path: string | null; project: { id: string; name: string } | null }>({ path: null, project: null });

  // A file card or ArtifactDownloads "preview" opens the delivered file in the reader.
  useEffect(() => {
    const onOpen = (e: Event) => { const file = (e as CustomEvent).detail; if (validArtifact(file)) openReader({ kind: "artifact", file }); };
    window.addEventListener(OPEN_ARTIFACT, onOpen);
    return () => window.removeEventListener(OPEN_ARTIFACT, onOpen);
  }, [openReader]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    filesApi.home(conversationId).then((h) => { if (alive) setHome(h); }).catch(() => {});
    const load = () => filesApi.conversationFiles(conversationId).then((r) => { if (alive) setFiles(r.files); }).catch(() => {});
    void load();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [open, conversationId, items.length]);

  // The job poll lives here (it was Task's), so Progress shows its count while another tab is selected.
  const storeJobs = useArslanStore((s) => s.jobs);
  const [jobs, setJobs] = useState<Job[]>([]);
  const loadJobs = useCallback(async () => {
    try {
      const r = await backgroundJobsApi.list(conversationId);
      setJobs(r.jobs.filter((j) => j.phase !== "finished") as Job[]);
    } catch { /* keep the last list */ }
  }, [conversationId]);
  useEffect(() => {
    if (!open) return;
    void loadJobs();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void loadJobs(); }, JOBS_MS);
    return () => clearInterval(timer);
  }, [open, loadJobs, storeJobs]);

  // DIFF1/DIFF2: a diff belongs to its conversation; switching away closes it (#588 review).
  useEffect(() => {
    if ((reader?.kind === "diff" || reader?.kind === "repo-diff") && reader.conversationId !== conversationId) closeReader();
  }, [conversationId, reader, closeReader]);

  const touched = useMemo(() => new Set(files.map((f) => f.title)), [files]);
  const asideRef = useRef<HTMLElement>(null);
  const [containerWidth, setContainerWidth] = useState(0);
  useEffect(() => {
    if (!open) return;
    const parent = asideRef.current?.parentElement;
    if (!parent) return;
    const measure = () => setContainerWidth(parent.clientWidth);
    measure();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    ro?.observe(parent);
    window.addEventListener("resize", measure);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [open]);

  const drag = useDividerDrag(open, (clientX) => {
    const desired = window.innerWidth - clientX;
    setWidth(containerWidth > 0 ? clampWorkbenchWidth(desired, containerWidth) : desired);
  });
  if (!open) return null;
  // DIFF1: two columns side by side need the panel's full width, still bounded so the
  // conversation column keeps MIN_CONVERSATION_WIDTH (issue 1374).
  const shownWidth = reader?.kind === "diff" || reader?.kind === "repo-diff" || expanded ? MAX_WIDTH
    : reader ? Math.max(width, READER_WIDTH) : width;
  const maxWidth = maxWorkbenchWidth(containerWidth);
  const clampedWidth = clampWorkbenchWidth(shownWidth, containerWidth);
  const selected = (k: string) => shownTab === k && !reader;
  return (
    <aside ref={asideRef} aria-label={t("workbench.toggle")} data-testid="workbench"
      style={{ width: clampedWidth, maxWidth: containerWidth > 0 ? maxWidth : "60vw" }}
      className="relative z-20 flex h-full min-w-0 shrink-0 flex-col border-l border-border bg-sidebar">
      {/* WB1: the panel's 1 px border is the line; this 8 px strip is only the hit area. Hover darkens the
          line a little; only a keyboard focus shows a ring, so a mouse drag never leaves it lit. */}
      <div role="separator" aria-orientation="vertical" tabIndex={0} aria-label={t("dock.resize")}
        className="absolute -left-1 top-0 z-30 h-full w-2 cursor-col-resize touch-none outline-none after:absolute after:left-1 after:top-0 after:h-full after:w-px after:content-[''] hover:after:bg-border-strong focus-visible:ring-2 focus-visible:ring-ring"
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
            e.preventDefault();
            const next = clampedWidth + (e.key === "ArrowLeft" ? 20 : -20);
            setWidth(containerWidth > 0 ? clampWorkbenchWidth(next, containerWidth) : next);
          }
        }}
        {...drag} />
      <header className="flex items-center justify-between gap-2 border-b border-border px-3 py-2">
        <div role="tablist" className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto [scrollbar-width:none]">
          <span className="inline-flex shrink-0 rounded-lg bg-fill p-0.5 text-[12.5px]">
            {TABS.map((k) => { const Icon = ICON[k]; return <button key={k} type="button" role="tab" aria-selected={selected(k)}
              data-testid={`workbench-tab-${k}`} aria-label={t(LABEL[k])} title={t(LABEL[k])} onClick={() => show(k)}
              className={`relative inline-flex items-center rounded-md px-2.5 py-1 ${selected(k) ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
              <Icon size={15} aria-hidden />
              {k === "progress" && jobs.length > 0 && <span data-testid="workbench-progress-count"
                className="absolute -right-0.5 -top-0.5 min-w-3.5 rounded-full bg-info px-1 text-[9px] font-semibold leading-3.5 text-white">{jobs.length}</span>}</button>; })}
          </span>
          {/* SIDE-2: side chats after the fixed tabs, as words (WB1-2), each closable; closing keeps the side chat. */}
          {openSides.length > 0 && <span className="inline-flex shrink-0 rounded-lg bg-fill p-0.5 text-[12px]">
            {openSides.map((id: SideTab) => {
              const n = sides.findIndex((c) => c.conversation_id === id) + 1;
              const label = sideName(t, n > 0 ? n : sides.length + 1);
              return <span key={id} className={`group/tab inline-flex items-center rounded-md ${selected(id) ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
                <button type="button" role="tab" aria-selected={selected(id)} data-testid={`workbench-side-tab-${id}`}
                  onClick={() => useWorkbench.getState().openSide(conversationId, id)} className="whitespace-nowrap py-1 pl-2.5 pr-1">{label}</button>
                <button type="button" aria-label={t("sideChat.closeTab")} title={t("sideChat.closeTab")} data-testid={`workbench-side-close-${id}`}
                  onClick={() => useWorkbench.getState().closeSide(conversationId, id)}
                  className={`mr-1 rounded p-0.5 text-subtle-foreground hover:text-foreground ${selected(id) ? "" : "opacity-0 group-hover/tab:opacity-100 focus-visible:opacity-100"}`}>
                  <X size={11} /></button>
              </span>;
            })}
          </span>}
        </div>
        <span className="flex shrink-0 items-center">
          {!temporary && <button type="button" aria-label={t("sideChat.new")} title={t("sideChat.new")} data-testid="workbench-new-side"
            disabled={starting} onClick={startBlank} className={iconButton}><Plus size={16} /></button>}
          <button type="button" aria-label={t(expanded ? "sideChat.collapse" : "sideChat.expand")} title={t(expanded ? "sideChat.collapse" : "sideChat.expand")}
            aria-pressed={expanded} data-testid="workbench-expand" onClick={toggleExpanded} className={iconButton}>
            {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>
          <MoreMenu onClose={close} />
        </span>
      </header>
      <div className="relative min-h-0 flex-1">
        <div hidden={!!reader} className="h-full">
          {shownTab === "overview" && <OverviewTab conversationId={conversationId} files={files} home={home.path} models={models}
            onOpenCapabilities={onOpenCapabilities} onOpenSettings={onOpenSettings} />}
          {shownTab === "files" && <FilesTab home={home.path} touched={touched} />}
          {shownTab === "progress" && <ProgressTab jobs={jobs} reload={() => void loadJobs()} />}
          {shownTab === "browser" && <WorkDock embedded open onOpen={() => {}} onClose={close} conversationId={conversationId} taskId={taskId} temporary={temporary} />}
          {sideChat && <SideChatTab key={sideChat.conversation_id} chat={sideChat} />}
        </div>
        {/* keyed per file: a new file starts from "reading…", never from the last file's view */}
        {reader && <div className="absolute inset-0 bg-sidebar">{reader.kind === "diff" || reader.kind === "repo-diff"
          ? <DiffReader key={`${reader.kind === "diff" ? reader.runId : "repo"}/${reader.folder}/${reader.path}`}
            conversationId={reader.conversationId} runId={reader.kind === "diff" ? reader.runId : undefined}
            folder={reader.folder} path={reader.path} onBack={closeReader} />
          : <Reader key={reader.kind === "path" ? reader.path : reader.kind === "text" ? `text:${reader.name}`
            : reader.kind === "pasted" ? `pasted:${reader.id}` : `${reader.file.run_id}/${reader.file.filename}`}
            source={reader} onBack={closeReader} />}</div>}
      </div>
    </aside>
  );
}
