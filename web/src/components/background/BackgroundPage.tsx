import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ArslanServerMessage, BackgroundEnd } from "../../api/client.types";
import { backgroundTasksApi, isRunning, type BackgroundTask } from "../../api/backgroundTasks";
import { backgroundJobsApi } from "../../api/tasks";
import { fmtSpan, iconKindOf } from "../../lib/stepKinds";
import { markOf } from "../LiveActivity";
import CapabilityResultLine, { shownResult } from "../capabilities/CapabilityResultLine";
import { toast } from "../kit";
import DotMark from "../kit/DotMark";
import type { MarkName } from "../kit/dotShapes";
import LogLink from "./LogLink";
import { loadBackgroundTasks } from "./useBackgroundTasks";
import { endedLine } from "./words";

export type Job = ArslanServerMessage & { type: "job_update" };
/** Ended ones shown before "N more". */
export const ENDED_SHOWN = 5;

/** What a job is at, from its record: the tool in use and the one thing it works on ("read_file notes.md"). */
export function jobStep(step: string | null | undefined): { mark: MarkName; key: "write" | "read" | "search" | "run" | "use"; x: string } | null {
  const [, tool, target = ""] = /^(\S+)(?: ([^]*))?$/.exec(step ?? "") ?? [];
  if (!tool) return null;
  const kind = iconKindOf(tool);
  const key = !target ? "use" : kind === "edit" ? "write" : tool === "web_search" || tool === "search_files" ? "search"
    : kind === "file" || kind === "folder" || kind === "web" ? "read" : kind === "command" ? "run" : "use";
  return { mark: markOf({ tool }), key, x: target || tool.replace(/^mcp_\d*_*/, "").replace(/_/g, " ") };
}

/** How many run now: the number beside the tab's word. A job that waits its turn isn't running. */
export const runningCount = (jobs: { phase: string }[], tasks: BackgroundTask[]) => jobs.filter((j) => j.phase === "running").length + tasks.filter(isRunning).length;

function Section({ title, count, action, children, testId }: { title: string; count: number; action?: ReactNode; children: ReactNode; testId: string }) {
  return <section data-testid={testId}>
    <h3 className="flex h-7 items-center gap-1.5 text-[12px] font-medium text-muted-foreground">{title}
      <span className="font-normal tabular-nums text-subtle-foreground">{count}</span><span className="flex-1" />{action}</h3>
    <ul>{children}</ul>
  </section>;
}

const quiet = "-mr-1.5 shrink-0 rounded-md px-1.5 py-1 text-[12px] font-normal text-muted-foreground hover:bg-foreground/5 hover:text-foreground disabled:opacity-50";

/** One row: its mark, what it is, one line under it, and what stands at its right. With `more` a press opens that. */
function Row({ mark, name, code, line, right, more, testId }: {
  mark?: ReactNode; name: string; code?: boolean; line?: string; right?: ReactNode; more?: ReactNode; testId: string;
}) {
  const [open, setOpen] = useState(false);
  const words = <>
    <span className={`block ${open ? "whitespace-pre-wrap break-words" : "truncate"} ${code ? "font-mono text-[12px]" : "text-[13px] font-medium"}`} title={name}>{name}</span>
    {line && <span className="block truncate text-[12px] text-muted-foreground" title={line}>{line}</span>}
  </>;
  return <li data-testid={testId} className="py-1.5">
    <div className="flex items-center gap-3">
      {mark && <span className="flex w-[26px] shrink-0 justify-center">{mark}</span>}
      {more ? <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="min-w-0 flex-1 rounded text-left">{words}</button>
        : <div className="min-w-0 flex-1">{words}</div>}
      {right}
    </div>
    {more && open && <div className={`mt-1 space-y-0.5 text-[12px] text-muted-foreground ${mark ? "pl-[38px]" : ""}`}>{more}</div>}
  </li>;
}

/**
 * Background (v0.1.69, the owner's page of 2026-12-24): everything that runs behind this conversation, in one list: its
 * jobs (0.1.42), those waiting their turn, the commands it left running (L6, #1266), each with a way to stop it, and
 * what ended last. Other conversations' work isn't here. Nothing running is one sentence and nothing else.
 */
