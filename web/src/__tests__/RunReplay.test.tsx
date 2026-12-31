import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunReplay, { isTerminalRunStatus } from "../components/RunReplay";
import type { RunDetailDto } from "../api/client.types";
import { ConfirmHost } from "../components/kit";

const scored: RunDetailDto = {
  run: { id: 7, conversation_id: "c1", spawn_name: "Mermer",
    user_message: "查天气", total_ms: 1500, task_tokens: 42,
    status: "scored",
    model: null, provider: null, tokens_in: null, tokens_out: null,
    tokens_estimated: false, error_kind: null, error_text: null,
    system_prompt: null, injected_kb: null, injected_kb_sources: null,
    final_output: null },
  steps: [
    { seq: 0, kind: "dispatch", ref: { spawn_name: "Mermer" }, detail: {}, duration_ms: 1200 },
  ],
};

const scoredWithTool: RunDetailDto = {
  ...scored,
  steps: [
    ...scored.steps,
    {
      seq: 1,
      kind: "tool_call",
      ref: { tool: "web_search", ok: true },
      detail: { args_summary: '{"query":"OKX"}', summary: "5 results" },
      duration_ms: 300,
    },
  ],
};

const scoredWithBreakdown: RunDetailDto = {
  ...scored,
  steps: [
    {
      seq: 0,
      kind: "tool_call",
      ref: { tool: "web_search", ok: true },
      detail: { args_summary: '{"query":"OKX"}', summary: "8 results" },
      duration_ms: 1200,
    },
    {
      seq: 1,
      kind: "dispatch",
      ref: {},
      detail: { output_preview: "半导体 2025 调研…" },
      duration_ms: 12700,
    },
  ],
};

const recording: RunDetailDto = {
  ...scored,
  run: { ...scored.run, status: "recording" },
};

const scoredWithP2: RunDetailDto = {
  ...scored,
  run: {
    ...scored.run,
    model: "gpt-x",
    provider: "openai",
    tokens_in: null,
    tokens_out: null,
    tokens_estimated: true,
    task_tokens: 1200,
    error_kind: "ToolError",
    error_text: "timeout hitting api",
    system_prompt: "SYS PROMPT TEXT",
    injected_kb: null,
  },
  steps: [
    ...scored.steps,
    {
      seq: 2,
      kind: "tool_call",
      ref: { tool: "web_search", ok: true },
      detail: {
        args_summary: '{"query":"OKX"}',
        summary: "5 results",
        args_full: '{"q":"x"}',
        result_raw: "RAW_MARKER_123",
      },
      duration_ms: 300,
    },
  ],
};

// M4 final review I-1: a scheduled run carries its full deliverable on the row
// (its scheduled-{id} conversation is unreachable from the sidebar).
const scheduledWithFinalOutput: RunDetailDto = {
  ...scored,
  run: { ...scored.run, final_output: "FULL_DELIVERABLE_全文交付物" },
};

vi.mock("../api/client", () => ({
  api: { getRun: vi.fn(), redactRun: vi.fn(), redactAllRuns: vi.fn() },
}));
// Real echarts needs a canvas/layout engine jsdom lacks — assert via a stub.
vi.mock("../components/EChart", () => ({
  default: () => <div data-testid="echart-stub" />,
}));
import { api } from "../api/client";

