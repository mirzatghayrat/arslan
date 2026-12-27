import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ConversationFile } from "../../api/files";
import { baseName, kindOf, type FileKind } from "../../lib/fileKinds";
import { isolate } from "../CapabilitySwitches";
import { openFile, within } from "../look/look";
import FileIcon from "./FileIcon";
import { Choice, FindBox, NoneFound } from "./find";
import { byDay, shortWhen } from "./when";

/** Newest first: by creation time when the server sent one, else the server's order reversed. */
export function newestFirst(files: ConversationFile[]): ConversationFile[] {
  return files.map((f, i) => ({ f, i }))
    .sort((a, b) => (b.f.created_at ?? "").localeCompare(a.f.created_at ?? "") || b.i - a.i)
    .map(({ f }) => f);
}

/** The files as icons with their names, four in a row, eight where the panel is wide. */
export function FileGrid({ files, among = files, dayed, testId }: { files: ConversationFile[]; /** The whole list it is a part of. */ among?: ConversationFile[]; dayed?: boolean; testId?: string }) {
  const { i18n } = useTranslation();
  return <div className="@container"><ul className="-mx-2 grid grid-cols-4 gap-x-0.5 gap-y-1 @min-[600px]:grid-cols-8" data-testid={testId}>{files.map((file) => {
    const name = baseName(file.title);
    return <li key={`${file.run_id}-${file.filename}`} className="min-w-0"><button type="button" title={isolate(name)} onClick={(e) => openFile(...within(file, among), e.currentTarget)}
      className="flex w-full flex-col items-center gap-1.5 rounded-[10px] px-1 pb-2 pt-2.5 transition-colors hover:bg-foreground/[0.04]">
      <FileIcon name={name} size={34} />
      <span className="w-full truncate text-center text-[12px]" data-testid="made-name">{isolate(name)}</span>
      <span className="-mt-1.5 h-[15px] text-[11px] tabular-nums text-subtle-foreground">{shortWhen(file.created_at, i18n.language, dayed)}</span>
    </button></li>;
  })}</ul></div>;
}

const KINDS = { doc: ["markdown", "pdf", "doc", "text"], table: ["table", "xlsx"], picture: ["image", "video"], web: ["html"] } satisfies Record<string, FileKind[]>;
type Kind = "all" | keyof typeof KINDS;
/** A slide deck opens elsewhere, so the reader has no kind for it; it is a document to whoever looks for it. */
const DECK = /\.(pptx?|key|odp|pages)$/i;
const isKind = (name: string, kind: Kind) => kind === "all" || (KINDS[kind] as FileKind[]).includes(kindOf(name)) || (kind === "doc" && DECK.test(name));

/** Every file this conversation made, by day, with a search and a choice of kind. */
export function AllFiles({ files }: { files: ConversationFile[] }) {
  const { t, i18n } = useTranslation();
  const [find, setFind] = useState("");
  const [kind, setKind] = useState<Kind>("all");
  const wanted = find.trim().toLowerCase();
  const found = newestFirst(files).filter((f) => isKind(baseName(f.title), kind) && baseName(f.title).toLowerCase().includes(wanted));
  return <div className="flex h-full min-h-0 flex-col" data-testid="all-files">
    <FindBox value={find} onChange={setFind} label={t("panelHome.findIn", { count: files.length })} />
    <Choice<Kind> value={kind} onPick={setKind} label={t("panelHome.kind")}
      options={(["all", "doc", "table", "picture", "web"] as const).map((k) => ({ id: k, name: t(`panelHome.${k}`) }))} />
    <div className="min-h-0 flex-1 overflow-y-auto px-[18px] pb-7">
      {found.length === 0 && <NoneFound />}
      {byDay(found, (f) => f.created_at, i18n.language).map(({ day, items }) => <section key={day}>
        <h3 className="sticky top-0 z-10 bg-background pb-1 pt-2.5 text-[12px] text-muted-foreground">{day}</h3><FileGrid files={items} among={found} dayed /></section>)}
    </div>
  </div>;
}
