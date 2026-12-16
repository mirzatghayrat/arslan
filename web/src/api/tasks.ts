import { request } from "./client";

export type TaskPhase = "queued" | "running" | "waiting_user" | "verifying" | "succeeded" | "failed" | "cancelled";
export interface TaskFrame {
  type: "task_state"; task_id: string; conversation_id: string; attempt_id: string;
  sequence: number; phase: TaskPhase; version: number; pause_reason: string | null;
}
// 0.1.42 background jobs (in-memory, beside their task records).
export const backgroundJobsApi = {
  list: (conversationId?: string) => request<{ active: number; jobs: (import("./client.types").ArslanServerMessage & { type: "job_update" })[] }>(
    conversationId ? `/background-jobs?conversation_id=${encodeURIComponent(conversationId)}` : "/background-jobs"),
  stop: (jobId: string) => request<{ ok: boolean }>(`/background-jobs/${encodeURIComponent(jobId)}/stop`, { method: "POST" }),
};
