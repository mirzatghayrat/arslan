import type { BackgroundEnd, UnfinishedCommand } from "../../api/client.types";

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

export function endedLine(task: Pick<BackgroundEnd | UnfinishedCommand, "state" | "exit_code" | "stopped_by" | "started" | "ran_s"> & { adding?: boolean; left?: BackgroundEnd["left"]; more?: number }, t: (key: string, vars?: Record<string, string>) => string): string {
  if (task.left === "unknown") return t("process.leftUnchecked");
  if (task.left === "more") return t("running.leftMore", { more: String(task.more) });
  if (task.left) return t(task.left === "listens" ? "running.leftListening" : "running.leftOutside");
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
