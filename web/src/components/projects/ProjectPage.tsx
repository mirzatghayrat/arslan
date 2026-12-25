import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronLeft, FileText, Folder, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { companionApi, type Project } from "../../api/companion";
import { openCheckpointsOf, projectsApi, type Leftover, type Level, type Material, type Plan, type ProjectEvent } from "../../api/projects";
import { OPEN_CONVERSATION_EVENT } from "../../lib/openConversation";
import { Button, Dialog, Notice, Tag, confirmSheet, toast, windowGuard } from "../kit";
import LeftoverSheet from "./LeftoverSheet";
import { ProjectEditor } from "../companion/ProjectsSection";
import { companionError } from "../companion/errors";
import LevelMap from "./LevelMap";
import PlanProposalCard from "./PlanProposalCard";
import RetroCard from "./RetroCard";
import { templateOf } from "./NewProject";
import PlanEditor, { planIsValid } from "./PlanEditor";
import { daysSince, evidenceText } from "./projectUi";
import { treeOrder } from "../../lib/subTree";

/** Arslan's changed plan, waiting on the page. It comes and goes as a card of the conversation does: for a moment after, nothing answers a
 *  card of the window (kit/guard.ts), so a press or a click already on its way is not for it. */
function WaitingPlan(props: Parameters<typeof PlanProposalCard>[0]) {
  const place = useRef({}).current;
  const { id } = props.proposal;
  useLayoutEffect(() => { windowGuard.shown(id, place); return () => windowGuard.shown(null, place); }, [id, place]);
  return <PlanProposalCard {...props} />;
}

type Tab = "levels" | "conversations" | "files" | "materials" | "settings";

/**
 * Layer 2 (0.1.56 §1): one project — its level map, the current level's checkpoints with
 * their evidence, what to do next, what Arslan did (each undoable), and its conversations,
 * folder, materials and settings.
 */
