import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import type { Material } from "../../api/projects";
import { OPEN_CONVERSATION_EVENT } from "../../lib/openConversation";
import { isolate } from "../../lib/outsideText";
import { Button, Notice } from "../kit";
import DotMark from "../kit/DotMark";
import FileIcon from "../workbench/FileIcon";
import { dayOf, iconName, shownName } from "./materialWords";
import type { ProjectMaterials } from "./useProjectMaterials";

function Row({ name, under, title, action, rise = false, leaving = false }: {
  name: string; under: ReactNode; title?: string; action?: ReactNode; rise?: boolean; leaving?: boolean;
}) {
  return <li className={`material-row border-b border-border ${rise ? "material-row--in" : ""}`} data-leaving={leaving || undefined}>
    <div className="min-h-0 overflow-hidden"><div className="flex items-center gap-3 py-2.5">
      <FileIcon name={iconName(name)} size={24} />
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="truncate text-[14px]" title={name}>{shownName(name)}</span>
        <span className="flex items-center gap-1.5 text-[12px] text-muted-foreground" title={title}>{under}</span>
      </span>
      {action}
    </div></div>
  </li>;
}

/** One line: what a project may read, and the way to add to it and take from it. */
export default function MaterialsTab({ materials: m }: { materials: ProjectMaterials }) {
  const { t, i18n } = useTranslation();
  const place = useRef<HTMLDivElement>(null);
  // The rows that were there when he came stay still; one that joins them rises.
  const [before, setBefore] = useState<ReadonlySet<number> | null>(null);
  if (!before && m.held) setBefore(new Set(m.held.map(row => row.id)));
  const empty = m.held !== null && !m.held.length && !m.feeding.length;
  const add = <Button tone="primary" size="md" className="!h-8 !px-3.5 !text-[13px]" data-testid="materials-add"
    onClick={() => m.setPicking(true)}>{t("projectMaterials.add")}</Button>;

  // The button he pressed went with its row: the keyboard stays in the list, not at the top of the window.
  useEffect(() => { if (m.out && document.activeElement === document.body) place.current?.focus({ preventScroll: true }); }, [m.out]);
  const under = (row: Material) => <>{row.type}{row.added_at && <>{" · "}{t("projectMaterials.added", { day: dayOf(row.added_at, i18n.language) })}</>}</>;

  return <div ref={place} tabIndex={-1} className="flex flex-col gap-4 pt-1 focus:outline-none" data-testid="project-materials">
    <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-3">
      <p className="max-w-[62ch] flex-1 basis-[280px] text-[13px] text-muted-foreground" data-testid="materials-use">
        <span className="block">{t("projectsUI.materialsUse")}</span><span className="block">{t("projectsUI.materialsStay")}</span></p>
      {!empty && add}
    </div>
    {m.error && <Notice tone="error">{t(m.error)}</Notice>}
    {m.held === null && !m.error && <p role="status" className="flex items-center gap-2 text-[13px] text-muted-foreground">
      <DotMark mark="look" size={16} />{t("projectMaterials.loading")}</p>}
    {empty && <div className="flex flex-col items-center gap-2 rounded-2xl border border-dashed border-border-strong px-6 py-12 text-center" data-testid="materials-none">
      <span className="material-drift"><FileIcon name="" size={36} /></span>
      <b className="text-[14px]">{t("projectMaterials.emptyTitle")}</b>
      <p className="mb-2 max-w-[46ch] text-balance text-[13px] text-muted-foreground">{t("projectMaterials.emptyBody")}</p>
      {add}
    </div>}
    {(m.feeding.length > 0 || (m.held?.length ?? 0) > 0) && <ul className="border-t border-border">
      {m.feeding.map(row => <Row key={`f${row.key}`} name={row.name} rise title={row.detail}
        under={row.problem ? <span role="alert" className="text-danger-strong">{t(`projectMaterials.${row.problem}`)}</span>
          : <span role="status" className="flex items-center gap-1.5"><DotMark mark="look" size={14} className="text-foreground" />{t("projectMaterials.reading")}</span>}
        action={row.problem && <Button size="sm" tone="plain" onClick={() => m.dismiss(row.key)}>{t("projectMaterials.dismiss")}</Button>} />)}
      {m.held?.map(row => <Row key={row.id} name={row.name} under={under(row)} rise={!!before && !before.has(row.id)} leaving={m.leaving.has(row.id)}
        action={<Button size="sm" tone="plain" className="material-row__act" title={t("projectsUI.materialsStop")} disabled={m.leaving.has(row.id)}
          aria-label={`${t("projectMaterials.remove")} ${shownName(row.name)}`} onClick={() => void m.takeOut(row)}>{t("projectMaterials.remove")}</Button>} />)}
    </ul>}
    {m.out && <div role="status" className="material-out" data-testid="materials-out">
      <span className="min-w-0 flex-1">
        {m.out.stopped.length === 0 ? t("projectsUI.tookOut", { name: isolate(shownName(m.out.material.name)) }) : <>
          <span className="block">{t("projectMaterials.out", { name: isolate(shownName(m.out.material.name)) })}</span>
          <span className="block text-muted-foreground">{t("projectMaterials.stops")}{" "}
            {m.out.stopped.map((c, i) => <span key={c.conversation_id}>{i > 0 && ", "}
              <button type="button" className="text-left text-foreground underline decoration-border-strong underline-offset-[3px] hover:decoration-foreground"
                onClick={() => window.dispatchEvent(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail: c.conversation_id }))}>
                {c.title ? isolate(c.title) : t("projectsUI.untitled")}</button></span>)}</span></>}
      </span>
      <Button size="sm" tone="plain" className="!text-foreground" onClick={() => void m.undo()}>{t("projectsUI.undo")}</Button>
      {m.out.stopped.length > 0 && <button type="button" aria-label={t("projectMaterials.close")} onClick={m.closeLine}
        className="p-1 text-muted-foreground hover:text-foreground"><X size={14} aria-hidden /></button>}
    </div>}
  </div>;
}
