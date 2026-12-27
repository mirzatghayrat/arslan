// "Run now" on the Scheduled page: the button says "Running" until the server's runs say that this run has ended, and then
// the row and an open history show how it went. Before, only leaving the page cleared it.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "i18next";

vi.mock("../api/client", async (real) => {
  const { ApiError } = await real<typeof import("../api/client")>();
  return { ApiError, api: { listScheduledTasks: vi.fn(), fireScheduledTaskNow: vi.fn(), getScheduledTaskRuns: vi.fn() } };
});

import { api, ApiError } from "../api/client";
import type { ScheduledTaskDto, ScheduledTaskRunDto } from "../api/client.types";
import ScheduledTasksCard from "../components/ScheduledTasksCard";

const task = (more: Partial<ScheduledTaskDto> = {}): ScheduledTaskDto => ({
  id: 1, name: "Morning notes", prompt: "read the plan", spawn_id: null, spawn_name: null, conversation_id: "scheduled-1a",
  schedule_kind: "interval", interval_s: 3600, cron: null, cron_days: null, cron_time: null, run_at: null,
  next_due_at: new Date(Date.now() + 3_600_000).toISOString(), enabled: true, once_state: null, finished_at: null, ran_late: false,
  last_fired_at: null, consecutive_failures: 0, paused_reason: null, created_at: null, last_outcome: "ok", ...more });
const run = (id: number, outcome: string | null): ScheduledTaskRunDto => ({ id, outcome, started_at: "2031-03-04T09:30:00",
  finished_at: outcome && "2031-03-04T09:30:05", run_id: null, reason: null });
const runs = () => vi.mocked(api.getScheduledTaskRuns);
const list = () => vi.mocked(api.listScheduledTasks);
const button = () => screen.getByTestId("sched-fire-1") as HTMLButtonElement;
const pass = (ms = 3_000) => act(() => vi.advanceTimersByTimeAsync(ms));
async function fire() {
  render(<ScheduledTasksCard />);
  await pass(0);
  fireEvent.click(button());
  await pass(0);
  expect(button()).toHaveTextContent("Running");
  expect(button()).toBeDisabled();
}

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage("en");
  vi.useFakeTimers();
  list().mockResolvedValue([task()]);
  vi.mocked(api.fireScheduledTaskNow).mockResolvedValue({ status: "accepted", task_id: 1, after_run: 7 });
});
afterEach(() => { vi.useRealTimers(); });

describe("Run now", () => {
  it("runs until a newer run than the last one has ended, then shows how it went and asks no more", async () => {
    runs().mockResolvedValue([run(7, "ok")]);                                       // not begun yet: 7 is the run before
    render(<ScheduledTasksCard />);
    await pass(0);
    fireEvent.click(screen.getByTestId("sched-expand-1"));
    fireEvent.click(button());
    await pass(0);
    const opened = runs().mock.calls.length;
    await pass();
    expect(runs().mock.calls.length).toBe(opened + 1);
    expect(button()).toHaveTextContent("Running");
    runs().mockResolvedValue([run(8, null), run(7, "ok")]);
    await pass();
    expect(button()).toHaveTextContent("Running");
    runs().mockRejectedValueOnce(new Error("the service restarts"));
    await pass();
    expect(button()).toHaveTextContent("Running");
    list().mockResolvedValue([task({ last_outcome: "error" })]);
    runs().mockResolvedValue([run(8, "error"), run(7, "ok")]);
    await pass();
    expect(button()).toHaveTextContent("Run now");
    expect(button()).toBeEnabled();
    expect(screen.getByTestId("sched-badge")).toHaveTextContent("error");
    expect(screen.getAllByTestId("sched-run-row")).toHaveLength(2);
    expect(screen.getAllByTestId("sched-run-row")[0]).toHaveTextContent("error");
    const asked = [runs().mock.calls.length, list().mock.calls.length];
    await pass(600_000);
    expect([runs().mock.calls.length, list().mock.calls.length]).toEqual(asked);
  });

  it("ends for a finished one-time task whose extra run was over before the first look", async () => {
    list().mockResolvedValue([task({ schedule_kind: "once", interval_s: null, once_state: "finished", enabled: false, next_due_at: null })]);
    runs().mockResolvedValue([run(8, "ok"), run(7, "ok")]);
    await fire();
    await pass();
    expect(button()).toHaveTextContent("Run now");
    expect(screen.getByTestId("sched-again-1")).toBeInTheDocument();
  });

  it("follows the run that was already on (409), past a turn of the schedule skipped meanwhile", async () => {
    vi.mocked(api.fireScheduledTaskNow).mockRejectedValue(new ApiError("already running", 409));
    runs().mockResolvedValue([run(9, "skipped_overlap"), run(8, null)]);
    await fire();
    await pass();
    expect(button()).toHaveTextContent("Running");
    runs().mockResolvedValue([run(9, "skipped_overlap"), run(8, "ok")]);
    await pass();
    expect(button()).toHaveTextContent("Run now");
  });

  it("asks again when the list can't be read, and stops when the page is left", async () => {
    runs().mockResolvedValue([run(8, "ok")]);
    await fire();
    list().mockRejectedValueOnce(new Error("the service restarts"));
    await pass();
    expect(button()).toHaveTextContent("Running");
    await pass();
    expect(button()).toHaveTextContent("Run now");
    runs().mockResolvedValue([run(8, null)]);
    fireEvent.click(button());
    await pass(0);
    await pass();
    const asked = runs().mock.calls.length;
    cleanup();
    await pass(60_000);
    expect(runs().mock.calls.length).toBe(asked);
  });
});
