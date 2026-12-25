import { create } from "zustand";
import type { StoredArtifact } from "../api/client.types";
import { sideChatsApi, type SideChat } from "../api/sideChats";

/** v0.1.69 (the owner's mock of 2026-12-24): the row begins with two pages that are always there, this conversation's
 *  (id "overview", the default) and Background (id "progress", its name until v0.1.68). */
export type PageTab = "overview" | "progress";
/** The working folder (id "files") and the browser, opened from "+" or by a link, and the first page's two "All" lists,
 *  the files made and the changes: each closable. */
export type ExtraTab = "files" | "browser" | "made" | "changes";
export type FixedTab = PageTab | ExtraTab;
const EXTRAS: readonly WorkbenchTab[] = ["files", "browser", "made", "changes"] satisfies ExtraTab[];
const isExtraTab = (tab: WorkbenchTab): tab is ExtraTab => EXTRAS.includes(tab);
/** SIDE-2: a side chat's tab is its conversation id (`side-…`, SIDE-1's prefix). */
export type SideTab = `side-${string}`;
export type WorkbenchTab = FixedTab | SideTab;
export const isSideTab = (tab: WorkbenchTab): tab is SideTab => tab.startsWith("side-");
/** What the reader shows: a file Arslan delivered (its snapshot), a file on disk by path, (DIFF1) one path a
 * turn changed, as a side-by-side line diff opened from Overview's Changes, or (L11-0) a folder-rules file's text. */
export type ReaderSource = { kind: "artifact"; file: StoredArtifact } | { kind: "path"; path: string }
  | { kind: "diff"; conversationId: string; runId: number; folder: string; path: string }
  | { kind: "repo-diff"; conversationId: string; folder: string; path: string }
  /** L11-0: a folder-rules file Overview already holds the text of (it may sit above the readable folders). */
  | { kind: "text"; name: string; text: string }
  /** A picture the user pasted into a chat, as Arslan saved it (`id`: `<conversation folder>/<file>`). */
  | { kind: "pasted"; id: string; name: string };

/** Which file a source is: a file opened again goes back to its own tab. */
export function readerKey(s: ReaderSource): string {
  return s.kind === "artifact" ? `${s.file.run_id}/${s.file.filename}` : s.kind === "path" ? s.path : s.kind === "text" ? `text:${s.name}`
    : s.kind === "pasted" ? `pasted:${s.id}` : `${s.kind === "diff" ? s.runId : "repo"}:${s.folder}/${s.path}`;
}
/** File tabs kept open in one conversation; past this the oldest closes. */
export const MAX_FILES = 12;

const WIDTH_KEY = "arslan.workbench.width.v1";
export const MIN_WIDTH = 320;
export const MAX_WIDTH = 760;
export const READER_WIDTH = 560;

function savedWidth(): number {
  try {
    const n = Number(localStorage.getItem(WIDTH_KEY));
    return Number.isFinite(n) && n >= MIN_WIDTH && n <= MAX_WIDTH ? n : 380;
  } catch { return 380; }
}

/** "expired": it ran out, and that was heard. "gone": it waits no more; it ran out or was answered elsewhere, unheard. */
export type SideEnd = "expired" | "gone";

/** What stands in the row for one conversation, and which of it is shown. */
interface Row {
  tab: WorkbenchTab;
  /** The closable pages, in the order they were opened. */
  extras: ExtraTab[];
  /** Files open in the row; `reader` is the one shown (null: `tab` is). */
  files: ReaderSource[];
  reader: ReaderSource | null;
  /** The Working folder tab's folder (null = the conversation's own folder). */
  folder: string | null;
}
const EMPTY_ROW: Row = { tab: "overview", extras: [], files: [], reader: null, folder: null };

/**
 * The right-hand workbench (0.1.58 §3, WB1): one panel, with a row of tabs of its own for each conversation (v0.1.69:
 * the panel holds what belongs to the conversation beside it). It never opens by itself (0.1.42 rule) — only a click opens it:
 * the title bar toggle, a file card, a path in a reply, "后台 N".
 */
