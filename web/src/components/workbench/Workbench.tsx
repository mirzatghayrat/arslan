import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Maximize2, Minimize2 } from "lucide-react";
import { filesApi, type ConversationFile } from "../../api/files";
import type { ProviderConfig } from "../../api/client.types";
import { backgroundJobsApi } from "../../api/tasks";
import { useDividerDrag } from "../../hooks/useDividerDrag";
import { OPEN_ARTIFACT, validArtifact } from "../../lib/workDock";
import { useArslanStore } from "../../stores/arslanStore";
import { MAX_WIDTH, MIN_WIDTH, READER_WIDTH, isSideTab, readerKey, useWorkbench, type SideTab } from "../../stores/workbenchStore";
import { deleteWithUndo, toast } from "../kit";
import { isolate } from "../../lib/outsideText";
import { discardComposerDraft } from "../../lib/composerDrafts";
import { openFile } from "../look/look";
import SideChatTab from "./SideChatTab";
import AddMenu from "./AddMenu";
import WorkbenchTabs, { useTabs } from "./WorkbenchTabs";
import { useSidesWaiting } from "./useSidesWaiting";
import WorkDock from "../WorkDock";
import FilesTab from "./FilesTab";
import HomePage from "./HomePage";
import { AllFiles } from "./MadeFiles";
import ChangesPage, { type ChangesAt } from "./ChangesPage";
import { useChanges } from "./useChanges";
import BackgroundPage, { runningCount, type Job } from "../background/BackgroundPage";
import { useBackgroundTasks } from "../background/useBackgroundTasks";
import DiffReader from "./DiffReader";
import Reader from "./Reader";

const EMPTY: never[] = [];
interface Home { of?: string; path: string | null; project: { id: string; name: string } | null; own?: boolean }
const NO_HOME: Home = { path: null, project: null };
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

/** "Side chat 3": the number the store gave it (`sideNumbers`). */
const sideName = (t: (k: string, o?: Record<string, unknown>) => string, n: number) => t("sideChat.tab", { n });

/**
 * The right-hand workbench (0.1.58 §3, decision 7; its row from the owner's mock of 2026-12-24): one panel for the
 * conversation beside it. Two pages are always there, this conversation's and Background; the folder, the browser, files
 * and side chats are opened from "+" or by a press elsewhere, and closed with ×. Resizable from its left edge; a file
 * widens it while it is shown. It never opens by itself, and the title bar's button closes it.
 */
