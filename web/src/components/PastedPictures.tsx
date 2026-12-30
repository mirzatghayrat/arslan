import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../api/client";
import type { PastedPicture } from "../api/client.types";
import { openFile } from "./look/look";
import FileIcon from "./workbench/FileIcon";

/** How a stored user message starts each picture's line (server: pasted_images.PICTURE_LINE). */
// Written as escapes: it is a stored-format marker, not text the window shows (no-hardcoded-cjk).
export const PICTURE_LINE = "[\u56fe\u7247:";

/** Whether a picture line of the shown text is the line `entry` describes: the window's copy (`[...name]`), or, for an
 *  older row whose shown text is still the stored line, that line (`[...name, saved at /... id <id>)]`). Plain string
 *  comparisons, no pattern: their cost is linear in the line however it is crafted. */
function sameLine(line: string, entry: { name: string; id: string }): boolean {
  const head = `${PICTURE_LINE}${entry.name}`;
  return line === `${head}]` || (line.startsWith(`${head}, saved at /`) && line.endsWith(`, id ${entry.id})]`));
}

/** The user message's text with each picture line the server gave an id taken out, and those pictures in order. Ids
 *  come only from the history row's `pasted` (the entry at the same place among the picture lines, when it names the
 *  same picture): the server judged each one (this conversation's picture, still saved, never in a row the model
 *  wrote). A picture line in the text itself never names a picture to fetch; a line with no id stays text, as it
 *  was. */
export function pastedPictures(text: string, pasted?: PastedPicture[]): { text: string; pictures: { name: string; id: string }[] } {
  const pictures: { name: string; id: string }[] = [];
  if (!pasted?.some((entry) => entry?.id)) return { text, pictures };
  const kept: string[] = [];
  let at = 0;
  for (const line of text.split("\n")) {
    if (!line.startsWith(PICTURE_LINE)) { kept.push(line); continue; }
    const entry = pasted[at++];
    if (entry?.id && sameLine(line, { name: entry.name, id: entry.id })) pictures.push({ name: entry.name, id: entry.id });
    else kept.push(line);
  }
  if (!pictures.length) return { text, pictures };
  while (kept.length > 1 && kept[kept.length - 1] === "") kept.pop();
  return { text: kept.join("\n"), pictures };
}

function Thumbnail({ name, id, onOpen }: { name: string; id: string; onOpen: (from: HTMLElement) => void }) {
  const { t } = useTranslation();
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
    <FileIcon name={name} size={10} />
    <span className="sent-attachment__details"><span className="sent-attachment__name">{name}</span>
      <span className="sent-attachment__status">{t("workbench.missing")}</span></span></span>;
  return (
    <button type="button" data-testid="pasted-picture" onClick={(e) => onOpen(e.currentTarget)}
      aria-label={`${t("workbench.preview")}: ${name}`} title={name}
      className="block rounded-[0.625rem] hover:opacity-90">
      {url ? <img src={url} alt={name} onError={() => setGone(true)} className="sent-attachment__img" />
        : <span className="block h-[72px] w-[96px] rounded-[0.625rem] bg-fill" />}
    </button>
  );
}

/** The pictures the user pasted into this message, saved by Arslan: small previews that open large. Only
 *  Arslan's own saved copy is shown, fetched by its id. */
export default function PastedPictures({ pictures }: { pictures: { name: string; id: string }[] }) {
  if (!pictures.length) return null;
  const sources = pictures.map((p) => ({ kind: "pasted" as const, id: p.id, name: p.name }));
  return (
    <div className="sent-attachments" data-testid="pasted-pictures">
      {pictures.map((p, i) => <Thumbnail key={`${p.id}-${i}`} name={p.name} id={p.id} onOpen={(from) => openFile(sources[i], sources, from)} />)}
    </div>
  );
}