export default function BackgroundPage({ conversationId, jobs, tasks, reload }: {
  conversationId: string; jobs: Job[]; tasks: BackgroundTask[]; reload: () => void;
}) {
  const { t } = useTranslation();
  const [stopping, setStopping] = useState<ReadonlySet<string>>(new Set());
  const [all, setAll] = useState(false);
  const stop = async (ids: string[], one: (id: string) => Promise<unknown>, after: () => unknown) => {
    setStopping((s) => new Set([...s, ...ids]));
    const ends = await Promise.allSettled(ids.map((id) => one(id)));
    if (ends.some((e) => e.status === "rejected")) toast(t("jobs.stopFailed"));
    await after();
    setStopping((s) => new Set([...s].filter((id) => !ids.includes(id))));
  };
  const stopJob = (id: string) => void stop([id], backgroundJobsApi.stop, reload);
  const stopTasks = (ids: string[]) => void stop(ids, backgroundTasksApi.stop, () => loadBackgroundTasks(conversationId));
  const stopButton = (id: string, press: () => void, word: string) => <button type="button" className={quiet} disabled={stopping.has(id)} onClick={press}>
    {stopping.has(id) ? t("running.stopping") : word}</button>;

  const working = jobs.filter((j) => j.phase === "running");
  const queued = jobs.filter((j) => j.phase === "queued");
  const commands = tasks.filter(isRunning);
  if (!working.length && !queued.length && !commands.length) {
    return <div data-testid="background-page" className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center text-[13px] text-muted-foreground">
      <DotMark mark="wait" size={54} /><p>{t("background.nothing")}</p></div>;
  }

  const span = (task: BackgroundTask) => fmtSpan(task.ran_s * 1000, t);
  const how = (task: BackgroundTask) => t(`background.end.${task.state === "time_limit" ? "limit" : task.state === "stopped" ? "stopped"
    : task.state === "exited" && task.exit_code === 0 ? "exited" : "failed"}`, { time: span(task) });
  const checks = (job: Job, met: boolean) => job.criteria.length > 0 && <>
    <p className="text-subtle-foreground">{t("background.doneWhen")}</p>
    <ul className="space-y-0.5">{job.criteria.map((c) => <li key={c.id}>{c.description}{met && ` · ${t(`jobs.check.${c.status}`, { defaultValue: c.status })}`}</li>)}</ul></>;
  const ended = [
    ...jobs.filter((j) => j.phase === "finished").reverse().map((job) => <Row key={job.job_id} testId="background-ended" name={job.goal} more={checks(job, true) || undefined}
      right={<span className="shrink-0 text-[12px] text-muted-foreground">{job.outcome ? t(`jobs.outcome.${job.outcome}`) : ""}</span>} />),
    ...tasks.filter((task) => !isRunning(task)).map((task) => task.capability
      ? <li key={task.id} data-testid="background-ended" className="-mx-1 py-1.5"><CapabilityResultLine result={shownResult(task.capability)} /></li>
      : <Row key={task.id} testId="background-ended" name={task.command} code
        more={<><p>{endedLine(task as BackgroundEnd, t)}</p>{task.log && <LogLink log={task.log} />}</>}
        right={<span className="shrink-0 text-[12px] text-muted-foreground">{how(task)}</span>} />),
  ];
  const now = Date.now() / 1000;
  const left = (at: number) => { const s = at - now; return fmtSpan((s < 60 ? s : Math.round(s / 60) * 60) * 1000, t); };   // whole minutes until the last one

  return <div data-testid="background-page" className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto px-4 pb-6 pt-1">
    {working.length > 0 && <Section testId="background-working" title={t("background.working")} count={working.length}>{working.map((job) => {
      const at = jobStep(job.step);
      return <Row key={job.job_id} testId="background-job" name={job.goal} line={at ? t(`background.doing.${at.key}`, { x: at.x }) : undefined}
        mark={<DotMark mark={at?.mark ?? "think"} size={26} />} more={checks(job, false) || undefined}
        right={stopButton(job.job_id, () => stopJob(job.job_id), t("jobs.stop"))} />;
    })}</Section>}
    {queued.length > 0 && <Section testId="background-queued" title={t("background.queued")} count={queued.length}>{queued.map((job) =>
      <Row key={job.job_id} testId="background-job" name={job.goal} line={t("background.next")} more={checks(job, false) || undefined}
        mark={<span aria-hidden className="h-2 w-2 rounded-full border-[1.5px] border-border-strong" />}
        right={stopButton(job.job_id, () => stopJob(job.job_id), t("background.drop"))} />)}</Section>}
    {commands.length > 0 && <Section testId="background-commands" title={t("background.commands")} count={commands.length}
      action={commands.length > 1 && <button type="button" className={quiet} onClick={() => stopTasks(commands.map((task) => task.id))}>{t("background.stopAll")}</button>}>
      {commands.map((task) => <Row key={task.id} testId="background-command" name={task.command} code mark={<DotMark mark={task.adding ? "think" : "run"} size={26} />}
        line={task.adding ? t("capabilityList.import_adding") : t("background.ran", { time: fmtSpan((now - task.started) * 1000, t) })}
        more={<>
          <p>{[task.stops_at ? t("running.stopsIn", { left: left(task.stops_at) }) : t("running.noLimit"),
            task.origin === "moved" && t("running.moved"), task.unattended && t("running.unattended")].filter(Boolean).join(" · ")}</p>
          {task.log && <p className="flex min-w-0 gap-2"><span className="min-w-0 truncate" title={task.log}>{t("running.log", { path: task.log })}</span><LogLink log={task.log} /></p>}
        </>}
        right={stopButton(task.id, () => stopTasks([task.id]), t("running.stop"))} />)}</Section>}
    {ended.length > 0 && <Section testId="background-just-ended" title={t("background.ended")} count={ended.length}>
      {all ? ended : ended.slice(0, ENDED_SHOWN)}
      {!all && ended.length > ENDED_SHOWN && <li><button type="button" className={`${quiet} -ml-1.5`} onClick={() => setAll(true)}>
        {t("background.more", { count: ended.length - ENDED_SHOWN })}</button></li>}</Section>}
    <p className="text-[12px] text-subtle-foreground">{t("running.quitStops")}</p>
  </div>;
}
