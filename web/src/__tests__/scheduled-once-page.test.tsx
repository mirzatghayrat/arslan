// The Scheduled page and a task that runs once: the form makes one and keeps its kind, a finished one takes a new time and is
// no pause, a late run says so, and its red dot goes with a look. Real texts, so the words themselves are read.
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "i18next";

vi.mock("../api/client", async (real) => {
  const { ApiError } = await real<typeof import("../api/client")>();
  return { ApiError, request: vi.fn(async () => []), api: {
    listScheduledTasks: vi.fn(), createScheduledTask: vi.fn(), updateScheduledTask: vi.fn(), pauseScheduledTask: vi.fn(),
    resumeScheduledTask: vi.fn(), fireScheduledTaskNow: vi.fn(), getScheduledTaskRuns: vi.fn(async () => []),
    markScheduledTaskSeen: vi.fn(async () => ({})) } };
});
vi.mock("../api/proactive", async (real) => ({ ...await real<object>(), announceProactiveChange: vi.fn(),
  proactiveApi: { items: vi.fn(async () => ({ items: [] })), watches: vi.fn(async () => ({ watches: [] })), mutes: vi.fn(async () => ({ mutes: [] })) } }));

import { api, ApiError } from "../api/client";
import type { ScheduledTaskDto } from "../api/client.types";
import ScheduledTasksCard from "../components/ScheduledTasksCard";
import ScheduledPage from "../components/scheduled/ScheduledPage";
import { useScheduledAttention } from "../hooks/useScheduledAttention";
import { scheduledOnceMessages } from "../locales/scheduledOnce";

const HOUR = 3_600_000;
/** As the server writes it: UTC, without a zone, with its seconds. */
const naive = (ms: number) => new Date(ms).toISOString().replace("Z", "");
const task = (id: number, more: Partial<ScheduledTaskDto> = {}): ScheduledTaskDto => ({
  id, name: `Task ${id}`, prompt: "read the plan", spawn_id: null, spawn_name: null, conversation_id: `scheduled-${id}a`,
  schedule_kind: "once", interval_s: null, cron: null, cron_days: null, cron_time: null, run_at: naive(Date.now() + 2 * HOUR),
  next_due_at: naive(Date.now() + 2 * HOUR), enabled: true, once_state: "waiting", finished_at: null, ran_late: false,
  last_fired_at: null, consecutive_failures: 0, paused_reason: null, created_at: naive(Date.now() - HOUR), last_outcome: null, ...more });
const finished = (more: Partial<ScheduledTaskDto> = {}) => task(1, { once_state: "finished", enabled: false, next_due_at: null,
  run_at: naive(Date.now() - 3 * HOUR), last_fired_at: naive(Date.now() - 3 * HOUR), finished_at: naive(Date.now() - 2 * HOUR), last_outcome: "ok", ...more });
const list = (...tasks: ScheduledTaskDto[]) => vi.mocked(api.listScheduledTasks).mockResolvedValue(tasks);
const sent = () => vi.mocked(api.updateScheduledTask).mock.calls[0][1];

beforeEach(async () => { vi.clearAllMocks(); await i18n.changeLanguage("en"); });
afterEach(() => { vi.useRealTimers(); });

describe("a task that runs once: the form", () => {
  it("is a third choice for a new task, and sends the time as an instant", async () => {
    list(task(7));
    vi.mocked(api.createScheduledTask).mockResolvedValue(task(9, { name: "Tomorrow" }));
    render(<ScheduledTasksCard />);
    await screen.findByText("Task 7");
    fireEvent.click(screen.getByTestId("sched-new"));
    fireEvent.change(screen.getByTestId("sched-form-name"), { target: { value: "Tomorrow" } });
    fireEvent.change(screen.getByTestId("sched-form-prompt"), { target: { value: "read the plan" } });
    fireEvent.click(screen.getByRole("radio", { name: "Once" }));
    const at = screen.getByLabelText(/Date and time/) as HTMLInputElement;
    expect(new Date(at.value).getTime()).toBeGreaterThan(Date.now());               // starts at a time still to come
    fireEvent.change(at, { target: { value: "2031-03-04T09:30" } });
    fireEvent.click(screen.getByTestId("sched-form-submit"));
    await waitFor(() => expect(api.createScheduledTask).toHaveBeenCalledWith({ name: "Tomorrow", prompt: "read the plan",
      schedule_kind: "once", interval_s: null, cron: null, conversation_id: null, run_at: new Date(2031, 2, 4, 9, 30).toISOString() }));
  });

  it("asks for a time when there is none", async () => {
    list(task(1));
    render(<ScheduledTasksCard />);
    fireEvent.click(await screen.findByTestId("sched-edit-1"));
    fireEvent.change(screen.getByTestId("sched-form-at"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("sched-form-submit"));
    expect(await screen.findByTestId("sched-form-error")).toHaveTextContent("A date and time are required");
    expect(api.updateScheduledTask).not.toHaveBeenCalled();
  });

  it("keeps the kind and the stored time when only the name is edited, and offers no other kind", async () => {
    const one = task(1);
    list(one, task(2, { schedule_kind: "interval", interval_s: 3600, run_at: null, once_state: null }));
    vi.mocked(api.updateScheduledTask).mockResolvedValue({ ...one, name: "Renamed" });
    render(<ScheduledTasksCard />);
    fireEvent.click(await screen.findByTestId("sched-edit-2"));
    expect(screen.getAllByRole("radio")).toHaveLength(2);                          // a repeating one stays repeating
    fireEvent.click(screen.getByTestId("sched-edit-1"));                          // the form changes to the other task's values
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.getByTestId("sched-form-name")).toHaveValue("Task 1");
    fireEvent.change(screen.getByTestId("sched-form-name"), { target: { value: "Renamed" } });
    fireEvent.click(screen.getByTestId("sched-form-submit"));
    await waitFor(() => expect(api.updateScheduledTask).toHaveBeenCalled());
    expect(sent()).toMatchObject({ name: "Renamed", schedule_kind: "once", interval_s: null, cron: null, run_at: one.run_at });
  });

  it("says the server's refusal in the window's language", async () => {
    await i18n.changeLanguage("zh");
    list(task(1));
    vi.mocked(api.updateScheduledTask).mockRejectedValue(new ApiError("scheduled.run_at_past", 422,
      { code: "scheduled.run_at_past", params: { now: "2031-03-04 09:30" } }));
    render(<ScheduledTasksCard />);
    fireEvent.click(await screen.findByTestId("sched-edit-1"));
    fireEvent.click(screen.getByTestId("sched-form-submit"));
    expect(await screen.findByTestId("sched-form-error")).toHaveTextContent("这个时间已经过了：这台 Mac 现在是 2031-03-04 09:30");
  });
});