export default function ProjectPage({ projectId, onBack, onStart, onPlan, onChanged }: {
  projectId: string; onBack: () => void; onStart: (project: Project, prefill?: string, checkpointId?: string) => Promise<void>;
  onPlan: (project: Project) => void; onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [project, setProject] = useState<Project | null>(null);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [events, setEvents] = useState<ProjectEvent[]>([]);
  const [conversations, setConversations] = useState<Awaited<ReturnType<typeof projectsApi.conversations>>>([]);
  const [files, setFiles] = useState<Awaited<ReturnType<typeof projectsApi.files>> | null>(null);
  const [tab, setTab] = useState<Tab>("levels");
  const [editing, setEditing] = useState<Level[] | null>(null);
  const [settings, setSettings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 0.1.58 §5: the open checkpoints the "提前过关…" sheet asks about (null = closed).
  const [leftover, setLeftover] = useState<{ id: string; text: string }[] | null>(null);
  const [materials, setMaterials] = useState<Material[]>([]);
  // #1378: whole types were linked before v0.1.69 — this visit says what the project holds now, and no later one does.
  const [materialsNotice, setMaterialsNotice] = useState(false);

  const load = useCallback(async () => {
    try {
      const [all, p, ev, conv, held] = await Promise.all([companionApi.projects(true), projectsApi.plan(projectId),
        projectsApi.events(projectId, 40), projectsApi.conversations(projectId), projectsApi.materials(projectId)]);
      const found = all.find(x => x.id === projectId) ?? null;
      setProject(found); setPlan(p); setEvents(ev); setConversations(conv); setMaterials(held);
      if (found?.materials_notice && held.length) {
        setMaterialsNotice(true);
        void projectsApi.materialsNoticeShown(projectId).catch(() => undefined);     // not recorded: it says it again
      }
    } catch (cause) { setError(companionError(cause)); }
  }, [projectId]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (tab !== "files") return;
    projectsApi.files(projectId).then(setFiles).catch(() => setFiles(null));
  }, [tab, projectId]);

  /** Clear the current level; with checkpoints open, only after the sheet's answer. */
  async function clear(choice?: { leftover: Leftover; note?: string }) {
    setBusy(true); setError(null);
    try {
      await projectsApi.advance(projectId, choice);
      setLeftover(null);
      const latest = (await projectsApi.events(projectId, 5)).find(e => e.kind === "advance" && e.outcome == null);
      toast(next ? t("projectsUI.clearedTo", { next: next.name }) : t("projectsUI.clearedLast"), latest ? {
        action: { label: t("projectsUI.undo"), onClick: () => void act(() => projectsApi.undo(projectId, latest.id)) } } : {});
      await load(); onChanged();
    } catch (cause) {
      const open = openCheckpointsOf(cause);
      if (open) setLeftover(open);          // something was left open meanwhile: ask
      else setError(companionError(cause));
    } finally { setBusy(false); }
  }

  async function act(op: () => Promise<unknown>) {
    setBusy(true); setError(null);
    try { await op(); await load(); onChanged(); } catch (cause) { setError(companionError(cause)); }
    finally { setBusy(false); }
  }

  /** Out of this project only, and back with one click. */
  function takeOut(m: Material) {
    return act(async () => {
      const { stopped } = await projectsApi.takeMaterialOut(projectId, m.id);
      toast(t(stopped.length ? "projectsUI.tookOutStops" : "projectsUI.tookOut", { name: m.name }), {
        action: { label: t("projectsUI.undo"), onClick: () => void act(() => projectsApi.putMaterial(projectId, m.id)) } });
    });
  }

  if (!project || !plan) return <section className="p-8 text-[13px] text-muted-foreground" role="status">
    {error ? <Notice tone="error">{t(error)}</Notice> : t("companion.loading")}</section>;

  const levels = plan.levels;
  const currentIndex = levels.findIndex(lv => lv.state === "current");
  const current = currentIndex >= 0 ? levels[currentIndex] : null;
  const left = levels.filter(lv => lv.state !== "cleared").length;
  const nextBest = current?.checkpoints.find(cp => cp.state !== "done") ?? null;
  // 0.1.58 §5: every clear is listed with its undo — yours too, not only Arslan's.
  const recent = events.filter(e => e.outcome !== "undone" && (e.kind === "advance" ? e.actor === "arslan" || e.actor === "user"
    : e.kind === "tick" && e.actor === "arslan"));
  const next = currentIndex >= 0 ? levels[currentIndex + 1] ?? null : null;
  const openCps = current?.checkpoints.filter(cp => cp.state !== "done") ?? [];
  const planChanges = events.filter(e => e.kind === "plan_change").length;
  const days = daysSince(current?.started_at);
  const ended = plan.stage === "done" || plan.stage === "dropped";

  const tabs: { key: Tab; label: string }[] = [
    { key: "levels", label: t("projectsUI.tab_levels") },
    { key: "conversations", label: t("projectsUI.tab_conversations", { count: conversations.length }) },
    { key: "files", label: t("projectsUI.tab_files") },
    { key: "materials", label: t("projectsUI.tab_materials") },
    { key: "settings", label: t("projectsUI.tab_settings") },
  ];

  return (
    <section className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto px-5 py-4 sm:px-8" data-testid="project-page">
      <button type="button" onClick={onBack} className="inline-flex items-center gap-1 self-start text-[12px] text-muted-foreground hover:text-foreground"
        data-testid="project-back"><ChevronLeft size={13} />{t("projectsUI.title")}</button>
      <header className="flex flex-wrap items-start gap-4">
        <div className="min-w-0 flex-1">
          <h1 className="text-[20px] font-bold leading-tight">{project.name}</h1>
          <p className="mt-0.5 text-[12.5px] text-muted-foreground">{t(`projectsUI.type_${templateOf(project.template, project.kind)}`)}
            {project.finish_line ? <> · {t("projectsUI.finishLine")}{project.finish_line}</> : null}</p>
        </div>
        {levels.length > 0 && <span className="text-right" data-testid="project-left">
          <span className="block text-[22px] font-bold leading-tight">
            {plan.stage === "done" ? t("projectsUI.allClear") : t("projectsUI.left", { count: left })}</span></span>}
        <Button tone="primary" size="sm" onClick={() => void onStart(project)} data-testid="project-new-conversation">
          <Plus size={13} />{t("projectsUI.newConversation")}</Button>
      </header>

      <nav role="tablist" className="flex gap-1 border-b border-border">
        {tabs.map(x => <button key={x.key} role="tab" aria-selected={tab === x.key} type="button" data-testid={`project-tab-${x.key}`}
          onClick={() => setTab(x.key)} className={`-mb-px border-b-2 px-3 py-2 text-[13px] ${tab === x.key
            ? "border-foreground font-semibold" : "border-transparent text-muted-foreground hover:text-foreground"}`}>{x.label}</button>)}
      </nav>
      {error && <Notice tone="error">{t(error)}</Notice>}
      {materialsNotice && materials.length > 0 && <Notice testId="project-materials-notice"
        action={tab !== "materials" && <Button size="sm" onClick={() => setTab("materials")}>{t("projectsUI.seeMaterials")}</Button>}>
        {t("projectsUI.materialsKept", { count: materials.length })} {t("projectsUI.materialsUse")}</Notice>}

      {tab === "levels" && !levels.length && (
        <Notice tone="info" title={t("projectsUI.noPlan")} action={<Button size="sm" onClick={() => onPlan(project)}>{t("projectsUI.planIt")}</Button>}>
          {t("projectsUI.noPlanBody")}</Notice>)}

      {tab === "levels" && levels.length > 0 && <>
        {plan.plan_proposal && <WaitingPlan key={plan.plan_proposal.id} projectId={projectId} proposal={plan.plan_proposal}
          onDone={() => { void load(); onChanged(); }} />}
        {plan.stage === "done" && <RetroCard projectId={projectId} />}
        <LevelMap levels={levels} />
        {plan.stage === "idea" && <Notice tone="info" title={t("projectsUI.notStarted")}
          action={<Button size="sm" disabled={busy} onClick={() => void act(() => projectsApi.stage(projectId, { stage: "active" }))}
            data-testid="project-start">{t("projectsUI.start")}</Button>}>{t("projectsUI.notStartedBody")}</Notice>}
        <div className="flex flex-col gap-5 lg:flex-row">
          <div className="flex min-w-0 flex-1 flex-col gap-3">
            {current && <>
              <div className="flex flex-wrap items-baseline gap-2.5">
                <h2 className="text-[15px] font-bold">{t("projectsUI.levelTitle", { n: currentIndex + 1, name: current.name })}</h2>
                {current.description && <span className="text-[12px] text-muted-foreground">{current.description}</span>}
                {days !== null && <span className="text-[12px] text-subtle-foreground">{t("projectsUI.dayIn", { days: days + 1 })}</span>}
              </div>
              <ul className="overflow-hidden rounded-xl border border-border bg-background" data-testid="project-checkpoints">
                {current.checkpoints.map(cp => <li key={cp.id} className="flex items-center gap-3 border-t border-border px-4 py-2.5 first:border-t-0">
                  <input type="checkbox" className="h-4 w-4 accent-foreground" checked={cp.state === "done"} disabled={busy || ended}
                    aria-label={cp.text} data-testid={`checkpoint-${cp.id}`}
                    onChange={e => void act(() => projectsApi.tick(projectId, cp.id!, e.target.checked))} />
                  <span className={`min-w-0 flex-1 text-[13.5px] ${cp.state === "done" ? "text-muted-foreground" : ""}`}>{cp.text}</span>
                  {cp.progress && <span className="font-mono text-[11px] text-info-strong">{cp.progress}</span>}
                  {cp.state === "done" && cp.evidence && <span className="max-w-[45%] truncate text-[12px] text-subtle-foreground"
                    title={evidenceText(t, cp.evidence)}>{evidenceText(t, cp.evidence)}</span>}
                </li>)}
                <li className="border-t border-border px-4 py-2.5 text-[12.5px] text-muted-foreground first:border-t-0">
                  {current.clear_condition ? t("projectsUI.condition", { text: current.clear_condition }) : t("projectsUI.noCondition")}</li>
              </ul>
              {nextBest && !ended && <div className="flex flex-wrap items-center gap-3 rounded-xl bg-info-soft px-3.5 py-2.5" data-testid="project-next">
                <span className="min-w-0 flex-1 text-[13px]">{t("projectsUI.nextBest", { text: nextBest.text })}</span>
                <Button size="sm" tone="primary" onClick={() => void onStart(project, t("projectsUI.handOffText", {
                  checkpoint: nextBest.text, level: current.name, project: project.name }), nextBest.id)} data-testid="project-hand-off">
                  {t("projectsUI.handOff")}</Button></div>}
              {!ended && (openCps.length === 0
                ? <Button size="sm" tone="primary" className="self-start" disabled={busy} data-testid="project-clear-level"
                    onClick={() => void clear()}>{next ? t("projectsUI.clearNext", { next: next.name }) : t("projectsUI.clearLast")}</Button>
                : <Button size="sm" className="self-start" disabled={busy} data-testid="project-clear-early"
                    onClick={() => setLeftover(openCps.map(cp => ({ id: cp.id, text: cp.text })))}>{t("projectsUI.clearEarly")}</Button>)}
              {leftover && current && <LeftoverSheet level={current.name} next={next?.name ?? null} open={leftover} busy={busy}
                onCancel={() => setLeftover(null)} onConfirm={(choice, note) => void clear({ leftover: choice, note: note.trim() || undefined })} />}
            </>}
            {!current && plan.stage === "active" && <Notice tone="info" title={t("projectsUI.allClear")}>{t("projectsUI.markDoneHint")}</Notice>}
          </div>

          <aside className="flex w-full shrink-0 flex-col gap-3 lg:w-[300px]">
            <div className="flex flex-col gap-1.5">
              <h3 className="px-1 text-[12px] font-semibold text-muted-foreground">{t("projectsUI.recent")}</h3>
              <ul className="overflow-hidden rounded-xl border border-border bg-background" data-testid="project-recent">
                {recent.slice(0, 6).map(e => <li key={e.id} className="flex items-start gap-2 border-t border-border px-3.5 py-2.5 first:border-t-0">
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="text-[13px]">{e.kind === "tick" ? t("projectsUI.recentTick", { text: e.payload.text ?? "" })
                      : t(e.actor === "user" ? "projectsUI.recentAdvanceYou" : "projectsUI.recentAdvance",
                        { level: e.payload.level ?? "", next: e.payload.next ?? "" })}</span>
                    {e.payload.evidence && <span className="text-[12px] text-subtle-foreground">{t("projectsUI.ev", { text: evidenceText(t, e.payload.evidence) })}</span>}
                  </span>
                  <button type="button" disabled={busy} className="shrink-0 text-[12px] text-muted-foreground hover:text-foreground"
                    data-testid={`project-undo-${e.id}`} onClick={() => void act(() => projectsApi.undo(projectId, e.id))}>{t("projectsUI.undo")}</button>
                </li>)}
                {!recent.length && <li className="px-3.5 py-2.5 text-[12.5px] text-subtle-foreground">{t("projectsUI.noRecent")}</li>}
              </ul>
            </div>
            {planChanges > 0 && <span className="px-1 text-[12px] text-subtle-foreground">{t("projectsUI.planChanged", { count: planChanges })}</span>}
            <div className="flex flex-wrap gap-1.5">
              {!ended && <Button size="sm" disabled={busy} data-testid="project-edit-plan" onClick={() => setEditing(levels.map(lv => ({ ...lv })))}>
                {t("projectsUI.editPlan")}</Button>}
              {!ended && <Button size="sm" disabled={busy} onClick={() => void act(() => projectsApi.stage(projectId, { paused: !plan.paused }))}
                data-testid="project-pause">{t(plan.paused ? "projectsUI.resume" : "projectsUI.pause")}</Button>}
              {!ended && <Button size="sm" disabled={busy} data-testid="project-done"
                onClick={() => void act(() => projectsApi.stage(projectId, { stage: "done" }))}>{t("projectsUI.markDone")}</Button>}
              {!ended && <Button size="sm" tone="plain" disabled={busy} data-testid="project-drop" onClick={async () => {
                if (await confirmSheet({ title: t("projectsUI.dropTitle"), body: t("projectsUI.dropBody"), action: t("projectsUI.drop"), destructive: false }))
                  await act(() => projectsApi.stage(projectId, { stage: "dropped" }));
              }}>{t("projectsUI.drop")}</Button>}
              {ended && <Button size="sm" disabled={busy} data-testid="project-reopen"
                onClick={() => void act(() => projectsApi.stage(projectId, { stage: "active" }))}>{t("projectsUI.reopen")}</Button>}
            </div>
          </aside>
        </div>
      </>}

      {tab === "conversations" && <ul className="overflow-hidden rounded-xl border border-border bg-background" data-testid="project-conversations">
        {/* SUB5d: a conversation's sub-sessions are listed under it. */}
        {treeOrder(conversations).map(({ row: c, depth }) => <li key={c.conversation_id} data-depth={depth || undefined}
          className={depth ? "" : "border-t border-border first:border-t-0"}>
          <button type="button" className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-fill"
            style={depth ? { paddingLeft: 16 + depth * 18 } : undefined}
            onClick={() => window.dispatchEvent(new CustomEvent(OPEN_CONVERSATION_EVENT, { detail: c.conversation_id }))}>
            <span className="min-w-0 flex-1 truncate text-[13.5px]">{c.opening ?? t("projectsUI.untitled")}</span>
            <span className="shrink-0 text-[12px] text-subtle-foreground">{c.last_at ? new Date(c.last_at).toLocaleDateString() : ""}</span>
          </button></li>)}
        {!conversations.length && <li className="px-4 py-6 text-center text-[13px] text-subtle-foreground">{t("projectsUI.noConversations")}</li>}
      </ul>}

      {tab === "files" && <div className="flex flex-col gap-2" data-testid="project-files">
        {!files?.folder && <Notice tone="info">{t("projectsUI.noFolder")}</Notice>}
        {files?.folder && !files.exists && !files.changed && <Notice tone="warn">{t("projectsUI.missingFolder", { folder: files.folder })}</Notice>}
        {files?.folder && files.changed && <Notice tone="warn">{t("projectsUI.folderChanged")}</Notice>}
        {files?.exists && <>
          <span className="px-1 font-mono text-[12px] text-muted-foreground">{files.folder}</span>
          <ul className="overflow-hidden rounded-xl border border-border bg-background">
            {files.entries.map(f => <li key={f.name} className="flex items-center gap-2 border-t border-border px-4 py-2 text-[13px] first:border-t-0">
              {f.dir ? <Folder size={14} className="text-subtle-foreground" /> : <FileText size={14} className="text-subtle-foreground" />}{f.name}</li>)}
          </ul>
          {files.truncated && <span className="px-1 text-[12px] text-subtle-foreground">{t("projectsUI.truncated", { count: files.entries.length })}</span>}
        </>}
      </div>}

      {tab === "materials" && <div className="flex flex-col gap-2" data-testid="project-materials">
        <p className="text-[13px] text-muted-foreground" data-testid="materials-use">{t("projectsUI.materialsUse")} {t("projectsUI.materialsStay")}{materials.length > 0 && ` ${t("projectsUI.materialsStop")}`}</p>
        {!materials.length && <Notice tone="info">{t("projectsUI.noMaterials")}</Notice>}
        {materials.length > 0 && <ul className="overflow-hidden rounded-xl border border-border bg-background">
          {materials.map(m => <li key={m.id} className="flex items-center gap-2 border-t border-border px-4 py-2 text-[13px] first:border-t-0">
            <FileText size={14} className="shrink-0 text-subtle-foreground" /><span className="min-w-0 flex-1 truncate" title={m.name}>{m.name}</span>
            <span className="shrink-0 text-[12px] text-subtle-foreground">{m.type}{m.added_at && ` · ${new Date(m.added_at).toLocaleDateString()}`}</span>
            <Button size="sm" disabled={busy} onClick={() => void takeOut(m)}>{t("projectsUI.takeOut")}</Button></li>)}
        </ul>}
      </div>}

      {tab === "settings" && <div className="flex flex-col gap-2" data-testid="project-settings">
        <dl className="grid grid-cols-[140px_1fr] gap-x-4 gap-y-1.5 text-[13px]">
          <dt className="text-muted-foreground">{t("projectsUI.typeLabel")}</dt><dd><Tag>{t(`projectsUI.type_${templateOf(project.template, project.kind)}`)}</Tag></dd>
          <dt className="text-muted-foreground">{t("projectsUI.q2")}</dt><dd>{project.finish_line ?? "—"}</dd>
          <dt className="text-muted-foreground">{t("projectsUI.q3")}</dt><dd className="font-mono text-[12px]">{project.workspace_ref ?? "—"}</dd>
        </dl>
        <Button size="sm" className="self-start" onClick={() => setSettings(true)} data-testid="project-edit">{t("projectsUI.editProject")}</Button>
      </div>}

      <Dialog open={editing !== null} onClose={() => setEditing(null)} title={t("projectsUI.editPlan")} width={720} busy={busy}
        footer={<><Button onClick={() => setEditing(null)}>{t("projectsUI.cancel")}</Button>
          <Button tone="primary" disabled={!editing || !planIsValid(editing) || busy} data-testid="project-save-plan"
            onClick={() => void act(async () => { await projectsApi.savePlan(projectId, plan.version, editing ?? []); setEditing(null); })}>
            {t("projectsUI.savePlan")}</Button></>}>
        {editing && <PlanEditor levels={editing} onChange={setEditing} />}
      </Dialog>
      {settings && <ProjectEditor project={project} onClose={() => setSettings(false)} onSaved={() => { setSettings(false); void load(); onChanged(); }} />}
    </section>
  );
}
