// 0.1.42 background jobs in the chat: the live card, the result label, the
// sidebar count, and the one spoken line in voice conversation.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { backgroundJobsApi } from "../api/tasks";
import { toUiMessages } from "../api/adapters";
import JobCard, { JobResultLabel } from "../components/JobCard";
import BackgroundJobs from "../components/companion/BackgroundJobs";
import { jobMessages } from "../locales/jobs";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string, opts?: Record<string, string>) =>
    opts ? `${key}:${Object.values(opts).join("|")}` : key }),
}));

const update = (over: Record<string, unknown> = {}) => ({
  type: "job_update" as const, job_id: "job-1", conversation_id: "c", goal: "Tidy my notes",
  phase: "running" as const, step: "read_file", outcome: null, detail: "",
  criteria: [{ id: "c1", description: "Saved as notes.md", status: "pending" }], ...over,
});

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("store", () => {
  it("places one card where the job started and updates it in place", () => {
    const store = useArslanStore.getState();
    store.handleFrame(update());
    useArslanStore.getState().handleFrame(update({ step: "write_file" }));
    const { items, jobs } = useArslanStore.getState();
    expect(items.filter(it => it.kind === "job")).toHaveLength(1);
    expect(jobs["job-1"].step).toBe("write_file");
  });

  it("keeps live cards when a reconnect replays history", () => {
    useArslanStore.getState().handleFrame(update());
    useArslanStore.getState().handleFrame({ type: "history", messages: [
      { message_id: 1, role: "user", content: "tidy", spawn_id: null }] });
    const kinds = useArslanStore.getState().items.map(it => it.kind);
    expect(kinds).toEqual(["message", "job"]);
  });

  it("tags a job's result message with its job and outcome", () => {
    useArslanStore.getState().handleFrame({ type: "message", message_id: 9, content: "Report ready", role: "arslan",
      job_id: "job-1", outcome: "partial" });
    const [msg] = toUiMessages(useArslanStore.getState().items);
    expect(msg.resultOfJob).toBe("job-1");
    expect(msg.jobOutcome).toBe("partial");
  });

  it("keeps a result's label across a reload, including an interrupted job", () => {
    useArslanStore.getState().handleFrame({ type: "history", messages: [
      { message_id: 1, role: "arslan", content: "Report ready", spawn_id: null, job_outcome: "done" },
      { message_id: 2, role: "arslan", content: "Interrupted", spawn_id: null, job_outcome: "interrupted" },
      { message_id: 3, role: "arslan", content: "plain answer", spawn_id: null, job_outcome: null }] });
    const msgs = toUiMessages(useArslanStore.getState().items);
    expect(msgs.map(m => [Boolean(m.resultOfJob), m.jobOutcome ?? null])).toEqual([
      [true, "done"], [true, "interrupted"], [false, null]]);
  });

  it("marks a card that a job asked for", () => {
    useArslanStore.getState().handleFrame(update());
    useArslanStore.getState().handleFrame({ type: "propose_schedule", call_id: "k", name: "n", when: "w", background: true });
    expect(useArslanStore.getState().pendingSchedules[0]?.background).toBe(true);
  });

  it("drops a successful job-tool step from the trail but keeps a failed one", () => {
    const h = useArslanStore.getState().handleFrame;
    h({ type: "tool_call", tool: "start_background_work", args_summary: "" });
    h({ type: "tool_result", tool: "start_background_work", ok: true, summary: "ok" });
    expect(useArslanStore.getState().activitySteps).toEqual([]);
    h({ type: "tool_call", tool: "start_background_work", args_summary: "" });
    h({ type: "tool_result", tool: "start_background_work", ok: false, summary: "queue full" });
    expect(useArslanStore.getState().activitySteps).toMatchObject([{ tool: "start_background_work", status: "error" }]);
    h({ type: "tool_call", tool: "read_file", args_summary: "" });
    h({ type: "tool_result", tool: "read_file", ok: true, summary: "ok" });
    expect(useArslanStore.getState().activitySteps.map(s => s.tool)).toEqual(["start_background_work", "read_file"]);
  });

  it.each([
    ["propose_schedule", { name: "n", when: "w" }, "pendingSchedules"],
    ["propose_run_command", { pretty: "ls" }, "pendingCommands"],
    ["propose_workspace_write", { workspace: "/w", action: "write", path: "a" }, "pendingWorkspaceWrites"],
  ] as const)("%s: only a job's card is marked as one", (type, fields, slot) => {
    const h = useArslanStore.getState().handleFrame;
    h({ type, call_id: "fg", ...fields } as never);
    const card = (id: string) => (useArslanStore.getState()[slot] as { callId: string; background?: boolean }[]).find((c) => c.callId === id);
    expect(card("fg")?.background).toBe(false);
    h({ type, call_id: "bg", background: true, ...fields } as never);
    expect(card("bg")?.background).toBe(true);
    expect(card("fg")?.background).toBe(false);                      // the job's card did not replace the window's
  });
});

