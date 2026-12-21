import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import type { PastedPicture } from "../api/client.types";
import { useWorkbench } from "../stores/workbenchStore";

/** How a stored user message starts each picture's line (server: pasted_images.PICTURE_LINE). */
// Written as escapes: it is a stored-format marker, not text the window shows (no-hardcoded-cjk).
export const PICTURE_LINE = "[\u56fe\u7247:";
/** A picture's full stored line (server: pasted_images._LINE): name, where it was saved, type, size and its id. */
const FULL_LINE = new RegExp(`^\\${PICTURE_LINE}(.*), saved at /.* \\(image/[A-Za-z0-9.+-]+, [^(),\\n]*, `
  + "id ([A-Za-z0-9_-]{1,100}/[^/()\\n]{1,120})\\)\\]$");

/** The user message's text with each picture line that has an id taken out, and those pictures in order. A line's id
 *  comes from the line itself (a full stored line) or from the history row's `pasted`, the entry at the same place
 *  among the picture lines, when it names the same picture. A line with no id stays text, as it was. */
export function pastedPictures(text: string, pasted?: PastedPicture[]): { text: string; pictures: { name: string; id: string }[] } {
  const pictures: { name: string; id: string }[] = [];
  const kept: string[] = [];
  let at = 0;
  for (const line of text.split("\n")) {
    if (!line.startsWith(PICTURE_LINE)) { kept.push(line); continue; }
    const full = FULL_LINE.exec(line);
    const entry = pasted?.[at++];
    if (full) pictures.push({ name: full[1], id: full[2] });
    else if (entry?.id && line === `${PICTURE_LINE}${entry.name}]`) pictures.push({ name: entry.name, id: entry.id });
    else kept.push(line);
  }
  return { text: pictures.length ? kept.join("\n").replace(/\n+$/, "") : text, pictures };
}

function Thumbnail({ name, id }: { name: string; id: string }) {
  const { t } = useTranslation();
  const openReader = useWorkbench((s) => s.openReader);
  const [url, setUrl] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    setUrl(null); setGone(false);
    api.pastedPicture(id).then((blob) => {
      if (!alive) return;
      made = URL.createObjectURL(blob);
      setUrl(made);
    }).catch(() => { if (alive) setGone(true); });
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [id]);
  if (gone) return <span className="sent-attachment__chip" title={name} data-testid="pasted-picture-gone">
    <span className="sent-attachment__details"><span className="sent-attachment__name">{name}</span>
      <span className="sent-attachment__status">{t("workbench.missing")}</span></span></span>;
  return (
    <button type="button" data-testid="pasted-picture" onClick={() => openReader({ kind: "pasted", id, name })}
      aria-label={`${t("workbench.preview")}: ${name}`} title={name}
      className="block rounded-[0.625rem] hover:opacity-90">
      {url ? <img src={url} alt={name} onError={() => setGone(true)} className="sent-attachment__img" />
        : <span className="block h-[72px] w-[96px] rounded-[0.625rem] bg-fill" />}
    </button>
  );
}

/** The pictures the user pasted into this message, saved by Arslan: small previews that open in the reader. Only
 *  Arslan's own saved copy is shown, fetched by its id. */
export default function PastedPictures({ pictures }: { pictures: { name: string; id: string }[] }) {
  if (!pictures.length) return null;
  return (
    <div className="sent-attachments" data-testid="pasted-pictures">
      {pictures.map((p, i) => <Thumbnail key={`${p.id}-${i}`} name={p.name} id={p.id} />)}
    </div>
  );
}
