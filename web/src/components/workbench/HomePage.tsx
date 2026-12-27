import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ProviderConfig } from "../../api/client.types";
import type { ConversationFile } from "../../api/files";
import DotMark from "../kit/DotMark";
import { BranchLine, gitError, Heading, PrLine, quiet, Turn } from "./changeRows";
import type { ChangesAt } from "./ChangesPage";
import HomeFoot from "./HomeFoot";
import { FileGrid, newestFirst } from "./MadeFiles";
import type { Changes } from "./useChanges";

/** What the page shows of each before "All": it keeps its height however long the conversation gets. */
export const FILES_SHOWN = 8, TURNS_SHOWN = 3, PATHS_AT_HOME = 3, PRS_SHOWN = 3;

/**
 * This conversation's page, the panel's first (v0.1.69; the owner's mock of 2026-12-24, after Overview of v0.1.64): what
 * it made, what it changed, and at the foot the rules of its folders and the room it takes. Nothing of another
 * conversation: the one exception, the whole branch of a code folder, says so.
 */
export default function HomePage({ conversationId, files, ready, changes, home, configs, onAllFiles, onAllChanges }: {
  conversationId: string; files: ConversationFile[]; ready: boolean; changes: Changes; home: string | null; configs: ProviderConfig[];
  onAllFiles: () => void; onAllChanges: (at: ChangesAt) => void;
}) {
  const { t } = useTranslation();
  const made = useMemo(() => newestFirst(files), [files]);
  const { turns, repo } = changes;
  // The newest turn stands open until one is pressed.
  const [picked, setPicked] = useState<number | null | undefined>(undefined);
  const open = picked === undefined ? turns[0]?.run_id : picked;
  const branch = !!repo && (gitError(repo) || repo.files.length > 0 || repo.commits.length > 0 || repo.prs.length > 0);
  const empty = made.length === 0 && turns.length === 0 && !branch;
  const all = (run: () => void, testId: string) => <button type="button" className={`${quiet} -mr-1.5`} onClick={run} data-testid={testId}>{t("panelHome.all")}</button>;
  return <div className="flex h-full min-h-0 flex-col" data-testid="overview-tab">
    <div className="min-h-0 flex-1 overflow-y-auto px-[18px] pb-5 pt-1">
      {empty && ready && changes.ready && <div className="flex h-full flex-col items-center justify-center gap-4 pb-10 text-center text-[13px] text-muted-foreground" data-testid="home-empty">
        <DotMark mark="wait" size={54} className="text-foreground" />{t("panelHome.empty")}</div>}
      {made.length > 0 && <section data-testid="overview-deliverables">
        <Heading title={t("panelHome.made")} note={made.length}>{made.length > FILES_SHOWN && all(onAllFiles, "home-all-files")}</Heading>
        <FileGrid files={made.slice(0, FILES_SHOWN)} among={made} testId="conv-files" /></section>}
      {turns.length > 0 && <section data-testid="overview-changes" className={made.length > 0 ? "mt-6" : ""}>
        <Heading title={t("panelHome.changed")} note={t("panelHome.turns", { count: turns.length })}>
          {(turns.length > TURNS_SHOWN || branch) && all(() => onAllChanges({ part: "mine" }), "home-all-changes")}</Heading>
        <ul>{turns.slice(0, TURNS_SHOWN).map((turn) => <Turn key={turn.run_id} turn={turn} conversationId={conversationId} open={open === turn.run_id}
          onToggle={() => setPicked(open === turn.run_id ? null : turn.run_id)} cap={PATHS_AT_HOME} onChanged={changes.reload}
          onMore={() => onAllChanges({ part: "mine", runId: turn.run_id })} />)}</ul></section>}
      {branch && repo && <section data-testid="home-branch" className={empty ? "" : "mt-6"}>
        <Heading title={t("panelHome.branch")} note={t("panelHome.branchNote")} />
        {gitError(repo) ? <p className="text-[13px] leading-relaxed text-muted-foreground" data-testid="repo-error">
          {t(repo.error === "no_git" ? "workbench.repoNoGit" : "workbench.repoUnreadable")}</p>
          : <><BranchLine repo={repo} onOpen={() => onAllChanges({ part: "branch" })} />
            {repo.branch && <ul>{repo.prs.slice(0, PRS_SHOWN).map((pr) => <PrLine key={pr.number} pr={pr} slug={repo.github} />)}</ul>}</>}
      </section>}
    </div>
    <HomeFoot conversationId={conversationId} home={home} files={files.length} configs={configs} />
  </div>;
}