describe("RunReplay", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders KPI cards and steps, and no score (the run-score display went in v0.1.67)", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scored);
    render(<RunReplay runId={7} onClose={() => {}} />);

    await screen.findByText("replay.step_dispatch");
    expect(screen.getByText("查天气")).toBeTruthy();
    expect(screen.getByText("42")).toBeTruthy();
    // A run stored as "scored" before C7c-5a shows no score tile, verdict or comparison chart.
    expect(screen.queryByText("replay.score")).toBeNull();
    expect(screen.queryByText("replay.how_it_went")).toBeNull();
    expect(screen.queryByText("replay.compare_title")).toBeNull();
    expect(screen.queryByTestId("echart-stub")).toBeNull();
  });

  it("keeps reading a running run until it ends, and never says it is scoring", async () => {
    // The refreshed answer is held until this test asks for it, so the order does not depend on how busy the host is.
    let release!: () => void;
    const endedLater = new Promise<RunDetailDto>((resolve) => {
      release = () => resolve(scored);
    });
    (api.getRun as ReturnType<typeof vi.fn>)
      .mockResolvedValueOnce(recording)
      .mockReturnValue(endedLater);
    render(<RunReplay runId={7} onClose={() => {}} pollMs={10} />);

    await screen.findByText("replay.title");
    expect(screen.queryByText("replay.scoring")).toBeNull();
    release();
    await waitFor(() => expect(api.getRun).toHaveBeenCalledTimes(2));
  });

  it("expands a tool step to reveal args_summary + result summary + ✓", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithTool);
    render(<RunReplay runId={7} onClose={() => {}} />);
    const label = await screen.findByText(/replay\.tool_web_search|replay\.step_tool/);
    fireEvent.click(label.closest("li")!);
    expect(screen.getByText(/OKX/)).toBeTruthy();
    expect(screen.getByText(/5 results/)).toBeTruthy();
    expect(screen.getByText("✓", { selector: ".trace__ok--yes" })).toBeTruthy();
  });

  it("does not show the detail until the row is clicked", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithTool);
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText(/replay\.tool_web_search|replay\.step_tool/);
    expect(screen.queryByText(/OKX/)).toBeNull();
  });

  it("shows the model and an estimated-token '≈' mark", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithP2);
    render(<RunReplay runId={7} onClose={() => {}} />);
    expect(await screen.findByText(/gpt-x/)).toBeTruthy();
    expect(screen.getByText(/≈/)).toBeTruthy();
  });

  it("shows a run-level error banner when error_text is present", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithP2);
    render(<RunReplay runId={7} onClose={() => {}} />);
    expect(await screen.findByText(/timeout hitting api/)).toBeTruthy();
  });

  it("expanding a tool step reveals full args + raw result", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithP2);
    render(<RunReplay runId={7} onClose={() => {}} />);
    const label = await screen.findByText(/replay\.tool_web_search|replay\.step_tool/);
    fireEvent.click(label.closest("li")!);
    expect(screen.getByText(/RAW_MARKER_123/)).toBeTruthy();
  });

  it("shows the system prompt / injected KB collapsible section", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithP2);
    render(<RunReplay runId={7} onClose={() => {}} />);
    expect(await screen.findByText(/SYS PROMPT TEXT/)).toBeTruthy();
  });

  it("shows a cleared-debug-detail placeholder when prompt/kb are both null", async () => {
    const redacted: RunDetailDto = {
      ...scored,
      run: { ...scored.run, system_prompt: null, injected_kb: null },
    };
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(redacted);
    render(<RunReplay runId={7} onClose={() => {}} />);
    expect(await screen.findByText("replay.cleared")).toBeTruthy();
  });

  it("shows a time-breakdown bar, tool cards with ✓, and the output preview", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithBreakdown);
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByTestId("time-breakdown");
    const card = screen.getByTestId("tool-card");
    expect(card).toBeTruthy();
    fireEvent.click(card);
    expect(screen.getByText(/OKX/)).toBeTruthy();
    expect(screen.getByText(/8 results/)).toBeTruthy();
    expect(screen.getByText(/半导体 2025/)).toBeTruthy();
  });

  it("renders the full deliverable section when final_output is present (I-1)", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scheduledWithFinalOutput);
    render(<RunReplay runId={7} onClose={() => {}} />);
    const section = await screen.findByTestId("final-output");
    fireEvent.click(section.querySelector("summary")!);
    expect(screen.getByText(/FULL_DELIVERABLE_全文交付物/)).toBeTruthy();
  });

  it("hides the full deliverable section when final_output is absent", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scored);
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText("replay.title");
    expect(screen.queryByTestId("final-output")).toBeNull();
  });

  it("clear button calls redactRun after confirm", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(scoredWithP2);
    const spy = api.redactRun as ReturnType<typeof vi.fn>;
    spy.mockResolvedValue({ redacted: true });
    render(<><RunReplay runId={7} onClose={() => {}} /><ConfirmHost /></>);
    fireEvent.click(await screen.findByText("replay.clear_btn"));
    expect(spy).not.toHaveBeenCalled();          // 0.1.55: the kit's sheet asks first
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(spy).toHaveBeenCalledWith(7));
  });

  it("renders kb chips and export buttons, and no radar or history sparkline (gone, 2026-11-02)", async () => {
    const withKbAndSpawn: RunDetailDto = {
      ...scored,
      run: { ...scored.run, injected_kb_sources: ["半导体行业笔记", "WSTS 数据源"] },
    };
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(withKbAndSpawn);
    render(<RunReplay runId={7} onClose={() => {}} />);
    expect(await screen.findByText(/半导体行业笔记/)).toBeTruthy();
    expect(screen.queryByTestId("dims-radar")).toBeNull();
    expect(screen.queryByTestId("history-spark")).toBeNull();
    expect(screen.getByText("replay.export_md")).toBeTruthy();
    expect(screen.getByText("replay.export_json")).toBeTruthy();
  });

  it("renders a step waterfall with one bar per step, failed tool_call bar uses --danger", async () => {
    const withWaterfall: RunDetailDto = {
      ...scored,
      steps: [
        { seq: 0, kind: "tool_call", ref: { tool: "web_search", ok: true }, detail: {}, duration_ms: 100 },
        { seq: 1, kind: "tool_call", ref: { tool: "web_search", ok: false }, detail: {}, duration_ms: 0 },
        { seq: 2, kind: "dispatch", ref: { spawn_name: "Mermer" }, detail: {}, duration_ms: 300 },
      ],
    };
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(withWaterfall);
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText("replay.step_dispatch");

    const bars = screen.getAllByTestId("wf-bar");
    expect(bars).toHaveLength(3);
    // middle bar (seq 1, tool_call, ok:false) must render with the danger token
    const failedBar = bars[1] as HTMLElement;
    expect(failedBar.style.background).toContain("var(--danger)");
  });

  // S3-M1: cancelled/interrupted are terminal — the panel must not poll them forever.
  it("isTerminalRunStatus: terminal statuses stop polling, in-flight ones do not", () => {
    for (const s of ["recorded", "scored", "score_failed", "cancelled", "interrupted", "replayed"]) {
      expect(isTerminalRunStatus(s)).toBe(true);
    }
    expect(isTerminalRunStatus("recording")).toBe(false);
  });

  for (const status of ["recorded", "cancelled", "interrupted"] as const) {
    it(`schedules no further poll for a ${status} run`, async () => {
      const terminal: RunDetailDto = {
        ...scored,
        run: { ...scored.run, status },
      };
      (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(terminal);
      render(<RunReplay runId={7} onClose={() => {}} pollMs={10} />);
      await screen.findByText("replay.title");
      // Real timers, mirroring the polling test above: at pollMs=10 a leaked
      // timer would refetch several times within this window.
      await new Promise((r) => setTimeout(r, 60));
      expect(api.getRun).toHaveBeenCalledTimes(1);
    });
  }

  // S3-M1 Task 7: a cancelled/interrupted run will never be scored — the eval
  // section must say how it ended, not an eternal "评分中…". (i18n is
  // NOT mocked here, so t() falls back to the key text.)
  for (const [status, key] of [["cancelled", "working.stopped"], ["interrupted", "working.interrupted"]] as const) {
    it(`says ${key} instead of 评分中 for a ${status} run`, async () => {
      const terminal: RunDetailDto = {
        ...scored,
        run: { ...scored.run, status },
      };
      (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(terminal);
      render(<RunReplay runId={7} onClose={() => {}} />);
      await screen.findByText("replay.title");
      expect(screen.queryByText("replay.scoring")).toBeNull();
      expect(screen.getByText(`⏸ ${key}`)).toBeTruthy();
      expect(screen.queryByText(/working\.stalled/)).toBeNull();
    });
  }

  it("a stopped run that something had gone wrong in was stopped, and says what", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(
      { ...scored, run: { ...scored.run, status: "cancelled", error_kind: "HostError", error_text: "The service went away." } });
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText("replay.title");
    expect(screen.getByText("⏸ working.stopped")).toBeTruthy();
    expect(screen.getByTestId("run-replay-error-banner").textContent).toContain("The service went away.");
  });

  it("a cancelled run nobody stopped was interrupted, with no error notice of its code", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue(
      { ...scored, run: { ...scored.run, status: "cancelled", error_text: "process_interrupted" } });
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText("replay.title");
    expect(screen.getByText("⏸ working.interrupted")).toBeTruthy();
    expect(screen.queryByTestId("run-replay-error-banner")).toBeNull();
    expect(screen.queryByText(/process_interrupted/)).toBeNull();
  });

  it("degrades gracefully: no kb sources → no chips", async () => {
    (api.getRun as ReturnType<typeof vi.fn>).mockResolvedValue({
      ...scored,
      run: { ...scored.run, injected_kb_sources: null },
    });
    render(<RunReplay runId={7} onClose={() => {}} />);
    await screen.findByText("replay.title");
    expect(screen.queryByText("半导体行业笔记")).toBeNull();
  });
});
