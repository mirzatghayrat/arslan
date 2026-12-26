import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, RefreshCw, Square } from "lucide-react";
import { useTranslation } from "react-i18next";
import { browserApi, type ReaderAction, type ReaderFrame, type ReaderSize } from "../api/browser";
import { addressOrSearch } from "../lib/browserAddress";
import DotMark from "./kit/DotMark";

const button = "rounded-md border border-border p-2 hover:bg-surface disabled:opacity-40";
/** What the server answers while its browser cannot start, and what the panel says then. */
const CANNOT: Record<string, string> = { "browser.setup_required": "browser.setup_required", "browser.node_required": "browser.node_required",
  "browser.macos_required": "browser.macos_required", "browser.stale_view": "dock.stale" };
/** The two that the button under them puts right. */
const MISSING = new Set(["browser.setup_required", "browser.setup_failed"]);
/** What the server takes: the page's size, and how far one scroll goes. */
const MIN = { width: 320, height: 240 }, LARGEST = 1600, FURTHEST = 3200;
/** The panel has to rest this long at a new size before the page is drawn for it. */
const REST_MS = 250;
/** At the page's end the wheel's tail asks nothing more for this long. */
const EDGE_MS = 600;
const within = (n: number, low: number, high: number) => Math.round(Math.min(high, Math.max(low, n)));

/** The picture is ready to be drawn, so the next one takes the place of this one without a white moment between. */
async function decoded(frame: ReaderFrame): Promise<void> {
  const image = new Image();
  image.src = `data:image/jpeg;base64,${frame.screenshot}`;
  try { await image.decode?.(); } catch { /* the page shows it as it can */ }
}

/**
 * The panel's browser: the server opens the page and sends a picture of what is on screen. The page takes the panel's own size, so
 * the picture fills it, and the wheel, the trackpad or the keys scroll it. One request is under way at a time: movement made
 * meanwhile is gathered, and the picture already moves with it. A scroll or a new size is quiet (nothing is disabled, no
 * "loading"); opening a page is not, and waits for a quiet one to end.
 */
