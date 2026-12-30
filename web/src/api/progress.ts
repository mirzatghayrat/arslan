import { request } from "./client";
import type { ProgressDays, ProgressList, ProgressRunDetail } from "./progress.types";

/** The progress page's reads (server/api/progress.py). */
export const progressApi = {
  /** The tasks of the last 7 or 30 local days. */
  list: (days: ProgressDays) => request<ProgressList>(`/progress/runs?days=${days}`),
  /** One task with what is folded into it. */
  run: (runId: number) => request<ProgressRunDetail>(`/progress/runs/${runId}`),
};
