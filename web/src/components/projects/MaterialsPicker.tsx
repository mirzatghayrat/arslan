import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Check, Link2, Upload } from "lucide-react";
import { projectsApi, type Material } from "../../api/projects";
import { isolate } from "../../lib/outsideText";
import { inputClass } from "../companion/CompanionDialog";
import { Button, Dialog, Notice } from "../kit";
import DotMark from "../kit/DotMark";
import FileIcon from "../workbench/FileIcon";
import { dayOf, iconName, shownName, webAddress } from "./materialWords";
import type { ProjectMaterials } from "./useProjectMaterials";

/** The kinds lib/feed.ts can file; anything else would only come back as a row that says no. */
const READABLE = ".pdf,.doc,.docx,.html,.htm,.txt,.md,.markdown,.png,.jpg,.jpeg,.gif,.webp,.bmp";

/** Adding to a project: something new, or what is in Materials already. */
export default function MaterialsPicker({ project, materials: m }: { project: string; materials: ProjectMaterials }) {
  const { t, i18n } = useTranslation();
  const [all, setAll] = useState<Material[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosen, setChosen] = useState<ReadonlySet<number>>(new Set());
  const [query, setQuery] = useState("");
  const [type, setType] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);
  const [badLink, setBadLink] = useState(false);
  const [busy, setBusy] = useState(false);
  const [left, setLeft] = useState(false);
  const files = useRef<HTMLInputElement>(null);
  const search = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    setFailed(false);
    projectsApi.allMaterials().then(setAll).catch(() => setFailed(true));
  }, []);
  useEffect(load, [load]);
  useEffect(() => {                 // after the dialog has put the focus on its first button
    const timer = window.setTimeout(() => search.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, []);

  const inHere = useMemo(() => new Set(m.held?.map(row => row.id)), [m.held]);
  const types = useMemo(() => [...new Set(all?.map(row => row.type))], [all]);
  const rows = useMemo(() => {
    const wanted = query.trim().toLocaleLowerCase();
    const found = (all ?? []).filter(row => (!type || row.type === type) && row.name.toLocaleLowerCase().includes(wanted));
    return [...found.filter(row => !inHere.has(row.id)), ...found.filter(row => inHere.has(row.id))];
  }, [all, inHere, query, type]);

  const pick = (id: number) => setChosen(ids => { const next = new Set(ids); if (!next.delete(id)) next.add(id); return next; });
  async function add() {
    setBusy(true); setLeft(false);
    const missed = await m.putIn([...chosen]);
    setBusy(false);
    if (missed.length) { setChosen(new Set(missed)); setLeft(true); } else m.setPicking(false);
  }
  function addLink(event: FormEvent) {
    event.preventDefault();
    const address = webAddress(link ?? "");
    if (address) m.addLink(address); else setBadLink(true);
  }

  return <Dialog open onClose={() => m.setPicking(false)} title={t("projectMaterials.title", { project: isolate(project) })} width={560} busy={busy}
    testId="materials-picker" footer={<>
      <span className="flex-1 self-center text-[12px] text-muted-foreground" role="status">{chosen.size > 0 && t("projectMaterials.selected", { count: chosen.size })}</span>
      <Button size="md" tone="plain" className="!h-9" disabled={busy} onClick={() => m.setPicking(false)}>{t("projectMaterials.cancel")}</Button>
      <Button size="md" tone="primary" className="!h-9" disabled={busy || !chosen.size} data-testid="picker-add" onClick={() => void add()}>
        {chosen.size ? t("projectMaterials.addCount", { count: chosen.size }) : t("projectMaterials.putIn")}</Button></>}>
    <div className="flex flex-col gap-2.5 border-b border-border px-5 py-4">
      <div className="flex flex-wrap gap-2">
        <Button tone="outline" className="!h-8 !px-3 !text-[13px]" onClick={() => files.current?.click()}><Upload size={14} aria-hidden />{t("projectMaterials.choose")}</Button>
        <Button tone="outline" className="!h-8 !px-3 !text-[13px]" aria-expanded={link !== null}
          onClick={() => setLink(now => now === null ? "" : null)}><Link2 size={14} aria-hidden />{t("projectMaterials.paste")}</Button>
      </div>
      {link !== null && <form className="flex gap-2" onSubmit={addLink}>
        <input autoFocus className={`${inputClass} !py-1.5`} value={link} placeholder="https://example.com" aria-label={t("projectMaterials.linkLabel")} aria-invalid={badLink}
          onChange={event => { setLink(event.target.value); setBadLink(false); }} />
        <Button type="submit" tone="primary" className="!h-auto !px-3 !text-[13px]" disabled={!link.trim()}>{t("projectMaterials.putIn")}</Button></form>}
      {badLink && <p role="alert" className="text-[12px] text-danger-strong">{t("projectMaterials.notLink")}</p>}
      <p className="text-[12px] text-muted-foreground"><span className="block">{t("projectMaterials.newNote")}</span><span className="block">{t("feed.image_goes_to_model")}</span></p>
      <input ref={files} type="file" multiple accept={READABLE} className="hidden" data-testid="picker-files"
        onChange={event => { const list = Array.from(event.target.files ?? []); event.target.value = ""; if (list.length) m.addFiles(list); }} />
    </div>
    <div className="flex flex-col gap-2.5 px-5 pt-4">
      <span className="text-[12px] text-muted-foreground">{t("projectMaterials.already")}</span>
      <div className="flex flex-wrap items-center gap-2">
        <input ref={search} type="search" className={`${inputClass} !w-auto min-w-[180px] flex-1 !py-1.5`} value={query} placeholder={t("projectMaterials.search")}
          aria-label={t("projectMaterials.search")} onChange={event => setQuery(event.target.value)} />
        {types.length > 1 && <div role="group" aria-label={t("projectMaterials.types")} className="flex max-w-full gap-0.5 overflow-x-auto rounded-[10px] bg-fill p-[3px]">
          {[null, ...types].map(kind => <button key={kind ?? ""} type="button" aria-pressed={type === kind} onClick={() => setType(kind)}
            className={`shrink-0 rounded-[7px] px-2.5 py-1 text-[12px] ${type === kind ? "bg-surface text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
            {kind ?? t("projectMaterials.all")}</button>)}</div>}
      </div>
    </div>
    <div className="mt-2 max-h-[min(340px,38vh)] min-h-[120px] overflow-y-auto border-b border-border px-2 pb-2" data-testid="picker-list">
      {failed ? <div className="px-3 py-2"><Notice tone="error" action={<Button size="sm" onClick={load}>{t("projectMaterials.retry")}</Button>}>{t("projectMaterials.failed")}</Notice></div>
        : !all ? <p role="status" className="flex items-center gap-2 px-3 py-3 text-[13px] text-muted-foreground"><DotMark mark="look" size={16} />{t("projectMaterials.loading")}</p>
        : !rows.length ? <p className="px-3 py-9 text-center text-[13px] text-muted-foreground">{t(all.length ? "projectMaterials.none" : "projectMaterials.nothing")}</p>
        : rows.map(row => {
          const words = <><FileIcon name={iconName(row.name)} size={16} /><span className="min-w-0 flex-1 truncate" title={row.name}>{shownName(row.name)}</span></>;
          const line = "flex w-full items-center gap-3 rounded-[10px] px-3 py-2 text-left text-[13px]";
          return inHere.has(row.id)
            ? <div key={row.id} className={`${line} pl-[38px] opacity-50`}>{words}<span className="shrink-0 text-[12px]">{t("projectMaterials.inHere")}</span></div>
            : <button key={row.id} type="button" role="checkbox" aria-checked={chosen.has(row.id)} disabled={busy} className={`${line} hover:bg-fill`} onClick={() => pick(row.id)}>
              <span aria-hidden className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border ${chosen.has(row.id) ? "border-foreground bg-foreground text-background" : "border-border-strong"}`}>
                {chosen.has(row.id) && <Check size={11} strokeWidth={3} />}</span>
              {words}{row.added_at && <span className="shrink-0 text-[12px] text-muted-foreground">{t("projectMaterials.added", { day: dayOf(row.added_at, i18n.language) })}</span>}</button>;
        })}
    </div>
    {left && <p role="alert" className="px-5 pt-3 text-[12px] text-danger-strong">{t("projectMaterials.notAll")}</p>}
  </Dialog>;
}