export default function BrowserReader({ conversationId, taskId, onTitle, startUrl }: {
  conversationId: string; taskId: string | null; onTitle: (title: string) => void;
  /** DIFF2: an https address to open once at start (a PR's link from Overview). */
  startUrl?: string;
}) {
  const { t } = useTranslation();
  const [url, setUrl] = useState("");
  const [frame, setFrame] = useState<ReaderFrame | null>(null);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [installing, setInstalling] = useState(false);
  const askedFor = useRef<ReaderAction | null>(null);      // the page asked for before the browser was there
  const session = useRef<string | null>(null);
  const generation = useRef(0);
  const alive = useRef(true);
  const view = useRef<HTMLDivElement>(null);
  const shown = useRef<ReaderFrame | null>(null);
  const loud = useRef(false);
  const quiet = useRef<Promise<void> | null>(null);
  const pending = useRef(0);                            // px the user has scrolled that no request has taken yet
  const edge = useRef({ side: 0, at: -Infinity });      // the end of the page met last: 1 the bottom, -1 the top
  const asked = useRef("");                             // the last size asked for: an answer of another size is not asked again
  const [shift, setShift] = useState(0);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; generation.current++; if (session.current) void browserApi.closeReader(session.current).catch(() => {}); };
  }, []);

  // DIFF2: the start address opens once. It must already be an https address with no credentials: it never becomes a
  // search or gets a scheme added, as a typed one would (#588 review).
  useEffect(() => {
    let target: URL | null = null;
    try { target = startUrl ? new URL(startUrl) : null; } catch { target = null; }
    if (!target || target.protocol !== "https:" || target.username || target.password) return;
    setUrl(target.href);
    void act({ action: "navigate", url: target.href });
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps -- once, at the tab's start

  /** The panel's size as the server takes it; nothing while it is not laid out (a tab in the background). */
  const size = useCallback((): Partial<ReaderSize> => {
    const { clientWidth: width = 0, clientHeight: height = 0 } = view.current ?? {};
    return width > 0 && height > 0 ? { width: within(width, MIN.width, LARGEST), height: within(height, MIN.height, LARGEST) } : {};
  }, []);
  function show(next: ReaderFrame | null) { shown.current = next; setFrame(next); }
  function forget() { pending.current = 0; edge.current.side = 0; setShift(0); }

  /** Takes what the user has scrolled, or only the panel's new size, to the page. */
  const settle = useCallback(() => {
    const before = shown.current, id = session.current;
    if (loud.current || quiet.current || !before || !id || !alive.current) return;
    const now = size(), by = within(pending.current, -FURTHEST, FURTHEST);
    const same = now.width === undefined || (now.width === before.width && now.height === before.height);
    if (by === 0 && (same || asked.current === `${now.width}x${now.height}`)) return;
    asked.current = `${now.width}x${now.height}`;
    pending.current -= by;
    const attempt = generation.current;
    quiet.current = (async () => {
      try {
        const next = await browserApi.readerAction(id, { action: "scroll", by, ...now });
        await decoded(next);
        if (!alive.current || generation.current !== attempt) return;
        if (by !== 0 && next.scroll_y === before.scroll_y) { edge.current = { side: Math.sign(by), at: performance.now() }; pending.current = 0; }
        else edge.current.side = 0;
        show(next); setShift(pending.current);
      } catch (cause) {
        if (alive.current && generation.current === attempt) failed(cause);
      }
    })().finally(() => { quiet.current = null; settle(); });
  }, [size]);   // eslint-disable-line react-hooks/exhaustive-deps -- reads refs and setters only

  const scroll = useCallback((by: number) => {
    if (!shown.current || loud.current || !by) return;
    if (edge.current.side === Math.sign(by) && performance.now() - edge.current.at < EDGE_MS) return;
    pending.current += by;
    setShift(pending.current);
    settle();
  }, [settle]);

  useEffect(() => {
    const el = view.current;
    if (!el) return;
    // Not React's onWheel: that one is passive, and the panel would move along.
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey || Math.abs(e.deltaX) > Math.abs(e.deltaY) || !shown.current) return;
      e.preventDefault();
      scroll(e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? el.clientHeight : 1));
    };
    el.addEventListener("wheel", wheel, { passive: false });
    let rest: ReturnType<typeof setTimeout> | undefined;
    const ro = typeof ResizeObserver === "undefined" ? null
      : new ResizeObserver(() => { clearTimeout(rest); rest = setTimeout(settle, REST_MS); });
    ro?.observe(el);
    return () => { el.removeEventListener("wheel", wheel); ro?.disconnect(); clearTimeout(rest); };
  }, [scroll, settle]);

  function keys(e: React.KeyboardEvent<HTMLDivElement>) {
    if (e.target !== e.currentTarget || e.metaKey || e.ctrlKey || e.altKey) return;
    const page = e.currentTarget.clientHeight * 0.9;
    const by = ({ ArrowDown: 60, ArrowUp: -60, PageDown: page, PageUp: -page, Home: -FURTHEST, End: FURTHEST } as Record<string, number>)[e.key]
      ?? (e.key === " " ? (e.shiftKey ? -page : page) : 0);
    if (by) { e.preventDefault(); scroll(by); }
  }

  function failed(cause: unknown) {
    const code = (cause as { detail?: { code?: string } }).detail?.code;
    // The remote page may have navigated before capture failed. Do not keep
    // presenting its previous screenshot/link controls as a current view.
    show(null); forget();
    setError(CANNOT[code ?? ""] ?? "dock.error");
    if (code === "browser.session_closed" || code === "browser.session_expired" || code === "browser.runtime_failed") session.current = null;
  }

  async function stop() {
    if (stopping) return;
    const attempt = ++generation.current;
    const id = session.current;
    loud.current = true; setBusy(true); setStopping(true); show(null); forget(); setError(null);
    try {
      if (id) await browserApi.closeReader(id);
      // Keep ownership until closure is confirmed. A failed request must leave
      // both explicit retry and unmount cleanup able to address this session.
      if (session.current === id) session.current = null;
    } catch {
      if (alive.current && generation.current === attempt) setError("dock.error");
    } finally {
      if (alive.current && generation.current === attempt) {
        loud.current = false; setBusy(false); setStopping(false);
      }
    }
  }
  /** The browser is downloaded once, by a click, and then the page that was asked for opens. */
  async function install() {
    if (installing) return;
    setInstalling(true);
    let ready = false;
    try { ready = (await browserApi.setup()).ready; } catch { /* said below */ }
    if (!alive.current) return;
    setInstalling(false);
    setError(ready ? null : "browser.setup_failed");
    if (ready && askedFor.current) void act(askedFor.current);
  }
  async function act(action: ReaderAction) {
    if (busy || loud.current) return;
    if (action.action === "navigate") askedFor.current = action;
    loud.current = true;
    setBusy(true); setError(null);
    // A link belongs to the picture it was listed with. A scroll that ends first brings a new one: the same link is taken from there.
    const wanted = action.action === "link" ? action.link_id : null;
    const linked = () => shown.current?.links.find((link) => link.id === wanted)?.url;
    const url = linked();
    const from = generation.current;
    if (quiet.current) await quiet.current;
    if (!alive.current || generation.current !== from) return;
    setError(null);                                      // that scroll may have failed: its error is not this page's
    if (action.action === "link" && shown.current && url && linked() === url) action = { ...action, revision: shown.current.revision };
    const attempt = ++generation.current;
    asked.current = "";
    forget();
    try {
      let id = session.current;
      if (!id) {
        const created = await browserApi.createReader(conversationId, taskId);
        if (!alive.current || generation.current !== attempt) { await browserApi.closeReader(created.session_id); return; }
        id = created.session_id; session.current = id;
      }
      const next = await browserApi.readerAction(id, { ...action, ...size() });
      if (!alive.current || generation.current !== attempt) return;
      show(next); setUrl(next.url); onTitle(next.title);
    } catch (cause) {
      if (!alive.current || generation.current !== attempt) return;
      failed(cause);
    } finally {
      if (alive.current && generation.current === attempt) { loud.current = false; setBusy(false); settle(); }
    }
  }
  return <div className="flex h-full min-h-0 flex-col">
    <p className="border-b border-border p-3 text-xs leading-relaxed text-muted-foreground">{t("dock.readerLimits")}</p>
    <form className="flex gap-2 p-3" onSubmit={event => {
      event.preventDefault();
      // WB1: words go to Bing, an address without a scheme gets https://, other schemes are refused here.
      const target = addressOrSearch(url);
      if (!target) { setError("browser.httpsOnly"); return; }
      setUrl(target);
      void act({ action: "navigate", url: target });
    }}>
      <input type="text" maxLength={4000} aria-label={t("browser.url")} autoCapitalize="off" autoCorrect="off" spellCheck={false}
        className="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1 text-sm" placeholder={t("browser.searchOrAddress")}
        value={url} onChange={event => setUrl(event.target.value)} disabled={busy} />
      <button className={button} disabled={busy || !url.trim()} aria-label={t("browser.open")}><ArrowRight size={16} /></button>
    </form>
    <div className="flex items-center gap-2 px-3 pb-3">
      <button className={button} disabled={busy || !frame?.can_back} onClick={() => void act({ action: "back" })} aria-label={t("dock.back")}><ArrowLeft size={15} /></button>
      <button className={button} disabled={busy || !frame?.can_forward} onClick={() => void act({ action: "forward" })} aria-label={t("dock.forward")}><ArrowRight size={15} /></button>
      <button className={button} disabled={busy || !frame} onClick={() => void act({ action: "refresh" })} aria-label={t("dock.refresh")}><RefreshCw size={15} /></button>
      <button className={button} disabled={busy || !frame} onClick={() => void act({ action: "scroll", direction: -1 })} aria-label={t("dock.scrollUp")}><ArrowUp size={15} /></button>
      <button className={button} disabled={busy || !frame} onClick={() => void act({ action: "scroll", direction: 1 })} aria-label={t("dock.scrollDown")}><ArrowDown size={15} /></button>
      <button className={button} disabled={stopping || (!busy && !frame && !session.current)} onClick={() => void stop()} aria-label={t("dock.stop")}><Square size={15} /></button>
    </div>
    {error && !MISSING.has(error) && <p role="alert" className="px-3 pb-3 text-sm text-destructive">{t(error)}</p>}
    {error && MISSING.has(error) && <div className="space-y-2 px-3 pb-3 text-sm" data-testid="browser-install">
      <p role="alert">{t(error)}</p>
      <p className="text-muted-foreground">{t("browser.setup_notice")}</p>
      <button type="button" className="flex items-center gap-2 rounded-md border border-border px-3 py-1.5 enabled:hover:bg-surface" disabled={installing}
        onClick={() => void install()}>{installing && <DotMark mark="web" size={18} />}{t(installing ? "browser.installing" : "browser.setup")}</button>
    </div>}
    <div ref={view} tabIndex={frame ? 0 : -1} onKeyDown={keys} data-testid="browser-view"
      className="relative min-h-0 flex-1 overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      {busy && <p role="status" className="absolute inset-x-0 top-0 z-10 bg-background/90 px-3 py-2 text-sm">{t("browser.loading")}</p>}
      {!frame && !busy && <p className="p-6 text-sm text-muted-foreground">{t("dock.openPage")}</p>}
      {/* The picture goes with the finger at once, a third of the panel at most; the next one brings what comes after. */}
      {frame && <img src={`data:image/jpeg;base64,${frame.screenshot}`} alt={t("browser.screenshot")} draggable={false} className="block w-full bg-white"
        style={shift ? { transform: `translateY(${-within(shift, -frame.height / 3, frame.height / 3)}px)` } : undefined} />}
    </div>
    {/* Its room is kept before the first page comes: the page is drawn once, for the size it stays at. */}
    <div className={`max-h-[45%] shrink-0 overflow-y-auto border-t border-border ${frame ? "" : "invisible"}`}>
      <details className="border-b border-border px-3 py-2"><summary className="cursor-pointer text-sm">{t("dock.links", { count: frame?.links.length ?? 0 })}</summary>
        <ul className="mt-2 space-y-2">{frame?.links.map(link => <li key={link.id}><button className="w-full break-words rounded border border-border p-2 text-left text-xs hover:bg-surface disabled:opacity-40"
          disabled={busy} onClick={() => void act({ action: "link", link_id: link.id, revision: frame.revision })}>
          <span className="block">{link.label || link.url}</span><span className="block break-all text-muted-foreground">{link.url}</span>
        </button></li>)}</ul>
      </details>
      <details className="px-3 py-2"><summary className="cursor-pointer text-sm">{t("dock.pageText")}</summary><pre className="mt-3 whitespace-pre-wrap break-words text-xs leading-relaxed">{frame?.text}</pre></details>
    </div>
  </div>;
}
