import { useCallback, useEffect, useRef, useState } from "react";
import { Square, Terminal } from "lucide-react";
import { useTranslation } from "react-i18next";
import { backgroundTasksApi, isRunning, type BackgroundTask, type BackgroundTaskList } from "../api/backgroundTasks";
import type { BackgroundEnd, UnfinishedCommand } from "../api/client.types";
import CapabilityResultLine, { shownResult } from "./capabilities/CapabilityResultLine";
import DotMark from "./kit/DotMark";
import { usePickerPlacement } from "./models/ConversationModelChip";

/** L6 (#1266): the commands this conversation runs in the background, from the approved mock (states 1, 2, 6): a
 *  "Running" chip above the composer while anything runs here, opening a list with Stop on each row. Read from
 *  `GET /background-tasks` every few seconds while the chat is open (the list is small and local). */
const POLL_MS = 3000;
const PANEL_WIDTH = 448;

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

export function endedLine(task: Pick<BackgroundEnd | UnfinishedCommand, "state" | "exit_code" | "stopped_by" | "started" | "ran_s"> & { adding?: boolean }, t: (key: string, vars?: Record<string, string>) => string): string {
  if (task.state === "running") return t(task.adding ? "capabilityList.import_adding" : "running.still");
  const ran = duration(task.ran_s ?? 0);
  // v0.1.69: how long it ran isn't known where nobody saw its end, so it says from when
  const since = new Date((task.started ?? 0) * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  if (task.stopped_by === "next_start") return t("running.ended.stoppedNextStart", { since });
  if (task.stopped_by === "app_gone") return t("running.ended.goneWithApp", { since });
  if (task.stopped_by === "app_quit") return t("running.ended.stoppedAppQuit", { ran });
  const code = String(task.exit_code ?? "?");
  if (task.state === "time_limit") return t("running.ended.timeLimit", { ran });
  if (task.state === "stopped") {
    if (task.stopped_by === "user") return t("running.ended.stoppedUser", { ran });
    if (task.stopped_by === "model") return t("running.ended.stoppedModel", { ran });
    if (task.stopped_by === "run_end") return t("running.ended.stoppedTurn", { ran });
    return t("running.ended.stopped", { ran });
  }
  return t(task.state === "exited" && task.exit_code === 0 ? "running.ended.exited" : "running.ended.failed", { code, ran });
}

export function BackgroundProcesses({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation();
  const [list, setList] = useState<BackgroundTaskList | null>(null);
  const [open, setOpen] = useState(false);
  const [stopping, setStopping] = useState<Set<string>>(new Set());
  const chipRef = useRef<HTMLButtonElement>(null);
  const place = usePickerPlacement(open, chipRef, false, PANEL_WIDTH);

  const refresh = useCallback(() => {
    try {
      backgroundTasksApi.list(conversationId).then(setList).catch(() => { /* the next poll reads it again */ });
    } catch { /* no list served here: the chat goes on without the chip */ }
  }, [conversationId]);

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, POLL_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const stop = (ids: string[]) => {
    setStopping((prev) => new Set([...prev, ...ids]));
    Promise.allSettled(ids.map((id) => backgroundTasksApi.stop(id))).finally(() => {
      setStopping((prev) => new Set([...prev].filter((id) => !ids.includes(id))));
      refresh();
    });
  };

  const tasks = list?.tasks ?? [];
  const running = tasks.filter(isRunning);
  const ended = tasks.filter((task) => !isRunning(task));
  const others = (list?.other_conversations ?? []).filter(isRunning);
  if (!running.length && !open) return null;
  const now = Date.now() / 1000;

  return <div className="relative flex shrink-0" data-testid="running">
    <button ref={chipRef} type="button" data-testid="running-chip" onClick={() => setOpen((v) => !v)} aria-expanded={open}
      title={t(open ? "running.hide" : "running.show")}
      className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-border bg-fill px-2 py-[3px] text-[10px] leading-snug hover:bg-fill-strong">
      {running.length ? <DotMark mark="run" size={14} className="text-foreground" testId="running-dots" />
        : <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-muted-foreground" aria-hidden />}
      <span className="font-semibold">{running.length ? t("running.chip", { count: String(running.length) }) : t("running.nothing")}</span>
    </button>
    {open && <div role="dialog" aria-label={t("running.title")} data-testid="running-panel"
      style={{ left: place.shiftX, maxHeight: place.maxHeight }}
      className="absolute bottom-full z-20 mb-2 w-[min(28rem,calc(100vw-24px))] overflow-y-auto rounded-xl border border-border bg-background p-3 text-xs shadow-lg">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="font-semibold">{running.length ? t("running.summary", { count: String(running.length) }) : t("running.nothing")}</span>
        {running.length > 1 && <button type="button" className="rounded-md border border-border px-2 py-0.5 hover:bg-muted"
          onClick={() => stop(running.map((task) => task.id))}>{t("running.stopAll", { count: String(running.length) })}</button>}
      </div>
      <ul className="max-h-80 space-y-2 overflow-y-auto">
        {running.map((task) => <li key={task.id} data-testid="running-row" className="rounded-lg border border-border p-2">
          <div className="flex items-start gap-2">
            <Terminal size={12} className="mt-0.5 shrink-0 text-muted-foreground" aria-hidden />
            <code className="min-w-0 flex-1 truncate font-mono" title={task.command}>{task.command}</code>
            <button type="button" disabled={stopping.has(task.id)} onClick={() => stop([task.id])}
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border px-1.5 py-0.5 hover:bg-muted disabled:opacity-50">
              <Square size={9} aria-hidden />{stopping.has(task.id) ? t("running.stopping") : t("running.stop")}
            </button>
          </div>
          <div className="mt-1 text-muted-foreground">
            {task.adding && <>{t("capabilityList.import_adding")} · </>}{duration(now - task.started)} · {task.stops_at ? t("running.stopsIn", { left: duration(task.stops_at - now) }) : t("running.noLimit")}
            {task.origin === "moved" && <> · {t("running.moved")}</>}
            {task.unattended && <> · {t("running.unattended")}</>}
          </div>
          {task.log && <div className="mt-1 truncate text-[10px] text-muted-foreground" title={task.log}>{t("running.log", { path: task.log })}</div>}
        </li>)}
      </ul>
      {ended.length > 0 && <div className="mt-3">
        <div className="mb-1 text-muted-foreground">{t("running.endedRecently")}</div>
        <ul className="space-y-1">
          {ended.map((task) => task.capability ? <li key={task.id} data-testid="running-ended">
            <CapabilityResultLine result={shownResult(task.capability)} />
          </li> : <li key={task.id} data-testid="running-ended" className="flex gap-2">
            <code className="min-w-0 flex-1 truncate font-mono" title={task.command}>{task.command}</code>
            <span className="shrink-0 text-muted-foreground">{endedLine(task as BackgroundEnd, t)}</span>
          </li>)}
        </ul>
      </div>}
      {others.length > 0 && <div className="mt-2 text-muted-foreground">{t("running.otherConversations", { count: String(others.length) })}</div>}
      <div className="mt-2 border-t border-border pt-2 text-[10px] text-muted-foreground">{t("running.quitStops")}</div>
    </div>}
  </div>;
}
