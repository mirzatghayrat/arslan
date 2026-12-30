import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronRight } from "lucide-react";
import { isolate } from "../CapabilitySwitches";
import type { RepoChanges as Repo } from "../../api/files";
import { baseName } from "../../lib/fileKinds";
import { useWorkbench } from "../../stores/workbenchStore";
import { BranchLine, ChangeLine, gitError, LINE, Lines, PrLine, splitPath, Turn } from "./changeRows";
import { opensDiff } from "./DiffReader";
import { Choice, FindBox, NoneFound } from "./find";
import type { Changes } from "./useChanges";
import { byDay } from "./when";

export type ChangesPart = "mine" | "branch" | "commits" | "prs";
/** What the page was asked to show: a part, and in "mine" a turn to stand open. */
export interface ChangesAt { part: ChangesPart; runId?: number }
/** A turn's files shown here before "N more" (a run can list thousands: review of #545). */
export const PATHS_SHOWN = 8;

/** The branch's files under their folders, each folder folding away. */
function BranchFiles({ repo, conversationId, folder, wanted }: { repo: Repo; conversationId: string; folder: string; wanted: string }) {
  const { t } = useTranslation();
  const openReader = useWorkbench((s) => s.openReader);
  const [shut, setShut] = useState<string[]>([]);
  const groups = new Map<string, Repo["files"]>();
  for (const f of repo.files) if (f.path.toLowerCase().includes(wanted)) { const dir = splitPath(f.path)[1]; groups.set(dir, [...(groups.get(dir) ?? []), f]); }
  if (groups.size === 0) return repo.files.length > 0 ? <NoneFound /> : null;
  return <div data-testid="repo-files">{[...groups].map(([dir, files]) => {
    const open = !shut.includes(dir);
    return <section key={dir}>
      <button type="button" aria-expanded={open} onClick={() => setShut(open ? [...shut, dir] : shut.filter((d) => d !== dir))}
        className={`${LINE} min-h-[34px] hover:bg-foreground/[0.04]`} data-testid="repo-folder">
        <ChevronRight size={14} aria-hidden className={`shrink-0 text-muted-foreground transition-transform duration-200 ${open ? "rotate-90" : ""}`} />
        <span className="min-w-0 flex-1 truncate font-medium">{dir ? isolate(dir) : t("panelHome.outer")}</span>
        <Lines added={files.reduce((n, f) => n + (f.added ?? 0), 0)} removed={files.reduce((n, f) => n + (f.removed ?? 0), 0)} /></button>
      {open && <ul className="unfold-in pl-[22px]">{files.map((f) => <ChangeLine key={f.path} path={splitPath(f.path)[0]} title={isolate(f.path)} testId="repo-file-open"
        onOpen={opensDiff(f.path) ? () => openReader({ kind: "repo-diff", conversationId, folder, path: f.path }) : undefined}>
        {f.uncommitted && <span className="shrink-0 text-[12px] text-subtle-foreground" data-testid="repo-uncommitted">{t("workbench.repoUncommitted")}</span>}
        {f.kind !== "edited" && <span className={`shrink-0 text-[12px] ${f.kind === "deleted" ? "text-danger" : "text-subtle-foreground"}`}>{t(`workbench.${f.kind}`)}</span>}
        {f.added != null && <Lines added={f.added} removed={f.removed ?? 0} />}
      </ChangeLine>)}</ul>}
    </section>;
  })}{repo.more > 0 && <p className="py-2 text-[12px] text-subtle-foreground">{t("workbench.morePaths", { count: repo.more })}</p>}</div>;
}

/**
 * Everything changed: this conversation's turns by day, and in a git repo (DIFF2, read only) the whole branch, whoever
 * changed it, with its commits and pull requests. Names, subjects and titles from the repo or GitHub are plain text
 * through isolate().
 */