interface WorkbenchState extends Row {
  open: boolean;
  /** The conversation the row is now for, and the rows of the others, kept while the window is open. */
  at: string | null;
  rows: Record<string, Row>;
  /** The conversation beside the panel changed: its own row comes back. */
  enter: (conversationId: string) => void;
  width: number;
  show: (tab?: WorkbenchTab) => void;
  toggle: () => void;
  close: () => void;
  openReader: (source: ReaderSource) => void;
  /** Closes a file's tab (none named: the one shown); the page behind it shows when it was the one shown. */
  closeReader: (key?: string) => void;
  closeExtra: (tab: ExtraTab) => void;
  /** DIFF2: an address for the Browser tab to open in a new browser tab (a PR's link), taken once by WorkDock. */
  pendingUrl: string | null;
  openUrl: (url: string) => void;
  takeUrl: () => string | null;
  browse: (folder: string | null) => void;
  setWidth: (w: number) => void;
  /** SIDE-2: the panel at its widest (the side chat's expand). */
  expanded: boolean;
  toggleExpanded: () => void;
  /** SIDE-2: each conversation's side chats (GET, oldest first), every one a tab, and the quote waiting in a side
   * chat's input (never sent until the user sends). */
  sides: Record<string, SideChat[]>;
  sideQuotes: Record<string, string>;
  /** The number in each side chat's name, by conversation: its place among them when it was first seen, kept while the
   * window is open, so deleting one renames none and Undo brings back the name. */
  sideNumbers: Record<string, Record<string, number>>;
  /** The side chats whose turn waits on the person: their tabs say so, and the title bar's button while the panel is shut. */
  sideWaiting: Record<string, number>;
  /** `until`: when the first of its cards runs out; null: none waits. One that is no longer there at its time or later, with
   * nobody having said how it ended (`known`), is said to wait no more, never that it ran out. */
  setSideWaiting: (id: string, until: number | null, known?: boolean) => void;
  /** How a side chat's last card ended when nobody here answered it, until the person closes the line that says so, asks
   * again, or a card comes. */
  sideEnded: Record<string, SideEnd>;
  setSideEnded: (id: string, how: SideEnd | null) => void;
  /** A side chat's card has the keys (⌘⏎, Esc), so none of the main chat's has. */
  sideHasKeys: boolean;
  setSideHasKeys: (has: boolean) => void;
  loadSides: (parentId: string) => Promise<void>;
  /** POST a side chat, branched at `branchMessageId` (none: the newest message, "+"), and select its new tab. */
  startSide: (parentId: string, branchMessageId?: number | null, quote?: string) => Promise<SideTab>;
  openSide: (parentId: string, id: SideTab) => void;
  /** Closing a side chat's tab deletes the side chat (the user, 2026-12-24; until then it stayed). `hideSide` takes the
   * tab away and gives back what puts it back (Undo); `deleteSide` is the delete itself, sent when Undo is over. */
  hideSide: (parentId: string, id: SideTab) => () => void;
  deleteSide: (parentId: string, id: SideTab) => Promise<void>;
  setSideQuote: (id: SideTab, quote: string | null) => void;
}

/** WB1 rule 7: a selected side chat that goes falls back to Overview, and the panel stays open. */
const FALLBACK: PageTab = "overview";
/** The row with this tab in it: a page is always there, a side chat stands by itself. */
const withExtra = (extras: ExtraTab[], tab: WorkbenchTab) => (isExtraTab(tab) && !extras.includes(tab) ? { extras: [...extras, tab] } : {});
/** `list` with a number for each one that has none yet: the next after the highest given in this conversation. */
function numbered(given: Record<string, number>, list: SideChat[]): Record<string, number> {
  const all = { ...given };
  let last = Math.max(0, ...Object.values(all));
  for (const { conversation_id: id } of list) all[id] ??= ++last;
  return all;
}
/** Side chats deleted from this window (ids are never reused: `side-` and a UUID). */
const deletedSides = new Set<string>();