describe("a task that runs once: its row", () => {
  it("says when, in words", async () => {
    list(task(1, { run_at: "2031-03-04T09:30:00" }), task(2, { schedule_kind: "interval", interval_s: 86400, once_state: null }));
    render(<ScheduledTasksCard />);
    const rows = await screen.findAllByTestId("sched-row");
    expect(rows[0]).toHaveTextContent(/once, on .*March 4, 2031/);
    expect(rows[1]).toHaveTextContent("every day");
    expect(screen.getByTestId("sched-pause-1")).toBeInTheDocument();
  });

  it("a finished one is not paused: no Resume, and a new time makes it wait again", async () => {
    list(finished());
    vi.mocked(api.updateScheduledTask).mockResolvedValue(task(1));
    render(<ScheduledTasksCard />);
    expect(await screen.findByTestId("sched-badge")).toHaveTextContent("ok");
    expect(screen.queryByTestId("sched-resume-1")).toBeNull();
    expect(screen.queryByTestId("sched-pause-1")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Run again at…" }));
    expect(screen.getByTestId("sched-form-at")).toHaveFocus();
    fireEvent.click(screen.getByTestId("sched-form-submit"));
    await waitFor(() => expect(api.updateScheduledTask).toHaveBeenCalled());
    expect(Date.parse(sent().run_at!)).toBeGreaterThan(Date.now());
    expect(await screen.findByTestId("sched-pause-1")).toBeInTheDocument();
  });

  it("a paused one resumes while its time is still to come; once it passed it needs a new one", async () => {
    const paused = { once_state: "paused", enabled: false, next_due_at: null } as const;
    list(task(1, paused), task(2, { ...paused, run_at: naive(Date.now() - HOUR) }));
    render(<ScheduledTasksCard />);
    expect(await screen.findByTestId("sched-resume-1")).toBeInTheDocument();
    expect(screen.queryByTestId("sched-resume-2")).toBeNull();
    expect(screen.getByTestId("sched-again-2")).toHaveTextContent("New time…");
  });

  it("says that it ran late, and when", async () => {
    list(finished({ ran_late: true }));
    render(<ScheduledTasksCard />);
    expect(await screen.findByTestId("sched-late-1")).toHaveTextContent(/Ran late, .+\d/);
  });

  it("goes from waiting to running to finished by itself", async () => {
    vi.useFakeTimers();
    vi.mocked(api.listScheduledTasks).mockResolvedValueOnce([task(1, { next_due_at: naive(Date.now() + 60_000) })])
      .mockResolvedValueOnce([task(1, { once_state: "running", enabled: false, next_due_at: null })]).mockResolvedValue([finished()]);
    render(<ScheduledTasksCard />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByTestId("sched-pause-1")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(66_000));
    expect(screen.getByTestId("sched-badge")).toHaveTextContent("Running");
    expect(screen.getByTestId("sched-fire-1")).toBeDisabled();
    await act(() => vi.advanceTimersByTimeAsync(6_000));
    expect(screen.getByTestId("sched-again-1")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(HOUR));
    expect(api.listScheduledTasks).toHaveBeenCalledTimes(3);                       // finished: nothing left to wait for
  });
});

describe("a task that runs once: its dot", () => {
  function Page({ waiting }: { waiting: number[] }) {
    return <ScheduledPage attention={useScheduledAttention(waiting)} waitingTasks={waiting} onOpenConversation={() => {}} />;
  }
  it("is red after a failed run until the server counts it as seen", async () => {
    list(finished({ last_outcome: "error" }));
    const page = render(<Page waiting={[1]} />);
    expect(await screen.findByTestId("sched-attention-1")).toHaveAttribute("data-tone", "failing");
    page.rerender(<Page waiting={[]} />);
    await waitFor(() => expect(screen.queryByTestId("sched-attention-1")).toBeNull());
  });
});

it("has the same words in every language", () => {
  const keys = Object.keys(scheduledOnceMessages.en);
  for (const [lang, words] of Object.entries(scheduledOnceMessages)) {
    expect(Object.keys(words), lang).toEqual(keys);
    expect(words.late, lang).toContain("{{when}}");
  }
});