describe("card", () => {
  it("shows goal, criteria and step while running, and stops by id", async () => {
    useArslanStore.getState().handleFrame(update());
    const stop = vi.spyOn(backgroundJobsApi, "stop").mockResolvedValue({ ok: true });
    render(<JobCard jobId="job-1" />);
    expect(screen.getByText("Tidy my notes")).toBeInTheDocument();
    expect(screen.getByText(/Saved as notes.md/)).toBeInTheDocument();
    expect(screen.getByText("jobs.now:read_file")).toBeInTheDocument();
    fireEvent.click(screen.getByText("jobs.stop"));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("job-1"));
  });

  it("shows the checked outcome and no stop button once finished", () => {
    useArslanStore.getState().handleFrame(update({ phase: "finished", outcome: "blocked", detail: "task_validation_failed",
      criteria: [{ id: "c1", description: "Saved as notes.md", status: "failed" }] }));
    render(<JobCard jobId="job-1" />);
    expect(screen.getByText("jobs.outcome.blocked")).toBeInTheDocument();
    expect(screen.getByTestId("job-detail")).toHaveTextContent("jobs.detail.task_validation_failed");
    expect(screen.getByText(/jobs.check.failed/)).toBeInTheDocument();
    expect(screen.queryByText("jobs.stop")).toBeNull();
  });

  it("names the limit a job ran out of, in words, never the raw code", () => {
    useArslanStore.getState().handleFrame(update({ phase: "finished", outcome: "out_of_budget",
      detail: "task_budget_exhausted", budget: { reason: "tool_calls", used: 120, limit: 120 },
      criteria: [{ id: "c1", description: "Saved as notes.md", status: "not_reached" }] }));
    render(<JobCard jobId="job-1" />);
    expect(screen.getByText("jobs.outcome.out_of_budget")).toBeInTheDocument();
    expect(screen.getByTestId("job-detail").textContent).toMatch(/^jobs\.budgetStop:jobs\.budgetWhat\.tool_calls.*\|120\|120$/);
    expect(screen.queryByText("task_budget_exhausted")).toBeNull();
    expect(screen.getByText(/jobs.check.not_reached/)).toBeInTheDocument();
  });

  it("maps other stop reasons to words through the detail table", () => {
    useArslanStore.getState().handleFrame(update({ phase: "finished", outcome: "blocked", detail: "task_no_progress" }));
    render(<JobCard jobId="job-1" />);
    expect(screen.getByTestId("job-detail")).toHaveTextContent("jobs.detail.task_no_progress");
  });

  it("says when stopping failed instead of pretending", async () => {
    useArslanStore.getState().handleFrame(update());
    vi.spyOn(backgroundJobsApi, "stop").mockRejectedValue(new Error("409"));
    render(<JobCard jobId="job-1" />);
    fireEvent.click(screen.getByText("jobs.stop"));
    expect(await screen.findByText("jobs.stopFailed")).toBeInTheDocument();
  });

  it("labels a result with its outcome", () => {
    render(<JobResultLabel outcome="done" />);
    expect(screen.getByTestId("job-result-label")).toHaveTextContent("jobs.resultOf:jobs.outcome.done");
  });
});

describe("sidebar", () => {
  it("renders nothing when no job runs, so a chat never shows up as a task", async () => {
    const list = vi.spyOn(backgroundJobsApi, "list").mockResolvedValue({ active: 0, jobs: [
      { ...update(), phase: "finished", outcome: "done" }] });
    const { container } = render(<BackgroundJobs onOpen={vi.fn()} />);
    await waitFor(() => expect(list).toHaveBeenCalled());
    await act(async () => {});
    expect(container).toBeEmptyDOMElement();
  });

  it("lists running jobs across conversations and opens the one clicked", async () => {
    vi.spyOn(backgroundJobsApi, "list").mockResolvedValue({ active: 1, jobs: [update({ conversation_id: "other" })] });
    const open = vi.fn();
    render(<BackgroundJobs onOpen={open} />);
    fireEvent.click(await screen.findByTitle("Tidy my notes"));
    expect(open).toHaveBeenCalledWith("other");
    expect(screen.getByLabelText("jobs.inProgress")).toHaveTextContent("1");
  });
});

describe("jobs copy", () => {
  it("has the same keys in all six languages, every outcome and check word included", () => {
    const flat = (o: object, p = ""): string[] => Object.entries(o).flatMap(([k, v]) =>
      typeof v === "object" ? flat(v, `${p}${k}.`) : [`${p}${k}`]);
    const keys = flat(jobMessages.en).sort();
    expect(Object.keys(jobMessages).sort()).toEqual(["de", "en", "es", "fr", "ja", "zh"]);
    for (const messages of Object.values(jobMessages)) expect(flat(messages).sort()).toEqual(keys);
    for (const outcome of ["done", "partial", "blocked", "stopped", "interrupted", "out_of_budget"]) expect(keys).toContain(`outcome.${outcome}`);
    for (const check of ["passed", "failed", "unverified", "not_run", "not_applicable", "pending", "not_reached"]) expect(keys).toContain(`check.${check}`);
    for (const what of ["model_requests", "tool_calls", "tokens", "wall_seconds", "artifact_bytes"]) expect(keys).toContain(`budgetWhat.${what}`);
    for (const tier of ["lean", "standard", "ample"]) expect(keys).toContain(`budgetTier.${tier}`);
  });
});
