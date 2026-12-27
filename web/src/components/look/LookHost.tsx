import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { ChevronLeft, ChevronRight, MoreHorizontal, X } from "lucide-react";
import { api } from "../../api/client";
import { filesApi } from "../../api/files";
import { useDismissable } from "../../hooks/useDismissable";
import { mimeOf } from "../../lib/fileKinds";
import { useAnswerKeys, useDialogLayer } from "../kit/layers";
import { COMPOSER_INSERT_EVENT, errorKey } from "../workbench/Reader";
import { isolate } from "../CapabilitySwitches";
import { closeLook, isVideo, lookName, useLook, type LookSource } from "./look";

const fetchLook = (s: LookSource): Promise<Blob> => (s.kind === "artifact" ? api.downloadRunArtifact(s.file.run_id, s.file.filename)
  : s.kind === "pasted" ? api.pastedPicture(s.id) : filesApi.read(s.path));

const still = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
const EASE = "cubic-bezier(.2, .8, .2, 1)", MS = 240;
/** The move that lays `el` over `from`. */
function over(el: Element, from: Element): string {
  const a = from.getBoundingClientRect(), z = el.getBoundingClientRect();
  return `translate(${a.x + a.width / 2 - z.x - z.width / 2}px, ${a.y + a.height / 2 - z.y - z.height / 2}px) scale(${a.width / (z.width || 1)})`;
}

const GLASS = "grid place-items-center rounded-full text-white/75 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-2 focus-visible:outline-white";

