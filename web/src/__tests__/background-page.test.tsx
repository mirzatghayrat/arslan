/** v0.1.69: the side panel's Background page, and the title bar's button that opens it while something runs. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BackgroundTask } from "../api/backgroundTasks";
import type { JobCard } from "../api/client.types";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string, vars?: Record<string, unknown>) => (vars ? `${k}:${Object.values(vars).join(",")}` : k),
    i18n: { language: "en", resolvedLanguage: "en" },
  }),
}));
vi.mock("../api/backgroundTasks", async (orig) => ({
  ...(await orig<typeof import("../api/backgroundTasks")>()),
  backgroundTasksApi: { list: vi.fn(), stop: vi.fn() },
}));
vi.mock("../api/tasks", () => ({ backgroundJobsApi: { list: vi.fn(), stop: vi.fn() } }));
vi.mock("../components/PathChip", () => ({ statPath: vi.fn(async () => ({ exists: true, readable: true })) }));

import { backgroundTasksApi } from "../api/backgroundTasks";
import { backgroundJobsApi } from "../api/tasks";
import BackgroundPage, { ENDED_SHOWN, jobStep, runningCount, type Job } from "../components/background/BackgroundPage";
import PanelButton from "../components/background/PanelButton";
import { useBackgroundTasks } from "../components/background/useBackgroundTasks";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";

const tasksApi = vi.mocked(backgroundTasksApi);
const jobsApi = vi.mocked(backgroundJobsApi);

const task = (over: Partial<BackgroundTask> = {}): BackgroundTask => ({
  id: "b1", conversation_id: "main", command: "npm run dev", state: "running", origin: "model", stopped_by: null,
  exit_code: null, started: Date.now() / 1000 - 120, ended: null, unattended: false, stops_at: null, ran_s: 120,
  log: "/data/tool_outputs/x.txt", last_lines: null, ...over,
});
const job = (id: string, over: Partial<Job> = {}): Job => ({
  type: "job_update", job_id: id, conversation_id: "main", goal: `Goal ${id}`, phase: "running", step: "", outcome: null,
  detail: "", criteria: [], ...over,
});
const reload = vi.fn();
const page = (jobs: Job[], tasks: BackgroundTask[]) =>
  render(<BackgroundPage conversationId="main" jobs={jobs} tasks={tasks} reload={reload} />);

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: false, tab: "files", reader: null, folder: null });
  tasksApi.list.mockResolvedValue({ tasks: [], other_conversations: [] });
  tasksApi.stop.mockResolvedValue({ stopped: true, task: task({ state: "stopped" }) } as never);
  jobsApi.stop.mockResolvedValue({} as never);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.clearAllMocks(); });

describe("the Background page", () => {
  it("nothing running is one sentence, whatever has ended", () => {
    page([job("a", { phase: "finished", outcome: "done" })], [task({ state: "exited", exit_code: 0 })]);
    expect(screen.getByTestId("background-page")).toHaveTextContent(/^background\.nothing$/);
  });

  it("a job says what it is at and opens to what it has to meet, with no result before it ends", () => {
    page([job("a", { step: "write_file report.pdf", criteria: [{ id: "1", description: "Six regions", status: "pending" }] })], []);
    const row = screen.getByTestId("background-job");
    expect(row).toHaveTextContent("Goal abackground.doing.write:report.pdf");
    expect(row).not.toHaveTextContent("Six regions");
    fireEvent.click(within(row).getByRole("button", { expanded: false }));
    expect(row).toHaveTextContent("background.doneWhenSix regions");
    expect(row).not.toHaveTextContent("jobs.check");
  });

  it("one that waits its turn stands apart, doesn't count as running, and can be dropped", async () => {
    const jobs = [job("a"), job("b", { phase: "queued" })];
    page(jobs, [task()]);
    expect(runningCount(jobs, [task(), task({ state: "exited" })])).toBe(2);
    const queued = screen.getByTestId("background-queued");
    expect(queued).toHaveTextContent("Goal b");
    expect(screen.getByTestId("background-working")).not.toHaveTextContent("Goal b");
    fireEvent.click(within(queued).getByText("background.drop"));
    await waitFor(() => expect(jobsApi.stop).toHaveBeenCalledWith("b"));
    await waitFor(() => expect(reload).toHaveBeenCalled());
  });

  it("a command says how long it runs, opens to its limit, its notes and its log, and Stop stops that one", async () => {
    page([], [task(), task({ id: "b2", command: "pytest -x", origin: "moved", unattended: true, stops_at: Date.now() / 1000 + 600 })]);
    const [first, second] = screen.getAllByTestId("background-command");
    expect(first).toHaveTextContent("background.ran:process.ra_min:2");
    fireEvent.click(within(first).getByRole("button", { expanded: false }));
    expect(first).toHaveTextContent("running.noLimit");
    expect(first).toHaveTextContent("running.log:/data/tool_outputs/x.txt");
    fireEvent.click(await within(first).findByText("running.viewLog"));
    expect(useWorkbench.getState().reader).toEqual({ kind: "path", path: "/data/tool_outputs/x.txt" });
    fireEvent.click(within(second).getByRole("button", { expanded: false }));
    expect(second).toHaveTextContent("running.stopsIn:process.ra_min:10 · running.moved · running.unattended");
    fireEvent.click(within(first).getByText("running.stop"));
    await waitFor(() => expect(tasksApi.stop).toHaveBeenCalledWith("b1"));
    expect(tasksApi.stop).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("background.stopAll"));
    await waitFor(() => expect(tasksApi.stop).toHaveBeenCalledWith("b2"));
    expect(screen.getByText("running.quitStops")).toBeTruthy();
  });

  it("says a capability is being added, and how one that ended came out", () => {
    page([], [task({ command: "excel-mcp-server 1.1.2", origin: "moved", log: null, adding: true }),
      task({ id: "b2", command: "pdf 2.0", state: "exited", exit_code: 1, log: null, adding: true,
             capability: { state: "failed", name: "pdf", tools: 0, stage: "test", detail: "closed" } })]);
    expect(screen.getByTestId("background-command")).toHaveTextContent("capabilityList.import_adding");
    expect(screen.getByTestId("background-ended")).toHaveTextContent("discover.result_failed:pdf,test,closed");
  });

  it("what ended last: each with its own ending, opened to who stopped it, the older ones behind a button", () => {
    page([job("a"), job("old", { phase: "finished", outcome: "partial" })], [
      task({ id: "e1", state: "stopped", stopped_by: "user", ran_s: 30 }), task({ id: "e2", state: "time_limit", ran_s: 600 }),
      task({ id: "e3", state: "exited", exit_code: 0, ran_s: 9 }), task({ id: "e4", state: "failed", exit_code: 1, ran_s: 9 }),
      task({ id: "e5", state: "exited", exit_code: 0 })]);
    const rows = screen.getAllByTestId("background-ended");
    expect(rows).toHaveLength(ENDED_SHOWN);
    expect(rows[0]).toHaveTextContent("Goal oldjobs.outcome.partial");
    expect(rows.slice(1).map((r) => /background\.end\.(\w+)/.exec(r.textContent!)![1])).toEqual(["stopped", "limit", "exited", "failed"]);
    fireEvent.click(within(rows[1]).getByRole("button"));
    expect(rows[1]).toHaveTextContent("running.ended.stoppedUser:30 s");
    fireEvent.click(screen.getByText("background.more:1"));
    expect(screen.getAllByTestId("background-ended")).toHaveLength(ENDED_SHOWN + 1);
  });

  it("reads a job's step as the tool and the one thing it works on; a tool alone is named", () => {
    expect(jobStep("")).toBeNull();
    expect(jobStep("read_file notes.md")).toMatchObject({ key: "read", x: "notes.md", mark: "look" });
    expect(jobStep("web_search tide tables")).toMatchObject({ key: "search", x: "tide tables", mark: "web" });
    expect(jobStep("run_command npm test")).toMatchObject({ key: "run", x: "npm test", mark: "run" });
    expect(jobStep("mcp_3_read_data")).toMatchObject({ key: "use", x: "read data" });
  });
});

describe("the title bar's button", () => {
  const button = () => screen.getByTestId("workbench-toggle");

  it("still icon with nothing running: a press opens the panel where it was, and shuts it", async () => {
    render(<PanelButton conversationId="main" />);
    await waitFor(() => expect(tasksApi.list).toHaveBeenCalledWith("main"));
    expect(screen.queryByTestId("workbench-toggle-busy")).toBeNull();
    fireEvent.click(button());
    expect(useWorkbench.getState()).toMatchObject({ open: true, tab: "files" });
    fireEvent.click(button());
    expect(useWorkbench.getState().open).toBe(false);
  });

  it("moves while a command or a job runs, says how many, and opens the Background page; open, it is still and shuts", async () => {
    tasksApi.list.mockResolvedValue({ tasks: [task()], other_conversations: [task({ id: "b9", conversation_id: "other" })] });
    useArslanStore.setState({ jobs: { a: { jobId: "a", phase: "running" } as JobCard, q: { jobId: "q", phase: "queued" } as JobCard } });
    render(<PanelButton conversationId="main" />);
    await waitFor(() => expect(button()).toHaveAccessibleName("workbench.bg:2"));
    expect(screen.getByTestId("workbench-toggle-busy")).toBeInTheDocument();
    fireEvent.click(button());
    expect(useWorkbench.getState()).toMatchObject({ open: true, tab: "progress" });
    expect(screen.queryByTestId("workbench-toggle-busy")).toBeNull();
    fireEvent.click(button());
    expect(useWorkbench.getState().open).toBe(false);
  });
});

describe("the shared list of commands", () => {
  const Watch = ({ id }: { id: string }) => <p>{useBackgroundTasks(id).length}</p>;

  it("one timer asks however many show it, and none after the last is gone", async () => {
    vi.useFakeTimers();
    const { rerender } = render(<><Watch id="main" /><Watch id="main" /></>);
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(tasksApi.list).toHaveBeenCalledTimes(2);                       // at once, and after three seconds
    rerender(<Watch id="main" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(tasksApi.list).toHaveBeenCalledTimes(3);
    rerender(<p />);
    await act(async () => { await vi.advanceTimersByTimeAsync(9000); });
    expect(tasksApi.list).toHaveBeenCalledTimes(3);
  });

  it("another conversation starts from its own list, never the last one's", async () => {
    tasksApi.list.mockImplementation(async (id: string) => ({ tasks: id === "main" ? [task()] : [], other_conversations: [] }));
    const { rerender, container } = render(<Watch id="main" />);
    await waitFor(() => expect(container).toHaveTextContent("1"));
    rerender(<Watch id="two" />);
    expect(container).toHaveTextContent("0");
  });
});
