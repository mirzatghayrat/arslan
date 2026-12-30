import { Fragment, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ChevronRight, GitBranch, GitMerge, GitPullRequest, GitPullRequestClosed, GitPullRequestDraft, type LucideIcon } from "lucide-react";
import type { ConversationChangeTurn, RepoChanges as Repo, RepoPr } from "../../api/files";
import { api } from "../../api/client";
import type { RunCheckpoint } from "../../api/client.types";
import { baseName } from "../../lib/fileKinds";
import { formatUiDateTime, formatUiTime } from "../../lib/localeFormatting";
import { openExternal, shellAvailable } from "../../lib/shell";
import { useWorkbench } from "../../stores/workbenchStore";
import { isolate } from "../CapabilitySwitches";
import { GroupHeading, groupOf, LegacyNote } from "../changes/ChangeTie";
import { toast } from "../kit";
import { afterUndoResult } from "../reply/UndoResult";
import UndoTurnSheet from "../reply/UndoTurnSheet";
import { opensDiff } from "./DiffReader";
import FileIcon from "./FileIcon";

/** One line of the panel's lists. It stands 8 px out on both sides, so its text keeps the page's one left line. */
export const LINE = "-mx-2 flex min-h-[30px] w-[calc(100%+16px)] min-w-0 items-center gap-2 rounded-lg px-2 text-left text-[13px]";
const PRESS = "transition-colors hover:bg-foreground/[0.04]";
const side = "shrink-0 text-[12px] text-subtle-foreground";
export const quiet = "rounded-md px-1.5 py-1 text-[12px] text-muted-foreground transition-colors hover:bg-foreground/5 hover:text-foreground";

/** "a/b/c.txt" as its name and the folder before it: a long path keeps its name in view. */
export function splitPath(path: string): [string, string] {
  const i = path.replace(/\/+$/, "").lastIndexOf("/");      // a whole new folder is listed as "clone/"
  return i < 0 ? [path, ""] : [path.slice(i + 1), path.slice(0, i)];
}

export function Heading({ title, note, children }: { title: string; note?: ReactNode; children?: ReactNode }) {
  return <div className="mb-1 mt-6 flex h-6 items-center gap-1.5 first:mt-0"><h3 className="text-[13px] font-medium">{title}</h3>
    {note != null && <span className="min-w-0 truncate text-[12px] tabular-nums text-subtle-foreground">{note}</span>}
    <span className="flex-1" />{children}</div>;
}

/** A changed file: its icon, name and folder, and at the right what happened to it. Pressing it shows the change. */
export function ChangeLine({ path, folder, mark, struck, title, onOpen, testId, children }: {
  path: string; folder?: string; mark?: ReactNode; struck?: boolean; title: string; onOpen?: () => void; testId?: string; children: ReactNode;
}) {
  const [name, dir] = splitPath(path);
  const parts = <>
    <FileIcon name={name} size={6} />
    <span className="flex min-w-0 flex-1 items-baseline gap-1.5"><span className="truncate" data-testid="overview-change-name">{isolate(name)}</span>
      {mark}{(dir || folder) && <span className="min-w-0 truncate text-[12px] text-subtle-foreground">{isolate(dir || folder!)}</span>}</span>
    {children}</>;
  const cls = `${LINE}${struck ? " line-through opacity-50" : ""}`;
  return <li title={title}>{onOpen ? <button type="button" className={`${cls} ${PRESS}`} data-testid={testId} onClick={onOpen}>{parts}</button>
    : <div className={cls}>{parts}</div>}</li>;
}

/**
 * One turn's changes, folded to a line. Opened: its files in the groups an undo has (changes/ChangeTie; the first group
 * needs no heading when it is the only one), and the undo itself. `cap`: files shown before "N more".
 */
