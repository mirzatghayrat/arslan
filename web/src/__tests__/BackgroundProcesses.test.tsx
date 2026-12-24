import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { BackgroundProcesses } from "../components/BackgroundProcesses";
import type { BackgroundTask } from "../api/backgroundTasks";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string, vars?: Record<string, unknown>) => (vars ? `${k}:${Object.values(vars).join(",")}` : k),
  }),
}));
vi.mock("../api/backgroundTasks", async (orig) => ({
  ...(await orig<typeof import("../api/backgroundTasks")>()),
  backgroundTasksApi: { list: vi.fn(), stop: vi.fn() },
}));
import { backgroundTasksApi } from "../api/backgroundTasks";
const api = backgroundTasksApi as unknown as { list: ReturnType<typeof vi.fn>; stop: ReturnType<typeof vi.fn> };

const task = (over: Partial<BackgroundTask>): BackgroundTask => ({
  id: "b1", conversation_id: "main", command: "npm run dev", state: "running", origin: "model", stopped_by: null,
  exit_code: null, started: Date.now() / 1000 - 120, ended: null, unattended: false, stops_at: null, ran_s: 120,
  log: "/data/tool_outputs/x.txt", last_lines: null, ...over,
});

beforeEach(() => vi.clearAllMocks());

describe("BackgroundProcesses (L6, #1266)", () => {
  it("shows no chip while nothing runs in this conversation", async () => {
    api.list.mockResolvedValue({ tasks: [task({ state: "exited", exit_code: 0 })], other_conversations: [task({ id: "b9" })] });
    const { container } = render(<BackgroundProcesses conversationId="main" />);
    await waitFor(() => expect(api.list).toHaveBeenCalledWith("main"));
    expect(container.querySelector("[data-testid=running-chip]")).toBeNull();
  });

  it("counts what runs here, lists it with its limit, and Stop stops that one", async () => {
    api.list.mockResolvedValue({
      tasks: [task({}), task({ id: "b2", command: "pytest -x", origin: "moved", unattended: true,
                               stops_at: Date.now() / 1000 + 600 }),
              task({ id: "b3", state: "stopped", stopped_by: "user", ran_s: 30 })],
      other_conversations: [task({ id: "b9", conversation_id: "other" })],
    });
    api.stop.mockResolvedValue({ stopped: true, task: task({ state: "stopped" }) });
    render(<BackgroundProcesses conversationId="main" />);
    fireEvent.click(await screen.findByText("running.chip:2"));
    expect(screen.getAllByTestId("running-row")).toHaveLength(2);
    expect(screen.getByText(/running\.noLimit/)).toBeTruthy();
    expect(screen.getByText(/running\.stopsIn:10 min/)).toBeTruthy();
    expect(screen.getByText(/running\.moved/)).toBeTruthy();
    expect(screen.getByText("running.ended.stoppedUser:30 s")).toBeTruthy();
    expect(screen.getByText("running.otherConversations:1")).toBeTruthy();
    expect(screen.getByText("running.quitStops")).toBeTruthy();
    fireEvent.click(screen.getAllByText("running.stop")[0]);
    await waitFor(() => expect(api.stop).toHaveBeenCalledWith("b1"));
    expect(api.stop).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("running.stopAll:2"));
    await waitFor(() => expect(api.stop).toHaveBeenCalledWith("b2"));
  });

  it("says a capability is being added, not that a command runs", async () => {
    api.list.mockResolvedValue({ tasks: [
      task({ command: "excel-mcp-server 1.1.2", origin: "moved", log: null, adding: true }),
      task({ id: "b2", command: "pdf 2.0", state: "exited", exit_code: 1, log: null, adding: true,
             capability: { state: "failed", name: "pdf", tools: 0, stage: "test", detail: "closed" } })], other_conversations: [] });
    render(<BackgroundProcesses conversationId="main" />);
    fireEvent.click(await screen.findByText("running.chip:1"));
    expect(screen.getByTestId("running-row")).toHaveTextContent("capabilityList.import_adding · 2 min");
    expect(screen.getByTestId("running-ended")).toHaveTextContent("discover.result_failed:pdf,test,closed");
  });

  it("is a small chip with no show/hide text, and its panel is moved in from the window's edge", async () => {
    api.list.mockResolvedValue({ tasks: [task({})], other_conversations: [] });
    const w = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 560 });
    try {
      render(<BackgroundProcesses conversationId="main" />);
      const chip = await screen.findByTestId("running-chip");
      expect(chip.textContent).toBe("running.chip:1");
      expect(chip.className).toContain("rounded-full");
      expect(screen.getByTestId("running-chip").getAttribute("aria-expanded")).toBe("false");
      expect(screen.queryByTestId("running-panel")).toBeNull();           // closed by default
      vi.spyOn(chip, "getBoundingClientRect").mockReturnValue({ top: 700, bottom: 728, left: 300, right: 380, width: 80, height: 28, x: 300, y: 700, toJSON: () => ({}) });
      fireEvent.click(chip);
      // 300 + 448 - (560 - 12): the panel's right edge stays inside the window.
      expect(screen.getByTestId("running-panel").style.left).toBe("-200px");
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, value: w });
    }
  });
});