export const useWorkbench = create<WorkbenchState>((set, get) => ({
  open: false,
  ...EMPTY_ROW,
  at: null,
  rows: {},
  enter: (conversationId) => {
    const { at, rows, tab, extras, files, reader, folder } = get();
    if (at === conversationId) return;
    const { [conversationId]: own, ...others } = rows;
    // Before the first conversation was known there is one row, and it is this one's.
    if (at === null) set({ at: conversationId });
    else set({ at: conversationId, rows: { ...others, [at]: { tab, extras, files, reader, folder } }, ...(own ?? EMPTY_ROW) });
  },
  width: savedWidth(),
  show: (tab) => set({ open: true, ...(tab ? { tab, reader: null, ...withExtra(get().extras, tab) } : {}) }),
  toggle: () => set({ open: !get().open }),
  close: () => set({ open: false }),
  openReader: (reader) => {
    const key = readerKey(reader), files = get().files;
    const has = files.some((f) => readerKey(f) === key);
    // The same file again keeps its place, and shows what was asked for now (a newer copy of it).
    set({ open: true, reader, files: has ? files.map((f) => (readerKey(f) === key ? reader : f)) : [...files, reader].slice(-MAX_FILES) });
  },
  closeReader: (key) => {
    const { files, reader } = get();
    const gone = key ?? (reader ? readerKey(reader) : null);
    set({ files: files.filter((f) => readerKey(f) !== gone), ...(reader && readerKey(reader) === gone ? { reader: null } : {}) });
  },
  closeExtra: (tab) => set({ extras: get().extras.filter((x) => x !== tab),
    ...(tab === "files" ? { folder: null } : {}), ...(get().tab === tab ? { tab: FALLBACK } : {}) }),
  pendingUrl: null,
  openUrl: (url) => set({ open: true, tab: "browser", reader: null, pendingUrl: url, ...withExtra(get().extras, "browser") }),
  takeUrl: () => { const url = get().pendingUrl; if (url) set({ pendingUrl: null }); return url; },
  browse: (folder) => set({ open: true, tab: "files", folder, reader: null, ...withExtra(get().extras, "files") }),
  setWidth: (w) => {
    const width = Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, w)));
    try { localStorage.setItem(WIDTH_KEY, String(width)); } catch { /* storage off */ }
    set({ width });
  },
  expanded: false,
  toggleExpanded: () => set({ expanded: !get().expanded }),
  sides: {},
  sideQuotes: {},
  sideNumbers: {},
  sideWaiting: {},
  setSideWaiting: (id, until, known = false) => {
    const { [id]: was, ...rest } = get().sideWaiting;
    if (was === (until ?? undefined)) return;
    set({ sideWaiting: until === null ? rest : { ...rest, [id]: until } });
    if (until === null && !known && was <= Date.now()) get().setSideEnded(id, "gone");
  },
  sideEnded: {},
  setSideEnded: (id, how) => {
    const { [id]: was, ...rest } = get().sideEnded;
    if ((was ?? null) !== how) set({ sideEnded: how ? { ...rest, [id]: how } : rest });
  },
  sideHasKeys: false,
  setSideHasKeys: (sideHasKeys) => set({ sideHasKeys }),
  loadSides: async (parentId) => {
    const asked = new Set((get().sides[parentId] ?? []).map((c) => c.conversation_id));
    const list = await sideChatsApi.list(parentId);
    // One started while the list was on its way is kept, after the server's (it is the newest).
    const since = (get().sides[parentId] ?? []).filter((c) => !asked.has(c.conversation_id)
      && !list.some((x) => x.conversation_id === c.conversation_id));
    // A list asked for before a delete went through still names the deleted one: it stays gone.
    const kept = list.filter((c) => !deletedSides.has(c.conversation_id));
    const { sides, sideNumbers } = get(), all = [...kept, ...since];
    set({ sides: { ...sides, [parentId]: all }, sideNumbers: { ...sideNumbers, [parentId]: numbered(sideNumbers[parentId] ?? {}, all) } });
  },
  startSide: async (parentId, branchMessageId, quote) => {
    const made = await sideChatsApi.create(parentId, branchMessageId ?? null);
    const id = made.conversation_id as SideTab;
    const list = (get().sides[parentId] ?? []).filter((c) => c.conversation_id !== id);
    const { sides, sideNumbers } = get(), all = [...list, made];
    set({ sides: { ...sides, [parentId]: all }, sideNumbers: { ...sideNumbers, [parentId]: numbered(sideNumbers[parentId] ?? {}, all) } });
    if (quote?.trim()) get().setSideQuote(id, quote);
    get().openSide(parentId, id);
    return id;
  },
  openSide: (_parentId, id) => set({ open: true, tab: id, reader: null }),
  hideSide: (parentId, id) => {
    const list = get().sides[parentId] ?? [];
    const place = list.findIndex((c) => c.conversation_id === id);
    const chat = list[place];
    deletedSides.add(id);      // a list landing meanwhile can't bring it back
    set({ sides: { ...get().sides, [parentId]: list.filter((c) => c.conversation_id !== id) }, ...(get().tab === id ? { tab: FALLBACK } : {}) });
    return () => {
      deletedSides.delete(id);
      const now = (get().sides[parentId] ?? []).filter((c) => c.conversation_id !== id);
      if (chat) set({ sides: { ...get().sides, [parentId]: [...now.slice(0, place), chat, ...now.slice(place)] } });
    };
  },
  deleteSide: async (parentId, id) => {
    // Marked before the request, so a list landing while it is on its way can't bring it back; unmarked if it fails.
    deletedSides.add(id);
    try { await sideChatsApi.remove(id); } catch (err) { deletedSides.delete(id); throw err; }
    get().hideSide(parentId, id);
    get().setSideQuote(id, null);
    get().setSideWaiting(id, null);
    get().setSideEnded(id, null);
  },
  setSideQuote: (id, quote) => {
    const { [id]: _gone, ...rest } = get().sideQuotes;
    set({ sideQuotes: quote ? { ...rest, [id]: quote } : rest });
  },
}));