export function Turn({ turn, conversationId, open, onToggle, cap, onMore, onChanged, short }: {
  turn: ConversationChangeTurn; conversationId: string; open: boolean; onToggle: () => void; cap: number; onMore?: () => void;
  onChanged: () => Promise<void>;
  /** Under a day's heading: the time alone. */
  short?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const openReader = useWorkbench((s) => s.openReader);
  const [all, setAll] = useState(false);
  const [undo, setUndo] = useState<RunCheckpoint | null>(null);
  const line = useRef<HTMLButtonElement>(null), opener = useRef<HTMLButtonElement>(null);
  const shown = all ? turn.paths : turn.paths.slice(0, cap), rest = turn.paths.length - shown.length;
  const grouped = turn.paths.some((p) => !!p.by && groupOf(p) !== "certain");
  const name = turn.at ? (short ? formatUiTime : formatUiDateTime)(turn.at, i18n.language) : t("panelHome.turn");
  const askUndo = async () => { try { setUndo(await api.runCheckpoint(turn.run_id)); } catch { toast(t("process.undoFailed")); } };
  return <li data-testid={`overview-turn-${turn.run_id}`} data-undone={turn.undone || undefined} className={turn.undone ? "opacity-60" : ""}>
    <button ref={line} type="button" aria-expanded={open} onClick={onToggle} data-testid={`turn-line-${turn.run_id}`} className={`${LINE} ${PRESS} min-h-[34px]`}>
      <ChevronRight size={14} aria-hidden className={`shrink-0 text-muted-foreground transition-transform duration-200 ${open ? "rotate-90" : ""}`} />
      <span className="min-w-0 flex-1 truncate tabular-nums">{name}</span>
      <span className={side} data-testid={turn.undone ? `overview-undone-${turn.run_id}` : undefined}>
        {turn.undone ? t("workbench.undone") : t("panelHome.files", { count: turn.paths.length })}</span></button>
    {open && <div className="unfold-in pb-2 pl-[22px]">
      {turn.paths.some((p) => !p.by) && <LegacyNote />}
      <ul>{shown.map((p, i) => <Fragment key={`${p.folder}/${p.path}`}>
        {grouped && p.by && (i === 0 || groupOf(shown[i - 1]) !== groupOf(p)) && <GroupHeading group={groupOf(p)} />}
        {/* DIFF1: a text path of a turn that can still be undone opens its line diff (made and deleted too). */}
        <ChangeLine path={p.path} folder={baseName(p.folder)} struck={p.undone} testId="overview-change-open"
          title={isolate(`${p.folder}/${p.path}`) + (p.by ? `\n${t(`workbench.by_${p.by}`)}` : "")}
          onOpen={!turn.undone && opensDiff(p.path)
            ? () => openReader({ kind: "diff", conversationId, runId: turn.run_id, folder: p.folder, path: p.path }) : undefined}
          mark={p.ci && <span className="shrink-0 self-center rounded bg-fill px-1 text-[11px] text-muted-foreground" title={t("workbench.ciFile")} data-testid="change-ci">CI</span>}>
          <span className={`shrink-0 text-[12px] ${p.kind === "deleted" ? "text-danger" : "text-subtle-foreground"}`}>{t(`workbench.${p.kind}`)}</span>
        </ChangeLine></Fragment>)}</ul>
      {(rest > 0 || !turn.undone) && <div className="-ml-1.5 mt-0.5 flex items-center">
        {rest > 0 && <button type="button" className={quiet} data-testid={`overview-more-${turn.run_id}`} onClick={onMore ?? (() => setAll(true))}>
          {t("workbench.morePaths", { count: rest })}</button>}
        {!turn.undone && <button ref={opener} type="button" className={quiet} data-testid={`overview-undo-${turn.run_id}`} onClick={() => void askUndo()}>
          {t("process.undoTurn")}</button>}</div>}
    </div>}
    {undo && <UndoTurnSheet runId={turn.run_id} info={undo} onClose={() => {
      setUndo(null);
      // Back to the button that opened the sheet; once the turn is undone that button is gone, so to the turn's own line.
      void onChanged().then(() => afterUndoResult(() => requestAnimationFrame(() =>
        (opener.current?.isConnected ? opener.current : line.current)?.focus())));
    }} />}
  </li>;
}

/** "+12 −3": how many lines came and went. */
export function Lines({ added, removed, testId }: { added: number; removed: number; testId?: string }) {
  return <span className={`${side} tabular-nums`} data-testid={testId}>{[...(added > 0 || !removed ? [`+${added}`] : []), ...(removed > 0 ? [`−${removed}`] : [])].join(" ")}</span>;
}

const SLUG = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
/** git's own errors (#587): only these two hide the repo; anything else (gh's `prs_error`, an unknown key) does not. */
export const gitError = (repo: Repo) => repo.error === "no_git" || repo.error === "unreadable";
/** A PR's page, built from the repo's github.com slug and the PR's number, never a link from outside (#588 review). */
export function prLink(slug: string | null, number: number): string | null {
  return slug && SLUG.test(slug) && Number.isSafeInteger(number) && number > 0
    ? `https://github.com/${slug}/pull/${number}` : null;
}

/** The branch of the conversation's folder, whoever changed it, against its base. */
export function BranchLine({ repo, onOpen }: { repo: Repo; onOpen?: () => void }) {
  const { t } = useTranslation();
  const added = repo.files.reduce((n, f) => n + (f.added ?? 0), 0), removed = repo.files.reduce((n, f) => n + (f.removed ?? 0), 0);
  const parts = <><GitBranch size={15} strokeWidth={1.6} className="shrink-0 text-muted-foreground" aria-hidden />
    <span className="flex min-w-0 flex-1 items-baseline gap-1.5">
      <span className="truncate" data-testid="repo-branch">{repo.branch ? isolate(repo.branch) : t("workbench.repoDetached", { sha: repo.detached })}</span>
      <span className="min-w-0 truncate text-[12px] text-subtle-foreground">{repo.files.length === 0 ? t("workbench.repoNothing")
        : t("panelHome.files", { count: repo.files.length + repo.more })}</span></span>
    {repo.files.length > 0 && <Lines added={added} removed={removed} testId="repo-totals" />}</>;
  return onOpen ? <button type="button" className={`${LINE} ${PRESS}`} onClick={onOpen} data-testid="repo-branch-open">{parts}</button>
    : <div className={LINE}>{parts}</div>;
}

/** A pull request's mark, as GitHub and Claude Code draw it: a shape and a colour for each state. */
const PR_MARKS: Record<string, [LucideIcon, string]> = {
  open: [GitPullRequest, "text-success"], merged: [GitMerge, "text-merged"], closed: [GitPullRequestClosed, "text-danger"],
  draft: [GitPullRequestDraft, "text-muted-foreground"],
};
const CHECKS = new Set<string>(["passed", "failing", "running"]);
/** A PR of the branch: its page opens in the person's own browser, as a link in a reply does. A state or a check GitHub is not known to send says nothing. */
export function PrLine({ pr, slug }: { pr: RepoPr; slug: string | null }) {
  const { t } = useTranslation();
  const url = prLink(slug, pr.number);
  const state = pr.draft && pr.state === "open" ? "draft" : pr.state;
  const known = Object.hasOwn(PR_MARKS, state);
  const [Mark, colour] = known ? PR_MARKS[state] : [GitPullRequest, "text-muted-foreground"];
  const parts = <><Mark size={15} strokeWidth={1.6} className={`shrink-0 ${colour}`} data-testid="repo-pr-mark" aria-hidden />
    <span className="min-w-0 flex-1 truncate"><span className="tabular-nums text-muted-foreground">#{pr.number}</span> {isolate(pr.title)}</span>
    {known && <span className={side}>{t(`workbench.pr_${state}`)}</span>}
    {pr.checks && CHECKS.has(pr.checks) && <span data-testid="repo-pr-checks"
      className={`shrink-0 text-[12px] ${pr.checks === "failing" ? "text-danger" : "text-subtle-foreground"}`}>{t(`panelHome.checks_${pr.checks}`)}</span>}</>;
  return <li data-testid="repo-pr">{url
    ? <a href={url} target="_blank" rel="noopener noreferrer" className={`${LINE} ${PRESS}`} data-testid="repo-pr-open"
      onClick={async (e) => {
        if (!shellAvailable()) return;
        e.preventDefault();
        if (!await openExternal(url)) toast(t("externalLink.failed"));
      }}>{parts}</a>
    : <div className={LINE}>{parts}</div>}</li>;
}
