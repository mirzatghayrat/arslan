/** A task's full record, opened from its page (components/progress/ProgressRun.tsx). All data is made up. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { getRun } = vi.hoisted(() => ({ getRun: vi.fn() }));
vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: { ...real.api, getRun, runProcess: () => Promise.resolve({ run_id: 5, status: "completed", entries: [] }) } };
});

import type { ProgressRunDetail, ProgressUndo } from "../api/progress.types";
import ProgressRun from "../components/progress/ProgressRun";
import i18n from "../i18n";

const none = { count: 0, items: [] as never[] };
const undo = (over: Partial<ProgressUndo> = {}): ProgressUndo => ({ run_id: 5, sub_session_id: null, state: "kept", undone: false, kept_until: "2026-12-29T09:00:00Z",
  expired_since: null, excluded: [], skipped: [], ...over });
const task = (over: Partial<ProgressRunDetail> = {}): ProgressRunDetail => ({
  run_id: 5, conversation_id: "conv-a", title: "Sort the invoices", state: "done", crashed: false, reason: null, origin: "chat", day: "2026-12-22",
  started_at: "2026-12-22T09:00:00Z", ended_at: "2026-12-22T09:11:00Z", duration_ms: 660_000, usd: 0.31, usd_known: 0.31, cost: "known", sub_sessions: 0,
  time: { total_ms: 660_000, working_ms: 647_000, waiting_ms: 13_000, waits: [{ from_ms: 60_000, to_ms: 73_000 }], failures: [{ at_ms: 660_000 }] },
  made: { total: 0, items: [] },
  changed: { complete: true, created: none, edited: none, deleted: none, no_copy: none, trashed: none, outside: { ...none, sandbox_off: false } },
  undo: [undo()], moments: [{ kind: "start", at: "2026-12-22T09:00:00Z" }, { kind: "end", at: "2026-12-22T09:11:00Z", state: "done" }], moments_total: 2,
  steps: { recorded: true, total: 16, failed: 1 }, usage: [], usd_helpers: { usd: 0, calls: 0, unknown: 0 }, ...over,
});
const reload = vi.fn();
const show = (run: ProgressRunDetail) => render(<ProgressRun onBack={vi.fn()} onOpenConversation={vi.fn()} onOpenFile={vi.fn()}
  view={{ status: "ready", run, crashed: false, stale: false, error: null, reload }} />);

beforeEach(async () => { await i18n.changeLanguage("en"); });
afterEach(() => { vi.clearAllMocks(); });

describe("its full record", () => {
  const dto = (status: string) => ({ steps: [], artifacts: [], run: { id: 5, conversation_id: "conv-a", status, user_message: "Sort the invoices", task_tokens: 0 } });

  it.each([["done", "chat", "completed"], ["failed", "chat", "failed"], ["stopped", "phone", "cancelled"], ["failed", "scheduled", "failed"], ["ended", "job", "interrupted"],
    ["done", "summary", "completed"]] as const)("opens from a task that is %s, started by %s, with its export, and reads the task again when it closes", async (state, origin, status) => {
    getRun.mockResolvedValue(dto(status));
    show(task({ state, origin }));
    fireEvent.click(screen.getByRole("button", { name: "Full record" }));
    const dialog = await screen.findByTestId("progress-record");
    expect(await within(dialog).findByTestId("run-replay")).toHaveTextContent("Sort the invoices");
    expect(getRun).toHaveBeenCalledWith(5);
    expect(within(dialog).getByRole("button", { name: /Markdown|\.md|MD/i })).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByTestId("progress-record")).toBeNull();
    expect(reload).toHaveBeenCalledOnce();
  });
});
