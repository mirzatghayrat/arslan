import { request } from "./client";
import type { AddedCapability } from "./client.types";

/** L6 (#1266): one background command (server/services/background_tasks.py `Task.row`). */
export interface BackgroundTask {
  id: string;
  conversation_id: string;
  command: string;
  state: "starting" | "running" | "exited" | "failed" | "stopped" | "time_limit";
  origin: "model" | "moved";
  stopped_by: "user" | "model" | "conversation" | "undo" | "run_end" | "app_quit" | null;
  exit_code: number | null;
  started: number;
  ended: number | null;
  unattended: boolean;
  /** Seconds since the epoch; null: no time limit. */
  stops_at: number | null;
  ran_s: number;
  log: string | null;
  last_lines: string | null;
  /** A capability being added, not a command. */
  adding?: boolean;
  /** How that ended; absent while it runs, and where nothing was added. */
  capability?: AddedCapability;
}

export interface BackgroundTaskList {
  tasks: BackgroundTask[];
  other_conversations: BackgroundTask[];
}

export const backgroundTasksApi = {
  list: (conversationId: string) =>
    request<BackgroundTaskList>(`/background-tasks?conversation_id=${encodeURIComponent(conversationId)}`),
  stop: (taskId: string) =>
    request<{ stopped: boolean; task: BackgroundTask }>(`/background-tasks/${encodeURIComponent(taskId)}/stop`,
      { method: "POST" }),
};

export const isRunning = (task: BackgroundTask) => task.state === "running" || task.state === "starting";