export default function Workbench({ conversationId, taskId, temporary, configs = EMPTY }: {
  conversationId: string; taskId: string | null; temporary: boolean;
  /** The models set up here: how much room this conversation's one has (the first page's foot). */
  configs?: ProviderConfig[];
}) {
  const { t } = useTranslation();
  const { open, tab, extras, files: openFiles, reader, width, show, close, openReader, closeReader, closeExtra, setWidth, expanded, toggleExpanded } = useWorkbench();
  // Before the first picture, so another conversation's file or folder is never drawn here.
  useLayoutEffect(() => useWorkbench.getState().enter(conversationId), [conversationId]);
  // SIDE-2: this conversation's side chats, every one a tab, and the one shown (another conversation's is not).
  const sides = useWorkbench((s) => s.sides[conversationId] ?? EMPTY);
  const numbers = useWorkbench((s) => s.sideNumbers[conversationId]);
  const waiting = useWorkbench((s) => s.sideWaiting);
  const sideChat = isSideTab(tab) ? sides.find((c) => c.conversation_id === tab) : undefined;
  const shownTab = isSideTab(tab) && !sideChat ? "overview" : tab;
  useSidesWaiting(sides, open && sideChat ? sideChat.conversation_id : null);
  const closeSide = (id: SideTab) => {
    const { hideSide, deleteSide } = useWorkbench.getState();
    let back = () => {};
    deleteWithUndo({ text: t("sideChat.deleted"), undoLabel: t("inbox.undo"), hide: () => { back = hideSide(conversationId, id); }, restore: () => back(),
      commit: () => deleteSide(conversationId, id).then(() => discardComposerDraft(id)).catch((err) => { toast(t("sideChat.deleteFailed")); throw err; }) });
  };
  const [starting, setStarting] = useState(false);
  // With the conversation, not only when the panel opens: the title bar's button says that one waits while the panel is shut.
  const listed = useRef<string | null>(null);
  useEffect(() => {
    if (temporary || (!open && listed.current === conversationId)) return;
    listed.current = conversationId;
    void Promise.resolve().then(() => useWorkbench.getState().loadSides(conversationId)).catch(() => { /* keep the last list */ });
  }, [open, temporary, conversationId]);
  // "+", then New side chat: a blank one at the newest message (the user, 2026-11-11, A).
  const startBlank = () => {
    if (starting) return;
    setStarting(true);
    useWorkbench.getState().startSide(conversationId).catch(() => toast(t("sideChat.startFailed"))).finally(() => setStarting(false));
  };
  const items = useArslanStore((s) => s.items);
  // Kept with the conversation they were asked for, so another one's files are never drawn here.
  const [filesFor, setFilesFor] = useState<{ id: string; files: ConversationFile[] } | null>(null);
  const filesReady = filesFor?.id === conversationId, files = filesReady ? filesFor.files : EMPTY;
  const [asked, setHome] = useState<Home>(NO_HOME);
  const home = asked.of === conversationId ? asked : NO_HOME;      // never another conversation's folder, however late the answer
  // The project's name only when the folder is the project's own: one it shares, or an older server's answer, is just "Folder".
  const folderName = home.own && home.project ? isolate(home.project.name) : t("workbench.folder");

  // A file card or ArtifactDownloads "preview" opens the delivered file in the reader.
  useEffect(() => {
    const onOpen = (e: Event) => { const file = (e as CustomEvent).detail; if (validArtifact(file)) openFile({ kind: "artifact", file }); };
    window.addEventListener(OPEN_ARTIFACT, onOpen);
    return () => window.removeEventListener(OPEN_ARTIFACT, onOpen);
  }, []);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    filesApi.home(conversationId).then((h) => { if (alive) setHome({ ...h, of: conversationId }); }).catch(() => {});
    const load = () => filesApi.conversationFiles(conversationId).then((r) => { if (alive) setFilesFor({ id: conversationId, files: r.files }); })
      .catch(() => { if (alive) setFilesFor((last) => (last?.id === conversationId ? last : { id: conversationId, files: [] })); });
    void load();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, REFRESH_MS);
    return () => { alive = false; clearInterval(timer); };
  }, [open, conversationId, items.length]);

  // The job poll lives here (it was Task's), so the Background tab shows its count while another is selected.
  const storeJobs = useArslanStore((s) => s.jobs);
  const [jobs, setJobs] = useState<Job[]>([]);
  const tasks = useBackgroundTasks(conversationId);
  const loadJobs = useCallback(async () => {
    try {
      const r = await backgroundJobsApi.list(conversationId);
      setJobs(r.jobs);
    } catch { /* keep the last list */ }
  }, [conversationId]);
  useEffect(() => {
    if (!open) return;
    void loadJobs();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void loadJobs(); }, JOBS_MS);
    return () => clearInterval(timer);
  }, [open, loadJobs, storeJobs]);

  const changes = useChanges(conversationId, { shown: open && (shownTab === "overview" || shownTab === "changes"), files: files.length, items: items.length });
  const [changesAt, setChangesAt] = useState<ChangesAt>({ part: "mine" });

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
  const tabs = useTabs({ page: reader ? null : shownTab, running: runningCount(jobs, tasks), folder: folderName, extras, files: openFiles, reader,
    sides: sides.map((c, i) => ({ id: c.conversation_id as SideTab, label: sideName(t, numbers?.[c.conversation_id] ?? i + 1),
      waiting: c.conversation_id in waiting })),
    on: { page: show, closeExtra, file: openReader, closeFile: closeReader, side: (id) => useWorkbench.getState().openSide(conversationId, id), closeSide } });
  // Which way the last change went along the row; kept in state so a render in between does not turn it round.
  const place = tabs.findIndex((x) => x.id === shownTab);
  const [last, setLast] = useState({ tab: shownTab, place, from: "" });
  if (last.tab !== shownTab) setLast({ tab: shownTab, place, from: place > last.place ? "right" : "left" });
  const from = last.from || undefined;
  if (!open) return null;
  // DIFF1: two columns side by side need the panel's full width, still bounded so the
  // conversation column keeps MIN_CONVERSATION_WIDTH (issue 1374).
  const shownWidth = reader?.kind === "diff" || reader?.kind === "repo-diff" || expanded ? MAX_WIDTH
    : reader ? Math.max(width, READER_WIDTH) : width;
  const maxWidth = maxWorkbenchWidth(containerWidth);
  const clampedWidth = clampWorkbenchWidth(shownWidth, containerWidth);
  return (
    <aside ref={asideRef} aria-label={t("workbench.toggle")} data-testid="workbench"
      style={{ width: clampedWidth, maxWidth: containerWidth > 0 ? maxWidth : "60vw" }}
      className="relative z-20 flex h-full min-w-0 shrink-0 flex-col border-l border-border bg-background">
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
      <header className="flex items-center justify-between gap-2 px-2.5 py-2">
        <WorkbenchTabs tabs={tabs} />
        <span className="flex shrink-0 items-center">
          <AddMenu folder={folderName} onSide={temporary ? undefined : startBlank} starting={starting} />
          <button type="button" aria-label={t(expanded ? "sideChat.collapse" : "sideChat.expand")} title={t(expanded ? "sideChat.collapse" : "sideChat.expand")}
            aria-pressed={expanded} data-testid="workbench-expand" onClick={toggleExpanded} className={iconButton}>
            {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}</button>
        </span>
      </header>
      <div className="relative min-h-0 flex-1">
        {/* The page arrives from the side its tab is on. The browser's does not move: the page in it is placed by measuring. */}
        <div key={shownTab} hidden={!!reader} className={`h-full ${shownTab === "browser" ? "" : "wb-in"}`} data-from={from}>
          {shownTab === "overview" && <HomePage key={conversationId} conversationId={conversationId} files={files} ready={filesReady} changes={changes} home={home.path}
            configs={configs} onAllFiles={() => show("made")} onAllChanges={(at) => { setChangesAt(at); show("changes"); }} />}
          {shownTab === "made" && <AllFiles key={conversationId} files={files} />}
          {shownTab === "changes" && <ChangesPage key={conversationId} conversationId={conversationId} changes={changes} folder={home.path ?? ""} at={changesAt} />}
          {shownTab === "files" && <FilesTab home={home.path} touched={touched} />}
          {shownTab === "progress" && <BackgroundPage key={conversationId} conversationId={conversationId} jobs={jobs} tasks={tasks} reload={loadJobs} />}
          {/* DELETE-BY: v0.1.75, or with the real browser if that comes first. Nothing in the app opens this tab since 2026-12-27. */}
          {shownTab === "browser" && <WorkDock embedded open onOpen={() => {}} onClose={close} conversationId={conversationId} taskId={taskId} temporary={temporary} />}
          {sideChat && <SideChatTab key={sideChat.conversation_id} chat={sideChat} covered={!!reader} />}
        </div>
        {/* keyed per file: a new file starts from "reading…", never from the last file's view */}
        {reader && <div className="absolute inset-0 bg-background">{reader.kind === "diff" || reader.kind === "repo-diff"
          ? <DiffReader key={readerKey(reader)} conversationId={reader.conversationId} runId={reader.kind === "diff" ? reader.runId : undefined}
            folder={reader.folder} path={reader.path} />
          : <Reader key={readerKey(reader)} source={reader} />}</div>}
      </div>
    </aside>
  );
}
