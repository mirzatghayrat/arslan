/**
 * WB1-1 (v0.1.64, card docs/plans/0164/WB1-workbench.md): the workbench is a fixed row — Working
 * folder, Background, Browser — with Task gone; Background keeps its count while another tab is shown;
 * Working folder carries "Show in Finder"; the divider is a thin line that a mouse drag never lights.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { files, jobsApi } = vi.hoisted(() => ({
  files: { list: vi.fn(), read: vi.fn(), stat: vi.fn(), open: vi.fn(), reveal: vi.fn(), home: vi.fn(), conversationFiles: vi.fn() },
  jobsApi: { list: vi.fn(), stop: vi.fn() },
}));
vi.mock("../api/files", () => ({ filesApi: files }));
vi.mock("../api/tasks", () => ({ backgroundJobsApi: jobsApi }));
vi.mock("../api/backgroundTasks", () => ({ backgroundTasksApi: { list: async () => ({ tasks: [], other_conversations: [] }) }, isRunning: () => false }));
vi.mock("../components/BrowserReader", () => ({ default: () => <div data-testid="browser-reader" /> }));

import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";
import Workbench from "../components/workbench/Workbench";

const job = (id: string, phase = "running") => ({ job_id: id, goal: `Goal ${id}`, phase, step: null, criteria: [] });
const mount = () => render(<Workbench conversationId="c1" taskId={null} temporary={false} />);

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: false, tab: "files", reader: null, folder: null });
  files.home.mockResolvedValue({ path: "~/Arslan", project: null });
  files.conversationFiles.mockResolvedValue({ files: [] });
  files.list.mockResolvedValue({ path: "~/Arslan", root: "~/Arslan", crumbs: [{ name: "Arslan", path: "~/Arslan" }], total: 0, more: false, entries: [] });
  jobsApi.list.mockResolvedValue({ jobs: [] });
  jobsApi.stop.mockResolvedValue({});
  try { localStorage.clear(); } catch { /* storage off */ }
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the row", () => {
  it("begins with this conversation's page and Background, as labelled icons, and nothing else is open by itself (v0.1.69)", () => {
    useWorkbench.getState().show();
    mount();
    const tabs = within(screen.getByRole("tablist")).getAllByRole("tab");
    expect(tabs.map((tab) => tab.getAttribute("data-testid")))
      .toEqual(["workbench-tab-overview", "workbench-tab-progress"]);
    // WB1-2: icons, each named by its aria-label and tooltip
    expect(tabs.map((tab) => tab.getAttribute("aria-label")))
      .toEqual(["workbench.here", "background.title"]);
    expect(tabs.map((tab) => tab.getAttribute("title"))).toEqual(tabs.map((tab) => tab.getAttribute("aria-label")));
    for (const tab of tabs) expect(tab.querySelector("svg")).not.toBeNull();
    expect(screen.queryByTestId("workbench-tab-task")).toBeNull();
  });

  it("opens on Overview by default, from a fresh store (WB1-2)", async () => {
    vi.resetModules();
    const { useWorkbench: fresh } = await import("../stores/workbenchStore");
    expect(fresh.getState().tab).toBe("overview");
  });

  it("a saved or passed \"progress\" is the Background page, and only a press opens the panel", async () => {
    mount();
    await act(async () => { useWorkbench.getState().enter("c2"); useWorkbench.getState().enter("c1"); });
    expect(screen.queryByTestId("workbench")).toBeNull();
    act(() => useWorkbench.getState().show("progress"));
    expect(await screen.findByTestId("background-page")).toBeInTheDocument();
  });

  it("the folder and the browser open from \"+\", each with a tab that closes", async () => {
    useWorkbench.getState().show();
    mount();
    for (const id of ["files", "browser"]) {
      fireEvent.click(screen.getByTestId("workbench-add"));
      fireEvent.click(screen.getByTestId(`workbench-add-${id}`));
      expect(screen.queryByRole("menu")).toBeNull();
      expect(screen.getByTestId(`workbench-tab-${id}`)).toHaveAttribute("aria-selected", "true");
    }
    fireEvent.click(screen.getByTestId("workbench-close-browser"));
    expect(screen.queryByTestId("workbench-tab-browser")).toBeNull();
    expect(screen.getByTestId("workbench-tab-files")).toBeInTheDocument();
    expect(screen.getByTestId("workbench-tab-overview")).toHaveAttribute("aria-selected", "true");
  });

  it("keeps both pages whether or not a job runs", async () => {
    useWorkbench.getState().show();
    mount();
    await waitFor(() => expect(jobsApi.list).toHaveBeenCalledWith("c1"));
    expect(screen.getByTestId("workbench-tab-overview")).toBeInTheDocument();
    expect(screen.getByTestId("workbench-tab-progress")).toBeInTheDocument();
  });
});

