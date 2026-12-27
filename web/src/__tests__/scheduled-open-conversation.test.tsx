/** On the Scheduled page a task that has run opens its conversation in one press, beside how the run went (v0.1.69). */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "i18next";

vi.mock("../api/client", async (real) => {
  const { ApiError } = await real<typeof import("../api/client")>();
  return { ApiError, request: vi.fn(async () => []), api: { listScheduledTasks: vi.fn(), getScheduledTaskRuns: vi.fn(async () => []),
    markScheduledTaskSeen: vi.fn(async () => ({ seen_at: "2031-03-04T10:00:00" })) } };
});
vi.mock("../api/proactive", () => ({
  PROACTIVE_CHANGED: "arslan:proactive-changed", announceProactiveChange: vi.fn(),
  proactiveApi: { items: vi.fn(async () => ({ items: [] })), watches: vi.fn(async () => ({ watches: [] })), mutes: vi.fn(async () => ({ mutes: [] })) },
}));

import { api } from "../api/client";
import type { ScheduledTaskDto } from "../api/client.types";
import ScheduledPage from "../components/scheduled/ScheduledPage";
import type { ScheduledAttention } from "../hooks/useScheduledAttention";

const task = (id: number, more: Partial<ScheduledTaskDto> = {}): ScheduledTaskDto => ({
  id, name: `task ${id}`, prompt: "p", spawn_id: null, spawn_name: null, conversation_id: `scheduled-${id}a`,
  schedule_kind: "interval", interval_s: 3600, cron: null, cron_days: null, cron_time: null, run_at: null, next_due_at: null,
  enabled: true, once_state: null, finished_at: null, ran_late: false, last_fired_at: null, consecutive_failures: 0,
  paused_reason: null, created_at: null, last_outcome: null, ...more });
const once = { schedule_kind: "once", interval_s: null, enabled: false, once_state: "finished", run_at: "2031-03-04T09:30:00" } as const;
const none = { tasks: {}, changes: {}, changeRows: {}, any: false, reload: async () => {} };

async function page(tasks: ScheduledTaskDto[], attention: ScheduledAttention = none) {
  vi.mocked(api.listScheduledTasks).mockResolvedValue(tasks);
  const open = vi.fn();
  render(<ScheduledPage attention={attention} waitingTasks={[]} onOpenConversation={open} />);
  await act(async () => {});
  return open;
}

beforeEach(() => i18n.changeLanguage("en"));
afterEach(cleanup);

it("a task that has run opens the conversation it wrote into, in one press: finished once, failed, or repeating", async () => {
  const open = await page([task(1, { ...once, last_outcome: "ok" }), task(2, { ...once, last_outcome: "error" }), task(3, { last_outcome: "ok" }),
    task(4, { last_outcome: "ok", conversation_id: null })]);
  for (const id of [1, 2, 3, 4]) fireEvent.click(screen.getByTestId(`sched-conversation-${id}`));
  // A task made before v0.1.64 has none on its row: its runs write into `scheduled-<id>`.
  expect(open.mock.calls).toEqual([["scheduled-1a", false], ["scheduled-2a", false], ["scheduled-3a", false], ["scheduled-4", false]]);
  expect(screen.getByTestId("sched-conversation-1")).toHaveTextContent("Open conversation");
  expect(screen.queryByTestId("sched-history")).toBeNull();             // the row itself stays closed
});

it("nothing to open: not run yet, running, only skipped, or its conversation was deleted", async () => {
  await page([task(1), task(2, { ...once, once_state: "running" }), task(3, { last_outcome: "skipped_overlap" }),
    task(4, { enabled: false, last_outcome: "error", paused_reason: "conversation_deleted" }),
    task(5, { ...once, last_outcome: "ok", conversation_deleted: true })]);
  expect(screen.getAllByTestId("sched-row")).toHaveLength(5);
  expect(document.querySelector("[data-testid^=sched-conversation]")).toBeNull();
});

it("opening the conversation is seeing the task, unless its row still holds what the conversation doesn't say", async () => {
  vi.mocked(api.markScheduledTaskSeen).mockClear();
  const held = { failing: false, problems: [], away: 1 };
  await page([task(1, { ...once, last_outcome: "error" }), task(2, { ...once, last_outcome: "error" })], { ...none, tasks: { 2: held } });
  fireEvent.click(screen.getByTestId("sched-conversation-2"));
  expect(api.markScheduledTaskSeen).not.toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("sched-conversation-1"));
  expect(vi.mocked(api.markScheduledTaskSeen).mock.calls).toEqual([[1]]);
});
