import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { FolderClosed, ScrollText } from "lucide-react";
import type { ProviderConfig } from "../../api/client.types";
import { lessonsApi } from "../../api/lessons";
import { baseName, dirName } from "../../lib/fileKinds";
import { useWorkbench } from "../../stores/workbenchStore";
import { isolate } from "../CapabilitySwitches";
import { PART_LABEL, ringRows } from "../models/ConversationModelChip";
import { useConversationModel } from "../models/useConversationModel";

/** The parts of the bar, from the one that takes most to the one that takes least: one colour, lighter each time. */
const SHADES = [1, .62, .4, .25, .15];
const slot = "flex h-[30px] items-center gap-1.5 rounded-[9px] px-2 text-[12px] tabular-nums text-muted-foreground transition-colors hover:bg-foreground/5 hover:text-foreground aria-expanded:bg-fill aria-expanded:text-foreground";

/**
 * The foot of this conversation's page: the rules files its folders carry (L11-0), and how much of the model's room it
 * takes (K4b). Each opens a sheet above it. Nothing stands here until one of them has something to say.
 */
export default function HomeFoot({ conversationId, home, files, configs }: { conversationId: string; home: string | null; files: number; configs: ProviderConfig[] }) {
  const { t, i18n } = useTranslation();
  const openReader = useWorkbench((s) => s.openReader);
  const { pct, lastInput, parts, window: room } = useConversationModel(conversationId, configs);
  const [found, setFound] = useState<{ id: string; enabled: boolean; files: { file: string; text: string }[] } | null>(null);
  const [open, setOpen] = useState<"rules" | "usage" | null>(null);
  useEffect(() => {
    let alive = true;
    Promise.resolve().then(() => lessonsApi.folderRules(conversationId))
      .then((r) => { if (alive) setFound({ id: conversationId, enabled: r.enabled, files: r.files }); })
      .catch(() => { /* nothing said: rules are context */ });
    return () => { alive = false; };
  }, [conversationId, files, home]);
  const rules = found?.id === conversationId && (!found.enabled || found.files.length > 0) ? found : null;
  if (!rules && pct == null) return null;
  const fmt = (n: number) => n.toLocaleString(i18n.resolvedLanguage || undefined);
  const rows = ringRows(parts, lastInput).sort((a, b) => b.tokens - a.tokens);
  const toggle = (id: "rules" | "usage") => setOpen(open === id ? null : id);
  return <footer className="shrink-0 border-t border-border" data-testid="home-foot">
    {open === "rules" && rules?.enabled && <div className="unfold-in max-h-60 overflow-y-auto px-[18px] pb-1 pt-3" data-testid="foot-rules">
      <p className="pb-1.5 text-[12px] leading-relaxed text-muted-foreground">{t("panelHome.rulesNote")}</p>
      <ul>{rules.files.map((f) => <li key={f.file} data-testid="overview-rules-file"><button type="button" title={isolate(f.file)}
        onClick={() => openReader({ kind: "text", name: f.file, text: f.text })}
        className="-mx-2 flex h-9 w-[calc(100%+16px)] items-center gap-2 rounded-lg px-2 text-left text-[13px] transition-colors hover:bg-foreground/[0.04]">
        <FolderClosed size={15} strokeWidth={1.6} className="shrink-0 text-muted-foreground" aria-hidden />
        <span className="flex min-w-0 items-baseline gap-1.5"><span className="truncate">{isolate(baseName(dirName(f.file)) || f.file)}</span>
          <span className="shrink-0 text-[12px] text-subtle-foreground">{isolate(baseName(f.file))}</span></span></button></li>)}</ul></div>}
    {open === "usage" && pct != null && <div className="unfold-in max-h-60 overflow-y-auto px-[18px] pb-2 pt-3" data-testid="overview-context">
      <div className="flex items-baseline justify-between gap-3 text-[13px]"><span>{t("panelHome.usage")}</span>
        <span className="text-[12px] tabular-nums text-muted-foreground">{fmt(lastInput!)} / {fmt(room!)}</span></div>
      <div className="my-2.5 flex h-1.5 overflow-hidden rounded-full bg-fill" aria-hidden>
        {rows.map((r, i) => <span key={r.key} className="bg-foreground" style={{ width: `${(r.tokens / room!) * 100}%`, opacity: SHADES[i] }} />)}</div>
      <ul className="text-[13px]">{rows.map((r, i) => <li key={r.key} data-testid={`overview-part-${r.key}`} className="flex h-7 items-center gap-2">
        <span className="h-2 w-2 shrink-0 rounded-[3px] bg-foreground" style={{ opacity: SHADES[i] }} aria-hidden />
        <span className="min-w-0 flex-1 truncate">{t(PART_LABEL[r.key])}</span>
        <span className="text-[12px] tabular-nums text-muted-foreground">{t("models.about", { value: fmt(r.tokens) })}</span>
        <span className="w-9 text-right text-[12px] tabular-nums text-subtle-foreground">{r.pct}%</span></li>)}</ul>
      {rows.length > 0 && <p className="pb-1 pt-1 text-[11px] text-subtle-foreground">{t("models.contextEstimated")}</p>}</div>}
    <div className="flex h-[42px] items-center gap-0.5 px-2.5">
      {rules && (rules.enabled
        ? <button type="button" className={slot} aria-expanded={open === "rules"} onClick={() => toggle("rules")} data-testid="overview-rules">
          <ScrollText size={15} strokeWidth={1.6} aria-hidden />{t("panelHome.rules", { count: rules.files.length })}</button>
        : <span className="px-2 text-[12px] text-muted-foreground" data-testid="overview-rules">{t("workbench.rulesOff")}</span>)}
      <span className="flex-1" />
      {pct != null && <button type="button" className={slot} aria-expanded={open === "usage"} onClick={() => toggle("usage")} data-testid="foot-usage"
        aria-label={`${t("panelHome.usage")} ${pct}%`} title={t("panelHome.usage")}>
        <svg width="15" height="15" viewBox="0 0 16 16" className="-rotate-90" fill="none" strokeWidth="2.2" aria-hidden>
          <circle cx="8" cy="8" r="6" stroke="currentColor" opacity=".22" />
          <circle cx="8" cy="8" r="6" stroke="currentColor" pathLength="100" strokeDasharray={`${Math.min(100, pct)} 100`} /></svg>{pct}%</button>}
    </div>
  </footer>;
}