describe("Background", () => {
  it("shows the running count while Working folder is selected, and lists the jobs with stop", async () => {
    jobsApi.list.mockResolvedValue({ jobs: [job("a"), job("b"), job("c", "finished")] });
    useWorkbench.getState().show("files");
    mount();
    expect(await screen.findByTestId("workbench-running-count")).toHaveTextContent("2");
    expect(screen.getByTestId("files-tab")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("workbench-tab-progress"));
    const tab = screen.getByTestId("background-page");
    expect(tab).toHaveTextContent("Goal a");
    expect(within(tab).getByTestId("background-working")).not.toHaveTextContent("Goal c");   // finished: not "running"
    fireEvent.click(within(tab).getAllByRole("button", { name: "jobs.stop" })[0]);
    await waitFor(() => expect(jobsApi.stop).toHaveBeenCalledWith("a"));
  });

  it("says nothing is running, with no count, when no job runs", async () => {
    useWorkbench.getState().show("progress");
    mount();
    expect(await screen.findByTestId("background-page")).toHaveTextContent("background.nothing");
    expect(screen.queryByTestId("workbench-running-count")).toBeNull();
  });

  it("updates its count while another tab is selected", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      useWorkbench.getState().show("browser");
      mount();
      await waitFor(() => expect(jobsApi.list).toHaveBeenCalled());
      expect(screen.queryByTestId("workbench-running-count")).toBeNull();
      jobsApi.list.mockResolvedValue({ jobs: [job("a")] });
      await act(async () => { vi.advanceTimersByTime(5_100); });
      expect(await screen.findByTestId("workbench-running-count")).toHaveTextContent("1");
    } finally { vi.useRealTimers(); }
  });
});

describe("Working folder and Browser", () => {
  it("has the folder bar with Show in Finder", async () => {
    useWorkbench.getState().show("files");
    mount();
    const bar = await screen.findByTestId("files-folderbar");
    expect(bar).toHaveTextContent("~/Arslan");
    fireEvent.click(within(bar).getByTestId("files-reveal"));
    expect(files.reveal).toHaveBeenCalledWith("~/Arslan");
  });

  it("Browser starts with today's empty state and New browser tab", () => {
    useWorkbench.getState().show("browser");
    mount();
    const dock = screen.getByTestId("dock-embedded");
    expect(dock).toHaveTextContent("dock.empty");
    expect(within(dock).getAllByRole("button", { name: /dock.newBrowser/ }).length).toBeGreaterThan(0);
  });
});

describe("the look", () => {
  it("the divider never turns a colour: no primary background in any state, and only a keyboard focus shows a ring", () => {
    useWorkbench.getState().show();
    mount();
    const cls = screen.getByRole("separator").className;
    expect(cls).not.toMatch(/bg-primary/);
    expect(cls).not.toMatch(/(^|\s)focus:/);                            // focus-visible only: a mouse drag leaves it unlit
    expect(cls).toMatch(/focus-visible:/);
  });

  it("headings are sentence case, not all caps", async () => {
    jobsApi.list.mockResolvedValue({ jobs: [job("a")] });
    useWorkbench.getState().show("progress");
    mount();
    await screen.findByText("Goal a");
    for (const h of screen.getAllByRole("heading")) expect(h.className).not.toMatch(/uppercase|tracking-wider/);
  });
});