export default function ChangesPage({ conversationId, changes, folder, at }: { conversationId: string; changes: Changes; folder: string; at: ChangesAt }) {
  const { t, i18n } = useTranslation();
  const { turns, reload } = changes;
  const repo = changes.repo && !gitError(changes.repo) ? changes.repo : null;
  const [part, setPart] = useState<ChangesPart>(at.part);
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<number[]>(() => (at.runId != null ? [at.runId] : turns.slice(0, 1).map((turn) => turn.run_id)));
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setPart(at.part);
    if (at.runId == null) return;
    setOpen((now) => (now.includes(at.runId!) ? now : [...now, at.runId!]));
    list.current?.querySelector(`[data-testid="overview-turn-${at.runId}"]`)?.scrollIntoView?.({ block: "start" });
  }, [at]);
  const wanted = find.trim().toLowerCase();
  const shown = repo ? part : "mine";
  const mine = turns.filter((turn) => !wanted || turn.paths.some((p) => baseName(p.path).toLowerCase().includes(wanted)));
  const commits = repo?.commits.filter((c) => c.subject.toLowerCase().includes(wanted) || c.sha.startsWith(wanted)) ?? [];
  const prs = repo?.prs.filter((pr) => pr.title.toLowerCase().includes(wanted) || `#${pr.number}`.includes(wanted)) ?? [];
  // PRs belong to a branch: none on a detached HEAD, none for a repo not on github.com.
  const hasPrs = !!repo?.github && !!repo.branch;
  return <div className="flex h-full min-h-0 flex-col" data-testid="changes-page">
    <FindBox value={find} onChange={setFind} label={t(shown === "mine" || shown === "branch" ? "panelHome.findFile" : "panelHome.find")} />
    {repo && <Choice<ChangesPart> value={part} onPick={setPart} label={t("panelHome.changed")} options={[
      { id: "mine", name: t("workbench.here") }, { id: "branch", name: t("panelHome.branchN", { count: repo.files.length + repo.more }) },
      { id: "commits", name: t("panelHome.commits") }, ...(hasPrs ? [{ id: "prs" as const, name: t("panelHome.prs") }] : [])]} />}
    <div ref={list} className="min-h-0 flex-1 overflow-y-auto px-[18px] pb-7">
      {shown === "mine" && <>
        {mine.length === 0 && wanted && <NoneFound />}
        {byDay(mine, (turn) => turn.at, i18n.language).map(({ day, items }) => <section key={day}>
          <h3 className="sticky top-0 z-10 bg-background pb-1 pt-2.5 text-[12px] text-muted-foreground">{day}</h3>
          <ul>{items.map((turn) => <Turn key={turn.run_id} turn={turn} conversationId={conversationId} open={open.includes(turn.run_id)} short cap={PATHS_SHOWN} onChanged={reload}
            onToggle={() => setOpen((now) => (now.includes(turn.run_id) ? now.filter((id) => id !== turn.run_id) : [...now, turn.run_id]))} />)}</ul></section>)}
        {!wanted && <p className="pt-6 text-[12px] text-subtle-foreground">{t("panelHome.kept")}</p>}</>}
      {repo && shown === "branch" && <div data-testid="overview-repo">
        <BranchLine repo={repo} />
        {repo.base && <p className="pb-2 pl-[23px] text-[12px] text-subtle-foreground">{t("panelHome.since", { base: isolate(repo.base) })}</p>}
        <BranchFiles repo={repo} conversationId={conversationId} folder={folder} wanted={wanted} /></div>}
      {repo && shown === "commits" && <>
        {commits.length === 0 && <NoneFound />}
        <ul data-testid="repo-commits">{commits.map((c) => <li key={c.sha} className={LINE}><span className="min-w-0 flex-1 truncate" title={isolate(c.subject)}>{isolate(c.subject)}</span>
          <code className="shrink-0 font-mono text-[11px] text-subtle-foreground">{c.sha}</code></li>)}</ul>
        {repo.commits.length >= 50 && <p className="pt-3 text-[12px] text-subtle-foreground">{t("panelHome.fifty")}</p>}</>}
      {repo && shown === "prs" && (repo.signed_in === false
        // gh's own sign-in (#588 review, F5): Settings can't do it, so say what does.
        ? <p className="py-3 text-[13px] leading-relaxed text-muted-foreground" data-testid="repo-signin">{t("workbench.repoSignIn")}</p>
        : repo.prs.length === 0 ? <p className="py-3 text-[13px] text-muted-foreground">{t(repo.prs_error ? "workbench.repoPrsUnavailable" : "workbench.repoNoPr")}</p>
          : prs.length === 0 ? <NoneFound /> : <ul>{prs.map((pr) => <PrLine key={pr.number} pr={pr} slug={repo.github} />)}</ul>)}
    </div>
  </div>;
}
