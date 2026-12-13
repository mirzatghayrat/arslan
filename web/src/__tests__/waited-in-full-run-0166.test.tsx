/**
 * v0.1.66 reply area (owner, 2026-12-13): "其中等你点确认 Ns" leaves the opened list under a reply and lives in the full
 * run view ("查看全过程"). Only a card's measured wait of a second or more counts (#1096 audit).
 */
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { runProcess, getRun } = vi.hoisted(() => ({ runProcess: vi.fn(), getRun: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { runProcess, getRun } }));
vi.mock("../components/EChart", () => ({ default: () => null }));

import RunReplay from "../components/RunReplay";
import ProcessList, { _resetProcessCache } from "../components/reply/ProcessList";

const RUN = { run: { id: 7, conversation_id: "c1", spawn_id: null, spawn_name: "Arslan", user_message: "x", total_ms: 9000,
  task_tokens: 0, status: "recorded", overall_score: null, overall_badge: null, model: null, provider: null, tokens_in: null,
  tokens_out: null, tokens_estimated: false, error_kind: null, error_text: null, system_prompt: null, injected_kb: null,
  injected_kb_sources: null, final_output: null }, steps: [], evaluations: [] };
const PROCESS = { run_id: 7, status: "recorded", entries: [
  { kind: "tool", tool: "run_command", ok: true, ms: 9000, wait_ms: 7800, args_summary: "{}", detail: { view: "command", command: "rm -rf build" } },
  { kind: "tool", tool: "run_command", ok: true, ms: 1300, wait_ms: 900, args_summary: "{}", detail: { view: "command", command: "ls" } },
] };

beforeEach(() => { _resetProcessCache(); vi.clearAllMocks(); getRun.mockResolvedValue(RUN); runProcess.mockResolvedValue(PROCESS); });

describe("the time spent waiting for a click", () => {
  it("is not in the opened list any more", async () => {
    render(<ProcessList runId={7} live={[]} />);
    await screen.findAllByTestId("process-step");
    expect(screen.queryByTestId("process-waited")).toBeNull();
    expect(screen.queryByText(/process\.waitedTotal/)).toBeNull();
  });

  it("is in the full run view, counting only waits of a second or more", async () => {
    render(<RunReplay runId={7} onClose={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId("replay-waited")).toHaveTextContent('process.waitedTotal:{"time":"8s"}'));
  });

  it("says nothing there when no card was waited on", async () => {
    runProcess.mockResolvedValue({ ...PROCESS, entries: [{ ...PROCESS.entries[1] }] });
    render(<RunReplay runId={7} onClose={vi.fn()} />);
    await screen.findByTestId("run-replay");
    await waitFor(() => expect(runProcess).toHaveBeenCalled());
    expect(screen.queryByTestId("replay-waited")).toBeNull();
  });
});

describe("a run opened while it is still being recorded (Delta review)", () => {
  it("reads the wait only once the run's steps are final, so the total is not stale", async () => {
    getRun.mockResolvedValueOnce({ ...RUN, run: { ...RUN.run, status: "recording" } }).mockResolvedValue(RUN);
    render(<RunReplay runId={7} onClose={vi.fn()} pollMs={10} />);
    await screen.findByTestId("run-replay");
    expect(runProcess).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByTestId("replay-waited")).toHaveTextContent('process.waitedTotal:{"time":"8s"}'));
  });

  it("a partial process view is not kept for a later list of the same run", async () => {
    const { fetchProcess } = await import("../components/reply/ProcessList");
    runProcess.mockResolvedValueOnce({ ...PROCESS, status: "recording", ended: "working", entries: [] });
    await fetchProcess(7);
    await Promise.resolve();
    render(<ProcessList runId={7} live={[]} />);
    expect(await screen.findAllByTestId("process-step")).toHaveLength(2);
    expect(runProcess).toHaveBeenCalledTimes(2);
  });

  it("a finished one is fetched once", async () => {
    const { fetchProcess } = await import("../components/reply/ProcessList");
    await fetchProcess(7);
    await fetchProcess(7);
    expect(runProcess).toHaveBeenCalledTimes(1);
  });
});
