import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { StoredArtifact } from "../../api/client.types";
import { mimeOf } from "../../lib/fileKinds";
import { openFile } from "../look/look";

/** Shown at once; the rest are one click away (they are no deliverables, so the workbench doesn't list them). */
export const INLINE_PICTURES = 3;

function ToolPicture({ file, onOpen }: { file: StoredArtifact; onOpen: (from: HTMLElement) => void }) {
  const { t } = useTranslation();
  const [url, setUrl] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    setUrl(null); setGone(false);
    api.downloadRunArtifact(file.run_id, file.filename).then((blob) => {
      if (!alive) return;
      made = URL.createObjectURL(new Blob([blob], { type: mimeOf(file.title) }));
      setUrl(made);
    }).catch(() => { if (alive) setGone(true); });
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [file.run_id, file.filename, file.title]);
  const source = t("workbench.toolPicture", { server: file.from_tool?.server ?? "", tool: file.from_tool?.tool ?? "" });
  return (
    <figure className="m-0 flex w-[180px] max-w-full flex-col gap-1" data-testid="tool-picture">
      {gone ? <div className="flex h-[110px] items-center justify-center rounded-lg border border-dashed border-border px-2 text-center text-[11.5px] text-subtle-foreground">
        {t("workbench.missing")}</div>
        : <button type="button" onClick={(e) => onOpen(e.currentTarget)} aria-label={`${t("workbench.preview")}: ${source}`}
          className="h-[110px] overflow-hidden rounded-lg border border-border bg-fill hover:border-border-strong">
          {url && <img src={url} alt={source} onError={() => setGone(true)} className="h-full w-full object-cover object-left-top" />}</button>}
      <figcaption className="text-[11px] leading-snug text-subtle-foreground [overflow-wrap:anywhere]">{source}</figcaption>
    </figure>
  );
}

/** Pictures connected servers' tools returned, as small previews that say where each came from. Not file cards: nobody
 *  asked for them as files. Only Arslan's own stored copy is shown, never anything the server named. */
export default function ToolPictures({ pictures = [] }: { pictures?: StoredArtifact[] }) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const row = useRef<HTMLDivElement>(null);
  // "more" goes with the click: the keyboard goes on from the first picture it brought, not from the page's top.
  useEffect(() => { if (all) row.current?.children[INLINE_PICTURES]?.querySelector("button")?.focus(); }, [all]);
  if (!pictures.length) return null;
  const sources = pictures.map((file) => ({ kind: "artifact" as const, file }));
  const shown = all ? pictures : pictures.slice(0, INLINE_PICTURES);
  return (
    <div ref={row} className="flex flex-wrap items-start gap-2" data-testid="tool-pictures">
      {shown.map((p, i) => <ToolPicture key={p.filename} file={p} onOpen={(from) => openFile(sources[i], sources, from)} />)}
      {pictures.length > shown.length && <button type="button" onClick={() => setAll(true)} data-testid="tool-pictures-more"
        className="self-center text-[12px] text-subtle-foreground hover:text-foreground">{t("workbench.morePaths", { count: pictures.length - shown.length })} ›</button>}
    </div>
  );
}