/** What can be done with the file, as the panel's reader offers it. */
function More({ source, blob, actual, onActual }: { source: LookSource; blob: Blob | null; actual: boolean; onActual: () => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const path = source.kind === "path" ? source.path : null;
  const where = path ?? (source.kind === "artifact" ? source.file.title : null);
  const save = () => {
    if (!blob) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = lookName(source); a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const items: [string, () => void][] = [
    ...(isVideo(source) ? [] : [[t(actual ? "workbench.fit" : "workbench.actual"), onActual] as [string, () => void]]),
    ...(path ? [[t("workbench.addToChat"), () => { window.dispatchEvent(new CustomEvent(COMPOSER_INSERT_EVENT, { detail: `\`${path}\`` })); closeLook(); }],
      [t("workbench.open"), () => void filesApi.open(path)], [t("workbench.reveal"), () => void filesApi.reveal(path)]] as [string, () => void][] : []),
    ...(where ? [[t("workbench.copyPath"), () => void navigator.clipboard?.writeText(where)] as [string, () => void]] : []),
    ...(source.kind === "artifact" ? [[t("workbench.download"), save] as [string, () => void]] : []),
  ];
  if (!items.length) return null;
  return <span className="relative">
    <button ref={anchorRef} type="button" aria-label={t("workbench.more")} aria-haspopup="menu" aria-expanded={open} data-testid="look-more"
      onClick={() => setOpen((v) => !v)} className={`${GLASS} h-9 w-9`}><MoreHorizontal size={18} aria-hidden /></button>
    {open && <div ref={floatingRef} role="menu" className="absolute right-0 top-full mt-1 min-w-44 rounded-xl border border-border bg-background p-1 text-foreground shadow-lg">
      {items.map(([name, run]) => <button key={name} type="button" role="menuitem" onClick={() => { setOpen(false); run(); }}
        className="block w-full whitespace-nowrap rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-foreground/5">{name}</button>)}
    </div>}
  </span>;
}

function Look({ list, at, from }: { list: LookSource[]; at: number; from: HTMLElement | null }) {
  const { t } = useTranslation();
  const source = list[at];
  const [got, setGot] = useState<{ source: LookSource; url: string; blob: Blob } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actual, setActual] = useState(false);
  const panel = useRef<HTMLDivElement>(null), ground = useRef<HTMLDivElement>(null), shown = useRef<HTMLDivElement>(null);
  const shut = useRef<HTMLButtonElement>(null);
  const first = useRef(source), grown = useRef(false), leaving = useRef(false);
  const top = useDialogLayer(true);
  const loaded = got?.source === source ? got : null;
  const name = source.kind === "artifact" && source.file.from_tool
    ? t("workbench.toolPicture", { server: source.file.from_tool.server, tool: source.file.from_tool.tool }) : lookName(source);

  useEffect(() => {
    let alive = true, url: string | null = null;
    setError(null); setActual(false);
    fetchLook(source).then((blob) => {
      if (!alive) return;
      const typed = source.kind === "pasted" ? blob : new Blob([blob], { type: mimeOf(lookName(source)) });
      url = URL.createObjectURL(typed);
      setGot({ source, url, blob: typed });
    }).catch((cause) => { if (alive) setError(errorKey(cause)); });
    return () => { alive = false; if (url) URL.revokeObjectURL(url); };
  }, [source]);

  // One that is gone on from, or taken away with the page, stops too: out of the page it could play on unseen.
  useLayoutEffect(() => { const video = shown.current?.querySelector("video"); return () => video?.pause(); }, [loaded]);
  useLayoutEffect(() => { if (!still()) ground.current?.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: MS, easing: "ease-out" }); }, []);
  useEffect(() => {
    shut.current?.focus();
    return () => { if (from?.isConnected) from.focus(); };
  }, [from]);
  /** Once its size is known it grows out of what was pressed; the ones after it are just there. */
  const grow = () => {
    const el = shown.current;
    if (grown.current || !el) return;
    grown.current = true;
    if (from?.isConnected && !still()) el.animate?.([{ transform: over(el, from), opacity: .4 }, { transform: "none", opacity: 1 }], { duration: MS, easing: EASE });
  };
  const close = () => {
    if (leaving.current) return;
    leaving.current = true;
    panel.current?.querySelector("video")?.pause();                  // silent at once, not when the fade is over
    const fade = still() ? undefined : ground.current?.animate?.([{ opacity: 1 }, { opacity: 0 }], { duration: MS - 60, easing: "ease-in", fill: "forwards" });
    if (!fade) { closeLook(); return; }
    const el = shown.current, home = source === first.current && from?.isConnected ? from : null;
    el?.animate(home ? [{ transform: "none" }, { transform: over(el, home), opacity: 0 }] : [{ opacity: 1 }, { opacity: 0 }],
      { duration: MS - 60, easing: EASE, fill: "forwards" });
    fade.finished.then(closeLook, closeLook);
  };
  useAnswerKeys(top, { onDecline: close }, panel);
  const go = (by: number) => { if (list[at + by]) useLook.setState({ at: at + by }); };
  const keys = (e: KeyboardEvent) => {
    // A video's own keys move within it.
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !(e.target instanceof HTMLVideoElement)) { e.preventDefault(); go(e.key === "ArrowLeft" ? -1 : 1); return; }
    if (e.key !== "Tab" || !panel.current) return;
    const all = Array.from(panel.current.querySelectorAll<HTMLElement>("button, video"));
    const [start, end] = [all[0], all[all.length - 1]];
    if (e.shiftKey && document.activeElement === start) { e.preventDefault(); end.focus(); }
    else if (!e.shiftKey && document.activeElement === end) { e.preventDefault(); start.focus(); }
  };
  // A press anywhere but on a button, the menu or the video puts it away.
  const press = (e: MouseEvent) => { if (!(e.target as Element).closest("button, video, [role=menu]")) close(); };
  const fit = "max-h-[calc(100vh-112px)] max-w-[calc(100vw-144px)] rounded-[10px]";
  return createPortal(
    <div ref={panel} role="dialog" aria-modal="true" aria-label={name} data-testid="look" onKeyDown={keys} onClick={press} className="fixed inset-0 z-[210]">
      <div ref={ground} className="absolute inset-0 bg-black/[0.94]" aria-hidden />
      <div className="absolute inset-0 grid cursor-zoom-out overflow-auto">
        <div ref={shown} key={at} className="m-auto">
          {error ? <p role="alert" className="text-[13px] text-white/75">{t(error)}</p>
            : !loaded ? <p role="status" className="text-[13px] text-white/60">{t("workbench.loading")}</p>
            : isVideo(source) ? <video src={loaded.url} controls autoPlay playsInline onLoadedMetadata={grow} onError={() => setError("workbench.noPreview")} className={`cursor-auto ${fit}`} data-testid="look-video" />
            : <img src={loaded.url} alt={name} onLoad={grow} onError={() => setError("workbench.noPreview")} data-testid="look-image"
              className={`bg-background ${actual ? "max-w-none" : `object-contain ${fit}`}`} />}
        </div>
      </div>
      <span className="pointer-events-none absolute left-5 top-4 max-w-[60vw] truncate text-[13px] leading-9 text-white/75">{isolate(name)}</span>
      <span className="absolute right-4 top-4 flex gap-1">
        <More key={at} source={source} blob={loaded?.blob ?? null} actual={actual} onActual={() => setActual((v) => !v)} />
        <button ref={shut} type="button" aria-label={t("kit.close")} onClick={close} data-testid="look-close" className={`${GLASS} h-9 w-9`}><X size={18} aria-hidden /></button>
      </span>
      {list.length > 1 && ([[-1, "previous", ChevronLeft, "left-4"], [1, "next", ChevronRight, "right-4"]] as const).map(([by, key, Icon, side]) =>
        <button key={key} type="button" aria-label={t(`look.${key}`)} aria-disabled={!list[at + by]} onClick={() => go(by)} data-testid={`look-${key}`}
          className={`${GLASS} absolute top-1/2 h-11 w-11 -translate-y-1/2 aria-disabled:pointer-events-none aria-disabled:opacity-0 ${side}`}><Icon size={22} aria-hidden /></button>)}
    </div>, document.body);
}

/** Mounted once (App): what is shown large, if anything is. */
export default function LookHost() {
  const { list, at, from } = useLook();
  return list[at] ? <Look list={list} at={at} from={from} /> : null;
}
